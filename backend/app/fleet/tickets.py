"""Work tickets: a trip asked for (by anyone, on the phone too), approved by the transport officer with a vehicle and a driver
whose licence is valid, driven (the driver records the odometer out and in), and closed with its kilometres — by the odometer and
by the GPS trips matched to it. The ticket says what the trip is for, so its kilometres are charged there (costs.py)."""
from __future__ import annotations

from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from . import common as C
from . import register as R


def check_target(kind: str, target: str, department: str | None = None) -> tuple[str, dict]:
    kind = (kind or "").upper()
    if kind not in C.TARGETS:
        raise HTTPException(400, f"For: {', '.join(C.TARGETS)}")
    if kind == "EXHAUSTER":
        t = (target or "").strip().upper()
        if not t:
            raise HTTPException(400, "Give the customer's account number (or the exhauster invoice)")
        return t, {"department": department or None}
    from ..inventory import issues as INV                  # one rule for what a job, project or department is
    return INV.check_target(kind, target, department)


def create(body: dict, by) -> dict:
    by = C.user(by)
    if len((body.get("purpose") or "").strip()) < 5:
        raise HTTPException(400, "Say what the trip is for")
    kind = (body.get("target_kind") or "WORK").upper()
    target, dims = check_target(kind, body.get("target"), body.get("department"))
    dep = C.as_dt(body.get("depart_at"), C.now())
    with db.connect() as c:
        no = C.number("WT", c)
        tid = c.execute("""INSERT INTO fleet_tickets (no, requested_by, purpose, destination, target_kind, target, department, project, depart_at, return_by,
                                                     vehicle_id, driver)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, by, body["purpose"].strip()[:300], body.get("destination"), kind, target, dims.get("department"), dims.get("project"),
                         dep, C.as_dt(body.get("return_by")), C.vehicle(body["vehicle"])["id"] if body.get("vehicle") else None,
                         body.get("driver") or None)).fetchone()[0]
    return get(tid)


def get(tid) -> dict:
    s = str(tid)
    t = db.fetch_one("""SELECT t.*, v.reg_no, v.kind vehicle_kind FROM fleet_tickets t LEFT JOIN fleet_vehicles v ON v.id=t.vehicle_id WHERE """
                     + ("t.id=%s" if s.isdigit() else "t.no=%s"), (int(s) if s.isdigit() else s,))
    if not t:
        raise HTTPException(404, "No such work ticket")
    t["trips"] = db.fetch_all("SELECT id, started_at, ended_at, km, max_speed, idle_min, path FROM fleet_trips WHERE ticket_id=%s ORDER BY started_at", (t["id"],))
    return t


def listing(status: str = "", mine: str = "", vehicle: str = "", q: str = "") -> list[dict]:
    w, a = ["TRUE"], []
    if status:
        w.append("t.status = ANY(%s)"); a.append(status.upper().split(","))
    if mine:
        w.append("(lower(t.requested_by)=lower(%s) OR lower(t.driver)=lower(%s))"); a += [mine, mine]
    if vehicle:
        w.append("v.reg_no=%s"); a.append(vehicle.upper())
    if q:
        w.append("(t.no ILIKE %s OR t.purpose ILIKE %s OR t.target ILIKE %s)"); a += [f"%{q}%"] * 3
    return db.fetch_all(f"""SELECT t.*, v.reg_no FROM fleet_tickets t LEFT JOIN fleet_vehicles v ON v.id=t.vehicle_id
                            WHERE {' AND '.join(w)} ORDER BY t.depart_at DESC LIMIT 300""", a)


def approve(tid, body: dict, by) -> dict:
    """The transport officer approves with the vehicle and the driver (never the person who asked for the trip)."""
    by = C.user(by)
    t = get(tid)
    if t["status"] != "REQUESTED":
        raise HTTPException(409, f"The ticket is {t['status'].lower()}")
    v = C.vehicle(body.get("vehicle") or t["vehicle_id"] or "")
    drv = (body.get("driver") or t["driver"] or v["driver"] or "").strip()
    if not drv:
        raise HTTPException(400, "Choose the driver")
    if v["status"] != "ACTIVE":
        raise HTTPException(409, f"{v['reg_no']} is {v['status'].lower().replace('_', ' ')}")
    R.can_drive(drv, t["depart_at"].date())
    busy = db.fetch_one("SELECT no FROM fleet_tickets WHERE vehicle_id=%s AND status='OUT' AND id<>%s", (v["id"], t["id"]))
    if busy:
        raise HTTPException(409, f"{v['reg_no']} is out on {busy['no']}")

    def do():
        db.execute("UPDATE fleet_tickets SET status='APPROVED', vehicle_id=%s, driver=%s, approved_by=%s, approved_at=now() WHERE id=%s AND status='REQUESTED'",
                   (v["id"], drv, by, t["id"]))
        return get(t["id"])
    return S.gated("fleet_ticket", t["no"], by, do, body.get("note"), maker=t["requested_by"], what="asked for the trip")


def reject(tid, by, note: str) -> dict:
    by = C.user(by)
    t = get(tid)
    if t["status"] != "REQUESTED":
        raise HTTPException(409, f"The ticket is {t['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(t["requested_by"], by, "asked for the trip", "fleet_ticket", t["no"])
    db.execute("UPDATE fleet_tickets SET status='REJECTED', approved_by=%s, approved_at=now(), note=%s WHERE id=%s", (by, note.strip(), t["id"]))
    return get(t["id"])


def cancel(tid, by, reason: str) -> dict:
    by = C.user(by)
    t = get(tid)
    if t["status"] not in ("REQUESTED", "APPROVED"):
        raise HTTPException(409, f"The ticket is {t['status'].lower()}")
    db.execute("UPDATE fleet_tickets SET status='CANCELLED', note=%s WHERE id=%s", (f"cancelled by {by}: {reason or ''}"[:300], t["id"]))
    return get(t["id"])


def start(tid, body: dict, by) -> dict:
    """The driver leaves: the odometer out (checked against what the vehicle shows)."""
    by = C.user(by)
    t = get(tid)
    if t["status"] != "APPROVED":
        raise HTTPException(409, "Only an approved ticket starts")
    if not S.same_person(t["driver"], by) and not body.get("for_driver"):
        raise HTTPException(403, f"The trip is {t['driver']}'s to start")
    odo = Decimal(str(body.get("odometer") or R.odometer(t["vehicle_id"])))
    at = C.as_dt(body.get("at"), C.now())
    with db.connect() as c:
        R.read_odometer(t["vehicle_id"], odo, by, at, conn=c)
        c.execute("UPDATE fleet_tickets SET status='OUT', odo_out=%s, out_at=%s WHERE id=%s", (odo, at, t["id"]))
    return get(t["id"])


def finish(tid, body: dict, by) -> dict:
    """Back: the odometer in. The GPS trips of the vehicle between leaving and returning are matched to the ticket."""
    by = C.user(by)
    t = get(tid)
    if t["status"] != "OUT":
        raise HTTPException(409, "Only a ticket out on the road is closed")
    if not S.same_person(t["driver"], by) and not body.get("for_driver"):
        raise HTTPException(403, f"The trip is {t['driver']}'s to close")
    at = C.as_dt(body.get("at"), C.now())
    odo = Decimal(str(body.get("odometer"))) if body.get("odometer") not in (None, "") else None
    with db.connect() as c:
        c.execute("UPDATE fleet_trips SET ticket_id=%s WHERE vehicle_id=%s AND ticket_id IS NULL AND started_at >= %s AND started_at <= %s",
                  (t["id"], t["vehicle_id"], t["out_at"], at))
        gps = Decimal(str(c.execute("SELECT coalesce(sum(km), 0) FROM fleet_trips WHERE ticket_id=%s", (t["id"],)).fetchone()[0]))
        if odo is None:
            odo = Decimal(str(t["odo_out"])) + gps
        if odo < Decimal(str(t["odo_out"])):
            raise HTTPException(400, f"The odometer in ({odo:,.0f}) is below the odometer out ({Decimal(str(t['odo_out'])):,.0f})")
        km = odo - Decimal(str(t["odo_out"]))
        c.execute("UPDATE fleet_tickets SET status='CLOSED', odo_in=%s, in_at=%s, km=%s, gps_km=%s WHERE id=%s",
                  (odo, at, km, gps if gps else None, t["id"]))
    if body.get("odometer") not in (None, ""):
        R.read_odometer(t["vehicle_id"], odo, by, at)
    return get(t["id"])


def match_trip(trip_id: int, conn=None) -> None:
    """A trip imported after its ticket closed is matched to the ticket that was out at the time."""
    sql = """UPDATE fleet_trips tr SET ticket_id=t.id FROM fleet_tickets t
             WHERE tr.id=%s AND tr.ticket_id IS NULL AND t.vehicle_id=tr.vehicle_id AND t.out_at IS NOT NULL
               AND tr.started_at >= t.out_at AND tr.started_at <= coalesce(t.in_at, now())"""
    (conn.execute(sql, (trip_id,)) if conn is not None else db.execute(sql, (trip_id,)))
