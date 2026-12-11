"""/api/fixed-assets (module fixed_assets). The staff app reaches /scan, /counts (to verify) and /maintenance."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from .. import access, db
from . import capitalise as CAP
from . import changes as CH
from . import common as C
from . import counts as CT
from . import depreciation as DEP
from . import feed  # noqa: F401
from . import register as RG
from . import reports as RP

router = APIRouter(prefix="/api/fixed-assets", tags=["fixed assets"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _need(u: dict, action: str):
    if action not in ((u.get("rights") or {}).get("fixed_assets") or []):
        raise HTTPException(403, f"This needs the fixed assets {action} right")


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _date(v):
    return date.fromisoformat(str(v)[:10]) if v else None


@router.get("")
def overview(as_at: str = ""):
    d = _date(as_at)
    t = RP.tie_out(d)
    return plain({"summary": RP.summary(d), "tie_out": {k: t[k] for k in ("agrees", "register_carrying", "ledger_carrying", "waiting", "cwip")},
                  "waiting": len(CAP.waiting()), "projects": CAP.projects(), "runs": DEP.runs()[:6], "requests": len(CH.listing()),
                  "counts": CT.counts("OPEN"), "forecast": DEP.forecast(12), "methods": RG.METHODS, "conventions": RG.CONVENTIONS,
                  "disposals": C.DISPOSALS, "conditions": C.CONDITIONS,
                  "unverified": db.fetch_one("""SELECT count(*) n FROM fa_assets WHERE status='ACTIVE' AND NOT is_group
                                                AND (last_seen_at IS NULL OR last_seen_at < now() - interval '1 year')""")["n"]})


@router.get("/settings")
def settings():
    return C.settings()


@router.put("/settings")
def put_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


# ------------------------------------------------------------------------------------------------ classes, locations
@router.get("/classes")
def classes():
    return plain(RG.classes())


@router.post("/classes")
def class_save(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(RG.save_class(body, u))


@router.get("/locations")
def locations():
    return plain(RG.locations())


@router.post("/locations")
def location_save(req: Request, body: dict = Body(...)):
    return plain(RG.save_location(body, _me(req)))


# ------------------------------------------------------------------------------------------------ register
@router.get("/assets")
def assets(q: str = "", class_code: str = "", location: str = "", status: str = "ACTIVE", department: str = "", category: str = "", as_at: str = "",
           network: str = ""):
    return plain(RG.listing(q, class_code, location, status.upper(), department, category, _date(as_at), network))


@router.get("/assets/{ref}")
def asset(ref: str, as_at: str = ""):
    return plain(RG.card(ref, _date(as_at)))


@router.put("/assets/{ref}")
def asset_edit(req: Request, ref: str, body: dict = Body(...)):
    return plain(RG.edit(ref, body, _me(req)))


@router.post("/assets/{ref}/transfer")
def asset_transfer(req: Request, ref: str, body: dict = Body(...)):
    return plain(RG.transfer(ref, body, _me(req)))


@router.post("/assets/{ref}/gis")
def asset_gis(req: Request, ref: str, body: dict = Body(...)):
    return plain(RG.link_gis(ref, body.get("layer") or "", body.get("feature_id") or "", _me(req)))


@router.post("/assets/{ref}/maintenance")
def asset_maint(req: Request, ref: str, body: dict = Body(...)):
    return plain(RG.record_maintenance(ref, body, _me(req)))


@router.post("/assets/{ref}/components")
def asset_component(req: Request, ref: str, body: dict = Body(...)):
    return plain(CAP.add_component(ref, body, _me(req)))


@router.get("/register.xlsx")
def register_xlsx(as_at: str = ""):
    return Response(RP.register_xlsx(_date(as_at)), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="fixed-asset-register-{as_at or date.today()}.xlsx"'})


@router.get("/map")
def asset_map(class_code: str = "", category: str = ""):
    return plain(RG.map_points(class_code, category))


# ------------------------------------------------------------------------------------------------ capitalisation
@router.get("/waiting")
def waiting(q: str = ""):
    return plain(CAP.waiting(q))


@router.get("/projects")
def projects():
    return plain(CAP.projects())


@router.post("/capitalise")
def capitalise(req: Request, body: dict = Body(...)):
    return plain(CAP.capitalise(body, _me(req)))


@router.get("/take-on/template")
def takeon_template():
    return Response(CAP.template(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="fixed-asset-register-template.xlsx"'})


@router.post("/take-on")
async def takeon(req: Request, file: UploadFile = File(...), as_at: str = Form(...), commit: str = Form("false")):
    u = _me(req)
    if commit == "true":
        _need(u, "edit")
    return plain(CAP.take_on(await file.read(), file.filename, as_at, u, commit == "true"))


# ------------------------------------------------------------------------------------------------ depreciation
@router.get("/depreciation")
def dep_runs():
    return plain({"runs": DEP.runs(), "forecast": DEP.forecast(12)})


@router.post("/depreciation")
def dep_prepare(req: Request, body: dict = Body(...)):
    return plain(DEP.prepare(body.get("period"), _me(req)))


@router.get("/depreciation/{rid}")
def dep_run(rid: int):
    return plain(DEP.get(rid))


@router.post("/depreciation/{rid}/approve")
def dep_approve(req: Request, rid: int, body: dict = Body(default={})):
    return plain(DEP.approve(rid, _me(req), body.get("note")))


@router.post("/depreciation/{rid}/cancel")
def dep_cancel(req: Request, rid: int):
    return plain(DEP.cancel(rid, _me(req)))


@router.post("/depreciation/{rid}/reverse")
def dep_reverse(req: Request, rid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return plain(DEP.reverse(rid, u, body.get("reason") or ""))


# ------------------------------------------------------------------------------------------------ revaluation, impairment, disposal
@router.get("/changes")
def changes(status: str = "SUBMITTED"):
    return plain(CH.listing(status.upper()))


@router.post("/changes/preview")
def change_preview(body: dict = Body(...)):
    return plain(CH.preview(body.get("kind") or "", body.get("asset") or "", body))


@router.post("/changes")
def change_request(req: Request, body: dict = Body(...)):
    return plain(CH.request(body.get("kind") or "", body.get("asset") or "", body, _me(req)))


@router.get("/changes/{rid}")
def change(rid: str):
    return plain(CH.get(rid))


@router.post("/changes/{rid}/approve")
def change_approve(req: Request, rid: str, body: dict = Body(default={})):
    return plain(CH.approve(rid, _me(req), body.get("note")))


@router.post("/changes/{rid}/reject")
def change_reject(req: Request, rid: str, body: dict = Body(...)):
    return plain(CH.reject(rid, _me(req), body.get("note") or ""))


@router.post("/changes/{rid}/cancel")
def change_cancel(req: Request, rid: str):
    return plain(CH.cancel(rid, _me(req)))


# ------------------------------------------------------------------------------------------------ tags, scanning and counts
@router.get("/scan/{tag:path}")
def scan(tag: str):
    return plain(CT.scan(tag))


@router.get("/labels.pdf")
def labels(req: Request, ids: str = "", class_code: str = "", location: str = ""):
    if ids:
        sel = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    else:
        sel = [r["id"] for r in RG.listing("", class_code, location)]
    from ..config import COMPANY
    return Response(CT.labels_pdf(sel, access.url("staff", req), COMPANY["short"]), media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="asset-labels.pdf"'})


@router.get("/counts")
def counts(status: str = ""):
    return plain(CT.counts(status.upper()))


@router.post("/counts")
def count_open(req: Request, body: dict = Body(...)):
    return plain(CT.open_count(body, _me(req)))


@router.get("/counts/{cid}")
def count(cid: str):
    return plain(CT.get(cid))


@router.post("/counts/{cid}/scan")
def count_scan(req: Request, cid: str, body: dict = Body(...)):
    return plain(CT.verify(cid, body, _me(req)))


@router.post("/counts/{cid}/close")
def count_close(req: Request, cid: str):
    u = _me(req)
    _need(u, "edit")
    return plain(CT.close(cid, u))


# ------------------------------------------------------------------------------------------------ GIS and the movement schedule
@router.post("/gis/import")
async def gis_import(req: Request, file: UploadFile = File(...), layer: str = Form(...), id_field: str = Form(...)):
    return plain(RG.import_gis(await file.read(), layer, id_field, _me(req)))


@router.get("/gis")
def gis(layer: str = ""):
    return plain(RG.gis_status(layer or None))


@router.get("/reports/movement")
def movement(date_from: str, date_to: str):
    return plain(RP.movement(_date(date_from), _date(date_to)))


@router.get("/reports/tie-out")
def tie_out(as_at: str = ""):
    return plain(RP.tie_out(_date(as_at)))
