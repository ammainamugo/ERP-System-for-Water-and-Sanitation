"""Staff debts: salary advances, staff loans and imprests not surrendered, recovered through payroll.

  advance / loan   asked for (by the member of staff, or for them), approved by another person who is neither (approval
                   staff_advance), paid out of a cash account at approval — Dr staff debtors, Cr the cash account — and recovered
                   in equal monthly instalments (a loan adds interest on the reducing balance)
  imprest          an imprest past its surrender date becomes a staff debt (Dr staff debtors, Cr staff imprests) and the imprest
                   closes; recovered the same way
  recovery         payroll asks deductions(month): each running debt's instalment for the month plus anything an earlier payroll
                   missed, never more than is left; payroll(month) records them — Dr net salaries payable, Cr staff debtors (and
                   loan interest to income). Once a debt reaches zero it is CLEARED and drops out of the deductions: nothing is ever
                   deducted twice for a month, nor after the debt is paid. A member of staff may also pay in cash.
"""
from __future__ import annotations

import json
from datetime import date

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..cash import accounts as CA
from ..cash import book as CB
from ..gl import posting as P
from . import common as C
from . import debtors as D

KINDS = ("ADVANCE", "LOAN", "IMPREST", "OTHER")


def schedule(principal, months: int, first: date, rate=0) -> list[dict]:
    """Equal principal instalments (the last takes the rounding); interest on the reducing balance for a loan."""
    principal = C.d(principal)
    each = C.d(principal / months)
    out, bal = [], principal
    for k in range(months):
        p = bal if k == months - 1 else each
        i = C.d(bal * C.d(rate) / 100 / 12) if rate else C.d(0)
        out.append({"month": str(C.add_months(first, k)), "principal": float(p), "interest": float(i), "due": float(p + i), "recovered": 0.0})
        bal -= p
    return out


def get(aid: int) -> dict:
    a = db.fetch_one("SELECT a.*, x.name debtor_name, x.staff_username FROM ar_advances a JOIN ar_debtors x ON x.id=a.debtor_id WHERE a.id=%s", (aid,))
    if not a:
        raise HTTPException(404, "Advance not found")
    a["balance"] = C.d(a["principal"]) - C.d(a["recovered"])
    a["recoveries"] = db.fetch_all("SELECT * FROM ar_recoveries WHERE advance_id=%s ORDER BY month, id", (aid,))
    a["levels_given"] = S.pending("staff_advance", a["adv_no"])
    return a


def listing(status: str = "", debtor_id: int | None = None, staff: str = "") -> list[dict]:
    return db.fetch_all("""SELECT a.*, a.principal - a.recovered balance, x.name debtor_name, x.staff_username FROM ar_advances a JOIN ar_debtors x ON x.id=a.debtor_id
                           WHERE (%s='' OR a.status=%s) AND (%s::int IS NULL OR a.debtor_id=%s) AND (%s='' OR lower(x.staff_username)=lower(%s))
                           ORDER BY a.requested_at DESC LIMIT 1000""", (status, status, debtor_id, debtor_id, staff, staff))


def request(body: dict, by) -> dict:
    by = C.user(by)
    staff = (body.get("staff_username") or by).strip()
    x = D.staff_debtor(staff, by)
    kind = (body.get("kind") or "ADVANCE").upper()
    if kind not in ("ADVANCE", "LOAN", "OTHER"):
        raise HTTPException(400, "Kind: ADVANCE, LOAN or OTHER (imprests become debts from the imprest)")
    amt = C.d(body.get("principal"))
    months = int(body.get("months") or 1)
    if amt <= 0:
        raise HTTPException(400, "The amount")
    if not 1 <= months <= int(C.setting("max_months")):
        raise HTTPException(400, f"Recovered over 1 to {int(C.setting('max_months'))} months")
    purpose = (body.get("purpose") or "").strip()
    if len(purpose) < 5:
        raise HTTPException(400, "What is it for?")
    rate = float(body.get("interest_rate") or 0) if kind == "LOAN" else 0
    first = C.month1(body.get("first_month") or C.add_months(C.month1(date.today()), 1))
    with db.connect() as c:
        no = C.number("SA", c)
        aid = c.execute("""INSERT INTO ar_advances (adv_no, debtor_id, kind, purpose, principal, interest_rate, months, first_month, schedule, requested_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, x["id"], kind, purpose, amt, rate, months, first, json.dumps(schedule(amt, months, first, rate)), by)).fetchone()[0]
    return get(aid)


def approve(aid: int, body: dict, by) -> dict:
    by = C.user(by)
    a = get(aid)
    if a["status"] != "REQUESTED":
        raise HTTPException(409, f"The advance is {a['status'].lower()}")
    if S.same_person(a["staff_username"], by):
        raise HTTPException(403, "Nobody approves an advance to themselves")
    acc = CA.get(int(body.get("paid_from") or 0)) if body.get("paid_from") else None
    if not acc:
        raise HTTPException(400, "Choose the cash account it is paid from")

    def do():
        x = D.get(a["debtor_id"])
        amt = C.d(a["principal"])
        p = P.post_event("receivables", a["adv_no"], 1, "AR_STAFF_ADVANCE", date.today(), [
            {"account_no": C.setting("staff_account"), "debit": amt, "credit": 0, "memo": f"{a['adv_no']} {x['name']}"[:200]},
            {"account_no": acc["gl_account_no"], "debit": 0, "credit": amt, "memo": f"{a['adv_no']} {a['purpose']}"[:200]}], by,
            description=f"{a['kind'].title()} {a['adv_no']} to {x['name']}"[:300], posting_date=date.today())
        CB.insert(acc["id"], date.today(), -amt, "OTHER_OUT", "RECEIVABLES", a["adv_no"], by, ref=a["adv_no"], description=f"{a['kind'].title()} to {x['name']}",
                  counterparty=x["name"], gl_account_no=C.setting("staff_account"), posting_id=p["id"])
        db.execute("""UPDATE ar_advances SET status='RECOVERING', paid_from=%s, posting_id=%s, decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s""",
                   (acc["id"], p["id"], by, body.get("note"), aid))
        return get(aid)
    return S.gated("staff_advance", a["adv_no"], by, do, body.get("note"), maker=a["requested_by"], what="asked for it", amount=a["principal"])


def reject(aid: int, by, note: str) -> dict:
    by = C.user(by)
    a = get(aid)
    if a["status"] != "REQUESTED":
        raise HTTPException(409, f"The advance is {a['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(a["requested_by"], by, "asked for it", "staff_advance", a["adv_no"])
    db.execute("UPDATE ar_advances SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), aid))
    return get(aid)


def from_imprest(imprest_no: str, body: dict, by) -> dict:
    """An imprest not surrendered by its date becomes a staff debt, recovered through payroll."""
    by = C.user(by)
    from ..cash import imprest as IMP
    imp = next((x for x in IMP.overdue() if x["imprest_no"] == imprest_no), None)
    if not imp:
        raise HTTPException(409, f"Imprest {imprest_no} is not overdue (or not issued)")
    full = IMP.get(imp["id"])
    x = D.staff_debtor(full["holder"], by)
    months = int(body.get("months") or 1)
    first = C.month1(body.get("first_month") or C.add_months(C.month1(date.today()), 1))
    amt = C.d(full["amount"])
    with db.connect() as c:
        no = C.number("SA", c)
    p = P.post_event("receivables", no, 1, "AR_IMPREST_DEBT", date.today(), [
        {"account_no": C.setting("staff_account"), "debit": amt, "credit": 0, "memo": f"{no} imprest {imprest_no}"},
        {"account_no": C.setting("imprest_account"), "debit": 0, "credit": amt, "memo": f"Imprest {imprest_no} not surrendered"}], by,
        description=f"Imprest {imprest_no} ({full['holder']}) to staff debt {no}", posting_date=date.today())
    aid = db.fetch_one("""INSERT INTO ar_advances (adv_no, debtor_id, kind, purpose, principal, months, first_month, schedule, status, source_ref, posting_id, requested_by,
                          decided_by, decided_at) VALUES (%s,%s,'IMPREST',%s,%s,%s,%s,%s,'RECOVERING',%s,%s,%s,%s,now()) RETURNING id""",
                       (no, x["id"], f"Imprest {imprest_no} not surrendered: {full['purpose'][:120]}", amt, months, first, json.dumps(schedule(amt, months, first)),
                        imprest_no, p["id"], by, by))["id"]
    IMP.close_as_debt(imprest_no, by, no)
    return get(aid)


# ------------------------------------------------------------------------------------------------ recovery
def _due(a: dict, month: date) -> tuple[C.Decimal, C.Decimal]:
    """(principal, interest) to recover in the month: the instalments up to it not yet recovered, never more than is left."""
    month = C.month1(month)
    owed_p = sum((C.d(s["principal"]) for s in a["schedule"] if date.fromisoformat(s["month"]) <= month), C.d(0)) - C.d(a["recovered"])
    got_i = db.fetch_one("SELECT coalesce(sum(interest),0) s FROM ar_recoveries WHERE advance_id=%s", (a["id"],))["s"]
    owed_i = sum((C.d(s["interest"]) for s in a["schedule"] if date.fromisoformat(s["month"]) <= month), C.d(0)) - C.d(got_i)
    bal = C.d(a["principal"]) - C.d(a["recovered"])
    return max(min(owed_p, bal), C.d(0)), max(owed_i, C.d(0))


def deductions(month) -> list[dict]:
    """What payroll deducts from each member of staff in the month (the payroll module asks this)."""
    month = C.month1(month)
    out = []
    for a in db.fetch_all("""SELECT a.*, x.staff_username, x.name, x.staff_no FROM ar_advances a JOIN ar_debtors x ON x.id=a.debtor_id
                             WHERE a.status='RECOVERING' AND a.first_month <= %s ORDER BY x.staff_username, a.id""", (month,)):
        if db.fetch_one("SELECT 1 FROM ar_recoveries WHERE advance_id=%s AND month=%s AND source='PAYROLL'", (a["id"], month)):
            continue
        p, i = _due(a, month)
        if p + i > 0:
            out.append({"advance_id": a["id"], "adv_no": a["adv_no"], "kind": a["kind"], "staff_username": a["staff_username"], "staff_no": a["staff_no"], "name": a["name"],
                        "principal": p, "interest": i, "amount": p + i, "balance_after": C.d(a["principal"]) - C.d(a["recovered"]) - p})
    return out


def _recover(a: dict, month: date, p, i, source: str, ref: str | None, by: str, cash_account: dict | None = None) -> dict:
    p, i = C.d(p), C.d(i)
    bal = C.d(a["principal"]) - C.d(a["recovered"])
    if p > bal:
        raise HTTPException(400, f"{a['adv_no']} has {bal:,.2f} left: more cannot be recovered")
    credit_from = C.setting("payroll_account") if source == "PAYROLL" else cash_account["gl_account_no"]
    sid = f"{a['adv_no']}/{source[0]}{month:%Y%m}" + ("" if source == "PAYROLL" else f"/{ref or ''}")
    lines = [{"account_no": credit_from, "debit": p + i, "credit": 0, "memo": f"{a['adv_no']} {month:%b %Y}"},
             {"account_no": C.setting("staff_account"), "debit": 0, "credit": p, "memo": f"{a['adv_no']} recovered"}]
    if i:
        lines.append({"account_no": C.setting("loan_interest_account"), "debit": 0, "credit": i, "memo": f"{a['adv_no']} interest"})
    from datetime import timedelta
    on = C.add_months(month, 1) - timedelta(days=1) if source == "PAYROLL" else date.today()      # payroll: the month's last day
    pst = P.post_event("receivables", sid, 1, "AR_STAFF_RECOVERY", on, lines, by, description=f"Recovery {a['adv_no']} ({source.lower()}) {month:%b %Y}", posting_date=on)
    with db.connect() as c:
        c.execute("""INSERT INTO ar_recoveries (advance_id, month, principal, interest, source, ref, posting_id, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (a["id"], month, p, i, source, ref, pst["id"], by))
        new = C.d(a["recovered"]) + p
        sched = a["schedule"]
        left = p
        for s in sched:                                     # mark the schedule, oldest instalment first
            room = C.d(s["principal"]) - C.d(s["recovered"])
            take = min(room, left)
            if take > 0:
                s["recovered"] = float(C.d(s["recovered"]) + take)
                left -= take
        c.execute("UPDATE ar_advances SET recovered=%s, schedule=%s, status=CASE WHEN %s >= principal THEN 'CLEARED' ELSE status END WHERE id=%s",
                  (new, json.dumps(sched), new, a["id"]))
    if source == "CASH" and cash_account:
        CB.insert(cash_account["id"], date.today(), p + i, "OTHER_IN", "RECEIVABLES", sid, by, ref=(ref or a["adv_no"])[:60], description=f"Repayment {a['adv_no']}",
                  counterparty=a.get("debtor_name"), gl_account_no=C.setting("staff_account"), posting_id=pst["id"])
    return get(a["id"])


def payroll(month, by, only: list[int] | None = None) -> dict:
    """Payroll has deducted this month's instalments: record them (once per debt and month)."""
    by = C.user(by)
    month = C.month1(month)
    done = []
    for x in deductions(month):
        if only and x["advance_id"] not in only:
            continue
        a = get(x["advance_id"])
        _recover(a, month, x["principal"], x["interest"], "PAYROLL", f"payroll {month:%Y-%m}", by)
        done.append({"adv_no": x["adv_no"], "amount": x["amount"]})
    return {"month": month, "recovered": done, "total": sum((d["amount"] for d in done), C.d(0))}


def repay(aid: int, body: dict, by) -> dict:
    by = C.user(by)
    a = get(aid)
    if a["status"] != "RECOVERING":
        raise HTTPException(409, f"The debt is {a['status'].lower()}")
    acc = CA.get(int(body.get("cash_account") or 0))
    return _recover(a, C.month1(date.today()), body.get("amount"), 0, "CASH", (body.get("ref") or "").strip() or None, by, acc)
