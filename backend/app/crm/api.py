"""CRM HTTP endpoints.

  /api/crm/...          staff (signed in; rights crm_tickets, crm_supervise, crm_reports, crm_settings, crm_restricted)
  /api/public/crm/...   self-service: USSD and SMS / WhatsApp webhooks (shared token), report a problem, track with a one-time code
  /api/portal/tickets   signed-in portal customers (their own tickets)
"""
import os
from datetime import date
from typing import Optional

from fastapi import APIRouter, Body, Depends, Form, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response

from ..cis import port
from ..cis.common import need_user
from . import admin, channels, engine, reports, setup, tickets as T

router = APIRouter(prefix="/api/crm", tags=["CRM"])
public = APIRouter(prefix="/api/public/crm", tags=["CRM self-service"])
portal = APIRouter(prefix="/api/portal", tags=["CRM portal"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _d(s, default):
    return date.fromisoformat(s[:10]) if s else default


# ------------------------------------------------------------------ reference data
@router.get("/options")
def options(x_user: str = Header(None)):
    return {"categories": T.categories(include_restricted=T.can(x_user, "crm_restricted", "view")),
            "lists": admin.everything()["lists"], "departments": admin.everything()["departments"],
            "policies": admin.everything()["policies"], "general": setup.settings(),
            "rights": {k: T.rights(x_user).get(k, []) for k in ("crm_tickets", "crm_supervise", "crm_reports", "crm_settings", "crm_restricted", "adjustments")},
            "my_depts": T.depts_of(x_user), "adjustment": port.adjustment_options(), "users": _staff()}


def _staff():
    from .. import db
    from ..cis.common import plain
    return plain(db.fetch_all("""SELECT u.username, u.full_name, array_remove(array_agg(DISTINCT m.dept), NULL) depts, bool_or(coalesce(m.is_supervisor, FALSE)) supervisor
                                 FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id LEFT JOIN crm.member m ON lower(m.username)=lower(u.username)
                                 WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND (p.rights::jsonb -> 'crm_tickets') ? 'edit' GROUP BY 1, 2 ORDER BY 1"""))


@router.get("/documents/{doc_id}")
def document(doc_id: int, x_user: str = Header(None)):
    from fastapi.responses import FileResponse
    from ..cis import docs
    d, p = docs.get(doc_id)
    if d["owner_type"] != "CRM":
        raise HTTPException(404, "Not a ticket document")
    T.detail(d["owner_ref"], need_user(x_user))          # visibility check (restricted tickets)
    return FileResponse(p, media_type=d["mime"], filename=d["filename"])


@router.get("/accounts/search")
def account_search(q: str = ""):
    return port.search_accounts(q)


@router.get("/accounts/{acc}/panel")
def account_panel(acc: str, x_user: str = Header(None)):
    p = port.panel(acc)
    if not p:
        raise HTTPException(404, "Account not found")
    return {**p, "tickets": T.for_account(acc, x_user)}


@router.get("/accounts/{acc}/tickets")
def account_tickets(acc: str, x_user: str = Header(None)):
    return T.for_account(acc, x_user)


# ------------------------------------------------------------------ tickets
@router.get("/tickets")
def tickets(view: str = "open", q: str = "", dept: str = "", status: str = "", priority: str = "", category: str = "", acc_no: str = "",
            channel: str = "", zone: str = "", x_user: str = Header(None)):
    return T.listing(need_user(x_user), view, q, dept, status, priority, category, acc_no, channel, zone)


@router.post("/tickets")
def create(body: dict = Body(...), x_user: str = Header(None)):
    return T.create(body, need_user(x_user), (body.get("channel") or "WALK_IN").upper())


@router.get("/tickets/{ref}")
def detail(ref: str, x_user: str = Header(None)):
    return T.detail(ref, need_user(x_user))


@router.post("/tickets/{ref}/validate")
def validate(ref: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return T.validate(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/assign")
def assign(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.assign(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/status")
def status(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.move(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/resolve")
def resolve(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.resolve(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/reopen")
def reopen(ref: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return T.reopen(ref, body.get("reason") or "", need_user(x_user))


@router.post("/tickets/{ref}/comments")
def comment(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.comment(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/attachments")
def attach(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.attach(ref, body.get("files") or [], need_user(x_user))


@router.post("/tickets/{ref}/extend")
def extend(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.extend(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/stage")
def stage(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.set_stage(ref, body.get("stage") or "", need_user(x_user))


@router.post("/tickets/{ref}/merge")
def merge(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.merge(ref, (body.get("into") or "").strip(), need_user(x_user))


@router.post("/tickets/{ref}/link")
def link(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.link(ref, (body.get("other") or "").strip(), need_user(x_user))


@router.post("/tickets/{ref}/tasks")
def add_task(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    return T.add_task(ref, body, need_user(x_user))


@router.put("/tasks/{task_id}")
def update_task(task_id: int, body: dict = Body(...), x_user: str = Header(None)):
    return T.update_task(task_id, body, need_user(x_user))


@router.get("/tasks/mine")
def my_tasks(x_user: str = Header(None)):
    return T.my_tasks(need_user(x_user))


@router.post("/tickets/{ref}/adjustment")
def adjustment(ref: str, body: dict = Body(...), x_user: str = Header(None)):
    if not T.can(x_user, "adjustments", "add"):
        raise HTTPException(403, "Your profile cannot raise bill adjustments; ask Billing or a supervisor")
    return T.request_adjustment(ref, body, need_user(x_user))


@router.post("/tickets/{ref}/service-request")
def service_request(ref: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return T.request_service(ref, body, need_user(x_user))


@router.get("/notifications")
def notifications(unread: bool = False, x_user: str = Header(None)):
    return T.my_notifications(need_user(x_user), unread)


@router.post("/notifications/read")
def notifications_read(body: dict = Body(default={}), x_user: str = Header(None)):
    return T.read_notifications(need_user(x_user), body.get("ids"))


# ------------------------------------------------------------------ outages (supervisors)
@router.get("/outages")
def outages(status: str = "ACTIVE"):
    return T.outages(status)


@router.post("/outages")
def outage_new(body: dict = Body(...), x_user: str = Header(None)):
    return T.create_outage(body, need_user(x_user))


@router.post("/outages/{ref}/restore")
def outage_restore(ref: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return T.restore_outage(ref, body, need_user(x_user))


# ------------------------------------------------------------------ escalations, dashboards, reports
@router.get("/escalations")
def escalations(days: int = 30, x_user: str = Header(None)):
    return reports.escalation_log(need_user(x_user), days)


@router.post("/escalations/{eid}/acknowledge")
def escalation_ack(eid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return reports.acknowledge(eid, body.get("action") or "", need_user(x_user))


@router.get("/dashboard")
def dashboard(days: int = 30, x_user: str = Header(None)):
    return reports.dashboard(need_user(x_user), days)


@router.get("/reports/sla")
def rep_sla(start: Optional[str] = None, end: Optional[str] = None, group: str = "category", x_user: str = Header(None)):
    s, e = reports.default_range()
    return reports.sla_report(need_user(x_user), _d(start, s), _d(end, e), group)


@router.get("/reports/regulator")
def rep_regulator(start: Optional[str] = None, end: Optional[str] = None, x_user: str = Header(None)):
    s, e = reports.default_range()
    return reports.regulator(need_user(x_user), _d(start, s), _d(end, e))


@router.get("/reports/export")
def rep_export(start: Optional[str] = None, end: Optional[str] = None, x_user: str = Header(None)):
    s, e = reports.default_range()
    s, e = _d(start, s), _d(end, e)
    return Response(reports.tickets_xlsx(need_user(x_user), s, e), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="CRM_tickets_{s}_{e}.xlsx"'})


@router.get("/reports/integration")
def rep_integration():
    return engine.status()


@router.post("/reports/integration/run")
def rep_integration_run():
    return engine.tick()


# ------------------------------------------------------------------ settings
@router.get("/settings")
def settings_all():
    return admin.everything()


@router.put("/settings/general")
def settings_general(body: dict = Body(...), x_user: str = Header(None)):
    return setup.save_settings(body, need_user(x_user))


@router.put("/settings/categories")
def settings_category(body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_category(body, need_user(x_user))


@router.post("/settings/categories/budget")
def settings_budget(body: dict = Body(...)):
    return admin.stage_budget(body.get("stages") or [], body.get("resolution_mins"))


@router.put("/settings/policies")
def settings_policy(body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_policy(body, need_user(x_user))


@router.put("/settings/routing")
def settings_routing(body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_routing(body.get("rows") or [], need_user(x_user))


@router.put("/settings/escalation")
def settings_escalation(body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_escalation(body.get("rows") or [], need_user(x_user))


@router.put("/settings/templates")
def settings_template(body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_template(body, need_user(x_user))


@router.put("/settings/departments")
def settings_dept(body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_department(body, need_user(x_user))


@router.put("/settings/departments/{code}/members")
def settings_members(code: str, body: dict = Body(...), x_user: str = Header(None)):
    return admin.save_members(code, body.get("rows") or [], need_user(x_user))


# ------------------------------------------------------------------ public self-service
def _token(token: str | None):
    import hmac
    want = os.getenv("CRM_WEBHOOK_TOKEN")
    if not want or not hmac.compare_digest(str(token or ""), want):
        raise HTTPException(403, "Bad token")


@public.get("/categories")
def public_categories():
    return T.categories(include_restricted=True, public=True)


@public.post("/ussd/{token}", response_class=PlainTextResponse)
def ussd(token: str, phoneNumber: str = Form(""), text: str = Form(""), sessionId: str = Form(""), serviceCode: str = Form("")):  # noqa: N803
    _token(token)
    return channels.ussd(phoneNumber, text)


@public.post("/inbound/{token}")
def inbound(token: str, body: dict = Body(...)):
    """SMS short code / WhatsApp webhook: {"from": "+2547…", "text": "…", "channel": "SMS"|"WHATSAPP"}."""
    _token(token)
    return channels.inbound(body.get("from") or body.get("phone") or "", body.get("text") or "", (body.get("channel") or "SMS").upper())


@public.post("/report")
def public_report(req: Request, body: dict = Body(...)):
    from ..ratelimit import client_ip, limit
    limit(f"crm-report:{client_ip(req)}", 10, 3600, "Several problems were reported from your network in the last hour: please call our office")
    return channels.public_report(body)


@public.post("/track")
def track(req: Request, body: dict = Body(...)):
    from ..ratelimit import client_ip, limit
    limit(f"crm-track:{client_ip(req)}", 10, 3600)         # also stops guessing the last 4 digits of the phone
    return channels.track_start(body.get("ref") or "", body.get("last4") or "")


@public.post("/track/verify")
def track_verify(req: Request, body: dict = Body(...)):
    from ..ratelimit import client_ip, limit
    limit(f"crm-verify:{client_ip(req)}", 20, 3600)
    return channels.track_verify(body.get("ref") or "", body.get("code") or "")


# ------------------------------------------------------------------ portal (signed-in customers)
def _portal_user(req: Request):
    from ..portal.api import me
    return me(req)


def _mine(u, ref):
    from .. import db
    t = db.fetch_one("SELECT ref, acc_no, portal_user_id, contact_phone FROM crm.ticket WHERE ref=%s", (ref,))
    if not t:
        raise HTTPException(404, "Not found")
    if t["portal_user_id"] == u["id"] or channels._same_phone(t["contact_phone"], u["phone"]):
        return t
    if t["acc_no"] and db.fetch_one("SELECT 1 FROM portal_accounts WHERE user_id=%s AND acc_no=%s AND status='LINKED'", (u["id"], t["acc_no"])):
        return t
    raise HTTPException(403, "Not yours")


@portal.get("/tickets")
def portal_list(u=Depends(_portal_user)):
    from .. import db
    from ..cis.common import plain
    rows = db.fetch_all("""SELECT t.ref, t.status, t.acc_no, t.short_message, t.created_at, t.resolution_due, t.resolved_at, t.csat_score,
                                  coalesce(s.public_name, s.name) category
                           FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id
                           WHERE t.portal_user_id=%s OR right(regexp_replace(coalesce(t.contact_phone,''),'\\D','','g'),9) = %s
                              OR t.acc_no IN (SELECT acc_no FROM portal_accounts WHERE user_id=%s AND status='LINKED')
                           ORDER BY t.id DESC LIMIT 100""", (u["id"], channels._digits(u["phone"]), u["id"]))
    for r in rows:
        r["status_public"] = setup.STATUSES.get(r["status"], r["status"])
    return {"rows": plain(rows), "categories": T.categories(include_restricted=True, public=True), "slots": setup.settings()["attachment_slots"]}


@portal.post("/tickets")
def portal_create(body: dict = Body(...), u=Depends(_portal_user)):
    from .. import db
    if body.get("acc_no") and not db.fetch_one("SELECT 1 FROM portal_accounts WHERE user_id=%s AND acc_no=%s AND status='LINKED'", (u["id"], body["acc_no"])):
        raise HTTPException(403, "Link the account to your profile first")
    return T.create({**body, "contact_phone": u["phone"], "contact_name": body.get("contact_name") or u.get("full_name") or u.get("name")},
                    f"portal:{u['phone']}", "PORTAL", u["id"])


@portal.get("/tickets/{ref}")
def portal_detail(ref: str, u=Depends(_portal_user)):
    _mine(u, ref)
    return T.detail(ref, customer_view=True)


@portal.post("/tickets/{ref}/reply")
def portal_reply(ref: str, body: dict = Body(...), u=Depends(_portal_user)):
    _mine(u, ref)
    if body.get("files"):
        T.attach(ref, body["files"], f"portal:{u['phone']}", customer=True)
    if (body.get("body") or "").strip():
        T.comment(ref, {"body": body["body"]}, f"portal:{u['phone']}", "CUSTOMER", "PORTAL")
    return T.detail(ref, customer_view=True)


@portal.post("/tickets/{ref}/rate")
def portal_rate(ref: str, body: dict = Body(...), u=Depends(_portal_user)):
    _mine(u, ref)
    return T.feedback(ref, body.get("score") or 0, body.get("comment"), f"portal:{u['phone']}")


@portal.post("/tickets/{ref}/reopen")
def portal_reopen(ref: str, body: dict = Body(default={}), u=Depends(_portal_user)):
    _mine(u, ref)
    return T.reopen(ref, body.get("reason") or "Not fixed", f"portal:{u['phone']}", customer=True)
