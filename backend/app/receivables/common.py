"""Shared pieces of receivables: settings, numbering, money, people."""
from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa

CENT = Decimal("0.01")
DEFAULTS = {
    "debtors_account": "P-1220",
    "staff_account": "P-1230",
    "output_vat_account": "P-2230",
    "payroll_account": "P-2240",          # net salaries payable: payroll deductions recover staff debts through it
    "interest_account": "P-4920",
    "loan_interest_account": "P-4930",
    "imprest_account": "P-1250",
    "max_months": 24,                     # the longest a staff advance or loan may run
    "max_deduction_pct": 66.67,           # of basic pay a payroll may take altogether (Employment Act s.19(3): two thirds) — payroll applies it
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
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM ar_settings")}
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
        db.execute("""INSERT INTO ar_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None) -> str:
    sql = "SELECT nextval('ar_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{date.today().year}-{n:05d}"


def month1(x) -> date:
    x = x if isinstance(x, date) else date.fromisoformat(str(x)[:10])
    return x.replace(day=1)


def add_months(m: date, k: int) -> date:
    y, mo = divmod(m.month - 1 + k, 12)
    return date(m.year + y, mo + 1, 1)
