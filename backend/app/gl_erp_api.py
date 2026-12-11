"""HTTP endpoints of the general ledger module (/api/gl/erp/..., v4.18).

Rights (module gl): view to read; add to prepare journals and attach files; edit for the chart, dimensions and settings;
approve to approve or send back journals (the path says so), and, checked here, to reverse a journal and to close or
reopen a month.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from . import ledger_close as C
from . import posting_sources as S
from .gl import coa, journals as J, reports as R
from .perf import budget, periods

router = APIRouter(prefix="/api/gl/erp", tags=["general ledger (ERP)"])


def _who(req: Request) -> str | None:
    u = getattr(req.state, "user", None)
    return (u or {}).get("username") or req.headers.get("x-user")


def _need(req: Request, action: str, what: str):
    u = getattr(req.state, "user", None)          # set by the sign-in middleware (rights by module)
    if u is not None and action not in (u.get("rights") or {}).get("gl", []):
        raise HTTPException(403, f"{what} needs the ledger {action} right")


def _month(s: str | None) -> date | None:
    return R.validate_month(s) if s else None


J_ = budget.to_json


# ------------------------------------------------------------------------------------------------ overview
@router.get("/health")
def health():
    return J_(C.health())


@router.get("/catalogue")
def catalogue():
    return J_({"events": R.catalogue()})


@router.get("/catalogue/{event}")
def catalogue_event(event: str):
    return J_({"event": event, "accounts": R.lands_in(event)})


@router.get("/changes")
def changes(entity: str | None = None, limit: int = 200):
    return J_({"changes": coa.change_log(entity, min(limit, 1000))})


# ------------------------------------------------------------------------------------------------ chart and dimensions
@router.get("/accounts")
def accounts(q: str | None = None, posting_only: bool = False):
    return J_({"accounts": coa.accounts(q, not posting_only), "dimensions": coa.dimensions(), "settings": coa.account_settings()})


@router.get("/accounts/{no}")
def account(no: str):
    return J_(coa.account(no))


@router.post("/accounts")
def account_add(req: Request, body: dict = Body(...)):
    return J_(coa.add_account(body, _who(req)))


@router.put("/accounts/{no}")
def account_save(no: str, req: Request, body: dict = Body(...)):
    coa.account(no)
    return J_(coa.save_account({**body, "account_no": no}, _who(req)))


@router.put("/accounts/{no}/dimensions")
def account_dims(no: str, req: Request, body: dict = Body(...)):
    return J_(coa.set_account_dims(no, body, _who(req)))


@router.post("/accounts/{no}/replace")
def account_replace(no: str, req: Request, body: dict = Body(...)):
    _need(req, "edit", "Giving a provisional account its real number")
    return J_(coa.replace_provisional(no, (body.get("real") or "").strip(), _who(req)))


@router.put("/dimensions/{code}")
def dimension_save(code: str, req: Request, body: dict = Body(...)):
    return J_(coa.save_dimension(code, body, _who(req)))


@router.post("/dimensions/{code}/values")
def dimension_value(code: str, req: Request, body: dict = Body(...)):
    _need(req, "edit", "Changing dimension values")
    return J_(coa.save_value(code, body, _who(req)))


@router.post("/dimensions/sync")
def dimension_sync(req: Request):
    _need(req, "edit", "Adding the values in use")
    return J_(coa.sync_values(_who(req)))


@router.put("/settings")
def settings_save(req: Request, body: dict = Body(...)):
    return J_(coa.save_account_settings(body, _who(req)))


# ------------------------------------------------------------------------------------------------ journals
@router.get("/journals")
def journal_list(month: str | None = None, status: str | None = None, kind: str | None = None, q: str | None = None):
    return J_({"journals": J.journals(_month(month), status or None, kind or None, q)})


@router.get("/journals/{jid}")
def journal_one(jid: int):
    return J_(J.journal(jid))


@router.post("/journals")
def journal_add(req: Request, body: dict = Body(...)):
    return J_(J.save(body, _who(req)))


@router.put("/journals/{jid}")
def journal_save(jid: int, req: Request, body: dict = Body(...)):
    return J_(J.save(body, _who(req), jid))


@router.post("/journals/{jid}/submit")
def journal_submit(jid: int, req: Request):
    return J_(J.submit(jid, _who(req)))


@router.post("/journals/{jid}/cancel")
def journal_cancel(jid: int, req: Request, body: dict = Body(default={})):
    return J_(J.cancel(jid, _who(req), body.get("reason")))


@router.post("/journals/{jid}/approve")
def journal_approve(jid: int, req: Request, body: dict = Body(default={})):
    return J_(J.approve(jid, _who(req), body.get("note")))


@router.post("/journals/{jid}/reject")
def journal_reject(jid: int, req: Request, body: dict = Body(default={})):
    return J_(J.reject(jid, _who(req), body.get("reason")))


@router.post("/journals/{jid}/reverse")
def journal_reverse(jid: int, req: Request, body: dict = Body(default={})):
    _need(req, "approve", "Reversing a posted journal")
    return J_(J.reverse(jid, _who(req), body.get("reason")))


@router.post("/prepare/opening/{fy}")
def prepare_opening(fy: int, req: Request):
    return J_(J.prepare_opening(fy, _who(req)))


@router.post("/prepare/year-end/{fy}")
def prepare_year_end(fy: int, req: Request):
    return J_(J.prepare_year_end(fy, _who(req)))


# recurring
@router.get("/recurring")
def recurring():
    return J_({"templates": J.templates()})


@router.post("/recurring")
def recurring_add(req: Request, body: dict = Body(...)):
    return J_(J.save_template(body, _who(req)))


@router.put("/recurring/{tid}")
def recurring_save(tid: int, req: Request, body: dict = Body(...)):
    return J_(J.save_template(body, _who(req), tid))


@router.post("/recurring/generate")
def recurring_generate(req: Request, body: dict = Body(default={})):
    return J_(J.generate(_who(req), _month(body.get("upto")), body.get("id")))


# attachments
@router.get("/files/{kind}/{oid}")
def files(kind: str, oid: str):
    return J_({"files": J.attachments(kind, oid)})


@router.post("/files/{kind}/{oid}")
async def file_add(kind: str, oid: str, req: Request, file: UploadFile = File(...), by: str | None = Form(None)):
    return J_(J.attach(kind, oid, file.filename or "file", await file.read(), _who(req) or by))


@router.get("/files/{aid}/download")
def file_get(aid: int, req: Request):
    name, mime, data = J.attachment_file(aid, _who(req))
    return Response(data, media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.delete("/files/{aid}")
def file_delete(aid: int, req: Request):
    return J_(J.delete_attachment(aid, _who(req)))


# ------------------------------------------------------------------------------------------------ reading the ledger
@router.get("/ledger/{account_no}")
def account_ledger(account_no: str, date_from: str, date_to: str, scheme: str | None = None, zone: str | None = None,
                   department: str | None = None, fund: str | None = None, project: str | None = None,
                   dim6: str | None = None, dim7: str | None = None):
    dims = {"scheme": scheme, "zone": zone, "department": department, "fund": fund, "project": project, "dim6": dim6, "dim7": dim7}
    return J_(R.account_ledger(account_no, _month(date_from), _month(date_to), dims))


@router.get("/trial-balance")
def trial_balance(date_from: str, date_to: str, by: str | None = None, zero: bool = False):
    return J_(R.trial_balance(_month(date_from), _month(date_to), by, zero))


@router.get("/posting/{pid}")
def posting(pid: int):
    return J_(R.posting_with_links(pid))


@router.get("/source/{key}/{month}")
def source_detail(key: str, month: str, bill_type: str | None = None, scheme: str | None = None, zone: str | None = None):
    return J_(S.detail(key, _month(month), bill_type, scheme, zone))


@router.get("/compare")
def compare(fy: int | None = None):
    return J_(R.compare_all(fy or periods.fy_of(date.today())))


# ------------------------------------------------------------------------------------------------ periods and the year
@router.get("/year/{fy}")
def year(fy: int):
    return J_(C.year(fy))


@router.get("/checklist/{month}")
def checklist(month: str):
    return J_(C.checklist(_month(month)))


@router.put("/periods/{month}")
def period_set(month: str, req: Request, body: dict = Body(...)):
    _need(req, "approve", "Closing or reopening a month")
    st = (body.get("status") or "").upper()
    if st == "CLOSED":
        return J_(C.close(_month(month), _who(req), body.get("note"), bool(body.get("force"))))
    if st == "OPEN":
        return J_(C.reopen(_month(month), _who(req), body.get("note")))
    raise HTTPException(400, "Status is OPEN or CLOSED")
