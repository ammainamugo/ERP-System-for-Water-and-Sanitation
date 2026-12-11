"""/api/tax (module tax): the calendar, returns (prepare, approve, file, slip, pay), the registers, the files for iTax,
reconciliations, withholding VAT certificates received, and the bill-run check against eTIMS."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from .. import db
from ..cis import etims_feed as CISE
from ..etims import core as E
from . import common as C
from . import feed  # noqa: F401
from . import returns as R
from . import vat as V

router = APIRouter(prefix="/api/tax", tags=["tax"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _m(v) -> date:
    return C.month1(v) if v else C.add_months(C.month1(date.today()), -1)


@router.get("")
def overview():
    last = C.add_months(C.month1(date.today()), -1)
    cal = R.calendar()
    vat = V.compute(last)
    run = CISE.latest_bill_run()
    cov = CISE.bill_run(run) if run else None
    return plain({"month": last, "calendar": cal, "vat": vat, "bill_run": {k: cov[k] for k in ("period", "bills", "counts", "complete")} if cov else None,
                  "etims": E.overview(), "pin": C.setting("pin"),
                  "recons": [{k: r[k] for k in ("kind", "period", "uploaded_at")} | {"matched": r["result"].get("matched"), "ours": r["result"].get("ours")}
                             for r in V.reconciliations()[:6]]})


@router.get("/settings")
def settings():
    return {"settings": C.settings(), "obligations": plain(R.obligations())}


@router.put("/settings")
def put_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


@router.put("/obligations/{code}")
def obligation(req: Request, code: str, body: dict = Body(...)):
    return plain(R.save_obligation(code.upper(), body, _me(req)))


# ------------------------------------------------------------------------------------------------ calendar and returns
@router.get("/calendar")
def calendar(date_from: str = "", date_to: str = ""):
    return plain(R.calendar(date.fromisoformat(date_from) if date_from else None, date.fromisoformat(date_to) if date_to else None))


@router.get("/returns")
def returns(period: str = ""):
    m = _m(period)
    R.ensure(m)
    return plain([R.get(r["id"]) for r in db.fetch_all("SELECT id FROM tax_returns WHERE period=%s ORDER BY due_date, obligation", (m,))])


@router.get("/returns/{rid}")
def one(rid: int):
    return plain(R.get(rid))


@router.post("/returns/{rid}/prepare")
def prepare(req: Request, rid: int, body: dict = Body(default={})):
    return plain(R.prepare(rid, body, _me(req)))


@router.post("/returns/{rid}/approve")
def approve(req: Request, rid: int, body: dict = Body(default={})):
    return plain(R.approve(rid, _me(req), body.get("note")))


@router.post("/returns/{rid}/file")
def file(req: Request, rid: int, body: dict = Body(...)):
    return plain(R.file(rid, body, _me(req)))


@router.post("/returns/{rid}/slip")
def slip(req: Request, rid: int, body: dict = Body(default={})):
    return plain(R.slip(rid, body, _me(req)))


@router.post("/returns/{rid}/pay")
def pay(req: Request, rid: int, body: dict = Body(...)):
    return plain(R.pay(rid, body, _me(req)))


@router.get("/returns/{rid}/download")
def download(rid: int):
    r = R.get(rid)
    name, raw = R.return_files(r)
    return Response(raw, media_type="application/zip" if name.endswith(".zip") else "text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# the accountant's two clicks: last month's VAT and withholding files
@router.get("/files/vat/{period}")
def vat_files(period: str):
    name, raw = V.files(_m(period))
    return Response(raw, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/files/withholding/{period}")
def wht_files(period: str):
    name, raw = R.withholding_files(_m(period))
    return Response(raw, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------------------------------------ registers
@router.get("/vat")
def vat(period: str = ""):
    return plain(V.compute(_m(period)))


@router.get("/registers/sales")
def sales(period: str = "", limit: int = 2000):
    rows = V.sales(_m(period))
    return plain({"rows": rows[:limit], "count": len(rows)})


@router.get("/registers/purchases")
def purchases(period: str = ""):
    return plain(V.purchases(_m(period)))


@router.get("/credits")
def credits(period: str = ""):
    return plain(V.credits(_m(period)))


@router.post("/credits")
def credit_add(req: Request, body: dict = Body(...)):
    return plain(V.add_credit(body, _me(req)))


@router.get("/bill-run")
def bill_run(period: str = ""):
    p = _m(period) if period else (CISE.latest_bill_run() or _m(""))
    return plain(CISE.bill_run(p))


@router.get("/reconciliations")
def recons(period: str = ""):
    return plain(V.reconciliations(_m(period) if period else None))


@router.post("/reconcile/purchases")
async def recon_purchases(req: Request, file: UploadFile = File(...), period: str = Form(...)):
    return plain(V.reconcile_purchases(await file.read(), file.filename or "", period, _me(req)["username"]))


@router.post("/reconcile/sales")
async def recon_sales(req: Request, file: UploadFile = File(...), period: str = Form(...)):
    return plain(E.reconcile(await file.read(), file.filename or "", period, _me(req)["username"]))
