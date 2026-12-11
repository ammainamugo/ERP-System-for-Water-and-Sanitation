"""HTTP endpoints of the one ledger and of statement reconciliation (v4.5)."""
from typing import Optional

from fastapi import APIRouter, Body, File, Form, Header, HTTPException, Response, UploadFile

from . import ledger as L
from . import recon as R
from .integrity import _has

router = APIRouter(prefix="/api/cis", tags=["one ledger, reconciliation"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _file(data: bytes, name: str):
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------ one ledger
@router.get("/ledger/receipts")
def receipts(q: str = "", acc_no: str = "", date_from: str = "", date_to: str = "", origin: str = "", limit: int = 300):
    return L.receipts(q, acc_no, date_from, date_to, origin.upper(), min(limit, 2000))


@router.get("/ledger/invoices")
def invoices(q: str = "", acc_no: str = "", period: str = "", origin: str = "", limit: int = 300):
    return L.invoices(q, acc_no, period, origin.upper(), min(limit, 2000))


@router.get("/ledger/coverage")
def coverage(months: int = 18):
    return L.coverage(months)


@router.get("/ledger/templates/{kind}")
def data_template(kind: str):
    if kind not in L.TEMPLATES:
        raise HTTPException(404, "No template for that")
    return _file(*L.template(kind))


# ------------------------------------------------------------------ statement reconciliation
@router.get("/recon/template/{channel}")
def recon_template(channel: str):
    if channel.upper() not in R.TEMPLATES:
        raise HTTPException(404, "Choose mpesa or bank")
    return _file(*R.template(channel))


@router.get("/recon/runs")
def runs():
    return R.runs()


@router.post("/recon/runs")
async def create(file: UploadFile = File(...), channel: str = Form(...), period_from: str = Form(...), period_to: str = Form(...),
                 bank_account: Optional[str] = Form(None), x_user: str = Header(None)):
    if not file.filename.lower().endswith((".csv", ".xlsx", ".xls", ".xlsm", ".txt")):
        raise HTTPException(400, "Upload the statement as CSV or Excel (as exported by the bank or the M-Pesa portal)")
    return R.create_run(await file.read(), file.filename, channel, period_from, period_to, bank_account or "", x_user)


@router.get("/recon/runs/{rid}")
def run(rid: int, status: str = ""):
    return R.run(rid, status)


@router.get("/recon/runs/{rid}/export")
def export(rid: int):
    return _file(*R.export(rid))


@router.post("/recon/runs/{rid}/rematch")
def rematch(rid: int, x_user: str = Header(None)):
    return R.rematch(rid, x_user)


@router.post("/recon/runs/{rid}/approve")
def approve(rid: int, x_user: str = Header(None)):
    return R.approve(rid, x_user)


@router.post("/recon/runs/{rid}/cancel")
def cancel(rid: int, body: dict = Body({}), x_user: str = Header(None)):
    return R.cancel(rid, body.get("note") or "", x_user)


@router.post("/recon/items/{iid}/resolve")
def resolve(iid: int, body: dict = Body(...), x_user: str = Header(None)):
    if (body.get("action") or "").upper() == "POST" and not _has(x_user, "bank_recon", "edit"):
        raise HTTPException(403, "Posting a receipt from the statement needs the reconciliation edit right")
    return R.resolve(iid, body, x_user)
