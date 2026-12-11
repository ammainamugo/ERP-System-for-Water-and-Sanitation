"""Shared pieces of the tax module: settings, money, months, people, and Kenya's working days for due dates."""
from __future__ import annotations

import calendar
import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db

CENT = Decimal("0.01")
SOURCE = "tax"
DEFAULTS = {
    "pin": "",                               # our KRA PIN (blank: the eTIMS connector's)
    "output_vat_account": "P-2230",
    "input_vat_account": "P-1410",
    "whvat_received_account": "P-1420",
    "vat_payable_account": "P-2250",
    "notify": "",                            # who is reminded: emails or user names, comma separated (each obligation may add its own)
    "first_period": "",                      # the first month whose returns the system keeps (set when the module is first used)
}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM tax_settings")}
    out = {k: vals.get(k, v) for k, v in DEFAULTS.items()}
    if not out["pin"]:
        from ..etims import core as E
        out["pin"] = (E.settings().get("tin") or "").upper()
    return out


def setting(k: str):
    return settings()[k]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    from ..gl import coa
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k.endswith("_account") and coa.account(str(v))["kind"] != "POSTING":
            raise HTTPException(400, f"{v} is not a posting account")
        db.execute("""INSERT INTO tax_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def month1(x) -> date:
    x = x if isinstance(x, date) else date.fromisoformat(str(x)[:10])
    return x.replace(day=1)


def month_end(m: date) -> date:
    return m.replace(day=calendar.monthrange(m.year, m.month)[1])


def add_months(m: date, k: int) -> date:
    y, mo = divmod(m.month - 1 + k, 12)
    return date(m.year + y, mo + 1, 1)


def label(m: date) -> str:
    return f"{m:%B %Y}"


# ------------------------------------------------------------------------------------------------ working days
def _easter(y: int) -> date:
    """Western Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = y % 19, y // 100, y % 100
    d_, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d_ - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    mo = (h + l_ - 7 * m + 114) // 31
    return date(y, mo, (h + l_ - 7 * m + 114) % 31 + 1)


def holidays(y: int) -> set[date]:
    """Kenya's public holidays that fall on fixed dates or follow Easter (Public Holidays Act); a holiday on a Sunday is kept
    on the Monday. Idd ul-Fitr is gazetted each year and not included."""
    fixed = [(1, 1), (5, 1), (6, 1), (10, 10), (10, 20), (12, 12), (12, 25), (12, 26)]
    out = set()
    for mo, dd in fixed:
        x = date(y, mo, dd)
        out.add(x)
        if x.weekday() == 6:
            out.add(x + timedelta(days=1))
    e = _easter(y)
    out |= {e - timedelta(days=2), e + timedelta(days=1)}
    return out


def working_day_on_or_before(x: date) -> date:
    """KRA: when a due date falls on a weekend or public holiday, file and pay by the working day before."""
    while x.weekday() >= 5 or x in holidays(x.year):
        x -= timedelta(days=1)
    return x


def due_date(period: date, due_day: int) -> date:
    nxt = add_months(month1(period), 1)
    return working_day_on_or_before(nxt.replace(day=due_day))
