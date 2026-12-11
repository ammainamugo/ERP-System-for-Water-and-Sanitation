"""Shared pieces of payables: settings, numbering, money, people."""
from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa

CENT = Decimal("0.01")
DEFAULTS = {
    "payables_account": "P-2110",
    "grni_account": "P-2120",
    "wht_account": "P-2210",
    "whvat_account": "P-2220",
    "input_vat_account": "P-1410",
    "input_vat_recoverable": False,     # water and sewerage are exempt: input VAT is part of the cost
    "whvat_agent": True,                 # appointed withholding VAT agent
    "whvat_rate": 2,                     # % of the taxable value (Finance Act 2019: 2 %)
    "vat_rate": 16,
    "qty_tolerance_pct": 0,              # three-way match: invoiced over received
    "price_tolerance_pct": 2,            # three-way match: invoiced price over the order price
    "price_tolerance_abs": 100,
    "etims_required": True,              # an invoice is paid only with a valid eTIMS number (or an exemption on the supplier)
    "etims_total_tolerance": 1,
    "tcc_required": True,                # a payment run checks each supplier's PIN and TCC at KRA first
    "check_days": 30,                    # a check younger than this is reused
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
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM ap_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def setting(k: str):
    return settings()[k]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k.endswith("_account"):
            a = coa.account(str(v))
            if a["kind"] != "POSTING":
                raise HTTPException(400, f"{v} is not a posting account")
        elif isinstance(DEFAULTS[k], bool):
            v = bool(v)
        else:
            v = float(v)
            if v < 0:
                raise HTTPException(400, f"{k} cannot be negative")
        db.execute("""INSERT INTO ap_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None) -> str:
    sql = "SELECT nextval('ap_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{date.today().year}-{n:05d}"


def vat_of(net: Decimal, rate) -> Decimal:
    return d(net * Decimal(str(rate or 0)) / 100)
