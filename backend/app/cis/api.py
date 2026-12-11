"""HTTP endpoints for the customer information and billing modules (/api/cis/...).

The acting user comes from the X-User header (the name entered in the app), or "by" in the body.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Body, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from .. import db
from . import accounts as A
from . import billing as B
from . import readings as R
from .common import DEFAULT_RULES, FLAG_TEXT, READER_EXCEPTIONS, plain, rules, save_setting, trail

router = APIRouter(prefix="/api/cis", tags=["customer information & billing"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _p(s: str) -> date:
    try:
        return date.fromisoformat(s[:10]).replace(day=1)
    except ValueError:
        raise HTTPException(400, "Month must look like 2026-12-01") from None


def _by(x_user, body=None):
    # x_user is set by the sign-in middleware from the session: it is the signed-in user
    return x_user or (body or {}).get("by")


# ------------------------------------------------------------------ setup
@router.get("/status")
def status():
    cyc = db.fetch_one("SELECT * FROM cis_cycles ORDER BY period DESC LIMIT 1")
    return {"migrated": A.migrated(), "accounts": db.fetch_one("SELECT count(*) n FROM cis_accounts")["n"],
            "cycle": plain(cyc), "rules": rules(), "default_rules": DEFAULT_RULES, "flags": FLAG_TEXT,
            "exceptions": READER_EXCEPTIONS}


@router.post("/migrate")
def migrate(body: dict = Body(default={}), x_user: str | None = Header(None)):
    return A.migrate(_by(x_user, body))


@router.put("/rules")
def put_rules(body: dict, x_user: str | None = Header(None)):
    clean = {k: body[k] for k in DEFAULT_RULES if k in body}
    save_setting("rules", {**rules(), **clean}, _by(x_user, body))
    return rules()


# ------------------------------------------------------------------ accounts
@router.get("/accounts")
def accounts(q: str = "", zone: str = "", route: str = "", status: str = "", role: str = "", limit: int = 200, gps: str = ""):
    return A.search(q, zone, route, status, role, limit, gps)


@router.get("/accounts/options")
def account_options():
    return A.options()


@router.get("/accounts/{acc_no}")
def account(acc_no: str):
    a = A.get(acc_no)
    return {"account": a, "history": A.history(acc_no), "changes": A.changes(acc_no), "balance": A.balance(acc_no),
            "invoices": B.invoices(q=acc_no, limit=60)["rows"],
            "readings": plain(db.fetch_all("SELECT * FROM cis_readings WHERE acc_no=%s ORDER BY period DESC, id DESC LIMIT 24", (acc_no,))),
            "services": plain(db.fetch_all("SELECT * FROM cis_service_requests WHERE acc_no=%s ORDER BY id DESC LIMIT 20", (acc_no,))),
            "rules": rules()}


@router.patch("/accounts/{acc_no}")
def account_update(acc_no: str, body: dict, x_user: str | None = Header(None)):
    return A.update(acc_no, body.get("changes") or {}, body.get("reason"), _by(x_user, body))


@router.get("/accounts/{acc_no}/statement")
def account_statement(acc_no: str):
    return B.statement(acc_no)


# ------------------------------------------------------------------ cycles and readings
@router.get("/cycles")
def cycles():
    return R.cycles()


@router.post("/cycles")
def open_cycle(body: dict, x_user: str | None = Header(None)):
    return R.open_cycle(_p(body["period"]), _by(x_user, body))


@router.post("/cycles/{period}/revalidate")
def revalidate(period: str, x_user: str | None = Header(None)):
    return R.revalidate(_p(period), x_user)


@router.get("/readings/summary")
def readings_summary(period: str):
    return R.summary(_p(period))


@router.get("/readings")
def readings(period: str, status: str = "", flag: str = "", zone: str = "", route: str = "", q: str = "", limit: int = 500,
             tab: str = "", source: str = "", reader: str = "", min_score: Optional[int] = None, scheme: str = "", exemption: str = ""):
    return R.readings(_p(period), status, flag, zone, route, q, limit, tab, source, reader, min_score, scheme, exemption)


@router.get("/readings/template")
def readings_template(period: str, route: str = ""):
    return Response(R.template_xlsx(_p(period), route or None), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="readings_{period[:7]}{"_" + route if route else ""}.xlsx"'})


@router.post("/readings/import")
def readings_import(file: UploadFile = File(...), period: str = Form(...), by: str | None = Form(None),
                    x_user: str | None = Header(None)):
    """The merged template, or the old system's ALL METER READINGS / METER READING COORDINATES report (xlsx or csv)."""
    from .. import config
    data = file.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"The file is larger than {config.MAX_UPLOAD_MB} MB")
    return R.import_xlsx(data, _p(period), by or x_user, file.filename)


@router.get("/readings/map")
def readings_map(period: str, zone: str = "", route: str = "", status: str = "", q: str = "", scheme: str = "", exemption: str = ""):
    return R.map_points(_p(period), zone, route, status, q, scheme, exemption)


@router.get("/readings/route-meters")
def readings_route_meters(period: str, route: str, zone: str = ""):
    return R.route_meters(_p(period), route, zone)


@router.get("/readings/facets")
def readings_facets(period: str, scheme: str = "", zone: str = "", route: str = "", exemption: str = ""):
    return R.facets(_p(period), scheme, zone, route, exemption)


@router.get("/readings/check-meters")
def check_meters(period: str):
    from . import checkmeters
    return checkmeters.overview(_p(period))


@router.get("/readings/check-meters/{acc_no}/suggest")
def check_meter_suggest(acc_no: str):
    from . import checkmeters
    return checkmeters.suggest(acc_no)


@router.post("/readings/check-meters/{acc_no}/link")
def check_meter_link(acc_no: str, body: dict, x_user: str | None = Header(None)):
    from . import checkmeters
    return checkmeters.link(acc_no, body, _by(x_user, body))


@router.get("/billing-settings/route-plumbers")
def route_plumbers():
    from . import reading_tickets
    return reading_tickets.route_table()


@router.put("/billing-settings/route-plumbers")
def save_route_plumbers(body: dict, x_user: str | None = Header(None)):
    from . import reading_tickets
    reading_tickets.save_plumbers(body, _by(x_user, body))
    return reading_tickets.route_table()


@router.post("/readings")
def capture(body: dict, x_user: str | None = Header(None)):
    return R.capture(body, _by(x_user, body), (body.get("source") or "FIELD").upper())


@router.get("/readings/lookup")
def reading_lookup(acc: str, period: str):
    return R.lookup(acc, _p(period))


@router.post("/readings/preview")
def reading_preview(body: dict):
    return R.preview(body)


@router.post("/readings/estimate-all")
def readings_estimate_all(body: dict, x_user: str | None = Header(None)):
    return R.estimate_all(body, _by(x_user, body))


@router.post("/readings/{rid}/previous")
def reading_previous(rid: int, body: dict, x_user: str | None = Header(None)):
    return R.set_previous(rid, body.get("prev_rdg"), body.get("reason", ""), _by(x_user, body))


@router.post("/readings/{rid}/withdraw")
def reading_cancel(rid: int, body: dict, x_user: str | None = Header(None)):
    return R.cancel(rid, body.get("reason", ""), _by(x_user, body))


@router.get("/readings/{rid}")
def reading(rid: int):
    return R.detail(rid)


@router.post("/readings/{rid}/decide")
def decide(rid: int, body: dict, x_user: str | None = Header(None)):
    return R.decide(rid, body["action"], _by(x_user, body), body.get("note"), body.get("corrected"), body.get("hold_until"))


@router.post("/readings/decide")
def decide_many(body: dict, x_user: str | None = Header(None)):
    return R.decide_many(body.get("ids") or [], body["action"], _by(x_user, body), body.get("note"))


@router.get("/routes/{route}")
def route_list(route: str, period: str, mine: bool = False, x_user: str = Header(None)):
    if mine:
        from .routebooks import my_routes
        allowed = my_routes(x_user or "", _p(period))
        if allowed is not None and route not in allowed:
            raise HTTPException(403, "This route is not in your route book this month")
    return R.route_list(_p(period), route)


@router.get("/routes")
def routes(mine: bool = False, period: str = "", x_user: str = Header(None)):
    """All routes; with mine=1 (the phone app) only the reader's routes once the month has route books."""
    from .. import refdata
    rows = plain(db.fetch_all("""SELECT zone, route, count(*) n FROM cis_accounts WHERE status = ANY(%s) AND service = ANY(%s) AND route IS NOT NULL
                                 GROUP BY 1, 2 ORDER BY 1, 2""", (refdata.status_codes("read_meter"), refdata.service_codes("metered"))))
    if mine and period:
        from .routebooks import my_routes
        allowed = my_routes(x_user or "", _p(period))
        if allowed is not None:
            rows = [r for r in rows if r["route"] in allowed]
    return rows


@router.get("/route-books")
def route_books(period: str):
    from .routebooks import book
    return book(period)


@router.post("/route-books/assign")
def route_books_assign(body: dict, x_user: str = Header(None)):
    from .routebooks import assign
    return assign(body, x_user)


@router.post("/route-books/auto")
def route_books_auto(body: dict, x_user: str = Header(None)):
    from .routebooks import auto_assign
    return auto_assign(body, x_user)


@router.put("/route-books/settings")
def route_books_settings(body: dict, x_user: str = Header(None)):
    from .routebooks import save_settings
    return save_settings(body, x_user)


@router.get("/photos/{name:path}")
def photo(name: str):
    return FileResponse(R.photo_path(name))


# ------------------------------------------------------------------ service queue
@router.get("/services")
def services(status: str = "OPEN"):
    w = "s.status IN ('QUEUED','ASSIGNED')" if status == "OPEN" else "TRUE"
    return plain(db.fetch_all(f"""SELECT s.*, a.name, a.zone, a.route, a.latitude, a.longitude FROM cis_service_requests s
                                  LEFT JOIN cis_accounts a USING (acc_no) WHERE {w} ORDER BY s.id DESC LIMIT 500"""))


@router.post("/services/{sid}")
def service_update(sid: int, body: dict, x_user: str | None = Header(None)):
    from .common import audit, need_user
    by = need_user(_by(x_user, body))
    st = body.get("status")
    if st not in ("QUEUED", "ASSIGNED", "DONE", "REPLACE"):
        raise HTTPException(400, "Unknown status")
    if body.get("assigned_to"):
        from ..auth.workload import require_active
        cur = db.fetch_one("SELECT assigned_to FROM cis_service_requests WHERE id=%s", (sid,)) or {}
        if (cur.get("assigned_to") or "").lower() != body["assigned_to"].lower():
            require_active(body["assigned_to"], "technician")
    db.execute("""UPDATE cis_service_requests SET status=%s, assigned_to=coalesce(%s, assigned_to), outcome=coalesce(%s, outcome),
                  closed_at = CASE WHEN %s IN ('DONE','REPLACE') THEN now() END,
                  closed_by = CASE WHEN %s IN ('DONE','REPLACE') THEN %s END WHERE id=%s""",
               (st, body.get("assigned_to"), body.get("outcome"), st, st, by, sid))
    audit("service", sid, st, body, by)
    return {"ok": True}


# ------------------------------------------------------------------ billing run
@router.post("/billing/{period}/draft")
def draft(period: str, x_user: str | None = Header(None)):
    return B.compute_drafts(_p(period), x_user)


@router.get("/billing/{period}")
def draft_summary(period: str):
    return B.draft_summary(_p(period))


@router.get("/billing/{period}/drafts")
def drafts(period: str, basis: str = "", q: str = "", limit: int = 500):
    return B.drafts(_p(period), basis, q, limit)


@router.post("/billing/{period}/approve")
def approve(period: str, body: dict = Body(default={}), x_user: str | None = Header(None)):
    from .levels import gated
    return gated("billing", period, _by(x_user, body), lambda: B.approve(_p(period), _by(x_user, body), bool(body.get("estimate_undecided"))), body.get("note"))


@router.get("/billing/{period}/trail")
def cycle_trail(period: str):
    return trail("cycle", _p(period).isoformat())


# ------------------------------------------------------------------ invoices
@router.get("/bill-types")
def bill_types(full: bool = False):
    return B.bill_types_full() if full else B.bill_types()


@router.post("/bill-types")
def save_bill_type(body: dict, x_user: str | None = Header(None)):
    from .charges import save_bill_type as sbt
    return sbt(body, _by(x_user, body))


@router.get("/charges")
def tariff_charges(tariff_id: int | None = None):
    from .charges import schedule
    return schedule(tid=tariff_id)


@router.get("/charges/for-invoice")
def charges_for_invoice(bill_type: str = "", acc_no: str = ""):
    from .charges import for_invoice
    return for_invoice(bill_type, acc_no)


@router.get("/series")
def series():
    return B.series_info()


@router.get("/invoices")
def invoices(q: str = "", status: str = "", kind: str = "", period: str = "", limit: int = 300):
    return B.invoices(q, status, kind, period, limit)


@router.post("/invoices")
def create_invoices(body: dict, x_user: str | None = Header(None)):
    return B.create_manual(body, _by(x_user, body))


@router.get("/invoices/{no}")
def invoice(no: str):
    return B.invoice(no)


@router.get("/invoices/{no}/pdf")
def invoice_pdf(no: str):
    return Response(B.invoice_pdf(no), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{no}.pdf"'})


@router.post("/invoices/{no}/cancel")
def cancel(no: str, body: dict, x_user: str | None = Header(None)):
    return B.request_cancel(no, body.get("reason", ""), _by(x_user, body))


@router.post("/invoices/{no}/cancel/decide")
def cancel_decide(no: str, body: dict, x_user: str | None = Header(None)):
    from .levels import gated
    if not body.get("approve"):
        return B.decide_cancel(no, False, _by(x_user, body), body.get("note"))
    return gated("invoice_cancel", no, _by(x_user, body), lambda: B.decide_cancel(no, True, _by(x_user, body), body.get("note")), body.get("note"))


@router.post("/rebill")
def rebill(body: dict, x_user: str | None = Header(None)):
    return B.rebill(body["acc_no"], _p(body["period"]), _by(x_user, body))


@router.get("/audit")
def audit_log(entity: str = "", ref: str = "", limit: int = 300):
    w, a = ["TRUE"], []
    if entity:
        w.append("entity=%s"); a.append(entity)
    if ref:
        w.append("ref=%s"); a.append(ref)
    return plain(db.fetch_all(f"SELECT * FROM cis_audit WHERE {' AND '.join(w)} ORDER BY at DESC LIMIT %s", (*a, limit)))
