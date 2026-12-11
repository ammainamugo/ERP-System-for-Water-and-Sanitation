"""HTTP endpoints (v3.13): marketing, the CRM link, the new-connection approval queue, sewer works and the sewer billing basis."""
from fastapi import APIRouter, Body, Header, HTTPException, Request

from .. import db, refdata
from . import connections as N, marketing as M, sewer as S
from .common import plain

router = APIRouter(prefix="/api/cis", tags=["marketing, approvals, sewer works"])
crm = APIRouter(prefix="/api/integration/v1", tags=["External integration API (API key): marketing systems, partners"])
public = APIRouter(prefix="/api/public", tags=["payment tag"])


# ------------------------------------------------------------------ marketing
@router.get("/marketing/options")
def mk_options():
    return M.options()


@router.get("/marketing/dashboard")
def mk_dashboard(days: int = 90):
    return M.dashboard(days)


@router.get("/marketing/campaigns")
def mk_campaigns():
    return M.campaigns()


@router.post("/marketing/campaigns")
def mk_campaign_add(body: dict = Body(...), x_user: str = Header(None)):
    return M.save_campaign({k: v for k, v in body.items() if k != "id"}, x_user)


@router.put("/marketing/campaigns/{cid}")
def mk_campaign_edit(cid: int, body: dict = Body(...), x_user: str = Header(None)):
    return M.save_campaign({**body, "id": cid}, x_user)


@router.get("/marketing/leads")
def mk_leads(status: str = "", q: str = "", campaign_id: int | None = None, assigned_to: str = "", due: str = "", source: str = ""):
    return M.leads(status, q, campaign_id, assigned_to, due, source)


@router.post("/marketing/leads")
def mk_lead_add(body: dict = Body(...), x_user: str = Header(None)):
    return M.save_lead({k: v for k, v in body.items() if k != "id"}, x_user)


@router.get("/marketing/leads/{lid}")
def mk_lead(lid: int):
    return M.lead(lid)


@router.put("/marketing/leads/{lid}")
def mk_lead_edit(lid: int, body: dict = Body(...), x_user: str = Header(None)):
    return M.save_lead({**body, "id": lid}, x_user)


@router.post("/marketing/leads/{lid}/activities")
def mk_activity(lid: int, body: dict = Body(...), x_user: str = Header(None)):
    return M.add_activity(lid, body, x_user)


@router.post("/marketing/leads/{lid}/customer-care")
def mk_lead_cc(lid: int, x_user: str = Header(None)):
    return M.to_customer_care(lid, x_user)


@router.get("/marketing/nearest")
def mk_nearest(lat: float, lon: float):
    return M.nearest(lat, lon)


@router.get("/marketing/leads/{lid}/convert")
def mk_convert(lid: int):
    return M.convert(lid)


@router.get("/marketing/prospects")
def mk_prospects(kind: str = "ADD_SEWER", zone: str = ""):
    return M.prospects(kind, zone)


@router.post("/marketing/prospects")
def mk_prospects_import(body: dict = Body(...), x_user: str = Header(None)):
    return M.import_prospects(body, x_user)


@router.get("/marketing/crm")
def mk_crm():
    return M.crm_settings()


@router.put("/marketing/crm")
def mk_crm_save(body: dict = Body(...), x_user: str = Header(None)):
    return M.save_crm_settings(body, x_user)


@router.post("/marketing/crm/key/approve")      # issuing a key is an approval-level action
def mk_crm_key(x_user: str = Header(None)):
    return M.new_key(x_user)


@router.get("/marketing/crm/events")
def mk_crm_events(status: str = "", after: int = 0):
    return M.events(status, after)


@router.post("/marketing/crm/dispatch")
def mk_crm_dispatch(body: dict = Body(default={})):
    return M.dispatch(ids=body.get("ids") or None)


# ------------------------------------------------------------------ new connections: stages & approval queue
@router.get("/connections/approvals")
def nc_approvals(scope: str = "MINE", x_user: str = Header(None)):
    return N.approval_queue(x_user, scope.upper())


@router.get("/approval-levels")
def approval_levels():
    """How many different people approve each kind of approval (Admin → Settings → Approval levels)."""
    from . import requests as RQ
    return {"levels": RQ.settings(), "labels": RQ.approval_labels()}


@router.put("/approval-levels")
def approval_levels_save(body: dict = Body(...), x_user: str = Header(None)):
    from . import requests as RQ
    RQ.save_settings(body, x_user)
    return approval_levels()


@router.get("/connections/existing")
def nc_existing(acc_no: str, reason: str = "", purpose: str = ""):
    """Look up the existing account an application refers to (additional connection, change of ownership, re-opening)."""
    return N.existing(acc_no, (purpose or N.purpose_of(reason)).upper())


@router.get("/data-archive")
def data_archive(acc_no: str = ""):
    from .archive import listing, retention_days
    return {"rows": listing(acc_no or None), "retention_days": retention_days()}


@router.post("/data-archive/purge")
def data_archive_purge(x_user: str = Header(None)):
    from .archive import purge
    return purge(x_user or "system")


@router.get("/connections/stages")
def nc_stages(stage: str = "", q: str = "", service: str = ""):
    return N.listing("", q, stage_=stage or "", service=service)


# ------------------------------------------------------------------ sewer works & sewer basis
@router.get("/sewer-works")
def sw_list(status: str = "OPEN", q: str = "", crew: str = ""):
    return S.listing(status, q, crew) | S.summary()


@router.get("/sewer-works/{jid}")
def sw_detail(jid: int):
    return S.detail(jid)


@router.put("/sewer-works/{jid}/assign")
def sw_assign(jid: int, body: dict = Body(...), x_user: str = Header(None)):
    return S.assign(jid, body.get("crew", ""), body.get("due_date"), x_user, bool(body.get("send_message", True)))


@router.put("/sewer-works/{jid}/install")
def sw_install(jid: int, body: dict = Body(...), x_user: str = Header(None)):
    return S.install(jid, body, x_user)


@router.put("/sewer-works/{jid}/cancel")
def sw_cancel(jid: int, body: dict = Body(...), x_user: str = Header(None)):
    return S.cancel(jid, body.get("reason", ""), x_user)


@router.get("/accounts/{acc}/sewer-basis")
def sb_get(acc: str):
    return S.basis(acc)


@router.put("/accounts/{acc}/sewer-basis")
def sb_set(acc: str, body: dict = Body(...), x_user: str = Header(None)):
    return S.set_basis(acc, body, x_user)


# ------------------------------------------------------------------ account adjustments (credit / debit notes)
@router.get("/adjustments/options")
def adj_options():
    from . import adjustments as A
    return A.options()


@router.get("/adjustments/bill")
def adj_bill(acc_no: str, period: str):
    from . import adjustments as A
    return A.bill(acc_no, period)


@router.get("/adjustments/invoices")
def adj_invoices(acc_no: str, bill_type: str = ""):
    from . import adjustments as A
    return A.invoices(acc_no, bill_type)


@router.get("/adjustments/previous")
def adj_previous(acc_no: str):
    from . import adjustments as A
    return A.previous_system(acc_no)


@router.post("/adjustments/calc")
def adj_calc(body: dict = Body(...)):
    from . import adjustments as A
    return A.calc(str(body.get("acc_no") or ""), str(body.get("kind") or "").upper(), body.get("lines") or [])


@router.get("/adjustments")
def adj_list(status: str = "", q: str = "", kind: str = "", category: str = "", acc_no: str = "", mine: str = ""):
    from . import adjustments as A
    return A.listing(status, q, kind, category, acc_no, mine)


@router.post("/adjustments")
def adj_create(body: dict = Body(...), x_user: str = Header(None)):
    from . import adjustments as A
    return A.create(body, x_user)


@router.get("/adjustments/{aid}")
def adj_detail(aid: int):
    from . import adjustments as A
    return A.detail(aid)


@router.get("/adjustments/{aid}/pdf")
def adj_pdf(aid: int):
    from fastapi.responses import Response
    from . import adjustments as A
    return Response(A.note_pdf(aid), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="adjustment_{aid}.pdf"'})


@router.post("/adjustments/{aid}/approve")
def adj_approve(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from . import adjustments as A
    return A.decide(aid, True, body.get("note"), x_user)


@router.post("/adjustments/{aid}/reject")
def adj_reject(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from . import adjustments as A
    return A.decide(aid, False, body.get("note"), x_user)


@router.put("/adjustments/{aid}/cancel")
def adj_cancel(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from . import adjustments as A
    return A.cancel(aid, body.get("reason", ""), x_user)


@router.post("/adjustments/{aid}/reverse")
def adj_reverse(aid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from . import adjustments as A
    return A.reverse(aid, body.get("reason", ""), x_user)


# ------------------------------------------------------------------ payment tag (public: paybill validation, USSD, agents)
@public.get("/pay-tag/{tag}")
def tag_lookup(tag: str, req: Request):
    from ..ratelimit import client_ip, limit
    limit(f"site-lookup:{client_ip(req)}", 30, 600)          # v4.13: same budget as the site look-up, so tags cannot be walked
    return M.pay_tag(tag)


# ------------------------------------------------------------------ CRM API (X-CRM-Key)
def _key(k):
    M.check_key(k)


@crm.get("/catalog")
def crm_catalog(x_crm_key: str = Header(None)):
    _key(x_crm_key)
    from .requests import COMPLAINT_CATS
    return {"services": plain(refdata.services()), "zones": plain(db.fetch_all("SELECT DISTINCT zone, scheme FROM zone_map ORDER BY 1")),
            "lead_statuses": M.STATUS_LABEL, "sources": M.SOURCES, "interests": M.INTERESTS, "segments": M.SEGMENTS,
            "stages": N.STAGES, "applicant_types": N.APPLICANT_TYPES, "sewer_basis": N.SEWER_BASIS, "events": M.EVENTS,
            "complaint_categories": COMPLAINT_CATS,
            "ticket_categories": [{"code": x["code"], "name": x["public_name"], "subs": [{"code": y["code"], "name": y["public_name"]} for y in x["subs"]]}
                                  for x in __import__("app.crm.tickets", fromlist=["categories"]).categories(include_restricted=True, public=True)],
            "campaigns": plain(db.fetch_all("SELECT id, code, name, status, crm_id FROM cis_campaigns ORDER BY id DESC"))}


@crm.post("/leads")
def crm_lead_upsert(body: dict = Body(...), x_crm_key: str = Header(None)):
    """Create or update a lead by the CRM's own id (crm_id)."""
    _key(x_crm_key)
    cid = str(body.get("crm_id") or "").strip()
    if not cid:
        raise HTTPException(400, "crm_id is required")
    if body.get("campaign_crm_id") and not body.get("campaign_id"):
        cp = db.fetch_one("SELECT id FROM cis_campaigns WHERE crm_id=%s", (body["campaign_crm_id"],))
        body["campaign_id"] = cp and cp["id"]
    ex = db.fetch_one("SELECT id FROM cis_leads WHERE crm_id=%s", (cid,))
    clean = {k: v for k, v in body.items() if k not in ("id", "force", "campaign_crm_id", "lead_no")}
    r = M.save_lead({**clean, "id": ex["id"]} if ex else {**clean, "source": body.get("source") or "CRM", "force": True}, "crm", "CRM")
    return {**r, "created": not ex}


@crm.get("/leads/{key}")
def crm_lead_get(key: str, x_crm_key: str = Header(None)):
    _key(x_crm_key)
    r = db.fetch_one("SELECT id FROM cis_leads WHERE crm_id=%s OR lead_no=%s", (key, key))
    if not r:
        raise HTTPException(404, "Lead not found")
    return M.lead(r["id"])


@crm.get("/applications/{tag}")
def crm_application(tag: str, x_crm_key: str = Header(None)):
    _key(x_crm_key)
    return M.pay_tag(tag)


@crm.get("/accounts/{acc}")
def crm_account(acc: str, x_crm_key: str = Header(None)):
    _key(x_crm_key)
    from .common import balances
    a = db.fetch_one("SELECT acc_no, name, mobile, email, status, service, category, zone, route, plot_no, meter_no, sewer_basis FROM cis_accounts WHERE acc_no=%s", (acc,))
    if not a:
        raise HTTPException(404, "Account not found")
    b = balances([acc]).get(acc) or {}
    return {**plain(a), "status_label": refdata.status(a["status"]).get("label"), "balance": float(b.get("balance") or 0)}


@crm.post("/tickets")
def crm_ticket(body: dict = Body(...), x_crm_key: str = Header(None)):
    """A complaint / enquiry from an outside system: opens a ticket in the CRM module (v4.0). Send `subcategory` (a CRM code such as
    TEC-NOWATER) or one of the older `category` values; the reply carries the ticket reference."""
    _key(x_crm_key)
    from ..crm import tickets as T
    ext = {"external_id": body.get("crm_ticket_id") or body.get("external_id")}
    if body.get("subcategory"):
        return T.create({**body, "fields": {**(body.get("fields") or {}), **ext}, "short_message": body.get("short_message") or body.get("description")},
                        "integration", (body.get("channel") or "EMAIL").upper(), strict=False)
    return T.from_legacy({**body, "fields": ext}, "integration", (body.get("channel") or "EMAIL").upper())


@crm.post("/meter-reads")
def gateway_meter_reads(body: dict = Body(...), x_crm_key: str = Header(None)):
    """Meter Data Gateway (v4.1): smart (AMI) and walk-by radio (AMR) meter reads from any head-end system.
    Body: {"vendor": "...", "reads": [{"meter_no", "read_at" (ISO), "value", "unit": "m3"|"l", "flags": ["LEAK", ...], "source": "AMI"|"AMR"}]}"""
    _key(x_crm_key)
    from .m2c import ingest
    return ingest(body.get("reads") or [], body.get("vendor"))


@crm.get("/events")
def crm_events(after: int = 0, limit: int = 200, x_crm_key: str = Header(None)):
    """Pull mode: events after the last id the CRM has seen (oldest first)."""
    _key(x_crm_key)
    return plain(db.fetch_all("SELECT id, event, entity, ref, payload, created_at FROM cis_crm_events WHERE id > %s ORDER BY id LIMIT %s",
                              (after, min(limit, 1000))))


@crm.post("/events/ack")
def crm_ack(body: dict = Body(...), x_crm_key: str = Header(None)):
    _key(x_crm_key)
    ids = [int(i) for i in body.get("ids") or []]
    db.execute("UPDATE cis_crm_events SET status='SENT', sent_at=now(), error='acknowledged by the CRM' WHERE id = ANY(%s)", (ids,))
    return {"acknowledged": len(ids)}
