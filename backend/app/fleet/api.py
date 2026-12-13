"""/api/fleet (module fleet). /my/… is for everyone (the requisitions right): asking for a trip, and the driver's own tickets
(start and finish with the odometer) on the phone."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile

from .. import db
from ..approvals import service as S
from . import common as C
from . import costs as K
from . import feed  # noqa: F401
from . import register as R
from . import telemetry as TM
from . import tickets as T

router = APIRouter(prefix="/api/fleet", tags=["fleet"])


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
    e = K.efficiency(m)
    return plain({"month": m.replace(day=1), "vehicles": db.fetch_one("""SELECT count(*) FILTER (WHERE status<>'DISPOSED') n, count(*) FILTER (WHERE status='ACTIVE') active,
                                                         count(*) FILTER (WHERE status='IN_REPAIR') repair, count(*) FILTER (WHERE status='GROUNDED') grounded FROM fleet_vehicles"""),
                  "out": T.listing("OUT"), "requested": len(T.listing("REQUESTED")), "flagged": len(TM.fuel("FLAGGED")), "due": R.service_due(),
                  "expiring": R.expiring(), "efficiency": e, "km": sum((r["km"] for r in e["rows"]), Decimal(0)),
                  "litres": sum((r["litres"] for r in e["rows"]), Decimal(0)), "fuel_amount": sum((r["amount"] for r in e["rows"]), Decimal(0)),
                  "open_incidents": len(R.incidents("OPEN")), "kinds": C.KINDS, "docs": C.DOCS, "targets": C.TARGETS})


@router.get("/settings")
def settings():
    return C.settings()


@router.put("/settings")
def save_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


@router.get("/worst")
def worst(month: str = ""):
    return plain(K.worst_trips(C.as_date(month, C.today())))


# ------------------------------------------------------------------------------------------------ register
@router.get("/vehicles")
def vehicles(q: str = "", kind: str = "", status: str = ""):
    return plain(R.vehicles(q, kind, status))


@router.post("/vehicles")
def save_vehicle(req: Request, body: dict = Body(...)):
    return plain(R.save_vehicle(body, _me(req)))


@router.get("/vehicles/{ref}")
def vehicle(ref: str):
    return plain(R.get(ref))


@router.post("/vehicles/{vid}/odometer")
def odometer(vid: int, req: Request, body: dict = Body(...)):
    R.read_odometer(vid, body.get("odometer"), C.user(_me(req)))
    return plain(R.get(vid))


@router.post("/vehicles/{vid}/documents")
def add_document(vid: int, req: Request, body: dict = Body(...)):
    return plain(R.add_document(vid, body, _me(req)))


@router.post("/vehicles/{vid}/schedules")
def save_schedule(vid: int, req: Request, body: dict = Body(...)):
    return plain(R.save_schedule(vid, body, _me(req)))


@router.post("/vehicles/{vid}/services")
def record_service(vid: int, req: Request, body: dict = Body(...)):
    return plain(R.record_service(vid, body, _me(req)))


@router.post("/vehicles/{vid}/incidents")
def open_incident(vid: int, req: Request, body: dict = Body(...)):
    return plain(R.open_incident(vid, body, _me(req)))


@router.post("/incidents/{iid}/close")
def close_incident(iid: int, req: Request, body: dict = Body(default={})):
    return plain(R.close_incident(iid, body, _me(req)))


@router.get("/incidents")
def incidents(status: str = ""):
    return plain(R.incidents(status))


@router.get("/drivers")
def drivers():
    return plain(R.drivers())


@router.post("/drivers")
def save_driver(req: Request, body: dict = Body(...)):
    return plain(R.save_driver(body, _me(req)))


@router.get("/due")
def due():
    return plain({"services": R.service_due(), "expiring": R.expiring()})


# ------------------------------------------------------------------------------------------------ work tickets
@router.get("/tickets")
def tickets(status: str = "", vehicle: str = "", q: str = ""):
    return plain(T.listing(status, vehicle=vehicle, q=q))


@router.post("/tickets")
def new_ticket(req: Request, body: dict = Body(...)):
    return plain(T.create(body, _me(req)))


@router.get("/tickets/{tid}")
def ticket(tid: str):
    return plain(T.get(tid))


@router.post("/tickets/{tid}/approve")
def approve_ticket(tid: str, req: Request, body: dict = Body(default={})):
    return plain(T.approve(tid, body, _me(req)))


@router.post("/tickets/{tid}/reject")
def reject_ticket(tid: str, req: Request, body: dict = Body(...)):
    return plain(T.reject(tid, _me(req), body.get("note")))


@router.post("/tickets/{tid}/cancel")
def cancel_ticket(tid: str, req: Request, body: dict = Body(default={})):
    return plain(T.cancel(tid, _me(req), body.get("reason")))


@router.post("/tickets/{tid}/start")
def start_ticket(tid: str, req: Request, body: dict = Body(default={})):
    return plain(T.start(tid, {**body, "for_driver": True}, _me(req)))


@router.post("/tickets/{tid}/finish")
def finish_ticket(tid: str, req: Request, body: dict = Body(default={})):
    return plain(T.finish(tid, {**body, "for_driver": True}, _me(req)))


# ------------------------------------------------------------------------------------------------ trips, fuel, tank
@router.get("/trips")
def trips(vehicle: str = "", date_from: str = "", date_to: str = ""):
    return plain(TM.trips(vehicle, date_from or None, date_to or None))


@router.post("/trips/import")
async def import_trips(req: Request, file: UploadFile = File(...)):
    return plain(TM.import_trips_file(await file.read(), file.filename, _me(req)))


@router.post("/trips/pull")
def pull_trips(req: Request, body: dict = Body(default={})):
    return plain(TM.pull_trips(body.get("day"), C.user(_me(req))))


@router.get("/fuel")
def fuel(status: str = "", vehicle: str = "", date_from: str = "", date_to: str = ""):
    return plain(TM.fuel(status, vehicle, date_from or None, date_to or None))


@router.post("/fuel/import")
async def import_fuel(req: Request, file: UploadFile = File(...), source: str = Form("CARD")):
    return plain(TM.import_fuel_file(await file.read(), file.filename, source, _me(req)))


@router.post("/fuel")
def add_fuel(req: Request, body: dict = Body(...)):
    return plain(TM.import_fuel([body], body.get("source") or "MANUAL", C.user(_me(req))))


@router.post("/fuel/{fid}/clear")
def clear_fuel(fid: int, req: Request, body: dict = Body(...)):
    return plain(TM.clear(fid, body.get("note"), _me(req)))


@router.post("/tank")
def tank(req: Request, body: dict = Body(...)):
    return plain(TM.tank_readings(body.get("rows") or [], _me(req)))


# ------------------------------------------------------------------------------------------------ costs
@router.get("/efficiency")
def efficiency(month: str = ""):
    return plain(K.efficiency(C.as_date(month, C.today())))


@router.get("/costs")
def costs(month: str = ""):
    return plain({"rates": K.cost_per_km(C.as_date(month, C.today())), "runs": K.runs()})


@router.post("/allocations")
def prepare(req: Request, body: dict = Body(...)):
    return plain(K.prepare(body.get("month"), _me(req)))


@router.get("/allocations/{rid}")
def allocation(rid: str):
    return plain(K.run(rid))


@router.post("/allocations/{rid}/approve")
def approve_allocation(rid: str, req: Request, body: dict = Body(default={})):
    return plain(K.approve(rid, _me(req), body.get("note")))


@router.post("/allocations/{rid}/cancel")
def cancel_allocation(rid: str, req: Request):
    return plain(K.cancel(rid, _me(req)))


@router.post("/allocations/{rid}/reverse")
def reverse_allocation(rid: str, req: Request, body: dict = Body(...)):
    return plain(K.reverse(rid, _me(req), body.get("reason")))


# ------------------------------------------------------------------------------------------------ everyone: on the phone
@router.get("/my/tickets")
def my_tickets(req: Request):
    return plain(T.listing(mine=_me(req)["username"]))


@router.post("/my/tickets")
def my_new_ticket(req: Request, body: dict = Body(...)):
    return plain(T.create(body, _me(req)))


@router.get("/my/options")
def my_options(req: Request):
    from ..cis import ops as CO
    return plain({"targets": C.TARGETS, "jobs": CO.my_jobs(_me(req)["username"])})


@router.post("/my/tickets/{tid}/start")
def my_start(tid: str, req: Request, body: dict = Body(default={})):
    body.pop("for_driver", None)
    return plain(T.start(tid, body, _me(req)))


@router.post("/my/tickets/{tid}/finish")
def my_finish(tid: str, req: Request, body: dict = Body(default={})):
    body.pop("for_driver", None)
    return plain(T.finish(tid, body, _me(req)))
