"""Production: every works and borehole logged every morning (bulk meter, pump hours, energy, chemicals, hours of supply), water
quality against the KEBS / WASREB limits and effluent against the NEMA (EMCA water-quality regulations) limits, district metered
areas with the IWA water balance per zone and month, and the KPIs.

Rules the roadmap tests:
  * a missing daily log raises an alert by 10:00 (hub alert OPS_LOG_MISSING, resolved when the last log comes in);
  * a failed E. coli test opens an incident ticket in the CRM (water quality, technical department);
  * an effluent exceedance raises an alert that stays until someone closes it with the corrective action;
  * the water balance sums to 100 % of system input volume.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..hub import core as hub
from . import common as C


# ------------------------------------------------------------------------------------------------ works
def works(active_only: bool = False) -> list[dict]:
    return db.fetch_all("""SELECT w.*, (SELECT max(log_date) FROM ops_daily_logs l WHERE l.works=w.code) last_log FROM ops_works w
                           WHERE (NOT %s OR w.active) ORDER BY w.kind='STP', w.name""", (active_only,))


def works_get(code: str) -> dict:
    w = db.fetch_one("SELECT * FROM ops_works WHERE upper(code)=upper(%s)", ((code or "").strip(),))
    if not w:
        raise HTTPException(404, f"No works {code}")
    return w


def save_works(body: dict, by) -> dict:
    C.user(by)
    code = (body.get("code") or "").strip().upper()
    kind = (body.get("kind") or "").upper()
    if not code or not (body.get("name") or "").strip() or kind not in C.WORKS_KINDS:
        raise HTTPException(400, f"Enter the code, the name and the kind ({', '.join(C.WORKS_KINDS)})")
    db.execute("""INSERT INTO ops_works (code, name, kind, scheme, zone, latitude, longitude, design_m3_day, target_m3_day, operator, active)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, kind=EXCLUDED.kind, scheme=EXCLUDED.scheme, zone=EXCLUDED.zone, latitude=EXCLUDED.latitude,
                  longitude=EXCLUDED.longitude, design_m3_day=EXCLUDED.design_m3_day, target_m3_day=EXCLUDED.target_m3_day, operator=EXCLUDED.operator,
                  active=EXCLUDED.active""",
               (code, body["name"].strip(), kind, body.get("scheme") or None, body.get("zone") or None, C.num(body.get("latitude")), C.num(body.get("longitude")),
                C.num(body.get("design_m3_day")), C.num(body.get("target_m3_day")), body.get("operator") or None, body.get("active", True)))
    return works_get(code)


# ------------------------------------------------------------------------------------------------ daily logs
def logs(works_code: str = "", d0: date | None = None, d1: date | None = None) -> list[dict]:
    return db.fetch_all("""SELECT l.*, w.name works_name, w.kind FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works
                           WHERE (%s='' OR l.works=%s) AND (%s::date IS NULL OR l.log_date >= %s) AND (%s::date IS NULL OR l.log_date <= %s)
                           ORDER BY l.log_date DESC, w.name LIMIT 1000""", (works_code, works_code, d0, d0, d1, d1))


def log_day(body: dict, by, source: str = "MANUAL") -> dict:
    """The day's log (again, to correct it the same week). Pump hours add to each pump's run hours, which drive its preventive maintenance."""
    by = C.user(by)
    w = works_get(body.get("works"))
    day = C.as_date(body.get("log_date"), C.today())
    if day > C.today():
        raise HTTPException(400, "A log is for a day that has happened")
    ms, me = C.num(body.get("meter_start")), C.num(body.get("meter_end"))
    vol = C.num(body.get("volume_m3"))
    if ms is not None and me is not None:
        if me < ms:
            raise HTTPException(400, "The meter reading at the end of the day is below the start (meter replaced? enter the volume instead)")
        vol = me - ms
    if vol is None or vol < 0:
        raise HTTPException(400, "Enter the bulk meter readings, or the volume")
    if w["design_m3_day"] and vol > 3 * float(w["design_m3_day"]):
        raise HTTPException(400, f"{vol:,.0f} m³ is over three times the design capacity of {w['name']}: check the meter readings")
    pumps = []
    for p in body.get("pumps") or []:
        h = C.num(p.get("hours"))
        if h is None:
            continue
        if not 0 <= h <= 24:
            raise HTTPException(400, "Pump hours are between 0 and 24 for a day")
        a = db.fetch_one("SELECT id, code FROM ops_assets WHERE upper(code)=upper(%s) AND kind IN ('PUMP','PUMP_STATION')", (str(p.get("asset") or ""),))
        if not a:
            raise HTTPException(404, f"No pump {p.get('asset')}")
        pumps.append({"asset": a["code"], "id": a["id"], "hours": h})
    chem = [{"code": (x.get("code") or "").upper(), "name": x.get("name"), "qty": C.num(x.get("qty")), "unit": x.get("unit"), "cost": C.num(x.get("cost"))}
            for x in body.get("chemicals") or [] if C.num(x.get("qty"))]
    ccost = sum((x["cost"] or 0) for x in chem) or None
    with db.connect() as c:
        old = c.execute("SELECT pumps FROM ops_daily_logs WHERE works=%s AND log_date=%s FOR UPDATE", (w["code"], day)).fetchone()
        before = {x["asset"]: x["hours"] for x in ((old[0] if old else None) or [])}
        c.execute("""INSERT INTO ops_daily_logs (works, log_date, meter_start, meter_end, volume_m3, pump_hours, pumps, kwh, supply_hours, chemicals, chemical_cost,
                                                 note, source, logged_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                     ON CONFLICT (works, log_date) DO UPDATE SET meter_start=EXCLUDED.meter_start, meter_end=EXCLUDED.meter_end, volume_m3=EXCLUDED.volume_m3,
                     pump_hours=EXCLUDED.pump_hours, pumps=EXCLUDED.pumps, kwh=EXCLUDED.kwh, supply_hours=EXCLUDED.supply_hours, chemicals=EXCLUDED.chemicals,
                     chemical_cost=EXCLUDED.chemical_cost, note=EXCLUDED.note, logged_by=EXCLUDED.logged_by, logged_at=now()""",
                  (w["code"], day, ms, me, vol, sum(p["hours"] for p in pumps) or C.num(body.get("pump_hours")), json.dumps(pumps), C.num(body.get("kwh")),
                   C.num(body.get("supply_hours")), json.dumps(chem), ccost, body.get("note"), source, by))
        for p in pumps:
            delta = p["hours"] - float(before.get(p["asset"], 0))
            if delta:
                c.execute("UPDATE ops_assets SET run_hours=run_hours+%s WHERE id=%s", (delta, p["id"]))
    opened = []
    if pumps:
        from . import network as N
        for p in pumps:
            opened += N.check_pm(p["id"], by="system")
    check_logs()
    out = db.fetch_one("SELECT * FROM ops_daily_logs WHERE works=%s AND log_date=%s", (w["code"], day))
    return {**out, "pm_opened": opened}


def missing_logs(day: date) -> list[dict]:
    return db.fetch_all("""SELECT w.code, w.name, w.operator FROM ops_works w WHERE w.active
                           AND NOT EXISTS (SELECT 1 FROM ops_daily_logs l WHERE l.works=w.code AND l.log_date=%s) ORDER BY w.name""", (day,))


def check_logs(at: datetime | None = None) -> dict:
    """From 10:00 (Nairobi) a works without today's log raises OPS_LOG_MISSING; the alert clears when the last one comes in."""
    at = (at or datetime.now(C.EAT)).astimezone(C.EAT)
    day = at.date()
    miss = missing_logs(day)
    due = at.hour >= int(C.setting("log_deadline_hour"))
    if miss and due:
        hub.raise_alert("OPS_LOG_MISSING", None, "WARN", f"{len(miss)} plant log(s) missing for {day:%d %b} at {at:%H:%M}: "
                        + ", ".join(m["name"] for m in miss[:10]) + (" …" if len(miss) > 10 else ""))
    elif not miss:
        hub.resolve_alert("OPS_LOG_MISSING", None, "system")
    return {"day": day, "due": due, "missing": miss, "alerted": bool(miss and due)}


@hub.job("ops_logs", 900, "Operations: daily plant logs (alert from 10:00), septic reminders, PM by calendar")
def _job():
    out = check_logs()
    from . import network as N
    from . import onsite as O
    pm = N.check_pm(None, by="system")
    rem = O.reminders()
    sync = N.sync_tickets()
    return {"missing": len(out["missing"]), "pm": len(pm), "reminders": rem["sent"], "tickets": len(sync)}


# ------------------------------------------------------------------------------------------------ quality
def params(kind: str = "") -> list[dict]:
    return db.fetch_all("SELECT * FROM ops_params WHERE (%s='' OR kind=%s) ORDER BY kind, code", (kind, kind))


def save_param(body: dict, by) -> dict:
    C.user(by)
    code = (body.get("code") or "").strip().upper()
    kind = (body.get("kind") or "").upper()
    if not code or not (body.get("name") or "").strip() or kind not in ("WATER", "EFFLUENT"):
        raise HTTPException(400, "Enter the code, the name and the kind (water or effluent)")
    db.execute("""INSERT INTO ops_params (code, name, unit, min_value, max_value, kind, standard, critical) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, unit=EXCLUDED.unit, min_value=EXCLUDED.min_value, max_value=EXCLUDED.max_value,
                  standard=EXCLUDED.standard, critical=EXCLUDED.critical""",
               (code, body["name"].strip(), body.get("unit"), C.num(body.get("min_value")), C.num(body.get("max_value")), kind, body.get("standard"),
                bool(body.get("critical"))))
    return db.fetch_one("SELECT * FROM ops_params WHERE code=%s", (code,))


def _limit(p: dict) -> str:
    u = f" {p['unit']}" if p["unit"] else ""
    if p["min_value"] is not None and p["max_value"] is not None:
        return f"{float(p['min_value']):g}–{float(p['max_value']):g}{u}"
    if p["max_value"] is not None:
        return f"≤ {float(p['max_value']):g}{u}"
    return f"≥ {float(p['min_value']):g}{u}"


def record_test(body: dict, by) -> dict:
    """A result: within the limits or not. Any failure is a compliance item (open until closed with the corrective action);
    effluent failures and critical water failures alert at once; a failed E. coli opens an incident ticket."""
    by = C.user(by)
    w = works_get(body.get("works"))
    p = db.fetch_one("SELECT * FROM ops_params WHERE code=%s", ((body.get("param") or "").upper(),))
    if not p:
        raise HTTPException(400, f"No parameter {body.get('param')}")
    if (p["kind"] == "EFFLUENT") != (w["kind"] == "STP"):
        raise HTTPException(400, f"{p['name']} is a{'n effluent' if p['kind'] == 'EFFLUENT' else ' drinking-water'} parameter; {w['name']} is "
                                 f"{C.WORKS_KINDS[w['kind']].lower()}")
    v = C.num(body.get("value"))
    if v is None:
        raise HTTPException(400, "Enter the result")
    at = C.as_dt(body.get("sampled_at"), C.now())
    ok = (p["min_value"] is None or v >= float(p["min_value"])) and (p["max_value"] is None or v <= float(p["max_value"]))
    with db.connect() as c:
        tid = c.execute("""INSERT INTO ops_tests (works, point, sampled_at, param, value, passed, tested_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (w["code"], body.get("point") or ("final effluent" if w["kind"] == "STP" else "outlet"), at, p["code"], v, ok, by)).fetchone()[0]
        cid = None
        if not ok:
            cid = c.execute("""INSERT INTO ops_compliance (test_id, works, param, value, limit_text) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                            (tid, w["code"], p["code"], v, _limit(p))).fetchone()[0]
    ticket = None
    if not ok:
        sev = "CRITICAL" if p["critical"] or p["kind"] == "EFFLUENT" else "WARN"
        hub.raise_alert(f"OPS_QUALITY_{cid}", None, sev, f"{w['name']}: {p['name']} {v:g}{(' ' + p['unit']) if p['unit'] else ''} outside {_limit(p)} "
                        f"({p['standard']}); stays open until the corrective action is recorded")
        if p["critical"]:
            ticket = _incident(w, p, v, by)
            db.execute("UPDATE ops_tests SET ticket_ref=%s WHERE id=%s", (ticket, tid))
    return {**db.fetch_one("SELECT * FROM ops_tests WHERE id=%s", (tid,)), "compliance_id": cid, "ticket_ref": ticket}


def _incident(w: dict, p: dict, v: float, by: str) -> str | None:
    from ..crm import tickets as T
    msg = f"{p['name']} {v:g} {p['unit'] or ''} at {w['name']} (limit {_limit(p)}): water-quality incident"
    res = T.create({"subcategory": "TEC-QUALITY", "short_message": msg[:200], "detailed_message": f"Laboratory result recorded by {by}. "
                    "Isolate, re-chlorinate and re-sample; notify the public health office and WASREB as the incident plan requires.",
                    "contact_name": C.setting("incident_contact"), "contact_phone": C.setting("incident_contact"),
                    "latitude": w["latitude"], "longitude": w["longitude"], "zone": w["zone"], "priority": "P1"}, by, channel="SYSTEM", strict=False, internal=True)
    return res["ref"]


def tests(works_code: str = "", kind: str = "", days: int = 30) -> list[dict]:
    return db.fetch_all("""SELECT t.*, p.name param_name, p.unit, p.kind, p.min_value, p.max_value, w.name works_name FROM ops_tests t
                           JOIN ops_params p ON p.code=t.param JOIN ops_works w ON w.code=t.works
                           WHERE (%s='' OR t.works=%s) AND (%s='' OR p.kind=%s) AND t.sampled_at > now() - make_interval(days => %s)
                           ORDER BY t.sampled_at DESC LIMIT 1000""", (works_code, works_code, kind, kind, days))


def compliance(status: str = "OPEN") -> list[dict]:
    return db.fetch_all("""SELECT x.*, p.name param_name, p.unit, p.kind, p.standard, w.name works_name, t.sampled_at, t.ticket_ref FROM ops_compliance x
                           JOIN ops_params p ON p.code=x.param JOIN ops_works w ON w.code=x.works JOIN ops_tests t ON t.id=x.test_id
                           WHERE (%s='' OR x.status=%s) ORDER BY x.created_at DESC LIMIT 500""", (status, status))


def close_compliance(cid: int, body: dict, by) -> dict:
    by = C.user(by)
    act = (body.get("action") or "").strip()
    if len(act) < 10:
        raise HTTPException(400, "Record the corrective action taken (what was done, and the re-sample result)")
    r = db.fetch_one("UPDATE ops_compliance SET status='CLOSED', action=%s, closed_by=%s, closed_at=now() WHERE id=%s AND status='OPEN' RETURNING *", (act, by, cid))
    if not r:
        raise HTTPException(409, "Not open")
    hub.resolve_alert(f"OPS_QUALITY_{cid}", None, by)
    return r


def sludge(works_code: str = "") -> list[dict]:
    return db.fetch_all("SELECT s.*, w.name works_name FROM ops_sludge s JOIN ops_works w ON w.code=s.works WHERE (%s='' OR s.works=%s) ORDER BY on_date DESC LIMIT 300",
                        (works_code, works_code))


def add_sludge(body: dict, by) -> dict:
    by = C.user(by)
    w = works_get(body.get("works"))
    if w["kind"] != "STP":
        raise HTTPException(400, "Sludge is recorded at a sewage treatment works")
    v = C.num(body.get("volume_m3"))
    if not v or v <= 0 or not (body.get("destination") or "").strip():
        raise HTTPException(400, "Enter the volume and where it went (drying beds, licensed disposal site, farm)")
    return db.fetch_one("INSERT INTO ops_sludge (works, on_date, volume_m3, destination, ref, created_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                        (w["code"], C.as_date(body.get("on_date"), C.today()), v, body["destination"].strip(), body.get("ref"), by))


# ------------------------------------------------------------------------------------------------ DMAs: water balance and KPIs
def zones() -> list[str]:
    return [r["zone"] for r in db.fetch_all("""SELECT zone FROM (SELECT zone FROM ops_works WHERE zone IS NOT NULL UNION SELECT zone FROM ops_dma_inputs
                                               UNION SELECT DISTINCT zone FROM cis_accounts WHERE zone IS NOT NULL) z ORDER BY zone""")]


def save_dma_input(body: dict, by) -> dict:
    by = C.user(by)
    z = (body.get("zone") or "").strip()
    m = C.as_date(body.get("month"), C.today()).replace(day=1)
    if not z:
        raise HTTPException(400, "Choose the zone")
    db.execute("""INSERT INTO ops_dma_inputs (zone, month, inflow_m3, unbilled_m3, updated_by) VALUES (%s,%s,%s,%s,%s)
                  ON CONFLICT (zone, month) DO UPDATE SET inflow_m3=EXCLUDED.inflow_m3, unbilled_m3=EXCLUDED.unbilled_m3, updated_by=EXCLUDED.updated_by""",
               (z, m, C.num(body.get("inflow_m3")), C.num(body.get("unbilled_m3")) or 0, by))
    return water_balance(z, m)


def water_balance(zone: str, month) -> dict:
    """IWA standard water balance for a zone and month, every component as m³ and as a share of system input volume (the shares add to 100)."""
    m0 = C.as_date(month, C.today()).replace(day=1)
    m1 = (m0 + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    inp = db.fetch_one("SELECT * FROM ops_dma_inputs WHERE zone=%s AND month=%s", (zone, m0)) or {}
    produced = float(db.fetch_one("""SELECT COALESCE(sum(l.volume_m3),0) v FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works
                                     WHERE w.zone=%s AND w.kind<>'STP' AND l.log_date BETWEEN %s AND %s""", (zone, m0, m1))["v"])
    siv = float(inp["inflow_m3"]) if inp.get("inflow_m3") is not None else produced
    b = db.fetch_one("""SELECT COALESCE(sum(r.billed_m3) FILTER (WHERE r.status IN ('OK','ACCEPTED','CORRECTED')),0) metered,
                               COALESCE(sum(r.billed_m3) FILTER (WHERE r.status='ESTIMATE'),0) unmetered,
                               count(DISTINCT r.acc_no) accounts
                        FROM cis_readings r JOIN cis_accounts a ON a.acc_no=r.acc_no WHERE a.zone=%s AND r.period=%s""", (zone, m0))
    bm, bu = float(b["metered"]), float(b["unmetered"])
    ua = float(inp.get("unbilled_m3") or 0)
    auth = bm + bu + ua
    losses = siv - auth
    st = C.settings()
    apparent = max(0.0, min(losses, siv * float(st["unauthorised_pct"]) / 100 + bm * float(st["meter_error_pct"]) / 100)) if losses > 0 else 0.0
    real = losses - apparent
    comp = [("billed_metered", "Billed metered consumption", bm), ("billed_unmetered", "Billed unmetered consumption (estimates, flat rate)", bu),
            ("unbilled_authorised", "Unbilled authorised consumption", ua), ("apparent_losses", "Apparent losses (unauthorised use, meter under-registration)", apparent),
            ("real_losses", "Real losses (leaks, bursts, overflows)", real)]
    rows, acc = [], Decimal(0)
    for i, (k, label, v) in enumerate(comp):
        if siv > 0:
            pct = (Decimal(str(v)) * 100 / Decimal(str(siv))).quantize(Decimal("0.01")) if i < len(comp) - 1 else Decimal(100) - acc
            acc += pct
        else:
            pct = None
        rows.append({"key": k, "label": label, "m3": round(v, 1), "pct": float(pct) if pct is not None else None})
    nrw = siv - bm - bu
    days = (m1 - m0).days + 1
    conns = int(db.fetch_one("SELECT count(*) n FROM cis_accounts WHERE zone=%s AND status<>'CLOSED'", (zone,))["n"] or 0)
    return {"zone": zone, "month": m0, "system_input_m3": round(siv, 1), "produced_m3": round(produced, 1), "inflow_measured": inp.get("inflow_m3") is not None,
            "components": rows, "authorised_m3": round(auth, 1), "water_losses_m3": round(losses, 1), "nrw_m3": round(nrw, 1),
            "nrw_pct": round(100 * nrw / siv, 1) if siv else None, "connections": conns,
            "real_losses_l_conn_day": round(real * 1000 / conns / days, 1) if conns else None, "billed_accounts": b["accounts"]}


def nrw_by_zone(month) -> list[dict]:
    """Every zone this month and last: the jump shows where to send the leak team."""
    m0 = C.as_date(month, C.today()).replace(day=1)
    prev = (m0 - timedelta(days=1)).replace(day=1)
    out = []
    for z in zones():
        a, b = water_balance(z, m0), water_balance(z, prev)
        if not a["system_input_m3"] and not b["system_input_m3"]:
            continue
        out.append({"zone": z, "siv": a["system_input_m3"], "nrw_pct": a["nrw_pct"], "prev_nrw_pct": b["nrw_pct"],
                    "jump": round(a["nrw_pct"] - b["nrw_pct"], 1) if a["nrw_pct"] is not None and b["nrw_pct"] is not None else None})
    return sorted(out, key=lambda x: -(x["jump"] if x["jump"] is not None else -999))


def kpis(month) -> dict:
    m0 = C.as_date(month, C.today()).replace(day=1)
    m1 = (m0 + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    rows = db.fetch_all("""SELECT w.code, w.name, w.kind, w.zone, w.design_m3_day, count(l.id) days_logged, COALESCE(sum(l.volume_m3),0) m3, COALESCE(sum(l.kwh),0) kwh,
                                  COALESCE(sum(l.chemical_cost),0) chem, avg(l.supply_hours) supply_hours, COALESCE(sum(l.pump_hours),0) pump_hours
                           FROM ops_works w LEFT JOIN ops_daily_logs l ON l.works=w.code AND l.log_date BETWEEN %s AND %s
                           WHERE w.active GROUP BY w.code ORDER BY w.kind='STP', w.name""", (m0, m1))
    days = (min(m1, C.today()) - m0).days + 1 if m0 <= C.today() else (m1 - m0).days + 1
    for r in rows:
        r["kwh_per_m3"] = round(float(r["kwh"]) / float(r["m3"]), 3) if float(r["m3"]) else None
        r["chem_per_m3"] = round(float(r["chem"]) / float(r["m3"]), 2) if float(r["m3"]) else None
        r["utilisation_pct"] = round(100 * float(r["m3"]) / (float(r["design_m3_day"]) * max(r["days_logged"], 1)), 1) if r["design_m3_day"] else None
        r["log_completeness_pct"] = round(100 * r["days_logged"] / max(days, 1), 1)
    t = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE passed) ok FROM ops_tests t JOIN ops_params p ON p.code=t.param
                        WHERE p.kind='WATER' AND t.sampled_at::date BETWEEN %s AND %s""", (m0, m1))
    water = [r for r in rows if r["kind"] != "STP"]
    last = db.fetch_one("SELECT max(period) p FROM cis_readings WHERE period <= %s", (m0,))["p"]   # billing runs a month behind production
    return {"month": m0, "works": rows, "produced_m3": sum(float(r["m3"]) for r in water), "nrw_month": last or m0,
            "kwh_per_m3": round(sum(float(r["kwh"]) for r in water) / max(sum(float(r["m3"]) for r in water), 1), 3),
            "quality_tests": t["n"], "quality_pass_pct": round(100 * t["ok"] / t["n"], 1) if t["n"] else None,
            "open_compliance": len(compliance("OPEN")), "nrw": nrw_by_zone(last or m0)}


def trend(days: int = 14, works_code: str = "") -> list[dict]:
    return db.fetch_all("""SELECT l.log_date, sum(l.volume_m3) m3, sum(l.kwh) kwh FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works
                           WHERE w.kind<>'STP' AND l.log_date > current_date - %s AND (%s='' OR l.works=%s) GROUP BY 1 ORDER BY 1""", (days, works_code, works_code))
