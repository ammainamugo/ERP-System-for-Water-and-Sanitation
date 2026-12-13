"""/api/insight: the report builder, saved and scheduled reports, role dashboards, the WASREB and board packs.
/api/admin/phase-gates: the phase gates."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from ..dms import core as dms
from ..perf import periods as PP
from . import builder as BL
from . import dashboards as DB
from . import gates as G
from . import packs as PK
from . import schedules as SC
from .datasets import available

dms.record("REPORT", "Report", ("reports", "view"), path=lambda r: "/insight?tab=saved")

router = APIRouter(prefix="/api/insight", tags=["reporting"])
gates = APIRouter(prefix="/api/admin/phase-gates", tags=["phase gates"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _file(raw: bytes, name: str, fmt: str) -> Response:
    mt = "application/pdf" if fmt == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(raw, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})


def _period(d0: str, d1: str) -> tuple[date, date]:
    if d0 and d1:
        return date.fromisoformat(d0[:10]), date.fromisoformat(d1[:10])
    fy = PP.fy_of(date.today())
    return PP.fy_start(fy), date.today()


# ------------------------------------------------------------------------------------------------ builder
@router.get("/datasets")
def datasets(req: Request):
    return {"datasets": available(BL.rights_of(_me(req)["username"])), "relative": BL.RELATIVE, "ops": list(BL.OPS), "aggs": list(BL.AGGS), "buckets": BL.BUCKETS}


@router.post("/builder/preview")
def run(req: Request, body: dict = Body(...)):
    return plain(BL.run(body, _me(req)["username"]))


@router.post("/builder/drill/preview")
def drill(req: Request, body: dict = Body(...)):
    return plain(BL.drill(body.get("spec") or {}, body.get("row") or {}, _me(req)["username"]))


@router.get("/builder/export")
def export(req: Request, spec: str, format: str = "xlsx", title: str = "Report"):
    res = BL.run(json.loads(spec), _me(req)["username"], limit=BL.MAX_ROWS)
    fmt = "pdf" if format == "pdf" else "xlsx"
    return _file(BL.pdf(res, title) if fmt == "pdf" else BL.xlsx(res, title), title.replace('"', "")[:60], fmt)


@router.get("/reports")
def reports(req: Request):
    return plain(BL.saved(_me(req)["username"]))


@router.post("/reports")
def save(req: Request, body: dict = Body(...)):
    return plain(BL.save(body, _me(req)["username"]))


@router.delete("/reports/{rid}")
def delete(rid: int, req: Request):
    return BL.delete(rid, _me(req)["username"])


@router.get("/reports/{rid}/export")
def report_export(rid: int, req: Request, format: str = "xlsx"):
    r = BL.get(rid)
    res = BL.run(r["spec"], _me(req)["username"], limit=BL.MAX_ROWS)
    fmt = "pdf" if format == "pdf" else "xlsx"
    return _file(BL.pdf(res, r["name"]) if fmt == "pdf" else BL.xlsx(res, r["name"]), r["name"].replace('"', "")[:60], fmt)


@router.get("/schedules")
def schedules(report_id: int | None = None):
    return plain(SC.listing(report_id))


@router.post("/schedules")
def schedule(req: Request, body: dict = Body(...)):
    return plain(SC.save(body, _me(req)["username"]))


@router.post("/schedules/{sid}/send")
def send_now(sid: int, req: Request):
    _me(req)
    return plain(SC.deliver(sid))


@router.get("/schedules/{sid}/deliveries")
def deliveries(sid: int):
    return plain(SC.deliveries(sid))


# ------------------------------------------------------------------------------------------------ dashboards and packs
@router.get("/dashboards/{role}")
def dashboard(role: str, req: Request):
    return plain(DB.dashboard(role, _me(req)["username"]))


@router.get("/dashboards/{role}/reconcile")
def reconcile(role: str):
    return plain(DB.reconcile(role))


@router.get("/packs/wasreb")
def wasreb(d0: str = "", d1: str = "", format: str = "json"):
    a, b = _period(d0, d1)
    p = PK.wasreb(a, b)
    if format in ("xlsx", "pdf"):
        return _file(PK.wasreb_xlsx(p) if format == "xlsx" else PK.wasreb_pdf(p), f"WASREB-KPIs-{a}-{b}", format)
    return plain(p)


@router.get("/packs/board")
def board(req: Request, d0: str = "", d1: str = ""):
    a, b = _period(d0, d1)
    return _file(PK.board_pack(a, b, _me(req)["username"]), f"Board-pack-{a}-{b}", "pdf")


@router.get("/settings")
def settings():
    return PK.settings()


@router.put("/settings")
def save_settings(req: Request, body: dict = Body(...)):
    return PK.save_settings(body, _me(req)["username"])


# ------------------------------------------------------------------------------------------------ phase gates
@gates.get("")
def gate_status():
    return plain({"cutover": G.CUTOVER, "gates": G.status()})


@gates.post("/{phase}/sign")
def gate_sign(phase: int, req: Request, body: dict = Body(default={})):
    return plain(G.sign(phase, _me(req)["username"], body.get("note")))


@gates.post("/{phase}/withdraw")
def gate_withdraw(phase: int, req: Request, body: dict = Body(...)):
    return plain(G.withdraw(phase, _me(req)["username"], body.get("note")))


@gates.put("/{phase}/owner")
def gate_owner(phase: int, req: Request, body: dict = Body(...)):
    return G.set_owner(phase, body.get("username"), _me(req)["username"])


@gates.get("/{phase}/history")
def gate_history(phase: int):
    return plain(G.history(phase))


@gates.post("/bc-trial-balance")
def bc_tb(req: Request, body: dict = Body(...)):
    return plain(G.import_bc_tb(body.get("month"), body.get("csv"), _me(req)["username"]))
