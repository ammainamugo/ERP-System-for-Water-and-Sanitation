"""Imprests: cash advanced to a member of staff for a purpose (a field trip, a workshop), surrendered with receipts by a date.

  REQUESTED → APPROVED (another person; levels and amount bands from the approval chains) → ISSUED (the cashier pays it out of a
  cash account: Dr staff imprests, Cr cash) → SURRENDER_SUBMITTED (the holder: what was spent, with receipts, and the cash
  returned) → CLOSED (another person accepts the surrender: Dr the expenses and the cash returned, Cr staff imprests)

Rules (Public Finance Management practice): no second imprest while one is outstanding (setting imprest_one_at_a_time); the
holder never approves, issues or accepts their own; what was spent plus the cash returned equals the imprest; overdue imprests
are listed (and raise an alert) until surrendered.
"""
from __future__ import annotations

import json
from datetime import date

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from ..hub import core as hub
from ..approvals import service as S
from ..gl import coa
from ..gl import posting as P
from . import accounts as A
from . import book as B

dms.record("CASH_IMPREST", "Imprest", ("imprest", "view"), path=lambda r: f"/finance/cash?tab=imprests&i={r}",
           can=lambda u, ref: _holder_can(u, ref))
OUTSTANDING = ("APPROVED", "ISSUED", "SURRENDER_SUBMITTED")


def _holder_can(u: dict, ref: str) -> bool:
    """An imprest's documents: its holder, and the cash office."""
    if "view" in ((u or {}).get("rights") or {}).get("cash", []):
        return True
    r = db.fetch_one("SELECT holder FROM cash_imprests WHERE imprest_no=%s", (ref,))
    return bool(r and u and S.same_person(r["holder"], u.get("username")))


def get(iid: int) -> dict:
    i = db.fetch_one("SELECT i.*, a.code paid_from_code, r.code returned_to_code FROM cash_imprests i LEFT JOIN cash_accounts a ON a.id=i.paid_from "
                     "LEFT JOIN cash_accounts r ON r.id=i.returned_to WHERE i.id=%s", (iid,))
    if not i:
        raise HTTPException(404, "Imprest not found")
    i["documents"] = dms.count("CASH_IMPREST", i["imprest_no"])
    i["overdue_days"] = (date.today() - i["due_on"]).days if i["status"] in ("ISSUED",) and date.today() > i["due_on"] else 0
    kind = "imprest_surrender" if i["status"] == "SURRENDER_SUBMITTED" else "imprest"
    i["levels_given"] = S.pending(kind, i["imprest_no"])
    return i


def listing(status: str = "", holder: str = "") -> list[dict]:
    rows = db.fetch_all("""SELECT i.*, (current_date - i.due_on) days_past_due FROM cash_imprests i
                           WHERE (%s='' OR i.status=%s OR (%s='OUTSTANDING' AND i.status = ANY(%s))) AND (%s='' OR lower(i.holder)=lower(%s))
                           ORDER BY i.requested_at DESC LIMIT 300""", (status, status, status, list(OUTSTANDING), holder, holder))
    for r in rows:
        r["overdue"] = r["status"] == "ISSUED" and r["days_past_due"] > 0
    return rows


def request(body: dict, by) -> dict:
    by = A.user(by)
    holder = (body.get("holder") or by).strip()
    if not S.same_person(holder, by) and not body.get("_on_behalf"):
        holder = by
    amt = A._d(body.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "The amount must be more than zero")
    purpose = (body.get("purpose") or "").strip()
    if len(purpose) < 10:
        raise HTTPException(400, "Describe the purpose (what, where, how many days)")
    try:
        due = date.fromisoformat(str(body.get("due_on"))[:10])
    except ValueError:
        raise HTTPException(400, "Give the date it will be surrendered by") from None
    if due < date.today():
        raise HTTPException(400, "The surrender date has passed")
    if A.setting("imprest_one_at_a_time"):
        o = db.fetch_one("SELECT imprest_no, status FROM cash_imprests WHERE lower(holder)=lower(%s) AND status = ANY(%s) LIMIT 1",
                         (holder, ["REQUESTED", *OUTSTANDING]))
        if o:
            raise HTTPException(409, f"{holder} has imprest {o['imprest_no']} outstanding ({o['status'].lower().replace('_', ' ')}): surrender it first")
    with db.connect() as c:
        no = f"IMP-{date.today().year}-{c.execute('SELECT nextval(%s)', ('cash_imprest_seq',)).fetchone()[0]:05d}"
        iid = c.execute("INSERT INTO cash_imprests (imprest_no, holder, purpose, amount, due_on) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                        (no, holder, purpose, amt, due)).fetchone()[0]
    return get(iid)


def approve(iid: int, by, note: str | None = None) -> dict:
    by = A.user(by)
    i = get(iid)
    if i["status"] != "REQUESTED":
        raise HTTPException(409, f"The imprest is {i['status'].lower()}")

    def do():
        db.execute("UPDATE cash_imprests SET status='APPROVED', approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s", (by, note, iid))
        return get(iid)
    return S.gated("imprest", i["imprest_no"], by, do, note, maker=i["holder"], what="is the imprest holder", amount=i["amount"])


def reject(iid: int, by, note: str) -> dict:
    by = A.user(by)
    i = get(iid)
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    if i["status"] == "REQUESTED":
        S.not_same(i["holder"], by, "is the imprest holder", "imprest", i["imprest_no"])
        db.execute("UPDATE cash_imprests SET status='REJECTED', decision_note=%s, closed_by=%s, closed_at=now() WHERE id=%s", (note.strip(), by, iid))
        S.reset("imprest", i["imprest_no"], by, "rejected")
    elif i["status"] == "SURRENDER_SUBMITTED":                 # the surrender goes back to the holder to correct
        S.not_same(i["holder"], by, "is the imprest holder", "imprest_surrender", i["imprest_no"])
        db.execute("UPDATE cash_imprests SET status='ISSUED', decision_note=%s WHERE id=%s", (f"surrender returned: {note.strip()}", iid))
        S.reset("imprest_surrender", i["imprest_no"], by, "returned to the holder")
    else:
        raise HTTPException(409, f"The imprest is {i['status'].lower()}")
    return get(iid)


def issue(iid: int, body: dict, by) -> dict:
    """The cashier pays the approved imprest out of a cash account."""
    by = A.user(by)
    i = get(iid)
    if i["status"] != "APPROVED":
        raise HTTPException(409, "Only an approved imprest is issued")
    if S.same_person(i["holder"], by):
        raise HTTPException(403, "The holder does not pay their own imprest")
    a = A.get(int(body.get("paid_from") or 0))
    if not a["active"]:
        raise HTTPException(400, f"{a['code']} is closed")
    amt = A._d(i["amount"])
    if a["kind"] == "PETTY_CASH" and A.book_balance(a["id"]) < amt:
        raise HTTPException(409, f"{a['code']} holds less than the imprest")
    on = date.fromisoformat(str(body.get("issue_date") or date.today())[:10])
    e = B.post(a["id"], on, -amt, "IMPREST_ISSUE", A.setting("imprest_account"), by, "IMPREST", i["imprest_no"], body.get("ref") or i["imprest_no"],
               f"Imprest {i['imprest_no']} to {i['holder']}: {i['purpose'][:120]}", i["holder"], manual_check=False)
    db.execute("UPDATE cash_imprests SET status='ISSUED', paid_from=%s, issued_by=%s, issued_at=now(), issue_entry_id=%s WHERE id=%s",
               (a["id"], by, e["id"], iid))
    return get(iid)


def surrender(iid: int, body: dict, by) -> dict:
    """The holder accounts for the imprest: what was spent (expense lines) and the cash returned."""
    by = A.user(by)
    i = get(iid)
    if i["status"] != "ISSUED":
        raise HTTPException(409, "Only an issued imprest is surrendered")
    if not S.same_person(i["holder"], by):
        raise HTTPException(403, f"Only {i['holder']} surrenders this imprest")
    lines = []
    for l in body.get("lines") or []:
        amt = A._d(l.get("amount"))
        if l.get("account_no") and amt > 0:
            lines.append({"account_no": str(l["account_no"]).strip(), "amount": float(amt), "memo": (l.get("memo") or "").strip()[:200] or None,
                          **{k: l.get(k) for k in ("department", "project", "fund", "scheme", "zone") if l.get(k)}})
    if lines:
        coa.check_lines([{"account_no": l["account_no"], "debit": l["amount"], "credit": 0, **{k: l.get(k) for k in P.DIMS}} for l in lines], manual=True)
    spent = sum((A._d(l["amount"]) for l in lines), A._d(0))
    back = A._d(body.get("cash_returned"))
    if spent + back != A._d(i["amount"]):
        raise HTTPException(400, f"Spent {spent:,.2f} + returned {back:,.2f} must equal the imprest of {A._d(i['amount']):,.2f}")
    ret = None
    if back > 0:
        ret = int(body.get("returned_to") or i["paid_from"])
        A.get(ret)
    if A.setting("receipts_required") and spent > 0 and not i["documents"]:
        raise HTTPException(400, "Attach the receipts for what was spent")
    db.execute("""UPDATE cash_imprests SET status='SURRENDER_SUBMITTED', surrender_lines=%s, cash_returned=%s, returned_to=%s, surrendered_at=now()
                  WHERE id=%s""", (json.dumps(lines), back, ret, iid))
    return get(iid)


def accept(iid: int, by, note: str | None = None) -> dict:
    """Another person accepts the surrender: the expenses and the cash returned clear the imprest."""
    by = A.user(by)
    i = get(iid)
    if i["status"] != "SURRENDER_SUBMITTED":
        raise HTTPException(409, "No surrender is waiting")

    def do():
        amt = A._d(i["amount"])
        back = A._d(i["cash_returned"])
        imp = A.setting("imprest_account")
        lines = [{**{k: l.get(k) for k in P.DIMS}, "account_no": l["account_no"], "debit": A._d(l["amount"]), "credit": 0, "memo": l.get("memo")}
                 for l in i["surrender_lines"] or []]
        if back > 0:
            ret = A.get(i["returned_to"])
            B.post(ret["id"], date.today(), back, "IMPREST_RETURN", imp, by, "IMPREST", f"{i['imprest_no']}-R", i["imprest_no"],
                   f"Cash returned from imprest {i['imprest_no']}", i["holder"], manual_check=False)
        if lines:
            P.post_event("cash_imprest", i["imprest_no"], 1, "CASH_IMPREST_SURRENDER", date.today(),
                         lines + [{"account_no": imp, "debit": 0, "credit": amt - back, "memo": f"Imprest {i['imprest_no']} surrendered"}], by,
                         description=f"Imprest {i['imprest_no']} ({i['holder']}) surrendered", posting_date=date.today())
        db.execute("UPDATE cash_imprests SET status='CLOSED', closed_by=%s, closed_at=now(), decision_note=coalesce(%s, decision_note) WHERE id=%s",
                   (by, note, iid))
        dms.lock("CASH_IMPREST", i["imprest_no"])
        return get(iid)
    return S.gated("imprest_surrender", i["imprest_no"], by, do, note, maker=i["holder"], what="is the imprest holder", amount=i["amount"])


def cancel(iid: int, by) -> dict:
    by = A.user(by)
    i = get(iid)
    if i["status"] not in ("REQUESTED", "APPROVED"):
        raise HTTPException(409, "Only an imprest not yet paid is cancelled")
    if not S.same_person(i["holder"], by):
        raise HTTPException(403, "Only the holder cancels their request (others reject it)")
    db.execute("UPDATE cash_imprests SET status='CANCELLED', closed_by=%s, closed_at=now() WHERE id=%s", (by, iid))
    S.reset("imprest", i["imprest_no"], by, "cancelled")
    return get(iid)


def close_as_debt(imprest_no: str, by: str, debt_ref: str) -> dict:
    """An imprest not surrendered becomes a staff debt (receivables posts it and recovers it through payroll): the imprest closes."""
    i = db.fetch_one("SELECT * FROM cash_imprests WHERE imprest_no=%s", (imprest_no,))
    if not i:
        raise HTTPException(404, "Imprest not found")
    if i["status"] != "ISSUED":
        raise HTTPException(409, f"Imprest {imprest_no} is {i['status'].lower().replace('_', ' ')}: only an issued imprest not surrendered becomes a debt")
    if i["due_on"] >= date.today():
        raise HTTPException(409, f"Imprest {imprest_no} is not yet due for surrender ({i['due_on']:%d %b %Y})")
    db.execute("UPDATE cash_imprests SET status='CLOSED', closed_by=%s, closed_at=now(), decision_note=%s WHERE id=%s",
               (by, f"not surrendered: recovered as staff debt {debt_ref}", i["id"]))
    return get(i["id"])


def overdue() -> list[dict]:
    return db.fetch_all("""SELECT id, imprest_no, holder, amount, due_on, (current_date - due_on) days FROM cash_imprests
                           WHERE status='ISSUED' AND due_on < current_date ORDER BY due_on""")


@hub.job("cash_imprests_overdue", 24 * 3600, "Overdue imprests (alert)")
def _overdue_job() -> dict:
    o = overdue()
    if o:
        hub.raise_alert("IMPREST_OVERDUE", None, "WARN",
                        f"{len(o)} imprest(s) past their surrender date, KES {sum(float(x['amount']) for x in o):,.0f} outstanding "
                        f"(oldest {o[0]['imprest_no']}, {o[0]['days']} days)")
    else:
        hub.resolve_alert("IMPREST_OVERDUE", None, "system")
    return {"overdue": len(o)}
