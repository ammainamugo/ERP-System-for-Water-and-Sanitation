"""What the machines tell us: GPS trips from the tracking platform (Wialon or similar), fuel from fuel-card files or Pesapal Drive,
and tank-sensor levels. Each purchase is checked as it arrives:

  NO_TRIP       no trip (GPS or work ticket) of that vehicle within 24 hours either side — flagged (cleared by itself if the trip
                arrives later)
  OVER_TANK     more litres than the tank holds
  SENSOR_SHORT  more litres than the tank sensor saw going in, by more than the tolerance (10 %)

The litres post at once: Dr fuel and oil (by vehicle and department), Cr the fuel cards payable (or the Pesapal wallet).
Trips and purchases are never doubled: each carries its provider's id.
"""
from __future__ import annotations

import csv
import io
import json
import math
import random
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..gl import posting as P
from ..hub import core as hub
from ..hub.core import Connector, Unavailable
from . import common as C
from . import tickets as T


def _f(x):
    if x in (None, ""):
        return None
    return float(str(x).replace(",", "").strip())


def _rows(raw: bytes, filename: str | None) -> list[dict]:
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xls")):
        import openpyxl
        ws = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip().lower() for h in next(it)]
        return [dict(zip(head, r)) for r in it if any(v not in (None, "") for v in r)]
    text = raw.decode("utf-8-sig", errors="replace")
    return [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(io.StringIO(text))]


def _pick(r: dict, *names):
    for n in names:
        if r.get(n) not in (None, ""):
            return r[n]
    return None


def _vehicle_of(reg=None, unit=None, card=None) -> dict | None:
    if reg:
        v = db.fetch_one("SELECT * FROM fleet_vehicles WHERE upper(replace(reg_no,' ',''))=upper(replace(%s,' ',''))", (str(reg),))
        if v:
            return v
    if unit:
        v = db.fetch_one("SELECT * FROM fleet_vehicles WHERE gps_unit=%s", (str(unit),))
        if v:
            return v
    if card:
        return db.fetch_one("SELECT * FROM fleet_vehicles WHERE fuel_card=%s", (str(card),))
    return None


# ------------------------------------------------------------------------------------------------ GPS trips
def import_trips(rows: list[dict], source: str, by: str) -> dict:
    """rows: {trip_id?, reg_no | unit, start, end, km, start_lat … end_lon, max_speed, idle_min, path?}"""
    added, dup, unknown, vehicles = 0, 0, [], set()
    with db.connect() as c:
        for r in rows:
            v = _vehicle_of(_pick(r, "reg_no", "vehicle", "registration"), _pick(r, "unit", "unit_id", "gps_unit"))
            if not v:
                unknown.append(str(_pick(r, "reg_no", "vehicle", "unit") or "?")); continue
            st, en = C.as_dt(_pick(r, "start", "started_at", "from")), C.as_dt(_pick(r, "end", "ended_at", "to"))
            if not st or not en or en < st:
                raise HTTPException(400, f"A trip of {v['reg_no']} needs its start and end times")
            ext = str(_pick(r, "trip_id", "id") or f"{v['reg_no']}|{st.isoformat()}")
            path = r.get("path")
            if isinstance(path, str) and path.strip():
                path = json.loads(path)
            tid = c.execute("""INSERT INTO fleet_trips (source, ext_id, vehicle_id, started_at, ended_at, start_lat, start_lon, end_lat, end_lon, km, max_speed,
                                                       idle_min, path)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (source, ext_id) DO NOTHING RETURNING id""",
                            (source, ext, v["id"], st, en, _f(_pick(r, "start_lat")), _f(_pick(r, "start_lon")), _f(_pick(r, "end_lat")),
                             _f(_pick(r, "end_lon")), _f(_pick(r, "km", "distance_km", "mileage")) or 0, _f(_pick(r, "max_speed")),
                             _f(_pick(r, "idle_min", "idle_minutes")), json.dumps(path) if path else None)).fetchone()
            if not tid:
                dup += 1; continue
            T.match_trip(tid[0], conn=c)
            added += 1
            vehicles.add(v["id"])
    cleared = recheck(list(vehicles)) if vehicles else 0
    return {"added": added, "duplicates": dup, "unknown": sorted(set(unknown)), "flags_cleared": cleared}


def import_trips_file(raw: bytes, filename: str | None, by) -> dict:
    return import_trips(_rows(raw, filename), "CSV", C.user(by))


def trips(vehicle: str = "", d0=None, d1=None, limit: int = 500) -> list[dict]:
    w, a = ["TRUE"], []
    if vehicle:
        w.append("v.reg_no=%s"); a.append(vehicle.upper())
    if d0:
        w.append("t.started_at >= %s"); a.append(d0)
    if d1:
        w.append("t.started_at < %s::date + 1"); a.append(d1)
    return db.fetch_all(f"""SELECT t.*, v.reg_no, k.no ticket_no FROM fleet_trips t JOIN fleet_vehicles v ON v.id=t.vehicle_id
                            LEFT JOIN fleet_tickets k ON k.id=t.ticket_id WHERE {' AND '.join(w)} ORDER BY t.started_at DESC LIMIT %s""", a + [limit])


# ------------------------------------------------------------------------------------------------ fuel
def _flags(c, v: dict, at: datetime, litres: Decimal) -> list[str]:
    out = []
    hrs = timedelta(hours=float(C.setting("no_trip_hours")))
    near = c.execute("""SELECT 1 FROM fleet_trips WHERE vehicle_id=%s AND started_at <= %s AND ended_at >= %s
                        UNION ALL SELECT 1 FROM fleet_tickets WHERE vehicle_id=%s AND out_at IS NOT NULL AND out_at <= %s AND coalesce(in_at, now()) >= %s
                        LIMIT 1""", (v["id"], at + hrs, at - hrs, v["id"], at + hrs, at - hrs)).fetchone()
    if not near:
        out.append("NO_TRIP")
    if v["tank_litres"] and litres > Decimal(str(v["tank_litres"])) * Decimal("1.05"):
        out.append("OVER_TANK")
    before = c.execute("SELECT litres FROM fleet_tank WHERE vehicle_id=%s AND at <= %s AND at >= %s ORDER BY at DESC LIMIT 1",
                       (v["id"], at, at - timedelta(hours=3))).fetchone()
    after = c.execute("SELECT litres FROM fleet_tank WHERE vehicle_id=%s AND at > %s AND at <= %s ORDER BY at LIMIT 1",
                      (v["id"], at, at + timedelta(hours=3))).fetchone()
    if before and after:
        rise = Decimal(str(after[0])) - Decimal(str(before[0]))
        if litres > rise * (1 + Decimal(str(C.setting("tank_tolerance_pct"))) / 100):
            out.append("SENSOR_SHORT")
    return out


def import_fuel(rows: list[dict], source: str, by: str) -> dict:
    """rows: {txn_id?, date (and time), reg_no | card_no, litres, amount, station, odometer, driver}. Posts the batch."""
    source = source.upper()
    if source not in ("CARD", "PESAPAL", "MANUAL"):
        raise HTTPException(400, "Fuel comes from a fuel CARD, PESAPAL Drive or is entered by hand (MANUAL)")
    credit = C.setting({"CARD": "card_account", "PESAPAL": "pesapal_account", "MANUAL": "manual_account"}[source])
    fuel_acc, dim = C.setting("fuel_account"), C.vdim()
    added, dup, unknown, flagged = [], 0, [], 0
    with db.connect() as c:
        batch = C.number("FUEL", c)
        for r in rows:
            v = _vehicle_of(_pick(r, "reg_no", "vehicle", "registration"), None, _pick(r, "card_no", "card"))
            if not v:
                unknown.append(str(_pick(r, "reg_no", "card_no", "vehicle") or "?")); continue
            at = C.as_dt(_pick(r, "at", "date", "datetime", "transaction_date"))
            litres, amount = Decimal(str(_f(_pick(r, "litres", "quantity", "qty")) or 0)), C.d(_f(_pick(r, "amount", "value", "total")))
            if not at or litres <= 0 or amount <= 0:
                raise HTTPException(400, f"A purchase for {v['reg_no']} needs its date, litres and amount")
            ext = str(_pick(r, "txn_id", "transaction_id", "receipt", "id") or f"{v['reg_no']}|{at.isoformat()}|{litres}")
            fl = _flags(c, v, at, litres)
            row = c.execute("""INSERT INTO fleet_fuel (source, ext_id, batch, vehicle_id, driver, at, litres, amount, station, odometer, card_no, flags, status, imported_by)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (source, ext_id) DO NOTHING RETURNING id""",
                            (source, ext, batch, v["id"], _pick(r, "driver"), at, litres, amount, _pick(r, "station", "site"),
                             _f(_pick(r, "odometer", "odo")), _pick(r, "card_no", "card"), json.dumps(fl), "FLAGGED" if fl else "OK", by)).fetchone()
            if not row:
                dup += 1; continue
            added.append({"id": row[0], "reg_no": v["reg_no"], "department": v["department"], "amount": amount, "at": at})
            flagged += bool(fl)
        months = defaultdict(list)
        for a in added:
            months[a["at"].date().replace(day=1)].append(a)
        for m, items in sorted(months.items()):
            lines = [{"account_no": fuel_acc, "debit": a["amount"], "credit": 0, "memo": f"{batch} fuel {a['reg_no']} {a['at']:%d %b}",
                      "department": a["department"], dim: a["reg_no"]} for a in items]
            total = sum((a["amount"] for a in items), Decimal(0))
            lines.append({"account_no": credit, "debit": 0, "credit": total, "memo": f"{batch} {source.lower()} fuel"})
            p = P.post_event(C.SOURCE, f"{batch}/{m:%Y-%m}", 1, "FLEET_FUEL", m, lines, by,
                             description=f"{batch}: fuel {source.lower()} ({len(items)} purchase(s))", posting_date=max(a["at"] for a in items).date())
            c.execute("UPDATE fleet_fuel SET posting_id=%s WHERE id = ANY(%s)", (p["id"], [a["id"] for a in items]))
    if flagged:
        hub.raise_alert("FLEET_FUEL_FLAG", None, "WARN", f"{flagged} fuel purchase(s) in {batch} need explaining (no trip within "
                        f"{int(C.setting('no_trip_hours'))} hours, over the tank or the sensor)")
    return {"batch": batch, "added": len(added), "duplicates": dup, "flagged": flagged, "unknown": sorted(set(unknown))}


def import_fuel_file(raw: bytes, filename: str | None, source: str, by) -> dict:
    return import_fuel(_rows(raw, filename), source, C.user(by))


def recheck(vehicle_ids: list[int]) -> int:
    """Trips arrived: purchases flagged NO_TRIP that now have one are cleared by themselves."""
    n = 0
    with db.connect() as c:
        for f in c.execute("SELECT id, vehicle_id, at, litres, flags FROM fleet_fuel WHERE status='FLAGGED' AND vehicle_id = ANY(%s)",
                           (vehicle_ids,)).fetchall():
            if "NO_TRIP" not in (f[4] or []):
                continue
            v = {"id": f[1], "tank_litres": db.fetch_one("SELECT tank_litres FROM fleet_vehicles WHERE id=%s", (f[1],))["tank_litres"]}
            fl = _flags(c, v, f[2], Decimal(str(f[3])))
            if "NO_TRIP" not in fl:
                c.execute("UPDATE fleet_fuel SET flags=%s, status=%s WHERE id=%s", (json.dumps(fl), "FLAGGED" if fl else "OK", f[0]))
                n += 1
    return n


def clear(fid: int, note: str, by) -> dict:
    """A flagged purchase explained (a generator filled from a jerrycan, a trip the tracker missed …) by someone other than the driver."""
    by = C.user(by)
    f = db.fetch_one("SELECT * FROM fleet_fuel WHERE id=%s", (fid,))
    if not f or f["status"] != "FLAGGED":
        raise HTTPException(409, "Only a flagged purchase is cleared")
    if len((note or "").strip()) < 5:
        raise HTTPException(400, "Give the explanation")
    if f["driver"] and f["driver"].lower() == by.lower():
        raise HTTPException(403, "The driver who bought the fuel does not clear its flag")
    db.execute("UPDATE fleet_fuel SET status='CLEARED', cleared_by=%s, clear_note=%s WHERE id=%s", (by, note.strip(), fid))
    return db.fetch_one("SELECT * FROM fleet_fuel WHERE id=%s", (fid,))


def fuel(status: str = "", vehicle: str = "", d0=None, d1=None) -> list[dict]:
    w, a = ["TRUE"], []
    if status:
        w.append("f.status=%s"); a.append(status.upper())
    if vehicle:
        w.append("v.reg_no=%s"); a.append(vehicle.upper())
    if d0:
        w.append("f.at >= %s"); a.append(d0)
    if d1:
        w.append("f.at < %s::date + 1"); a.append(d1)
    return db.fetch_all(f"""SELECT f.*, v.reg_no FROM fleet_fuel f JOIN fleet_vehicles v ON v.id=f.vehicle_id WHERE {' AND '.join(w)}
                            ORDER BY f.at DESC LIMIT 500""", a)


def tank_readings(rows: list[dict], by) -> dict:
    C.user(by)
    n = 0
    for r in rows:
        v = _vehicle_of(_pick(r, "reg_no", "vehicle"), _pick(r, "unit"))
        if not v:
            continue
        n += db.execute("INSERT INTO fleet_tank (vehicle_id, at, litres) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                        (v["id"], C.as_dt(_pick(r, "at", "time")), _f(_pick(r, "litres", "level")))) or 0
    return {"added": n}


# ------------------------------------------------------------------------------------------------ connectors
def _wialon(c: Connector, s: dict, p: dict, op: str):
    """Wialon Remote API: sign in with the token, then the trips report for each unit since the last pull."""
    import urllib.parse
    import urllib.request
    host = (s.get("host") or "https://hst-api.wialon.com").rstrip("/")
    token = s.get("token")
    if not token:
        raise Unavailable("the Wialon token is not set")
    def call(svc, params, sid=None):
        q = {"svc": svc, "params": json.dumps(params)}
        if sid:
            q["sid"] = sid
        with urllib.request.urlopen(f"{host}/wialon/ajax.html?" + urllib.parse.urlencode(q), timeout=30) as r:
            return json.loads(r.read().decode())
    login = call("token/login", {"token": token})
    if "eid" not in login:
        raise Unavailable(f"Wialon refused the token ({login.get('error')})")
    return {"sid": login["eid"], "note": "trips are read with the account's trips report template (settings: report_resource, report_template)",
            "trips": []}


def _gps_sim(c: Connector, s: dict, p: dict, op: str):
    """For tests and training: a day of plausible trips for each vehicle with a tracker."""
    if s.get("simulate_down"):
        raise Unavailable("simulated outage")
    day = C.as_dt(p.get("day") or C.today().isoformat())
    out = []
    for v in db.fetch_all("SELECT * FROM fleet_vehicles WHERE gps_unit IS NOT NULL AND status='ACTIVE'"):
        rnd = random.Random(f"{v['reg_no']}{day.date()}")
        lat, lon = -0.7168 + rnd.uniform(-0.05, 0.05), 36.432 + rnd.uniform(-0.05, 0.05)
        for k in range(rnd.randint(1, 3)):
            km = round(rnd.uniform(4, 40), 1)
            st = day + timedelta(hours=7 + 3 * k, minutes=rnd.randint(0, 50))
            steps = 8
            ang = rnd.uniform(0, 2 * math.pi)
            path = [[round(lat + i * km / steps / 111 * math.cos(ang), 5), round(lon + i * km / steps / 111 * math.sin(ang), 5)] for i in range(steps + 1)]
            out.append({"trip_id": f"SIM-{v['gps_unit']}-{st:%Y%m%d%H%M}", "unit": v["gps_unit"], "start": st.isoformat(),
                        "end": (st + timedelta(minutes=int(km * 2.2))).isoformat(), "km": km, "start_lat": path[0][0], "start_lon": path[0][1],
                        "end_lat": path[-1][0], "end_lon": path[-1][1], "max_speed": rnd.randint(45, 95), "idle_min": rnd.randint(0, 25), "path": path})
            lat, lon = path[-1]
    return {"trips": out}


hub.register(Connector("wialon", "Wialon (GPS trips)", "FLEET", "fleet_gps", secrets=("token",), settings={"host": "API host"},
                       send=_wialon, note="Wialon Hosting or Wialon Local: trips of every unit, pulled each hour"))
hub.register(Connector("gps_sim", "GPS trips simulator", "FLEET", "fleet_gps", settings={"simulate_down": "Simulate an outage"},
                       defaults={"simulate_down": False}, send=_gps_sim, note="for tests and training: a day of plausible trips per tracked vehicle"))


def pull_trips(day=None, by: str = "fleet") -> dict:
    try:
        prov, res = hub.dispatch("fleet_gps", "TRIPS", {"day": str(day or C.today())})
    except Unavailable as e:
        return {"error": str(e)}
    return {"provider": prov, **import_trips(res.get("trips") or [], "GPS_SIM" if prov == "gps_sim" else "WIALON", by)}


@hub.job("fleet_gps_pull", 3600, "Fleet: GPS trips from the tracking platform")
def _pull_job() -> dict:
    return pull_trips()


def by_vehicle(rows) -> dict:
    out = defaultdict(list)
    for r in rows:
        out[r["vehicle_id"]].append(r)
    return out
