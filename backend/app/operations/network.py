"""Asset and maintenance: every pipe, valve, pump, hydrant, reservoir, manhole and sewer line with its place on the map,
criticality, condition and replacement cost; preventive maintenance by run hours or by the calendar; work orders from CRM tickets
(bursts, leaks, blockages, overflows), SCADA alarms, PM plans or by hand; job cards with labour, spares from the stores (issued to
the work order at cost), contractors and before / after photos; the cost on the asset (and its fixed-asset record), capital work
to work in progress; MTBF, bursts per km and the backlog.

Rules the roadmap tests:
  * a spare issued to a job reduces stock and adds its cost to that asset;
  * a pump past its service hours opens a preventive job on its own;
  * an overflow ticket near a manhole is linked to that manhole (and its work order routed to the ticket's crew).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from . import common as C

dms.record("WORK_ORDER", "Work order / job card", ("operations", "view"), path=lambda r: f"/operations?tab=maintenance&wo={r}")
dms.record("EXHAUSTER_JOB", "Exhauster job", ("operations", "view"), path=lambda r: f"/operations?tab=onsite&job={r}")

# CRM sub-categories that become work orders, and what they attach to
FROM_CRM = {"TEC-BURST-S": ("BURST", ("PIPE",)), "TEC-BURST-L": ("BURST", ("PIPE",)), "TEC-LEAK-BM": ("CORRECTIVE", ("BULK_METER", "PIPE")),
            "SEW-BLOCK": ("BLOCKAGE", ("MANHOLE", "SEWER_LINE")), "SEW-OVERFLOW": ("OVERFLOW", ("MANHOLE", "SEWER_LINE")),
            "SEW-MANHOLE": ("CORRECTIVE", ("MANHOLE",))}
SEWER_JOBS = ("BLOCKAGE", "OVERFLOW")


# ------------------------------------------------------------------------------------------------ the register
def assets(kind: str = "", zone: str = "", q: str = "") -> list[dict]:
    return db.fetch_all("""SELECT a.*, (SELECT count(*) FROM ops_work_orders w WHERE w.asset_id=a.id) jobs,
                                  (SELECT count(*) FROM ops_work_orders w WHERE w.asset_id=a.id AND w.status NOT IN ('CLOSED','CANCELLED')) open_jobs,
                                  (SELECT COALESCE(sum(cost),0) FROM ops_work_orders w WHERE w.asset_id=a.id AND w.status='CLOSED') cost
                           FROM ops_assets a WHERE (%s='' OR a.kind=%s) AND (%s='' OR a.zone=%s) AND (%s='' OR a.code ILIKE %s OR a.name ILIKE %s)
                           ORDER BY a.kind, a.code LIMIT 2000""", (kind, kind, zone, zone, q, f"%{q}%", f"%{q}%"))


def asset(ref) -> dict:
    s = str(ref).strip()
    a = db.fetch_one("SELECT * FROM ops_assets WHERE " + ("id=%s" if s.isdigit() else "upper(code)=upper(%s)"), (int(s) if s.isdigit() else s,))
    if not a:
        raise HTTPException(404, f"No asset {s}")
    return a


def save_asset(body: dict, by) -> dict:
    by = C.user(by)
    code = (body.get("code") or "").strip().upper()
    kind = (body.get("kind") or "").upper()
    if not code or not (body.get("name") or "").strip() or kind not in C.ASSET_KINDS:
        raise HTTPException(400, f"Enter the code, the name and the kind ({', '.join(C.ASSET_KINDS)})")
    geo = body.get("geometry")
    if geo:
        try:
            geo = [[float(p[0]), float(p[1])] for p in geo]
        except (TypeError, ValueError, IndexError):
            raise HTTPException(400, "A line is a list of [latitude, longitude] points")
    length = C.num(body.get("length_m")) or (round(C.line_length(geo), 1) if geo else None)
    lat, lon = C.num(body.get("latitude")), C.num(body.get("longitude"))
    if geo and lat is None:
        lat, lon = geo[len(geo) // 2]
    fa = (body.get("asset_no") or "").strip().upper() or None
    if fa:
        from ..fixedassets import register as RG
        fa = RG.get(fa)["asset_no"]
    for k in ("criticality", "condition"):
        if body.get(k) not in (None, "") and not 1 <= int(body[k]) <= 5:
            raise HTTPException(400, f"{k.title()} is from 1 to 5")
    db.execute("""INSERT INTO ops_assets (code, kind, name, works, zone, scheme, material, size_mm, length_m, install_year, criticality, condition, replacement_cost,
                                          latitude, longitude, geometry, gis_layer, gis_feature, asset_no, run_hours, status, created_by)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET kind=EXCLUDED.kind, name=EXCLUDED.name, works=EXCLUDED.works, zone=EXCLUDED.zone, scheme=EXCLUDED.scheme,
                  material=EXCLUDED.material, size_mm=EXCLUDED.size_mm, length_m=EXCLUDED.length_m, install_year=EXCLUDED.install_year,
                  criticality=EXCLUDED.criticality, condition=EXCLUDED.condition, replacement_cost=EXCLUDED.replacement_cost, latitude=EXCLUDED.latitude,
                  longitude=EXCLUDED.longitude, geometry=EXCLUDED.geometry, gis_layer=EXCLUDED.gis_layer, gis_feature=EXCLUDED.gis_feature,
                  asset_no=EXCLUDED.asset_no, status=EXCLUDED.status""",
               (code, kind, body["name"].strip(), (body.get("works") or "").upper() or None, body.get("zone") or None, body.get("scheme") or None,
                body.get("material") or None, C.num(body.get("size_mm")), length, body.get("install_year") or None, body.get("criticality") or None,
                body.get("condition") or None, C.num(body.get("replacement_cost")), lat, lon, json.dumps(geo) if geo else None, body.get("gis_layer"),
                body.get("gis_feature"), fa, C.num(body.get("run_hours")) or 0, (body.get("status") or "IN_SERVICE").upper(), by))
    return asset(code)


def nearest(lat, lon, kinds: tuple, radius: float | None = None) -> dict | None:
    """The closest asset of these kinds within the radius (points by distance, lines by distance to the line)."""
    if lat is None or lon is None:
        return None
    radius = float(radius if radius is not None else C.setting("link_radius_m"))
    dlat = radius / 111000 + 0.01
    best, bd = None, None
    for a in db.fetch_all("""SELECT id, code, kind, name, latitude, longitude, geometry FROM ops_assets WHERE kind = ANY(%s) AND status<>'ABANDONED'
                             AND ((latitude BETWEEN %s AND %s) OR geometry IS NOT NULL)""", (list(kinds), float(lat) - dlat, float(lat) + dlat)):
        if a["geometry"]:
            dist = C.to_line(lat, lon, a["geometry"])
        elif a["latitude"] is not None:
            dist = C.metres(lat, lon, a["latitude"], a["longitude"])
        else:
            continue
        if dist <= radius and (bd is None or dist < bd):
            best, bd = a, dist
    return {**best, "distance_m": round(bd, 1)} if best else None


def history(ref) -> dict:
    """An asset's card: its jobs with their cost, the failures and the time between them, the PM plans."""
    a = asset(ref)
    jobs = db.fetch_all("SELECT * FROM ops_work_orders WHERE asset_id=%s ORDER BY opened_at DESC", (a["id"],))
    for j in jobs:
        j["live_cost"] = cost(j)
    fails = sorted([j["opened_at"] for j in jobs if j["failure"]])
    gaps = [(b - x).total_seconds() / 86400 for x, b in zip(fails, fails[1:])]
    return {"asset": a, "jobs": jobs, "plans": plans(a["id"]), "failures": len(fails), "mtbf_days": round(sum(gaps) / len(gaps), 1) if gaps else None,
            "total_cost": sum((Decimal(str(j["live_cost"]["total"])) for j in jobs if j["status"] != "CANCELLED"), Decimal(0)),
            "fixed_asset": _fa(a["asset_no"])}


def _fa(no):
    if not no:
        return None
    try:
        from ..fixedassets import register as RG
        x = RG.get(no)
        return {"asset_no": x["asset_no"], "description": x.get("description"), "nbv": x.get("nbv")}
    except HTTPException:
        return None


# ------------------------------------------------------------------------------------------------ preventive maintenance
def plans(asset_id: int | None = None) -> list[dict]:
    rows = db.fetch_all("""SELECT p.*, a.code asset_code, a.name asset_name, a.run_hours FROM ops_pm_plans p JOIN ops_assets a ON a.id=p.asset_id
                           WHERE (%s::int IS NULL OR p.asset_id=%s) ORDER BY a.code, p.name""", (asset_id, asset_id))
    for p in rows:
        p.update(_due(p))
    return rows


def _due(p: dict, on: date | None = None) -> dict:
    on = on or C.today()
    hrs = float(p["run_hours"]) - float(p["last_hours"] or 0)
    by_hours = p["every_hours"] is not None and hrs >= float(p["every_hours"])
    days = (on - p["last_date"]).days if p["last_date"] else None
    by_days = p["every_days"] is not None and (days is None or days >= int(p["every_days"]))
    return {"hours_since": round(hrs, 1), "days_since": days, "due": bool(p["active"] and (by_hours or by_days)),
            "why": "run hours" if by_hours else "calendar" if by_days else None}


def save_plan(body: dict, by) -> dict:
    C.user(by)
    a = asset(body.get("asset"))
    eh, ed = C.num(body.get("every_hours")), body.get("every_days")
    if not eh and not ed:
        raise HTTPException(400, "Service every so many run hours, or every so many days (or both)")
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Name the plan (e.g. 2,000-hour service)")
    if body.get("id"):
        db.execute("UPDATE ops_pm_plans SET name=%s, every_hours=%s, every_days=%s, tasks=%s, active=%s WHERE id=%s",
                   (body["name"].strip(), eh, int(ed) if ed else None, body.get("tasks"), body.get("active", True), body["id"]))
        pid = int(body["id"])
    else:
        pid = db.fetch_one("""INSERT INTO ops_pm_plans (asset_id, name, every_hours, every_days, last_hours, last_date, tasks) VALUES (%s,%s,%s,%s,%s,%s,%s)
                              RETURNING id""", (a["id"], body["name"].strip(), eh, int(ed) if ed else None,
                                                C.num(body.get("last_hours")) if body.get("last_hours") not in (None, "") else float(a["run_hours"]),
                                                C.as_date(body.get("last_date"), C.today()), body.get("tasks")))["id"]
    return next(p for p in plans(a["id"]) if p["id"] == pid)


def check_pm(asset_id: int | None = None, by: str = "system") -> list[str]:
    """Open a preventive job for every plan that is due and has none open."""
    out = []
    for p in plans(asset_id):
        if not p["due"]:
            continue
        if db.fetch_one("SELECT 1 FROM ops_work_orders WHERE pm_plan_id=%s AND status NOT IN ('CLOSED','CANCELLED')", (p["id"],)):
            continue
        why = (f"{p['hours_since']:,.0f} run hours since the last service (every {float(p['every_hours']):,.0f})" if p["why"] == "run hours"
               else f"every {p['every_days']} days")
        wo = open_wo({"asset": p["asset_id"], "kind": "PREVENTIVE", "title": f"{p['name']}: {p['asset_code']} {p['asset_name']}", "description": f"Due: {why}. {p['tasks'] or ''}".strip(),
                      "priority": "P3", "pm_plan_id": p["id"], "due_days": 7}, by, source="PM")
        out.append(wo["no"])
    return out


# ------------------------------------------------------------------------------------------------ work orders
def get(ref) -> dict:
    s = str(ref).strip()
    w = db.fetch_one("""SELECT w.*, a.code asset_code, a.name asset_name, a.kind asset_kind, a.asset_no FROM ops_work_orders w LEFT JOIN ops_assets a ON a.id=w.asset_id
                        WHERE """ + ("w.id=%s" if s.isdigit() else "w.no=%s"), (int(s) if s.isdigit() else s,))
    if not w:
        raise HTTPException(404, f"No work order {s}")
    w["costs"] = cost(w)
    w["documents"] = dms.count("WORK_ORDER", w["no"])
    return w


def listing(status: str = "", kind: str = "", assigned: str = "", open_only: bool = False) -> list[dict]:
    rows = db.fetch_all("""SELECT w.*, a.code asset_code, a.name asset_name, a.kind asset_kind FROM ops_work_orders w LEFT JOIN ops_assets a ON a.id=w.asset_id
                           WHERE (%s='' OR w.status=%s) AND (%s='' OR w.kind=%s) AND (%s='' OR lower(w.assigned_to)=lower(%s))
                             AND (NOT %s OR w.status NOT IN ('CLOSED','CANCELLED')) ORDER BY w.opened_at DESC LIMIT 1000""",
                        (status, status, kind, kind, assigned, assigned, open_only))
    for r in rows:
        r["age_days"] = (C.today() - r["opened_at"].astimezone(C.EAT).date()).days
    return rows


def open_wo(body: dict, by, source: str = "MANUAL") -> dict:
    by = C.user(by)
    kind = (body.get("kind") or "CORRECTIVE").upper()
    if kind not in C.WO_KINDS:
        raise HTTPException(400, f"Kind: {', '.join(C.WO_KINDS)}")
    a = asset(body["asset"]) if body.get("asset") not in (None, "") else None
    if not a and kind in ("PREVENTIVE",):
        raise HTTPException(400, "Preventive maintenance is on an asset")
    title = (body.get("title") or "").strip() or (f"{C.WO_KINDS[kind]}: {a['code']}" if a else "")
    if not title:
        raise HTTPException(400, "Say what the job is")
    if kind == "CAPITAL" and not body.get("project"):
        raise HTTPException(400, "Capital work belongs to a project (its spares go to work in progress)")
    if body.get("project"):
        from ..inventory import issues as IS
        IS.check_target("PROJECT", body["project"])
    lat = C.num(body.get("latitude")) if body.get("latitude") not in (None, "") else (float(a["latitude"]) if a and a["latitude"] is not None else None)
    lon = C.num(body.get("longitude")) if body.get("longitude") not in (None, "") else (float(a["longitude"]) if a and a["longitude"] is not None else None)
    with db.connect() as c:
        no = C.number("WO", c)
        c.execute("""INSERT INTO ops_work_orders (no, asset_id, kind, source, ticket_ref, pm_plan_id, title, description, priority, status, assigned_to, contractor,
                                                  project, latitude, longitude, failure, opened_by, due_at)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now() + make_interval(days => %s))""",
                  (no, a["id"] if a else None, kind, source, body.get("ticket_ref"), body.get("pm_plan_id"), title[:200], body.get("description"),
                   (body.get("priority") or "P3").upper(), "ASSIGNED" if body.get("assigned_to") else "OPEN", body.get("assigned_to") or None,
                   body.get("contractor") or None, (body.get("project") or "").upper() or None, lat, lon,
                   bool(body.get("failure", kind in ("CORRECTIVE", "BURST", "BLOCKAGE", "OVERFLOW"))), by, int(body.get("due_days") or 3)))
    return get(no)


def _editable(w: dict):
    if w["status"] in ("CLOSED", "CANCELLED"):
        raise HTTPException(409, f"{w['no']} is {w['status'].lower()}")


def assign(ref, body: dict, by) -> dict:
    C.user(by)
    w = get(ref)
    _editable(w)
    who = (body.get("assigned_to") or "").strip()
    if not who and not body.get("contractor"):
        raise HTTPException(400, "Assign the job to a technician or a contractor")
    db.execute("UPDATE ops_work_orders SET assigned_to=%s, contractor=COALESCE(%s, contractor), status=CASE WHEN status='OPEN' THEN 'ASSIGNED' ELSE status END WHERE id=%s",
               (who or None, body.get("contractor"), w["id"]))
    return get(w["id"])


def start(ref, by) -> dict:
    C.user(by)
    w = get(ref)
    _editable(w)
    db.execute("UPDATE ops_work_orders SET status='IN_PROGRESS', started_at=COALESCE(started_at, now()) WHERE id=%s", (w["id"],))
    return get(w["id"])


def add_labour(ref, body: dict, by) -> dict:
    C.user(by)
    w = get(ref)
    _editable(w)
    h = C.num(body.get("hours"))
    who = (body.get("who") or "").strip()
    if not who or not h or h <= 0 or h > 24:
        raise HTTPException(400, "Who worked, and how many hours (up to 24)")
    lab = w["labour"] + [{"who": who, "hours": h, "on": str(C.as_date(body.get("on"), C.today()))}]
    db.execute("UPDATE ops_work_orders SET labour=%s WHERE id=%s", (json.dumps(lab), w["id"]))
    return get(w["id"])


def issue_spares(ref, body: dict, by) -> dict:
    """The storekeeper issues spares to the job (at cost, out of stock): to the work order, or to the project's work in progress for capital work."""
    by = C.user(by)
    w = get(ref)
    _editable(w)
    from ..inventory import issues as IS
    kind, target = ("PROJECT", w["project"]) if w["kind"] == "CAPITAL" else ("WORK", w["no"])
    res = IS.issue_now({"store": body.get("store"), "target_kind": kind, "target": target, "lines": body.get("lines"), "issued_to": body.get("issued_to") or w["assigned_to"],
                        "department": body.get("department"), "purpose": f"{w['no']} {w['title']}"[:200], "on": body.get("on")}, by)
    doc = {"doc_no": res["doc_no"], "value": float(res["value"]), "kind": kind}
    db.execute("UPDATE ops_work_orders SET issues = issues || %s::jsonb WHERE id=%s", (json.dumps([doc]), w["id"]))
    return get(w["id"])


def cost(w: dict) -> dict:
    spares = Decimal(0)
    for i in w.get("issues") or []:
        r = db.fetch_one("SELECT COALESCE(-sum(value),0) v FROM inv_moves WHERE doc_no=%s AND kind='ISSUE'", (i["doc_no"],))
        back = db.fetch_one("""SELECT COALESCE(sum(m.value),0) v FROM inv_moves m WHERE m.kind='RETURN' AND m.issue_id IN
                               (SELECT id FROM inv_moves WHERE doc_no=%s)""", (i["doc_no"],))
        spares += Decimal(str(r["v"])) - Decimal(str(back["v"]))
    hours = sum(float(x["hours"]) for x in (w.get("labour") or []))
    labour = C.d(hours * float(C.setting("labour_rate")))
    contractor = C.d(w.get("contractor_cost"))
    return {"spares": C.d(spares), "hours": hours, "labour": labour, "contractor": contractor, "total": C.d(spares) + labour + contractor}


def add_photo(ref, raw: bytes, filename: str, stage: str, by) -> dict:
    by = C.user(by)
    w = get(ref)
    stage = (stage or "").upper()
    if stage not in ("BEFORE", "AFTER", "DURING"):
        raise HTTPException(400, "Photo stage: before, during or after")
    doc = dms.add(raw, filename or f"{w['no']}-{stage.lower()}.jpg", "OPS_PHOTO", by, title=f"{w['no']} {stage.lower()}", links=[("WORK_ORDER", w["no"])])
    ph = w["photos"] + [{"stage": stage, "doc_id": doc["id"], "doc_no": doc["doc_no"]}]
    db.execute("UPDATE ops_work_orders SET photos=%s WHERE id=%s", (json.dumps(ph), w["id"]))
    return get(w["id"])


def complete(ref, body: dict, by) -> dict:
    """The technician has finished: findings, contractor cost; sewer jobs (jetting) need a photo before and after."""
    by = C.user(by)
    w = get(ref)
    _editable(w)
    if not (body.get("findings") or "").strip():
        raise HTTPException(400, "Record what was found and done")
    if w["kind"] in SEWER_JOBS:
        st = {p["stage"] for p in w["photos"]}
        if not {"BEFORE", "AFTER"} <= st:
            raise HTTPException(409, "A jetting job card has a photo before and a photo after")
    db.execute("""UPDATE ops_work_orders SET status='DONE', done_at=now(), findings=%s, contractor_cost=COALESCE(%s, contractor_cost),
                  started_at=COALESCE(started_at, now()) WHERE id=%s""", (body["findings"].strip(), C.num(body.get("contractor_cost")), w["id"]))
    return get(w["id"])


def close(ref, by, note: str | None = None) -> dict:
    """A supervisor (not who did the work) closes it: the cost stays on the asset (and its fixed-asset maintenance history); a PM plan restarts."""
    by = C.user(by)
    w = get(ref)
    if w["status"] != "DONE":
        raise HTTPException(409, "The job is closed once it is done")
    S.not_same(w["assigned_to"], by, "did the work", "wo_close", w["no"])
    c = cost(w)
    with db.connect() as cn:
        cn.execute("UPDATE ops_work_orders SET status='CLOSED', closed_by=%s, closed_at=now(), cost=%s WHERE id=%s", (by, c["total"], w["id"]))
        if w["pm_plan_id"]:
            cn.execute("""UPDATE ops_pm_plans p SET last_hours=a.run_hours, last_date=%s FROM ops_assets a WHERE a.id=p.asset_id AND p.id=%s""",
                       (C.today(), w["pm_plan_id"]))
    if w["asset_no"] and c["total"] > 0:
        from ..fixedassets import register as RG
        try:
            RG.record_maintenance(w["asset_no"], {"kind": "PREVENTIVE" if w["kind"] == "PREVENTIVE" else "CORRECTIVE", "ref": w["no"], "cost": c["total"],
                                                  "description": f"{w['title']}: {w['findings'] or ''}"[:300]}, by, source="OPERATIONS")
        except HTTPException:
            pass
    if w["ticket_ref"]:
        _resolve_ticket(w, by)
    return get(w["id"])


def _resolve_ticket(w: dict, by: str) -> None:
    try:
        db.execute("""INSERT INTO crm.comment (ticket_id, author_type, author, body, visibility) SELECT id, 'STAFF', %s, %s, 'INTERNAL' FROM crm.ticket WHERE ref=%s""",
                   (by, f"Work order {w['no']} closed: {w['findings'] or ''}"[:2000], w["ticket_ref"]))
    except Exception:  # noqa: BLE001 - the CRM note is a courtesy
        pass


def cancel(ref, by, note: str) -> dict:
    by = C.user(by)
    w = get(ref)
    _editable(w)
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    if w["issues"]:
        raise HTTPException(409, "Spares were issued to this job: return them to the store first")
    db.execute("UPDATE ops_work_orders SET status='CANCELLED', closed_by=%s, closed_at=now(), findings=%s WHERE id=%s", (by, note, w["id"]))
    return get(w["id"])


def scada_alarm(body: dict, by) -> dict:
    """A SCADA alarm on a pump, reservoir or meter: one open corrective job per asset (repeats add to it)."""
    by = C.user(by)
    a = asset(body.get("asset"))
    alarm = (body.get("alarm") or "").strip()
    if not alarm:
        raise HTTPException(400, "Which alarm?")
    w = db.fetch_one("SELECT no FROM ops_work_orders WHERE asset_id=%s AND source='SCADA' AND status NOT IN ('DONE','CLOSED','CANCELLED')", (a["id"],))
    if w:
        db.execute("UPDATE ops_work_orders SET description=COALESCE(description,'') || %s WHERE no=%s", (f"\n{C.now():%d %b %H:%M} {alarm}", w["no"]))
        return get(w["no"])
    return open_wo({"asset": a["id"], "kind": "CORRECTIVE", "title": f"SCADA: {alarm} — {a['code']}", "description": f"{C.now():%d %b %H:%M} {alarm} "
                    + (f"(value {body['value']})" if body.get("value") is not None else ""), "priority": "P1" if a["criticality"] and a["criticality"] >= 4 else "P2"},
                   by, source="SCADA")


# ------------------------------------------------------------------------------------------------ from the CRM
def sync_tickets(by: str = "system") -> list[str]:
    """Open bursts, leaks, blockages and overflows reported to the CRM become work orders, on the nearest main or manhole within the
    radius, assigned to whoever holds the ticket."""
    out = []
    rows = db.fetch_all("""SELECT t.ref, t.latitude, t.longitude, t.assigned_to, t.priority, t.short_message, t.landmark, s.code FROM crm.ticket t
                           JOIN crm.category s ON s.id=t.subcategory_id WHERE s.code = ANY(%s) AND t.status NOT IN ('RESOLVED','CLOSED','CANCELLED')
                           AND t.created_at > now() - interval '30 days'
                           AND NOT EXISTS (SELECT 1 FROM ops_work_orders w WHERE w.ticket_ref=t.ref)""", (list(FROM_CRM),))
    for t in rows:
        kind, kinds = FROM_CRM[t["code"]]
        near = nearest(t["latitude"], t["longitude"], kinds)
        try:
            w = open_wo({"asset": near["id"] if near else None, "kind": kind, "ticket_ref": t["ref"], "title": f"{C.WO_KINDS[kind]}: {t['short_message']}"[:200],
                         "description": (f"Linked to {near['code']} {near['name']} ({near['distance_m']} m from the report)" if near else "No asset within "
                                         f"{C.setting('link_radius_m')} m of the report: link one on the job card") + (f". Landmark: {t['landmark']}" if t["landmark"] else ""),
                         "priority": t["priority"], "assigned_to": t["assigned_to"], "latitude": t["latitude"], "longitude": t["longitude"]}, by, source="CRM")
            out.append(w["no"])
        except Exception:  # noqa: BLE001 - a duplicate (another worker got there first) is fine
            continue
    return out


def link_asset(ref, body: dict, by) -> dict:
    C.user(by)
    w = get(ref)
    _editable(w)
    a = asset(body.get("asset"))
    db.execute("UPDATE ops_work_orders SET asset_id=%s WHERE id=%s", (a["id"], w["id"]))
    return get(w["id"])


# ------------------------------------------------------------------------------------------------ analytics and the map
def analytics(months: int = 12) -> dict:
    since = C.today() - timedelta(days=int(months * 30.4))
    km = {r["zone"] or "—": float(r["m"] or 0) / 1000 for r in db.fetch_all("SELECT zone, sum(length_m) m FROM ops_assets WHERE kind='PIPE' GROUP BY zone")}
    bursts = {r["zone"] or "—": r["n"] for r in db.fetch_all("""SELECT a.zone, count(*) n FROM ops_work_orders w JOIN ops_assets a ON a.id=w.asset_id
                                                                 WHERE w.kind='BURST' AND w.opened_at >= %s GROUP BY a.zone""", (since,))}
    per_km = [{"zone": z, "km": round(km.get(z, 0), 2), "bursts": bursts.get(z, 0),
               "per_100km": round(100 * bursts.get(z, 0) / km[z], 1) if km.get(z) else None} for z in sorted(set(km) | set(bursts))]
    back = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE opened_at > now() - interval '7 days') d7,
                                  count(*) FILTER (WHERE opened_at <= now() - interval '7 days' AND opened_at > now() - interval '30 days') d30,
                                  count(*) FILTER (WHERE opened_at <= now() - interval '30 days') older, count(*) FILTER (WHERE due_at < now()) overdue
                           FROM ops_work_orders WHERE status NOT IN ('CLOSED','CANCELLED')""")
    mtbf = []
    for a in db.fetch_all("""SELECT a.id, a.code, a.name, a.kind, array_agg(w.opened_at ORDER BY w.opened_at) f FROM ops_assets a JOIN ops_work_orders w ON w.asset_id=a.id
                             WHERE w.failure AND w.status<>'CANCELLED' GROUP BY a.id HAVING count(*) >= 2"""):
        gaps = [(b - x).total_seconds() / 86400 for x, b in zip(a["f"], a["f"][1:])]
        mtbf.append({"code": a["code"], "name": a["name"], "kind": a["kind"], "failures": len(a["f"]), "mtbf_days": round(sum(gaps) / len(gaps), 1)})
    mtbf.sort(key=lambda x: x["mtbf_days"])
    top = db.fetch_all("""SELECT a.code, a.name, a.kind, count(w.id) jobs, sum(w.cost) cost FROM ops_work_orders w JOIN ops_assets a ON a.id=w.asset_id
                          WHERE w.status='CLOSED' AND w.closed_at >= %s GROUP BY a.id ORDER BY sum(w.cost) DESC NULLS LAST LIMIT 10""", (since,))
    by_kind = db.fetch_all("""SELECT kind, count(*) n, count(*) FILTER (WHERE status NOT IN ('CLOSED','CANCELLED')) open, COALESCE(sum(cost),0) cost
                              FROM ops_work_orders WHERE opened_at >= %s GROUP BY kind ORDER BY n DESC""", (since,))
    pm = db.fetch_one("""SELECT count(*) FILTER (WHERE kind='PREVENTIVE') pm, count(*) FILTER (WHERE kind<>'PREVENTIVE') other FROM ops_work_orders
                         WHERE opened_at >= %s""", (since,))
    return {"since": since, "bursts_per_km": per_km, "backlog": back, "mtbf": mtbf[:15], "top_cost": top, "by_kind": by_kind,
            "pm_share_pct": round(100 * pm["pm"] / (pm["pm"] + pm["other"]), 1) if (pm["pm"] + pm["other"]) else None,
            "due_plans": [p for p in plans() if p["due"]]}


def map_data(layers: str = "") -> dict:
    want = set((layers or "assets,jobs").split(","))
    out = {}
    if "assets" in want:
        out["assets"] = db.fetch_all("""SELECT id, code, kind, name, zone, latitude, longitude, geometry, criticality, condition, status, size_mm, material
                                        FROM ops_assets WHERE latitude IS NOT NULL OR geometry IS NOT NULL""")
    if "jobs" in want:
        out["jobs"] = db.fetch_all("""SELECT w.id, w.no, w.kind, w.status, w.title, w.latitude, w.longitude, w.asset_id, w.opened_at, w.cost FROM ops_work_orders w
                                      WHERE w.latitude IS NOT NULL AND (w.status NOT IN ('CLOSED','CANCELLED') OR w.opened_at > now() - interval '180 days')""")
    if "works" in want:
        out["works"] = db.fetch_all("SELECT code, name, kind, latitude, longitude FROM ops_works WHERE latitude IS NOT NULL")
    return out
