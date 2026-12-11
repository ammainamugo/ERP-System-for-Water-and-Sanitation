"""Shared pieces of the stores ledger: settings, numbering, money, people, the valuation method in force on a date."""
from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa
from ..perf import periods

CENT = Decimal("0.01")
SOURCE = "inventory"                        # the posting engine's source for everything the stores ledger posts
METHODS = {"FIFO": "First in, first out", "WAC": "Weighted average cost"}
TARGETS = {"JOB": "Meter / connection job", "WORK": "Repair or work order", "PROJECT": "Capital project", "ASSET": "Asset maintenance",
           "DEPT": "Department (general use)"}
DEFAULTS = {
    "method": "FIFO",                       # the method before any change of policy (admin settings; changed later only at a year start)
    "inventory_account": "P-1450",
    "takeon_account": "P-3595",             # the other side of stock taken on (opening balances, receipts without an order)
    "job_account": "P-6610",                # issues to meter and connection jobs
    "work_account": "P-6620",               # issues to repairs and asset maintenance
    "dept_account": "P-6630",               # general issues to a department
    "project_account": "P-1590",            # capital work in progress, by project: the fixed asset register capitalises it
    "variance_account": "P-6640",           # stock take gains and losses
    "surplus_account": "P-3520",            # accumulated surplus: the revaluation when the method changes (IPSAS 3, retrospective)
    "default_store": "MAIN",                # the store the connection requisitions issue from
    "committee_min": 3,                     # inspection and acceptance committee (PPADA s.48: at least three)
    "stock_vote": "",                       # the budget line store purchases are charged to (reorder requisitions)
    "count_tolerance_pct": 0,               # a line within this of the system quantity is not a variance worth a note
}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def q(x) -> Decimal:
    """A quantity (up to 3 decimals: metres of pipe, litres)."""
    return Decimal(str(x or 0)).quantize(Decimal("0.001"), ROUND_HALF_UP)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def today() -> date:
    return date.today()


def as_date(v, default: date | None = None) -> date | None:
    if v in (None, ""):
        return default
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM inv_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def setting(k: str):
    return settings()[k]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k == "method":
            v = str(v).upper()
            if v not in METHODS:
                raise HTTPException(400, "The method is FIFO or WAC")
            if v != setting("method") and db.fetch_one("SELECT 1 FROM inv_moves LIMIT 1"):
                raise HTTPException(409, "Stock has already moved under the current method: change it from the start of a financial year "
                                         "(Valuation → change the method), with a revaluation journal and a policy note")
        elif k.endswith("_account"):
            if coa.account(str(v))["kind"] != "POSTING":
                raise HTTPException(400, f"{v} is not a posting account")
        elif k == "default_store":
            store(str(v))
        elif k == "stock_vote":
            v = str(v or "").strip()
        else:
            v = float(v)
            if k == "committee_min" and not 1 <= v <= 9:
                raise HTTPException(400, "The committee has between 1 and 9 members")
        db.execute("""INSERT INTO inv_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None, on: date | None = None) -> str:
    sql = "SELECT nextval('inv_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{(on or date.today()).year}-{n:05d}"


def method_for(on: date) -> str:
    """The valuation method in force on a date: the latest approved change of policy from a year start on or before it."""
    r = db.fetch_one("SELECT method FROM inv_policy WHERE status='APPROVED' AND fy <= %s ORDER BY fy DESC LIMIT 1", (periods.fy_of(on),))
    return r["method"] if r else setting("method")


def store(code: str) -> dict:
    s = db.fetch_one("SELECT * FROM inv_stores WHERE code=%s", ((code or "").strip().upper(),))
    if not s:
        raise HTTPException(404, f"No store {code}")
    return s


def item(code: str) -> dict:
    m = db.fetch_one("SELECT * FROM cis_materials WHERE code=%s", ((code or "").strip().upper(),))
    if not m:
        raise HTTPException(404, f"No item {code} in the catalogue")
    return m


def fy_label(fy: int) -> str:
    return periods.fy_label(fy)
