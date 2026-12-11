"""HTTP endpoints for customer management: schemes & routes, documents, customer requests and tickets, new
connections (v2), the store, portal users and the phone-app survey."""
from fastapi import APIRouter, Body, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response

from .. import db
from ..auth import core as auth
from . import connections as N
from . import docs as DOC
from . import requests as RQ
from . import schemes as SC
from . import store as ST
from .common import audit, need_user, plain

router = APIRouter(prefix="/api/cis", tags=["customer management"])


def _u(req: Request) -> dict:
    return req.scope.get("state", {}).get("user") or {}


# ------------------------------------------------------------------ schemes, zones, routes
@router.get("/schemes")
def schemes():
    return SC.tree()


@router.post("/schemes")
def add_scheme(body: dict, x_user: str = Header(None)):
    return SC.save(body, x_user)


@router.put("/schemes/{sid}")
def edit_scheme(sid: int, body: dict, x_user: str = Header(None)):
    return SC.save({**body, "id": sid}, x_user)


# ------------------------------------------------------------------ documents
@router.get("/documents/{doc_id}")
def document(doc_id: int):
    d, p = DOC.get(doc_id)
    return FileResponse(p, media_type=d["mime"], filename=d["filename"])


@router.get("/documents")
def documents(owner_type: str, owner_ref: str):
    return DOC.listing(owner_type.upper(), owner_ref)


@router.post("/documents")
def add_documents(body: dict, x_user: str = Header(None)):
    ot = (body.get("owner_type") or "").upper()
    if ot not in ("APPLICATION", "REQUEST", "ACCOUNT"):
        raise HTTPException(400, "Unknown owner")
    ids = DOC.save_many(ot, body["owner_ref"], body.get("files"), x_user)
    audit("documents", body["owner_ref"], "ADD", {"owner_type": ot, "count": len(ids)}, x_user)
    return {"added": len(ids)}


# ------------------------------------------------------------------ requests and tickets
@router.get("/requests/addable")
def requests_addable(acc: str):
    from .requests import addable_service
    a = db.fetch_one("SELECT service FROM cis_accounts WHERE acc_no=%s", (acc.strip(),))
    if not a:
        return {"service": None, "why": "Account not found"}
    svc, why = addable_service(a["service"])
    return {"service": svc, "why": why, "current": a["service"]}


@router.get("/requests/lookup")
def requests_lookup(q: str = ""):
    """v4.10: find the account (number, old number, meter, phone, ID, name or plot) instead of typing it blind."""
    from .port import search_accounts
    return search_accounts(q)


@router.get("/requests/account/{acc}")
def requests_account(acc: str):
    """The account as it stands now, for the request form: current values, balance, deposit, open requests and closure."""
    from .accounts import balance
    from .customers import deposit_held
    a = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc.strip(),))
    if not a:
        raise HTTPException(404, "Account not found")
    from .. import refdata
    return {"account": plain(a), "status_label": refdata.status(a["status"]).get("label") or a["status"],
            "status_group": refdata.status(a["status"]).get("grp"), "balance": balance(a["acc_no"])["balance"], "deposit": deposit_held(a["acc_no"]),
            "open_requests": plain(db.fetch_all("SELECT ref, kind, status, created_at FROM cis_requests WHERE acc_no=%s AND status IN ('OPEN','IN_PROGRESS','AWAITING_APPROVAL')", (a["acc_no"],))),
            "closure": plain(db.fetch_one("SELECT id, term_no, stage FROM cis_terminations WHERE acc_no=%s AND stage IS NOT NULL ORDER BY id DESC LIMIT 1", (a["acc_no"],))),
            "tickets": plain(db.fetch_all("""SELECT t.ref, t.status, s.code sub_code, s.name sub_name, t.short_message, t.created_at FROM crm.ticket t
                                              JOIN crm.category s ON s.id=t.subcategory_id WHERE t.acc_no=%s AND t.status NOT IN ('CLOSED','CANCELLED')
                                             ORDER BY (s.code='ADM-CLOSE') DESC, t.id DESC LIMIT 10""", (a["acc_no"],)))}


@router.get("/requests/settings")
def request_settings():
    return {**RQ.settings(), "kinds": RQ.KINDS, "complaint_categories": RQ.COMPLAINT_CATS, "incident_categories": RQ.INCIDENT_CATS,
            "updatable": RQ.UPDATABLE, "document_kinds": DOC.KINDS, "approval_labels": RQ.approval_labels()}


@router.put("/requests/settings")
def save_request_settings(body: dict, x_user: str = Header(None)):
    return RQ.save_settings(body, x_user)


@router.get("/requests")
def requests_(kind: str = "", status: str = "OPEN", q: str = "", assigned_to: str = "", acc_no: str = ""):
    return RQ.listing(kind, status, q, assigned_to, acc_no)


@router.post("/requests")
def create_request(body: dict, x_user: str = Header(None)):
    if (body.get("kind") or "").upper() in ("COMPLAINT", "INCIDENT"):      # v4.0: complaints and incidents are CRM tickets
        from ..crm import tickets as CRM
        return CRM.from_legacy(body, need_user(x_user), (body.get("channel") or "WALK_IN").upper())
    return RQ.create(body, x_user, (body.get("channel") or "WALK_IN").upper())


@router.get("/requests/{ref}")
def request_detail(ref: str):
    return RQ.detail(ref)


@router.post("/requests/{ref}/notes")
def request_note(ref: str, body: dict, x_user: str = Header(None)):
    return RQ.note(ref, body.get("note", ""), x_user, bool(body.get("internal")))


@router.put("/requests/{ref}/assign")
def request_assign(ref: str, body: dict, x_user: str = Header(None)):
    return RQ.assign(ref, body.get("to", ""), x_user)


@router.post("/requests/{ref}/approve")
def request_approve(ref: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return RQ.decide(ref, True, body, x_user)


@router.post("/requests/{ref}/reject")
def request_reject(ref: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return RQ.decide(ref, False, body, x_user)


@router.put("/requests/{ref}/resolve")
def request_resolve(ref: str, body: dict, x_user: str = Header(None)):
    return RQ.resolve(ref, body.get("resolution", ""), x_user)


@router.put("/requests/{ref}/cancel")
def request_cancel(ref: str, body: dict, x_user: str = Header(None)):
    return RQ.cancel(ref, body.get("reason", ""), x_user)


# ------------------------------------------------------------------ new connections
@router.get("/connections/settings")
def conn_settings():
    return N.settings()


@router.put("/settings/connections")       # Admin → Settings → New connections (settings edit right)
def save_conn_settings(body: dict, x_user: str = Header(None)):
    return N.save_settings(body, x_user)


@router.get("/connections")
def connections(status: str = "OPEN", q: str = "", surveyor: str = ""):
    return N.listing(status, q, surveyor)


@router.post("/connections")
def register(body: dict, x_user: str = Header(None)):
    return N.register(body, x_user, (body.get("channel") or "WALK_IN").upper())


@router.get("/connections/{aid}")
def connection(aid: int):
    return N.detail(aid)


@router.post("/connections/{aid}/documents")
def connection_docs(aid: int, body: dict, x_user: str = Header(None)):
    return N.add_documents(aid, body.get("files") or [], x_user)


@router.put("/connections/{aid}/survey-assign")
def assign_survey(aid: int, body: dict, x_user: str = Header(None)):
    return N.assign_survey(aid, body.get("surveyor", ""), x_user, bool(body.get("send_message", True)))


@router.put("/connections/{aid}/survey")
def survey(aid: int, body: dict, x_user: str = Header(None)):
    return N.submit_survey(aid, {**body, "on_behalf": True}, x_user)


@router.put("/connections/{aid}/terms")
def terms(aid: int, body: dict, x_user: str = Header(None)):
    return N.set_finance(aid, body.get("finance_months") or None, x_user)


@router.post("/connections/{aid}/approve")
def approve(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return N.decide(aid, True, body.get("note"), x_user, body.get("changes") or {}, body.get("component"))


@router.post("/connections/{aid}/return")
def return_survey(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return N.return_to_survey(aid, body.get("note", ""), x_user, bool(body.get("send_message", True)))


@router.post("/connections/{aid}/reject")
def reject(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return N.decide(aid, False, body.get("note"), x_user, None, body.get("component"))


@router.put("/connections/{aid}/cancel")
def cancel(aid: int, body: dict, x_user: str = Header(None)):
    return N.cancel(aid, body.get("reason", ""), x_user)


@router.get("/connections/{aid}/proforma.pdf")
def proforma(aid: int):
    return Response(N.proforma_pdf(aid), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="quotation_{aid}.pdf"'})


# ------------------------------------------------------------------ store
@router.get("/meters/materials")
def materials():
    return ST.materials()


@router.post("/meters/materials")
def save_material(body: dict, x_user: str = Header(None)):
    return ST.save_material(body, x_user)


@router.post("/meters/materials/receive")
def receive_stock(body: dict, x_user: str = Header(None)):
    return ST.receive_stock(body, x_user)


@router.get("/meters/requisitions")
def requisitions(status: str = ""):
    return ST.requisitions(status)


@router.get("/meters/requisitions/{rid}")
def requisition(rid: int):
    return ST.requisition(rid)


@router.put("/meters/requisitions/{rid}/issue")
def issue(rid: int, body: dict, x_user: str = Header(None)):
    return ST.issue(rid, body.get("serial", ""), body.get("technician") or None, x_user)


@router.post("/meters/jobs/{jid}/swap/approve")
def swap(jid: int, body: dict, x_user: str = Header(None)):
    from .levels import gated
    return gated("meter_swap", f"{jid}:{body.get('serial', '')}", x_user, lambda: ST.swap_serial(jid, body.get("serial", ""), body.get("reason", ""), x_user), body.get("reason"))


# ------------------------------------------------------------------ portal users (verification of account links)
@router.get("/portal-users")
def portal_users(q: str = "", pending: bool = False):
    w, a = ["TRUE"], []
    if q:
        w.append("(u.phone ILIKE %s OR u.name ILIKE %s OR u.id_no ILIKE %s)"); a += [f"%{q}%"] * 3
    if pending:
        w.append("EXISTS (SELECT 1 FROM portal_accounts x WHERE x.user_id=u.id AND x.status='PENDING')")
    rows = db.fetch_all(f"""SELECT u.id, u.phone, u.name, u.email, u.id_no, u.verified, u.active, u.created_at, u.last_login,
                                   coalesce(json_agg(json_build_object('acc_no', p.acc_no, 'status', p.status, 'name', c.name, 'mobile', c.mobile, 'id_no', c.id_no))
                                            FILTER (WHERE p.acc_no IS NOT NULL), '[]') accounts
                            FROM portal_users u LEFT JOIN portal_accounts p ON p.user_id=u.id LEFT JOIN cis_accounts c ON c.acc_no=p.acc_no
                            WHERE {' AND '.join(w)} GROUP BY u.id ORDER BY u.created_at DESC LIMIT 300""", a)
    return plain(rows)


@router.put("/portal-users/{uid}/links/{acc_no}")
def portal_link(uid: int, acc_no: str, body: dict, x_user: str = Header(None)):
    st = "LINKED" if body.get("approve") else "REJECTED"
    db.execute("UPDATE portal_accounts SET status=%s, decided_by=%s, decided_at=now() WHERE user_id=%s AND acc_no=%s", (st, x_user, uid, acc_no))
    audit("portal_user", str(uid), f"LINK_{st}", {"acc_no": acc_no}, x_user)
    return {"ok": True}


@router.put("/portal-users/{uid}")
def portal_user(uid: int, body: dict, x_user: str = Header(None)):
    for k in ("active", "verified"):
        if k in body:
            db.execute(f"UPDATE portal_users SET {k}=%s WHERE id=%s", (bool(body[k]), uid))
    if body.get("active") is False:
        db.execute("UPDATE portal_sessions SET revoked=TRUE WHERE user_id=%s", (uid,))
    audit("portal_user", str(uid), "EDIT", body, x_user)
    return {"ok": True}


# ------------------------------------------------------------------ phone app: surveys
@router.get("/field/surveys")
def field_surveys(req: Request):
    auth.need(_u(req), "customers", "edit")
    return N.listing("SURVEY", surveyor=_u(req).get("username", ""))["rows"]


@router.get("/field/surveys/{aid}")
def field_survey(req: Request, aid: int):
    auth.need(_u(req), "customers", "edit")
    d = N.detail(aid)
    ret = [x for x in d["approvals"] if x["decision"] == "RETURNED"]
    return {"application": d["application"], "documents": d["documents"], "materials": ST.materials(True), "schemes": SC.tree()["rows"],
            "outlets": N.OUTLETS, "returned": ret[-1] if ret else None}


@router.post("/field/surveys/{aid}")
def field_survey_submit(req: Request, aid: int, body: dict, x_user: str = Header(None)):
    auth.need(_u(req), "customers", "edit")
    return N.submit_survey(aid, {k: v for k, v in body.items() if k != "on_behalf"}, x_user)


@router.get("/lookup/categories")
def categories():
    from .customers import fees
    cats = [r["category"] for r in db.fetch_all("SELECT DISTINCT category FROM cis_accounts WHERE category IS NOT NULL ORDER BY 1")]
    return {"categories": cats, "deposits": fees()["deposit"]}
