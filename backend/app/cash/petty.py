"""Petty cash on the imprest system: each box has a float and a custodian; vouchers are raised with their receipts attached, paid
when another person approves, and the box is topped back up to its float by a transfer (asked for here, approved like any other).

Rules: one voucher spends no more than the box's limit per voucher and no more than is in the box; the receipts are attached
before it is approved (setting receipts_required); the custodian never approves their own voucher. Paying posts Dr the expense
lines (with their department / project) and Cr the petty cash ledger account.
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from ..approvals import service as S
from ..gl import coa
from ..gl import posting as P
from . import accounts as A
from . import book as B
from . import transfers as T

dms.record("CASH_PETTY", "Petty cash voucher", ("cash", "view"), path=lambda r: f"/finance/cash?tab=petty&v={r}")


def _lines(lines: list[dict]) -> list[dict]:
    out = []
    for l in lines or []:
        amt = A._d(l.get("amount"))
        if not l.get("account_no") or amt <= 0:
            continue
        out.append({"account_no": str(l["account_no"]).strip(), "amount": float(amt), "memo": (l.get("memo") or "").strip()[:200] or None,
                    **{k: l.get(k) for k in ("department", "project", "fund", "scheme", "zone") if l.get(k)}})
    if not out:
        raise HTTPException(400, "Add at least one line: the expense account and the amount")
    coa.check_lines([{"account_no": l["account_no"], "debit": l["amount"], "credit": 0, **{k: l.get(k) for k in P.DIMS}} for l in out], manual=True)
    return out


def get(vid: int) -> dict:
    v = db.fetch_one("SELECT v.*, a.code account_code, a.custodian FROM cash_petty_vouchers v JOIN cash_accounts a ON a.id=v.account_id WHERE v.id=%s", (vid,))
    if not v:
        raise HTTPException(404, "Voucher not found")
    v["documents"] = dms.count("CASH_PETTY", v["voucher_no"])
    v["levels_given"] = S.pending("petty_cash", v["voucher_no"])
    return v


def listing(aid: int | None = None, status: str = "") -> list[dict]:
    rows = db.fetch_all("""SELECT v.*, a.code account_code FROM cash_petty_vouchers v JOIN cash_accounts a ON a.id=v.account_id
                           WHERE (%s::int IS NULL OR v.account_id=%s) AND (%s='' OR v.status=%s) ORDER BY v.requested_at DESC LIMIT 300""",
                        (aid, aid, status, status))
    for r in rows:
        r["documents"] = dms.count("CASH_PETTY", r["voucher_no"])
    return rows


def _box(aid: int) -> dict:
    a = A.get(aid)
    if a["kind"] != "PETTY_CASH":
        raise HTTPException(400, f"{a['code']} is not a petty cash box")
    if not a["active"]:
        raise HTTPException(400, f"{a['code']} is closed")
    return a


def submit(body: dict, by) -> dict:
    by = A.user(by)
    a = _box(int(body.get("account_id") or 0))
    lines = _lines(body.get("lines"))
    total = sum(A._d(l["amount"]) for l in lines)
    payee = (body.get("payee") or "").strip()
    if not payee:
        raise HTTPException(400, "Who is paid?")
    if a["expense_limit"] and total > A._d(a["expense_limit"]):
        raise HTTPException(400, f"One voucher may spend at most {A._d(a['expense_limit']):,.2f} from {a['code']}: larger payments go through payables")
    on = date.fromisoformat(str(body.get("voucher_date") or date.today())[:10])
    import json
    with db.connect() as c:
        no = f"PCV-{date.today().year}-{c.execute('SELECT nextval(%s)', ('cash_petty_seq',)).fetchone()[0]:05d}"
        vid = c.execute("""INSERT INTO cash_petty_vouchers (voucher_no, account_id, voucher_date, payee, lines, total, requested_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (no, a["id"], on, payee, json.dumps(lines), total, by)).fetchone()[0]
    return get(vid)


def approve(vid: int, by, note: str | None = None) -> dict:
    by = A.user(by)
    v = get(vid)
    if v["status"] != "SUBMITTED":
        raise HTTPException(409, f"The voucher is {v['status'].lower()}")
    a = _box(v["account_id"])
    if A.setting("receipts_required") and not v["documents"]:
        raise HTTPException(400, "Attach the receipt(s) before the voucher is approved")
    if S.same_person(a["custodian"], by):
        raise HTTPException(403, f"{by} keeps this box: another person approves its vouchers")
    bal = A.book_balance(a["id"])
    if A._d(v["total"]) > bal:
        raise HTTPException(409, f"{a['code']} holds {bal:,.2f}, less than the voucher: top it up first")

    def do():
        e = B.post(a["id"], v["voucher_date"], -A._d(v["total"]), "PETTY_EXPENSE", None, by, "PETTY", v["voucher_no"], v["voucher_no"],
                   f"{v['payee']}: " + "; ".join(l.get("memo") or l["account_no"] for l in v["lines"])[:180], v["payee"],
                   other_lines=[{**l, "amount": l["amount"]} for l in v["lines"]], manual_check=False)
        db.execute("UPDATE cash_petty_vouchers SET status='PAID', decided_by=%s, decided_at=now(), decision_note=%s, entry_id=%s WHERE id=%s",
                   (by, note, e["id"], vid))
        dms.lock("CASH_PETTY", v["voucher_no"])
        out = get(vid)
        left = A.book_balance(a["id"])
        if a["float_limit"] and left < A._d(a["float_limit"]) * A._d("0.25"):
            out["warning"] = f"{a['code']} is down to {left:,.2f}: ask for a top-up"
        return out
    return S.gated("petty_cash", v["voucher_no"], by, do, note, maker=v["requested_by"], what="raised the voucher", amount=v["total"])


def reject(vid: int, by, note: str) -> dict:
    by = A.user(by)
    v = get(vid)
    if v["status"] != "SUBMITTED":
        raise HTTPException(409, f"The voucher is {v['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(v["requested_by"], by, "raised the voucher", "petty_cash", v["voucher_no"])
    db.execute("UPDATE cash_petty_vouchers SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), vid))
    S.reset("petty_cash", v["voucher_no"], by, "rejected")
    return get(vid)


def top_up(aid: int, from_account: int, by) -> dict:
    """Ask for the transfer that brings the box back to its float (what was spent since)."""
    a = _box(aid)
    need = A._d(a["float_limit"]) - A.book_balance(aid)
    pending = db.fetch_one("SELECT transfer_no FROM cash_transfers WHERE to_account=%s AND status='REQUESTED'", (aid,))
    if pending:
        raise HTTPException(409, f"A top-up is already waiting for approval ({pending['transfer_no']})")
    if need <= 0:
        raise HTTPException(400, f"{a['code']} is at its float")
    spent = db.fetch_one("""SELECT count(*) n FROM cash_petty_vouchers WHERE account_id=%s AND status='PAID'
                            AND decided_at > coalesce((SELECT max(decided_at) FROM cash_transfers WHERE to_account=%s AND status='DONE'), '-infinity')""",
                         (aid, aid))["n"]
    return T.request({"from_account": from_account, "to_account": aid, "amount": float(need),
                      "reason": f"Petty cash top-up of {a['code']} to its float ({spent} voucher(s) paid since the last top-up)"}, by)


def box(aid: int) -> dict:
    a = _box(aid)
    bal = A.book_balance(aid)
    pend = db.fetch_one("SELECT count(*) n, coalesce(sum(total),0) s FROM cash_petty_vouchers WHERE account_id=%s AND status='SUBMITTED'", (aid,))
    last = db.fetch_one("SELECT * FROM cash_counts WHERE account_id=%s ORDER BY counted_at DESC LIMIT 1", (aid,))
    return {"account": a, "balance": bal, "float": a["float_limit"], "to_top_up": max(A._d(a["float_limit"]) - bal, A._d(0)),
            "pending": pend, "last_count": last}
