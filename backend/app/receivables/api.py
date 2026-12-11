"""/api/receivables (module receivables) and /api/receivables/my (a member of staff's own debts and advance requests: module imprest)."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from . import advances as AD
from . import common as C
from . import debtors as D
from . import feed, interest as IN, invoices as I, receipts as R, reports as RP  # noqa: F401

router = APIRouter(prefix="/api/receivables", tags=["receivables"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _need(u: dict, action: str):
    if action not in ((u.get("rights") or {}).get("receivables") or []):
        raise HTTPException(403, f"This needs the receivables {action} right")


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _date(v):
    return date.fromisoformat(str(v)[:10]) if v else None


@router.get("")
def overview(as_at: str = ""):
    a = RP.ageing(_date(as_at))
    return plain({"ageing": a, "kinds": D.KINDS, "waiting": {"invoices": len(I.listing("SUBMITTED")), "advances": len(AD.listing("REQUESTED"))},
                  "staff": {"running": len(AD.listing("RECOVERING")), "this_month": sum((x["amount"] for x in AD.deductions(date.today())), C.d(0))}})


@router.get("/settings")
def settings():
    return C.settings()


@router.put("/settings")
def put_settings(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return C.save_settings(body, u)


@router.get("/items")
def items():
    return plain(I.items(True))


@router.post("/items")
def item_save(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(I.save_item(body, u))


# ------------------------------------------------------------------------------------------------ debtors
@router.get("/debtors")
def debtors(q: str = "", kind: str = ""):
    return plain(D.listing(q, kind.upper()))


@router.post("/debtors")
def debtor_add(req: Request, body: dict = Body(...)):
    return plain(D.save(body, _me(req)))


@router.put("/debtors/{did}")
def debtor_edit(req: Request, did: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(D.save(body, u, did))


@router.get("/debtors/{did}")
def debtor(did: int, as_at: str = ""):
    return plain(RP.position(did, _date(as_at)))


@router.get("/debtors/{did}/statement.pdf")
def debtor_statement(did: int, as_at: str = ""):
    return Response(RP.statement_pdf(did, _date(as_at)), media_type="application/pdf")


# ------------------------------------------------------------------------------------------------ invoices
@router.get("/invoices")
def invoices(status: str = "", debtor_id: int | None = None, q: str = "", kind: str = ""):
    return plain(I.listing(status.upper(), debtor_id, q, kind.upper()))


@router.post("/invoices")
def invoice_add(req: Request, body: dict = Body(...)):
    return plain(I.create(body, _me(req), "CREDIT_NOTE" if (body.get("kind") or "").upper() == "CREDIT_NOTE" else "INVOICE"))


@router.get("/invoices/{iid}")
def invoice(iid: str):
    return plain(I.by_no(iid) if not iid.isdigit() else I.get(int(iid)))


@router.post("/invoices/{iid}/submit")
def invoice_submit(req: Request, iid: int):
    return plain(I.submit(iid, _me(req)))


@router.post("/invoices/{iid}/approve")
def invoice_approve(req: Request, iid: int, body: dict = Body(default={})):
    return plain(I.approve(iid, _me(req), body.get("note")))


@router.post("/invoices/{iid}/reject")
def invoice_reject(req: Request, iid: int, body: dict = Body(...)):
    return plain(I.reject(iid, _me(req), body.get("note") or ""))


@router.post("/invoices/{iid}/cancel")
def invoice_cancel(req: Request, iid: int, body: dict = Body(default={})):
    return plain(I.cancel(iid, _me(req), body.get("reason") or ""))


# ------------------------------------------------------------------------------------------------ receipts
@router.get("/receipts")
def receipts(debtor_id: int | None = None, q: str = ""):
    return plain(R.listing(debtor_id, q))


@router.post("/receipts")
def receipt_add(req: Request, body: dict = Body(...)):
    return plain(R.receive(body, _me(req)))


@router.get("/receipts/{rid}")
def receipt(rid: int):
    return plain(R.get(rid))


@router.post("/receipts/{rid}/allocate")
def receipt_allocate(req: Request, rid: int, body: dict = Body(default={})):
    return plain(R.allocate(rid, body, _me(req)))


@router.post("/receipts/{rid}/reverse")
def receipt_reverse(req: Request, rid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return plain(R.reverse(rid, u, body.get("reason") or ""))


# ------------------------------------------------------------------------------------------------ staff debts
@router.get("/advances")
def advances(status: str = "", debtor_id: int | None = None):
    return plain(AD.listing(status.upper(), debtor_id))


@router.post("/advances")
def advance_add(req: Request, body: dict = Body(...)):
    return plain(AD.request(body, _me(req)))


@router.get("/advances/{aid}")
def advance(aid: int):
    return plain(AD.get(aid))


@router.post("/advances/{aid}/approve")
def advance_approve(req: Request, aid: int, body: dict = Body(...)):
    return plain(AD.approve(aid, body, _me(req)))


@router.post("/advances/{aid}/reject")
def advance_reject(req: Request, aid: int, body: dict = Body(...)):
    return plain(AD.reject(aid, _me(req), body.get("note") or ""))


@router.post("/advances/{aid}/repay")
def advance_repay(req: Request, aid: int, body: dict = Body(...)):
    return plain(AD.repay(aid, body, _me(req)))


@router.post("/imprests/{imprest_no}/to-debt")
def imprest_to_debt(req: Request, imprest_no: str, body: dict = Body(default={})):
    return plain(AD.from_imprest(imprest_no, body, _me(req)))


@router.get("/deductions")
def deductions(month: str = ""):
    m = _date(month) or date.today()
    rows = AD.deductions(m)
    return plain({"month": C.month1(m), "rows": rows, "total": sum((r["amount"] for r in rows), C.d(0))})


@router.post("/deductions/record")
def deductions_record(req: Request, body: dict = Body(...)):
    """Payroll has run: record the month's deductions (used by the payroll module; by hand until it exists)."""
    u = _me(req)
    _need(u, "edit")
    return plain(AD.payroll(_date(body.get("month")) or date.today(), u, body.get("only")))


@router.post("/interest/run")
def interest_run(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(IN.run(_date(body.get("month")), u))


@router.get("/interest/preview")
def interest_preview(month: str = ""):
    from .. import db
    m = C.month1(_date(month) or C.add_months(C.month1(date.today()), -1))
    out = []
    for x in db.fetch_all("SELECT * FROM ar_debtors WHERE interest_rate > 0 AND status <> 'INACTIVE'"):
        t, det = IN.compute(x, m)
        out.append({"debtor": x["name"], "rate": x["interest_rate"], "basis": x["interest_basis"], "amount": t, "detail": det,
                    "done": bool(db.fetch_one("SELECT 1 FROM ar_interest_runs WHERE month=%s AND debtor_id=%s", (m, x["id"])))})
    return plain({"month": m, "rows": out})


# ------------------------------------------------------------------------------------------------ my debts (module imprest: every member of staff)
@router.get("/my")
def my(req: Request):
    u = _me(req)
    x = D.by_staff(u["username"])
    return plain({"advances": AD.listing("", None, u["username"]), "balance": RP.position(x["id"])["statement"]["closing"] if x else 0})


@router.post("/my/advances")
def my_request(req: Request, body: dict = Body(...)):
    u = _me(req)
    return plain(AD.request({**body, "staff_username": u["username"]}, u))
