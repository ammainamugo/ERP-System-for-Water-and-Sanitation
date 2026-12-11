"""Sundry invoices, credit notes and interest notes.

  invoice      raised by one person, approved by another (approval ar_invoice); posting Dr the debtor control (sundry or staff), Cr
               the item's income account and output VAT; signed by KRA eTIMS through the source AR_INVOICE (item key AR:<item>)
  credit note  against one invoice (never more than is left of it), approved the same way; posted the other way round, used
               against its invoice at once, and signed as an eTIMS credit note carrying the original (source AR_NOTE)
  interest     made by the monthly interest run where the contract allows it (interest.py); no VAT; not an eTIMS supply
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..etims import core as etims
from ..gl import posting as P
from ..perf import periods
from . import common as C
from . import debtors as D

dms.record("AR_INVOICE", "Sundry invoice", ("receivables", "view"), path=lambda r: f"/finance/receivables?tab=invoices&i={r}")


def items(all_: bool = False) -> list[dict]:
    return db.fetch_all("SELECT * FROM ar_items WHERE %s OR active ORDER BY label", (all_,))


def save_item(body: dict, by) -> dict:
    by = C.user(by)
    code = (body.get("code") or "").strip().upper()
    if not code or not body.get("label") or not body.get("account_no"):
        raise HTTPException(400, "Code, label and income account")
    from ..gl import coa
    if coa.account(body["account_no"])["class"] != "INCOME":
        raise HTTPException(400, f"{body['account_no']} is not an income account")
    db.execute("""INSERT INTO ar_items (code, label, account_no, vat_rate, active, updated_by) VALUES (%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET label=EXCLUDED.label, account_no=EXCLUDED.account_no, vat_rate=EXCLUDED.vat_rate, active=EXCLUDED.active,
                  updated_by=EXCLUDED.updated_by, updated_at=now()""", (code, body["label"], body["account_no"], float(body.get("vat_rate") or 0), bool(body.get("active", True)), by))
    return db.fetch_one("SELECT * FROM ar_items WHERE code=%s", (code,))


def allocated(iid: int, as_at: date | None = None) -> C.Decimal:
    r = db.fetch_one("""SELECT coalesce(sum(amount),0) s FROM ar_allocations WHERE invoice_id=%s AND status='ACTIVE' AND (%s::date IS NULL OR alloc_date <= %s)""",
                     (iid, as_at, as_at))
    return C.d(r["s"])


def get(iid: int) -> dict:
    i = db.fetch_one("SELECT i.*, x.name debtor_name, x.code debtor_code, x.kind debtor_kind FROM ar_invoices i JOIN ar_debtors x ON x.id=i.debtor_id WHERE i.id=%s", (iid,))
    if not i:
        raise HTTPException(404, "Invoice not found")
    if i["kind"] == "CREDIT_NOTE":
        used = db.fetch_one("SELECT coalesce(sum(amount),0) s FROM ar_allocations WHERE credit_id=%s AND status='ACTIVE'", (iid,))["s"]
        i["outstanding"] = -(C.d(i["total"]) - C.d(used))
    else:
        i["outstanding"] = C.d(i["total"]) - allocated(iid)
    i["allocations"] = db.fetch_all("""SELECT a.*, r.receipt_no, c.inv_no credit_no FROM ar_allocations a LEFT JOIN ar_receipts r ON r.id=a.receipt_id
                                       LEFT JOIN ar_invoices c ON c.id=a.credit_id WHERE (a.invoice_id=%s OR a.credit_id=%s) AND a.status='ACTIVE' ORDER BY a.alloc_date""", (iid, iid))
    i["etims"] = etims.signature("AR_NOTE" if i["kind"] == "CREDIT_NOTE" else "AR_INVOICE", i["inv_no"]) if i["kind"] != "INTEREST" else None
    i["levels_given"] = S.pending("ar_invoice", i["inv_no"])
    i["original_no"] = db.fetch_one("SELECT inv_no FROM ar_invoices WHERE id=%s", (i["original_id"],))["inv_no"] if i["original_id"] else None
    return i


def by_no(no: str) -> dict:
    r = db.fetch_one("SELECT id FROM ar_invoices WHERE inv_no=%s", (no,))
    if not r:
        raise HTTPException(404, "Invoice not found")
    return get(r["id"])


def listing(status: str = "", debtor_id: int | None = None, q: str = "", kind: str = "") -> list[dict]:
    return db.fetch_all("""SELECT i.id, i.inv_no, i.kind, i.inv_date, i.due_date, i.fy, i.reference, i.description, i.total, i.status, x.name debtor_name, x.id debtor_id,
                                  CASE WHEN i.kind='CREDIT_NOTE' THEN 0 ELSE i.total - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.invoice_id=i.id AND a.status='ACTIVE'),0) END outstanding
                           FROM ar_invoices i JOIN ar_debtors x ON x.id=i.debtor_id
                           WHERE (%(st)s='' OR i.status=%(st)s OR (%(st)s='OPEN' AND i.status IN ('APPROVED','PARTLY_PAID'))) AND (%(d)s::int IS NULL OR i.debtor_id=%(d)s)
                             AND (%(k)s='' OR i.kind=%(k)s) AND (%(q)s='' OR i.inv_no ILIKE %(p)s OR x.name ILIKE %(p)s OR i.reference ILIKE %(p)s OR i.description ILIKE %(p)s)
                           ORDER BY i.inv_date DESC, i.id DESC LIMIT 1000""", {"st": status, "d": debtor_id, "k": kind, "q": q, "p": f"%{q}%"})


def _lines(raw: list[dict]) -> list[dict]:
    its = {i["code"]: i for i in items(True)}
    out = []
    for l in raw or []:
        it = its.get((l.get("item") or "OTHER").upper())
        if not it:
            raise HTTPException(400, f"Unknown item {l.get('item')}")
        desc = (l.get("description") or it["label"]).strip()
        qty, price = C.d(l.get("qty") or 1), C.d(l.get("unit_price"))
        if qty <= 0 or price <= 0:
            raise HTTPException(400, f"{desc}: quantity and price")
        vat = float(it["vat_rate"] if l.get("vat_rate") in (None, "") else l["vat_rate"])
        out.append({"item": it["code"], "description": desc[:200], "qty": float(qty), "unit_price": float(price), "vat_rate": vat,
                    "account_no": (l.get("account_no") or "").strip() or it["account_no"], "department": l.get("department") or None, "project": l.get("project") or None})
    if not out:
        raise HTTPException(400, "Add at least one line")
    return out


def _totals(lines):
    sub = sum(C.d(C.d(l["qty"]) * C.d(l["unit_price"])) for l in lines)
    vat = sum(C.d(C.d(C.d(l["qty"]) * C.d(l["unit_price"])) * C.d(l["vat_rate"]) / 100) for l in lines)
    return sub, vat, sub + vat


def create(body: dict, by, kind: str = "INVOICE") -> dict:
    by = C.user(by)
    x = D.get(int(body.get("debtor_id") or 0))
    if x["status"] == "INACTIVE":
        raise HTTPException(400, f"{x['name']} is inactive")
    orig = None
    if kind == "CREDIT_NOTE":
        orig = get(int(body.get("original_id") or 0))
        if orig["debtor_id"] != x["id"] or orig["kind"] == "CREDIT_NOTE" or orig["status"] not in ("APPROVED", "PARTLY_PAID", "PAID"):
            raise HTTPException(400, "A credit note is against an approved invoice of the same debtor")
        if len((body.get("description") or "").strip()) < 5:
            raise HTTPException(400, "Say why the credit note is raised")
    on = date.fromisoformat(str(body.get("inv_date") or date.today())[:10])
    lines = _lines(body.get("lines"))
    sub, vat, total = _totals(lines)
    if kind == "CREDIT_NOTE":
        pending = db.fetch_one("SELECT coalesce(sum(total),0) s FROM ar_invoices WHERE original_id=%s AND kind='CREDIT_NOTE' AND status IN ('DRAFT','SUBMITTED')", (orig["id"],))["s"]
        if total > orig["outstanding"] - C.d(pending):
            raise HTTPException(400, f"{orig['inv_no']} has {orig['outstanding']:,.2f} left: a credit note cannot be more (refund a paid invoice instead)")
    due = date.fromisoformat(str(body["due_date"])[:10]) if body.get("due_date") else on + timedelta(days=x["terms_days"])
    with db.connect() as c:
        no = C.number({"INVOICE": "SI", "CREDIT_NOTE": "SC", "INTEREST": "INT"}[kind], c)
        iid = c.execute("""INSERT INTO ar_invoices (inv_no, debtor_id, kind, inv_date, due_date, fy, reference, description, lines, subtotal, vat, total, original_id, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, x["id"], kind, on, due, periods.fy_of(on), (body.get("reference") or "").strip() or None, (body.get("description") or "").strip() or None,
                         json.dumps(lines), sub, vat, total, orig["id"] if orig else None, by)).fetchone()[0]
    return get(iid)


def submit(iid: int, by) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["status"] != "DRAFT":
        raise HTTPException(409, f"The invoice is {i['status'].lower()}")
    db.execute("UPDATE ar_invoices SET status='SUBMITTED' WHERE id=%s", (iid,))
    return get(iid)


def _post(i: dict, by: str) -> int:
    x = D.get(i["debtor_id"])
    sign = -1 if i["kind"] == "CREDIT_NOTE" else 1
    ctrl = D.control_account(x)
    lines = [{"account_no": ctrl, "debit": C.d(i["total"]) if sign > 0 else 0, "credit": C.d(i["total"]) if sign < 0 else 0, "memo": f"{i['inv_no']} {x['name']}"[:200]}]
    for l in i["lines"]:
        net = C.d(C.d(l["qty"]) * C.d(l["unit_price"]))
        lines.append({"account_no": l["account_no"], "debit": net if sign < 0 else 0, "credit": net if sign > 0 else 0, "memo": f"{i['inv_no']} {l['description']}"[:200],
                      "department": l.get("department"), "project": l.get("project")})
    if C.d(i["vat"]):
        lines.append({"account_no": C.setting("output_vat_account"), "debit": C.d(i["vat"]) if sign < 0 else 0, "credit": C.d(i["vat"]) if sign > 0 else 0,
                      "memo": f"{i['inv_no']} output VAT"})
    p = P.post_event("receivables", i["inv_no"], 1, {"INVOICE": "AR_INVOICE", "CREDIT_NOTE": "AR_CREDIT_NOTE", "INTEREST": "AR_INTEREST"}[i["kind"]], i["inv_date"],
                     lines, by, description=f"{i['inv_no']} {x['name']}"[:300], posting_date=i["inv_date"])
    return p["id"]


def approve(iid: int, by, note: str | None = None, system: bool = False) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["status"] != ("DRAFT" if system else "SUBMITTED"):
        raise HTTPException(409, f"The invoice is {i['status'].lower()}")

    def do():
        pid = _post(i, by)
        db.execute("UPDATE ar_invoices SET status='APPROVED', posting_id=%s, decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (pid, by, note, iid))
        if i["kind"] == "CREDIT_NOTE":
            from . import receipts as R
            R.use_credit(iid, i["original_id"], by)
        return get(iid)
    if system:
        return do()
    return S.gated("ar_invoice", i["inv_no"], by, do, note, maker=i["created_by"], what="raised the invoice", amount=i["total"])


def reject(iid: int, by, note: str) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["status"] != "SUBMITTED":
        raise HTTPException(409, f"The invoice is {i['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(i["created_by"], by, "raised the invoice", "ar_invoice", i["inv_no"])
    db.execute("UPDATE ar_invoices SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), iid))
    S.reset("ar_invoice", i["inv_no"], by, "rejected")
    return get(iid)


def cancel(iid: int, by, reason: str) -> dict:
    by = C.user(by)
    i = get(iid)
    if i["status"] not in ("DRAFT", "SUBMITTED"):
        raise HTTPException(409, "An approved invoice is corrected with a credit note")
    db.execute("UPDATE ar_invoices SET status='CANCELLED', decision_note=%s WHERE id=%s", (f"cancelled by {by}: {reason}", iid))
    return get(iid)


def refresh_status(iid: int, conn=None):
    sql = """UPDATE ar_invoices i SET status = CASE WHEN x.s >= i.total THEN 'PAID' WHEN x.s > 0 THEN 'PARTLY_PAID' ELSE 'APPROVED' END
             FROM (SELECT coalesce(sum(amount),0) s FROM ar_allocations WHERE invoice_id=%s AND status='ACTIVE') x
             WHERE i.id=%s AND i.kind <> 'CREDIT_NOTE' AND i.status IN ('APPROVED','PARTLY_PAID','PAID')"""
    if conn is not None:
        conn.execute(sql, (iid, iid))
    else:
        db.execute(sql, (iid, iid))


# ------------------------------------------------------------------------------------------------ KRA eTIMS
def _etims_lines(i: dict) -> list[dict]:
    return [{"item_key": f"AR:{l['item']}", "name": l["description"], "qty": l["qty"], "price": l["unit_price"],
             "amount": float(C.d(C.d(l["qty"]) * C.d(l["unit_price"])) * (1 + C.d(l["vat_rate"]) / 100))} for l in i["lines"]]


@etims.source("AR_INVOICE", "Sundry invoices (receivables)")
def _feed_invoices(cursor: str | None, start: date, limit: int):
    rows = db.fetch_all("""SELECT i.*, x.pin, x.name FROM ar_invoices i JOIN ar_debtors x ON x.id=i.debtor_id WHERE i.id > %s AND i.kind='INVOICE'
                           AND i.status IN ('APPROVED','PARTLY_PAID','PAID') AND i.inv_date >= %s ORDER BY i.id LIMIT %s""", (int(cursor or 0), start, limit))
    out = [{"ref": r["inv_no"], "kind": "SALE", "channel": "OSCU", "date": r["inv_date"], "acc_no": None, "cust_pin": r["pin"], "cust_name": r["name"],
            "lines": _etims_lines(r)} for r in rows]
    return out, str(rows[-1]["id"]) if rows else cursor


@etims.source("AR_NOTE", "Sundry credit notes (receivables)")
def _feed_notes(cursor: str | None, start: date, limit: int):
    rows = db.fetch_all("""SELECT i.*, x.pin, x.name, o.inv_no orig FROM ar_invoices i JOIN ar_debtors x ON x.id=i.debtor_id JOIN ar_invoices o ON o.id=i.original_id
                           WHERE i.id > %s AND i.kind='CREDIT_NOTE' AND i.status IN ('APPROVED','PARTLY_PAID','PAID') AND i.inv_date >= %s ORDER BY i.id LIMIT %s""",
                        (int(cursor or 0), start, limit))
    out = [{"ref": r["inv_no"], "kind": "CREDIT_NOTE", "channel": "OSCU", "date": r["inv_date"], "acc_no": None, "cust_pin": r["pin"], "cust_name": r["name"],
            "lines": _etims_lines(r), "original": ("AR_INVOICE", r["orig"])} for r in rows]
    return out, str(rows[-1]["id"]) if rows else cursor
