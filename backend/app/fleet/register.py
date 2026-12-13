"""The vehicle and plant register: vehicles, drivers and licences, documents with expiry, service schedules by kilometre and
date, service records, accidents and repairs, and the odometer (the last reading a person took plus the GPS kilometres since)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa
from ..hub import core as hub
from . import common as C


# ------------------------------------------------------------------------------------------------ vehicles
def odometers(ids: list[int] | None = None) -> dict[int, Decimal]:
    """{vehicle id: odometer}: the last reading a person took, plus the GPS kilometres of trips started after it."""
    rows = db.fetch_all("""SELECT v.id, v.odo_reading + coalesce((SELECT sum(t.km) FROM fleet_trips t WHERE t.vehicle_id=v.id AND t.started_at > v.odo_read_at), 0) o
                           FROM fleet_vehicles v""" + (" WHERE v.id = ANY(%s)" if ids else ""), (ids,) if ids else ())
    return {r["id"]: Decimal(str(r["o"])) for r in rows}


def odometer(vid: int) -> Decimal:
    return odometers([vid]).get(vid, Decimal(0))


def read_odometer(vid: int, reading, by: str, at=None, conn=None) -> None:
    """A person read the odometer: it becomes the base (never lower than what the vehicle already shows)."""
    reading = Decimal(str(reading))
    cur = odometer(vid)
    if reading + 1 < cur:
        raise HTTPException(400, f"The odometer reads {cur:,.0f}: {reading:,.0f} is lower. Check the reading")
    sql, args = "UPDATE fleet_vehicles SET odo_reading=%s, odo_read_at=%s WHERE id=%s", (max(reading, cur), at or C.now(), vid)
    (conn.execute(sql, args) if conn is not None else db.execute(sql, args))


def save_vehicle(body: dict, by) -> dict:
    by = C.user(by)
    reg = " ".join(str(body.get("reg_no") or "").upper().split())
    if len(reg) < 4:
        raise HTTPException(400, "Enter the registration number (KCK 412M, KMFB 123A, or the plant number)")
    kind = (body.get("kind") or "VEHICLE").upper()
    if kind not in C.KINDS:
        raise HTTPException(400, f"Kind: {', '.join(C.KINDS)}")
    cur = db.fetch_one("SELECT * FROM fleet_vehicles WHERE reg_no=%s", (reg,))
    vals = {k: body.get(k, cur.get(k) if cur else None) for k in ("make", "model", "year", "tank_litres", "expected_l100", "asset_no", "department", "station",
                                                                   "driver", "gps_unit", "fuel_card", "note")}
    for k in ("tank_litres", "expected_l100", "year"):
        vals[k] = vals[k] if vals[k] not in ("", None) else None
    if vals["asset_no"]:
        from ..fixedassets import register as RG
        vals["asset_no"] = RG.get(vals["asset_no"])["asset_no"]
    fuel = (body.get("fuel_type") or (cur and cur["fuel_type"]) or "DIESEL").upper()
    meter = (body.get("meter") or (cur and cur["meter"]) or ("HOURS" if kind in ("PLANT", "GENERATOR") else "KM")).upper()
    status = (body.get("status") or (cur and cur["status"]) or "ACTIVE").upper()
    if status not in ("ACTIVE", "IN_REPAIR", "GROUNDED", "DISPOSED"):
        raise HTTPException(400, "Status: active, in repair, grounded or disposed")
    if cur:
        db.execute("""UPDATE fleet_vehicles SET kind=%s, make=%s, model=%s, year=%s, fuel_type=%s, tank_litres=%s, meter=%s, expected_l100=%s, asset_no=%s,
                      department=%s, station=%s, driver=%s, gps_unit=%s, fuel_card=%s, status=%s, note=%s WHERE id=%s""",
                   (kind, vals["make"], vals["model"], vals["year"], fuel, vals["tank_litres"], meter, vals["expected_l100"], vals["asset_no"],
                    vals["department"], vals["station"], vals["driver"], vals["gps_unit"], vals["fuel_card"], status, vals["note"], cur["id"]))
        vid = cur["id"]
    else:
        vid = db.fetch_one("""INSERT INTO fleet_vehicles (reg_no, kind, make, model, year, fuel_type, tank_litres, meter, expected_l100, asset_no, department,
                                  station, driver, gps_unit, fuel_card, status, note, odo_reading, created_by)
                              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                           (reg, kind, vals["make"], vals["model"], vals["year"], fuel, vals["tank_litres"], meter, vals["expected_l100"], vals["asset_no"],
                            vals["department"], vals["station"], vals["driver"], vals["gps_unit"], vals["fuel_card"], status, vals["note"],
                            Decimal(str(body.get("odometer") or 0)), by))["id"]
    coa.save_value(C.vdim(), {"code": reg, "name": f"{reg} {vals['make'] or ''} {vals['model'] or ''}".strip()}, by)   # the vehicle on ledger lines
    return get(vid)


def get(ref) -> dict:
    v = C.vehicle(ref)
    v["odometer"] = odometer(v["id"])
    v["documents"] = db.fetch_all("SELECT * FROM fleet_documents WHERE vehicle_id=%s ORDER BY expires_on DESC", (v["id"],))
    v["schedules"] = schedules(v["id"])
    v["services"] = db.fetch_all("SELECT * FROM fleet_services WHERE vehicle_id=%s ORDER BY done_on DESC LIMIT 50", (v["id"],))
    v["incidents"] = db.fetch_all("SELECT * FROM fleet_incidents WHERE vehicle_id=%s ORDER BY occurred_at DESC LIMIT 50", (v["id"],))
    return v


def vehicles(q: str = "", kind: str = "", status: str = "") -> list[dict]:
    w, a = ["TRUE"], []
    if q:
        w.append("(reg_no ILIKE %s OR make ILIKE %s OR model ILIKE %s OR driver ILIKE %s)"); a += [f"%{q}%"] * 4
    if kind:
        w.append("kind=%s"); a.append(kind.upper())
    if status:
        w.append("status=%s"); a.append(status.upper())
    rows = db.fetch_all(f"SELECT * FROM fleet_vehicles WHERE {' AND '.join(w)} ORDER BY reg_no", a)
    odo = odometers([r["id"] for r in rows]) if rows else {}
    due = {}
    for s in service_due():
        due.setdefault(s["vehicle_id"], []).append(s)
    exp = {}
    for e in expiring():
        if e.get("vehicle_id"):
            exp.setdefault(e["vehicle_id"], []).append(e)
    for r in rows:
        r["odometer"] = odo.get(r["id"], 0)
        r["service"] = due.get(r["id"], [])
        r["expiring"] = exp.get(r["id"], [])
    return rows


# ------------------------------------------------------------------------------------------------ drivers
def save_driver(body: dict, by) -> dict:
    by = C.user(by)
    u = str(body.get("username") or "").strip()
    if not u or not (body.get("full_name") or "").strip():
        raise HTTPException(400, "Enter the driver's user name and full name")
    db.execute("""INSERT INTO fleet_drivers (username, full_name, phone, licence_no, licence_classes, licence_expiry, active, updated_by)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (username) DO UPDATE SET full_name=EXCLUDED.full_name, phone=EXCLUDED.phone,
                  licence_no=EXCLUDED.licence_no, licence_classes=EXCLUDED.licence_classes, licence_expiry=EXCLUDED.licence_expiry, active=EXCLUDED.active,
                  updated_by=EXCLUDED.updated_by, updated_at=now()""",
               (u, body["full_name"].strip(), body.get("phone"), body.get("licence_no"), body.get("licence_classes"), C.as_date(body.get("licence_expiry")),
                bool(body.get("active", True)), by))
    return driver(u)


def driver(username: str) -> dict:
    r = db.fetch_one("SELECT * FROM fleet_drivers WHERE lower(username)=lower(%s)", (username,))
    if not r:
        raise HTTPException(404, f"{username} is not on the list of drivers")
    return r


def drivers() -> list[dict]:
    return db.fetch_all("SELECT * FROM fleet_drivers ORDER BY full_name")


def can_drive(username: str, on=None) -> dict:
    r = driver(username)
    on = on or C.today()
    if not r["active"]:
        raise HTTPException(409, f"{r['full_name']} is not an active driver")
    if not r["licence_expiry"] or r["licence_expiry"] < on:
        raise HTTPException(409, f"{r['full_name']}'s driving licence has expired ({r['licence_expiry'] or 'no date recorded'}): renew it first")
    return r


# ------------------------------------------------------------------------------------------------ documents and expiry
def add_document(vid: int, body: dict, by) -> dict:
    by = C.user(by)
    kind = (body.get("kind") or "").upper()
    if kind not in C.DOCS:
        raise HTTPException(400, f"Kind: {', '.join(C.DOCS)}")
    exp = C.as_date(body.get("expires_on"))
    if not exp:
        raise HTTPException(400, "Give the expiry date")
    db.execute("""INSERT INTO fleet_documents (vehicle_id, kind, number, provider, starts_on, expires_on, amount, created_by)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (C.vehicle(vid)["id"], kind, body.get("number"), body.get("provider"), C.as_date(body.get("starts_on")),
                                                       exp, body.get("amount") or None, by))
    return get(vid)


def expiring(days: int | None = None) -> list[dict]:
    """The latest document of each kind per vehicle, and drivers' licences, expiring within the warning days (or expired)."""
    days = int(days if days is not None else C.setting("expiry_warning_days"))
    until = C.today() + timedelta(days=days)
    rows = db.fetch_all("""SELECT * FROM (SELECT DISTINCT ON (d.vehicle_id, d.kind) d.vehicle_id, d.kind, d.number, d.provider, d.expires_on, v.reg_no
                                          FROM fleet_documents d JOIN fleet_vehicles v ON v.id=d.vehicle_id WHERE v.status <> 'DISPOSED'
                                          ORDER BY d.vehicle_id, d.kind, d.expires_on DESC) x WHERE expires_on <= %s ORDER BY expires_on""", (until,))
    for r in rows:
        r["what"] = C.DOCS[r["kind"]]
        r["days"] = (r["expires_on"] - C.today()).days
    for dr in db.fetch_all("SELECT * FROM fleet_drivers WHERE active AND (licence_expiry IS NULL OR licence_expiry <= %s)", (until,)):
        rows.append({"vehicle_id": None, "reg_no": None, "kind": "LICENCE", "what": f"Driving licence of {dr['full_name']}", "number": dr["licence_no"],
                     "expires_on": dr["licence_expiry"], "days": (dr["licence_expiry"] - C.today()).days if dr["licence_expiry"] else None})
    return rows


# ------------------------------------------------------------------------------------------------ service schedules
def save_schedule(vid: int, body: dict, by) -> dict:
    C.user(by)
    v = C.vehicle(vid)
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Name the service (minor service, major service, tyres …)")
    if not body.get("every_km") and not body.get("every_days"):
        raise HTTPException(400, "Give the interval: every so many km (or hours) and / or days")
    last_km = Decimal(str(body["last_km"])) if body.get("last_km") not in (None, "") else odometer(v["id"])
    if body.get("id"):
        db.execute("UPDATE fleet_schedules SET name=%s, every_km=%s, every_days=%s, last_km=%s, last_date=%s, active=%s WHERE id=%s AND vehicle_id=%s",
                   (body["name"].strip(), body.get("every_km") or None, body.get("every_days") or None, last_km,
                    C.as_date(body.get("last_date"), C.today()), bool(body.get("active", True)), int(body["id"]), v["id"]))
    else:
        db.execute("INSERT INTO fleet_schedules (vehicle_id, name, every_km, every_days, last_km, last_date) VALUES (%s,%s,%s,%s,%s,%s)",
                   (v["id"], body["name"].strip(), body.get("every_km") or None, body.get("every_days") or None, last_km,
                    C.as_date(body.get("last_date"), C.today())))
    return get(v["id"])


def schedules(vid: int) -> list[dict]:
    odo = odometer(vid)
    rows = db.fetch_all("SELECT * FROM fleet_schedules WHERE vehicle_id=%s AND active ORDER BY id", (vid,))
    for s in rows:
        s.update(_due(s, odo))
    return rows


def _due(s: dict, odo: Decimal) -> dict:
    warn = Decimal(str(C.setting("service_warning_km")))
    out = {"odometer": odo, "next_km": None, "next_date": None, "state": "OK"}
    if s["every_km"]:
        nk = Decimal(str(s["last_km"])) + Decimal(str(s["every_km"]))
        out["next_km"], out["km_left"] = nk, nk - odo
        if odo >= nk:
            out["state"] = "DUE"
        elif odo >= nk - warn:
            out["state"] = "SOON"
    if s["every_days"] and s["last_date"]:
        nd = s["last_date"] + timedelta(days=int(s["every_days"]))
        out["next_date"] = nd
        if C.today() >= nd:
            out["state"] = "DUE"
        elif out["state"] == "OK" and C.today() >= nd - timedelta(days=14):
            out["state"] = "SOON"
    return out


def service_due() -> list[dict]:
    odo = odometers()
    rows = db.fetch_all("""SELECT s.*, v.reg_no FROM fleet_schedules s JOIN fleet_vehicles v ON v.id=s.vehicle_id
                           WHERE s.active AND v.status <> 'DISPOSED' ORDER BY v.reg_no""")
    out = []
    for s in rows:
        s.update(_due(s, odo.get(s["vehicle_id"], Decimal(0))))
        if s["state"] != "OK":
            out.append(s)
    return out


def record_service(vid: int, body: dict, by) -> dict:
    """A service done: it resets its schedule at this odometer and date. Its cost is the supplier's invoice in payables (by vehicle)."""
    by = C.user(by)
    v = C.vehicle(vid)
    if not (body.get("description") or "").strip():
        raise HTTPException(400, "Say what was done")
    on = C.as_date(body.get("done_on"), C.today())
    odo = Decimal(str(body["odometer"])) if body.get("odometer") not in (None, "") else odometer(v["id"])
    sid = int(body["schedule_id"]) if body.get("schedule_id") else None
    with db.connect() as c:
        c.execute("""INSERT INTO fleet_services (vehicle_id, schedule_id, done_on, odometer, description, cost, supplier, invoice_ref, created_by)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (v["id"], sid, on, odo, body["description"].strip(), body.get("cost") or None,
                                                             body.get("supplier"), body.get("invoice_ref"), by))
        if sid:
            c.execute("UPDATE fleet_schedules SET last_km=%s, last_date=%s WHERE id=%s AND vehicle_id=%s", (odo, on, sid, v["id"]))
        if body.get("odometer") not in (None, ""):
            read_odometer(v["id"], odo, by, conn=c)
    return get(v["id"])


# ------------------------------------------------------------------------------------------------ accidents and repairs
def open_incident(vid: int, body: dict, by) -> dict:
    by = C.user(by)
    v = C.vehicle(vid)
    kind = (body.get("kind") or "").upper()
    if kind not in ("ACCIDENT", "BREAKDOWN", "REPAIR", "THEFT"):
        raise HTTPException(400, "An accident, breakdown, repair or theft")
    if len((body.get("description") or "").strip()) < 5:
        raise HTTPException(400, "Describe what happened")
    if kind in ("ACCIDENT", "THEFT") and not (body.get("police_ob") or "").strip():
        raise HTTPException(400, "An accident or theft is reported to the police: give the OB number")
    with db.connect() as c:
        no = C.number("INC", c)
        c.execute("""INSERT INTO fleet_incidents (no, vehicle_id, kind, occurred_at, driver, place, description, police_ob, third_party, estimate, insurer_claim, created_by)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, v["id"], kind, C.as_dt(body.get("occurred_at"), C.now()), body.get("driver"), body.get("place"), body["description"].strip(),
                   body.get("police_ob"), body.get("third_party"), body.get("estimate") or None, body.get("insurer_claim"), by))
        if body.get("off_road"):
            c.execute("UPDATE fleet_vehicles SET status='IN_REPAIR' WHERE id=%s", (v["id"],))
    return get(v["id"])


def close_incident(iid: int, body: dict, by) -> dict:
    by = C.user(by)
    r = db.fetch_one("SELECT * FROM fleet_incidents WHERE id=%s", (iid,))
    if not r or r["status"] != "OPEN":
        raise HTTPException(409, "Only an open incident is closed")
    with db.connect() as c:
        c.execute("""UPDATE fleet_incidents SET status='CLOSED', actual=%s, recovered=%s, days_off_road=%s, insurer_claim=coalesce(%s, insurer_claim),
                     closed_by=%s, closed_at=now() WHERE id=%s""",
                  (body.get("actual") or None, body.get("recovered") or None, body.get("days_off_road") or None, body.get("insurer_claim"), by, iid))
        c.execute("UPDATE fleet_vehicles SET status='ACTIVE' WHERE id=%s AND status='IN_REPAIR'", (r["vehicle_id"],))
    return get(r["vehicle_id"])


def incidents(status: str = "") -> list[dict]:
    return db.fetch_all("""SELECT i.*, v.reg_no FROM fleet_incidents i JOIN fleet_vehicles v ON v.id=i.vehicle_id"""
                        + (" WHERE i.status=%s" if status else "") + " ORDER BY i.occurred_at DESC LIMIT 300", (status.upper(),) if status else ())


# ------------------------------------------------------------------------------------------------ daily alerts
@hub.job("fleet_alerts", 6 * 3600, "Fleet: documents, licences and services due")
def alerts_job() -> dict:
    exp = [e for e in expiring() if e["days"] is None or e["days"] <= int(C.setting("expiry_warning_days"))]
    due = [s for s in service_due() if s["state"] == "DUE"]
    if exp:
        hub.raise_alert("FLEET_EXPIRY", None, "WARN", f"{len(exp)} vehicle document(s) or licence(s) expire within {int(C.setting('expiry_warning_days'))} days: "
                        + ", ".join(f"{e['reg_no'] or ''} {e['what']}".strip() for e in exp[:4]))
    else:
        hub.resolve_alert("FLEET_EXPIRY", None, "fleet")
    if due:
        hub.raise_alert("FLEET_SERVICE_DUE", None, "WARN", f"{len(due)} service(s) due: " + ", ".join(f"{s['reg_no']} {s['name']}" for s in due[:4]))
    else:
        hub.resolve_alert("FLEET_SERVICE_DUE", None, "fleet")
    return {"expiring": len(exp), "services_due": len(due)}
