"""Transfers between the organisation's own cash accounts (sweeps, petty cash top-ups, M-Pesa to bank): asked for by one
person, carried out by another. Carrying it out writes both cash book entries and posts Dr the receiving account, Cr the paying
one (nothing is posted when both sit in the same ledger account)."""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..gl import posting as P
from . import accounts as A
from . import book as B


def get(tid: int) -> dict:
    t = db.fetch_one("""SELECT t.*, f.code from_code, f.name from_name, o.code to_code, o.name to_name FROM cash_transfers t
                        JOIN cash_accounts f ON f.id=t.from_account JOIN cash_accounts o ON o.id=t.to_account WHERE t.id=%s""", (tid,))
    if not t:
        raise HTTPException(404, "Transfer not found")
    t["levels_given"] = S.pending("cash_transfer", t["transfer_no"])
    return t


def listing(status: str = "") -> list[dict]:
    return db.fetch_all("""SELECT t.*, f.code from_code, o.code to_code FROM cash_transfers t JOIN cash_accounts f ON f.id=t.from_account
                           JOIN cash_accounts o ON o.id=t.to_account WHERE (%s='' OR t.status=%s) ORDER BY t.requested_at DESC LIMIT 300""",
                        (status, status))


def request(body: dict, by) -> dict:
    by = A.user(by)
    try:
        fa, ta = int(body.get("from_account")), int(body.get("to_account"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Choose the two accounts") from None
    if fa == ta:
        raise HTTPException(400, "Choose two different accounts")
    f, t = A.get(fa), A.get(ta)
    if not f["active"] or not t["active"]:
        raise HTTPException(400, "Both accounts must be active")
    amt = A._d(body.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "The amount must be more than zero")
    reason = (body.get("reason") or "").strip()
    if len(reason) < 5:
        raise HTTPException(400, "Say what the transfer is for")
    on = date.fromisoformat(str(body.get("transfer_date") or date.today())[:10])
    if t["kind"] == "PETTY_CASH" and t["float_limit"] and A.book_balance(ta) + amt > A._d(t["float_limit"]):
        raise HTTPException(400, f"That would take {t['code']} above its float of {A._d(t['float_limit']):,.2f}")
    with db.connect() as c:
        no = f"TR-{date.today().year}-{c.execute('SELECT nextval(%s)', ('cash_transfer_seq',)).fetchone()[0]:05d}"
        tid = c.execute("""INSERT INTO cash_transfers (transfer_no, from_account, to_account, amount, transfer_date, reason, requested_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (no, fa, ta, amt, on, reason, by)).fetchone()[0]
    out = get(tid)
    bal = A.book_balance(fa)
    if bal < amt:
        out["warning"] = f"{f['code']} shows {bal:,.2f} in the cash book, less than the transfer"
    return out


def approve(tid: int, by, note: str | None = None) -> dict:
    by = A.user(by)
    t = get(tid)
    if t["status"] != "REQUESTED":
        raise HTTPException(409, f"The transfer is {t['status'].lower()}")

    def do():
        f, o = A.get(t["from_account"]), A.get(t["to_account"])
        amt = A._d(t["amount"])
        pid = None
        if f["gl_account_no"] != o["gl_account_no"]:
            pid = P.post_event("cash_transfer", t["transfer_no"], 1, "CASH_TRANSFER", t["transfer_date"],
                               [{"account_no": o["gl_account_no"], "debit": amt, "credit": 0, "memo": t["reason"]},
                                {"account_no": f["gl_account_no"], "debit": 0, "credit": amt, "memo": t["reason"]}], by,
                               description=f"Transfer {t['transfer_no']} {f['code']} → {o['code']}", posting_date=t["transfer_date"])["id"]
        with db.connect() as c:
            B.insert(f["id"], t["transfer_date"], -amt, "TRANSFER_OUT", "TRANSFER", t["transfer_no"], by, t["transfer_no"], t["reason"], o["code"],
                     o["gl_account_no"], pid, conn=c)
            B.insert(o["id"], t["transfer_date"], amt, "TRANSFER_IN", "TRANSFER", t["transfer_no"], by, t["transfer_no"], t["reason"], f["code"],
                     f["gl_account_no"], pid, conn=c)
            c.execute("UPDATE cash_transfers SET status='DONE', decided_by=%s, decided_at=now(), decision_note=%s, posting_id=%s WHERE id=%s",
                      (by, note, pid, tid))
        return get(tid)
    return S.gated("cash_transfer", t["transfer_no"], by, do, note, maker=t["requested_by"], what="asked for the transfer", amount=t["amount"])


def reject(tid: int, by, note: str) -> dict:
    by = A.user(by)
    t = get(tid)
    if t["status"] != "REQUESTED":
        raise HTTPException(409, f"The transfer is {t['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(t["requested_by"], by, "asked for the transfer", "cash_transfer", t["transfer_no"])
    db.execute("UPDATE cash_transfers SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), tid))
    S.reset("cash_transfer", t["transfer_no"], by, "rejected")
    return get(tid)


def cancel(tid: int, by) -> dict:
    by = A.user(by)
    t = get(tid)
    if t["status"] != "REQUESTED":
        raise HTTPException(409, f"The transfer is {t['status'].lower()}")
    if not S.same_person(t["requested_by"], by):
        raise HTTPException(403, "Only the person who asked cancels a transfer (others reject it)")
    db.execute("UPDATE cash_transfers SET status='CANCELLED', decided_by=%s, decided_at=now() WHERE id=%s", (by, tid))
    S.reset("cash_transfer", t["transfer_no"], by, "cancelled")
    return get(tid)
