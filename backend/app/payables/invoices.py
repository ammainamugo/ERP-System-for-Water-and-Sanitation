"""Supplier invoices and credit notes.

  capture   the supplier's number (never twice for one supplier), dates, the eTIMS invoice number, and either the order it bills
            (lines picked from the order) or its own lines (services, utilities: each to an expense account / vote)
  match     against the order and what was received: quantity invoiced up to quantity received (+ tolerance), price up to the order
            price (+ % and absolute tolerance); differences make it a VARIANCE that someone with approve rights accepts, with a note
  eTIMS     the eTIMS number must be one the supplier signed to us at KRA (etims_purchases), for the same PIN, with the same total
            (± tolerance), not already used by another invoice — or the supplier carries an exemption (non-resident, government)
  tax       withholding income tax by the line's class (rates and monthly thresholds in ap_wht_rates) on the amount before VAT;
            withholding VAT at the gazetted rate (2 %) of the taxable value of VAT-able lines, when we are an appointed agent
  approve   another person (approval ap_invoice, levels by amount); posts Dr goods received not invoiced (order invoices, at the
            order's cost) and any price difference to the line's account, or Dr the expense lines (no order), Cr trade payables
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..gl import posting as P
from . import common as C
from . import orders as O
from . import suppliers as SUP

dms.record("AP_INVOICE", "Supplier invoice", ("payables", "view"), path=lambda r: f"/finance/payables?tab=invoices&i={r}")


def wht_rate(cls: str, resident: bool, on: date) -> dict:
    r = db.fetch_one("""SELECT * FROM ap_wht_rates WHERE wht_class=%s AND resident=%s AND effective <= %s ORDER BY effective DESC LIMIT 1""",
                     (cls or "NONE", resident, on))
    return r or {"rate": 0, "threshold": 0, "label": cls}


def wht_classes() -> list[dict]:
    return db.fetch_all("SELECT DISTINCT ON (wht_class, resident) * FROM ap_wht_rates ORDER BY wht_class, resident, effective DESC")


def taxes(s: dict, lines: list[dict], on: date, exclude_inv: int | None = None) -> tuple[C.Decimal, C.Decimal, list]:
    """(withholding income tax, withholding VAT, detail) for an invoice's lines."""
    cfg = C.settings()
    resident = s["supplier_type"] != "NON_RESIDENT"
    wht, detail = C.d(0), []
    by_cls: dict = {}
    for l in lines:
        cls = l.get("wht_class") or s["wht_class"] or "NONE"
        by_cls[cls] = by_cls.get(cls, C.d(0)) + C.d(C.d(l["qty"]) * C.d(l["unit_price"]))
    for cls, base in by_cls.items():
        r = wht_rate(cls, resident, on)
        rate = C.Decimal(str(r["rate"]))
        if not rate:
            continue
        month0 = on.replace(day=1)
        before = db.fetch_one("""SELECT coalesce(sum(subtotal), 0) s FROM ap_invoices WHERE supplier_id=%s AND kind='INVOICE' AND status NOT IN ('CANCELLED','REJECTED','DRAFT')
                                 AND inv_date >= %s AND inv_date < %s AND id <> %s""", (s["id"], month0, (month0 + timedelta(days=32)).replace(day=1), exclude_inv or 0))["s"]
        applies = C.d(before) + base >= C.d(r["threshold"])
        amt = C.d(base * rate / 100) if applies else C.d(0)
        wht += amt
        detail.append({"kind": "WHT", "class": cls, "label": r["label"], "base": float(base), "rate": float(rate), "amount": float(amt),
                       "note": None if applies else f"below the monthly threshold of {C.d(r['threshold']):,.0f}"})
    whvat = C.d(0)
    if cfg["whvat_agent"] and s["vat_registered"] and not s["whvat_exempt"] and resident:
        taxable = sum((C.d(C.d(l["qty"]) * C.d(l["unit_price"])) for l in lines if float(l.get("vat_rate") or 0) > 0), C.d(0))
        whvat = C.d(taxable * C.Decimal(str(cfg["whvat_rate"])) / 100)
        if taxable:
            detail.append({"kind": "WHVAT", "base": float(taxable), "rate": float(cfg["whvat_rate"]), "amount": float(whvat)})
    return wht, whvat, detail


def get(iid: int) -> dict:
    i = db.fetch_one("""SELECT i.*, s.name supplier_name, s.code supplier_code, s.pin, o.po_no FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id
                        LEFT JOIN ap_orders o ON o.id=i.po_id WHERE i.id=%s""", (iid,))
    if not i:
        raise HTTPException(404, "Invoice not found")
    i["outstanding"] = C.d(i["total"]) - C.d(i["paid"])
    i["documents"] = dms.count("AP_INVOICE", i["inv_no"])
    i["levels_given"] = S.pending("ap_invoice", i["inv_no"])
    i["payable_block"] = blocker(i)
    return i


def listing(status: str = "", supplier_id: int | None = None, q: str = "", due_by: date | None = None) -> list[dict]:
    return db.fetch_all("""SELECT i.id, i.inv_no, i.kind, i.supplier_ref, i.inv_date, i.due_date, i.total, i.paid, i.total - i.paid outstanding, i.status,
                                  i.etims_status, i.match_status, i.hold, s.name supplier_name, s.id supplier_id, o.po_no
                           FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id LEFT JOIN ap_orders o ON o.id=i.po_id
                           WHERE (%(st)s='' OR i.status=%(st)s OR (%(st)s='OPEN' AND i.status IN ('APPROVED','PARTLY_PAID')))
                             AND (%(s)s::int IS NULL OR i.supplier_id=%(s)s) AND (%(d)s::date IS NULL OR i.due_date <= %(d)s)
                             AND (%(q)s='' OR i.inv_no ILIKE %(p)s OR i.supplier_ref ILIKE %(p)s OR s.name ILIKE %(p)s OR i.etims_no ILIKE %(p)s)
                           ORDER BY i.created_at DESC LIMIT 1000""", {"st": status, "s": supplier_id, "d": due_by, "q": q, "p": f"%{q}%"})


def _lines_from(body: dict, o: dict | None) -> list[dict]:
    out = []
    for l in body.get("lines") or []:
        desc = (l.get("description") or "").strip()
        qty, price = C.d(l.get("qty") or 1), C.d(l.get("unit_price"))
        if o is not None and l.get("po_line"):
            pl = next((x for x in o["lines"] if x["n"] == int(l["po_line"])), None)
            if not pl:
                raise HTTPException(400, f"Order line {l['po_line']} not found")
            desc = desc or pl["description"]
            acc, code = pl["account_no"], pl.get("code")
            vat = float(pl["vat_rate"] if l.get("vat_rate") in (None, "") else l["vat_rate"])
        else:
            if not desc:
                continue
            acc = (l.get("account_no") or "").strip() or (P.account_for_budget_line(l["code"]) if l.get("code") else None)
            if not acc:
                raise HTTPException(400, f"{desc}: choose the account")
            code = l.get("code") or P.budget_lines_of([acc]).get(acc)
            vat = float(C.setting("vat_rate") if l.get("vat_rate") in (None, "") else l["vat_rate"])
        if qty <= 0 or price < 0:
            raise HTTPException(400, f"{desc}: quantity and price")
        out.append({"description": desc[:200], "qty": float(qty), "unit_price": float(price), "vat_rate": vat, "account_no": acc, "code": code,
                    "po_line": int(l["po_line"]) if l.get("po_line") else None, "wht_class": l.get("wht_class") or None,
                    "department": l.get("department") or None, "project": l.get("project") or None,
                    "dim6": l.get("dim6") or None})
    if not out:
        raise HTTPException(400, "Add the invoice's lines")
    return out


def capture(body: dict, by) -> dict:
    by = C.user(by)
    s = SUP.get(int(body.get("supplier_id") or 0))
    kind = (body.get("kind") or "INVOICE").upper()
    ref = (body.get("supplier_ref") or "").strip()
    if not ref:
        raise HTTPException(400, "The supplier's invoice number")
    o = O.get(int(body["po_id"])) if body.get("po_id") else None
    if o and o["supplier_id"] != s["id"]:
        raise HTTPException(400, f"{o['po_no']} is not an order from {s['name']}")
    inv_date = date.fromisoformat(str(body.get("inv_date") or date.today())[:10])
    lines = _lines_from(body, o)
    sub = sum(C.d(C.d(l["qty"]) * C.d(l["unit_price"])) for l in lines)
    vat = sum(C.vat_of(C.d(C.d(l["qty"]) * C.d(l["unit_price"])), l["vat_rate"]) for l in lines)
    if body.get("total") not in (None, "") and abs(C.d(body["total"]) - (sub + vat)) > C.d(1):
        raise HTTPException(400, f"The lines add up to {sub + vat:,.2f} with VAT, not {C.d(body['total']):,.2f}: check them against the invoice")
    due = date.fromisoformat(str(body["due_date"])[:10]) if body.get("due_date") else inv_date + timedelta(days=s["terms_days"])
    etims_no = (body.get("etims_no") or "").strip().upper() or None
    try:
        with db.connect() as c:
            no = C.number("CN" if kind == "CREDIT_NOTE" else "AP", c)
            iid = c.execute("""INSERT INTO ap_invoices (inv_no, supplier_id, kind, supplier_ref, inv_date, due_date, po_id, etims_no, lines, subtotal, vat, total,
                               created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                            (no, s["id"], kind, ref, inv_date, due, o["id"] if o else None, etims_no, json.dumps(lines), sub, vat, sub + vat, by)).fetchone()[0]
    except Exception as e:  # noqa: BLE001
        if "ux_ap_inv_supplier_ref" in str(e):
            raise HTTPException(409, f"{s['name']}'s invoice {ref} is already captured") from None
        if "ux_ap_inv_etims" in str(e):
            raise HTTPException(409, f"eTIMS invoice {etims_no} is already on another invoice") from None
        raise
    return refresh(iid)


def refresh(iid: int) -> dict:
    """Run the three-way match, the eTIMS check and the taxes again (after a GRN, a KRA download, a correction)."""
    i = get(iid)
    s = SUP.get(i["supplier_id"])
    match, mstatus = None, "NA"
    if i["po_id"]:
        match, mstatus = three_way(i)
        if i["match_status"] == "ACCEPTED" and mstatus == "VARIANCE":
            mstatus = "ACCEPTED"
    est, enote = etims_check(i, s)
    wht, whvat, detail = taxes(s, i["lines"], i["inv_date"], iid) if i["kind"] == "INVOICE" else (C.d(0), C.d(0), [])
    db.execute("""UPDATE ap_invoices SET match=%s, match_status=%s, etims_status=%s, etims_note=%s, wht=%s, whvat=%s WHERE id=%s""",
               (json.dumps({"lines": match, "taxes": detail}, default=str), mstatus, est, enote, wht, whvat, iid))
    return get(iid)


def three_way(i: dict) -> tuple[list, str]:
    o = O.get(i["po_id"])
    cfg = C.settings()
    qt = C.Decimal(str(cfg["qty_tolerance_pct"])) / 100
    pt, pa = C.Decimal(str(cfg["price_tolerance_pct"])) / 100, C.d(cfg["price_tolerance_abs"])
    others = db.fetch_all("SELECT lines FROM ap_invoices WHERE po_id=%s AND id<>%s AND kind='INVOICE' AND status NOT IN ('CANCELLED','REJECTED')", (o["id"], i["id"]))
    billed: dict = {}
    for x in others:
        for l in x["lines"]:
            if l.get("po_line"):
                billed[l["po_line"]] = billed.get(l["po_line"], C.d(0)) + C.d(l["qty"])
    rows, ok = [], True
    for l in i["lines"]:
        if not l.get("po_line"):
            rows.append({"description": l["description"], "result": "NOT ON THE ORDER"})
            ok = False
            continue
        pl = next(x for x in o["lines"] if x["n"] == l["po_line"])
        rec, before = C.d(pl["received"]), billed.get(l["po_line"], C.d(0))
        qty_ok = before + C.d(l["qty"]) <= rec * (1 + qt)
        limit = max(C.d(pl["unit_price"]) * (1 + pt), C.d(pl["unit_price"]) + pa)
        price_ok = C.d(l["unit_price"]) <= limit
        issues = ([] if qty_ok else [f"invoiced {before + C.d(l['qty']):,.2f}, received {rec:,.2f}"]) + \
                 ([] if price_ok else [f"price {C.d(l['unit_price']):,.2f}, ordered at {C.d(pl['unit_price']):,.2f}"])
        ok = ok and qty_ok and price_ok
        rows.append({"po_line": l["po_line"], "description": pl["description"], "ordered": pl["qty"], "received": float(rec), "billed_before": float(before),
                     "qty": l["qty"], "order_price": pl["unit_price"], "price": l["unit_price"], "result": "OK" if not issues else "; ".join(issues)})
    return rows, "MATCHED" if ok else "VARIANCE"


def etims_check(i: dict, s: dict) -> tuple[str, str | None]:
    if s.get("etims_exempt"):
        return "EXEMPT", s["etims_exempt"]
    if not i["etims_no"]:
        return "NOT_FOUND", "No eTIMS invoice number captured"
    from ..etims import core as E
    p = E.purchase(s["pin"] or "", i["etims_no"])
    if not p:
        return "NOT_FOUND", f"KRA holds no eTIMS invoice {i['etims_no']} from {s['pin']} (download purchases from KRA, or ask the supplier)"
    if p.get("used_by") and p["used_by"] != i["inv_no"]:
        return "USED", f"Already claimed by {p['used_by']}"
    if abs(C.d(p["total"]) - C.d(i["total"])) > C.d(C.setting("etims_total_tolerance")):
        return "MISMATCH", f"KRA has {C.d(p['total']):,.2f}, the invoice says {C.d(i['total']):,.2f}"
    return "VALID", f"Signed by KRA {p.get('doc_date') or ''} ({p.get('sdc_id') or ''})"


def blocker(i: dict) -> str | None:
    """Why the invoice cannot be approved or paid, or None."""
    if i["hold"]:
        return f"on hold: {i['hold_reason']}"
    if C.setting("etims_required") and i["kind"] == "INVOICE" and i["etims_status"] not in ("VALID", "EXEMPT"):
        return f"no valid eTIMS invoice ({i['etims_status'].lower().replace('_', ' ')}{': ' + i['etims_note'] if i.get('etims_note') else ''})"
    if i["match_status"] == "VARIANCE":
        return "the three-way match shows differences: correct it, or accept the variance"
    return None


def accept_variance(iid: int, note: str, by) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["match_status"] != "VARIANCE":
        raise HTTPException(400, "Nothing to accept")
    if len((note or "").strip()) < 10:
        raise HTTPException(400, "Explain why the difference is accepted")
    S.not_same(i["created_by"], by, "captured the invoice", "ap_invoice", i["inv_no"])
    db.execute("UPDATE ap_invoices SET match_status='ACCEPTED', variance_note=%s, variance_by=%s WHERE id=%s", (note.strip(), by, iid))
    return get(iid)


def submit(iid: int, by) -> dict:
    by = C.user(by)
    i = refresh(iid)
    if i["status"] != "DRAFT":
        raise HTTPException(409, f"The invoice is {i['status'].lower()}")
    db.execute("UPDATE ap_invoices SET status='SUBMITTED' WHERE id=%s", (iid,))
    return get(iid)


def _post_lines(i: dict) -> list[dict]:
    cfg = C.settings()
    rec = cfg["input_vat_recoverable"]
    sign = 1 if i["kind"] == "INVOICE" else -1
    out = []
    o = O.get(i["po_id"]) if i["po_id"] else None
    for l in i["lines"]:
        net = C.d(C.d(l["qty"]) * C.d(l["unit_price"]))
        vat = C.vat_of(net, l["vat_rate"])
        cost = net if rec else net + vat
        dims = {"department": l.get("department"), "project": l.get("project"), "dim6": l.get("dim6")}
        if o and l.get("po_line"):
            pl = next(x for x in o["lines"] if x["n"] == l["po_line"])
            accrued = C.d(C.d(l["qty"]) * O._cost(pl, rec))             # what the GRN put on goods received not invoiced
            out.append({"account_no": cfg["grni_account"], "debit": accrued * sign if sign > 0 else 0, "credit": accrued if sign < 0 else 0,
                        "memo": f"{i['inv_no']} clears {o['po_no']}"})
            diff = cost - accrued
            if diff:
                out.append({"account_no": pl["account_no"], "debit": max(diff * sign, 0), "credit": max(-diff * sign, 0), "memo": f"{i['inv_no']} price difference", **dims})
        else:
            out.append({"account_no": l["account_no"], "debit": cost if sign > 0 else 0, "credit": cost if sign < 0 else 0, "memo": f"{i['inv_no']} {l['description']}"[:200], **dims})
        if rec and vat:
            out.append({"account_no": cfg["input_vat_account"], "debit": vat if sign > 0 else 0, "credit": vat if sign < 0 else 0, "memo": f"{i['inv_no']} input VAT"})
    tot = C.d(i["total"])
    out.append({"account_no": cfg["payables_account"], "debit": tot if sign < 0 else 0, "credit": tot if sign > 0 else 0,
                "memo": f"{i['supplier_name']} {i['supplier_ref']}"[:200]})
    return out


def approve(iid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    i = refresh(iid)
    if i["status"] != "SUBMITTED":
        raise HTTPException(409, f"The invoice is {i['status'].lower()}")
    why = blocker(i)
    if why:
        raise HTTPException(409, f"{i['inv_no']} cannot be approved: {why}")

    def do():
        sid = f"{i['po_no']}/{i['inv_no']}" if i["po_no"] else i["inv_no"]
        p = P.post_event("payables", sid, 1, "AP_INVOICE" if i["kind"] == "INVOICE" else "AP_CREDIT_NOTE", i["inv_date"], _post_lines(i), by,
                         description=f"{i['inv_no']} {i['supplier_name']} {i['supplier_ref']}"[:300], posting_date=i["inv_date"])
        if i["etims_no"] and i["etims_status"] == "VALID":
            from ..etims import core as E
            E.claim_purchase(i["pin"], i["etims_no"], i["inv_no"])
        db.execute("UPDATE ap_invoices SET status='APPROVED', posting_id=%s, decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s",
                   (p["id"], by, note, iid))
        if i["po_id"]:
            o = O.get(i["po_id"])
            for l in i["lines"]:
                if l.get("po_line"):
                    pl = next(x for x in o["lines"] if x["n"] == l["po_line"])
                    pl["invoiced"] = float(C.d(pl.get("invoiced")) + C.d(l["qty"]))
            db.execute("UPDATE ap_orders SET lines=%s WHERE id=%s", (json.dumps(o["lines"]), o["id"]))
        dms.lock("AP_INVOICE", i["inv_no"])
        out = get(iid)
        if p.get("notes"):
            out["warning"] = "; ".join(p["notes"])
        return out
    return S.gated("ap_invoice", i["inv_no"], by, do, note, maker=i["created_by"], what="captured the invoice", amount=i["total"])


def reject(iid: int, by, note: str) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["status"] not in ("SUBMITTED", "DRAFT"):
        raise HTTPException(409, f"The invoice is {i['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(i["created_by"], by, "captured the invoice", "ap_invoice", i["inv_no"])
    db.execute("UPDATE ap_invoices SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), iid))
    S.reset("ap_invoice", i["inv_no"], by, "rejected")
    return get(iid)


def cancel(iid: int, by, reason: str) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["status"] not in ("DRAFT", "SUBMITTED"):
        raise HTTPException(409, "An approved invoice is not cancelled: enter the supplier's credit note")
    db.execute("UPDATE ap_invoices SET status='CANCELLED', decision_note=%s WHERE id=%s", (f"cancelled by {by}: {reason}", iid))
    return get(iid)


def set_hold(iid: int, hold: bool, reason: str, by) -> dict:
    by = C.user(by)
    if hold and len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why it is held")
    db.execute("UPDATE ap_invoices SET hold=%s, hold_reason=%s WHERE id=%s", (hold, (reason or "").strip() or None if hold else None, iid))
    return get(iid)
