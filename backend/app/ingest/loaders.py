"""Detect file types, normalise columns, reconcile totals and load into PostgreSQL.

Accepted shapes for each dataset (all detected from the column headings):

  listing      raw monthly listing (#, Acc No, ... + totals row), pre-billing
               billing.csv, merged history (Month column), Billing_Listing_Merged /
               25.26 listing workbook ('#' holds the month)
  sales        raw SALES SUMMARY PER BILLTYPE (title row + totals row), merged CSV
               (Month column), Sales_Merged / 25.26 workbook
  collections  raw COLLECTION PER BILLTYPE DETAILS (GRAND AMOUNT TOTAL row), merged CSV,
               Collection_merged / 25.26 workbook
  adjustments  raw ADJUSTMENT REPORT (letterhead + GRAND AMOUNT row), merged CSV,
               Adjustment_merged / 25.26 workbook
  sewer_method sewer_billing_method.csv

The month of each record comes from, in order: the month chosen on screen, the
file's Month column, a date-valued '#'/'No.' column, the file name
(October_2026.csv), and finally the record's own date. A file's totals / GRAND row is
compared with the sum of what was loaded (as the merge scripts do) and the result is
kept per month in monthly_loads.
"""
import json
import calendar
import re
from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd

from .. import db

DATASETS = ("listing", "sales", "collections", "adjustments")

# ------------------------------------------------------------------
# Detection
# ------------------------------------------------------------------

def detect(columns) -> str:
    cols = set(columns)
    if "BILLING METHOD" in cols and ({"ACCOUNT NO"} & cols):
        return "sewer_method"
    if {"INVO CODE", "INVO AMOUNT"} <= cols:
        return "sales"
    if "RCPT CODE" in cols and "AMOUNT" in cols:
        return "collections"
    if {"TYP", "AMOUNT"} <= cols and ("PARTICULARS" in cols or "ACC #" in cols):
        return "adjustments"
    if ({"ACC NO", "ACCOUNT NO"} & cols) and ({"CUR RDG", "CURRENT READING"} & cols):
        return "listing"
    raise ValueError(
        "Could not recognise this file. Expected a billing listing, history, sewer billing "
        "method, sales summary, collections or adjustments report."
    )


# ------------------------------------------------------------------
# Value helpers
# ------------------------------------------------------------------

def _txt(v):
    if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    t = str(v).strip()
    return t or None


def to_text(s: pd.Series) -> pd.Series:
    return pd.Series([_txt(v) for v in s.tolist()], index=s.index, dtype=object)


def upper_text(s: pd.Series) -> pd.Series:
    return pd.Series([v.upper() if isinstance(v, str) else None for v in s.tolist()],
                     index=s.index, dtype=object)


def clean_acc(s: pd.Series) -> pd.Series:
    def one(v):
        t = _txt(v)
        if t is None:
            return None
        t = re.sub(r"\.0$", "", t)
        return None if t.lower() in ("nan", "none", "null") else t
    return pd.Series([one(v) for v in s.tolist()], index=s.index, dtype=object)


def to_num(s: pd.Series) -> pd.Series:
    vals = [v.replace(",", "").strip() if isinstance(v, str) else v for v in s.tolist()]
    return pd.to_numeric(pd.Series(vals, index=s.index, dtype=object), errors="coerce")


def _date_parts(text):
    m = re.match(r"^\s*(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})", str(text))
    return tuple(int(x) for x in m.groups()) if m else None


def detect_dayfirst(s: pd.Series, default=True) -> bool:
    """dd/mm/yyyy or mm/dd/yyyy? Decided from the values themselves."""
    day_first = month_first = 0
    for v in pd.Series(s.dropna().unique()).head(5000):
        if isinstance(v, (pd.Timestamp, date)):
            continue
        p = _date_parts(v)
        if not p or p[0] > 31:          # ISO yyyy-mm-dd: no ambiguity
            continue
        if p[0] > 12:
            day_first += 1
        elif p[1] > 12:
            month_first += 1
    if day_first == month_first:
        return default
    return day_first > month_first


def to_date(s: pd.Series, dayfirst=None) -> pd.Series:
    """Parse mixed date cells (datetimes, Excel serials, text), once per unique value."""
    if dayfirst is None:
        dayfirst = detect_dayfirst(s)

    def one(v):
        if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)):
            return None
        if isinstance(v, (pd.Timestamp, date)):
            return pd.Timestamp(v)
        if isinstance(v, (int, float)) and 20000 < v < 80000:   # Excel serial
            return pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))
        txt = str(v).strip()
        p = _date_parts(txt)
        if p and p[0] > 31:                                     # yyyy/mm/dd
            t = pd.to_datetime(f"{p[0]}-{p[1]:02d}-{p[2]:02d}", errors="coerce")
        else:
            t = pd.to_datetime(txt, errors="coerce", dayfirst=dayfirst)
        return None if pd.isna(t) else t
    cache, out = {}, []
    for v in s.tolist():
        k = None if (isinstance(v, float) and np.isnan(v)) else v
        try:
            if k not in cache:
                cache[k] = one(v)
            out.append(cache[k])
        except TypeError:
            out.append(one(v))
    return pd.Series(out, index=s.index, dtype=object)


def month_start(ts: pd.Series) -> pd.Series:
    return ts.map(lambda t: None if t is None or pd.isna(t) else date(t.year, t.month, 1))


def as_date(ts: pd.Series) -> pd.Series:
    return ts.map(lambda t: None if t is None or pd.isna(t) else t.date())


MONTHS = {n.lower(): i for i, n in enumerate(calendar.month_name) if n}
MONTHS.update({a.lower(): i for i, a in enumerate(calendar.month_abbr) if a})
MONTHS["sept"] = 9


def month_from_filename(name: str):
    """'October_2026.csv', 'b2b4cc67-Oct-2026.csv', '10_2026.csv' -> date(2026, 10, 1)."""
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", name or "")
    for word, year in re.findall(r"([A-Za-z]+)[\s_\-]*((?:19|20)\d{2})", stem):
        m = MONTHS.get(word.lower())
        if m:
            return date(int(year), m, 1)
    m = re.search(r"(?<!\d)(0?[1-9]|1[0-2])[\s_\-/]((?:19|20)\d{2})(?!\d)", stem)
    if m:
        return date(int(m.group(2)), int(m.group(1)), 1)
    return None


def parse_periods(s: pd.Series) -> pd.Series:
    """Month labels -> first day of month.

    Handles datetimes, 'MM/DD/YYYY', 'Month YYYY', 'Month-YYYY' and short labels such
    as '26-May' / '30-Jun' (placed in the latest such month not after the newest full date).
    """
    uniq = pd.Series(s.dropna().unique())
    full, mapping = {}, {}
    for v in uniq:
        if isinstance(v, (pd.Timestamp, date)):
            full[v] = pd.Timestamp(v)
            continue
        txt = str(v).strip()
        t = pd.NaT
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%B %Y", "%B-%Y", "%b %Y", "%b-%Y", "%Y-%m-%d %H:%M:%S"):
            t = pd.to_datetime(txt, format=fmt, errors="coerce")
            if not pd.isna(t):
                break
        if pd.isna(t) and not re.fullmatch(r"\d{1,2}-[A-Za-z]{3}", txt):
            t = pd.to_datetime(txt, errors="coerce")
        if not pd.isna(t):
            full[v] = t
    latest = max(full.values()) if full else pd.Timestamp.today()
    for v in uniq:
        if v in full:
            mapping[v] = date(full[v].year, full[v].month, 1)
            continue
        m = re.search(r"([A-Za-z]{3})", str(v))
        mon = MONTHS.get(m.group(1).lower()) if m else None
        if mon:
            year = latest.year if mon <= latest.month else latest.year - 1
            mapping[v] = date(year, mon, 1)
    return s.map(mapping)


def _col(df, *names):
    for n in names:
        if n in df.columns:
            return df[n]
    return pd.Series([None] * len(df), index=df.index, dtype=object)


def _is_dateish(s: pd.Series) -> bool:
    v = s.dropna()
    if v.empty:
        return False
    sample = v.head(200)
    hits = sum(1 for x in sample if isinstance(x, (pd.Timestamp, date))
               or (isinstance(x, str) and re.match(r"^\d{1,2}/\d{1,2}/\d{4}$|^\d{4}-\d{2}-\d{2}", x.strip())))
    return hits / len(sample) > 0.8


def resolve_periods(df, period=None, filename=None, fallback_dates=None):
    """Return (period Series, how it was decided)."""
    n = len(df)
    if period is not None:
        return pd.Series([period] * n, index=df.index, dtype=object), "selected month"
    if "MONTH" in df.columns:
        return parse_periods(df["MONTH"]), "Month column"
    for c in ("#", "NO."):
        if c in df.columns and _is_dateish(df[c]):
            return parse_periods(df[c]), f"'{c}' column"
    fm = month_from_filename(filename or "")
    if fm is not None:
        return pd.Series([fm] * n, index=df.index, dtype=object), "file name"
    if fallback_dates is not None:
        return month_start(fallback_dates), "record dates"
    return pd.Series([None] * n, index=df.index, dtype=object), "unknown"


def _total(values):
    vals = [Decimal(str(v)) for v in values if v is not None and not pd.isna(v)]
    return sum(vals, Decimal(0)) if vals else None


# ------------------------------------------------------------------
# Billing listings
# ------------------------------------------------------------------

LISTING_COMMON = {
    "CUSTOMER NAME": "customer_name", "ZONE": "zone", "ROUTE": "route",
    "CATEGORY": "category", "SUB CATEGORY": "sub_category", "SERVICE": "service",
    "METER NO": "meter_no", "MOBILE": "mobile", "OPENING BAL": "opening_bal",
    "METER RENT": "meter_rent", "SANITATION LEVY": "sanitation_levy",
    "FITTINGS &": "fittings", "CONNECTION": "connection", "OTHERS": "others",
    "TOTAL BILL": "total_bill", "CLOSING BAL": "closing_bal", "LATITUDE": "latitude",
    "LONGITUDE": "longitude", "CLOSING RDG": "closing_rdg", "READING": "reading",
    "EXEMPT TYPE": "exempt_type", "EXEMPT REASON": "exempt_reason",
    "DISC TYPE": "disc_type", "DATE": "rdg_date", "WATER BILLED": "water_billed",
    "SEWER BILLED": "sewer_billed",
}
LISTING_PRE = {
    **LISTING_COMMON, "ACCOUNT NO": "acc_no", "ACCOUNT STATUS": "acc_status",
    "CURRENT READING": "cur_rdg", "PREVIOUS READING": "prev_rdg", "CONSUMPTION": "consp",
    "WATER BILL": "water", "SEWER BILL": "sewer", "NUMBER OF HOUSES": "households",
}
LISTING_POSTED = {
    **LISTING_COMMON, "ACC NO": "acc_no", "ACC STATUS": "acc_status",
    "CUR RDG": "cur_rdg", "PREV RDG": "prev_rdg", "CONSP": "consp",
    "WATER": "water", "SEWER": "sewer", "HOUSEHOLDS": "households",
}
NUMERIC_LISTING = [
    "cur_rdg", "prev_rdg", "consp", "opening_bal", "water", "meter_rent", "sewer",
    "sanitation_levy", "fittings", "connection", "others", "total_bill", "closing_bal",
    "latitude", "longitude", "households", "closing_rdg", "water_billed", "sewer_billed",
]
TEXT_LISTING = [
    "customer_name", "zone", "route", "category", "sub_category", "acc_status",
    "service", "meter_no", "mobile", "reading", "exempt_type", "exempt_reason",
    "disc_type", "rdg_date",
]


def normalise_listing(df: pd.DataFrame, period=None, filename=None):
    """Return (frame, info). info: stage_guess, report_total (water), how."""
    cols = set(df.columns)
    mapping = LISTING_PRE if "ACCOUNT NO" in cols else LISTING_POSTED
    out = pd.DataFrame(index=df.index)
    for src, dst in mapping.items():
        if src in df.columns:
            out[dst] = df[src]

    has_month = "MONTH" in cols or ("#" in cols and _is_dateish(df["#"]))
    out["period"], how = resolve_periods(df, period, None if has_month else filename)
    stage_guess = "POSTED" if (has_month or period is not None or month_from_filename(filename or "")) else "PRE"
    if "#" in df.columns and not _is_dateish(df["#"]):
        out["row_no"] = pd.to_numeric(df["#"], errors="coerce").round().astype("Int64")

    out["acc_no"] = clean_acc(out["acc_no"])
    for c in NUMERIC_LISTING:
        out[c] = to_num(out[c]) if c in out.columns else np.nan
    for c in TEXT_LISTING:
        out[c] = to_text(out[c]) if c in out.columns else None
    out["acc_status"] = upper_text(out["acc_status"])
    out["service"] = upper_text(out["service"])
    # Excel turns long phone numbers into '2.54722E+11' (digits lost): drop those
    out["mobile"] = out["mobile"].map(lambda v: None if isinstance(v, str) and "E+" in v.upper() else v)

    # totals row: no account number but money in it
    tot = out[out["acc_no"].isna() & out["water"].notna()]
    report_total = _total(tot["water"]) if len(tot) else None

    out = out[out["acc_no"].notna() & ~upper_text(out["acc_no"]).isin(["TOTAL", "TOTALS"])]
    out = out[out["period"].notna()]
    out = out.drop_duplicates(["period", "acc_no"], keep="last")
    return out, {"stage_guess": stage_guess, "report_total": report_total, "how": how}


def load_listing(df: pd.DataFrame, stage: str, upload_id: int, report_total=None):
    df = df.copy()
    df["stage"] = stage
    df["upload_id"] = upload_id
    periods = sorted(set(df["period"]))
    with db.connect() as conn:
        # v4.5: a file replaces only the uploaded rows of its months; months the system billed keep the system's rows
        conn.execute("DELETE FROM billing_listing WHERE stage=%s AND period = ANY(%s) AND origin='FILE'", (stage, periods))
        sys_rows = {(r[0], r[1]) for r in conn.execute(
            "SELECT period, acc_no FROM billing_listing WHERE stage=%s AND period = ANY(%s) AND origin='SYSTEM'", (stage, periods)).fetchall()}
        if sys_rows:
            keep = [(p, a) not in sys_rows for p, a in zip(df["period"], df["acc_no"])]
            df.attrs["skipped_system"] = len(df) - sum(keep)
            df = df[keep]
        db.copy_df(conn, "billing_listing", df)
        _register_zones(conn, df["zone"])
        if stage == "POSTED":
            _record_loads(conn, "listing", df, "water", upload_id, report_total)
    LAST_SKIPPED["listing"] = df.attrs.get("skipped_system", 0)
    refresh_account_dim()
    from .. import reviews          # re-apply reviewed volume corrections to the reloaded months
    for p in periods:
        reviews.apply_corrections(p)
    return len(df), periods


def refresh_account_dim():
    with db.connect() as conn:
        conn.execute("TRUNCATE account_dim")
        conn.execute("""
            WITH f AS (SELECT acc_no, min(period) fp, max(period) lp FROM billing_listing GROUP BY acc_no),
                 mob AS (SELECT DISTINCT ON (acc_no) acc_no, mobile FROM billing_listing
                         WHERE mobile IS NOT NULL ORDER BY acc_no, period DESC)
            INSERT INTO account_dim
            SELECT DISTINCT ON (l.acc_no) l.acc_no, l.customer_name, l.zone, l.route, l.category,
                   l.sub_category, l.service, l.acc_status, l.meter_no, coalesce(l.mobile, mob.mobile),
                   f.fp, f.lp
            FROM billing_listing l
            JOIN f USING (acc_no)
            LEFT JOIN mob USING (acc_no)
            ORDER BY l.acc_no, l.period DESC, (l.stage = 'POSTED') DESC
        """)


def _register_zones(conn, zones: pd.Series):
    for z in sorted({z for z in zones.dropna().unique()}):
        conn.execute(
            "INSERT INTO zone_map (zone, scheme, report_group) VALUES (%s,'UNMAPPED','UNMAPPED') "
            "ON CONFLICT (zone) DO NOTHING", (z,))


def _record_loads(conn, dataset, df, amount_col, upload_id, report_total):
    """One monthly_loads row per month in df. The report total applies to single-month files."""
    periods = sorted(set(df["period"]))
    for p in periods:
        part = df[df["period"] == p]
        amount = _total(part[amount_col]) or Decimal(0)
        rt = report_total if len(periods) == 1 else None
        if rt is None:
            status = "NO TOTAL"
        else:
            status = "OK" if abs(amount - rt) < Decimal("1") else "MISMATCH"
        notes = None
        if status == "MISMATCH":
            notes = f"Loaded {amount:,.2f} but the report's total row says {rt:,.2f}"
        conn.execute(
            """INSERT INTO monthly_loads (dataset, period, upload_id, rows_loaded, amount_total,
                                          report_total, status, notes, loaded_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())
               ON CONFLICT (dataset, period) DO UPDATE SET upload_id=EXCLUDED.upload_id,
                 rows_loaded=EXCLUDED.rows_loaded, amount_total=EXCLUDED.amount_total,
                 report_total=EXCLUDED.report_total, status=EXCLUDED.status, notes=EXCLUDED.notes,
                 loaded_at=now()""",
            (dataset, p, upload_id, len(part), amount, rt, status, notes))


# ------------------------------------------------------------------
# Sewer billing method register
# ------------------------------------------------------------------

def load_sewer_method(df: pd.DataFrame, upload_id: int | None, mode: str = "replace"):
    """Load the register. replace = the file becomes the whole register;
    merge = rows in the file are added or updated, other accounts are kept."""
    out = pd.DataFrame({
        "acc_no": clean_acc(df["ACCOUNT NO"]),
        "category": to_text(_col(df, "CATEGORY")),
        "acc_status": to_text(_col(df, "ACCOUNT STATUS")),
        "service": to_text(_col(df, "SERVICE")),
        "cur_rdg": to_num(_col(df, "CURRENT READING")),
        "prev_rdg": to_num(_col(df, "PREVIOUS READING")),
        "consumption": to_num(_col(df, "CONSUMPTION")),
        "billing_method": upper_text(to_text(df["BILLING METHOD"])),
        "houses": to_num(_col(df, "NUMBER OF HOUSES")),
        "reading": to_text(_col(df, "READING")),
        "volume": to_num(_col(df, "VOLUME")),
    })
    out = out[out["acc_no"].notna()].drop_duplicates("acc_no", keep="last")
    out["upload_id"] = upload_id
    out["updated_at"] = pd.Timestamp.now(tz="UTC")
    with db.connect() as conn:
        before = conn.execute("SELECT count(*) n FROM sewer_billing_method").fetchone()[0]
        if mode == "merge":
            conn.execute("DELETE FROM sewer_billing_method WHERE acc_no = ANY(%s)", (out["acc_no"].tolist(),))
        else:
            conn.execute("DELETE FROM sewer_billing_method")
        db.copy_df(conn, "sewer_billing_method", out)
        conn.execute(
            "INSERT INTO audit_log (action, dataset, after) VALUES (%s, 'sewer_method', %s)",
            (f"import ({mode})", json.dumps({"rows_in_file": len(out), "register_before": before,
                                             "upload_id": upload_id})))
    return len(out), []


# ------------------------------------------------------------------
# Sales / collections / adjustments
# ------------------------------------------------------------------

def normalise_sales(df: pd.DataFrame, period=None, filename=None):
    invo_date = to_date(_col(df, "INVO DATE"))
    out = pd.DataFrame({
        "invoice_code": to_text(_col(df, "INVO CODE")),
        "invo_date": as_date(invo_date),
        "acc_no": clean_acc(_col(df, "ACCOUNT NUMBER")),
        "old_acc": clean_acc(_col(df, "OLDACCOUNT")),
        "account_name": to_text(_col(df, "ACCOUNT NAME")),
        "status": to_text(_col(df, "STATUS")),
        "category": to_text(_col(df, "CATEGORY")),
        "username": to_text(_col(df, "USERNAME")),
        "amount": to_num(_col(df, "INVO AMOUNT")),
        "balance": to_num(_col(df, "INVO BALANCE")),
        "bill_type": to_text(_col(df, "BILL TYPE")),
        "scheme": to_text(_col(df, "SCHEME")),
        "zone": to_text(_col(df, "ZONE")),
        "service": to_text(_col(df, "SERVICE TYPE")),
        "route": to_text(_col(df, "ROUTE")),
    })
    out["period"], how = resolve_periods(df, period, filename, invo_date)
    totals = out[out["invoice_code"].isna() & out["amount"].notna()]
    report_total = _total(totals["amount"]) if len(totals) else None
    out = out[out["invoice_code"].notna() & out["period"].notna()]
    notes = []
    if period is not None:
        outside = sum(1 for d in out["invo_date"] if d and (d.year, d.month) != (period.year, period.month))
        if outside:
            notes.append(f"{outside:,} invoice(s) dated outside {period:%B %Y} (kept in this month, as in the report)")
    return out, {"report_total": report_total, "how": how, "notes": notes}


def normalise_collections(df: pd.DataFrame, period=None, filename=None):
    rdate = to_date(_col(df, "RCPT DATE"))
    names = to_text(_col(df, "ACCOUNT NAME"))
    amount = to_num(_col(df, "AMOUNT"))
    grand = names.map(lambda v: bool(v) and v.upper().startswith("GRAND"))
    report_total = _total(amount[grand]) if grand.any() else None
    out = pd.DataFrame({
        "rcpt_code": to_text(_col(df, "RCPT CODE")),
        "reference": to_text(_col(df, "REFERENCE")),
        "acc_no": clean_acc(_col(df, "ACCOUNT")),
        "account_name": names,
        "bill_type": to_text(_col(df, "BILL TYPE")),
        "amount": amount,
        "rcpt_date": as_date(rdate),
        "category": to_text(_col(df, "CATEGORY")),
        "connection_type": to_text(_col(df, "CONNECTION TYPE")),
        "service_type": to_text(_col(df, "SERVICE TYPE")),
    })
    # A receipt's month is its receipt date's month (as merge_collections.py does),
    # unless a month was chosen on screen or the file carries a Month column.
    if period is None and "MONTH" not in df.columns:
        out["period"], how = month_start(rdate), "receipt dates"
    else:
        out["period"], how = resolve_periods(df, period, filename, rdate)
    out = out[~grand & out["amount"].notna() & out["period"].notna() & out["rcpt_code"].notna()]
    notes = []
    if period is not None:
        outside = sum(1 for d in out["rcpt_date"] if d and (d.year, d.month) != (period.year, period.month))
        if outside:
            notes.append(f"{outside:,} receipt(s) dated outside {period:%B %Y}")
    return out, {"report_total": report_total, "how": how, "notes": notes}


def normalise_adjustments(df: pd.DataFrame, period=None, filename=None):
    # GRAND AMOUNT row: the first number after the label anywhere in the row
    report_total = None
    for cells in df.attrs.get("grand_rows", []):
        label = next(i for i, c in enumerate(cells) if "GRAND" in c.upper())
        for c in cells[label + 1:]:
            try:
                report_total = (report_total or Decimal(0)) + Decimal(c.replace(",", "").strip())
                break
            except Exception:  # noqa: BLE001
                continue
    second = "DATE (2ND)" if "DATE (2ND)" in df.columns else "DATE.1"
    out = pd.DataFrame({
        "old_acc": clean_acc(_col(df, "OLD ACC#")),
        "acc_no": clean_acc(_col(df, "ACC #")),
        "name": to_text(_col(df, "NAME")),
        "adj_date": as_date(to_date(_col(df, "DATE"), dayfirst=True)),
        "requested_by": to_text(_col(df, "REQUESTED")),
        "adj_type": upper_text(to_text(_col(df, "TYP"))),
        "amount": to_num(_col(df, "AMOUNT")),
        "approver_1": to_text(_col(df, "APPROVER 1")),
        "approver_2": to_text(_col(df, "APPROVER")),
        "approved_date": as_date(to_date(_col(df, second), dayfirst=True)),
        "particulars": to_text(_col(df, "PARTICULARS")),
        "scheme": to_text(_col(df, "SCHEME")),
        "zone": to_text(_col(df, "ZONE")),
        "route": to_text(_col(df, "ROUTE")),
        "category": to_text(_col(df, "CATEGORY")),
        "service": to_text(_col(df, "SERVICE TYPE")),
    })
    out["period"], how = resolve_periods(df, period, filename)
    out = out[out["acc_no"].notna() & out["amount"].notna() & out["period"].notna()]
    return out, {"report_total": report_total, "how": how, "notes": []}


NORMALISERS = {"sales": normalise_sales, "collections": normalise_collections,
               "adjustments": normalise_adjustments}
TABLES = {"sales": "sales", "collections": "collections", "adjustments": "adjustments"}


LAST_SKIPPED: dict = {}      # rows of the last load left out because the system already holds them (for the upload message)


def load_dataset(dataset: str, out: pd.DataFrame, upload_id: int, report_total=None):
    """Replace the months in `out` for this dataset, record reconciliation."""
    out = out.copy()
    out["upload_id"] = upload_id
    periods = sorted({p for p in out["period"] if p is not None})
    table = TABLES[dataset]
    with db.connect() as conn:
        # v4.5: only the uploaded (FILE) rows of these months are replaced; what the system recorded stays, and a file row
        # for the same receipt / invoice the system already holds is not loaded a second time
        own = "source IS NULL" if dataset == "adjustments" else "origin = 'FILE'"
        conn.execute(f"DELETE FROM {table} WHERE period = ANY(%s) AND {own}", (periods,))
        before = len(out)
        if dataset == "collections":
            refs = {(r[0], r[1]) for r in conn.execute(
                "SELECT reference, acc_no FROM cis_payments WHERE reference IS NOT NULL AND status='POSTED'").fetchall()}
            if refs:
                out = out[[(r, a) not in refs for r, a in zip(out["reference"], out["acc_no"])]]
        elif dataset == "sales":
            sysk = {(r[0], r[1]) for r in conn.execute(
                "SELECT invoice_code, bill_type FROM sales WHERE origin='SYSTEM' AND period = ANY(%s)", (periods,)).fetchall()}
            if sysk:
                out = out[[(c, b) not in sysk for c, b in zip(out["invoice_code"], out["bill_type"])]]
        skipped = before - len(out)
        db.copy_df(conn, table, out)
        if dataset == "sales":
            _register_zones(conn, out["zone"])
        _record_loads(conn, dataset, out, "amount", upload_id, report_total)
    out.attrs["skipped_system"] = skipped
    LAST_SKIPPED[dataset] = skipped
    return len(out), periods


def month_has_data(dataset: str, period: date) -> int:
    table = "billing_listing" if dataset == "listing" else TABLES[dataset]
    extra = " AND stage='POSTED'" if dataset == "listing" else ""
    return db.fetch_one(f"SELECT count(*) n FROM {table} WHERE period=%s{extra}", (period,))["n"]
