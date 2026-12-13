"""The register: classes (the accounting policy of each kind of asset), locations, assets and components, the values of an
asset at any date (the sum of its events), transfers, maintenance history and the link of network assets to their GIS feature.

Values are never stored on the asset: every change (acquisition, depreciation, revaluation, impairment, disposal) is an event
that names the ledger posting it made, so the register can be tested against the ledger line by line and at any date."""
from __future__ import annotations

import json
import math
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from ..gl import coa
from . import common as C

dms.record("FA_ASSET", "Fixed asset", ("fixed_assets", "view"), path=lambda r: f"/finance/fixed-assets?tab=register&a={r}")
METHODS = {"SL": "Straight line", "RB": "Reducing balance", "NONE": "Not depreciated"}
CONVENTIONS = {"DAILY": "Days in service in the first month", "FULL_MONTH": "A full month in the month it comes into use",
               "NEXT_MONTH": "From the month after it comes into use", "HALF_MONTH": "A full month if in use by the 15th, else from the next month"}
EDITABLE = ("name", "description", "serial_no", "make_model", "custodian", "gis_layer", "gis_feature_id", "latitude", "longitude", "supplier")
PLACE = ("location_code", "custodian", "department", "scheme", "zone", "project", "fund")


# ------------------------------------------------------------------------------------------------ classes and locations
def classes(active_only: bool = False) -> list[dict]:
    return db.fetch_all("SELECT * FROM fa_classes" + (" WHERE active" if active_only else "") + " ORDER BY category, code")


def cls(code: str) -> dict:
    c = db.fetch_one("SELECT * FROM fa_classes WHERE code=%s", (code,))
    if not c:
        raise HTTPException(404, f"No asset class {code}")
    return c


def save_class(body: dict, by) -> dict:
    by = C.user(by)
    code = str(body.get("code") or "").strip().upper()
    if not code or not str(body.get("name") or "").strip():
        raise HTTPException(400, "Code and name")
    m = (body.get("method") or "SL").upper()
    if m not in METHODS:
        raise HTTPException(400, "Method: SL, RB or NONE")
    life = int(body["life_months"]) if body.get("life_months") not in (None, "") else None
    rate = Decimal(str(body["rate_pct"])) if body.get("rate_pct") not in (None, "") else None
    if m == "SL" and not (life and 1 <= life <= 1200):
        raise HTTPException(400, "Straight line needs a useful life in months (1–1200)")
    if m == "RB" and not (rate and 0 < rate < 100):
        raise HTTPException(400, "Reducing balance needs a rate between 0 and 100 % a year")
    conv = (body.get("convention") or "NEXT_MONTH").upper()
    if conv not in CONVENTIONS:
        raise HTTPException(400, f"Convention: {', '.join(CONVENTIONS)}")
    for k in ("cost_account", "accdep_account", "expense_account"):
        if coa.account(str(body.get(k) or ""))["kind"] != "POSTING":
            raise HTTPException(400, f"{k.replace('_', ' ')}: not a posting account")
    used = db.fetch_one("SELECT count(*) n FROM fa_assets WHERE class_code=%s", (code,))["n"]
    old = db.fetch_one("SELECT * FROM fa_classes WHERE code=%s", (code,))
    if old and used and (old["cost_account"], old["accdep_account"]) != (body["cost_account"], body["accdep_account"]):
        raise HTTPException(409, f"{used} asset(s) of {code} are carried on {old['cost_account']} / {old['accdep_account']}: the accounts of a class in use do not change")
    db.execute("""INSERT INTO fa_classes (code, name, category, method, life_months, rate_pct, residual_pct, convention, cost_account, accdep_account,
                                          expense_account, network, threshold, policy, active, updated_by)
                  VALUES (%(code)s,%(name)s,%(category)s,%(method)s,%(life)s,%(rate)s,%(res)s,%(conv)s,%(cost)s,%(acc)s,%(exp)s,%(net)s,%(thr)s,%(pol)s,%(act)s,%(by)s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, category=EXCLUDED.category, method=EXCLUDED.method, life_months=EXCLUDED.life_months,
                      rate_pct=EXCLUDED.rate_pct, residual_pct=EXCLUDED.residual_pct, convention=EXCLUDED.convention, cost_account=EXCLUDED.cost_account,
                      accdep_account=EXCLUDED.accdep_account, expense_account=EXCLUDED.expense_account, network=EXCLUDED.network, threshold=EXCLUDED.threshold,
                      policy=EXCLUDED.policy, active=EXCLUDED.active, updated_by=EXCLUDED.updated_by, updated_at=now()""",
               {"code": code, "name": body["name"].strip(), "category": (body.get("category") or body["name"]).strip(), "method": m, "life": life, "rate": rate,
                "res": Decimal(str(body.get("residual_pct") or 0)), "conv": conv, "cost": body["cost_account"], "acc": body["accdep_account"],
                "exp": body["expense_account"], "net": bool(body.get("network")), "thr": Decimal(str(body.get("threshold") or 0)), "pol": body.get("policy"),
                "act": body.get("active", True) is not False, "by": by})
    return cls(code)


def locations() -> list[dict]:
    return db.fetch_all("""SELECT l.*, (SELECT count(*) FROM fa_assets a WHERE a.location_code=l.code AND a.status='ACTIVE') assets
                           FROM fa_locations l ORDER BY l.name""")


def save_location(body: dict, by) -> dict:
    C.user(by)
    code = str(body.get("code") or "").strip().upper()
    if not code or not str(body.get("name") or "").strip():
        raise HTTPException(400, "Code and name")
    db.execute("""INSERT INTO fa_locations (code, name, scheme, zone, latitude, longitude, active) VALUES (%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, scheme=EXCLUDED.scheme, zone=EXCLUDED.zone, latitude=EXCLUDED.latitude,
                      longitude=EXCLUDED.longitude, active=EXCLUDED.active""",
               (code, body["name"].strip(), body.get("scheme"), body.get("zone"), body.get("latitude") or None, body.get("longitude") or None,
                body.get("active", True) is not False))
    return db.fetch_one("SELECT * FROM fa_locations WHERE code=%s", (code,))


# ------------------------------------------------------------------------------------------------ values
ZERO = {"cost": Decimal(0), "accdep": Decimal(0), "impairment": Decimal(0), "reserve": Decimal(0), "months": Decimal(0)}


def values(ids: list[int] | None = None, as_at: date | None = None, cur=None, exclude_run: int | None = None) -> dict[int, dict]:
    """{asset_id: {cost, accdep, impairment, reserve, months, carrying, dep_through}} as at the end of the day."""
    sql = """SELECT asset_id, sum(cost) cost, sum(accdep) accdep, sum(impairment) impairment, sum(reserve) reserve, sum(months) months,
                    max(CASE WHEN kind IN ('DEPRECIATE', 'OPENING') THEN date_trunc('month', event_date)::date END) dep_through,
                    sum(CASE WHEN kind IN ('REVALUE', 'IMPAIR', 'IMPAIR_REVERSE') THEN coalesce((detail->>'pl')::numeric, 0) ELSE 0 END) pl
             FROM fa_events WHERE status='POSTED' AND (%(ids)s::bigint[] IS NULL OR asset_id = ANY(%(ids)s))
               AND (%(d)s::date IS NULL OR event_date <= %(d)s) AND (%(run)s::bigint IS NULL OR run_id IS DISTINCT FROM %(run)s)
             GROUP BY asset_id"""
    args = {"ids": ids, "d": as_at, "run": exclude_run}
    if cur is not None:
        cur.execute(sql, args)
        rows = cur.fetchall()
    else:
        rows = db.fetch_all(sql, args)
    out = {}
    for r in rows:
        v = {k: C.d(r[k]) for k in ("cost", "accdep", "impairment", "reserve")}
        v["months"] = Decimal(str(r["months"] or 0))
        v["carrying"] = v["cost"] - v["accdep"] - v["impairment"]
        v["dep_through"] = r["dep_through"]
        v["pl"] = C.d(r["pl"])             # revaluation / impairment losses (+) and their reversals (−) taken to surplus or deficit
        out[r["asset_id"]] = v
    return out


def value(asset_id: int, as_at: date | None = None) -> dict:
    return values([asset_id], as_at).get(asset_id) or {**ZERO, "carrying": Decimal(0), "dep_through": None, "pl": Decimal(0)}


def age(a: dict, on: date | None = None) -> str:
    start = a.get("in_service_on") or a.get("acquired_on")
    if not start:
        return ""
    on = on or date.today()
    m = C.months_between(start, on) - (1 if on.day < start.day else 0)
    return f"{m // 12} y {m % 12} m" if m >= 12 else f"{max(m, 0)} m"


# ------------------------------------------------------------------------------------------------ assets
def _no(conn=None) -> str:
    sql = "SELECT nextval('fa_asset_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"FA-{n:06d}"


def get(ref) -> dict:
    """By id or by asset number / tag (a QR code may hold a link ending ?asset=FA-000123)."""
    s = str(ref).strip()
    if "asset=" in s:
        s = s.split("asset=", 1)[1].split("&")[0]
    a = db.fetch_one("""SELECT a.*, c.name class_name, c.category, c.network, c.cost_account, c.accdep_account, c.expense_account, l.name location_name,
                               p.asset_no parent_no, p.name parent_name
                        FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code LEFT JOIN fa_locations l ON l.code=a.location_code
                        LEFT JOIN fa_assets p ON p.id=a.parent_id
                        WHERE """ + ("a.id=%s" if s.isdigit() else "upper(a.asset_no)=upper(%s)"), (int(s) if s.isdigit() else s,))
    if not a:
        raise HTTPException(404, f"No asset {s}")
    return a


def card(ref, as_at: date | None = None) -> dict:
    """Everything about one asset: its values, components, history, maintenance, verifications and documents."""
    a = get(ref)
    ids = [a["id"]]
    comps = db.fetch_all("SELECT id, asset_no, name, class_code, status FROM fa_assets WHERE parent_id=%s ORDER BY asset_no", (a["id"],))
    if a["is_group"]:
        ids = [c["id"] for c in comps]
    vals = values(ids, as_at)
    v = {k: sum((vals[i][k] for i in vals), Decimal(0)) for k in ("cost", "accdep", "impairment", "reserve", "carrying")}
    for c in comps:
        c.update({k: vals.get(c["id"], {}).get(k, Decimal(0)) for k in ("cost", "carrying")})
    events = db.fetch_all("""SELECT e.*, x.asset_no FROM fa_events e JOIN fa_assets x ON x.id=e.asset_id WHERE e.asset_id = ANY(%s)
                             ORDER BY e.event_date, e.id""", (ids + [a["id"]],))
    maint = db.fetch_all("SELECT * FROM fa_maintenance WHERE asset_id = ANY(%s) ORDER BY done_on DESC, id DESC", ([a["id"]] + ids,))
    seen = db.fetch_all("""SELECT l.*, c.count_no, c.name count_name FROM fa_count_lines l JOIN fa_counts c ON c.id=l.count_id
                           WHERE l.asset_id=%s AND l.result='FOUND' ORDER BY l.scanned_at DESC LIMIT 10""", (a["id"],))
    reqs = db.fetch_all("SELECT * FROM fa_requests WHERE asset_id=%s ORDER BY id DESC", (a["id"],))
    gis = db.fetch_one("SELECT * FROM fa_gis_features WHERE layer=%s AND feature_id=%s", (a["gis_layer"], a["gis_feature_id"])) if a["gis_feature_id"] else None
    return {"asset": a, "values": v, "age": age(a), "components": comps, "events": events, "maintenance": maint, "verifications": seen,
            "requests": reqs, "gis": gis, "documents": dms.count("FA_ASSET", a["asset_no"]),
            "maintenance_cost": sum((Decimal(str(m["cost"] or 0)) for m in maint), Decimal(0))}


def listing(q: str = "", class_code: str = "", location: str = "", status: str = "ACTIVE", department: str = "", category: str = "",
            as_at: date | None = None, network: str = "", limit: int = 2000) -> list[dict]:
    w, a = ["NOT a.is_group"], []
    if status:
        w.append("a.status=%s"); a.append(status)
    if class_code:
        w.append("a.class_code=%s"); a.append(class_code)
    if category:
        w.append("c.category=%s"); a.append(category)
    if location:
        w.append("a.location_code=%s"); a.append(location)
    if department:
        w.append("a.department=%s"); a.append(department)
    if network == "unlinked":
        w.append("c.network AND a.gis_feature_id IS NULL AND NOT a.is_group")
    if q:
        w.append("(a.asset_no ILIKE %s OR a.name ILIKE %s OR a.serial_no ILIKE %s OR a.source_ref ILIKE %s OR a.gis_feature_id ILIKE %s)"); a += [f"%{q}%"] * 5
    rows = db.fetch_all(f"""SELECT a.id, a.asset_no, a.name, a.class_code, c.name class_name, c.category, a.parent_id, a.is_group, a.location_code, l.name location_name,
                                   a.custodian, a.department, a.scheme, a.zone, a.acquired_on, a.in_service_on, a.status, a.condition, a.serial_no,
                                   a.gis_feature_id, a.latitude, a.longitude, a.last_seen_at, a.source, a.source_ref, p.asset_no parent_no
                            FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code LEFT JOIN fa_locations l ON l.code=a.location_code
                            LEFT JOIN fa_assets p ON p.id=a.parent_id
                            WHERE {' AND '.join('(' + x + ')' for x in w)} ORDER BY a.asset_no LIMIT %s""", a + [limit])
    vals = values([r["id"] for r in rows], as_at)
    for r in rows:
        v = vals.get(r["id"]) or {**ZERO, "carrying": Decimal(0)}
        r.update({k: v[k] for k in ("cost", "accdep", "impairment", "carrying")})
        r["age"] = age(r, as_at)
    return rows


def create(conn, body: dict, by: str, source: str, source_ref: str | None = None, parent_id: int | None = None, is_group: bool = False,
           cost=None) -> dict:
    """A new asset (no value yet: the caller adds its first event). Policy fields default from the class; the residual value
    from the class's residual % of the cost."""
    c = cls(body.get("class_code") or "")
    if not c["active"]:
        raise HTTPException(409, f"Class {c['code']} is closed")
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name the asset")
    loc = body.get("location_code") or None
    if loc and not db.fetch_one("SELECT 1 FROM fa_locations WHERE code=%s", (loc,)):
        raise HTTPException(400, f"No location {loc}")
    acq = C.as_date(body.get("acquired_on"), date.today())
    ins = C.as_date(body.get("in_service_on"), acq)
    if ins < acq:
        raise HTTPException(400, "It cannot come into use before it was acquired")
    life = int(body["life_months"]) if body.get("life_months") not in (None, "") else c["life_months"]
    rate = Decimal(str(body["rate_pct"])) if body.get("rate_pct") not in (None, "") else c["rate_pct"]
    row = conn.execute("""INSERT INTO fa_assets (asset_no, name, description, class_code, parent_id, is_group, serial_no, make_model, location_code, custodian,
                                                 department, scheme, zone, project, fund, latitude, longitude, gis_layer, gis_feature_id, acquired_on, in_service_on,
                                                 life_months, rate_pct, residual, method, convention, supplier, source, source_ref, created_by)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, asset_no""",
                       (body.get("asset_no") or _no(conn), name[:200], body.get("description"), c["code"], parent_id, is_group, body.get("serial_no") or None,
                        body.get("make_model"), loc, body.get("custodian") or None, body.get("department") or None, body.get("scheme") or None,
                        body.get("zone") or None, body.get("project") or None, body.get("fund") or None, body.get("latitude") or None,
                        body.get("longitude") or None, body.get("gis_layer") or None, body.get("gis_feature_id") or None, acq, ins, life, rate,
                        C.d(body["residual"]) if body.get("residual") not in (None, "") else C.d(Decimal(str(cost or 0)) * Decimal(str(c["residual_pct"] or 0)) / 100),
                        c["method"], c["convention"], body.get("supplier"), source, source_ref, by)).fetchone()
    return {"id": row[0], "asset_no": row[1]}


def event(conn, asset_id: int, kind: str, on: date, by: str, cost=0, accdep=0, impairment=0, reserve=0, months=0, detail=None,
          posting_id=None, run_id=None) -> int:
    return conn.execute("""INSERT INTO fa_events (asset_id, kind, event_date, cost, accdep, impairment, reserve, months, detail, posting_id, run_id, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (asset_id, kind, on, C.d(cost), C.d(accdep), C.d(impairment), C.d(reserve), months, json.dumps(detail, default=str) if detail else None,
                         posting_id, run_id, by)).fetchone()[0]


def edit(ref, body: dict, by) -> dict:
    by = C.user(by)
    a = get(ref)
    sets = {k: (body[k] if body[k] not in ("",) else None) for k in EDITABLE if k in body}
    if "residual" in body or "life_months" in body:
        if db.fetch_one("SELECT 1 FROM fa_events WHERE asset_id=%s AND kind='DEPRECIATE' AND status='POSTED' LIMIT 1", (a["id"],)) and "reason" not in body:
            raise HTTPException(400, "A change of estimate (useful life or residual value) on an asset already depreciated needs a reason")
        if "residual" in body:
            sets["residual"] = C.d(body["residual"])
        if "life_months" in body:
            used = value(a["id"])["months"]
            life = int(body["life_months"])
            if life <= used:
                raise HTTPException(400, f"{used:.1f} months are already used: the life must be longer")
            sets["life_months"] = life
    if not sets:
        return get(a["id"])
    with db.connect() as c:
        c.execute("UPDATE fa_assets SET " + ", ".join(f"{k}=%s" for k in sets) + " WHERE id=%s", list(sets.values()) + [a["id"]])
        if "residual" in sets or "life_months" in sets:
            event(c, a["id"], "TRANSFER", date.today(), by, detail={"estimate": {k: sets.get(k) for k in ("residual", "life_months") if k in sets},
                                                                       "was": {"residual": a["residual"], "life_months": a["life_months"]}, "reason": body.get("reason")})
    return get(a["id"])


def transfer(ref, body: dict, by) -> dict:
    """Move an asset (and its components) to another location, custodian or cost centre. Its depreciation follows it from
    the next run; the history keeps where it was."""
    by = C.user(by)
    a = get(ref)
    if a["status"] != "ACTIVE":
        raise HTTPException(409, f"{a['asset_no']} is {a['status'].lower()}")
    new = {k: (body.get(k) or None) for k in PLACE if k in body}
    if new.get("location_code") and not db.fetch_one("SELECT 1 FROM fa_locations WHERE code=%s", (new["location_code"],)):
        raise HTTPException(400, f"No location {new['location_code']}")
    changed = {k: v for k, v in new.items() if v != a[k]}
    if not changed:
        raise HTTPException(400, "Nothing changes")
    on = C.as_date(body.get("on"), date.today())
    with db.connect() as c:
        ids = [a["id"]] + [r[0] for r in c.execute("SELECT id FROM fa_assets WHERE parent_id=%s AND status='ACTIVE'", (a["id"],)).fetchall()]
        for i in ids:
            old = c.execute("SELECT " + ", ".join(changed) + " FROM fa_assets WHERE id=%s", (i,)).fetchone()
            c.execute("UPDATE fa_assets SET " + ", ".join(f"{k}=%s" for k in changed) + " WHERE id=%s", list(changed.values()) + [i])
            event(c, i, "TRANSFER", on, by, detail={"from": dict(zip(changed, old)), "to": changed, "note": body.get("note")})
    return get(a["id"])


# ------------------------------------------------------------------------------------------------ maintenance
MAINT = ("PREVENTIVE", "CORRECTIVE", "INSPECTION", "BREAKDOWN", "OVERHAUL")


def record_maintenance(ref, body: dict, by, source: str = "MANUAL") -> dict:
    """A maintenance or inspection on an asset (the operations module records its work orders here)."""
    by = C.user(by)
    a = get(ref)
    kind = (body.get("kind") or "CORRECTIVE").upper()
    if kind not in MAINT:
        raise HTTPException(400, f"Kind: {', '.join(MAINT)}")
    if not str(body.get("description") or "").strip():
        raise HTTPException(400, "Say what was done")
    r = db.fetch_one("""INSERT INTO fa_maintenance (asset_id, done_on, kind, description, cost, downtime_hours, ref, source, created_by)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (asset_id, source, ref) WHERE ref IS NOT NULL DO UPDATE SET
                            done_on=EXCLUDED.done_on, kind=EXCLUDED.kind, description=EXCLUDED.description, cost=EXCLUDED.cost,
                            downtime_hours=EXCLUDED.downtime_hours RETURNING *""",
                     (a["id"], C.as_date(body.get("done_on"), date.today()), kind, body["description"].strip()[:500], C.d(body.get("cost") or 0),
                      body.get("downtime_hours") or None, body.get("ref") or None, source, by))
    return r


# ------------------------------------------------------------------------------------------------ GIS
def _hav(a, b) -> float:
    (x1, y1), (x2, y2) = a, b
    p1, p2 = math.radians(y1), math.radians(y2)
    dp, dl = p2 - p1, math.radians(x2 - x1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def distance_m(lat1, lon1, lat2, lon2) -> float:
    return _hav((float(lon1), float(lat1)), (float(lon2), float(lat2)))


def _geom(g: dict) -> tuple[str, float | None, float | None, float | None]:
    """Geometry type, a representative point (midpoint of a line, centroid of the vertices otherwise) and the length of lines."""
    t, cs = g.get("type"), g.get("coordinates")
    lines = []
    if t == "Point":
        return t, cs[1], cs[0], None
    if t == "LineString":
        lines = [cs]
    elif t == "MultiLineString":
        lines = cs
    elif t == "Polygon":
        pts = cs[0]
        return t, sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts), None
    elif t == "MultiPolygon":
        pts = [p for poly in cs for p in poly[0]]
        return t, sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts), None
    elif t == "MultiPoint":
        return t, sum(p[1] for p in cs) / len(cs), sum(p[0] for p in cs) / len(cs), None
    else:
        return t or "?", None, None, None
    length = sum(_hav(ln[i], ln[i + 1]) for ln in lines for i in range(len(ln) - 1))
    ln = max(lines, key=len)
    mid = ln[len(ln) // 2]
    return t, mid[1], mid[0], round(length, 1)


def import_gis(raw: bytes, layer: str, id_field: str, by) -> dict:
    """A GeoJSON layer exported from the GIS (pipes, valves, pumps …): its features are kept so each network asset can be linked
    to its feature, takes its position from it, and the two registers can be compared."""
    by = C.user(by)
    layer = (layer or "").strip()
    if not layer or not id_field:
        raise HTTPException(400, "Name the layer and the attribute holding the feature id")
    try:
        gj = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(400, "Not a GeoJSON file") from None
    feats = gj.get("features") if isinstance(gj, dict) else None
    if not isinstance(feats, list):
        raise HTTPException(400, "A GeoJSON FeatureCollection is needed")
    n, missing = 0, 0
    with db.connect() as c:
        for f in feats:
            props = f.get("properties") or {}
            fid = props.get(id_field, f.get("id"))
            if fid in (None, ""):
                missing += 1
                continue
            t, lat, lon, length = _geom(f.get("geometry") or {})
            c.execute("""INSERT INTO fa_gis_features (layer, feature_id, geometry, latitude, longitude, length_m, props, imported_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (layer, feature_id) DO UPDATE SET geometry=EXCLUDED.geometry, latitude=EXCLUDED.latitude, longitude=EXCLUDED.longitude,
                             length_m=EXCLUDED.length_m, props=EXCLUDED.props, imported_by=EXCLUDED.imported_by, imported_at=now()""",
                      (layer, str(fid), t, lat, lon, length, json.dumps(props, default=str), by))
            n += 1
        # assets already linked take the feature's position when they have none
        placed = c.execute("""UPDATE fa_assets a SET latitude=g.latitude, longitude=g.longitude FROM fa_gis_features g
                              WHERE g.layer=a.gis_layer AND g.feature_id=a.gis_feature_id AND a.latitude IS NULL AND g.latitude IS NOT NULL""").rowcount
    return {"layer": layer, "features": n, "without_id": missing, "positioned": placed, **gis_status(layer)}


def gis_status(layer: str | None = None) -> dict:
    w = "WHERE g.layer=%s" if layer else ""
    a = (layer,) if layer else ()
    unlinked = db.fetch_all(f"""SELECT g.layer, g.feature_id, g.geometry, g.length_m, g.latitude, g.longitude, g.props FROM fa_gis_features g {w}
                                {'AND' if layer else 'WHERE'} NOT EXISTS (SELECT 1 FROM fa_assets x WHERE x.gis_layer=g.layer AND x.gis_feature_id=g.feature_id AND x.status='ACTIVE')
                                ORDER BY g.layer, g.feature_id LIMIT 500""", a)
    layers = db.fetch_all("""SELECT g.layer, count(*) features, count(x.id) linked, coalesce(sum(g.length_m), 0) length_m FROM fa_gis_features g
                             LEFT JOIN fa_assets x ON x.gis_layer=g.layer AND x.gis_feature_id=g.feature_id AND x.status='ACTIVE' GROUP BY 1 ORDER BY 1""")
    no_feature = db.fetch_all("""SELECT a.asset_no, a.name, a.class_code, a.gis_layer, a.gis_feature_id FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code
                                 WHERE c.network AND a.status='ACTIVE' AND NOT a.is_group AND (a.gis_feature_id IS NULL OR NOT EXISTS
                                     (SELECT 1 FROM fa_gis_features g WHERE g.layer=a.gis_layer AND g.feature_id=a.gis_feature_id)) ORDER BY a.asset_no LIMIT 500""")
    return {"layers": layers, "features_without_asset": unlinked, "assets_without_feature": no_feature}


def link_gis(ref, layer: str, feature_id: str, by) -> dict:
    by = C.user(by)
    a = get(ref)
    g = db.fetch_one("SELECT * FROM fa_gis_features WHERE layer=%s AND feature_id=%s", (layer, str(feature_id)))
    if not g:
        raise HTTPException(404, f"No feature {feature_id} in layer {layer} (import the layer first)")
    other = db.fetch_one("SELECT asset_no FROM fa_assets WHERE gis_layer=%s AND gis_feature_id=%s AND status='ACTIVE' AND id<>%s", (layer, str(feature_id), a["id"]))
    if other:
        raise HTTPException(409, f"Feature {feature_id} is already {other['asset_no']}")
    with db.connect() as c:
        c.execute("UPDATE fa_assets SET gis_layer=%s, gis_feature_id=%s, latitude=coalesce(latitude, %s), longitude=coalesce(longitude, %s) WHERE id=%s",
                  (layer, str(feature_id), g["latitude"], g["longitude"], a["id"]))
        event(c, a["id"], "TRANSFER", date.today(), by, detail={"gis": {"layer": layer, "feature_id": str(feature_id)}})
    return get(a["id"])


def map_points(class_code: str = "", category: str = "") -> list[dict]:
    w, args = ["a.status='ACTIVE'", "a.latitude IS NOT NULL", "NOT a.is_group"], []
    if class_code:
        w.append("a.class_code=%s"); args.append(class_code)
    if category:
        w.append("c.category=%s"); args.append(category)
    rows = db.fetch_all(f"""SELECT a.id, a.asset_no, a.name, a.class_code, c.category, a.latitude, a.longitude, a.condition, a.gis_feature_id, a.last_seen_at
                            FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code WHERE {' AND '.join(w)} LIMIT 20000""", args)
    vals = values([r["id"] for r in rows])
    for r in rows:
        r["carrying"] = vals.get(r["id"], {}).get("carrying", Decimal(0))
    return rows


def touch_seen(asset_id: int, by: str, condition: str | None, lat=None, lon=None, accuracy=None, conn=None):
    """A verification: last seen, condition, and the first good GPS fix becomes the asset's position."""
    fix = C.setting("gps_fix_accuracy_m")
    sql = """UPDATE fa_assets SET last_seen_at=now(), last_seen_by=%s, condition=coalesce(%s, condition),
                 latitude=CASE WHEN latitude IS NULL AND %s::numeric IS NOT NULL AND coalesce(%s::numeric, 9999) <= %s THEN %s ELSE latitude END,
                 longitude=CASE WHEN longitude IS NULL AND %s::numeric IS NOT NULL AND coalesce(%s::numeric, 9999) <= %s THEN %s ELSE longitude END
             WHERE id=%s"""
    args = (by, condition, lat, accuracy, fix, lat, lon, accuracy, fix, lon, asset_id)
    (conn.execute(sql, args) if conn is not None else db.execute(sql, args))


def depreciation_between(asset_no: str, d0, d1) -> Decimal:
    """v4.30: the depreciation posted for one asset in a period (the fleet adds it to a vehicle's cost per km)."""
    r = db.fetch_one("""SELECT coalesce(sum(e.accdep), 0) d FROM fa_events e JOIN fa_assets a ON a.id=e.asset_id
                        WHERE upper(a.asset_no)=upper(%s) AND e.kind='DEPRECIATE' AND e.status='POSTED' AND e.event_date BETWEEN %s AND %s""",
                     (asset_no, d0, d1))
    return Decimal(str(r["d"] or 0))


def plain_dt(x):
    return x.isoformat() if isinstance(x, (date, datetime)) else x
