"""Shared pieces of the fleet: settings, numbering, people, money, the vehicle dimension."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa

SOURCE = "fleet"
CENT = Decimal("0.01")
KINDS = {"VEHICLE": "Car / saloon", "PICKUP": "Pick-up", "MOTORBIKE": "Motorbike", "EXHAUSTER": "Exhauster", "BOWSER": "Water bowser",
         "TRUCK": "Truck", "PLANT": "Plant (excavator, backhoe …)", "GENERATOR": "Generator"}
DOCS = {"INSURANCE": "Insurance", "INSPECTION": "NTSA inspection", "ROAD_LICENCE": "Road service licence", "SPEED_GOVERNOR": "Speed governor certificate",
        "TRACKER": "Tracker subscription", "OTHER": "Other"}
TARGETS = {"JOB": "Meter / connection job", "WORK": "Repair or work order", "PROJECT": "Capital project", "DEPT": "Department (general running)",
           "EXHAUSTER": "Exhauster trip (customer account)"}
DEFAULTS = {
    "vehicle_dimension": "dim6",            # the GL dimension that carries the vehicle's registration
    "fuel_account": "P-6710",
    "repairs_account": "P-6720",            # supplier invoices for repairs and service post here with the vehicle (payables)
    "insurance_account": "P-6730",
    "card_account": "P-2140",               # fuel cards: what the oil company will invoice
    "pesapal_account": "P-1135",            # Pesapal Drive: the prepaid fuel wallet
    "manual_account": "P-2140",             # fuel bought otherwise, entered by hand
    "job_account": "P-6750",
    "dept_account": "P-6760",
    "exhauster_account": "P-6770",
    "project_account": "P-1590",            # capital work in progress, by project
    "recovered_account": "P-6790",          # the other side of the allocation, by vehicle
    "no_trip_hours": 24,                    # a fuel purchase with no trip this close is flagged
    "over_consumption_pct": 10,             # litres bought above expected by more than this raise an alert
    "tank_tolerance_pct": 10,               # litres bought above the tank sensor's rise by more than this
    "service_warning_km": 500,              # "due soon" this far ahead
    "expiry_warning_days": 30,              # documents and licences
}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def now() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    return date.today()


def as_date(v, default=None):
    if v in (None, ""):
        return default
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def as_dt(v, default=None) -> datetime | None:
    if v in (None, ""):
        return default
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    if len(s) == 10:
        s += "T00:00:00"
    t = datetime.fromisoformat(s.replace(" ", "T"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM fleet_settings")}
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
        elif k == "vehicle_dimension":
            if v not in ("dim6", "dim7"):
                raise HTTPException(400, "The vehicle goes on dimension 6 or 7")
        else:
            v = float(v)
        db.execute("""INSERT INTO fleet_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None) -> str:
    sql = "SELECT nextval('fleet_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{date.today().year}-{n:05d}"


def vdim() -> str:
    return setting("vehicle_dimension")


def vehicle(ref) -> dict:
    s = str(ref).strip()
    v = db.fetch_one("SELECT * FROM fleet_vehicles WHERE " + ("id=%s" if s.isdigit() else "upper(replace(reg_no,' ',''))=upper(replace(%s,' ',''))"),
                     (int(s) if s.isdigit() else s,))
    if not v:
        raise HTTPException(404, f"No vehicle {s}")
    return v
