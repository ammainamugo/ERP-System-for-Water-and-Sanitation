"""FastAPI application: REST API + serves the built frontend."""
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config_api, reviews, config, db, tariff_store, documents, monthly, pipeline
from .analysis import nonpaying, aging, billing_analysis as ba, weekly, dashboard as dashboard_mod, excel, prebilling, reports, validation_views, waris, wasreb_map
from .engine import tariffs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def _lifespan(_app):
    """Prepare the database and start the background engines before the first request (replaces @app.on_event)."""
    startup()
    yield


# v4.11.1: the API map (/docs, /openapi.json) is served only when switched on (it lists every endpoint, without sign-in)
_DOCS = os.getenv("ENABLE_API_DOCS", "").lower() in ("1", "true", "yes")
app = FastAPI(title="Billing Analysis System", version="4.32.0",
              docs_url="/docs" if _DOCS else None, redoc_url="/redoc" if _DOCS else None, openapi_url="/openapi.json" if _DOCS else None,
              lifespan=_lifespan)
app.include_router(monthly.router)
from .perf import api as perf_api  # noqa: E402
app.include_router(perf_api.router)
from .gl import api as gl_api  # noqa: E402
app.include_router(gl_api.router)
from .gl import posting_api as gl_posting_api  # noqa: E402
app.include_router(gl_posting_api.router)      # v4.14: the posting engine
from . import gl_erp_api  # noqa: E402
app.include_router(gl_erp_api.router)          # v4.18: the general ledger module (chart, journals, close, reports)
from .cis import approval_feed  # noqa: E402,F401 - v4.19: what is waiting, for the one approvals inbox
from .dms import api as dms_api  # noqa: E402 - v4.20: documents and records management
app.include_router(dms_api.router)
from .hub import api as hub_api, sms as _hub_sms, mpesa as _hub_mpesa  # noqa: E402,F401 - v4.21: the integration hub
app.include_router(hub_api.router)
app.include_router(hub_api.public)
from .etims import api as etims_api, gava as _gava  # noqa: E402,F401 - v4.21: KRA eTIMS and GavaConnect
from .cis import etims_feed as _etims_feed  # noqa: E402,F401
app.include_router(etims_api.router)
from .cash import api as cash_api  # noqa: E402 - v4.22: cash and bank
from .cis import cash_feed as _cash_feed  # noqa: E402,F401
app.include_router(cash_api.router)
from .budgetctl import api as budget_api  # noqa: E402 - v4.23: budget control and requisitions
app.include_router(budget_api.router)
from .payables import api as payables_api  # noqa: E402 - v4.24: payables
app.include_router(payables_api.router)
from .receivables import api as receivables_api  # noqa: E402 - v4.25: receivables (non-water)
app.include_router(receivables_api.router)
from .fixedassets import api as fixedassets_api  # noqa: E402 - v4.26: fixed assets
app.include_router(fixedassets_api.router)
from .inventory import api as inventory_api  # noqa: E402 - v4.29: inventory
app.include_router(inventory_api.router)
from .fleet import api as fleet_api  # noqa: E402 - v4.30: fleet
app.include_router(fleet_api.router)
from .people import api as people_api  # noqa: E402 - v4.31: HR, payroll, leave
app.include_router(people_api.router)
from .operations import api as ops_api  # noqa: E402 - v4.31: production, sewer, exhausters, maintenance
app.include_router(ops_api.router)
app.include_router(ops_api.public)
from .reporting import api as insight_api  # noqa: E402 - v4.32: report builder, dashboards, packs, phase gates
app.include_router(insight_api.router)
app.include_router(insight_api.gates)
from .backups import api as backups_api  # noqa: E402 - v4.32: backups
app.include_router(backups_api.router)
from .reporting import schedules as _rpt_sched  # noqa: E402,F401 - registers the scheduled-report job
from .tax import api as tax_api  # noqa: E402 - v4.27: tax returns and the tax calendar
app.include_router(tax_api.router)
from .procurement import api as procurement_api  # noqa: E402 - v4.28: procurement
from .procurement import contracts as _proc_contracts  # noqa: E402,F401  (its daily job)
app.include_router(procurement_api.router)
from .approvals import api as approvals_api  # noqa: E402
app.include_router(approvals_api.router)       # v4.17: the approvals service
from .cis import api as cis_api  # noqa: E402
app.include_router(cis_api.router)
from .cis import api_ops as cis_ops_api  # noqa: E402
app.include_router(cis_ops_api.router)
app.include_router(cis_ops_api.public)
from .cis import api_account as cis_account_api  # noqa: E402
app.include_router(cis_account_api.router)
app.include_router(cis_account_api.public)
from . import settings_api, refdata  # noqa: E402
app.include_router(settings_api.router)
from .cis import api_cust as cis_cust_api  # noqa: E402
from .cis import api_mkt as cis_mkt_api  # noqa: E402
from .cis import api_m2c as cis_m2c_api  # noqa: E402
app.include_router(cis_m2c_api.router)
from .cis import api_coll as cis_coll_api  # noqa: E402
app.include_router(cis_coll_api.router)
from .cis import api_integrity as cis_int_api  # noqa: E402
app.include_router(cis_int_api.router)
app.include_router(cis_int_api.public)
app.include_router(cis_mkt_api.router)      # before the customer routes: /connections/approvals must not be read as an id
app.include_router(cis_mkt_api.crm)
app.include_router(cis_mkt_api.public)
app.include_router(cis_cust_api.router)
from .crm import api as crm_api  # noqa: E402
app.include_router(crm_api.router)
app.include_router(crm_api.public)
app.include_router(crm_api.portal)          # before the portal's own routes
from .portal import selfservice as selfservice_api  # noqa: E402
app.include_router(selfservice_api.router)
from .portal import api as portal_api  # noqa: E402
app.include_router(portal_api.router)
app.include_router(config_api.router)
from . import mobile as mobile_api  # noqa: E402
from .portal import site as site_api  # noqa: E402
app.include_router(mobile_api.router)
app.include_router(mobile_api.admin)
app.include_router(site_api.router)
from .cis import api_ledger as ledger_api  # noqa: E402
app.include_router(ledger_api.router)
from .auth import api as auth_api, core as auth_core  # noqa: E402
from .auth.middleware import AuthMiddleware  # noqa: E402
app.include_router(auth_api.router)
from . import maps as _maps  # noqa: E402  v4.10.1 maps & routing
app.include_router(_maps.public)
app.include_router(_maps.admin)
app.add_middleware(AuthMiddleware)
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
from .web import WebHeaders  # noqa: E402
app.add_middleware(GZipMiddleware, minimum_size=1200)
app.add_middleware(WebHeaders)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _start_documents():
    """v4.20: move files kept before the documents store into it (once, in the background), and start the OCR worker."""
    import threading

    def move():
        try:
            from .cis import docs as _cdocs
            from .gl import journals as _gj
            _cdocs.migrate()
            _gj.migrate_attachments()
        except Exception as e:  # noqa: BLE001 - tried again at the next start
            logging.warning("documents: moving earlier files failed (%s)", e)
    threading.Thread(target=move, daemon=True, name="dms-migrate").start()
    from .dms import store as _dms_store
    _dms_store.start_worker()
    from .hub import core as _hub, bootstrap as _hub_boot      # v4.21: secrets out of every log line, the hub's worker
    _hub.install_log_redaction()
    _hub_boot.ensure()
    _hub.start_worker()


def startup():
    for i in range(30):          # wait for the database container
        try:
            db.init_db()
            auth_core.seed()
            from . import refdata as _ref
            from .cis import schemes as _sch
            _ref.seed()
            _sch.seed()
            from .cis import recurring as _rec
            _rec.seed()
            from .cis import charges as _chg
            _chg.seed()
            from .cis import archive as _arc
            _arc.start_purge_thread()
            _start_documents()
            from .crm import setup as _crm_setup, engine as _crm_engine
            _crm_setup.seed()
            _crm_engine.start()
            from .cis import collections as _coll
            _coll.start()
            # v4.5: mirror receipts / invoices / bill-run months made before the one ledger existed (idempotent, once in the background)
            if db.fetch_one("SELECT NOT EXISTS (SELECT 1 FROM collections WHERE origin='SYSTEM') AND EXISTS (SELECT 1 FROM cis_payments) n")["n"]:
                import threading
                from .cis import ledger as _ledger
                threading.Thread(target=_ledger.backfill, daemon=True, name="ledger-backfill").start()
            break
        except Exception as e:  # noqa: BLE001
            logging.warning("database not ready (%s), retrying", e)
            time.sleep(2)
    else:
        # v4.11.1: never serve requests on a database that was not prepared (the container restarts and tries again)
        raise RuntimeError("The database could not be prepared after 30 attempts: see the warnings above")
    pipeline.start_background()


def _d(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    try:
        d = date.fromisoformat(s[:10] if len(s) >= 10 else s + "-01")
    except ValueError:
        raise HTTPException(400, f"Bad date: {s}") from None
    return date(d.year, d.month, 1)


def _day(s: str) -> date:
    """A YYYY-MM[-DD] query value, or 400 (not a server error) when it is not a date."""
    try:
        return date.fromisoformat(s[:10] if len(s) >= 10 else s + "-01")
    except (ValueError, TypeError):
        raise HTTPException(400, f"Bad date: {s}") from None


def _xlsx(data: bytes, name: str):
    return Response(data, media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _range(start, end, available):
    if not available:
        raise HTTPException(404, "No data loaded yet")
    e = _d(end) or date.fromisoformat(available[-1])
    s = _d(start) or date(e.year - 1 + (e.month == 12), e.month % 12 + 1, 1)
    return s, e


# ------------------------------------------------------------------ uploads

@app.post("/api/uploads")
async def upload(file: UploadFile = File(...), period: Optional[str] = Form(None),
                 stage: Optional[str] = Form(None), forced_type: Optional[str] = Form(None)):
    if not file.filename or not file.filename.lower().endswith((".csv", ".xlsx", ".xlsm", ".xls")):
        raise HTTPException(400, "Only CSV or Excel files are accepted")
    stage = stage.upper() if stage else None
    if stage not in (None, "PRE", "POSTED"):
        raise HTTPException(400, "stage must be PRE or POSTED")
    if forced_type and forced_type not in ("listing", "sales", "collections", "adjustments", "sewer_method"):
        raise HTTPException(400, "Unknown data type")
    dest = config.UPLOAD_DIR / f"{int(time.time() * 1000)}_{config.safe_name(file.filename)}"
    config.save_upload(file.file, dest)
    # v4.5: a screen (Invoices, Receipts, Adjustments, Reading workbench) says what it expects; the file must be that type
    uid = pipeline.register_upload(dest, file.filename, source="screen" if forced_type else "web", period=_d(period), stage=stage,
                                   forced_type=forced_type)
    pipeline.submit(uid)
    return {"id": uid}


@app.get("/api/public/access-points")
def access_points(request: Request):
    """v4.7: the address of every front door (for the Apps & portals page and QR codes to install the apps)."""
    from . import access
    return access.all_urls(request)


@app.get("/api/public/access-points/qr.svg")
def access_qr(u: str):
    from reportlab.graphics import renderSVG
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    w = QrCodeWidget(u[:300])
    b = w.getBounds()
    d = Drawing(220, 220, transform=[220 / (b[2] - b[0]), 0, 0, 220 / (b[3] - b[1]), 0, 0])
    d.add(w)
    return Response(renderSVG.drawToString(d), media_type="image/svg+xml")


@app.get("/api/uploads")
def list_uploads(limit: int = 100, since: int = 0):
    limit = max(1, min(limit, 1000))
    rows = db.fetch_all(
        "SELECT id, filename, source, file_type, forced_type, stage, period, status, rows_loaded, periods, message, "
        "progress, phase, created_at, started_at, finished_at FROM uploads WHERE id > %s ORDER BY id DESC LIMIT %s",
        (since, limit))
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in rows]


@app.get("/api/uploads/{uid}")
def get_upload(uid: int):
    r = db.fetch_one("SELECT * FROM uploads WHERE id=%s", (uid,))
    if not r:
        raise HTTPException(404)
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


@app.post("/api/uploads/{uid}/retry")
def retry_upload(uid: int):
    if not db.fetch_one("SELECT 1 FROM uploads WHERE id=%s", (uid,)):
        raise HTTPException(404, "Upload not found")
    db.execute("UPDATE uploads SET status='queued', message=NULL WHERE id=%s", (uid,))
    pipeline.submit(uid)
    return {"ok": True}


@app.get("/api/defaults")
def defaults():
    return {"pre_period": pipeline.default_pre_period().isoformat(),
            "inbox_dir": str(config.INBOX_DIR), "inbox_poll_seconds": config.INBOX_POLL_SECONDS}


# ------------------------------------------------------------------ dashboard / periods

@app.get("/api/periods")
def get_periods():
    return reports.periods()


def _multi(v: Optional[str]):
    return [x for x in (v or "").split(",") if x] or None


@app.get("/api/dashboard/options")
def get_dashboard_options():
    return dashboard_mod.options()


@app.get("/api/dashboard")
def get_dashboard(start: Optional[str] = None, end: Optional[str] = None, scheme: Optional[str] = None,
                  zone: Optional[str] = None, route: Optional[str] = None, category: Optional[str] = None,
                  service: Optional[str] = None, status: Optional[str] = None):
    filters = {"scheme": _multi(scheme), "zone": _multi(zone), "route": _multi(route),
               "category": _multi(category), "service": _multi(service), "status": _multi(status)}
    return dashboard_mod.dashboard(_d(start), _d(end), filters)


# ------------------------------------------------------------------ debt ageing

def _aging_args(period, group, scheme, zone, route, category, service, status):
    periods = aging.periods()
    if not periods:
        raise HTTPException(404, "No posted billing listing loaded yet")
    p = _d(period) or date.fromisoformat(periods[-1])
    filters = {"scheme": _multi(scheme), "zone": _multi(zone), "route": _multi(route),
               "category": _multi(category), "service": _multi(service), "status": _multi(status)}
    return p, _multi(group) or [], filters


@app.get("/api/aging")
def get_aging(period: Optional[str] = None, group: Optional[str] = None, scheme: Optional[str] = None,
              zone: Optional[str] = None, route: Optional[str] = None, category: Optional[str] = None,
              service: Optional[str] = None, status: Optional[str] = None, limit: int = 20000):
    p, g, f = _aging_args(period, group, scheme, zone, route, category, service, status)
    return {**aging.summary(p, g, f, limit=limit), "periods": aging.periods()}


@app.get("/api/aging/export")
def export_aging(period: Optional[str] = None, group: Optional[str] = None, scheme: Optional[str] = None,
                 zone: Optional[str] = None, route: Optional[str] = None, category: Optional[str] = None,
                 service: Optional[str] = None, status: Optional[str] = None):
    p, g, f = _aging_args(period, group, scheme, zone, route, category, service, status)
    return Response(aging.workbook(p, g, f), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="Debt_Ageing_{p:%b_%Y}.xlsx"'})


def _cell_keys(k_scheme, k_zone, k_route, k_category, k_status, k_service, k_bill_type=None):
    keys = {"scheme": k_scheme, "zone": k_zone, "route": k_route, "category": k_category,
            "status": k_status, "service": k_service, "bill_type": k_bill_type}
    return {k: v for k, v in keys.items() if v is not None}


# ------------------------------------------------------------------ billed but not paying

def _np_args(asof, group, scheme, zone, route, category, service, status):
    periods = aging.periods()
    if not periods:
        raise HTTPException(404, "No posted billing listing loaded yet")
    p = _d(asof) or date.fromisoformat(periods[-1])
    filters = {"scheme": _multi(scheme), "zone": _multi(zone), "route": _multi(route),
               "category": _multi(category), "service": _multi(service), "status": _multi(status)}
    return p, _multi(group) or [], filters


@app.get("/api/reports/nonpaying")
def get_nonpaying(asof: Optional[str] = None, months: int = 3, group: Optional[str] = None,
                  scheme: Optional[str] = None, zone: Optional[str] = None, route: Optional[str] = None,
                  category: Optional[str] = None, service: Optional[str] = None, status: Optional[str] = None,
                  min_balance: float = 0.0):
    p, g, f = _np_args(asof, group, scheme, zone, route, category, service, status)
    return {**nonpaying.summary(p, max(1, months), g, f, min_balance), "periods": aging.periods()}


@app.get("/api/reports/nonpaying/accounts")
def get_nonpaying_accounts(asof: Optional[str] = None, months: int = 3, scheme: Optional[str] = None,
                           zone: Optional[str] = None, route: Optional[str] = None, category: Optional[str] = None,
                           service: Optional[str] = None, status: Optional[str] = None, min_balance: float = 0.0,
                           k_scheme: Optional[str] = None, k_zone: Optional[str] = None, k_route: Optional[str] = None,
                           k_category: Optional[str] = None, k_status: Optional[str] = None,
                           k_service: Optional[str] = None, k_bill_type: Optional[str] = None, limit: int = 5000):
    p, _, f = _np_args(asof, None, scheme, zone, route, category, service, status)
    keys = _cell_keys(k_scheme, k_zone, k_route, k_category, k_status, k_service, k_bill_type)
    return nonpaying.account_rows(p, max(1, months), f, keys, min_balance, limit)


@app.get("/api/reports/nonpaying/export")
def export_nonpaying(asof: Optional[str] = None, months: int = 3, group: Optional[str] = None,
                     scheme: Optional[str] = None, zone: Optional[str] = None, route: Optional[str] = None,
                     category: Optional[str] = None, service: Optional[str] = None, status: Optional[str] = None,
                     min_balance: float = 0.0):
    p, g, f = _np_args(asof, group, scheme, zone, route, category, service, status)
    return Response(nonpaying.workbook(p, max(1, months), g, f, min_balance), media_type=XLSX,
                    headers={"Content-Disposition":
                             f'attachment; filename="Billed_Not_Paying_{months}m_{p:%b_%Y}.xlsx"'})


@app.get("/api/aging/accounts")
def get_aging_accounts(measure: str, period: Optional[str] = None, scheme: Optional[str] = None,
                       zone: Optional[str] = None, route: Optional[str] = None, category: Optional[str] = None,
                       service: Optional[str] = None, status: Optional[str] = None,
                       k_scheme: Optional[str] = None, k_zone: Optional[str] = None, k_route: Optional[str] = None,
                       k_category: Optional[str] = None, k_status: Optional[str] = None, k_service: Optional[str] = None, k_bill_type: Optional[str] = None):
    p, _, f = _aging_args(period, None, scheme, zone, route, category, service, status)
    try:
        return aging.cell_json(p, f, _cell_keys(k_scheme, k_zone, k_route, k_category, k_status, k_service, k_bill_type), measure)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/aging/accounts/export")
def export_aging_accounts(measure: str, period: Optional[str] = None, scheme: Optional[str] = None,
                          zone: Optional[str] = None, route: Optional[str] = None, category: Optional[str] = None,
                          service: Optional[str] = None, status: Optional[str] = None,
                          k_scheme: Optional[str] = None, k_zone: Optional[str] = None, k_route: Optional[str] = None,
                          k_category: Optional[str] = None, k_status: Optional[str] = None, k_service: Optional[str] = None, k_bill_type: Optional[str] = None):
    p, _, f = _aging_args(period, None, scheme, zone, route, category, service, status)
    keys = _cell_keys(k_scheme, k_zone, k_route, k_category, k_status, k_service, k_bill_type)
    try:
        data = aging.cell_workbook(p, f, keys, measure)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    name = "_".join(["Ageing", f"{p:%b_%Y}", *keys.values(), aging.MEASURES[measure]])
    name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)[:120]
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


# ------------------------------------------------------------------ billing analysis (pre/post billing)

def _ba_args(period, stage, compare, scheme, zone, route, category, service, status):
    f = {"scheme": _multi(scheme), "zone": _multi(zone), "route": _multi(route), "category": _multi(category),
         "service": _multi(service), "status": _multi(status)}
    return _d(period), (stage or None), _d(compare), f


@app.get("/api/billing-analysis")
def get_billing_analysis(period: Optional[str] = None, stage: Optional[str] = None, compare: Optional[str] = None,
                         group: str = "zone", scheme: Optional[str] = None, zone: Optional[str] = None,
                         route: Optional[str] = None, category: Optional[str] = None,
                         service: Optional[str] = None, status: Optional[str] = None):
    p, st, c, f = _ba_args(period, stage, compare, scheme, zone, route, category, service, status)
    try:
        return ba.analysis(p, st, c, group, f)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/billing-analysis/accounts")
def get_billing_analysis_accounts(section: str, label: Optional[str] = None, measure: str = "n",
                                  exempt: Optional[str] = None, period: Optional[str] = None,
                                  stage: Optional[str] = None, compare: Optional[str] = None, group: str = "zone",
                                  scheme: Optional[str] = None, zone: Optional[str] = None, route: Optional[str] = None,
                                  category: Optional[str] = None, service: Optional[str] = None,
                                  status: Optional[str] = None, export: bool = False):
    p, st, c, f = _ba_args(period, stage, compare, scheme, zone, route, category, service, status)
    try:
        if export:
            data = ba.cell_workbook(p, st, c, group, f, section, label, measure, exempt)
            name = "".join(ch if ch.isalnum() else "_" for ch in f"Billing_analysis_{section}_{label or 'all'}_{measure}")[:100]
            return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
        return ba.cell_json(p, st, c, group, f, section, label, measure, exempt)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/billing-analysis/export")
def export_billing_analysis(period: Optional[str] = None, stage: Optional[str] = None, compare: Optional[str] = None,
                            group: str = "zone", scheme: Optional[str] = None, zone: Optional[str] = None,
                            route: Optional[str] = None, category: Optional[str] = None,
                            service: Optional[str] = None, status: Optional[str] = None):
    p, st, c, f = _ba_args(period, stage, compare, scheme, zone, route, category, service, status)
    try:
        p2, st2, _ = ba.default_args(p, st, c)
        data = ba.workbook(p, st, c, group, f)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    name = f"{'Pre' if st2 == 'PRE' else 'Post'}_Billing_Analysis_{p2:%b_%Y}.xlsx"
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/billing-analysis/fy")
def get_fy(metric: str = "water", fys: Optional[str] = None, scheme: Optional[str] = None, zone: Optional[str] = None,
           route: Optional[str] = None, category: Optional[str] = None, service: Optional[str] = None,
           status: Optional[str] = None):
    f = {"scheme": _multi(scheme), "zone": _multi(zone), "route": _multi(route), "category": _multi(category),
         "service": _multi(service), "status": _multi(status)}
    years = [int(x) for x in (fys or "").split(",") if x.strip().isdigit()] or None
    return ba.fy_series(metric, years, f)


# ------------------------------------------------------------------ weekly billing (Friday to Thursday)

@app.get("/api/weekly")
def get_weekly(fy: Optional[int] = None):
    try:
        return weekly.report(fy)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/weekly/compare")
def get_weekly_compare(preset: Optional[str] = None, anchor: Optional[str] = None,
                       a_start: Optional[str] = None, a_end: Optional[str] = None,
                       b_start: Optional[str] = None, b_end: Optional[str] = None,
                       a_month: Optional[str] = None, b_month: Optional[str] = None, export: bool = False):
    kw = dict(preset=preset or None, anchor=anchor or None, a_start=a_start or None, a_end=a_end or None,
              b_start=b_start or None, b_end=b_end or None, a_month=a_month or None, b_month=b_month or None)
    try:
        if export:
            return Response(weekly.compare_workbook(**kw), media_type=XLSX,
                            headers={"Content-Disposition": f'attachment; filename="Billing_comparison_{preset or "custom"}.xlsx"'})
        return weekly.compare(**kw)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/weekly/export")
def export_weekly(fy: Optional[int] = None, week: Optional[int] = None):
    try:
        r = weekly.report(fy)
        data = weekly.workbook(fy, week)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return Response(data, media_type=XLSX, headers={
        "Content-Disposition": f'attachment; filename="Weekly_Billing_Report_FY{r["fy_label"].replace("/", "-")}.xlsx"'})


# ------------------------------------------------------------------ validation

@app.get("/api/validation/runs")
def list_runs():
    return validation_views.runs()


@app.post("/api/validation/run")
def run_validation(period: str):
    try:
        rid = prebilling.run_validation(_d(period), trigger="manual")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"id": rid}


@app.get("/api/validation/runs/{rid}")
def get_run(rid: int):
    r = validation_views.run(rid)
    if not r:
        raise HTTPException(404)
    return {**r, "zones": validation_views.zone_analysis(rid),
            "exceptions": validation_views.exceptions_matrix(rid),
            "notes": validation_views.note_breakdown(rid),
            "zone_list": validation_views.zones_for_run(rid)}


@app.get("/api/validation/runs/{rid}/results")
def run_results(rid: int, zone: Optional[str] = None, flag: Optional[str] = None,
                note: Optional[str] = None, q: Optional[str] = None, issues_only: bool = False,
                sort: str = "acc_no", desc: bool = False, page: int = 1, size: int = 50,
                review: Optional[str] = None, pattern: Optional[str] = None):
    return validation_views.results(rid, zone, flag, note, q, issues_only, sort, desc, page, min(size, 500),
                                    review=review, pattern=pattern)


# ---- reviewing flagged accounts

@app.get("/api/validation/runs/{rid}/reviews/counts")
def review_counts(rid: int):
    return validation_views.review_counts(rid)


@app.get("/api/validation/runs/{rid}/accounts/{acc}/review")
def review_context(rid: int, acc: str):
    r = validation_views.review_context(rid, acc)
    if not r:
        raise HTTPException(404, f"Account {acc} is not in this validation run")
    return r


@app.post("/api/validation/runs/{rid}/reviews")
def save_reviews(rid: int, body: dict = Body(...)):
    """Body: accs (list) or pattern (METER_RESET / METER_ROLLOVER / NEGATIVE_VOLUME: every open account
    showing it), status, reason, comment, reviewed_by, corrected_volume, use_suggested."""
    run_ = validation_views.run(rid)
    if not run_:
        raise HTTPException(404, "Run not found")
    accs = body.get("accs") or []
    if body.get("pattern"):
        accs = [r["acc_no"] for r in validation_views.results(rid, pattern=body["pattern"], review="open",
                                                              limit=100000)["rows"]]
    cv = body.get("corrected_volume")
    try:
        n = reviews.save(date.fromisoformat(run_["period"]), accs, body.get("status", "RECONCILED"),
                         body.get("reason"), body.get("comment"), body.get("reviewed_by"),
                         float(cv) if cv not in (None, "") else None, bool(body.get("use_suggested")))
    except (reviews.ReviewError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    return {"saved": n}


@app.post("/api/validation/runs/{rid}/reviews/reopen")
def reopen_reviews(rid: int, body: dict = Body(...)):
    run_ = validation_views.run(rid)
    if not run_:
        raise HTTPException(404, "Run not found")
    reviews.remove(date.fromisoformat(run_["period"]), body.get("accs") or [], body.get("reviewed_by"))
    return {"ok": True}


@app.get("/api/validation/runs/{rid}/export")
def export_run(rid: int):
    r = validation_views.run(rid)
    if not r:
        raise HTTPException(404)
    return _xlsx(excel.validation_workbook(rid), f"Pre_Billing_Analysis_{r['period'][:7]}_run{rid}.xlsx")


# ------------------------------------------------------------------ reports

@app.get("/api/reports/billing")
def rep_billing(start: Optional[str] = None, end: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["posted"])
    return reports.billing_report(s, e)


@app.get("/api/reports/billing/export")
def rep_billing_x(start: Optional[str] = None, end: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["posted"])
    return _xlsx(excel.billing_report_workbook(s, e), f"BILLING_REPORT_{e:%b_%Y}.xlsx".upper())


def _last_posted() -> date:
    posted = reports.periods()["posted"]
    if not posted:
        raise HTTPException(404, "No posted billing listing loaded yet")
    return date.fromisoformat(posted[-1])


@app.get("/api/reports/sales-summary")
def rep_sales(period: Optional[str] = None, stage: str = "POSTED"):
    p = _d(period) or _last_posted()
    if stage.upper() not in ("PRE", "POSTED"):
        raise HTTPException(400, "stage must be PRE or POSTED")
    return reports.sales_summary(p, stage.upper())


@app.get("/api/reports/sales-summary/export")
def rep_sales_x(period: Optional[str] = None, stage: str = "POSTED"):
    p = _d(period) or _last_posted()
    if stage.upper() not in ("PRE", "POSTED"):
        raise HTTPException(400, "stage must be PRE or POSTED")
    return _xlsx(excel.sales_summary_workbook(p, stage.upper()), f"SALES_SUMMARY_{p:%b_%Y}.xlsx".upper())


@app.get("/api/reports/collections")
def rep_coll(start: Optional[str] = None, end: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["collections"])
    return reports.collections_report(s, e)


@app.get("/api/reports/collections/export")
def rep_coll_x(start: Optional[str] = None, end: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["collections"])
    return _xlsx(excel.collections_workbook(s, e), f"COLLECTIONS_{s:%b_%Y}_{e:%b_%Y}.xlsx".upper())


@app.get("/api/reports/volumes/periods")
def rep_vol_periods():
    from .analysis import volumes
    return volumes.periods()


@app.get("/api/reports/volumes")
def rep_vol(period: str):
    from .analysis import volumes
    return volumes.report(_day(period))


@app.get("/api/reports/volumes/pdf")
def rep_vol_pdf(period: str, download: bool = False):
    from .analysis import volumes
    p = _day(period)
    return _pdf(volumes.pdf(p), f"BILLED_VOLUMES_PER_ZONE_{p:%b_%Y}.pdf".upper(), download)


@app.get("/api/reports/volumes/export")
def rep_vol_x(period: str):
    from .analysis import volumes
    p = _day(period)
    return _xlsx(volumes.xlsx(p), f"BILLED_VOLUMES_PER_ZONE_{p:%b_%Y}.xlsx".upper())


@app.get("/api/reports/adjustments")
def rep_adj(start: Optional[str] = None, end: Optional[str] = None, zone: Optional[str] = None, reason: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["adjustments"])
    return reports.adjustments_report(s, e, zone or None, reason or None)


@app.get("/api/reports/adjustments/items")
def rep_adj_items(start: Optional[str] = None, end: Optional[str] = None, zone: Optional[str] = None, reason: Optional[str] = None,
                  type: Optional[str] = None, period: Optional[str] = None, category: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["adjustments"])
    p = _day(period) if period else None
    return reports.adjustments_items(s, e, zone or None, reason or None, type or None, p, category or None)


@app.get("/api/reports/adjustments/export")
def rep_adj_x(start: Optional[str] = None, end: Optional[str] = None, zone: Optional[str] = None, reason: Optional[str] = None):
    s, e = _range(start, end, reports.periods()["adjustments"])
    return _xlsx(excel.adjustments_workbook(s, e, zone or None, reason or None), f"ADJUSTMENTS_{s:%b_%Y}_{e:%b_%Y}.xlsx".upper())


# ------------------------------------------------------------------ WARIS / WASREB

@app.get("/api/waris")
def waris_list():
    p = reports.periods()
    src = {k: waris.SOURCES.get(k, "posted") for k in waris.REPORTS}
    return [{"key": k, "title": t, "months": p[src[k]]} for k, t in waris.REPORTS.items()]


def _waris_range(key, start, end):
    if key not in waris.REPORTS:
        raise HTTPException(404, "Unknown report")
    avail = reports.periods()[waris.SOURCES.get(key, "posted")]
    return _range(start, end, avail)


@app.get("/api/waris/{key}")
def waris_report(key: str, start: Optional[str] = None, end: Optional[str] = None,
                 zone: Optional[str] = None, scheme: Optional[str] = None):
    s, e = _waris_range(key, start, end)
    if (e.year - s.year) * 12 + e.month - s.month > 71:
        raise HTTPException(400, "Choose a range of at most 72 months")
    return waris.run(key, s, e, zone or None, scheme or None)


@app.get("/api/waris/{key}/export")
def waris_export(key: str, start: Optional[str] = None, end: Optional[str] = None,
                 zone: Optional[str] = None, scheme: Optional[str] = None):
    s, e = _waris_range(key, start, end)
    rep = waris.run(key, s, e, zone or None, scheme or None)
    return _xlsx(excel.waris_workbook(rep, s, e), f"WARIS_{key.upper()}_{s:%b_%Y}_{e:%b_%Y}.xlsx")


@app.get("/api/settings/wasreb")
def get_wasreb():
    m = wasreb_map.mapping()
    seen = db.fetch_all("""SELECT bill_type, sum(n) n FROM (
            SELECT bill_type, count(*) n FROM sales GROUP BY 1
            UNION ALL SELECT bill_type, count(*) n FROM collections GROUP BY 1) x
          WHERE bill_type IS NOT NULL GROUP BY 1 ORDER BY 1""")
    return {"lines": wasreb_map.ALL_LINES,
            "rules": [{"prefix": k, "line": v} for k, v in sorted(m.items())],
            "bill_types": [{"bill_type": r["bill_type"], "count": int(r["n"]),
                            "line": wasreb_map.line_for(r["bill_type"], m)} for r in seen]}


class RuleIn(BaseModel):
    prefix: str
    line: str


@app.put("/api/settings/wasreb")
def put_wasreb(rules: list[RuleIn]):
    bad = [r.line for r in rules if r.line not in wasreb_map.ALL_LINES]
    if bad:
        raise HTTPException(422, f"Unknown WASREB line(s): {', '.join(sorted(set(bad)))}")
    with db.connect() as conn:
        conn.execute("DELETE FROM bill_type_map")
        for r in rules:
            if r.prefix.strip():
                conn.execute("INSERT INTO bill_type_map VALUES (%s,%s) ON CONFLICT (bill_type) DO UPDATE "
                             "SET wasreb_line=EXCLUDED.wasreb_line", (wasreb_map.norm(r.prefix), r.line))
    return {"ok": True}


# ------------------------------------------------------------------ customer documents (PDF)

def _pdf(data: bytes, name: str, download: bool = False):
    disp = "attachment" if download else "inline"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{name}"'})


def _doc_call(fn, *args):
    try:
        return fn(*args)
    except documents.NotFound as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/documents/bill")
def doc_bill(acc: str, period: str, download: bool = False):
    p = _d(period)
    return _pdf(_doc_call(documents.water_bill, acc.strip(), p), f"WATER_BILL_{acc}_{p:%b_%Y}.pdf", download)


@app.get("/api/documents/bills")
def doc_bills(period: str, zone: Optional[str] = None, route: Optional[str] = None, download: bool = False):
    p = _d(period)
    name = f"WATER_BILLS_{(zone or 'ALL').replace(' ', '_')}_{p:%b_%Y}.pdf"
    return _pdf(_doc_call(documents.water_bills_batch, p, zone, route), name, download)


@app.get("/api/documents/ledger")
def doc_ledger(acc: str, start: str, end: str, download: bool = False):
    return _pdf(_doc_call(documents.ledger, acc.strip(), _d(start), _d(end)), f"CUSTOMER_LEDGER_{acc}.pdf", download)


@app.get("/api/documents/statement")
def doc_statement(acc: str, start: str, end: str, download: bool = False):
    return _pdf(_doc_call(documents.statement, acc.strip(), _d(start), _d(end)),
                f"ACCOUNT_STATEMENT_{acc}.pdf", download)


@app.get("/api/documents/routes")
def doc_routes(period: str):
    rows = db.fetch_all("""SELECT zone, route, count(*) n FROM billing_listing
                           WHERE stage='POSTED' AND period=%s AND acc_status = ANY(%s)
                           GROUP BY 1,2 ORDER BY 1,2""", (_d(period), refdata.status_codes("billed")))
    return rows


# ------------------------------------------------------------------ accounts / settings

@app.get("/api/accounts/{acc_no}")
def get_account(acc_no: str):
    a = reports.account(acc_no.strip())
    if not (a["listing"] or a["sales"] or a["collections"]):
        raise HTTPException(404, "Account not found")
    return a


@app.get("/api/settings/zones")
def get_zones():
    return db.fetch_all("SELECT zone, scheme, report_group FROM zone_map ORDER BY scheme, zone")


class ZoneIn(BaseModel):
    zone: str
    scheme: str
    report_group: str


@app.put("/api/settings/zones")
def put_zones(zones: list[ZoneIn]):
    with db.connect() as conn:
        for z in zones:
            conn.execute(
                "INSERT INTO zone_map (zone, scheme, report_group) VALUES (%s,%s,%s) "
                "ON CONFLICT (zone) DO UPDATE SET scheme=EXCLUDED.scheme, report_group=EXCLUDED.report_group",
                (z.zone.strip(), z.scheme.strip().upper(), z.report_group.strip().upper()))
        conn.execute("UPDATE cis_schemes s SET scheme = m.scheme FROM zone_map m WHERE m.zone = s.zone")
        conn.execute("UPDATE cis_accounts a SET scheme = m.scheme FROM zone_map m WHERE m.zone = a.zone")
    from . import refdata
    refdata.invalidate()
    return {"ok": True}


@app.get("/api/settings/tariffs")
def get_tariffs():
    try:
        t, _ = tariff_store.for_period(date.today())
    except tariff_store.TariffError:
        t = tariffs.DEFAULT
    return {**tariffs.as_dict(t), "use_true_actual_average": config.USE_TRUE_ACTUAL_AVERAGE,
            "spike_pct": config.SPIKE_PCT, "spike_min_m3": config.SPIKE_MIN_M3, "drop_pct": config.DROP_PCT}


@app.get("/api/health")
def health():
    db.fetch_one("SELECT 1 x")
    return {"ok": True}


# ------------------------------------------------------------------ frontend

STATIC_DIR = Path(os.getenv("STATIC_DIR", Path(__file__).resolve().parents[1] / "static"))
if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request):
        # v4.7: the customer portal and the phone apps have their own ports; old links on the back office forward there
        if path == "api" or path.startswith("api/"):          # an API address that does not exist: JSON 404, not the page
            return JSONResponse({"detail": "Not found"}, status_code=404)
        from . import access
        first = path.split("/", 1)[0]
        if first in ("portal", "field"):
            target = access.url("portal" if first == "portal" else "staff", request)
            rest = path.split("/", 1)[1] if "/" in path else ""
            dest = f"{target}/portal/{rest}" if first == "portal" else f"{target}/"
            return RedirectResponse(dest + (f"?{request.url.query}" if request.url.query else ""), status_code=307)
        from .web import static_file
        f = static_file(STATIC_DIR, path)
        if f:
            return FileResponse(f)
        return FileResponse(STATIC_DIR / "index.html")
