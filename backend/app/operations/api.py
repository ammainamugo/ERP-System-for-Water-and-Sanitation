"""/api/ops (module operations): production and quality, sewer and treatment, exhausters and the septic register, assets and
maintenance. /api/ops/my/… for everyone (the requisitions right): a driver's exhauster jobs and a technician's work orders on the
phone. /api/public/ops/exhauster: quote and book from the web (USSD and WhatsApp gateways post here with their channel)."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile

from .. import db
from . import common as C
from . import feed  # noqa: F401
from . import network as N
from . import onsite as O
from . import production as PD

router = APIRouter(prefix="/api/ops", tags=["operations"])
public = APIRouter(prefix="/api/public/ops", tags=["exhauster booking"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


# ------------------------------------------------------------------------------------------------ overview and settings
@router.get("")
def overview(month: str = ""):
    m = C.as_date(month, C.today())
    k = PD.kpis(m)
    return plain({"month": m.replace(day=1), "kpis": k, "logs_today": {"missing": PD.missing_logs(C.today())},
                  "compliance": PD.compliance("OPEN"), "trend": PD.trend(14),
                  "jobs": db.fetch_one("""SELECT count(*) FILTER (WHERE status NOT IN ('CLOSED','CANCELLED')) open, count(*) FILTER (WHERE status='DONE') done,
                                                 count(*) FILTER (WHERE status NOT IN ('CLOSED','CANCELLED') AND due_at < now()) overdue,
                                                 count(*) FILTER (WHERE kind='BURST' AND opened_at > now() - interval '7 days') bursts_7d,
                                                 count(*) FILTER (WHERE kind IN ('BLOCKAGE','OVERFLOW') AND opened_at > now() - interval '7 days') sewer_7d
                                          FROM ops_work_orders"""),
                  "exhausters": db.fetch_one("""SELECT count(*) FILTER (WHERE status='QUOTED') quoted, count(*) FILTER (WHERE status='PAID') waiting,
                                                       count(*) FILTER (WHERE status IN ('SCHEDULED','ON_SITE','DISCHARGED')) active,
                                                       count(*) FILTER (WHERE status='CLOSED' AND closed_at > now() - interval '30 days') done_30d
                                                FROM ops_exhauster_jobs"""),
                  "septic_due": len(O.septic(due=True)), "due_plans": len([p for p in N.plans() if p["due"]]),
                  "kinds": {"works": C.WORKS_KINDS, "assets": C.ASSET_KINDS, "jobs": C.WO_KINDS}})


@router.get("/settings")
def settings():
    return C.settings()


@router.put("/settings")
def save_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


# ------------------------------------------------------------------------------------------------ production
@router.get("/works")
def works():
    return plain(PD.works())


@router.post("/works")
def save_works(req: Request, body: dict = Body(...)):
    return plain(PD.save_works(body, _me(req)))


@router.get("/logs")
def logs(works: str = "", d0: str = "", d1: str = ""):
    return plain(PD.logs(works, C.as_date(d0), C.as_date(d1)))


@router.post("/logs")
def log_day(req: Request, body: dict = Body(...)):
    return plain(PD.log_day(body, _me(req), source=(body.get("source") or "MANUAL").upper() if (body.get("source") or "").upper() in ("APP", "SCADA") else "MANUAL"))


@router.get("/logs/missing")
def missing(day: str = ""):
    return plain(PD.missing_logs(C.as_date(day, C.today())))


@router.get("/params")
def params(kind: str = ""):
    return plain(PD.params(kind))


@router.post("/params")
def save_param(req: Request, body: dict = Body(...)):
    return plain(PD.save_param(body, _me(req)))


@router.get("/tests")
def tests(works: str = "", kind: str = "", days: int = 30):
    return plain(PD.tests(works, kind, days))


@router.post("/tests")
def record_test(req: Request, body: dict = Body(...)):
    return plain(PD.record_test(body, _me(req)))


@router.get("/compliance")
def compliance(status: str = "OPEN"):
    return plain(PD.compliance(status))


@router.post("/compliance/{cid}/close")
def close_compliance(cid: int, req: Request, body: dict = Body(...)):
    return plain(PD.close_compliance(cid, body, _me(req)))


@router.get("/sludge")
def sludge(works: str = ""):
    return plain(PD.sludge(works))


@router.post("/sludge")
def add_sludge(req: Request, body: dict = Body(...)):
    return plain(PD.add_sludge(body, _me(req)))


@router.get("/zones")
def zones():
    return PD.zones()


@router.get("/balance")
def balance(zone: str, month: str = ""):
    return plain(PD.water_balance(zone, C.as_date(month, C.today())))


@router.post("/balance")
def save_balance(req: Request, body: dict = Body(...)):
    return plain(PD.save_dma_input(body, _me(req)))


@router.get("/nrw")
def nrw(month: str = ""):
    return plain(PD.nrw_by_zone(C.as_date(month, C.today())))


@router.get("/kpis")
def kpis(month: str = ""):
    return plain(PD.kpis(C.as_date(month, C.today())))


# ------------------------------------------------------------------------------------------------ assets and maintenance
@router.get("/assets")
def assets(kind: str = "", zone: str = "", q: str = ""):
    return plain(N.assets(kind, zone, q))


@router.post("/assets")
def save_asset(req: Request, body: dict = Body(...)):
    return plain(N.save_asset(body, _me(req)))


@router.get("/assets/{ref}")
def asset(ref: str):
    return plain(N.history(ref))


@router.get("/map")
def map_data(layers: str = ""):
    return plain(N.map_data(layers))


@router.get("/plans")
def plans():
    return plain(N.plans())


@router.post("/plans")
def save_plan(req: Request, body: dict = Body(...)):
    return plain(N.save_plan(body, _me(req)))


@router.post("/plans/check")
def check_plans(req: Request):
    return {"opened": N.check_pm(None, C.user(_me(req)))}


@router.get("/jobs")
def jobs(status: str = "", kind: str = "", assigned: str = "", open: bool = False):
    return plain(N.listing(status, kind, assigned, open))


@router.post("/jobs")
def open_job(req: Request, body: dict = Body(...)):
    return plain(N.open_wo(body, _me(req)))


@router.get("/jobs/{ref}")
def job(ref: str):
    return plain(N.get(ref))


@router.post("/jobs/{ref}/assign")
def assign(ref: str, req: Request, body: dict = Body(...)):
    return plain(N.assign(ref, body, _me(req)))


@router.post("/jobs/{ref}/link")
def link(ref: str, req: Request, body: dict = Body(...)):
    return plain(N.link_asset(ref, body, _me(req)))


@router.post("/jobs/{ref}/start")
def start(ref: str, req: Request):
    return plain(N.start(ref, _me(req)))


@router.post("/jobs/{ref}/labour")
def labour(ref: str, req: Request, body: dict = Body(...)):
    return plain(N.add_labour(ref, body, _me(req)))


@router.post("/jobs/{ref}/spares")
def spares(ref: str, req: Request, body: dict = Body(...)):
    return plain(N.issue_spares(ref, body, _me(req)))


@router.post("/jobs/{ref}/photos")
async def photo(ref: str, req: Request, stage: str = Form(...), file: UploadFile = File(...)):
    return plain(N.add_photo(ref, await file.read(), file.filename, stage, _me(req)))


@router.post("/jobs/{ref}/complete")
def complete(ref: str, req: Request, body: dict = Body(...)):
    return plain(N.complete(ref, body, _me(req)))


@router.post("/jobs/{ref}/close")
def close(ref: str, req: Request, body: dict = Body(default={})):
    return plain(N.close(ref, _me(req), body.get("note")))


@router.post("/jobs/{ref}/cancel")
def cancel(ref: str, req: Request, body: dict = Body(...)):
    return plain(N.cancel(ref, _me(req), body.get("note")))


@router.post("/scada/alarm")
def scada(req: Request, body: dict = Body(...)):
    return plain(N.scada_alarm(body, _me(req)))


@router.post("/crm/sync")
def crm_sync(req: Request):
    return {"opened": N.sync_tickets(C.user(_me(req)))}


@router.get("/analytics")
def analytics(months: int = 12):
    return plain(N.analytics(months))


# ------------------------------------------------------------------------------------------------ on-site sanitation
@router.get("/septic")
def septic(q: str = "", due: bool = False):
    return plain(O.septic(q, due))


@router.post("/septic")
def save_septic(req: Request, body: dict = Body(...)):
    return plain(O.save_septic(body, _me(req)))


@router.post("/septic/reminders")
def reminders(req: Request):
    return plain(O.reminders(None, C.user(_me(req))))


@router.get("/exhauster/quote")
def quote(tank_m3: float, distance_km: float = 0, informal: bool = False):
    return plain(O.quote(tank_m3, distance_km, informal))


@router.get("/exhauster")
def exhauster(status: str = "", day: str = ""):
    return plain(O.listing(status, day or None))


@router.get("/exhauster/board")
def board(day: str = ""):
    return plain(O.board(day or None))


@router.post("/exhauster")
def ex_request(req: Request, body: dict = Body(...)):
    return plain(O.request(body, _me(req), body.get("channel") or "OFFICE"))


@router.get("/exhauster/{ref}")
def ex_get(ref: str):
    return plain(O.get(ref))


@router.post("/exhauster/{ref}/pay")
def ex_pay(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.pay(ref, body, _me(req)))


@router.post("/exhauster/{ref}/schedule")
def ex_schedule(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.schedule(ref, body, _me(req)))


@router.post("/exhauster/{ref}/pickup")
def ex_pickup(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.pickup(ref, body, _me(req), for_driver=True))


@router.post("/exhauster/{ref}/discharge")
def ex_discharge(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.discharge(ref, body, _me(req), for_driver=True))


@router.post("/exhauster/{ref}/close")
def ex_close(ref: str, req: Request):
    return plain(O.close(ref, _me(req)))


@router.post("/exhauster/{ref}/cancel")
def ex_cancel(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.cancel(ref, _me(req), body.get("note")))


# ------------------------------------------------------------------------------------------------ the phone (/my/: everyone)
@router.get("/my/exhauster")
def my_exhauster(req: Request):
    return plain([j for j in O.listing("", None, _me(req)["username"]) if j["status"] in ("SCHEDULED", "ON_SITE", "DISCHARGED")])


@router.get("/my/stp")
def my_stp():
    return plain([w for w in PD.works(True) if w["kind"] == "STP"])


@router.post("/my/exhauster/{ref}/pickup")
def my_pickup(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.pickup(ref, body, _me(req)))


@router.post("/my/exhauster/{ref}/discharge")
def my_discharge(ref: str, req: Request, body: dict = Body(...)):
    return plain(O.discharge(ref, body, _me(req)))


@router.get("/my/jobs")
def my_jobs(req: Request):
    return plain(N.listing("", "", _me(req)["username"], True))


def _mine(ref: str, req: Request) -> dict:
    w = N.get(ref)
    if (w["assigned_to"] or "").lower() != _me(req)["username"].lower():
        raise HTTPException(403, f"{w['no']} is not assigned to you")
    return w


@router.post("/my/jobs/{ref}/start")
def my_start(ref: str, req: Request):
    _mine(ref, req)
    return plain(N.start(ref, _me(req)))


@router.post("/my/jobs/{ref}/labour")
def my_labour(ref: str, req: Request, body: dict = Body(...)):
    _mine(ref, req)
    return plain(N.add_labour(ref, {**body, "who": _me(req)["username"]}, _me(req)))


@router.post("/my/jobs/{ref}/photos")
async def my_photo(ref: str, req: Request, stage: str = Form(...), file: UploadFile = File(...)):
    _mine(ref, req)
    return plain(N.add_photo(ref, await file.read(), file.filename, stage, _me(req)))


@router.post("/my/jobs/{ref}/complete")
def my_complete(ref: str, req: Request, body: dict = Body(...)):
    _mine(ref, req)
    return plain(N.complete(ref, body, _me(req)))


# ------------------------------------------------------------------------------------------------ public booking
@public.get("/exhauster/quote")
def public_quote(tank_m3: float, distance_km: float = 0, informal: bool = False):
    q = O.quote(tank_m3, distance_km, informal)
    return plain({k: q[k] for k in ("loads", "per_load", "total", "basis")})


@public.post("/exhauster")
def public_request(body: dict = Body(...)):
    ch = (body.get("channel") or "WEB").upper()
    if ch not in ("WEB", "USSD", "WHATSAPP", "APP"):
        raise HTTPException(400, "Channel: web, USSD, WhatsApp or app")
    # an account number typed on the web is not trusted (the office links the job to an account after checking who is asking)
    j = O.request({k: body.get(k) for k in ("name", "phone", "latitude", "longitude", "landmark", "access_notes", "tank_m3", "distance_km", "informal",
                                            "kind")}, f"public:{(body.get('phone') or '')[-9:]}", ch)
    return plain({k: j[k] for k in ("no", "quote", "quote_basis", "trips", "status")})
