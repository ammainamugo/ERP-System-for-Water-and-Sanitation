"""Purchase orders and goods received notes.

  Order   from an approved requisition (it takes over the requisition's budget reservation) or direct (it reserves its own);
          approved by another person (approval purchase_order, levels by amount); cancelling or closing it short gives back the
          budget not spent.
  GRN     what arrived, line by line, never more than ordered (plus the quantity tolerance); posted at once — Dr the expense or asset
          account of each line, Cr goods received not invoiced — so the cost lands in the month the goods arrived and the budget's
          commitment turns into actual spending. A GRN posted by mistake is reversed (by another person).
The full procurement cycle (tenders, quotations, evaluation, contracts, supplier prequalification) arrives with procurement
(module 11) and builds on these orders.
"""
from __future__ import annotations

import json
from contextvars import ContextVar
from datetime import date

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..budgetctl import core as BC
from ..dms import core as dms
from ..gl import posting as P
from ..perf import periods
from . import common as C
from . import suppliers as SUP

dms.record("PURCHASE_ORDER", "Purchase order", ("payables", "view"), path=lambda r: f"/finance/payables?tab=orders&o={r}")
dms.record("GRN", "Goods received note", ("payables", "view"), path=lambda r: f"/finance/payables?tab=orders&g={r}")


def _cost(line: dict, recoverable: bool) -> C.Decimal:
    """What one unit costs us: the price, plus VAT when it cannot be claimed back."""
    p = C.d(line["unit_price"])
    return p if recoverable else C.d(p * (1 + C.Decimal(str(line.get("vat_rate") or 0)) / 100))


def _lines(raw: list[dict], fy: int) -> list[dict]:
    ls = BC.budget_lines(fy)
    out = []
    for i, l in enumerate(raw or []):
        desc = (l.get("description") or "").strip()
        if not desc:
            continue
        qty, price = C.d(l.get("qty")), C.d(l.get("unit_price"))
        if qty <= 0 or price < 0:
            raise HTTPException(400, f"{desc}: give the quantity and the price")
        code = (l.get("code") or "").strip() or None
        acc = (l.get("account_no") or "").strip() or (P.account_for_budget_line(code) if code else None)
        if not acc:
            raise HTTPException(400, f"{desc}: choose the ledger account (or a vote with an account mapped to it)")
        if not code:
            code = P.budget_lines_of([acc]).get(acc)
        if code and code not in ls:
            raise HTTPException(400, f"{desc}: {code} is not in the approved budget of FY {periods.fy_label(fy)}")
        vat = l.get("vat_rate")
        vat = float(C.setting("vat_rate") if vat in (None, "") else vat)
        out.append({"n": len(out) + 1, "description": desc[:200], "qty": float(qty), "unit": (l.get("unit") or "").strip()[:20] or None,
                    "unit_price": float(price), "vat_rate": vat, "code": code, "account_no": acc, "received": 0.0, "invoiced": 0.0,
                    "department": l.get("department") or None, "project": l.get("project") or None, "dim6": l.get("dim6") or None,
                    "item": (l.get("item") or "").strip().upper() or None})          # v4.29: the stores item, for lines bought into stock
    if not out:
        raise HTTPException(400, "Add at least one line")
    return out


def _totals(lines: list[dict]) -> tuple:
    sub = sum(C.d(C.d(l["qty"]) * C.d(l["unit_price"])) for l in lines)
    vat = sum(C.vat_of(C.d(C.d(l["qty"]) * C.d(l["unit_price"])), l["vat_rate"]) for l in lines)
    return sub, vat, sub + vat


def needs(o: dict, recoverable: bool | None = None) -> dict:
    rec = C.setting("input_vat_recoverable") if recoverable is None else recoverable
    out: dict = {}
    for l in o["lines"]:
        if l.get("code"):
            out[l["code"]] = out.get(l["code"], C.d(0)) + C.d(C.d(l["qty"]) * _cost(l, rec))
    return out


def get(oid: int) -> dict:
    o = db.fetch_one("SELECT o.*, s.name supplier_name, s.code supplier_code FROM ap_orders o JOIN ap_suppliers s ON s.id=o.supplier_id WHERE o.id=%s", (oid,))
    if not o:
        raise HTTPException(404, "Order not found")
    o["grns"] = db.fetch_all("SELECT id, grn_no, received_on, value, status, received_by FROM ap_grns WHERE po_id=%s ORDER BY id", (oid,))
    o["invoices"] = db.fetch_all("SELECT id, inv_no, supplier_ref, total, status FROM ap_invoices WHERE po_id=%s ORDER BY id", (oid,))
    o["commitments"] = BC.commitments_of("PO", o["po_no"])
    o["levels_given"] = S.pending("purchase_order", o["po_no"])
    o["documents"] = dms.count("PURCHASE_ORDER", o["po_no"])
    return o


def by_no(no: str) -> dict:
    r = db.fetch_one("SELECT id FROM ap_orders WHERE po_no=%s", (no,))
    if not r:
        raise HTTPException(404, "Order not found")
    return get(r["id"])


def listing(status: str = "", supplier_id: int | None = None, q: str = "") -> list[dict]:
    return db.fetch_all("""SELECT o.id, o.po_no, o.req_no, o.order_date, o.deliver_by, o.total, o.status, s.name supplier_name, o.created_by
                           FROM ap_orders o JOIN ap_suppliers s ON s.id=o.supplier_id
                           WHERE (%(st)s='' OR o.status=%(st)s) AND (%(s)s::int IS NULL OR o.supplier_id=%(s)s)
                           AND (%(q)s='' OR o.po_no ILIKE %(p)s OR s.name ILIKE %(p)s OR o.req_no ILIKE %(p)s) ORDER BY o.created_at DESC LIMIT 500""",
                        {"st": status, "s": supplier_id, "q": q, "p": f"%{q}%"})


GATES: list = []          # v4.28: fn(req_no, body) -> None or raises; procurement says whether an order may be raised for a requisition


def gate(fn):
    GATES.append(fn)
    return fn


def create(body: dict, by) -> dict:
    """A draft order: from a requisition (its lines, votes and department) or typed. An LPO for goods, an LSO for services."""
    by = C.user(by)
    kind = (body.get("order_kind") or "LPO").upper()
    if kind not in ("LPO", "LSO"):
        raise HTTPException(400, "An order is an LPO (goods) or an LSO (services)")
    s = SUP.get(int(body.get("supplier_id") or 0))
    if s["status"] != "ACTIVE":
        raise HTTPException(400, f"{s['name']} is {s['status'].lower()}")
    req_no = (body.get("req_no") or "").strip() or None
    fy = periods.fy_of(date.today())
    raw = body.get("lines")
    if req_no:
        from ..budgetctl import requisitions as RQ
        r = RQ.by_no(req_no)
        if r["status"] != "APPROVED":
            raise HTTPException(409, f"Requisition {req_no} is {r['status'].lower()}: only an approved one is ordered")
        if db.fetch_one("SELECT po_no FROM ap_orders WHERE req_no=%s AND status NOT IN ('CANCELLED','REJECTED')", (req_no,)):
            raise HTTPException(409, f"Requisition {req_no} already has an order")
        for g in GATES:
            g(req_no, body)
        fy = r["fy"]
        raw = raw or [{"description": l["description"], "qty": l["qty"], "unit": l.get("unit"), "unit_price": l["unit_cost"], "code": l["code"],
                       "account_no": l.get("account_no"), "vat_rate": 0, "department": r.get("dept"), "item": l.get("item")} for l in r["lines"]]
    lines = _lines(raw, fy)
    sub, vat, total = _totals(lines)
    with db.connect() as c:
        no = C.number("PO", c)
        oid = c.execute("""INSERT INTO ap_orders (po_no, supplier_id, req_no, fy, order_date, deliver_by, lines, subtotal, vat, total, notes, created_by,
                                                  order_kind, tender_no)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, s["id"], req_no, fy, body.get("order_date") or date.today(), body.get("deliver_by") or None, json.dumps(lines), sub, vat, total,
                         body.get("notes"), by, kind, body.get("tender_no"))).fetchone()[0]
    return get(oid)


def submit(oid: int, by) -> dict:
    by = C.user(by)
    o = get(oid)
    if o["status"] != "DRAFT":
        raise HTTPException(409, f"The order is {o['status'].lower()}")
    db.execute("UPDATE ap_orders SET status='SUBMITTED' WHERE id=%s", (oid,))
    return get(oid)


def approve(oid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    o = get(oid)
    if o["status"] != "SUBMITTED":
        raise HTTPException(409, f"The order is {o['status'].lower()}")

    def do():
        n = needs(o)
        if n:
            if o["req_no"]:
                BC.transfer("REQ", o["req_no"], "PO", o["po_no"], o["fy"], n, by, consume=("payables", o["po_no"]))
            else:
                BC.reserve("PO", o["po_no"], o["fy"], n, by, stage="COMMIT", consume=("payables", o["po_no"]), note=o["supplier_name"][:80])
        db.execute("UPDATE ap_orders SET status='APPROVED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, oid))
        if o["req_no"]:
            _req_ordered(o["req_no"])
        return get(oid)
    return S.gated("purchase_order", o["po_no"], by, do, note, maker=o["created_by"], what="raised the order", amount=o["total"])


def _req_ordered(req_no: str):
    from ..budgetctl import requisitions as RQ
    RQ.mark_ordered(req_no)


def reject(oid: int, by, note: str) -> dict:
    by = C.user(by)
    o = get(oid)
    if o["status"] != "SUBMITTED":
        raise HTTPException(409, f"The order is {o['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(o["created_by"], by, "raised the order", "purchase_order", o["po_no"])
    db.execute("UPDATE ap_orders SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), oid))
    S.reset("purchase_order", o["po_no"], by, "rejected")
    return get(oid)


def cancel(oid: int, by, reason: str) -> dict:
    """Cancel an order nothing was received on, or close one short: the budget not spent goes back."""
    by = C.user(by)
    o = get(oid)
    if len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why")
    if o["status"] in ("DRAFT", "SUBMITTED", "APPROVED") and not any(g["status"] == "POSTED" for g in o["grns"]):
        new = "CANCELLED"
    elif o["status"] in ("PARTLY_RECEIVED", "RECEIVED", "APPROVED"):
        new = "CLOSED"
    else:
        raise HTTPException(409, f"The order is {o['status'].lower()}")
    released = BC.release("PO", o["po_no"], by, f"order {new.lower()}: {reason}") if o["status"] not in ("DRAFT", "SUBMITTED") else 0
    db.execute("UPDATE ap_orders SET status=%s, decision_note=coalesce(decision_note || '; ', '') || %s WHERE id=%s", (new, f"{new.lower()} by {by}: {reason}", oid))
    S.reset("purchase_order", o["po_no"], by, new.lower())
    out = get(oid)
    out["released"] = released
    return out


# ------------------------------------------------------------------------------------------------ goods received
# v4.29: inventory says which lines may be received here. Goods for the stores are received there, inspected and accepted by a
# committee first; it calls receive() with FOR_STORES set. fn(order, [(line, qty)]) -> None or raises.
RECEIVE_GATES: list = []
FOR_STORES: ContextVar[bool] = ContextVar("payables_for_stores", default=False)
# fn(grn) -> callable to run once the reversal is posted (or None); raises to refuse (stock already issued)
REVERSE_HOOKS: list = []


def receive(oid: int, body: dict, by) -> dict:
    by = C.user(by)
    o = get(oid)
    if o["status"] not in ("APPROVED", "PARTLY_RECEIVED"):
        raise HTTPException(409, "Goods are received only against an approved order")
    tol = C.Decimal(str(C.setting("qty_tolerance_pct"))) / 100
    rec = C.setting("input_vat_recoverable")
    on = date.fromisoformat(str(body.get("received_on") or date.today())[:10])
    by_n = {l["n"]: l for l in o["lines"]}
    got, post_lines, value = [], [], C.d(0)
    spent: dict = {}
    for x in body.get("lines") or []:
        n, qty = int(x.get("n") or 0), C.d(x.get("qty"))
        if qty <= 0:
            continue
        l = by_n.get(n)
        if not l:
            raise HTTPException(400, f"Line {n} is not on the order")
        left = C.d(l["qty"]) * (1 + tol) - C.d(l["received"])
        if qty > left:
            raise HTTPException(400, f"Line {n} ({l['description']}): {C.d(l['qty']) - C.d(l['received']):,.2f} still to come; {qty:,.2f} is more than ordered")
        v = C.d(qty * _cost(l, rec))
        got.append({"n": n, "qty": float(qty), "value": float(v), "note": (x.get("note") or "").strip() or None})
        post_lines.append({"account_no": l["account_no"], "debit": v, "credit": 0, "memo": f"{o['po_no']} {l['description']}"[:200],
                           "department": l.get("department"), "project": l.get("project"), "dim6": l.get("dim6")})
        if rec and l["vat_rate"]:
            iv = C.vat_of(C.d(qty * C.d(l["unit_price"])), l["vat_rate"])
            post_lines.append({"account_no": C.setting("input_vat_account"), "debit": iv, "credit": 0, "memo": f"{o['po_no']} input VAT"})
            v += iv
        value += v
        if l.get("code"):
            spent[l["code"]] = spent.get(l["code"], C.d(0)) + C.d(qty * _cost(l, rec))
        l["received"] = float(C.d(l["received"]) + qty)
    if not got:
        raise HTTPException(400, "Enter what arrived")
    for g in RECEIVE_GATES:
        g(o, [(by_n[x["n"]], x["qty"]) for x in got])
    post_lines.append({"account_no": C.setting("grni_account"), "debit": 0, "credit": value, "memo": f"{o['po_no']} received, not invoiced"})
    with db.connect() as c:
        grn_no = C.number("GRN", c)
    p = P.post_event("payables", f"{o['po_no']}/{grn_no}", 1, "AP_GRN", on, post_lines, by, description=f"{grn_no} for {o['po_no']} ({o['supplier_name']})"[:300],
                     posting_date=on)
    all_in = all(C.d(l["received"]) >= C.d(l["qty"]) for l in o["lines"])
    with db.connect() as c:
        gid = c.execute("""INSERT INTO ap_grns (grn_no, po_id, received_on, lines, value, delivery_note, posting_id, received_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (grn_no, oid, on, json.dumps(got), value, body.get("delivery_note"), p["id"], by)).fetchone()[0]
        c.execute("UPDATE ap_orders SET lines=%s, status=%s WHERE id=%s", (json.dumps(o["lines"]), "RECEIVED" if all_in else "PARTLY_RECEIVED", oid))
    for code, amt in spent.items():
        try:
            BC.consume("PO", o["po_no"], code, amt, by)
        except HTTPException:
            pass
    out = get(oid)
    out["grn"] = {"id": gid, "grn_no": grn_no, "value": value, "notes": p.get("notes")}
    return out


def reverse_grn(gid: int, by, reason: str) -> dict:
    by = C.user(by)
    g = db.fetch_one("SELECT * FROM ap_grns WHERE id=%s", (gid,))
    if not g or g["status"] != "POSTED":
        raise HTTPException(409, "Only a posted GRN is reversed")
    if not (reason or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(g["received_by"], by, "received the goods", "grn_reverse", g["grn_no"])
    o = get(g["po_id"])
    if any(i["status"] not in ("CANCELLED", "REJECTED", "DRAFT") for i in o["invoices"]):
        raise HTTPException(409, "The order has invoices against it: cancel them first")
    after = [h(g) for h in REVERSE_HOOKS]
    P.reverse(g["posting_id"], by, reason)
    for f in after:
        if f:
            f(by)
    by_n = {l["n"]: l for l in o["lines"]}
    back: dict = {}
    for x in g["lines"]:
        l = by_n[x["n"]]
        l["received"] = float(C.d(l["received"]) - C.d(x["qty"]))
        if l.get("code"):
            back[l["code"]] = back.get(l["code"], C.d(0)) + C.d(C.d(x["qty"]) * _cost(l, C.setting("input_vat_recoverable")))
    for code, amt in back.items():                     # the order's commitment is open again for what came back
        try:
            BC.consume("PO", o["po_no"], code, -amt, by)
        except HTTPException:
            pass
    any_in = any(C.d(l["received"]) > 0 for l in o["lines"])
    with db.connect() as c:
        c.execute("UPDATE ap_grns SET status='REVERSED', reversed_by=%s, reversed_at=now() WHERE id=%s", (by, gid))
        c.execute("UPDATE ap_orders SET lines=%s, status=%s WHERE id=%s", (json.dumps(o["lines"]), "PARTLY_RECEIVED" if any_in else "APPROVED", o["id"]))
    return get(o["id"])


# ------------------------------------------------------------------------------------------------ services (v4.29)
def grn(gid: int) -> dict:
    """A goods received note as posted: its lines with the value each put on the ledger, and its posting."""
    g = db.fetch_one("SELECT * FROM ap_grns WHERE id=%s", (gid,))
    if not g:
        raise HTTPException(404, "No such GRN")
    return g


def stock_lines_due(account_no: str) -> list[dict]:
    """Approved orders with lines bought into the stores (charged to the inventory account) still to arrive."""
    out = []
    for o in db.fetch_all("""SELECT o.id, o.po_no, o.order_date, o.status, o.lines, s.name supplier_name FROM ap_orders o
                             JOIN ap_suppliers s ON s.id=o.supplier_id WHERE o.status IN ('APPROVED','PARTLY_RECEIVED') ORDER BY o.id DESC"""):
        ls = [{**l, "due": float(C.d(l["qty"]) - C.d(l["received"]))} for l in o["lines"]
              if l.get("account_no") == account_no and C.d(l["qty"]) > C.d(l["received"])]
        if ls:
            out.append({"id": o["id"], "po_no": o["po_no"], "order_date": o["order_date"], "status": o["status"], "supplier_name": o["supplier_name"],
                        "lines": ls})
    return out


def on_order(account_no: str) -> dict:
    """{item: quantity ordered and not yet received} for stock lines."""
    out: dict = {}
    for o in stock_lines_due(account_no):
        for l in o["lines"]:
            if l.get("item"):
                out[l["item"]] = out.get(l["item"], 0.0) + l["due"]
    return out
