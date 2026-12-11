"""Settings, audit trail and small helpers shared by the CIS modules."""
import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException

from .. import db

DEFAULT_RULES = {
    "window": 6,                 # moving average of the last N actual readings (from account creation on)
    "min_history": 3,            # fewer actual readings than this: compare with the category norm instead
    "estimate_months": 3,        # billing on average = mean of the last N actual readings (WASREB example: 3)
    "estimate_max_age_months": 12,  # ... counting only actual readings from the last N months
    "high_factor": 2.0,          # HIGH: consumption above expected x factor ...
    "low_factor": 0.4,           # LOW: consumption below expected x factor ...
    "abs_tolerance_m3": 5,       # ... and more than this many m3 away (keeps small users from being flagged)
    "very_high_factor": 3.0,     # VERY HIGH: above expected x factor
    "z_score": 3.0,              # STATISTICAL: more than N standard deviations from the mean (6+ readings)
    "zero_min_avg": 3,           # ZERO: no consumption on an active account that averages at least this
    "stuck_months": 3,           # STUCK: the same reading this many months running
    "estimate_streak": 3,        # ESTIMATED STREAK: this many estimated bills running -> needs an actual reading
    "new_account_factor": 3.0,   # NEW ACCOUNT: above the category median x factor
    "large_customer_m3": 100,    # priority customers (WASREB NRW guidelines: >= 100 m3/month)
    "service_codes": ["METER_COVERED", "METER_NOT_VISIBLE", "MISTY", "FADED_DIGITS", "STUCK", "BROKEN", "LEAKING",
                      "REVERSING", "NO_METER", "BURIED"],
    # v4.12 exception policy (see readings.exception_policy): reasons a meter could not be read that repeat month after month.
    # Month 1 of a run: flagged + a CRM field-investigation ticket to the route's plumber; months 2-3: billed on average, silent;
    # month `repeat_escalate_month`: flagged + a field-verification ticket (disconnection from the main if unresolved);
    # later months: silent while that ticket is open (a new one is raised if it was closed unresolved).
    "repeat_codes": ["GATE_LOCKED", "METER_COVERED", "METER_BOX_LOCKED", "NOT_SEEN", "METER_NOT_VISIBLE", "NO_WATER",
                     "ACCESS_DENIED", "NOT_IN_USE", "BURIED"],
    "repeat_escalate_month": 4,
    "repeat_first_review": True,  # month 1 also waits for an L1 approval (False: ticket only, billed on average)
    "repeat_tickets": True,      # raise the CRM tickets above (and for No Meter / use while cut off)
    "connected_status": "ON",    # only this status is flagged for zero / low use (CONP and others are not)
    "range_check": True,         # HIGH / LOW also need the month to fall outside the account's own 12-month min-max
    "range_months": 12,
    "check_meter_tolerance_pct": 10,
}

READER_EXCEPTIONS = {
    "GATE_LOCKED": "Gate locked", "ACCESS_DENIED": "Access denied", "METER_BOX_LOCKED": "Meter box locked",
    "METER_COVERED": "Meter covered / buried", "METER_NOT_VISIBLE": "Meter not visible", "MISTY": "Misty meter glass",
    "FADED_DIGITS": "Faded digits", "STUCK": "Meter stuck / not registering", "BROKEN": "Meter broken",
    "LEAKING": "Leak at meter", "REVERSING": "Meter reversing", "NO_METER": "No meter on site",
    "NOT_IN_USE": "Premises vacant / not in use", "DISCONNECTED": "Supply disconnected", "OTHER": "Other",
    "CUSTOMER_REFUSED": "Customer refused", "UNSAFE": "Dog / unsafe", "TAMPERED": "Meter tampered", "DEMOLISHED": "Premises demolished",
    "BURIED": "Meter buried", "NOT_SEEN": "Meter not seen / site not found", "NO_WATER": "No water supply",
}

FLAG_TEXT = {
    "NEGATIVE": "Reading lower than the previous one",
    "ROLLOVER": "Meter went round (reading restarted from zero)",
    "VERY_HIGH": "Consumption far above the moving average",
    "HIGH": "Consumption above the expected range",
    "STAT_HIGH": "Consumption unusually high for this account (statistically)",
    "LOW": "Consumption below the expected range",
    "ZERO": "No consumption on an active account",
    "STUCK": "Same reading for several months (meter may be stuck)",
    "ESTIMATE_STREAK": "Billed on estimates for several months running",
    "NEW_HIGH": "New account: consumption far above its category's usual",
    "NO_READING": "Meter not read",
    "NO_PREVIOUS": "No previous reading on record",
    "CHECK_METER": "Check meter: recorded, not billed",
    "INACTIVE": "Account not active",
    "EXC_FIRST": "First month the meter could not be read for this reason (field investigation raised)",
    "EXC_PERSIST": "Meter not read for several months running (field verification / disconnection raised)",
    "NO_METER": "No meter on site (billed on average; disconnection / replacement raised)",
    "CUTOFF_USE": "Water used while the account is cut off",
    "DORMANT_USE": "Reading or consumption on an account with no active water connection",
}
SEVERITY = {"NEGATIVE": "error", "VERY_HIGH": "error", "HIGH": "warn", "STAT_HIGH": "warn", "LOW": "warn", "ZERO": "warn",
            "STUCK": "warn", "NEW_HIGH": "warn", "ROLLOVER": "warn", "ESTIMATE_STREAK": "info", "NO_READING": "warn",
            "NO_PREVIOUS": "info", "CHECK_METER": "info", "INACTIVE": "info",
            "EXC_FIRST": "warn", "EXC_PERSIST": "warn", "NO_METER": "warn", "CUTOFF_USE": "error", "DORMANT_USE": "error"}
RANK = {None: 0, "info": 1, "warn": 2, "error": 3}


def setting(key: str, default=None):
    r = db.fetch_one("SELECT value FROM cis_settings WHERE key=%s", (key,))
    if r is None:
        return default
    v = r["value"]
    return json.loads(v) if isinstance(v, str) else v


def rules() -> dict:
    return {**DEFAULT_RULES, **(setting("rules", {}) or {})}


def save_setting(key: str, value, by: str | None):
    old = setting(key)
    db.execute("INSERT INTO cis_settings (key, value, updated_by) VALUES (%s,%s,%s) ON CONFLICT (key) DO UPDATE "
               "SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()", (key, json.dumps(value), by))
    audit("settings", key, "UPDATE", {"before": old, "after": value}, by)


def _plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def plain(row):
    if row is None:
        return None
    if isinstance(row, list):
        return [plain(r) for r in row]
    return {k: (_plain(v) if not isinstance(v, list) else [_plain(x) for x in v]) for k, v in row.items()}


def audit(entity: str, ref, action: str, detail=None, by: str | None = None, conn=None):
    sql = "INSERT INTO cis_audit (entity, ref, action, detail, by_user) VALUES (%s,%s,%s,%s,%s)"
    args = (entity, str(ref), action, json.dumps(detail, default=_plain) if detail is not None else None, by)
    (conn.execute(sql, args) if conn else db.execute(sql, args))


def need_user(by: str | None) -> str:
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def trail(entity: str, ref: str):
    return plain(db.fetch_all("SELECT * FROM cis_audit WHERE entity=%s AND ref=%s ORDER BY at DESC", (entity, str(ref))))


def next_ref(conn, prefix: str) -> str:
    """Next reference of a document series (MRQ2026-00001 ...), kept in cis_settings and locked while issued."""
    from datetime import date as _d
    row = conn.execute("SELECT value FROM cis_settings WHERE key='counters' FOR UPDATE").fetchone()
    counters = (row[0] if row and isinstance(row[0], dict) else json.loads(row[0])) if row else {}
    year = _d.today().year
    key = f"{prefix}{year}"
    n = int(counters.get(key, 0)) + 1
    counters[key] = n
    if row:
        conn.execute("UPDATE cis_settings SET value=%s, updated_at=now() WHERE key='counters'", (json.dumps(counters),))
    else:
        conn.execute("INSERT INTO cis_settings (key, value) VALUES ('counters', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                     (json.dumps(counters),))
    return f"{prefix}{year}-{n:05d}"


def not_same(person: str | None, by: str, what: str, kind: str | None = None, ref=None):
    """Two-person rule: the approver must not be the person who asked (the approvals service's rule, v4.17)."""
    from ..approvals import service as approvals
    approvals.not_same(person, by, what, kind, ref)


# balance of every account: opening + invoices + adjustments - receipts (loaded collections and receipts taken here)
BALANCE_SQL = """
WITH a AS (SELECT acc_no, coalesce(opening_balance,0) ob, coalesce(opening_date, DATE '1900-01-01') od FROM cis_accounts {where}),
inv AS (SELECT acc_no, sum(s) s FROM (
          SELECT i.acc_no, i.amount s FROM cis_invoices i JOIN a USING (acc_no) WHERE i.status <> 'CANCELLED'
          UNION ALL                                   -- v4.5: invoices uploaded for months after the opening date
          SELECT f.acc_no, f.amount FROM sales f JOIN a USING (acc_no) WHERE f.origin = 'FILE' AND f.period >= date_trunc('month', a.od)
             AND f.invoice_code NOT IN (SELECT invoice_no FROM cis_invoices)) x GROUP BY 1),
adj AS (SELECT d.acc_no, sum(d.amount) s FROM adjustments d JOIN a USING (acc_no) WHERE d.period >= date_trunc('month', a.od) GROUP BY 1),
col AS (SELECT c.acc_no, sum(c.amount) s, max(c.rcpt_date) last FROM collections c JOIN a USING (acc_no) WHERE c.rcpt_date >= a.od AND c.origin = 'FILE'
          AND coalesce(c.rcpt_code, '') NOT IN (SELECT reference FROM cis_payments WHERE status='POSTED' AND reference IS NOT NULL)
          AND coalesce(c.reference, '') NOT IN (SELECT reference FROM cis_payments WHERE status='POSTED' AND reference IS NOT NULL)
          GROUP BY 1),
pay AS (SELECT p.acc_no, sum(p.amount) s, max(p.paid_at)::date last FROM cis_payments p JOIN a USING (acc_no) WHERE p.status='POSTED' GROUP BY 1)
SELECT a.acc_no, round(a.ob + coalesce(inv.s,0) + coalesce(adj.s,0) - coalesce(col.s,0) - coalesce(pay.s,0), 2) balance,
       greatest(col.last, pay.last) last_paid, coalesce(col.s,0) + coalesce(pay.s,0) paid
FROM a LEFT JOIN inv USING (acc_no) LEFT JOIN adj USING (acc_no) LEFT JOIN col USING (acc_no) LEFT JOIN pay USING (acc_no)
"""


def balances(acc_nos: list[str] | None = None) -> dict:
    where = "WHERE acc_no = ANY(%s)" if acc_nos is not None else ""
    rows = db.fetch_all(BALANCE_SQL.format(where=where), (acc_nos,) if acc_nos is not None else None)
    return {r["acc_no"]: r for r in rows}
