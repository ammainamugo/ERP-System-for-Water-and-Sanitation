"""HTTP endpoints of Collections & Disconnection Management (v4.2): workbench, customer 360, orders board, field
check, arrangements, KPIs, provision and write-off. Policy changes go through /api/cis/billing-settings (maker-checker)."""
from fastapi import APIRouter, Body, Header

from . import collections as C

router = APIRouter(prefix="/api/cis/collections", tags=["collections"])


@router.get("/cases")
def cases(stage: str = "", band: str = "", tier: str = "", action: str = "", owner: str = "", zone: str = "", q: str = "", hold: str = "",
          strategy: str = "", mine: str = "", limit: int = 300, offset: int = 0):
    return C.cases(stage, band, tier, action, owner, zone, q, hold, strategy, mine, min(limit, 2000), offset)


@router.get("/cases/{acc_no}")
def case(acc_no: str):
    return C.customer360(acc_no)


@router.get("/codes")
def codes():
    return C.codes()


@router.post("/run")
def run(body: dict = Body(default={}), x_user: str = Header(None)):
    if body.get("dry_run"):
        C.refresh(None, x_user or "system")
        return C.auto_actions(x_user or "system", dry_run=True)
    return C.run("MANUAL", x_user or "system", auto=bool(body.get("auto", True)))


@router.post("/contacts")
def contact(body: dict, x_user: str = Header(None)):
    return C.log_contact(body, x_user)


@router.post("/promises")
def promise(body: dict, x_user: str = Header(None)):
    return C.promise(body, x_user)


@router.post("/assign")
def assign(body: dict, x_user: str = Header(None)):
    return C.assign(body, x_user)


@router.post("/holds")
def hold(body: dict, x_user: str = Header(None)):
    return C.add_hold(body, x_user)


@router.post("/holds/{hid}/release")
def release(hid: int, x_user: str = Header(None)):
    return C.release_hold(hid, x_user)


@router.post("/vulnerable")
def vulnerable(body: dict, x_user: str = Header(None)):
    return C.add_vulnerable(body, x_user)


@router.get("/eligibility/{acc_no}")
def eligibility(acc_no: str, at: str = "NOTICE"):
    return C.eligibility(acc_no, at.upper())


# ------------------------------------------------------------------ orders
@router.get("/orders")
def board(q: str = "", officer: str = ""):
    return C.board(q, officer)


@router.post("/orders/notices")
def notices(body: dict, x_user: str = Header(None)):
    return C.issue_notices(body, x_user)


@router.post("/orders/{did}/serve")
def serve(did: int, body: dict, x_user: str = Header(None)):
    return C.serve_notice(did, body, x_user)


@router.post("/orders/approve")
def order(body: dict, x_user: str = Header(None)):
    return C.order_orders(body, x_user)


@router.post("/orders/{did}/cancel")
def cancel(did: int, body: dict, x_user: str = Header(None)):
    return C.cancel(did, body, x_user)


@router.post("/orders/{did}/reconnect")
def reconnect(did: int, x_user: str = Header(None)):
    return C.request_reconnection(did, x_user, reason="manual")


@router.post("/orders/{did}/reassign")
def reassign(did: int, body: dict, x_user: str = Header(None)):
    return C.reassign_order(did, body, x_user)


@router.get("/orders/{did}/assignments")
def assignments(did: int):
    from .. import db
    from .common import plain
    return plain(db.fetch_all("SELECT * FROM cis_order_assignments WHERE order_id=%s ORDER BY id", (did,)))


@router.post("/orders/{did}/wrongful")
def wrongful(did: int, body: dict, x_user: str = Header(None)):
    return C.mark_wrongful(did, body, x_user)


@router.get("/orders/{did}/check")
def check(did: int):
    return C.field_check(did)


@router.put("/orders/{did}/execute")
def execute(did: int, body: dict, x_user: str = Header(None)):
    return C.field_execute(did, body, x_user)


@router.post("/alerts/{aid}/seen")
def seen(aid: int, x_user: str = Header(None)):
    return C.seen_alert(aid, x_user)


# ------------------------------------------------------------------ arrangements
@router.get("/arrangements")
def arrangements(status: str = "", level: str = ""):
    return C.arrangements(status, level)


@router.get("/arrangements/quote")
def quote(acc_no: str, segment: str = "", down: float | None = None, months: int | None = None):
    return C.arrangement_quote(acc_no, segment or None, down, months)


@router.get("/arrangements/{pid}")
def arrangement(pid: int):
    return C.arrangement_detail(pid)


@router.post("/arrangements")
def create(body: dict, x_user: str = Header(None)):
    return C.arrangement_create(body, x_user)


@router.post("/arrangements/{pid}/accept")
def accept(pid: int, body: dict, x_user: str = Header(None)):
    return C.arrangement_accept(pid, body.get("code"), x_user)


@router.post("/arrangements/{pid}/resend")
def resend(pid: int, x_user: str = Header(None)):
    return C.arrangement_resend(pid, x_user)


@router.post("/arrangements/{pid}/approve")
def approve(pid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return C.arrangement_decide(pid, True, body.get("note"), x_user)


@router.post("/arrangements/{pid}/reject")
def reject(pid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return C.arrangement_decide(pid, False, body.get("note"), x_user)


# ------------------------------------------------------------------ analysis
@router.get("/dashboard")
def dashboard():
    return C.dashboard()


@router.get("/provision")
def provision():
    return C.provision_preview()


@router.post("/provision")
def provision_run(x_user: str = Header(None)):
    return C.provision_run(x_user)


@router.post("/provision/{rid}/approve")
def provision_approve(rid: int, x_user: str = Header(None)):
    return C.provision_approve(rid, x_user)


@router.get("/write-offs")
def write_offs():
    return C.write_off_candidates()


@router.post("/write-offs")
def write_off(body: dict, x_user: str = Header(None)):
    return C.propose_write_off(body, x_user)


@router.get("/policy")
def policy():
    return C.policy()
