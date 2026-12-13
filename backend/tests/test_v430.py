"""v4.30: fleet.

Roadmap acceptance tests: a fuel purchase with no trip within 24 hours is flagged; service is due at the right odometer; costs are
posted to the GL by vehicle and dimension. Also: the tank sensor and the tank size, a trip arriving later clears the flag, work tickets
under two people with a valid licence and the vehicle free, GPS trips matched to the ticket, cost per km with depreciation, the
monthly allocation and its reversal, the five worst fuel-efficiency vehicles with their trips, documents expiring, access."""
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.fleet import common as C, costs as K, register as R, telemetry as TM, tickets as T  # noqa: E402
from app.gl import coa, posting as P  # noqa: E402
from app.main import app  # noqa: E402

auth.seed()
D = Decimal


def _month():
    """A far-future month of its own (the shared test database keeps earlier runs)."""
    for _ in range(100):
        y, m = 2100 + secrets.randbelow(300), 1 + secrets.randbelow(12)
        if not db.fetch_one("SELECT 1 FROM fleet_alloc_runs WHERE period=%s", (datetime(y, m, 1).date(),)):
            return datetime(y, m, 1, tzinfo=timezone.utc)
    raise AssertionError("no free month")


def _vehicle(**kw) -> dict:
    reg = f"KT{secrets.token_hex(2).upper()} {secrets.choice('ABCDEFGH')}"
    return R.save_vehicle({"reg_no": reg, "kind": "PICKUP", "make": "Toyota", "model": "Hilux", "tank_litres": 80, "expected_l100": 12,
                           "department": "TECH", "odometer": 10000, **kw}, "transport")


def _driver(expiry_days=365, base=None) -> str:
    u = f"drv{secrets.token_hex(3)}"
    R.save_driver({"username": u, "full_name": f"Driver {u}", "licence_no": "DL" + secrets.token_hex(3), "licence_classes": "BCE",
                   "licence_expiry": str(((base or datetime.now()) + timedelta(days=expiry_days)).date())}, "transport")
    return u


def _trip(v, start: datetime, km: float, tid=None):
    return TM.import_trips([{"trip_id": tid or f"T-{secrets.token_hex(4)}", "reg_no": v["reg_no"], "start": start.isoformat(),
                             "end": (start + timedelta(minutes=40)).isoformat(), "km": km, "start_lat": -0.71, "start_lon": 36.43,
                             "end_lat": -0.73, "end_lon": 36.45, "path": [[-0.71, 36.43], [-0.72, 36.44], [-0.73, 36.45]]}], "CSV", "transport")


def _fuel(v, at: datetime, litres: float, amount: float, source="CARD"):
    out = TM.import_fuel([{"txn_id": f"F-{secrets.token_hex(4)}", "reg_no": v["reg_no"], "date": at.isoformat(), "litres": litres, "amount": amount,
                           "station": "Total Naivasha"}], source, "transport")
    return db.fetch_one("SELECT * FROM fleet_fuel WHERE batch=%s", (out["batch"],))


# ------------------------------------------------------------------------------------------------ acceptance: fuel without a trip
def test_a_fuel_purchase_with_no_trip_within_24_hours_is_flagged():
    m = _month()
    v = _vehicle()
    _trip(v, m + timedelta(days=2, hours=8), 30)
    ok = _fuel(v, m + timedelta(days=2, hours=20), 40, 7200)                # 12 hours after a trip
    assert ok["status"] == "OK" and ok["flags"] == []
    bad = _fuel(v, m + timedelta(days=6, hours=10), 45, 8100)               # four days after anything
    assert bad["status"] == "FLAGGED" and "NO_TRIP" in bad["flags"]
    # the trip arrives late from the tracker: the flag clears by itself
    out = _trip(v, m + timedelta(days=6, hours=14), 25)
    assert out["flags_cleared"] == 1 and db.fetch_one("SELECT status FROM fleet_fuel WHERE id=%s", (bad["id"],))["status"] == "OK"
    # more than the tank holds; less going in than the sensor saw
    big = _fuel(v, m + timedelta(days=6, hours=15), 120, 21000)
    assert "OVER_TANK" in big["flags"]
    at = m + timedelta(days=7, hours=9)
    _trip(v, at - timedelta(hours=2), 10)
    TM.tank_readings([{"reg_no": v["reg_no"], "at": (at - timedelta(minutes=10)).isoformat(), "litres": 20},
                      {"reg_no": v["reg_no"], "at": (at + timedelta(minutes=10)).isoformat(), "litres": 50}], "transport")
    short = _fuel(v, at, 45, 8100)                                          # 45 L paid, 30 L went in
    assert "SENSOR_SHORT" in short["flags"]
    with pytest.raises(HTTPException):
        TM.clear(short["id"], "x", "transport")                             # say why
    assert TM.clear(short["id"], "Sensor recalibrated on 3rd; dip-stick confirmed", "transport")["status"] == "CLEARED"
    # the same file again doubles nothing
    again = TM.import_fuel([{"txn_id": "DUP-" + v["reg_no"], "reg_no": v["reg_no"], "date": at.isoformat(), "litres": 5, "amount": 900}] * 2, "CARD", "transport")
    assert again["added"] == 1 and again["duplicates"] == 1


# ------------------------------------------------------------------------------------------------ acceptance: service at the right odometer
def test_service_is_due_at_the_right_odometer():
    v = _vehicle(odometer=10000)
    R.save_schedule(v["id"], {"name": "Minor service", "every_km": 5000, "last_km": 10000}, "transport")
    s = lambda: R.get(v["id"])["schedules"][0]  # noqa: E731
    assert s()["next_km"] == 15000 and s()["state"] == "OK"
    R.read_odometer(v["id"], 10000, "transport", at=datetime.now(timezone.utc) - timedelta(days=1))
    base = datetime.now(timezone.utc) - timedelta(hours=6)
    _trip(v, base, 4400)                                                    # 14,400: still 600 km to go
    assert s()["state"] == "OK" and s()["km_left"] == 600
    _trip(v, base + timedelta(hours=1), 200)                                # 14,600: within the 500 km warning
    assert s()["state"] == "SOON"
    _trip(v, base + timedelta(hours=2), 399)                                # 14,999
    assert s()["state"] == "SOON"
    _trip(v, base + timedelta(hours=3), 1)                                  # 15,000: due
    assert s()["state"] == "DUE" and any(x["vehicle_id"] == v["id"] for x in R.service_due())
    R.record_service(v["id"], {"schedule_id": s()["id"], "description": "Oil, oil filter, air filter", "odometer": 15020, "invoice_ref": "INV-77"}, "transport")
    assert s()["next_km"] == 20020 and s()["state"] == "OK" and R.odometer(v["id"]) == 15020
    with pytest.raises(HTTPException):
        R.read_odometer(v["id"], 9000, "transport")                         # an odometer does not go backwards
    # a date-based schedule as well
    R.save_schedule(v["id"], {"name": "Annual inspection service", "every_days": 365,
                              "last_date": str((datetime.now() - timedelta(days=366)).date())}, "transport")
    assert any(x["name"] == "Annual inspection service" and x["state"] == "DUE" for x in R.get(v["id"])["schedules"])


# ------------------------------------------------------------------------------------------------ acceptance: costs to the GL by vehicle and dimension
def test_costs_are_posted_to_the_gl_by_vehicle_and_dimension():
    m = _month()
    proj = f"PRJ-{secrets.token_hex(2).upper()}"
    coa.save_value("project", {"code": proj, "name": "Karagita extension"}, "pytest")
    v = _vehicle()
    reg = v["reg_no"]
    drv, old = _driver(base=m), _driver(expiry_days=-3, base=m)
    f = _fuel(v, m + timedelta(days=3, hours=9), 50, 9000)                  # flagged (no trip yet) but posted all the same
    lines = db.fetch_all("SELECT account_no, debit, credit, department, dim6 FROM gl_posting_lines WHERE posting_id=%s ORDER BY line", (f["posting_id"],))
    assert {(l["account_no"], l["dim6"], l["department"]) for l in lines if l["debit"]} == {("P-6710", reg, "TECH")}
    assert sum(l["credit"] for l in lines) == D("9000.00") and lines[-1]["account_no"] == "P-2140"
    # a trip asked for, approved by someone else with a driver whose licence is valid
    t = T.create({"purpose": "Lay pipes on the Karagita extension", "target_kind": "PROJECT", "target": proj, "destination": "Karagita",
                  "depart_at": (m + timedelta(days=3, hours=8)).isoformat()}, "eng_planner")
    with pytest.raises(HTTPException) as e:
        T.approve(t["id"], {"vehicle": reg, "driver": drv}, "eng_planner")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        T.approve(t["id"], {"vehicle": reg, "driver": old}, "transport")
    assert "licence" in e.value.detail
    t = T.approve(t["id"], {"vehicle": reg, "driver": drv}, "transport")
    assert t["status"] == "APPROVED"
    with pytest.raises(HTTPException):
        T.start(t["id"], {}, "someone_else")                                # only its driver starts it
    out = m + timedelta(days=3, hours=8)
    T.start(t["id"], {"odometer": 10000, "at": out.isoformat()}, drv)
    _trip(v, out + timedelta(minutes=5), 42.5)
    _trip(v, out + timedelta(hours=3), 37.5)
    t = T.finish(t["id"], {"odometer": 10080, "at": (out + timedelta(hours=6)).isoformat()}, drv)
    assert t["status"] == "CLOSED" and D(str(t["km"])) == 80 and D(str(t["gps_km"])) == 80 and len(t["trips"]) == 2
    assert db.fetch_one("SELECT status FROM fleet_fuel WHERE id=%s", (f["id"],))["status"] == "OK"      # the trip explains the fuel now
    # a repair invoice in payables carries the vehicle too (dimension 6) — here as its posting
    P.post_event("payables", f"TEST-{secrets.token_hex(3)}", 1, "AP_INVOICE", m.date(), [
        {"account_no": "P-6720", "debit": 7000, "credit": 0, "dim6": reg, "memo": "brake pads"},
        {"account_no": "P-2110", "debit": 0, "credit": 7000, "memo": "garage"}], "ap_clerk", posting_date=(m + timedelta(days=10)).date())
    rate = next(r for r in K.cost_per_km(m.date()) if r["reg_no"] == reg)
    assert rate["fuel"] == D("9000.00") and rate["repairs"] == D("7000.00") and rate["km"] == 80 and rate["rate"] == D("200.0000")
    run = K.prepare(m.date(), "transport")
    mine = [l for l in run["lines"] if l["reg_no"] == reg]
    assert mine == [{"ticket": t["no"], "reg_no": reg, "target_kind": "PROJECT", "target": proj, "department": None, "project": proj,
                     "km": 80.0, "rate": 200.0, "amount": 16000.0}]
    with pytest.raises(HTTPException):
        K.approve(run["id"], "transport")                                   # never the person who prepared it
    run = K.approve(run["id"], "fin_x")
    assert run["status"] == "POSTED"
    pl = db.fetch_all("SELECT account_no, debit, credit, project, dim6 FROM gl_posting_lines WHERE posting_id=%s AND dim6=%s", (run["posting_id"], reg))
    assert ("P-1590", D("16000.00"), D("0"), proj, reg) in [(l["account_no"], l["debit"], l["credit"], l["project"], l["dim6"]) for l in pl]
    mv = P.movements(["P-6710", "P-6720", "P-6790"], m.date(), K.month_range(m.date())[1], by_dim="dim6")
    assert mv[("P-6710", reg)] + mv[("P-6720", reg)] + mv[("P-6790", reg)] == 0                # the vehicle's month fully charged out
    with pytest.raises(HTTPException):
        K.prepare(m.date(), "transport")                                    # one allocation a month
    with pytest.raises(HTTPException):
        K.reverse(run["id"], "fin_x", "wrong rate")                         # not by the approver
    assert K.reverse(run["id"], "transport", "wrong rate")["status"] == "REVERSED"


def test_the_five_worst_fuel_efficiency_vehicles_with_their_trips():
    m = _month()
    vs = [_vehicle(expected_l100=10) for _ in range(6)]
    for i, v in enumerate(vs):
        _trip(v, m + timedelta(days=4, hours=7), 100)
        _fuel(v, m + timedelta(days=4, hours=12), 10 + i * 2, 1800 + i * 360)     # 10 … 20 litres per 100 km
    w = K.worst_trips(m.date())
    worst = [r["reg_no"] for r in w["worst"]]
    mine = [r for r in worst if r in {v["reg_no"] for v in vs}]
    assert mine[:5] == [v["reg_no"] for v in reversed(vs)][:5]
    top = next(r for r in w["rows"] if r["reg_no"] == vs[-1]["reg_no"])
    assert top["actual_l100"] == D("20.0") and top["over_pct"] == D("100.0") and top["over"]
    assert next(r for r in w["rows"] if r["reg_no"] == vs[0]["reg_no"])["over"] is False
    assert {t["reg_no"] for t in w["trips"]} >= set(mine[:5]) and w["trips"][0]["path"]
    K.consumption_alerts(m.date())
    assert db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='FLEET_OVER_CONSUMPTION' AND resolved_at IS NULL")


def test_documents_expiring_tickets_on_the_phone_and_access():
    v = _vehicle()
    R.add_document(v["id"], {"kind": "INSURANCE", "number": "POL-1", "provider": "APA", "expires_on": str((datetime.now() + timedelta(days=12)).date()),
                             "amount": 84000}, "transport")
    assert any(e["reg_no"] == v["reg_no"] and e["kind"] == "INSURANCE" and e["days"] == 12 for e in R.expiring())
    R.alerts_job()
    assert db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='FLEET_EXPIRY' AND resolved_at IS NULL")
    with pytest.raises(HTTPException):
        R.open_incident(v["id"], {"kind": "ACCIDENT", "description": "Rear-ended at the Kenol junction"}, "transport")   # the police OB first
    R.open_incident(v["id"], {"kind": "ACCIDENT", "description": "Rear-ended at the Kenol junction", "police_ob": "OB 12/08/2026", "off_road": True}, "transport")
    assert R.get(v["id"])["status"] == "IN_REPAIR"
    t = T.create({"purpose": "Survey for a new connection", "target_kind": "WORK", "target": "SURVEY-1"}, "eng_planner")
    drv = _driver()
    with pytest.raises(HTTPException):
        T.approve(t["id"], {"vehicle": v["reg_no"], "driver": drv}, "transport")     # in repair
    R.close_incident(R.incidents("OPEN")[0]["id"] if R.incidents("OPEN")[0]["vehicle_id"] == v["id"]
                     else next(i["id"] for i in R.incidents("OPEN") if i["vehicle_id"] == v["id"]), {"actual": 45000, "days_off_road": 4}, "transport")
    assert R.get(v["id"])["status"] == "ACTIVE"

    def mk(profile):
        name, pw = f"fl{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
        auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
        cl = TestClient(app)
        assert cl.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        return cl, name
    dc, dname = mk("Driver")
    R.save_driver({"username": dname, "full_name": dname, "licence_no": "DL9", "licence_expiry": str((datetime.now() + timedelta(days=300)).date())}, "transport")
    r = dc.post("/api/fleet/my/tickets", json={"purpose": "Deliver meters to Karagita", "target_kind": "WORK", "target": "DELIVERY-9"})
    assert r.status_code == 200, r.text
    assert dc.get("/api/fleet").status_code == 403
    T.approve(r.json()["id"], {"vehicle": v["reg_no"], "driver": dname}, "transport")
    assert dc.post(f"/api/fleet/my/tickets/{r.json()['id']}/start", json={"odometer": float(R.odometer(v["id"]))}).status_code == 200
    done = dc.post(f"/api/fleet/my/tickets/{r.json()['id']}/finish", json={"odometer": float(R.odometer(v["id"])) + 35})
    assert done.status_code == 200 and done.json()["km"] == 35
    to, _ = mk("Transport officer")
    assert to.get("/api/fleet").status_code == 200
    assert auth.classify("POST", "/api/fleet/tickets/1/approve") == ("fleet", "approve")
    assert auth.classify("POST", "/api/fleet/my/tickets/1/start") == ("requisitions", "add")
