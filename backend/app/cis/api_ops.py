"""HTTP endpoints: meters & map, customer journey, payments, refunds, debt collection, disconnections, the phone
app and the M-Pesa call-backs."""
import csv
import io
import os
from datetime import datetime, date, timedelta

from fastapi import APIRouter, Body, Header, HTTPException, Request
from fastapi.responses import Response

from .. import db, documents
from ..auth import core as auth
from . import billing as B
from . import customers as C
from . import ops as O
from . import revenue as R
from . import exceptions as X
from .common import plain

router = APIRouter(prefix="/api/cis", tags=["field operations, customer service, revenue protection"])
public = APIRouter(prefix="/api/public", tags=["call-backs"])


def _u(req: Request) -> dict:
    return req.scope.get("state", {}).get("user") or {}


def _need(req, module, action):
    auth.need(_u(req), module, action)


def _pdf(data: bytes, name: str):
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


# ------------------------------------------------------------------ meters
@router.get("/meters/stock")
def stock(status: str = "", q: str = ""):
    return O.stock(status, q)


@router.post("/meters/stock")
def receive(body: dict, x_user: str = Header(None)):
    return O.receive(body, x_user)


@router.put("/meters/stock/{serial}")
def stock_status(serial: str, body: dict, x_user: str = Header(None)):
    return O.set_stock_status(serial, body.get("status"), body.get("note"), x_user)


@router.get("/meters/jobs")
def jobs(status: str = "", kind: str = "", q: str = "", technician: str = ""):
    return O.jobs(status, kind, q, technician)


@router.get("/meters/technicians")
def technicians():
    return O.technicians()


@router.get("/meters/jobs/{jid}")
def job(jid: int):
    return O.job(jid)


@router.post("/meters/jobs")
def requisition(body: dict, x_user: str = Header(None)):
    return O.requisition(body, x_user)


@router.post("/meters/jobs/{jid}/approve")
def approve_job(jid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from .levels import gated
    return gated("meter_job", jid, x_user, lambda: O.decide(jid, True, body.get("note"), x_user), body.get("note"))


@router.post("/meters/jobs/{jid}/reject")
def reject_job(jid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return O.decide(jid, False, body.get("note"), x_user)


@router.put("/meters/jobs/{jid}/issue")
def issue(jid: int, body: dict, x_user: str = Header(None)):
    return O.issue(jid, body.get("serial", ""), body.get("technician") or None, x_user)


@router.put("/meters/jobs/{jid}/assign")
def assign(jid: int, body: dict, x_user: str = Header(None)):
    return O.assign(jid, body.get("technician", ""), body.get("scheduled_for"), x_user)


@router.put("/meters/jobs/{jid}/install")
def install(jid: int, body: dict, x_user: str = Header(None)):
    return O.install(jid, {**body, "on_behalf": True}, x_user)


@router.put("/meters/jobs/{jid}/cancel")
def cancel_job(jid: int, body: dict, x_user: str = Header(None)):
    return O.cancel(jid, body.get("reason", ""), x_user)


# ------------------------------------------------------------------ map
@router.get("/map/points")
def map_points(layer: str = "status", zone: str = "", route: str = "", q: str = ""):
    return O.map_points(layer, zone, route, q)


@router.get("/map/locate")
def locate(q: str):
    return O.locate(q)


# ------------------------------------------------------------------ customer journey
@router.get("/leads")
def leads(status: str = "", q: str = ""):
    return C.leads(status, q)


@router.post("/leads")
def add_lead(body: dict, x_user: str = Header(None)):
    return C.save_lead(body, x_user)


@router.put("/leads/{lid}")
def edit_lead(lid: int, body: dict, x_user: str = Header(None)):
    return C.save_lead({**body, "id": lid}, x_user)


@router.get("/applications")
def applications(status: str = "", q: str = ""):
    return C.applications(status, q)


@router.get("/applications/fees")
def fees():
    return C.fees()


@router.put("/applications/fees")
def save_fees(body: dict, x_user: str = Header(None)):
    return C.save_fees(body, x_user)


@router.get("/applications/{aid}")
def application(aid: int):
    return C.application(aid)


@router.get("/customers/{acc_no}")
def customer(acc_no: str):
    return C.customer_summary(acc_no)


# ------------------------------------------------------------------ v4.10 account closures (stage by stage) and the account audit trail
from fastapi import Request as _Req  # noqa: E402
from . import closures as CL  # noqa: E402


@router.get("/closures")
def closures_queue(stage: str = "OPEN", q: str = ""):
    return CL.queue(stage, q)


@router.post("/closures")
def closures_start(body: dict, x_user: str = Header(None)):
    return CL.start((body.get("acc_no") or "").strip(), x_user, body.get("reason"), body.get("crm_ticket"))


@router.get("/closures/{cid}")
def closures_case(cid: int):
    return CL.case(cid)


@router.post("/closures/{cid}/final-bill")
def closures_final(cid: int, body: dict, x_user: str = Header(None)):
    return CL.final_bill(cid, body.get("final_reading"), x_user)


@router.post("/closures/{cid}/meter-removed")
def closures_meter(cid: int, body: dict, x_user: str = Header(None)):
    return CL.meter_removed(cid, body, x_user)


@router.post("/closures/{cid}/settle")
def closures_settle(req: _Req, cid: int, body: dict, x_user: str = Header(None)):
    return CL.settle(cid, body, x_user, req.client.host if req.client else None)


@router.post("/closures/{cid}/resend")
def closures_resend(req: _Req, cid: int, x_user: str = Header(None)):
    return CL.resend_code(cid, x_user, req.client.host if req.client else None)


@router.post("/closures/{cid}/verify")
def closures_verify(cid: int, body: dict, x_user: str = Header(None)):
    return CL.verify_transfer(cid, body.get("code"), x_user)


@router.post("/closures/{cid}/approve")
def closures_approve(cid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return CL.approve(cid, body, x_user)


@router.post("/closures/{cid}/cancel")
def closures_cancel(cid: int, body: dict, x_user: str = Header(None)):
    return CL.cancel(cid, body.get("reason") or "", x_user)


CHANGE_TYPE_SQL = """CASE WHEN ch.field='category' THEN 'TARIFF' WHEN ch.field='service' THEN 'SERVICE'
                          WHEN ch.reason ILIKE '%%closure%%' OR ch.reason ILIKE '%%termination%%' THEN 'CLOSURE'
                          WHEN ch.reason ILIKE '%%ownership%%' THEN 'OWNERSHIP' WHEN ch.field='status' THEN 'STATUS'
                          WHEN ch.field IN ('meter_no','meter_size','meter_dials') THEN 'METER' ELSE 'DETAILS' END"""
CHANGE_TYPES = {"DETAILS": "Account details", "TARIFF": "Tariff category", "SERVICE": "Service added / changed", "STATUS": "Status",
                "CLOSURE": "Closure", "OWNERSHIP": "Change of ownership", "METER": "Meter"}


@router.get("/account-audit")
def account_audit(acc: str = "", type: str = "", user: str = "", q: str = "", date_from: str = "", date_to: str = "", limit: int = 500):
    """Every change to an account, field by field: what, old -> new, why (request / closure), who asked, who approved, who applied."""
    w, a = ["TRUE"], []
    if acc:
        w.append("ch.acc_no=%s"); a.append(acc.strip())
    if type:
        w.append(f"({CHANGE_TYPE_SQL})=%s"); a.append(type)
    if user:
        w.append("(ch.by_user ILIKE %s OR rq.created_by ILIKE %s OR ap.by_users ILIKE %s)"); a += [f"%{user}%"] * 3
    if q:
        w.append("(ch.acc_no ILIKE %s OR ch.field ILIKE %s OR ch.old ILIKE %s OR ch.new ILIKE %s OR ch.reason ILIKE %s OR c.name ILIKE %s)"); a += [f"%{q}%"] * 6
    if date_from:
        w.append("ch.at >= %s"); a.append(date_from)
    if date_to:
        w.append("ch.at < %s::date + 1"); a.append(date_to)
    base = f"""FROM cis_account_changes ch LEFT JOIN cis_accounts c ON c.acc_no=ch.acc_no
               LEFT JOIN LATERAL (SELECT substring(ch.reason from '(SR[0-9]+|TRM[-0-9A-Z]+)') ref) x ON TRUE
               LEFT JOIN cis_requests rq ON rq.ref = x.ref
               LEFT JOIN LATERAL (SELECT string_agg(by_user, ', ' ORDER BY level) by_users FROM cis_approvals WHERE entity='request' AND ref=x.ref AND decision='APPROVED') ap ON TRUE
              WHERE {' AND '.join(w)}"""
    rows = db.fetch_all(f"""SELECT ch.id, ch.at, ch.acc_no, c.name, ch.field, ch.old, ch.new, ch.reason, ch.by_user, x.ref source_ref,
                                   rq.created_by requested_by, rq.channel, ap.by_users approved_by, {CHANGE_TYPE_SQL} change_type {base}
                             ORDER BY ch.at DESC, ch.id DESC LIMIT %s""", (*a, min(limit, 2000)))
    counts = {r["t"]: r["n"] for r in db.fetch_all(f"SELECT {CHANGE_TYPE_SQL} t, count(*) n {base} GROUP BY 1", a)}
    from .requests import UPDATABLE
    return {"rows": plain(rows), "counts": counts, "types": CHANGE_TYPES, "labels": {**UPDATABLE, "service": "Service", "meter_no": "Meter", "water_disconnected": "Water disconnected"}}


@router.get("/terminations")
def terminations(status: str = ""):
    return C.terminations(status)


@router.post("/terminations")
def terminate(body: dict, x_user: str = Header(None)):
    return C.request_termination(body, x_user)


@router.post("/terminations/{tid}/approve")
def approve_term(tid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from .levels import gated
    return gated("termination", tid, x_user, lambda: C.decide_termination(tid, True, body.get("note"), body.get("payee"), x_user), body.get("note"))


@router.post("/terminations/{tid}/reject")
def reject_term(tid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return C.decide_termination(tid, False, body.get("note"), None, x_user)


# ------------------------------------------------------------------ payment exceptions and adjustments
@router.get("/payments/exceptions")
def pay_exceptions(status: str = "OPEN", q: str = ""):
    return X.listing(status, q)


@router.post("/payments/exceptions")
def pay_exception_add(body: dict, x_user: str = Header(None)):
    return X.add_manual(body, x_user)


@router.get("/payments/exceptions/{eid}/suggest")
def pay_exception_suggest(eid: int):
    return X.suggest(eid)


@router.post("/payments/exceptions/{eid}/allocate")
def pay_exception_allocate(eid: int, body: dict, x_user: str = Header(None)):
    return X.allocate(eid, body, x_user)


@router.post("/payments/exceptions/{eid}/approve")
def pay_exception_approve(eid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from .levels import gated
    return gated("payment_exception", eid, x_user, lambda: X.decide(eid, True, body.get("note"), x_user), body.get("note"))


@router.post("/payments/exceptions/{eid}/reject")
def pay_exception_reject(eid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return X.decide(eid, False, body.get("note"), x_user)


@router.post("/payments/exceptions/{eid}/refund")
def pay_exception_refund(eid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return X.refund(eid, body, x_user)


@router.post("/payments/exceptions/{eid}/close/approve")
def pay_exception_close(eid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from .levels import gated
    return gated("exception_close", eid, x_user, lambda: X.close(eid, body.get("note", ""), x_user), body.get("note"))


@router.get("/payments/adjustments")
def pay_adjustments(days: int = 90):
    return X.adjustments(days)


@router.post("/payments/{no}/transfer/approve")
def pay_transfer(no: str, body: dict, x_user: str = Header(None)):
    return X.transfer_receipt(no, body, x_user)       # v4.3: opens a re-allocation case


# ------------------------------------------------------------------ payments and refunds
@router.get("/payments")
def payments(q: str = "", method: str = "", day: str = ""):
    return C.payments(q, method, day)


@router.post("/payments")
def receipt(body: dict, x_user: str = Header(None)):
    return C.receipt(body, x_user)


@router.post("/payments/{no}/reverse/approve")
def reverse(no: str, body: dict, x_user: str = Header(None)):
    return C.reverse_payment(no, body.get("reason", ""), x_user, body.get("reason_code") or "RV-04")    # v4.3: opens a reversal case


@router.get("/payments/{no}/pdf")
def receipt_pdf(no: str):
    return _pdf(C.receipt_pdf(no), f"{no}.pdf")


@router.get("/refunds")
def refunds(status: str = ""):
    return C.refunds(status)


@router.post("/refunds")
def request_refund(body: dict, x_user: str = Header(None)):
    return C.request_refund(body, x_user)


@router.post("/refunds/{rid}/approve")
def approve_refund(rid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    from .levels import gated
    return gated("refund", rid, x_user, lambda: C.decide_refund(rid, "approve", body, x_user), body.get("note"))


@router.post("/refunds/{rid}/reject")
def reject_refund(rid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return C.decide_refund(rid, "reject", body, x_user)


@router.put("/refunds/{rid}/paid")
def refund_paid(rid: int, body: dict, x_user: str = Header(None)):
    return C.decide_refund(rid, "paid", body, x_user)


# ------------------------------------------------------------------ debt collection


@router.get("/debt/account/{acc_no}")
def account_debt(acc_no: str):
    return R.account_debt(acc_no)


@router.get("/debt/settings")
def debt_settings():
    return R.settings()


@router.put("/debt/settings")
def save_debt_settings(body: dict, x_user: str = Header(None)):
    return R.save_settings(body, x_user)


@router.post("/debt/prompt")
def prompt(body: dict, x_user: str = Header(None)):
    return R.prompt(body, x_user)


@router.post("/debt/pay-prompt")
def pay_prompt(body: dict, x_user: str = Header(None)):
    return R.pay_prompt(body, x_user)


@router.post("/debt/actions")
def log_action(body: dict, x_user: str = Header(None)):
    return R.log_action(body, x_user)


@router.get("/debt/promises")
def promises(status: str = ""):
    return R.promises(status)


@router.post("/debt/promises")
def promise(body: dict, x_user: str = Header(None)):
    from .collections import promise as ptp           # v4.2: policy limit on promise length, one open promise at a time
    return ptp(body, x_user)


@router.get("/debt/plans")
def plans(status: str = ""):
    return R.plans(status)


@router.get("/debt/plans/quote")
def plan_quote(acc_no: str, down_payment: float | None = None, months: int | None = None):
    return R.plan_quote(acc_no, down_payment, months)


@router.get("/debt/plans/{pid}")
def plan(pid: int):
    return R.plan_detail(pid)


@router.post("/debt/plans")
def create_plan(body: dict, x_user: str = Header(None)):
    return R.create_plan(body, x_user)


@router.post("/debt/plans/{pid}/approve")
def approve_plan(pid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return R.decide_plan(pid, True, body.get("note"), x_user)     # v4.2: approval level follows the amount (collections policy)


@router.post("/debt/plans/{pid}/reject")
def reject_plan(pid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return R.decide_plan(pid, False, body.get("note"), x_user)


@router.get("/debt/outbox")
def outbox(status: str = ""):
    return R.outbox(status)


@router.get("/debt/outbox/export")
def outbox_export(status: str = "NOT_CONFIGURED"):
    rows = R.outbox(status, 100000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["phone", "message", "account", "kind", "created"])
    for r in rows:
        w.writerow([r["to_phone"], r["message"], r["acc_no"], r["kind"], r["created_at"]])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="sms_outbox.csv"'})


@router.post("/debt/outbox/send")
def outbox_send():
    from .messaging import send_queued
    return send_queued()


# ------------------------------------------------------------------ disconnections
@router.get("/disconnections")
def disconnections(status: str = "", q: str = "", assigned_to: str = ""):
    return R.disconnections(status, q, assigned_to)


@router.post("/disconnections/notices")
def notices(body: dict, x_user: str = Header(None)):
    return R.notices(body, x_user)


@router.post("/disconnections/order/approve")
def order(body: dict, x_user: str = Header(None)):
    return R.order(body, x_user)


@router.put("/disconnections/{did}/execute")
def execute(did: int, body: dict, x_user: str = Header(None)):
    return R.execute(did, body, x_user)


@router.put("/disconnections/{did}/cancel")
def cancel_order(did: int, body: dict, x_user: str = Header(None)):
    return R.cancel_order(did, body.get("reason", ""), x_user)


@router.post("/disconnections/{did}/reconnect")
def reconnect(did: int, x_user: str = Header(None)):
    return R.request_reconnection(did, x_user)


@router.get("/disconnections/sheet")
def sheet(assigned_to: str = "", status: str = "ORDERED"):
    """Printable list for officers without the phone app."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Spacer
    D = documents
    rows = R.disconnections(status, "", assigned_to)["rows"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=14 * mm)
    W = landscape(A4)[0] - 20 * mm
    data = [["Order", "Account", "Name", "Zone / route", "Plot / landmark", "Meter", "Balance", "Done", "Reading", "Remarks"]]
    for r in rows:
        data.append([r["order_no"], r["acc_no"], (r["name"] or "")[:28], f"{r['zone'] or ''} / {r['route'] or ''}",
                     f"{r['plot_no'] or ''} {r['landmark'] or ''}"[:28], r["meter_no"] or "", D.money(r["balance_now"]), "", "", ""])
    story = [D._header(W, "DISCONNECTION ORDERS" if status == "ORDERED" else "RECONNECTION ORDERS",
                       [("Officer", assigned_to or "all"), ("Printed", D.fdate(date.today())), ("Orders", str(len(rows)))]), Spacer(1, 4 * mm),
             D._grid(data, [28 * mm, 20 * mm, 48 * mm, 36 * mm, 42 * mm, 24 * mm, 22 * mm, 14 * mm, 18 * mm, W - 252 * mm], num_cols=(6,), size=7.5)]
    D._build(doc, story)
    return _pdf(buf.getvalue(), "disconnection_orders.pdf")


# ------------------------------------------------------------------ phone app
@router.get("/field/repairs")
def field_repairs(req: Request):
    from . import repairs as RP
    return RP.my_work(_u(req).get("username"))


@router.post("/field/repairs")
def field_repair_submit(body: dict, x_user: str = Header(None)):
    from . import repairs as RP
    return RP.submit(body, x_user)


@router.get("/meters/repairs")
def repairs_list(status: str = "SUBMITTED", acc_no: str = ""):
    from . import repairs as RP
    return RP.listing(status, acc_no)


@router.post("/meters/repairs/{no}/approve")
def repairs_decide(no: str, body: dict, x_user: str = Header(None)):
    from . import repairs as RP
    from .levels import gated
    if str(body.get("decision", "")).upper() == "REJECT":
        return RP.decide(no, "REJECT", body.get("note"), x_user)
    return gated("repair", no, x_user, lambda: RP.decide(no, body.get("decision", ""), body.get("note"), x_user), body.get("note"))


@router.get("/field/home")
def field_home(req: Request):
    u = _u(req)
    me = u.get("username")
    cyc = db.fetch_one("SELECT period, status FROM cis_cycles ORDER BY period DESC LIMIT 1")
    jobs_ = db.fetch_one("SELECT count(*) n FROM cis_meter_jobs WHERE status='ASSIGNED' AND lower(technician)=lower(%s)", (me,))["n"]
    disc = db.fetch_all("SELECT status, count(*) n FROM cis_disconnections WHERE status IN ('ORDERED','RECONNECT') AND lower(assigned_to)=lower(%s) GROUP BY 1", (me,))
    can = lambda m, a="view": auth.allowed(u, m, a)  # noqa: E731
    surveys = db.fetch_one("SELECT count(*) n FROM cis_applications WHERE status='SURVEY' AND lower(surveyor)=lower(%s)", (me,))["n"]
    repairs = db.fetch_one("""SELECT count(*) n FROM cis_requests WHERE lower(assigned_to)=lower(%s) AND status IN ('OPEN','IN_PROGRESS')
                              AND kind IN ('COMPLAINT','INCIDENT')""", (me,))["n"]
    return {"cycle": plain(cyc), "jobs": jobs_, "surveys": surveys, "repairs": repairs, "disconnections": {r["status"]: r["n"] for r in disc},
            "can": {"read": can("cis_readings", "add"), "install": can("meters", "edit"), "disconnect": can("disconnections", "edit"),
                    "collect": can("debt", "add"), "accounts": can("cis_accounts"), "map": can("map"), "receipt": can("payments", "add"),
                    "survey": can("customers", "edit"), "repair": can("field", "add") and (can("meters", "edit") or can("customers", "edit"))}}


@router.get("/field/account/{acc_no}")
def field_account(req: Request, acc_no: str):
    _need(req, "cis_accounts", "view")
    s = C.customer_summary(acc_no)
    a = s["account"]
    keep = ("acc_no", "name", "status", "service", "category", "zone", "route", "meter_no", "plot_no", "landmark", "mobile", "latitude", "longitude")
    # v4.6: the phone shows the same one-ledger rows as the back office and the customer's own app (system and uploaded history)
    from . import ledger as LG
    pays = [{"receipt_no": r["ref"], "paid_at": r["date"], "amount": r["amount"], "method": r["method"], "reference": r["reference"], "status": r["status"],
             "origin": r["origin"]} for r in LG.receipts(acc_no=acc_no, limit=8)]
    invs = [{"invoice_no": r["ref"], "inv_date": r["date"], "period": r["period"], "amount": r["amount"], "status": r["status"], "kind": r["kind"],
             "origin": r["origin"]} for r in LG.invoices(acc_no=acc_no, limit=8)]
    selfr = db.fetch_one("""SELECT period, cur_rdg, status, received_at, photo IS NOT NULL has_photo FROM cis_readings WHERE acc_no=%s AND source='SELF'
                            ORDER BY id DESC LIMIT 1""", (acc_no,))
    portal = db.fetch_one("SELECT count(*) n FROM portal_accounts WHERE acc_no=%s AND status='LINKED'", (acc_no,))["n"]
    out = {"account": {k: a.get(k) for k in keep}, "balance": s["balance"]["balance"], "last_paid": s["balance"].get("last_paid"),
           "invoices": invs, "payments": pays, "company": s["company"], "customer_reading": plain(selfr) if selfr else None,
           "on_app": bool(portal)}
    if auth.allowed(_u(req), "debt", "view"):
        d = R.account_debt(acc_no)
        out["debt"] = {"segment": (d["account"] or {}).get("segment"), "partial": (d["account"] or {}).get("partial"),
                       "promises": d["promises"][:3], "plans": d["plans"][:2]}
    return out


@router.get("/field/search")
def field_search(req: Request, q: str):
    _need(req, "cis_accounts", "view")
    return plain(db.fetch_all("""SELECT acc_no, name, meter_no, zone, route, status FROM cis_accounts
                                 WHERE acc_no ILIKE %s OR name ILIKE %s OR meter_no ILIKE %s OR mobile ILIKE %s ORDER BY acc_no LIMIT 30""",
                              (f"{q}%", f"%{q}%", f"%{q}%", f"%{q}%")))


@router.get("/field/account/{acc_no}/bill.pdf")
def field_bill(req: Request, acc_no: str):
    _need(req, "cis_accounts", "view")
    inv = db.fetch_one("SELECT invoice_no FROM cis_invoices WHERE acc_no=%s AND kind='PERIODIC' AND status <> 'CANCELLED' "
                       "ORDER BY period DESC, id DESC LIMIT 1", (acc_no,))
    if inv:
        return _pdf(B.invoice_pdf(inv["invoice_no"]), f"bill_{acc_no}.pdf")
    p = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE acc_no=%s", (acc_no,))
    if not p or not p["p"]:
        raise HTTPException(404, "No bill for this account yet")
    return _pdf(documents.water_bill(acc_no, p["p"]), f"bill_{acc_no}.pdf")


@router.get("/field/account/{acc_no}/statement.pdf")
def field_statement(req: Request, acc_no: str, months: int = 12):
    _need(req, "cis_accounts", "view")
    end = date.today()
    start = (end.replace(day=1) - timedelta(days=31 * (months - 1))).replace(day=1)
    return _pdf(documents.statement(acc_no, start, end), f"statement_{acc_no}.pdf")


@router.get("/field/jobs")
def field_jobs(req: Request):
    return O.jobs("ASSIGNED", technician=_u(req).get("username", ""))["rows"]


@router.post("/field/jobs/{jid}/install")
def field_install(req: Request, jid: int, body: dict, x_user: str = Header(None)):
    _need(req, "meters", "edit")
    return O.install(jid, {k: v for k, v in body.items() if k != "on_behalf"}, x_user)


@router.get("/field/disconnections")
def field_disconnections(req: Request):
    me = _u(req).get("username", "")
    return [r for r in R.disconnections("OPEN", "", me)["rows"] if r["status"] in ("ORDERED", "RECONNECT")]


@router.post("/field/disconnections/{did}")
def field_execute(req: Request, did: int, body: dict, x_user: str = Header(None)):
    _need(req, "disconnections", "edit")
    return R.execute(did, body, x_user)


@router.post("/field/pay-prompt")
def field_pay_prompt(req: Request, body: dict, x_user: str = Header(None)):
    _need(req, "debt", "add")
    return R.pay_prompt(body, x_user)


@router.post("/field/promise")
def field_promise(req: Request, body: dict, x_user: str = Header(None)):
    _need(req, "debt", "add")
    from .collections import promise as ptp
    return ptp({**body, "made_via": "VISIT"}, x_user)


@router.get("/field/disconnections/{did}/check")
def field_check(req: Request, did: int):
    """v4.2: live balance and every disconnection rule, as the officer stands at the meter."""
    _need(req, "disconnections", "edit")
    from .collections import field_check as fc
    return fc(did)


@router.get("/field/map")
def field_map(req: Request, layer: str = "status", zone: str = ""):
    _need(req, "map", "view")
    return O.map_points(layer, zone or ((_u(req).get("zones") or [""])[0]))


# ------------------------------------------------------------------ M-Pesa call-backs (public, protected by a token in the URL)
def _token_ok(token: str):
    import hmac
    from ..hub import vault
    want = vault.get("MPESA_CALLBACK_TOKEN")
    if not want or not hmac.compare_digest(str(token or ""), want):
        raise HTTPException(404, "Not found")


def _ip(req: Request):
    from ..ratelimit import client_ip
    return client_ip(req)


from ..hub import core as HUB, mpesa as _hub_mpesa  # noqa: E402,F401  v4.21: every callback through the integration hub


@HUB.inbound("mpesa_stk")
def _stk_in(body: dict, row: dict):
    return R.mpesa_stk_callback(body)


@HUB.inbound("mpesa_c2b")
def _c2b_in(body: dict, row: dict):
    """v4.3: every confirmation goes through the Payments Hub (idempotent on TransID, resolved, posted or suspense)."""
    from .integrity import ingest
    name = " ".join(x for x in (body.get("FirstName"), body.get("MiddleName"), body.get("LastName")) if x) or None
    paid = None
    t = str(body.get("TransTime") or "")
    if len(t) == 14 and t.isdigit():
        paid = datetime.strptime(t, "%Y%m%d%H%M%S")
    r = ingest("MPESA", body.get("TransID"), body.get("TransAmount"), body.get("MSISDN"), name, body.get("BillRefNumber"), paid, body)
    return {"status": r.get("status"), "receipt_no": r.get("receipt_no")}


@public.post("/mpesa/stk/{token}")
def stk_callback(token: str, body: dict, req: Request):
    _token_ok(token)
    cb = (body or {}).get("Body", {}).get("stkCallback", {}) if isinstance(body, dict) else {}
    out = HUB.receive("mpesa_stk", cb.get("CheckoutRequestID"), body, ip=_ip(req), headers=dict(req.headers))
    return out["result"] if isinstance(out["result"], dict) else {"ResultCode": 0, "ResultDesc": "Accepted"}


@public.post("/mpesa/c2b/{token}")
def c2b_confirm(token: str, body: dict, req: Request):
    """v4.21: stored raw by the integration hub first; the same TransID again is answered without posting twice."""
    _token_ok(token)
    out = HUB.receive("mpesa_c2b", str(body.get("TransID") or "") or None, body, ip=_ip(req), headers=dict(req.headers))
    st = (out["result"] or {}).get("status") if isinstance(out["result"], dict) else None
    return {"ResultCode": 0, "ResultDesc": "Accepted" if st == "POSTED" else "Accepted (kept for reconciliation)"}


@public.post("/mpesa/validate/{token}")
def c2b_validate(token: str, body: dict):
    """Validation at the door: only references that resolve to an account or application are accepted."""
    _token_ok(token)
    from .integrity import validate
    v = validate(str(body.get("BillRefNumber") or ""), body.get("TransAmount"))
    return {"ResultCode": "0" if v["ok"] else "C2B00012", "ResultDesc": "Accepted" if v["ok"] else "Invalid account number"}


@router.get("/staff")
def staff(module: str, action: str = "edit"):
    """Active users whose profile has a right (e.g. disconnection officers, technicians)."""
    return plain(db.fetch_all("""SELECT u.username, u.full_name, p.name profile, u.zones FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                                 WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND p.rights ? %s AND p.rights->%s ? %s ORDER BY u.full_name""", (module, module, action)))


@router.post("/field/account/{acc_no}/contact")
def field_contact(req: Request, acc_no: str, body: dict, x_user: str = Header(None)):
    """Mobile number collected in the field (needed for bills, reminders and payment prompts)."""
    from .messaging import phone254
    p = phone254(body.get("mobile"))
    if not p:
        raise HTTPException(400, "Enter a valid Kenyan mobile number (07xx xxx xxx or 01xx xxx xxx)")
    cur = db.fetch_one("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not cur:
        raise HTTPException(404, "Account not found")
    local = "0" + p[3:]
    with db.connect() as c:
        c.execute("UPDATE cis_accounts SET mobile=%s, updated_by=%s, updated_at=now() WHERE acc_no=%s", (local, x_user, acc_no))
        c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'mobile',%s,%s,%s,%s)",
                  (acc_no, cur["mobile"], local, body.get("note") or "collected in the field", x_user))
    return {"mobile": local}
