"""Shared pieces of the fixed asset register: settings, numbering, money, months, people."""
from __future__ import annotations

import calendar
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa

CENT = Decimal("0.01")
SOURCE = "fixedassets"                      # the posting engine's source for everything the register posts
DEFAULTS = {
    "cwip_account": "P-1590",               # capital work in progress (by project)
    "reserve_account": "P-3510",            # revaluation reserve
    "surplus_account": "P-3520",            # accumulated surplus: a disposed asset's reserve goes here
    "takeon_account": "P-3590",             # the other side of the opening register
    "impairment_account": "P-6520",         # impairment and revaluation losses (and their reversals)
    "gain_account": "P-4950",
    "loss_account": "P-6530",
    "gps_tolerance_m": 50,                  # a verification further than this from the recorded position is flagged
    "gps_fix_accuracy_m": 30,               # a first verification this accurate records the asset's position
}
CONDITIONS = ("GOOD", "FAIR", "POOR", "UNSERVICEABLE")
DISPOSALS = {"SALE": "Sold", "AUCTION": "Sold at auction", "TRADE_IN": "Traded in", "SCRAP": "Scrapped", "WRITE_OFF": "Written off (unserviceable)",
             "LOSS": "Lost or stolen", "DONATION": "Donated / transferred out"}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM fa_settings")}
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
        else:
            v = float(v)
        db.execute("""INSERT INTO fa_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, width: int = 5, yearly: bool = True, conn=None) -> str:
    sql = "SELECT nextval('fa_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{date.today().year}-{n:0{width}d}" if yearly else f"{prefix}-{n:0{width}d}"


def month1(x) -> date:
    x = x if isinstance(x, date) else date.fromisoformat(str(x)[:10])
    return x.replace(day=1)


def month_end(m: date) -> date:
    return m.replace(day=calendar.monthrange(m.year, m.month)[1])


def add_months(m: date, k: int) -> date:
    y, mo = divmod(m.month - 1 + k, 12)
    return date(m.year + y, mo + 1, 1)


def months_between(a: date, b: date) -> int:
    """Whole months from the month of a to the month of b (0 when the same month)."""
    return (b.year - a.year) * 12 + b.month - a.month


def as_date(v, default: date | None = None) -> date | None:
    if v in (None, ""):
        return default
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
