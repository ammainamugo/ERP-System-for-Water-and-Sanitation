"""/api/etims: KRA eTIMS — overview, the signing queue, the item map, code lists, purchases, iTax reconciliation, PIN / TCC checks
and certification (v4.21). Access: tax (approve for the item map)."""
from __future__ import annotations

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile

from .. import db
from . import core, gava

router = APIRouter(prefix="/api/etims", tags=["etims"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _plain(x):
    import json
    from datetime import date, datetime
    from decimal import Decimal
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


@router.get("")
def overview():
    return _plain(core.overview())


@router.get("/docs")
def docs(status: str = "", q: str = "", limit: int = 200):
    return _plain(core.docs(status, q, max(1, min(1000, limit))))


@router.get("/docs/{doc_id}")
def doc(doc_id: int):
    return _plain(core.doc(doc_id))


@router.post("/docs/{doc_id}/resend")
def resend(req: Request, doc_id: int):
    return _plain(core.resend(doc_id, _me(req)["username"]))


@router.post("/sync")
def sync(req: Request):
    _me(req)
    out = core.sync()
    from ..hub import core as hub
    return _plain({"sync": out, "sent": hub.process("etims")})


@router.get("/items")
def items():
    return _plain({"items": core.items(), "classes": db.fetch_all("SELECT cd, name FROM etims_codes WHERE cd_cls='ITEM_CLASS' ORDER BY cd"),
                   "rates": db.fetch_all("SELECT * FROM etims_tax_rates ORDER BY tax_ty_cd, valid_from DESC")})


@router.put("/items/{key}")
def item_propose(req: Request, key: str, body: dict = Body(...)):
    return _plain(core.propose_item(key, body, _me(req)["username"]))


@router.post("/items/{key}/approve")
def item_approve(req: Request, key: str, body: dict = Body(default={})):
    return _plain(core.approve_item(key, _me(req)["username"], body.get("note")))


@router.post("/codes/sync")
def codes_sync(req: Request):
    _me(req)
    return _plain(core.sync_codes())


@router.get("/purchases")
def purchases(q: str = ""):
    return _plain(db.fetch_all("""SELECT * FROM etims_purchases WHERE %s = '' OR supplier_pin ILIKE %s OR supplier_name ILIKE %s OR inv_no=%s
                                  ORDER BY doc_date DESC NULLS LAST LIMIT 500""", (q, f"%{q}%", f"%{q}%", q)))


@router.post("/purchases/sync")
def purchases_sync(req: Request):
    _me(req)
    return _plain(core.sync_purchases())


@router.post("/reconcile")
async def reconcile(req: Request, file: UploadFile = File(...), period: str = Form(...)):
    return _plain(core.reconcile(await file.read(), file.filename or "schedule.csv", period, _me(req)["username"]))


@router.get("/reconciliations")
def reconciliations():
    return _plain(db.fetch_all("SELECT id, period, filename, rows, result, uploaded_by, uploaded_at FROM etims_recons ORDER BY id DESC LIMIT 50"))


@router.post("/kra/check")
def kra_check(req: Request, body: dict = Body(...)):
    return _plain(gava.check(body.get("kind") or "PIN", body.get("pin") or "", _me(req)["username"], body.get("tcc")))


@router.get("/kra/checks")
def kra_checks():
    return _plain(gava.history())


@router.post("/certify")
def certify(req: Request):
    u = _me(req)
    if "approve" not in ((u.get("rights") or {}).get("tax") or []):
        raise HTTPException(403, "Running the certification script needs the tax approve right")
    return _plain(core.certify(u["username"]))


@router.get("/certifications")
def certifications():
    return _plain(db.fetch_all("SELECT id, mode, passed, failed, run_by, run_at, dms_id, results FROM etims_cert_runs ORDER BY id DESC LIMIT 20"))
