"""Purchase requisitions: the first step of every purchase, and where budget control starts.

  DRAFT → SUBMITTED (the requester; refused if a vote would go over and no override is approved) → APPROVED (the head of
  department / finance, levels and amount bands from the approval chains; approval reserves the budget, all votes or none, so two
  requisitions racing for the last of a vote cannot both pass) → ORDERED / CLOSED (procurement, module 11, turns it into an order
  that takes over the reservation)
  CANCELLED (the requester before approval; after approval, the requester or an approver, which releases the budget)

Each line is charged to a vote (a budget line) directly or through its expense account; the requester sees, line by line, what is
left of each vote before and after the requisition.
"""
from __future__ import annotations

import json
from datetime import date

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..gl import posting as P
from ..perf import periods
from . import core as C

dms.record("REQUISITION", "Purchase requisition", ("requisitions", "view"), path=lambda r: f"/budget/requisitions?r={r}")
SOURCE = "REQ"


def _lines(raw: list[dict], fy: int) -> list[dict]:
    ls = C.budget_lines(fy)
    cfg = C.settings()
    accs = [str(l.get("account_no")).strip() for l in raw or [] if l.get("account_no") and not l.get("code")]
    mapped = P.budget_lines_of(accs) if accs else {}
    out = []
    for l in raw or []:
        desc = (l.get("description") or "").strip()
        if not desc:
            continue
        qty = C._d(l.get("qty") or 1)
        cost = C._d(l.get("unit_cost"))
        if qty <= 0 or cost <= 0:
            raise HTTPException(400, f"{desc}: give the quantity and the unit cost")
        code = (l.get("code") or "").strip() or mapped.get(str(l.get("account_no") or "").strip())
        if not code:
            raise HTTPException(400, f"{desc}: choose the vote (budget line) or an expense account mapped to one")
        if code not in ls:
            raise HTTPException(400, f"{desc}: {code} is not in the approved budget of FY {periods.fy_label(fy)}")
        if ls[code]["line_type"] not in cfg["controlled_types"]:
            raise HTTPException(400, f"{desc}: {code} is an income line")
        out.append({"description": desc[:200], "qty": float(qty), "unit": (l.get("unit") or "").strip()[:20] or None, "unit_cost": float(cost),
                    "amount": float(C._d(qty * cost)), "code": code, "account_no": (l.get("account_no") or "").strip() or None,
                    **({"item": str(l["item"]).strip().upper()} if l.get("item") else {})})
    if not out:
        raise HTTPException(400, "Add at least one line: what, how many, at what cost, and the vote")
    return out


def needs(r: dict) -> dict:
    out: dict = {}
    for l in r["lines"]:
        out[l["code"]] = out.get(l["code"], C._d(0)) + C._d(l["amount"])
    return out


def get(rid: int, live: bool = True) -> dict:
    r = db.fetch_one("SELECT * FROM bc_requisitions WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Requisition not found")
    r["documents"] = dms.count("REQUISITION", r["req_no"])
    r["levels_given"] = S.pending("requisition", r["req_no"])
    r["commitments"] = db.fetch_all("SELECT code, amount, consumed, status FROM bc_commitments WHERE source=%s AND source_ref=%s ORDER BY code", (SOURCE, r["req_no"]))
    r["overrides"] = db.fetch_all("SELECT id, override_no, code, amount, status FROM bc_overrides WHERE source=%s AND source_ref=%s ORDER BY id", (SOURCE, r["req_no"]))
    if live and r["status"] in ("DRAFT", "SUBMITTED"):
        r["budget"] = C.evaluate(r["fy"], needs(r), date.today())
    return r


def by_no(no: str) -> dict:
    r = db.fetch_one("SELECT id FROM bc_requisitions WHERE req_no=%s", (no,))
    if not r:
        raise HTTPException(404, "Requisition not found")
    return get(r["id"])


def listing(status: str = "", dept: str = "", mine: str = "", q: str = "") -> list[dict]:
    return db.fetch_all("""SELECT id, req_no, fy, dept, title, total, status, requested_by, requested_at, submitted_at, decided_by, decided_at, needed_by
                           FROM bc_requisitions WHERE (%(s)s='' OR status=%(s)s) AND (%(d)s='' OR dept=%(d)s) AND (%(m)s='' OR lower(requested_by)=lower(%(m)s))
                           AND (%(q)s='' OR title ILIKE %(p)s OR req_no ILIKE %(p)s) ORDER BY requested_at DESC LIMIT 400""",
                        {"s": status, "d": dept, "m": mine, "q": q, "p": f"%{q}%"})


def save(body: dict, by, rid: int | None = None) -> dict:
    by = C.user(by)
    if rid:
        cur = get(rid, live=False)
        if cur["status"] != "DRAFT":
            raise HTTPException(409, "Only a draft is changed (cancel and raise a new one)")
        if not S.same_person(cur["requested_by"], by):
            raise HTTPException(403, "Only the requester changes a draft")
        fy = cur["fy"]
    else:
        fy = int(body.get("fy") or periods.fy_of(date.today()))
    title = (body.get("title") or "").strip()
    if len(title) < 5:
        raise HTTPException(400, "Give the requisition a title")
    lines = _lines(body.get("lines"), fy)
    total = sum(C._d(l["amount"]) for l in lines)
    vals = (title, (body.get("justification") or "").strip() or None, body.get("needed_by") or None, json.dumps(lines), total,
            (body.get("dept") or "").strip() or None)
    if rid:
        db.execute("UPDATE bc_requisitions SET title=%s, justification=%s, needed_by=%s, lines=%s, total=%s, dept=%s WHERE id=%s", vals + (rid,))
    else:
        with db.connect() as c:
            no = f"PR-{date.today().year}-{c.execute('SELECT nextval(%s)', ('bc_requisition_seq',)).fetchone()[0]:05d}"
            rid = c.execute("""INSERT INTO bc_requisitions (req_no, fy, title, justification, needed_by, lines, total, dept, requested_by)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (no, fy) + vals[:5] + (vals[5], by)).fetchone()[0]
    return get(rid)


def submit(rid: int, by) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, f"The requisition is {r['status'].lower()}")
    if not S.same_person(r["requested_by"], by):
        raise HTTPException(403, "Only the requester sends it")
    bad = [x for x in r["budget"] if x["status"] in ("OVER", "UNBUDGETED")]
    approved = {o["code"] for o in r["overrides"] if o["status"] == "APPROVED"}
    if bad and C.settings()["requisition_mode"] == "ENFORCE" and any(x["code"] not in approved for x in bad):
        raise HTTPException(409, C._message([x for x in bad if x["code"] not in approved]))
    db.execute("UPDATE bc_requisitions SET status='SUBMITTED', submitted_at=now() WHERE id=%s", (rid,))
    return get(rid)


def approve(rid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The requisition is {r['status'].lower()}")

    def do():
        rows = C.reserve(SOURCE, r["req_no"], r["fy"], needs(r), by, stage="PRE", dept=r["dept"], note=r["title"][:120])
        db.execute("UPDATE bc_requisitions SET status='APPROVED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, rid))
        out = get(rid)
        warn = [x for x in rows if x["status"] in ("WARN", "OVERRIDDEN")]
        if warn:
            out["warning"] = "; ".join(f"{x['code']} now {x['pct_after']}% used" for x in warn)
        return out
    return S.gated("requisition", r["req_no"], by, do, note, maker=r["requested_by"], what="raised the requisition", amount=r["total"])


def reject(rid: int, by, note: str) -> dict:
    by = C.user(by)
    r = get(rid, live=False)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The requisition is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(r["requested_by"], by, "raised the requisition", "requisition", r["req_no"])
    db.execute("UPDATE bc_requisitions SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), rid))
    S.reset("requisition", r["req_no"], by, "rejected")
    return get(rid, live=False)


def mark_ordered(req_no: str) -> None:
    """Procurement turned the requisition into an order (the order took over its budget)."""
    db.execute("UPDATE bc_requisitions SET status='ORDERED' WHERE req_no=%s AND status='APPROVED'", (req_no,))


def cancel(rid: int, by, reason: str, may_approve: bool = False) -> dict:
    by = C.user(by)
    r = get(rid, live=False)
    if r["status"] not in ("DRAFT", "SUBMITTED", "APPROVED"):
        raise HTTPException(409, f"The requisition is {r['status'].lower()}")
    if not S.same_person(r["requested_by"], by) and not (may_approve and r["status"] == "APPROVED"):
        raise HTTPException(403, "Only the requester cancels it (an approver may cancel an approved one)")
    if r["status"] == "APPROVED" and len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why the approved requisition is cancelled")
    released = C.release(SOURCE, r["req_no"], by, f"requisition cancelled: {reason}") if r["status"] == "APPROVED" else 0
    db.execute("UPDATE bc_requisitions SET status='CANCELLED', cancelled_by=%s, cancelled_at=now(), decision_note=coalesce(%s, decision_note) WHERE id=%s",
               (by, reason or None, rid))
    S.reset("requisition", r["req_no"], by, "cancelled")
    out = get(rid, live=False)
    out["released"] = released
    return out
