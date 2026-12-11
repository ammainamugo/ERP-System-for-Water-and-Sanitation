"""HTTP endpoints of the Revenue Integrity Suite (v4.3)."""
from fastapi import APIRouter, Body, Header, Request

from . import assurance as A
from . import integrity as I

router = APIRouter(prefix="/api/cis/integrity", tags=["revenue integrity"])
public = APIRouter(prefix="/api/public", tags=["receipt verification and payer consent"])


# ------------------------------------------------------------------ receipts and the payments hub
@router.get("/receipts/{no}")
def receipt(no: str):
    return I.receipt_detail(no)


@router.get("/chain")
def chain():
    return I.verify_chain()


@router.post("/chain/anchor")
def anchor():
    return I.anchor()


# ------------------------------------------------------------------ money cases
@router.get("/cases")
def cases(kind: str = "", status: str = "", q: str = "", inbox: str = "", req: Request = None):
    me = (req.scope.get("state", {}).get("user") or {}).get("username", "") if req else ""
    return I.cases(kind, status, q, me if inbox else "")


@router.get("/cases/{cid}")
def case(cid: str):
    return I.case_detail(cid)


@router.post("/cases")
def open_case(body: dict, x_user: str = Header(None)):
    return I.open_case(body, x_user)


@router.post("/cases/{cid}/consent")
def consent(cid: str, body: dict, x_user: str = Header(None)):
    return I.consent(cid, body.get("code"), x_user, body.get("answer") or "YES")


@router.post("/cases/{cid}/resend")
def resend(cid: str, x_user: str = Header(None)):
    return I.resend_consent(cid, x_user)


@router.post("/cases/{cid}/approve")
def approve(cid: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return I.decide_case(cid, True, body.get("note"), x_user)


@router.post("/cases/{cid}/reject")
def reject(cid: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return I.decide_case(cid, False, body.get("note"), x_user)


@router.post("/refunds/check")
def refund_check(body: dict, x_user: str = Header(None)):
    return I.refund_checks(body, x_user or "")


# ------------------------------------------------------------------ integrity cases (internal audit)
@router.get("/events")
def events(status: str = "OPEN", rule: str = ""):
    return I.events(status, rule)


@router.post("/events/{eid}/review")
def review(eid: int, body: dict, x_user: str = Header(None)):
    return I.review_event(eid, body, x_user)


@router.post("/scan")
def scan():
    return I.scan()


@router.get("/links")
def links(username: str = "", acc_no: str = ""):
    return I.staff_links(username, acc_no)


@router.post("/links")
def declare(body: dict, x_user: str = Header(None)):
    return I.declare_link(body, x_user)


@router.post("/links/{lid}/remove")
def remove(lid: int, x_user: str = Header(None)):
    return I.remove_link(lid, x_user)


# ------------------------------------------------------------------ reconciliation, cash office, comms, deposits
@router.get("/recon")
def recon():
    return A.reconciliation()


@router.post("/recon/imports")
def import_statement(body: dict, x_user: str = Header(None)):
    return A.import_statement(body, x_user)


@router.post("/recon/imports/{iid}/approve")
def approve_import(iid: int, x_user: str = Header(None)):
    return A.approve_import(iid, x_user)


@router.post("/recon/imports/{iid}/reject")
def reject_import(iid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return A.reject_import(iid, body.get("note") or "", x_user)


@router.post("/recon/breaks/{bid}/resolve")
def resolve_break(bid: int, body: dict, x_user: str = Header(None)):
    return A.resolve_break(bid, body.get("note") or "", x_user)


@router.get("/till")
def my_till(x_user: str = Header(None)):
    return A.my_till(x_user or "")


@router.get("/till/sessions")
def tills(status: str = ""):
    return A.tills(status)


@router.post("/till/open")
def till_open(body: dict, x_user: str = Header(None)):
    return A.till_open(body, x_user)


@router.post("/till/declare")
def till_declare(body: dict, x_user: str = Header(None)):
    return A.till_declare(body, x_user)


@router.post("/till/{sid}/verify")
def till_verify(sid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return A.till_verify(sid, body, x_user)


@router.post("/till/{sid}/bank")
def till_bank(sid: int, body: dict, x_user: str = Header(None)):
    return A.till_bank(sid, body, x_user)


@router.get("/comms")
def comms():
    return A.comms_monitor()


@router.get("/comms/outbox")
def comms_outbox(phone: str = "", kind: str = "", status: str = "", limit: int = 200):
    return A.outbox(phone, kind, status, limit)


@router.get("/comms/codes")
def comms_codes(request: Request, phone: str, x_user: str = Header(None)):
    return A.codes(phone, x_user, request.client.host if request.client else None)


@router.post("/comms/requeue")
def requeue(body: dict, x_user: str = Header(None)):
    return A.requeue(body.get("ids") or [], x_user)


@router.get("/deposits")
def deposits(cls: str = "", q: str = ""):
    return A.deposits(cls, q)


@router.get("/guarantee")
def guarantee():
    return A.guarantee_candidates()


@router.post("/guarantee")
def guarantee_propose(body: dict, x_user: str = Header(None)):
    return A.guarantee_propose(body, x_user)


@router.post("/guarantee/{gid}/approve")
def guarantee_approve(gid: int, x_user: str = Header(None)):
    return A.guarantee_decide(gid, True, x_user)


@router.post("/guarantee/{gid}/reject")
def guarantee_reject(gid: int, x_user: str = Header(None)):
    return A.guarantee_decide(gid, False, x_user)


@router.get("/cockpit")
def cockpit():
    return A.cockpit()


@router.get("/policy")
def policy():
    from . import changes
    return {"settings": I.settings(), "defaults": I.DEFAULTS, "reasons": I.REASONS, "rules": I.RULES, "levels": I.LEVEL_LABEL,
            "pending": [p for p in changes.pending() if p["key"] == "integrity"], "history": changes.history("integrity", 20)}


# ------------------------------------------------------------------ identity & access
@router.get("/access")
def access(cycle: str = ""):
    return A.reviews(cycle)


@router.post("/access/start")
def access_start(body: dict, x_user: str = Header(None)):
    return A.start_review(body.get("cycle") or "", x_user)


@router.post("/access/{rid}/decide")
def access_decide(rid: int, body: dict, x_user: str = Header(None)):
    return A.review_decide(rid, body, x_user)


# ------------------------------------------------------------------ public: receipt verification and payer consent
@public.get("/receipts/verify/{code}")
def verify(code: str):
    return I.public_verify(code)


@public.get("/consent/{token}")
def consent_view(token: str):
    from .. import db
    k = db.fetch_one("SELECT case_no, amount, from_acc, to_acc, status FROM cis_money_cases WHERE consent_token=%s", (token,))
    if not k:
        return {"ok": False, "message": "This link is no longer valid."}
    return {"ok": True, "case_no": k["case_no"], "amount": float(k["amount"]), "from": I.mask_acc(k["from_acc"]), "to": I.mask_acc(k["to_acc"])}


@public.post("/consent/{token}")
def consent_answer(token: str, body: dict):
    return I.consent_by_link(token, body.get("answer") or "")
