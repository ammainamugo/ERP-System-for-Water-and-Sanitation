"""CRM tickets raised by meter reading (v4.12).

Readings that need someone on site raise a CRM ticket, assigned to the plumber in charge of the account's route
(Settings → Meter reading → Route plumbers; zone and default fall-backs). One open ticket per account and kind: a later
month finds the open one instead of raising another.

    INVESTIGATE  first month a meter could not be read (gate locked, covered, not seen, no water, ...)
    DISCONNECT   still not read in the escalation month (default the 4th): verify on site, and disconnect from the
                 main if nothing is resolved
    NO_METER     no meter on site: disconnect from the main, or fit a meter (billed on average meanwhile)
    CUTOFF_USE   water used on an account that is cut off
"""
import logging

from fastapi import HTTPException

from .. import db
from .common import need_user, save_setting, setting

log = logging.getLogger(__name__)

# kind -> (CRM sub-category code, name, priority, what the plumber is asked to do)
KINDS = {
    "INVESTIGATE": ("MTR-READ-INV", "Meter not read: field investigation", "P3",
                    "The meter could not be read ({reason}). Visit, find out why and get it read (or record what blocks access)."),
    "DISCONNECT": ("MTR-READ-DISC", "Meter not read for months: verify / disconnect", "P2",
                   "The meter has not been read for {n} months running ({reason}). Verify on site; if it cannot be resolved, "
                   "disconnect the service from the main."),
    "NO_METER": ("MTR-NONE-DISC", "No meter: disconnect from main or replace meter", "P2",
                 "No meter on site ({n} month(s)); billed on average meanwhile. Disconnect from the main, or fit a meter and record its reading."),
    "CUTOFF_USE": ("MTR-CUTOFF-USE", "Water used while cut off", "P2",
                   "The account is cut off but the meter moved {m3} m³. Check the disconnection and for an illegal reconnection."),
}
_READY = False


def ensure_categories():
    """The four sub-categories under Meter (MTR), added once to an existing CRM set-up (kept as edited afterwards)."""
    global _READY
    if _READY:
        return
    parent = db.fetch_one("SELECT id, sort FROM crm.category WHERE code='MTR' AND parent_id IS NULL")
    if parent:
        with db.connect() as c:
            for i, (kind, (code, name, prio, _)) in enumerate(KINDS.items()):
                c.execute("""INSERT INTO crm.category (code, name, parent_id, public_name, default_priority, default_dept, sla_code,
                                 requires_dispatch, restricted, required_docs, fields, stages, auto_events, icon, sort)
                             VALUES (%s,%s,%s,%s,%s,'METER','F3D',TRUE,FALSE,'{}','[]','[]','{}','meter',%s)
                             ON CONFLICT (code) DO NOTHING""",
                          (code, name, parent["id"], "Meter visit", prio, int(parent["sort"] or 0) + 50 + i))
        _READY = True


# ------------------------------------------------------------------ route -> plumber
def plumbers() -> dict:
    s = setting("route_plumbers") or {}
    return {"routes": s.get("routes") or {}, "zones": s.get("zones") or {}, "default": s.get("default") or None}


def save_plumbers(body: dict, by: str | None) -> dict:
    by = need_user(by)
    clean = {"routes": {}, "zones": {}, "default": (body.get("default") or "").strip() or None}
    for key in ("routes", "zones"):
        for k, v in (body.get(key) or {}).items():
            v = (v or "").strip()
            if k and v:
                clean[key][str(k).strip()] = v
    users = {u for u in [clean["default"], *clean["routes"].values(), *clean["zones"].values()] if u}
    if users:
        from ..auth.workload import ACTIVE_SQL
        known = {r["u"] for r in db.fetch_all(f"SELECT lower(u.username) u FROM sys_users u WHERE {ACTIVE_SQL} AND lower(u.username) = ANY(%s)",
                                              ([u.lower() for u in users],))}
        bad = sorted(u for u in users if u.lower() not in known)
        if bad:
            raise HTTPException(400, "No active user: " + ", ".join(bad))
    save_setting("route_plumbers", clean, by)              # audited there
    return plumbers()


def plumber_for(route: str | None, zone: str | None) -> str | None:
    p = plumbers()
    return p["routes"].get(route or "") or p["zones"].get(zone or "") or p["default"]


def route_table() -> dict:
    """Every route with its zone, meters and the plumber in charge (for the Settings screen)."""
    p = plumbers()
    rows = db.fetch_all("""SELECT route, min(zone) zone, count(*) accounts FROM cis_accounts WHERE route IS NOT NULL AND route <> ''
                           GROUP BY route ORDER BY min(zone), route""")
    for r in rows:
        r["plumber"] = p["routes"].get(r["route"])
        r["effective"] = plumber_for(r["route"], r["zone"])
    users = db.fetch_all("""SELECT u.username, u.full_name, p.name profile FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id
                            WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) ORDER BY u.full_name, u.username""")
    return {**p, "rows": rows, "users": users}


# ------------------------------------------------------------------ raise
def open_ticket(acc_no: str, kind: str) -> str | None:
    from ..crm.setup import OPEN
    code = KINDS[kind][0]
    r = db.fetch_one("""SELECT t.ref FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id
                        WHERE t.acc_no=%s AND s.code=%s AND t.status = ANY(%s) ORDER BY t.id DESC LIMIT 1""", (acc_no, code, list(OPEN)))
    return r["ref"] if r else None


def raise_ticket(kind: str, acc: dict, period, reading_id: int | None, reason: str | None, n: int = 1, m3=None) -> dict | None:
    """Raise (or find) the ticket. Never fails the reading: problems are logged and None is returned."""
    try:
        ensure_categories()
        have = open_ticket(acc["acc_no"], kind)
        if have:
            return {"ref": have, "new": False}
        from ..crm import tickets
        code, name, prio, ask = KINDS[kind]
        text = ask.format(reason=(reason or "no reason given").replace("_", " ").lower(), n=n, m3=m3)
        user = plumber_for(acc.get("route"), acc.get("zone"))
        t = tickets.create({"subcategory": code, "acc_no": acc["acc_no"], "short_message": f"{name} ({period:%b %Y})",
                            "detailed_message": text + (f" Reading #{reading_id}." if reading_id else ""), "priority": prio,
                            "assign_to": user, "zone": acc.get("zone"), "kind": "SERVICE",
                            "fields": {"period": period.isoformat(), "reading_id": reading_id, "reason": reason, "months": n}},
                           "system", channel="SYSTEM", strict=False, internal=True)
        return {"ref": t["ref"], "new": True, "assigned_to": t.get("assigned_to")}
    except Exception as e:  # noqa: BLE001 - a CRM problem must not lose the reading
        log.warning("reading ticket %s for %s not raised: %s", kind, acc.get("acc_no"), e)
        return None
