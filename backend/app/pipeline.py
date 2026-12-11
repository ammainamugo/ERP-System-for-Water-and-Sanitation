"""Upload processing pipeline and inbox watcher.

Every file goes through: detect type -> normalise -> load (replacing the
periods it covers) -> automatic follow-up work:
  * PRE listing loaded         -> validation run for that period
  * sewer method / POSTED data -> re-validate the latest PRE period, so the
                                  analysis always reflects the newest inputs
"""
import hashlib
import json
import logging
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

from . import config, db
from .analysis import prebilling
from .ingest import loaders, readers

log = logging.getLogger("pipeline")
_executor = ThreadPoolExecutor(max_workers=1)   # one job at a time keeps loads consistent


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def register_upload(path: Path, filename: str, source="web", period=None, stage=None,
                    forced_type=None) -> int:
    row = db.fetch_one(
        "INSERT INTO uploads (filename, stored_path, sha256, source, period, stage, forced_type) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (filename, str(path), sha256(path), source, period, stage, forced_type),
    )
    return row["id"]


def submit(upload_id: int):
    _executor.submit(process_upload, upload_id)


def run_now(upload_id: int):
    """Process an upload in the job queue and wait for it (used by the Monthly data screen)."""
    return _executor.submit(process_upload, upload_id).result()


def _now():
    return datetime.now(timezone.utc)


def _set(upload_id, **fields):
    sets = ", ".join(f"{k}=%({k})s" for k in fields)
    db.execute(f"UPDATE uploads SET {sets} WHERE id=%(id)s", {**fields, "id": upload_id})


def default_pre_period() -> date:
    """Month after the latest posted listing (or the current month)."""
    r = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE stage='POSTED'")
    if r and r["p"]:
        p = r["p"]
        return date(p.year + (p.month == 12), p.month % 12 + 1, 1)
    t = date.today()
    return date(t.year, t.month, 1)


def latest_pre_period():
    r = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE stage='PRE'")
    return r["p"] if r else None


TYPE_LABELS = {"listing": "a billing listing", "sales": "a sales summary", "collections": "a collections report",
               "adjustments": "an adjustments report", "sewer_method": "a sewer billing method register"}


def process_upload(upload_id: int):
    up = db.fetch_one("SELECT * FROM uploads WHERE id=%s", (upload_id,))
    if not up:
        return
    _set(upload_id, status="processing", started_at=_now(), message=None, progress=5, phase="Reading the file")
    try:
        path = Path(up["stored_path"])
        df = readers.read_file(path)
        _set(upload_id, progress=30, phase=f"Checking {len(df):,} rows")
        ftype = loaders.detect(df.columns)
        forced = up.get("forced_type")
        if forced and forced != ftype:
            raise ValueError(f"This file looks like {TYPE_LABELS.get(ftype, ftype)}, "
                             f"not {TYPE_LABELS.get(forced, forced)}. Check the file or the report type chosen.")
        _set(upload_id, file_type=ftype, sheet=df.attrs.get("sheet"))
        follow_up, notes = [], []
        period = up["period"]
        monthly = bool(forced) and up["source"] == "monthly"   # uploaded from the Monthly data screen (a month chosen)

        if ftype == "listing":
            stage = "POSTED" if monthly else up["stage"]
            # a chosen month applies to monthly uploads and pre-billing listings only;
            # history / merged files carry their own months
            _set(upload_id, progress=40, phase="Preparing billing listing records")
            norm, info = loaders.normalise_listing(
                df, period=period if (monthly or stage == "PRE") else None, filename=up["filename"])
            stage = stage or info["stage_guess"]
            if stage == "PRE":
                # a pre-billing listing is one month: chosen, from the file name, or next month
                norm["period"] = period or loaders.month_from_filename(up["filename"]) or default_pre_period()
            norm = norm[norm["period"].notna()]
            if norm.empty:
                raise ValueError("No account rows found, or the month could not be worked out. "
                                 "Choose the billing month and upload again.")
            _set(upload_id, progress=60, phase=f"Saving {len(norm):,} records and refreshing account details")
            n, periods = loaders.load_listing(norm, stage, upload_id, info["report_total"])
            _set(upload_id, stage=stage, period=periods[-1] if stage == "PRE" else period)
            if stage == "PRE":
                follow_up += [(p, "pre-billing upload") for p in periods]
            else:
                lp = latest_pre_period()
                if lp and any(p < lp for p in periods):
                    follow_up.append((lp, "history updated"))
            notes.append(_recon_note("Water", info["report_total"], norm["water"]))
        elif ftype == "sewer_method":
            _set(upload_id, progress=60, phase="Saving the sewer billing method register")
            n, periods = loaders.load_sewer_method(df, upload_id)
            lp = latest_pre_period()
            if lp:
                follow_up.append((lp, "sewer billing method updated"))
        else:
            _set(upload_id, progress=40, phase="Preparing records")
            norm, info = loaders.NORMALISERS[ftype](df, period=period if monthly else None,
                                                    filename=up["filename"])
            if norm.empty:
                raise ValueError("No records found in the file.")
            _set(upload_id, progress=60, phase=f"Saving {len(norm):,} records")
            n, periods = loaders.load_dataset(ftype, norm, upload_id, info["report_total"])
            notes.append(_recon_note("Amount", info["report_total"], norm["amount"]))
            notes += info.get("notes", [])
            if ftype in ("sales", "collections", "adjustments") and monthly:
                db.execute("INSERT INTO audit_log (action, dataset, period, after) VALUES "
                           "('load_month', %s, %s, %s)",
                           (ftype, period, json.dumps({"upload_id": upload_id, "rows": n})))
        if ftype == "listing" and monthly:
            db.execute("INSERT INTO audit_log (action, dataset, period, after) VALUES "
                       "('load_month', 'listing', %s, %s)",
                       (period, json.dumps({"upload_id": upload_id, "rows": n})))

        # v4.5: everything the file feeds beyond its own table (reading history, collections cases ...)
        if ftype in ("listing", "sales", "collections", "adjustments"):
            sk = loaders.LAST_SKIPPED.pop(ftype, 0)
            if sk:
                notes.append(f"{sk:,} row(s) already recorded in the system were not loaded again")
            try:
                from .cis import ledger
                notes += ledger.after_load(ftype, upload_id, periods)
            except Exception as ex:  # noqa: BLE001
                log.error("after_load %s: %s", upload_id, ex)
                notes.append(f"loaded, but linking to the accounts failed: {ex}")
        # v4.16: billing, receipts and adjustments post to the ledger as soon as they are loaded
        if ftype in ("sales", "collections", "adjustments"):
            _set(upload_id, progress=90, phase="Posting to the ledger")
            from . import posting_sources
            notes += posting_sources.after_upload(ftype, periods, upload_id)
        msg = f"Loaded {n:,} rows"
        if periods:
            msg += f" covering {len(periods)} month(s)"
        msg += "".join(f"; {x}" for x in notes if x)
        if monthly and period:
            fm = loaders.month_from_filename(up["filename"])
            if fm and fm != period:
                msg += f"; NOTE: the file name suggests {fm:%B %Y} but it was loaded as {period:%B %Y}"
        for p, why in follow_up:
            _set(upload_id, progress=85, phase=f"Running pre-billing validation for {p:%b %Y}")
            run_id = prebilling.run_validation(p, trigger=why)
            msg += f"; validation run #{run_id} for {p:%b %Y}"
        _set(upload_id, status="done", rows_loaded=n, finished_at=_now(), message=msg, progress=100, phase=None,
             periods=_fmt_periods(periods))
    except Exception as e:  # noqa: BLE001
        log.error("upload %s failed: %s", upload_id, traceback.format_exc())
        _set(upload_id, status="failed", finished_at=_now(), message=str(e)[:1000], phase=None)
        raise


def _recon_note(label, report_total, values):
    if report_total is None:
        return None
    loaded = sum((float(v) for v in values if v is not None and v == v), 0.0)
    diff = loaded - float(report_total)
    if abs(diff) < 1:
        return f"{label} {loaded:,.2f} reconciles with the report total"
    return f"WARNING: {label} loaded {loaded:,.2f} but the report total is {float(report_total):,.2f}"


def _fmt_periods(periods):
    if not periods:
        return None
    if len(periods) == 1:
        return f"{periods[0]:%b %Y}"
    return f"{periods[0]:%b %Y} - {periods[-1]:%b %Y}"


# ------------------------------------------------------------------
# Inbox watcher: drop files into the inbox folder and they are processed
# automatically (e.g. a shared/synced folder the billing team saves into).
# ------------------------------------------------------------------

def _stable(p: Path) -> bool:
    s1 = p.stat().st_size
    time.sleep(2)
    return p.exists() and p.stat().st_size == s1 and s1 > 0


MONTHLY_FOLDERS = ("listing", "sales", "collections", "adjustments")


def _inbox_files():
    """(path, forced dataset) for files in the inbox and its report-type subfolders.

    inbox/<file>                 -> type detected from the headings (like the Upload page)
    inbox/sales/October_2026.csv -> loaded as that month's sales (month from the file name)
    """
    for p in sorted(config.INBOX_DIR.iterdir()):
        if p.is_file():
            yield p, None
    for ds in MONTHLY_FOLDERS:
        d = config.INBOX_DIR / ds
        d.mkdir(exist_ok=True)
        for p in sorted(d.iterdir()):
            if p.is_file():
                yield p, ds


def _scan_inbox():
    for p, ds in _inbox_files():
        if p.name.startswith((".", "~$")) or p.suffix.lower() not in (".csv", ".xlsx", ".xlsm", ".xls"):
            continue
        if not _stable(p):
            continue
        period = loaders.month_from_filename(p.name) if ds else None
        dest = config.UPLOAD_DIR / f"{int(time.time())}_{p.name}"
        shutil.move(str(p), dest)
        upload_id = register_upload(dest, p.name, source="inbox", period=period,
                                    stage="POSTED" if ds == "listing" else None, forced_type=ds)
        if ds and period is None:
            _set(upload_id, status="failed",
                 message="No month in the file name (expected e.g. October_2026.csv)")
            shutil.copy2(dest, config.INBOX_FAILED_DIR / p.name)
            continue
        try:
            process_upload(upload_id)
            shutil.copy2(dest, config.INBOX_DONE_DIR / p.name)
        except Exception:  # noqa: BLE001
            shutil.copy2(dest, config.INBOX_FAILED_DIR / p.name)


def start_background():
    # resume anything queued before a restart
    for r in db.fetch_all("SELECT id FROM uploads WHERE status='queued' ORDER BY id"):
        submit(r["id"])

    if config.INBOX_POLL_SECONDS <= 0:
        return

    def loop():
        while True:
            try:
                _executor.submit(_scan_inbox).result()
            except Exception:  # noqa: BLE001
                log.exception("inbox scan failed")
            time.sleep(config.INBOX_POLL_SECONDS)

    threading.Thread(target=loop, daemon=True, name="inbox-watcher").start()
