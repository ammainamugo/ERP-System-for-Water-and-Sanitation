"""Shared pieces of people: settings, numbering, money, the calendar (Kenya's public holidays and working days)."""
from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa
from ..tax import common as TC

SOURCE = "people"
CENT = Decimal("0.01")
DEFAULTS = {
    "salary_account": "P-6110",            # gross pay, by department
    "employer_nssf_account": "P-6120",     # the employer's NSSF
    "employer_levies_account": "P-6130",   # the employer's housing levy and NITA
    "paye_account": "P-2260",
    "statutory_account": "P-2270",         # NSSF, SHIF, housing levy, NITA (what goes to the agencies)
    "third_party_account": "P-2280",       # SACCO, union, HELB
    "net_pay_account": "P-2240",           # net salaries payable (staff loans are recovered through it)
    "net_floor_fraction": 0.3333,          # Employment Act s.19(3): deductions may not exceed two thirds of wages
    "work_days_per_month": 22,             # unpaid leave and terminal dues: a day's pay is basic ÷ this
    "contract_warning_days": 60,
    "min_staffing_pct": 60,                # a department below this share at work (leave) is warned
    "iprs_required": False,                # refuse to hire when the ID could not be checked
    "leave_approver_note": "The head of department approves; HR sees every request",
}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def today() -> date:
    return date.today()


def now() -> datetime:
    return datetime.now(timezone.utc)


def as_date(v, default=None):
    if v in (None, ""):
        return default
    return v if isinstance(v, date) and not isinstance(v, datetime) else date.fromisoformat(str(v)[:10])


def month1(v) -> date:
    x = as_date(v, today())
    return x.replace(day=1)


def month_end(m: date) -> date:
    return m.replace(day=calendar.monthrange(m.year, m.month)[1])


def days_in(m: date) -> int:
    return calendar.monthrange(m.year, m.month)[1]


def label(m: date) -> str:
    return f"{m:%B %Y}"


def add_months(m: date, k: int) -> date:
    return TC.add_months(m, k)


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM hr_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def setting(k: str):
    return settings()[k]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k.endswith("_account"):
            if coa.account(str(v))["kind"] != "POSTING":
                raise HTTPException(400, f"{v} is not a posting account")
        elif isinstance(DEFAULTS[k], bool):
            v = bool(v)
        elif isinstance(DEFAULTS[k], (int, float)):
            v = float(v)
        db.execute("""INSERT INTO hr_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None) -> str:
    sql = "SELECT nextval('hr_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{date.today().year}-{n:05d}"


# ------------------------------------------------------------------------------------------------ the calendar
def holidays(y: int) -> dict[date, str]:
    """Kenya's public holidays (fixed and Easter, from the tax calendar) plus those gazetted each year (Idd ul-Fitr, special days)."""
    names = {(1, 1): "New Year's Day", (5, 1): "Labour Day", (6, 1): "Madaraka Day", (10, 10): "Mazingira Day", (10, 20): "Mashujaa Day",
             (12, 12): "Jamhuri Day", (12, 25): "Christmas Day", (12, 26): "Boxing Day"}
    e = TC._easter(y)
    out = {}
    for x in TC.holidays(y):
        n = names.get((x.month, x.day))
        if not n:
            n = "Good Friday" if x == e - timedelta(days=2) else "Easter Monday" if x == e + timedelta(days=1) else \
                (names.get(((x - timedelta(days=1)).month, (x - timedelta(days=1)).day), "Holiday") + " (observed)")
        out[x] = n
    for r in db.fetch_all("SELECT day, name FROM hr_holidays WHERE day BETWEEN %s AND %s", (date(y, 1, 1), date(y, 12, 31))):
        out[r["day"]] = r["name"]
    return out


def is_working_day(x: date, hol: dict | None = None) -> bool:
    return x.weekday() < 5 and x not in (hol if hol is not None else holidays(x.year))


def working_days(a: date, b: date) -> int:
    """Monday to Friday from a to b inclusive, public holidays never counted."""
    if b < a:
        return 0
    hols = {}
    for y in range(a.year, b.year + 1):
        hols.update(holidays(y))
    n, x = 0, a
    while x <= b:
        if x.weekday() < 5 and x not in hols:
            n += 1
        x += timedelta(days=1)
    return n


def save_holiday(body: dict, by) -> dict:
    by = user(by)
    day = as_date(body.get("day"))
    name = (body.get("name") or "").strip()
    if not day or not name:
        raise HTTPException(400, "Enter the day and the holiday's name (as gazetted)")
    db.execute("INSERT INTO hr_holidays (day, name, created_by) VALUES (%s,%s,%s) ON CONFLICT (day) DO UPDATE SET name=EXCLUDED.name", (day, name, by))
    return {"day": day, "name": name}
