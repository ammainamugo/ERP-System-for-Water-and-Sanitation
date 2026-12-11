"""Receipts and allocation.

A receipt is posted at once (Dr the cash account's ledger account, Cr the debtor control) with a cash book entry for the bank
statement to match, and used against the debtor's invoices: the ones named, else the oldest first; anything left stays on account
and is used by the next invoice when someone allocates it. Every allocation carries the receipt's date, so the ageing at any earlier
date sees exactly what was owed then. A bank or M-Pesa reference is never receipted twice. Reversing a receipt (a bounced cheque)
undoes its allocations and needs a second person (approval ar_receipt_reverse).
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..cash import accounts as CA
from ..cash import book as CB
from ..gl import posting as P
from . import common as C
from . import debtors as D
from . import invoices as I


def get(rid: int) -> dict:
    r = db.fetch_one("SELECT r.*, x.name debtor_name, x.code debtor_code FROM ar_receipts r JOIN ar_debtors x ON x.id=r.debtor_id WHERE r.id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Receipt not found")
    r["allocations"] = db.fetch_all("""SELECT a.*, i.inv_no FROM ar_allocations a JOIN ar_invoices i ON i.id=a.invoice_id WHERE a.receipt_id=%s ORDER BY a.id""", (rid,))
    r["unallocated"] = C.d(r["amount"]) - sum((C.d(a["amount"]) for a in r["allocations"] if a["status"] == "ACTIVE"), C.d(0)) if r["status"] == "POSTED" else C.d(0)
    return r


def listing(debtor_id: int | None = None, q: str = "") -> list[dict]:
    return db.fetch_all("""SELECT r.*, x.name debtor_name,
                                  r.amount - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.receipt_id=r.id AND a.status='ACTIVE'),0) unallocated
                           FROM ar_receipts r JOIN ar_debtors x ON x.id=r.debtor_id WHERE (%(d)s::int IS NULL OR r.debtor_id=%(d)s)
                           AND (%(q)s='' OR r.receipt_no ILIKE %(p)s OR r.ref ILIKE %(p)s OR x.name ILIKE %(p)s) ORDER BY r.receipt_date DESC, r.id DESC LIMIT 1000""",
                        {"d": debtor_id, "q": q, "p": f"%{q}%"})


def _open_invoices(debtor_id: int, conn) -> list:
    return conn.execute("""SELECT i.id, i.total - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.invoice_id=i.id AND a.status='ACTIVE'),0) left
                           FROM ar_invoices i WHERE i.debtor_id=%s AND i.kind <> 'CREDIT_NOTE' AND i.status IN ('APPROVED','PARTLY_PAID')
                           ORDER BY i.due_date, i.id FOR UPDATE""", (debtor_id,)).fetchall()


def _allocate(conn, rid: int, debtor_id: int, amount: C.Decimal, when: date, by: str, wanted: list[dict] | None = None) -> C.Decimal:
    """Use `amount` of a receipt against invoices (the ones named, else oldest due first). Returns what is left."""
    left = amount
    opens = {r[0]: C.d(r[1]) for r in _open_invoices(debtor_id, conn)}
    order = [(int(w["invoice_id"]), C.d(w.get("amount"))) for w in wanted] if wanted else [(k, None) for k in opens]
    for iid, want in order:
        if left <= 0:
            break
        if iid not in opens:
            raise HTTPException(400, f"Invoice {iid} is not open for this debtor")
        take = min(left, opens[iid], want if want else opens[iid])
        if take <= 0:
            continue
        conn.execute("INSERT INTO ar_allocations (receipt_id, invoice_id, amount, alloc_date, created_by) VALUES (%s,%s,%s,%s,%s)", (rid, iid, take, when, by))
        I.refresh_status(iid, conn)
        left -= take
    return left


def receive(body: dict, by) -> dict:
    by = C.user(by)
    x = D.get(int(body.get("debtor_id") or 0))
    amt = C.d(body.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "The amount")
    method = (body.get("method") or "BANK").upper()
    if method not in ("BANK", "MPESA", "CHEQUE", "CASH"):
        raise HTTPException(400, "Method: BANK, MPESA, CHEQUE or CASH (payroll recoveries come from payroll)")
    ref = (body.get("ref") or "").strip() or None
    if method in ("BANK", "MPESA", "CHEQUE") and not ref:
        raise HTTPException(400, "The bank, M-Pesa or cheque reference")
    acc = CA.get(int(body.get("cash_account") or 0))
    on = date.fromisoformat(str(body.get("receipt_date") or date.today())[:10])
    try:
        with db.connect() as c:
            no = C.number("RC", c)
            rid = c.execute("""INSERT INTO ar_receipts (receipt_no, debtor_id, receipt_date, amount, method, cash_account, ref, created_by)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (no, x["id"], on, amt, method, acc["id"], ref, by)).fetchone()[0]
            _allocate(c, rid, x["id"], amt, on, by, body.get("allocations"))
    except Exception as e:  # noqa: BLE001
        if "ux_ar_rec_ref" in str(e):
            raise HTTPException(409, f"{method.lower()} reference {ref} is already receipted") from None
        raise
    p = P.post_event("receivables", no, 1, "AR_RECEIPT", on, [
        {"account_no": acc["gl_account_no"], "debit": amt, "credit": 0, "memo": f"{no} {x['name']} {ref or ''}"[:200]},
        {"account_no": D.control_account(x), "debit": 0, "credit": amt, "memo": f"{no} {x['name']}"[:200]}], by, description=f"Receipt {no} from {x['name']}"[:300],
        posting_date=on)
    e = CB.insert(acc["id"], on, amt, "RECEIPT", "RECEIVABLES", no, by, ref=(ref or no)[:60], description=f"Receipt {no}", counterparty=x["name"],
                  gl_account_no=D.control_account(x), posting_id=p["id"])
    db.execute("UPDATE ar_receipts SET posting_id=%s, cash_entry_id=%s WHERE id=%s", (p["id"], e["id"], rid))
    return get(rid)


def withholding_credit(inv_no: str, amount, cert_no: str, on: date, account_no: str, by) -> dict:
    """v4.26: a customer (the county, a ministry) paid an invoice less the VAT it withheld and sent a withholding VAT certificate.
    The certificate settles that much of the invoice: Dr VAT withheld by customers (claimed in our VAT return), Cr the debtors
    account; an OFFSET receipt carrying the certificate number, used against that invoice."""
    by = C.user(by)
    i = db.fetch_one("SELECT id, debtor_id, inv_no FROM ar_invoices WHERE inv_no=%s AND kind='INVOICE'", (inv_no,))
    if not i:
        raise HTTPException(404, f"No receivables invoice {inv_no}")
    x = D.get(i["debtor_id"])
    amt = C.d(amount)
    if amt <= 0:
        raise HTTPException(400, "The amount withheld")
    if db.fetch_one("SELECT 1 FROM ar_receipts WHERE method='OFFSET' AND upper(ref)=upper(%s) AND status='POSTED'", (cert_no,)):
        raise HTTPException(409, f"Certificate {cert_no} is already used")
    with db.connect() as c:
        no = C.number("RC", c)
        rid = c.execute("""INSERT INTO ar_receipts (receipt_no, debtor_id, receipt_date, amount, method, ref, created_by)
                           VALUES (%s,%s,%s,%s,'OFFSET',%s,%s) RETURNING id""", (no, x["id"], on, amt, cert_no, by)).fetchone()[0]
        left = _allocate(c, rid, x["id"], amt, on, by, [{"invoice_id": i["id"], "amount": amt}])
        if left > 0:
            raise HTTPException(400, f"Invoice {inv_no} has less than {amt:,.2f} outstanding")
    p = P.post_event("receivables", no, 1, "AR_WHVAT", on, [
        {"account_no": account_no, "debit": amt, "credit": 0, "memo": f"{cert_no} {x['name']}"[:200]},
        {"account_no": D.control_account(x), "debit": 0, "credit": amt, "memo": f"{no} VAT withheld on {inv_no}"[:200]}], by,
        description=f"VAT withheld by {x['name']} on {inv_no} (certificate {cert_no})"[:300], posting_date=on)
    db.execute("UPDATE ar_receipts SET posting_id=%s WHERE id=%s", (p["id"], rid))
    return {**get(rid), "debtor_pin": x.get("pin"), "debtor_name": x["name"]}


def allocate(rid: int, body: dict, by) -> dict:
    """Use what is left of a receipt (on account) against invoices."""
    by = C.user(by)
    r = get(rid)
    if r["status"] != "POSTED" or r["unallocated"] <= 0:
        raise HTTPException(409, "Nothing left on this receipt")
    with db.connect() as c:
        _allocate(c, rid, r["debtor_id"], r["unallocated"], r["receipt_date"], by, body.get("allocations"))
    return get(rid)


def use_credit(cid: int, invoice_id: int, by: str):
    """An approved credit note is used against its invoice, dated with the credit note."""
    cn = I.get(cid)
    with db.connect() as c:
        left = dict(((r[0], C.d(r[1])) for r in _open_invoices(cn["debtor_id"], c))).get(invoice_id, C.d(0))
        take = min(C.d(cn["total"]), left)
        if take > 0:
            c.execute("INSERT INTO ar_allocations (credit_id, invoice_id, amount, alloc_date, created_by) VALUES (%s,%s,%s,%s,%s)", (cid, invoice_id, take, cn["inv_date"], by))
            I.refresh_status(invoice_id, c)


def reverse(rid: int, by, reason: str) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "POSTED":
        raise HTTPException(409, "Already reversed")
    if len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why (a bounced cheque, a wrong debtor …)")
    S.not_same(r["created_by"], by, "entered the receipt", "ar_receipt_reverse", r["receipt_no"])
    rev = P.reverse(r["posting_id"], by, reason.strip()) if r["posting_id"] else {}
    if r["cash_entry_id"]:                         # the money going back out: its own cash book line, for the bank's return to match
        CB.insert(r["cash_account"], date.today(), -C.d(r["amount"]), "OTHER_OUT", "RECEIVABLES", f"{r['receipt_no']}/R", by, ref=(r["ref"] or r["receipt_no"])[:60],
                  description=f"Receipt {r['receipt_no']} reversed: {reason.strip()}"[:200], counterparty=r["debtor_name"], gl_account_no=None, posting_id=rev.get("id"))
    with db.connect() as c:
        ids = [a[0] for a in c.execute("UPDATE ar_allocations SET status='UNDONE' WHERE receipt_id=%s AND status='ACTIVE' RETURNING invoice_id", (rid,)).fetchall()]
        c.execute("UPDATE ar_receipts SET status='REVERSED', reversed_by=%s, reversed_at=now(), reverse_reason=%s WHERE id=%s", (by, reason.strip(), rid))
        for iid in set(ids):
            I.refresh_status(iid, c)
    return get(rid)
