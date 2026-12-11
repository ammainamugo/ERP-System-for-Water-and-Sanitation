"""Schemes, zones and routes, kept under Settings.

zone_map (zone -> scheme, report group) is the mapping every report already uses; routes (cis_schemes) hang off a
zone and take its scheme. Accounts, applications and surveys may only use defined routes.
"""
from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, plain


def seed():
    """Routes already on the accounts (or in the billing listings) become defined routes under their zone."""
    if not db.fetch_one("SELECT 1 FROM cis_schemes LIMIT 1"):
        db.execute("""INSERT INTO cis_schemes (scheme, zone, route)
                      SELECT DISTINCT coalesce(z.scheme, 'UNMAPPED'), a.zone, a.route FROM cis_accounts a LEFT JOIN zone_map z ON z.zone = a.zone
                      WHERE a.zone IS NOT NULL AND a.route IS NOT NULL ON CONFLICT DO NOTHING""")
    db.execute("""INSERT INTO zone_map (zone, scheme, report_group) SELECT DISTINCT zone, 'UNMAPPED', 'UNMAPPED' FROM cis_schemes
                  WHERE zone NOT IN (SELECT zone FROM zone_map) ON CONFLICT DO NOTHING""")
    db.execute("UPDATE cis_schemes s SET scheme = z.scheme FROM zone_map z WHERE z.zone = s.zone AND s.scheme IS DISTINCT FROM z.scheme")
    db.execute("UPDATE cis_accounts a SET scheme = z.scheme FROM zone_map z WHERE z.zone = a.zone AND a.scheme IS DISTINCT FROM z.scheme")


def tree():
    rows = db.fetch_all("""SELECT s.id, z.scheme, s.zone, s.route, s.description, s.reader, s.active,
                                  (SELECT count(*) FROM cis_accounts a WHERE a.zone=s.zone AND a.route=s.route) accounts
                           FROM cis_schemes s JOIN zone_map z ON z.zone = s.zone ORDER BY z.scheme, s.zone, s.route""")
    zones = db.fetch_all("""SELECT z.zone, z.scheme, z.report_group,
                                   (SELECT count(*) FROM cis_schemes s WHERE s.zone=z.zone) routes,
                                   (SELECT count(*) FROM cis_accounts a WHERE a.zone=z.zone) accounts
                            FROM zone_map z ORDER BY z.scheme, z.zone""")
    out = {}
    for r in rows:
        out.setdefault(r["scheme"], {}).setdefault(r["zone"], []).append(plain(r))
    return {"rows": plain(rows), "zones": plain(zones), "tree": out, "schemes": sorted({z["scheme"] for z in zones})}


def save_zone(body: dict, by):
    by = need_user(by)
    zone = str(body.get("zone") or "").strip().upper()
    scheme = str(body.get("scheme") or "").strip().upper()
    group = str(body.get("report_group") or scheme).strip().upper()
    if not zone or not scheme:
        raise HTTPException(400, "Enter the zone and its scheme")
    old = db.fetch_one("SELECT * FROM zone_map WHERE zone=%s", (zone,))
    db.execute("""INSERT INTO zone_map (zone, scheme, report_group) VALUES (%s,%s,%s)
                  ON CONFLICT (zone) DO UPDATE SET scheme=EXCLUDED.scheme, report_group=EXCLUDED.report_group""", (zone, scheme, group))
    db.execute("UPDATE cis_schemes SET scheme=%s WHERE zone=%s", (scheme, zone))
    db.execute("UPDATE cis_accounts SET scheme=%s WHERE zone=%s", (scheme, zone))
    refdata.invalidate()
    audit("settings", f"zone:{zone}", "SAVE", {"from": dict(old) if old else None, "scheme": scheme, "report_group": group}, by)
    return {"ok": True}


def save(body: dict, by):
    """Add or edit a route. Its scheme comes from its zone."""
    by = need_user(by)
    zone = str(body.get("zone") or "").strip().upper()
    route = str(body.get("route") or "").strip().upper()
    if not zone or not route:
        raise HTTPException(400, "Enter the zone and the route")
    if body.get("reader"):                       # v4.12: only an active user can be the route's reader (unchanged values pass)
        was = (db.fetch_one("SELECT reader FROM cis_schemes WHERE id=%s", (body["id"],)) or {}).get("reader") if body.get("id") else None
        if (was or "").lower() != str(body["reader"]).lower():
            from ..auth.workload import require_active
            require_active(body["reader"], "meter reader")
    scheme = refdata.scheme_of(zone) or (db.fetch_one("SELECT scheme FROM zone_map WHERE zone=%s", (zone,)) or {}).get("scheme")
    if not scheme:
        raise HTTPException(400, f"Zone {zone} is not defined: add it (with its scheme) first")
    if body.get("id"):
        old = db.fetch_one("SELECT * FROM cis_schemes WHERE id=%s", (body["id"],))
        if not old:
            raise HTTPException(404, "Route not found")
        if (old["zone"], old["route"]) != (zone, route) and db.fetch_one("SELECT 1 FROM cis_schemes WHERE zone=%s AND route=%s AND id<>%s", (zone, route, body["id"])):
            raise HTTPException(400, "This route already exists in that zone")
        db.execute("UPDATE cis_schemes SET scheme=%s, zone=%s, route=%s, description=%s, reader=%s, active=%s WHERE id=%s",
                   (scheme, zone, route, body.get("description"), body.get("reader") or None, body.get("active", True), body["id"]))
        if (old["zone"], old["route"]) != (zone, route):
            db.execute("UPDATE cis_accounts SET scheme=%s, zone=%s, route=%s WHERE zone=%s AND route=%s", (scheme, zone, route, old["zone"], old["route"]))
            audit("settings", f"route:{zone}/{route}", "MOVE", {"from": [old["zone"], old["route"]]}, by)
    else:
        if db.fetch_one("SELECT 1 FROM cis_schemes WHERE zone=%s AND route=%s", (zone, route)):
            raise HTTPException(400, "This route already exists")
        db.execute("INSERT INTO cis_schemes (scheme, zone, route, description, reader) VALUES (%s,%s,%s,%s,%s)",
                   (scheme, zone, route, body.get("description"), body.get("reader") or None))
    audit("settings", f"route:{zone}/{route}", "SAVE", body, by)
    return {"ok": True}


def check(scheme, zone, route):
    """A location given for an account, application or survey must be a defined, active route. Returns its scheme."""
    if not (zone and route):
        return refdata.scheme_of(zone) if zone else None
    r = db.fetch_one("SELECT z.scheme FROM cis_schemes s JOIN zone_map z ON z.zone=s.zone WHERE s.zone=%s AND s.route=%s AND s.active", (zone, route))
    if not r:
        raise HTTPException(400, f"{zone} / {route} is not a defined route: add it under Settings → Schemes, zones & routes")
    if scheme and r["scheme"] != scheme:
        raise HTTPException(400, f"Zone {zone} belongs to scheme {r['scheme']}, not {scheme}")
    return r["scheme"]
