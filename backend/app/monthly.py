"""Monthly data module: one report type x one month at a time, with full CRUD.

  GET    /api/monthly/meta                              datasets and their fields
  GET    /api/monthly/{ds}/months?start=&end=           month-by-month status
  GET    /api/monthly/{ds}/{period}/records             list / search / page
  POST   /api/monthly/{ds}/{period}/records             add a record
  PUT    /api/monthly/{ds}/records/{id}                 edit a record
  DELETE /api/monthly/{ds}/records/{id}                 delete a record
  POST   /api/monthly/{ds}/{period}/upload              load (or replace) the month from a file
  DELETE /api/monthly/{ds}/{period}                     delete the whole month
  GET    /api/monthly/{ds}/{period}/export              the month as CSV
  GET    /api/audit                                     change history

Every change is written to audit_log with the record before and after.
"""
import calendar
import csv
import io
import json
import time
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from . import config, db, pipeline
from .ingest import loaders

router = APIRouter(prefix="/api")

# name, label, type (text | number | date), required
FIELDS = {
    "listing": [
        ("acc_no", "Account no", "text", True), ("customer_name", "Customer name", "text", False),
        ("zone", "Zone", "text", False), ("route", "Route", "text", False),
        ("category", "Category", "text", False), ("sub_category", "Sub category", "text", False),
        ("acc_status", "Status", "text", False), ("service", "Service", "text", False),
        ("meter_no", "Meter no", "text", False), ("mobile", "Mobile", "text", False),
        ("prev_rdg", "Prev reading", "number", False), ("cur_rdg", "Cur reading", "number", False),
        ("consp", "Consumption", "number", False), ("opening_bal", "Opening bal", "number", False),
        ("water", "Water", "number", False), ("meter_rent", "Meter rent", "number", False),
        ("sewer", "Sewer", "number", False), ("sanitation_levy", "Sanitation levy", "number", False),
        ("fittings", "Fittings", "number", False), ("connection", "Connection", "number", False),
        ("others", "Others", "number", False), ("total_bill", "Total bill", "number", False),
        ("closing_bal", "Closing bal", "number", False), ("households", "Households", "number", False),
        ("reading", "Reading", "text", False), ("exempt_type", "Exempt type", "text", False),
        ("exempt_reason", "Exempt reason", "text", False), ("rdg_date", "Reading date", "text", False),
        ("water_billed", "Water billed (m³)", "number", False), ("sewer_billed", "Sewer billed (m³)", "number", False),
    ],
    "sales": [
        ("invo_date", "Invoice date", "date", False), ("account_name", "Account name", "text", False),
        ("acc_no", "Account no", "text", True), ("old_acc", "Old account", "text", False),
        ("status", "Status", "text", False), ("category", "Category", "text", False),
        ("username", "User", "text", False), ("invoice_code", "Invoice code", "text", True),
        ("amount", "Invoice amount", "number", True), ("balance", "Invoice balance", "number", False),
        ("bill_type", "Bill type", "text", True), ("scheme", "Scheme", "text", False),
        ("zone", "Zone", "text", False), ("route", "Route", "text", False),
    ],
    "collections": [
        ("account_name", "Account name", "text", False), ("acc_no", "Account", "text", True),
        ("reference", "Reference", "text", False), ("rcpt_code", "Receipt code", "text", True),
        ("bill_type", "Bill type", "text", True), ("rcpt_date", "Receipt date", "date", True),
        ("amount", "Amount", "number", True), ("connection_type", "Connection type", "text", False),
        ("service_type", "Service type", "text", False),
    ],
    "adjustments": [
        ("acc_no", "Account no", "text", True), ("name", "Name", "text", False),
        ("adj_date", "Date", "date", True), ("requested_by", "Requested by", "text", False),
        ("adj_type", "Type (DR/CR)", "text", True), ("amount", "Amount", "number", True),
        ("approver_1", "Approver 1", "text", False), ("approver_2", "Approver", "text", False),
        ("approved_date", "Approved date", "date", False), ("particulars", "Particulars", "text", False),
        ("scheme", "Scheme", "text", False), ("zone", "Zone", "text", False), ("route", "Route", "text", False),
    ],
}
META = {
    "listing": {"label": "Billing listing", "table": "billing_listing", "amount": "water",
                "amount_label": "Water billed (KES)", "where": "stage='POSTED'",
                "search": ["acc_no", "customer_name", "meter_no", "zone", "route"],
                "list": ["acc_no", "customer_name", "zone", "category", "acc_status", "service", "reading",
                         "prev_rdg", "cur_rdg", "consp", "water", "sewer", "sanitation_levy", "total_bill",
                         "closing_bal"],
                "file_hint": "The monthly BILLING LISTING export (#, Acc No, Customer Name ...)."},
    "sales": {"label": "Sales summary (invoices)", "table": "sales", "amount": "amount",
              "amount_label": "Invoiced (KES)", "where": "TRUE",
              "search": ["acc_no", "account_name", "invoice_code", "bill_type", "zone"],
              "list": ["invo_date", "invoice_code", "acc_no", "account_name", "category", "bill_type",
                       "amount", "balance", "zone", "username"],
              "file_hint": "SALES SUMMARY PER BILLTYPE CSV (title row and totals row are handled)."},
    "collections": {"label": "Collections (receipts)", "table": "collections", "amount": "amount",
                    "amount_label": "Collected (KES)", "where": "TRUE",
                    "search": ["acc_no", "account_name", "rcpt_code", "reference", "bill_type"],
                    "list": ["rcpt_date", "rcpt_code", "reference", "acc_no", "account_name", "bill_type",
                             "amount", "service_type"],
                    "file_hint": "COLLECTION PER BILLTYPE DETAILS CSV (GRAND AMOUNT TOTAL row is handled)."},
    "adjustments": {"label": "Adjustments", "table": "adjustments", "amount": "amount",
                    "amount_label": "Net adjustments (KES)", "where": "TRUE",
                    "search": ["acc_no", "name", "particulars", "requested_by", "zone"],
                    "list": ["adj_date", "acc_no", "name", "adj_type", "amount", "particulars", "zone",
                             "requested_by", "approver_2"],
                    "file_hint": "ADJUSTMENT REPORT CSV (letterhead and GRAND AMOUNT row are handled)."},
}


def _ds(ds):
    if ds not in META:
        raise HTTPException(404, f"Unknown report type '{ds}'")
    return META[ds]


def _p(period: str) -> date:
    try:
        d = date.fromisoformat(period[:10] if len(period) >= 10 else period + "-01")
    except ValueError:
        raise HTTPException(400, f"Bad month: {period}") from None
    return date(d.year, d.month, 1)


def _jsonable(r):
    out = {}
    for k, v in r.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def _clean(ds, values: dict, partial=False):
    """Validate and convert user input for one record."""
    out, errors = {}, []
    for name, label, typ, required in FIELDS[ds]:
        if name not in values:
            if required and not partial:
                errors.append(f"{label} is required")
            continue
        v = values[name]
        if isinstance(v, str):
            v = v.strip()
        if v in ("", None):
            if required:
                errors.append(f"{label} is required")
            out[name] = None
            continue
        if typ == "number":
            try:
                out[name] = Decimal(str(v).replace(",", ""))
            except Exception:  # noqa: BLE001
                errors.append(f"{label} must be a number")
        elif typ == "date":
            try:
                out[name] = date.fromisoformat(str(v)[:10])
            except ValueError:
                errors.append(f"{label} must be a date (YYYY-MM-DD)")
        else:
            out[name] = str(v)
    if ds == "adjustments" and out.get("adj_type"):
        out["adj_type"] = out["adj_type"].upper()
        if out["adj_type"] not in ("DR", "CR"):
            errors.append("Type must be DR or CR")
    if ds == "listing":
        for k in ("acc_status", "service"):
            if out.get(k):
                out[k] = out[k].upper()
    if errors:
        raise HTTPException(422, "; ".join(errors))
    return out


def _audit(conn, action, ds, period=None, record_id=None, before=None, after=None):
    conn.execute(
        "INSERT INTO audit_log (action, dataset, period, record_id, before, after) VALUES (%s,%s,%s,%s,%s,%s)",
        (action, ds, period, record_id,
         json.dumps(_jsonable(before)) if before else None,
         json.dumps(_jsonable(after)) if after else None))


def _refresh_load(conn, ds, period, status="EDITED"):
    m = META[ds]
    r = conn.execute(
        f"SELECT count(*), coalesce(sum({m['amount']}),0) FROM {m['table']} WHERE period=%s AND {m['where']}",
        (period,)).fetchone()
    if r[0] == 0:
        conn.execute("DELETE FROM monthly_loads WHERE dataset=%s AND period=%s", (ds, period))
        return
    conn.execute(
        """INSERT INTO monthly_loads (dataset, period, rows_loaded, amount_total, status, notes, loaded_at)
           VALUES (%s,%s,%s,%s,%s,'Records added or edited on screen', now())
           ON CONFLICT (dataset, period) DO UPDATE SET rows_loaded=EXCLUDED.rows_loaded,
             amount_total=EXCLUDED.amount_total, status=%s,
             notes='Records added or edited on screen after loading'""",
        (ds, period, r[0], r[1], status, status))


# ------------------------------------------------------------------ endpoints

@router.get("/monthly/meta")
def meta():
    return {ds: {"label": m["label"], "amount_label": m["amount_label"], "list": m["list"],
                 "file_hint": m["file_hint"],
                 "fields": [{"name": n, "label": l, "type": t, "required": r} for n, l, t, r in FIELDS[ds]]}
            for ds, m in META.items()}


@router.get("/monthly/{ds}/months")
def months(ds: str, start: Optional[str] = None, end: Optional[str] = None):
    m = _ds(ds)
    rows = db.fetch_all(
        f"""SELECT period, count(*) n, sum({m['amount']}) amount FROM {m['table']}
            WHERE {m['where']} {"AND period >= %(s)s" if start else ""} {"AND period <= %(e)s" if end else ""}
            GROUP BY 1 ORDER BY 1""",
        {"s": _p(start) if start else None, "e": _p(end) if end else None})
    loads = {r["period"]: r for r in db.fetch_all(
        """SELECT l.*, u.filename FROM monthly_loads l LEFT JOIN uploads u ON u.id = l.upload_id
           WHERE dataset=%s""", (ds,))}
    out = []
    for r in rows:
        ld = loads.get(r["period"], {})
        out.append(_jsonable({"period": r["period"], "rows": r["n"], "amount": r["amount"],
                              "report_total": ld.get("report_total"), "status": ld.get("status") or "LOADED",
                              "notes": ld.get("notes"), "filename": ld.get("filename"),
                              "loaded_at": ld.get("loaded_at")}))
    return out


@router.get("/monthly/{ds}/{period}/records")
def records(ds: str, period: str, q: Optional[str] = None, page: int = 1, size: int = 50,
            sort: Optional[str] = None, desc: bool = False):
    m = _ds(ds)
    p = _p(period)
    where = ["period = %(p)s", m["where"]]
    params = {"p": p}
    if q:
        where.append("(" + " OR ".join(f"{c}::text ILIKE %(q)s" for c in m["search"]) + ")")
        params["q"] = f"%{q.strip()}%"
    names = [f[0] for f in FIELDS[ds]]
    sort = sort if sort in names else (m["list"][0] if ds != "listing" else "acc_no")
    w = " AND ".join(where)
    total = db.fetch_one(f"SELECT count(*) n, coalesce(sum({m['amount']}),0) amount FROM {m['table']} WHERE {w}", params)
    size = max(1, min(size, 500))
    rows = db.fetch_all(
        f"SELECT id, {', '.join(names)} FROM {m['table']} WHERE {w} "
        f"ORDER BY {sort} {'DESC' if desc else 'ASC'} NULLS LAST, id LIMIT {size} OFFSET {(max(page, 1) - 1) * size}",
        params)
    return {"total": total["n"], "amount": float(total["amount"]), "page": page, "size": size,
            "rows": [_jsonable(r) for r in rows]}


@router.post("/monthly/{ds}/{period}/records")
def create(ds: str, period: str, values: dict):
    m = _ds(ds)
    p = _p(period)
    rec = _clean(ds, values)
    rec["period"] = p
    if ds == "listing":
        rec["stage"] = "POSTED"
    cols = list(rec)
    with db.connect() as conn:
        try:
            new = conn.execute(
                f"INSERT INTO {m['table']} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id",
                [rec[c] for c in cols]).fetchone()[0]
        except Exception as e:  # noqa: BLE001
            if "duplicate key" in str(e):
                raise HTTPException(409, f"Account {rec.get('acc_no')} already has a listing row for {p:%B %Y}") from e
            raise
        _audit(conn, "create", ds, p, new, after=rec)
        _refresh_load(conn, ds, p)
    if ds == "listing":
        loaders.refresh_account_dim()
    return {"id": new}


@router.put("/monthly/{ds}/records/{rid}")
def update(ds: str, rid: int, values: dict):
    m = _ds(ds)
    names = [f[0] for f in FIELDS[ds]]
    before = db.fetch_one(f"SELECT id, period, {', '.join(names)} FROM {m['table']} WHERE id=%s", (rid,))
    if not before:
        raise HTTPException(404, "Record not found")
    rec = _clean(ds, values, partial=True)
    if not rec:
        return {"ok": True}
    with db.connect() as conn:
        conn.execute(f"UPDATE {m['table']} SET {', '.join(f'{c}=%s' for c in rec)} WHERE id=%s",
                     [*rec.values(), rid])
        _audit(conn, "update", ds, before["period"], rid, before=before, after={**before, **rec})
        _refresh_load(conn, ds, before["period"])
    if ds == "listing":
        loaders.refresh_account_dim()
    return {"ok": True}


@router.delete("/monthly/{ds}/records/{rid}")
def delete(ds: str, rid: int):
    m = _ds(ds)
    names = [f[0] for f in FIELDS[ds]]
    before = db.fetch_one(f"SELECT id, period, {', '.join(names)} FROM {m['table']} WHERE id=%s", (rid,))
    if not before:
        raise HTTPException(404, "Record not found")
    with db.connect() as conn:
        conn.execute(f"DELETE FROM {m['table']} WHERE id=%s", (rid,))
        _audit(conn, "delete", ds, before["period"], rid, before=before)
        _refresh_load(conn, ds, before["period"])
    if ds == "listing":
        loaders.refresh_account_dim()
    return {"ok": True}


@router.delete("/monthly/{ds}/{period}")
def delete_month(ds: str, period: str):
    m = _ds(ds)
    p = _p(period)
    with db.connect() as conn:
        n = conn.execute(f"DELETE FROM {m['table']} WHERE period=%s AND {m['where']}", (p,)).rowcount
        conn.execute("DELETE FROM monthly_loads WHERE dataset=%s AND period=%s", (ds, p))
        _audit(conn, "delete_month", ds, p, after={"rows_deleted": n})
    if ds == "listing":
        loaders.refresh_account_dim()
    return {"deleted": n}


@router.post("/monthly/{ds}/{period}/upload")
def upload_month(ds: str, period: str, file: UploadFile = File(...), replace: bool = Form(False),
                 wait: bool = Form(False)):
    _ds(ds)
    p = _p(period)
    if not file.filename or not file.filename.lower().endswith((".csv", ".xlsx", ".xlsm", ".xls")):
        raise HTTPException(400, "Only CSV or Excel files are accepted")
    existing = loaders.month_has_data(ds, p)
    if existing and not replace:
        raise HTTPException(409, f"{p:%B %Y} already has {existing:,} {META[ds]['label'].lower()} records. "
                                 f"Tick 'Replace' to overwrite them.")
    dest = config.UPLOAD_DIR / f"{int(time.time() * 1000)}_{config.safe_name(file.filename)}"
    config.save_upload(file.file, dest)
    uid = pipeline.register_upload(dest, file.filename, source="monthly", period=p,
                                   stage="POSTED" if ds == "listing" else None, forced_type=ds)
    if wait:
        try:
            pipeline.run_now(uid)
        except Exception:  # noqa: BLE001
            pass
    else:
        pipeline.submit(uid)       # processed in the background; poll /api/uploads/{id}
    return db.fetch_one("SELECT id, status, rows_loaded, message FROM uploads WHERE id=%s", (uid,))


@router.get("/monthly/{ds}/{period}/count")
def month_count(ds: str, period: str):
    """Records already held for the month (checked before a file is sent)."""
    _ds(ds)
    return {"records": loaders.month_has_data(ds, _p(period)) or 0}


@router.get("/monthly/{ds}/{period}/export")
def export_month(ds: str, period: str):
    m = _ds(ds)
    p = _p(period)
    names = [f[0] for f in FIELDS[ds]]
    labels = [f[1] for f in FIELDS[ds]]
    rows = db.fetch_all(f"SELECT {', '.join(names)} FROM {m['table']} WHERE period=%s AND {m['where']} "
                        f"ORDER BY id", (p,))
    month_end = date(p.year, p.month, calendar.monthrange(p.year, p.month)[1]).strftime("%m/%d/%Y")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Month"] + labels)
    for r in rows:
        w.writerow([month_end] + ["" if r[n] is None else r[n] for n in names])
    name = f"{ds}_{p:%B_%Y}.csv"
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/audit")
def audit(dataset: Optional[str] = None, period: Optional[str] = None, limit: int = 200):
    where, params = [], {}
    if dataset:
        where.append("dataset=%(d)s"); params["d"] = dataset
    if period:
        where.append("period=%(p)s"); params["p"] = _p(period)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = db.fetch_all(f"SELECT * FROM audit_log {w} ORDER BY id DESC LIMIT {int(min(limit, 1000))}", params)
    return [_jsonable(r) for r in rows]
