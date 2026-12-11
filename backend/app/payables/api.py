"""/api/payables (module payables: view; add = capture suppliers, orders, GRNs, invoices, vouchers, runs; edit = supplier records
and the rules; approve = payment details, orders, invoices, vouchers, runs, accepting variances, reversing a GRN)."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from . import common as C
from . import feed, invoices as I, orders as O, payments as PM, reports as R, suppliers as SUP  # noqa: F401

router = APIRouter(prefix="/api/payables", tags=["payables"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _need(u: dict, action: str):
    if action not in ((u.get("rights") or {}).get("payables") or []):
        raise HTTPException(403, f"This needs the payables {action} right")


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _date(v):
    return date.fromisoformat(str(v)[:10]) if v else None


@router.get("")
def overview():
    return plain(R.overview())


@router.get("/settings")
def settings():
    return {**C.settings(), "wht_classes": plain(I.wht_classes())}


@router.put("/settings")
def put_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


# ------------------------------------------------------------------------------------------------ suppliers
@router.get("/suppliers")
def suppliers(q: str = "", status: str = ""):
    return plain(SUP.listing(q, status.upper()))


@router.post("/suppliers")
def supplier_add(req: Request, body: dict = Body(...)):
    return plain(SUP.save(body, _me(req)))


@router.get("/suppliers/{sid}")
def supplier(sid: str):
    if not sid.isdigit():
        from .. import db
        r = db.fetch_one("SELECT id FROM ap_suppliers WHERE code=%s", (sid,))
        if not r:
            raise HTTPException(404, "Supplier not found")
        sid = str(r["id"])
    s = SUP.get(int(sid))
    return plain({**s, "statement": R.statement(int(sid)), "payable_block": SUP.payable(s)})


@router.put("/suppliers/{sid}")
def supplier_edit(req: Request, sid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    body = {k: v for k, v in body.items() if k not in ("bank", "mpesa", "method")}       # payment details go through their own approval
    return plain(SUP.save(body, u, sid))


@router.post("/suppliers/{sid}/payment-details")
def supplier_payment(req: Request, sid: int, body: dict = Body(...)):
    return plain(SUP.propose_payment(sid, body, _me(req)))


@router.post("/suppliers/{sid}/payment-details/approve")
def supplier_payment_approve(req: Request, sid: int, body: dict = Body(default={})):
    return plain(SUP.approve_payment(sid, _me(req), body.get("note")))


@router.post("/suppliers/{sid}/payment-details/reject")
def supplier_payment_reject(req: Request, sid: int, body: dict = Body(...)):
    return plain(SUP.reject_payment(sid, _me(req), body.get("note") or ""))


@router.post("/suppliers/{sid}/status")
def supplier_status(req: Request, sid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(SUP.set_status(sid, (body.get("status") or "").upper(), body.get("reason") or "", u))


@router.post("/suppliers/{sid}/kra-check")
def supplier_check(req: Request, sid: int):
    return plain(SUP.kra_check(sid, _me(req)))


@router.get("/suppliers/{sid}/statement")
def supplier_statement(sid: int, d0: str = "", d1: str = ""):
    return plain(R.statement(sid, _date(d0), _date(d1)))


# ------------------------------------------------------------------------------------------------ orders and goods received
@router.get("/orders")
def orders(status: str = "", supplier_id: int | None = None, q: str = ""):
    return plain(O.listing(status.upper(), supplier_id, q))


@router.post("/orders")
def order_add(req: Request, body: dict = Body(...)):
    return plain(O.create(body, _me(req)))


@router.get("/orders/{oid}")
def order(oid: str):
    return plain(O.by_no(oid) if not oid.isdigit() else O.get(int(oid)))


@router.post("/orders/{oid}/submit")
def order_submit(req: Request, oid: int):
    return plain(O.submit(oid, _me(req)))


@router.post("/orders/{oid}/approve")
def order_approve(req: Request, oid: int, body: dict = Body(default={})):
    return plain(O.approve(oid, _me(req), body.get("note")))


@router.post("/orders/{oid}/reject")
def order_reject(req: Request, oid: int, body: dict = Body(...)):
    return plain(O.reject(oid, _me(req), body.get("note") or ""))


@router.post("/orders/{oid}/cancel")
def order_cancel(req: Request, oid: int, body: dict = Body(...)):
    return plain(O.cancel(oid, _me(req), body.get("reason") or ""))


@router.post("/orders/{oid}/receive")
def order_receive(req: Request, oid: int, body: dict = Body(...)):
    return plain(O.receive(oid, body, _me(req)))


@router.post("/grns/{gid}/reverse")
def grn_reverse(req: Request, gid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return plain(O.reverse_grn(gid, u, body.get("reason") or ""))


# ------------------------------------------------------------------------------------------------ invoices
@router.get("/invoices")
def invoices(status: str = "", supplier_id: int | None = None, q: str = "", due_by: str = ""):
    return plain(I.listing(status.upper(), supplier_id, q, _date(due_by)))


@router.post("/invoices")
def invoice_add(req: Request, body: dict = Body(...)):
    return plain(I.capture(body, _me(req)))


@router.get("/invoices/{iid}")
def invoice(iid: str):
    if not iid.isdigit():
        from .. import db
        r = db.fetch_one("SELECT id FROM ap_invoices WHERE inv_no=%s", (iid,))
        if not r:
            raise HTTPException(404, "Invoice not found")
        iid = str(r["id"])
    return plain(I.get(int(iid)))


@router.post("/invoices/{iid}/refresh")
def invoice_refresh(iid: int):
    return plain(I.refresh(iid))


@router.post("/invoices/{iid}/submit")
def invoice_submit(req: Request, iid: int):
    return plain(I.submit(iid, _me(req)))


@router.post("/invoices/{iid}/approve")
def invoice_approve(req: Request, iid: int, body: dict = Body(default={})):
    return plain(I.approve(iid, _me(req), body.get("note")))


@router.post("/invoices/{iid}/reject")
def invoice_reject(req: Request, iid: int, body: dict = Body(...)):
    return plain(I.reject(iid, _me(req), body.get("note") or ""))


@router.post("/invoices/{iid}/accept-variance")
def invoice_variance(req: Request, iid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return plain(I.accept_variance(iid, body.get("note") or "", u))


@router.post("/invoices/{iid}/cancel")
def invoice_cancel(req: Request, iid: int, body: dict = Body(default={})):
    return plain(I.cancel(iid, _me(req), body.get("reason") or ""))


@router.post("/invoices/{iid}/hold")
def invoice_hold(req: Request, iid: int, body: dict = Body(...)):
    return plain(I.set_hold(iid, bool(body.get("hold")), body.get("reason") or "", _me(req)))


# ------------------------------------------------------------------------------------------------ vouchers and runs
@router.get("/vouchers")
def vouchers(status: str = "", supplier_id: int | None = None):
    return plain(PM.vlist(status.upper(), supplier_id))


@router.post("/vouchers")
def voucher_add(req: Request, body: dict = Body(...)):
    return plain(PM.prepare(body, _me(req)))


@router.get("/vouchers/{vid}")
def voucher(vid: str):
    if not vid.isdigit():
        from .. import db
        r = db.fetch_one("SELECT id FROM ap_vouchers WHERE voucher_no=%s", (vid,))
        if not r:
            raise HTTPException(404, "Voucher not found")
        vid = str(r["id"])
    return plain(PM.vget(int(vid)))


@router.post("/vouchers/{vid}/approve")
def voucher_approve(req: Request, vid: int, body: dict = Body(default={})):
    return plain(PM.vapprove(vid, _me(req), body.get("note")))


@router.post("/vouchers/{vid}/reject")
def voucher_reject(req: Request, vid: int, body: dict = Body(...)):
    return plain(PM.vreject(vid, _me(req), body.get("note") or ""))


@router.post("/vouchers/{vid}/retry")
def voucher_retry(req: Request, vid: int):
    return plain(PM.retry_failed(vid, _me(req)))


@router.get("/vouchers/{vid}/remittance.pdf")
def voucher_remittance(vid: int):
    return Response(PM.remittance_pdf(vid), media_type="application/pdf")


@router.get("/runs")
def runs():
    return plain(PM.rlist())


@router.post("/runs")
def run_add(req: Request, body: dict = Body(...)):
    return plain(PM.create_run(body, _me(req)))


@router.get("/runs/{rid}")
def run(rid: str):
    if not rid.isdigit():
        from .. import db
        r = db.fetch_one("SELECT id FROM ap_runs WHERE run_no=%s", (rid,))
        if not r:
            raise HTTPException(404, "Run not found")
        rid = str(r["id"])
    return plain(PM.rget(int(rid)))


@router.post("/runs/{rid}/kra-check")
def run_check(req: Request, rid: int):
    return plain(PM.check_run(rid, _me(req)))


@router.post("/runs/{rid}/remove/{vid}")
def run_remove(req: Request, rid: int, vid: int):
    return plain(PM.remove_from_run(rid, vid, _me(req)))


@router.post("/runs/{rid}/approve")
def run_approve(req: Request, rid: int, body: dict = Body(default={})):
    return plain(PM.approve_run(rid, _me(req), body.get("note")))


@router.get("/runs/{rid}/file")
def run_file(req: Request, rid: int):
    u = _me(req)
    _need(u, "approve")
    r = PM.rget(rid)
    if r["status"] not in ("APPROVED", "COMPLETED"):
        raise HTTPException(409, "The bank file exists once the run is approved")
    data = PM.bank_file(rid)
    ext = "xml" if r["format"] == "PAIN001" else "csv"
    return Response(data, media_type="application/xml" if ext == "xml" else "text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{r["run_no"]}.{ext}"', "X-SHA256": r["file_sha"] or ""})


# ------------------------------------------------------------------------------------------------ reports
@router.get("/ageing")
def ageing(as_at: str = ""):
    return plain(R.ageing(_date(as_at)))


@router.get("/due")
def due(by: str = ""):
    return plain(R.due(_date(by) or date.today()))


@router.get("/wht")
def wht(month: str = "", kind: str = "WHT"):
    r = R.wht_return(_date(month) or date.today(), kind.upper())
    r.pop("csv")
    return plain(r)


@router.get("/wht/export")
def wht_csv(month: str = "", kind: str = "WHT"):
    r = R.wht_return(_date(month) or date.today(), kind.upper())
    return Response(r["csv"], media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{kind.lower()}-{r["month"]:%Y-%m}.csv"'})
