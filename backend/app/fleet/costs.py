"""Cost per kilometre, fuel efficiency and the monthly allocation.

  Cost pool    of a vehicle for a month = what the ledger holds on the fleet cost accounts (fuel, repairs and service, insurance
               and licences) under the vehicle's dimension, plus the depreciation of its fixed asset.
  Kilometres   from the GPS trips (else the work tickets' odometer kilometres).
  Allocation   each closed work ticket of the month carries its kilometres × the vehicle's rate to what the trip was for — the
               meter job or repair, the project's work in progress, the department, the exhauster trip — Dr there, Cr fleet costs
               recovered (by vehicle). Prepared by the transport officer, approved by another person (finance), reversible.
  Efficiency   litres bought against kilometres driven, against the vehicle's expected consumption; more than 10 % over raises
               an alert; the five worst are on the overview with their trips on the map.
"""
from __future__ import annotations

import calendar
import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..gl import posting as P
from ..hub import core as hub
from . import common as C
from . import tickets as T


def month_range(m) -> tuple[date, date]:
    m = C.as_date(m, C.today()).replace(day=1)
    return m, m.replace(day=calendar.monthrange(m.year, m.month)[1])


def _km(d0: date, d1: date) -> dict[int, Decimal]:
    gps = {r["vehicle_id"]: Decimal(str(r["k"])) for r in db.fetch_all(
        "SELECT vehicle_id, sum(km) k FROM fleet_trips WHERE started_at >= %s AND started_at < %s::date + 1 GROUP BY 1", (d0, d1))}
    tk = {r["vehicle_id"]: Decimal(str(r["k"])) for r in db.fetch_all(
        "SELECT vehicle_id, sum(km) k FROM fleet_tickets WHERE status='CLOSED' AND in_at >= %s AND in_at < %s::date + 1 GROUP BY 1", (d0, d1))}
    return {vid: gps.get(vid) or tk.get(vid) or Decimal(0) for vid in set(gps) | set(tk)}


def efficiency(month=None) -> dict:
    d0, d1 = month_range(month)
    km = _km(d0, d1)
    fuel = {r["vehicle_id"]: r for r in db.fetch_all("""SELECT vehicle_id, sum(litres) litres, sum(amount) amount, count(*) n,
                                                              count(*) FILTER (WHERE status='FLAGGED') flagged
                                                       FROM fleet_fuel WHERE at >= %s AND at < %s::date + 1 GROUP BY 1""", (d0, d1))}
    tol = Decimal(str(C.setting("over_consumption_pct")))
    rows = []
    for v in db.fetch_all("SELECT * FROM fleet_vehicles WHERE status <> 'DISPOSED' ORDER BY reg_no"):
        k, f = km.get(v["id"], Decimal(0)), fuel.get(v["id"])
        lit = Decimal(str(f["litres"])) if f else Decimal(0)
        exp = Decimal(str(v["expected_l100"])) if v["expected_l100"] else None
        actual = (lit / k * 100).quantize(Decimal("0.1")) if k and lit else None
        expected_litres = (k * exp / 100).quantize(Decimal("0.1")) if exp and k else None
        over = ((actual / exp - 1) * 100).quantize(Decimal("0.1")) if actual and exp else None
        rows.append({"vehicle_id": v["id"], "reg_no": v["reg_no"], "kind": v["kind"], "make": v["make"], "model": v["model"], "driver": v["driver"],
                     "km": k, "litres": lit, "amount": Decimal(str(f["amount"])) if f else Decimal(0), "purchases": f["n"] if f else 0,
                     "flagged": f["flagged"] if f else 0, "expected_l100": exp, "actual_l100": actual, "expected_litres": expected_litres,
                     "over_pct": over, "over": bool(over is not None and over > tol) or bool(lit and not k)})
    worst = sorted([r for r in rows if r["over_pct"] is not None or (r["litres"] and not r["km"])],
                   key=lambda r: (r["over_pct"] if r["over_pct"] is not None else Decimal(9999)), reverse=True)[:5]
    return {"from": d0, "to": d1, "rows": rows, "worst": worst, "tolerance_pct": tol}


@hub.job("fleet_consumption", 6 * 3600, "Fleet: litres bought against expected consumption")
def consumption_alerts(month=None) -> dict:
    e = efficiency(month)
    over = [r for r in e["rows"] if r["over"]]
    if over:
        hub.raise_alert("FLEET_OVER_CONSUMPTION", None, "WARN", f"{len(over)} vehicle(s) bought more fuel than their kilometres explain (over "
                        f"{e['tolerance_pct']} %): " + ", ".join(f"{r['reg_no']} {r['over_pct'] if r['over_pct'] is not None else 'no km'}%" for r in over[:5]))
    else:
        hub.resolve_alert("FLEET_OVER_CONSUMPTION", None, "fleet")
    return {"over": len(over)}


def worst_trips(month=None, n: int = 5) -> dict:
    """The demo: the five worst fuel-efficiency vehicles this month, with their trips for the map."""
    e = efficiency(month)
    ids = [r["vehicle_id"] for r in e["worst"][:n]]
    trips = db.fetch_all("""SELECT t.id, t.vehicle_id, v.reg_no, t.started_at, t.ended_at, t.km, t.max_speed, t.idle_min, t.path,
                                   t.start_lat, t.start_lon, t.end_lat, t.end_lon FROM fleet_trips t JOIN fleet_vehicles v ON v.id=t.vehicle_id
                            WHERE t.vehicle_id = ANY(%s) AND t.started_at >= %s AND t.started_at < %s::date + 1 ORDER BY t.started_at""",
                         (ids, e["from"], e["to"])) if ids else []
    return {**e, "trips": trips}


# ------------------------------------------------------------------------------------------------ cost per km
def cost_per_km(month=None) -> list[dict]:
    d0, d1 = month_range(month)
    accs = [C.setting("fuel_account"), C.setting("repairs_account"), C.setting("insurance_account")]
    mv = P.movements(accs, d0, d1, by_dim=C.vdim())
    km = _km(d0, d1)
    from ..fixedassets import register as RG
    out = []
    for v in db.fetch_all("SELECT * FROM fleet_vehicles WHERE status <> 'DISPOSED' ORDER BY reg_no"):
        parts = {a: mv.get((a, v["reg_no"]), Decimal(0)) for a in accs}
        dep = RG.depreciation_between(v["asset_no"], d0, d1) if v["asset_no"] else Decimal(0)
        pool = sum(parts.values(), Decimal(0)) + dep
        k = km.get(v["id"], Decimal(0))
        out.append({"vehicle_id": v["id"], "reg_no": v["reg_no"], "kind": v["kind"], "department": v["department"], "fuel": parts[accs[0]],
                    "repairs": parts[accs[1]], "insurance": parts[accs[2]], "depreciation": dep, "pool": C.d(pool), "km": k,
                    "rate": (pool / k).quantize(Decimal("0.0001")) if k else None})
    return out


def _target_account(kind: str) -> str:
    return C.setting({"JOB": "job_account", "WORK": "job_account", "DEPT": "dept_account", "PROJECT": "project_account",
                      "EXHAUSTER": "exhauster_account"}[kind])


def prepare(month, by) -> dict:
    by = C.user(by)
    d0, d1 = month_range(month)
    if db.fetch_one("SELECT run_no FROM fleet_alloc_runs WHERE period=%s AND status IN ('DRAFT','POSTED')", (d0,)):
        raise HTTPException(409, f"{d0:%B %Y} already has an allocation: cancel the draft or reverse the posted run first")
    rates = {r["vehicle_id"]: r for r in cost_per_km(d0)}
    lines = []
    for t in db.fetch_all("""SELECT t.*, v.reg_no FROM fleet_tickets t JOIN fleet_vehicles v ON v.id=t.vehicle_id
                             WHERE t.status='CLOSED' AND t.in_at >= %s AND t.in_at < %s::date + 1 ORDER BY t.in_at""", (d0, d1)):
        r = rates.get(t["vehicle_id"])
        k = Decimal(str(t["gps_km"] or t["km"] or 0))
        if not r or not r["rate"] or not k:
            continue
        lines.append({"ticket": t["no"], "reg_no": t["reg_no"], "target_kind": t["target_kind"], "target": t["target"], "department": t["department"],
                      "project": t["project"], "km": float(k), "rate": float(r["rate"]), "amount": float(C.d(k * r["rate"]))})
    if not lines:
        raise HTTPException(400, f"No closed work ticket in {d0:%B %Y} with kilometres and a vehicle with costs to share")
    total = sum(Decimal(str(l["amount"])) for l in lines)
    veh = [{k: (float(v) if isinstance(v, Decimal) else v) for k, v in r.items()} for r in rates.values() if r["pool"] or r["km"]]
    with db.connect() as c:
        no = C.number("FAL", c)
        rid = c.execute("""INSERT INTO fleet_alloc_runs (run_no, period, vehicles, lines, total, created_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, d0, json.dumps(veh, default=str), json.dumps(lines), total, by)).fetchone()[0]
    return run(rid)


def run(rid) -> dict:
    r = db.fetch_one("SELECT * FROM fleet_alloc_runs WHERE " + ("id=%s" if str(rid).isdigit() else "run_no=%s"), (int(rid) if str(rid).isdigit() else rid,))
    if not r:
        raise HTTPException(404, "No such allocation")
    return r


def runs() -> list[dict]:
    return db.fetch_all("SELECT id, run_no, period, status, total, created_by, created_at, approved_by, approved_at, posting_id FROM fleet_alloc_runs ORDER BY period DESC, id DESC LIMIT 36")


def approve(rid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = run(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, f"The allocation is {r['status'].lower()}")

    def do():
        dim, rec = C.vdim(), C.setting("recovered_account")
        d0, d1 = month_range(r["period"])
        post = []
        for l in r["lines"]:
            _, dims = T.check_target(l["target_kind"], l["target"], l.get("department"))
            amt = Decimal(str(l["amount"]))
            post.append({"account_no": _target_account(l["target_kind"]), "debit": amt, "credit": 0, **dims, dim: l["reg_no"],
                         "memo": f"{l['ticket']} {l['reg_no']} {l['km']:g} km × {l['rate']:.2f} → {l['target_kind'].lower()} {l['target']}"[:200]})
            post.append({"account_no": rec, "debit": 0, "credit": amt, dim: l["reg_no"], "memo": f"{r['run_no']} {l['reg_no']} recovered"})
        p = P.post_event(C.SOURCE, r["run_no"], 1, "FLEET_ALLOCATION", d0, post, by,
                         description=f"{r['run_no']}: vehicle costs charged per km, {d0:%B %Y}", posting_date=d1)
        db.execute("UPDATE fleet_alloc_runs SET status='POSTED', posting_id=%s, approved_by=%s, approved_at=now() WHERE id=%s", (p["id"], by, r["id"]))
        return run(r["id"])
    return S.gated("fleet_allocation", r["run_no"], by, do, note, maker=r["created_by"], what="prepared the allocation", amount=r["total"])


def cancel(rid, by) -> dict:
    by = C.user(by)
    r = run(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, "Only a draft is cancelled")
    db.execute("UPDATE fleet_alloc_runs SET status='CANCELLED' WHERE id=%s", (r["id"],))
    return run(r["id"])


def reverse(rid, by, reason: str) -> dict:
    by = C.user(by)
    r = run(rid)
    if r["status"] != "POSTED":
        raise HTTPException(409, "Only a posted allocation is reversed")
    if not (reason or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(r["approved_by"], by, "approved the allocation", "fleet_allocation", r["run_no"])
    P.reverse(r["posting_id"], by, reason)
    db.execute("UPDATE fleet_alloc_runs SET status='REVERSED' WHERE id=%s", (r["id"],))
    return run(r["id"])
