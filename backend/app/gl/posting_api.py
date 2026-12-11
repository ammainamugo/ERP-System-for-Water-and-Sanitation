"""HTTP endpoints for the posting engine (/api/gl/posting/..., v4.14). Rights: view = gl view; post = gl add; rules = gl edit;
reverse and open / close a period = gl approve (checked here, the path does not say approve)."""
from datetime import date

from fastapi import APIRouter, Body, HTTPException, Request

from .. import posting_sources as S
from ..perf import budget, periods
from . import posting as P

router = APIRouter(prefix="/api/gl/posting", tags=["posting engine"])


def _who(req: Request) -> str:
    u = getattr(req.state, "user", None)
    return (u or {}).get("username") or req.headers.get("x-user") or "system"


def _approver(req: Request):
    u = getattr(req.state, "user", None)          # set by the sign-in middleware (rights by module)
    if u is not None and "approve" not in (u.get("rights") or {}).get("gl", []):
        raise HTTPException(403, "Reversing postings and opening or closing a month needs the ledger approve right")


@router.get("/sources")
def sources():
    return [{"key": x.key, "label": x.label, "event": x.event, "unit": x.unit} for x in S.SOURCES.values()]


@router.get("/source/{key}")
def source_status(key: str, since: str | None = None):
    s = periods.parse_month(since) if since else S.default_since()
    return budget.to_json({"source": key, "since": s, "months": S.status(key, s)})


@router.post("/source/{key}")
def source_post_pending(key: str, req: Request, body: dict = Body(default={})):
    since = periods.parse_month(body["since"]) if body.get("since") else S.default_since()
    return budget.to_json(S.post_pending(key, _who(req), since))


@router.post("/source/{key}/{month}")
def source_post_month(key: str, month: str, req: Request):
    return budget.to_json(S.post_month(key, periods.parse_month(month), _who(req)))


@router.get("/settings")
def settings():
    return budget.to_json(P.auto_settings())


@router.put("/settings")
def settings_save(req: Request, body: dict = Body(...)):
    u = getattr(req.state, "user", None)
    if u is not None and "edit" not in (u.get("rights") or {}).get("gl", []):
        raise HTTPException(403, "Changing automatic posting needs the ledger edit right")
    return budget.to_json(P.save_auto_settings(body, _who(req)))


@router.get("/rules")
def rules_list(event_type: str | None = None):
    P.seed_rules()
    return budget.to_json({"rules": P.rules(event_type), "accounts": P.posting_accounts()})


@router.post("/rules")
def rules_save(req: Request, body: dict = Body(...)):
    return P.save_rule(body, _who(req))


@router.get("/journal")
def journal(month: str | None = None, source: str | None = None):
    return budget.to_json({"postings": P.journal(periods.parse_month(month) if month else None, source)})


@router.get("/journal/{posting_id}")
def journal_one(posting_id: int):
    return budget.to_json(P.posting(posting_id))


@router.post("/journal/{posting_id}/reverse")
def journal_reverse(posting_id: int, req: Request, body: dict = Body(...)):
    _approver(req)
    return P.reverse(posting_id, _who(req), body.get("reason") or "")


@router.get("/trial-balance")
def trial_balance(date_from: str, date_to: str, by: str | None = None):
    return budget.to_json({"rows": P.trial_balance(periods.parse_month(date_from), periods.parse_month(date_to), by)})


@router.get("/compare")
def compare(fy: int | None = None, source: str = "billing"):
    S.source(source)
    return budget.to_json(P.compare_bc(fy or periods.fy_of(date.today()), source))


@router.get("/periods")
def period_list():
    return budget.to_json({"periods": P.period_list()})


@router.put("/periods/{month}")
def period_set(month: str, req: Request, body: dict = Body(...)):
    # v4.18: months close on General ledger -> Period close, which checks the month first (PUT /api/gl/erp/periods/{month})
    raise HTTPException(409, "Close and reopen months on General ledger -> Period close: it checks the month before closing it")
