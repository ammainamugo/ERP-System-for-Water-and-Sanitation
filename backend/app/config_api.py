"""Configuration screens: tariff versions and the sewer billing method register."""
import io
import json
import uuid
from datetime import date

import pandas as pd
from fastapi import APIRouter, Body, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response

from . import config, db, refdata, tariff_store
from .engine.tariffs import (BLOCK_LABELS, CATEGORY_LABELS, DEFAULT_RATES, FLAT_LABELS, INACTIVE_STATUSES,
                             SEWER_METHODS)
from .ingest import loaders, readers

router = APIRouter(prefix="/api")


def _err(e):
    raise HTTPException(400, str(e))


# ================================================================== tariffs

@router.get("/tariffs")
def tariffs_list():
    return {"tariffs": tariff_store.list_all(),
            "labels": {"blocks": BLOCK_LABELS, "flat": FLAT_LABELS, "categories": CATEGORY_LABELS},
            "known_categories": [r["c"] for r in db.fetch_all(
                "SELECT DISTINCT category c FROM account_dim WHERE category IS NOT NULL ORDER BY 1")],
            "rule": "A billing month uses the approved tariff in force on the last day of that month."}


@router.get("/tariffs/{tid}")
def tariff_get(tid: int):
    try:
        return tariff_store.get(tid)
    except tariff_store.TariffError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/tariffs")
def tariff_create(body: dict = Body(...), x_user: str = Header(None)):
    try:
        return tariff_store.create(body, x_user)
    except tariff_store.TariffError as e:
        _err(e)


@router.put("/tariffs/{tid}")
def tariff_update(tid: int, body: dict = Body(...), x_user: str = Header(None)):
    try:
        return tariff_store.update(tid, body, x_user)
    except tariff_store.TariffError as e:
        _err(e)


@router.post("/tariffs/{tid}/approve")
def tariff_approve(tid: int, x_user: str = Header(None)):
    try:
        return tariff_store.approve(tid, x_user)
    except tariff_store.TariffError as e:
        _err(e)


@router.post("/tariffs/{tid}/withdraw")
def tariff_withdraw(tid: int):
    try:
        return tariff_store.withdraw(tid)
    except tariff_store.TariffError as e:
        _err(e)


@router.delete("/tariffs/{tid}")
def tariff_delete(tid: int):
    try:
        tariff_store.delete(tid)
        return {"ok": True}
    except tariff_store.TariffError as e:
        _err(e)


@router.get("/tariffs-calc")
def tariff_calc(category: str, m3: float, service: str = "WATER_AND_SEWER", ids: str = ""):
    out = []
    for tid in [int(x) for x in ids.split(",") if x]:
        try:
            out.append({"id": tid, **tariff_store.calculate(tid, category, m3, service)})
        except tariff_store.TariffError:
            pass
    return out


@router.get("/tariffs-default")
def tariff_default():
    return DEFAULT_RATES


# ================================================================== sewer billing method register

COLS = ["acc_no", "category", "acc_status", "service", "cur_rdg", "prev_rdg", "consumption",
        "billing_method", "houses", "reading", "volume"]
FILE_HEADERS = ["Account No", "Category", "Account Status", "Service", "Current Reading", "Previous Reading",
                "Consumption", "Billing Method", "Number of Houses", "Reading", "Volume"]
NUMERIC = {"cur_rdg", "prev_rdg", "consumption", "houses", "volume"}


def _f(v):
    return float(v) if v is not None and not isinstance(v, str) else v


def _latest_listing():
    r = db.fetch_one("SELECT stage, period FROM billing_listing ORDER BY period DESC, (stage='PRE') DESC LIMIT 1")
    return (r["stage"], r["period"]) if r else (None, None)


def _checks():
    """Register rows that disagree with the latest listing, and sewer-only accounts missing from it."""
    stage, period = _latest_listing()
    if not period:
        return {"listing": None, "issues": []}
    rows = db.fetch_all(
        """WITH l AS (SELECT acc_no, customer_name, category, acc_status, service, households
                      FROM billing_listing WHERE stage=%(s)s AND period=%(p)s)
           SELECT coalesce(m.acc_no, l.acc_no) acc_no, l.customer_name, l.service l_service, l.acc_status l_status,
                  l.households, m.billing_method, m.acc_status m_status, m.houses, m.service m_service,
                  (m.acc_no IS NOT NULL) in_register, (l.acc_no IS NOT NULL) in_listing
           FROM sewer_billing_method m FULL JOIN l ON l.acc_no = m.acc_no
           WHERE m.acc_no IS NOT NULL OR l.service = ANY(%(so)s)""",
        {"s": stage, "p": period, "so": refdata.service_codes_exact(False, True)})
    issues = []
    sewer_only = set(refdata.service_codes_exact(False, True))
    billed = set(refdata.status_codes("billed"))
    inactive = (set(INACTIVE_STATUSES) | set(refdata.status_codes()) - set(refdata.status_codes("active_connection"))) - billed
    for r in rows:
        st = (r["l_status"] or "").upper()
        method = (r["billing_method"] or "").upper()
        add = lambda kind, text: issues.append({"acc_no": r["acc_no"], "customer_name": r["customer_name"],
                                                "kind": kind, "text": text, "in_register": r["in_register"]})
        if not r["in_register"]:
            add("missing", f"Sewer-only account in the {period:%b %Y} listing with no billing method; "
                           f"it will be billed by houses ({_f(r['households']) or 0:g}) by default.")
            continue
        if not r["in_listing"]:
            add("not_in_listing", f"Not in the {period:%b %Y} listing.")
            continue
        if (r["l_service"] or "") not in sewer_only:
            add("not_sewer_only", f"Listing shows service {r['l_service']}, so the register is not used for it.")
        if st and st not in inactive and method.startswith("NO BILL"):
            add("no_bill_active", f"Status is {st} in the listing but the method is 'No bill - Inactive account'.")
        if st in inactive and method and not method.startswith("NO BILL"):
            add("bill_inactive", f"Status is {st} (inactive, not billed) but the method is {method}.")
        if method == "HOUSES" and not (_f(r["houses"]) or 0) > 0:
            add("no_houses", "Billed by houses but the number of houses is 0 or blank.")
        if r["m_status"] and st and r["m_status"].upper() != st:
            add("status_differs", f"Register status {r['m_status']} differs from listing status {st}.")
    return {"listing": {"stage": stage, "period": period.isoformat()}, "issues": issues}


@router.get("/sewer-methods")
def sewer_list(q: str = "", method: str = "", status: str = ""):
    where, p = ["true"], {}
    if q:
        where.append("(m.acc_no ILIKE %(q)s OR d.customer_name ILIKE %(q)s)")
        p["q"] = f"%{q.strip()}%"
    if method:
        where.append("upper(m.billing_method) = %(m)s")
        p["m"] = method.upper()
    if status:
        where.append("upper(m.acc_status) = %(st)s")
        p["st"] = status.upper()
    rows = db.fetch_all(
        f"""SELECT m.*, d.customer_name, d.zone, d.route, d.acc_status listing_status, d.service listing_service
            FROM sewer_billing_method m LEFT JOIN account_dim d ON d.acc_no = m.acc_no
            WHERE {' AND '.join(where)} ORDER BY m.acc_no""", p)
    rows = [{k: (_f(v) if k in NUMERIC else (v.isoformat() if hasattr(v, "isoformat") else v)) for k, v in r.items()}
            for r in rows]
    counts = db.fetch_all("SELECT upper(billing_method) m, count(*) n FROM sewer_billing_method GROUP BY 1 ORDER BY 2 DESC")
    return {"rows": rows, "counts": counts, "methods": SEWER_METHODS, **_checks()}


@router.get("/sewer-methods/lookup/{acc}")
def sewer_lookup(acc: str):
    """Account details to pre-fill the form when adding an account."""
    acc = acc.strip()
    cur = db.fetch_one("SELECT * FROM sewer_billing_method WHERE acc_no=%s", (acc,))
    stage, period = _latest_listing()
    l = db.fetch_one(
        """SELECT acc_no, customer_name, category, acc_status, service, cur_rdg, prev_rdg, consp, households, reading
           FROM billing_listing WHERE acc_no=%s ORDER BY period DESC, (stage='PRE') DESC LIMIT 1""", (acc,))
    if not l and not cur:
        raise HTTPException(404, f"Account {acc} is not in any loaded billing listing")
    return {"existing": {k: _f(v) if k in NUMERIC else v for k, v in cur.items()} if cur else None,
            "listing": {k: _f(v) if k in ("cur_rdg", "prev_rdg", "consp", "households") else v for k, v in l.items()} if l else None}


def _clean(body: dict, acc: str | None = None):
    out = {}
    out["acc_no"] = (acc or str(body.get("acc_no") or "")).strip()
    if not out["acc_no"]:
        raise HTTPException(400, "Account number is required")
    m = str(body.get("billing_method") or "").strip().upper()
    if m not in SEWER_METHODS:
        raise HTTPException(400, f"Billing method must be one of: {', '.join(SEWER_METHODS)}")
    out["billing_method"] = m
    for k in COLS:
        if k in ("acc_no", "billing_method"):
            continue
        v = body.get(k)
        if k in NUMERIC:
            if v in (None, ""):
                out[k] = None
            else:
                try:
                    out[k] = float(v)
                except (TypeError, ValueError):
                    raise HTTPException(400, f"{k.replace('_', ' ')} must be a number") from None
        else:
            out[k] = (str(v).strip() or None) if v is not None else None
    if m == "HOUSES" and not (out.get("houses") or 0) > 0:
        raise HTTPException(400, "Billing by houses needs the number of houses (1 or more)")
    return out


def _audit(conn, action, acc, before=None, after=None):
    conn.execute("INSERT INTO audit_log (action, dataset, record_id, before, after) VALUES (%s,'sewer_method',NULL,%s,%s)",
                 (f"{action} {acc}", json.dumps(before, default=str) if before else None,
                  json.dumps(after, default=str) if after else None))


@router.post("/sewer-methods")
def sewer_create(body: dict = Body(...)):
    row = _clean(body)
    if db.fetch_one("SELECT 1 FROM sewer_billing_method WHERE acc_no=%s", (row["acc_no"],)):
        raise HTTPException(409, f"Account {row['acc_no']} is already in the register; edit it instead")
    with db.connect() as conn:
        conn.execute(f"INSERT INTO sewer_billing_method ({', '.join(COLS)}, updated_at) "
                     f"VALUES ({', '.join('%(' + c + ')s' for c in COLS)}, now())", row)
        _audit(conn, "add", row["acc_no"], after=row)
    return row


@router.put("/sewer-methods/{acc}")
def sewer_update(acc: str, body: dict = Body(...)):
    before = db.fetch_one("SELECT * FROM sewer_billing_method WHERE acc_no=%s", (acc,))
    if not before:
        raise HTTPException(404, f"Account {acc} is not in the register")
    row = _clean(body, acc)
    with db.connect() as conn:
        conn.execute(f"UPDATE sewer_billing_method SET {', '.join(c + '=%(' + c + ')s' for c in COLS if c != 'acc_no')}, "
                     "updated_at=now() WHERE acc_no=%(acc_no)s", row)
        _audit(conn, "edit", acc, before={k: before[k] for k in COLS}, after=row)
    return row


@router.delete("/sewer-methods/{acc}")
def sewer_delete(acc: str):
    before = db.fetch_one("SELECT * FROM sewer_billing_method WHERE acc_no=%s", (acc,))
    if not before:
        raise HTTPException(404, f"Account {acc} is not in the register")
    with db.connect() as conn:
        conn.execute("DELETE FROM sewer_billing_method WHERE acc_no=%s", (acc,))
        _audit(conn, "delete", acc, before={k: before[k] for k in COLS})
    return {"ok": True}


@router.get("/sewer-methods/export")
def sewer_export():
    """The register in the same layout as sewer_billing_method.csv, so it can be edited and re-imported."""
    df = db.query_df(f"SELECT {', '.join(COLS)} FROM sewer_billing_method ORDER BY acc_no")
    df.columns = FILE_HEADERS
    for c in ["Current Reading", "Previous Reading", "Consumption", "Number of Houses", "Volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").map(lambda v: "" if pd.isna(v) else (f"{v:g}"))
    df["Billing Method"] = df["Billing Method"].map(
        lambda m: "No bill - Inactive account" if str(m).upper().startswith("NO BILL") else m)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="sewer_billing_method_{date.today():%Y%m%d}.csv"'})


@router.post("/sewer-methods/import")
def sewer_import(file: UploadFile = File(...), mode: str = Form("merge")):
    if mode not in ("merge", "replace"):
        raise HTTPException(400, "mode must be merge or replace")
    tmp = config.DATA_DIR / "uploads" / f"{uuid.uuid4().hex[:8]}-{config.safe_name(file.filename)}"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    config.save_upload(file.file, tmp)
    try:
        df = readers.read_file(tmp)
        if loaders.detect(df.columns) != "sewer_method":
            raise HTTPException(400, "This file does not look like a sewer billing method register "
                                     "(it needs Account No and Billing Method columns).")
        n, _ = loaders.load_sewer_method(df, None, mode=mode)
    finally:
        tmp.unlink(missing_ok=True)
    total = db.fetch_one("SELECT count(*) n FROM sewer_billing_method")["n"]
    return {"rows": n, "register": total, "mode": mode}


@router.post("/sewer-methods/revalidate")
def sewer_revalidate():
    """Re-run the validation of the latest pre-billing listing with the current register and tariff."""
    from .analysis import prebilling
    r = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE stage='PRE'")
    if not r or not r["p"]:
        raise HTTPException(404, "No pre-billing listing loaded")
    try:
        rid = prebilling.run_validation(r["p"], trigger="configuration changed")
    except (ValueError, tariff_store.TariffError) as e:
        _err(e)
    return {"run_id": rid, "period": r["p"].isoformat()}
