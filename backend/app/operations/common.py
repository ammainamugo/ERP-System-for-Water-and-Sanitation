"""Shared pieces of operations: settings, numbering, distances on the map."""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db

EAT = ZoneInfo("Africa/Nairobi")
CENT = Decimal("0.01")
WORKS_KINDS = {"TREATMENT": "Treatment works", "BOREHOLE": "Borehole", "SPRING": "Spring / intake", "BOOSTER": "Booster station", "STP": "Sewage treatment works / ponds"}
ASSET_KINDS = {"PIPE": "Water main", "VALVE": "Valve", "PUMP": "Pump", "HYDRANT": "Hydrant", "RESERVOIR": "Reservoir / tank", "BULK_METER": "Bulk meter",
               "MANHOLE": "Manhole", "SEWER_LINE": "Sewer line", "PUMP_STATION": "Sewage pump station", "POND": "Stabilisation pond", "OTHER": "Other"}
WO_KINDS = {"CORRECTIVE": "Corrective repair", "PREVENTIVE": "Preventive maintenance", "CAPITAL": "Capital work", "BURST": "Burst main",
            "BLOCKAGE": "Sewer blockage (jetting)", "OVERFLOW": "Sewer overflow"}
DEFAULTS = {
    "log_deadline_hour": 10,             # the day's plant log is due by 10:00
    "link_radius_m": 50,                 # a ticket this close to a manhole / main is linked to it
    "labour_rate": 600,                  # KES an hour, for the cost of a job (salaries are posted by payroll)
    "truck_m3": 10,                      # an exhauster load
    "distance_bands": [{"up_to_km": 10, "add": 0}, {"up_to_km": 20, "add": 0}, {"up_to_km": None, "add": 0}],
    "slot_hours": 3,                     # an exhauster booking holds the truck this long
    "reminder_months": 11,               # remind the owner this long after the tank was emptied
    "unauthorised_pct": 0.25,            # apparent losses: unauthorised use as a share of system input (IWA default)
    "meter_error_pct": 2.0,              # apparent losses: customer meter under-registration as a share of billed metered use
    "incident_contact": "Water quality laboratory",
}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def num(x) -> float | None:
    return None if x in (None, "") else float(x)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def now() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    return datetime.now(EAT).date()


def as_date(v, default=None):
    if v in (None, ""):
        return default
    return v if isinstance(v, date) and not isinstance(v, datetime) else date.fromisoformat(str(v)[:10])


def as_dt(v, default=None) -> datetime | None:
    if v in (None, ""):
        return default
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=EAT)
    s = str(v).strip().replace("Z", "+00:00")
    if len(s) == 10:
        s += "T00:00:00"
    t = datetime.fromisoformat(s.replace(" ", "T"))
    return t if t.tzinfo else t.replace(tzinfo=EAT)


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM ops_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def setting(k: str):
    return settings()[k]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k == "distance_bands":
            v = [{"up_to_km": num(b.get("up_to_km")), "add": float(b.get("add") or 0)} for b in v]
            if not v or v[-1]["up_to_km"] is not None:
                raise HTTPException(400, "The last distance band is open-ended (no upper limit)")
        elif k == "incident_contact":
            v = str(v)
        else:
            v = float(v)
        db.execute("""INSERT INTO ops_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None) -> str:
    sql = "SELECT nextval('ops_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{today().year}-{n:05d}"


# ------------------------------------------------------------------------------------------------ distances
def metres(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def to_line(lat, lon, pts: list) -> float:
    """Metres from a point to a polyline [[lat, lon], …] (flat approximation: fine at the scale of a town)."""
    lat, lon = float(lat), float(lon)
    kx = 111320.0 * math.cos(math.radians(lat))
    ky = 110540.0
    best = float("inf")
    P = [((float(b) - lon) * kx, (float(a) - lat) * ky) for a, b in pts]
    if len(P) == 1:
        return math.hypot(*P[0])
    for (x1, y1), (x2, y2) in zip(P, P[1:]):
        dx, dy = x2 - x1, y2 - y1
        L = dx * dx + dy * dy
        t = 0.0 if L == 0 else max(0.0, min(1.0, -(x1 * dx + y1 * dy) / L))
        best = min(best, math.hypot(x1 + t * dx, y1 + t * dy))
    return best


def line_length(pts: list) -> float:
    return sum(metres(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:])) if pts and len(pts) > 1 else 0.0
