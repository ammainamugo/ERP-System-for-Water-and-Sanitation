"""Work assigned to a person, and handing it over (v4.12).

Only active users can be given work: an account that is disabled, or past its expiry date, never appears in an
assignment list and is refused by every assignment. A user with open work cannot be disabled or deleted: the work is
transferred first (all of it to one person, or each kind to someone else) and the transfer is audited.
"""
from fastapi import HTTPException

from .. import db

# The expiry-aware test for "this person can be given work" (u = sys_users)
ACTIVE_SQL = "u.active AND (u.expires_at IS NULL OR u.expires_at > now())"

_OPEN_CRM = "('NEW','VALIDATED','ASSIGNED','IN_PROGRESS','AWAITING_CUSTOMER','AWAITING_THIRD_PARTY')"
_OPEN_PERIOD = "(SELECT coalesce(min(period), date_trunc('month', now())::date) FROM cis_cycles WHERE status <> 'BILLED')"

# key: (label, table, user column, open condition, reference shown)
SOURCES = {
    "crm_ticket": ("CRM tickets", "crm.ticket", "assigned_to", f"status IN {_OPEN_CRM}", "ref"),
    "crm_task": ("CRM ticket tasks", "crm.task", "assigned_to", "status NOT IN ('DONE','CANCELLED')", "id::text"),
    "field_job": ("Re-reads and ground verifications", "cis_field_jobs", "assigned_to", "status='OPEN'", "kind || ' ' || acc_no"),
    "service": ("Meter servicing", "cis_service_requests", "assigned_to", "status IN ('QUEUED','ASSIGNED')", "acc_no"),
    "meter_job": ("Meter installations", "cis_meter_jobs", "technician", "status IN ('REQUESTED','APPROVED','ISSUED','ASSIGNED')", "job_no"),
    "disconnection": ("Disconnection / reconnection orders", "cis_disconnections", "assigned_to", "status IN ('NOTICE','ORDERED','RECONNECT')", "order_no"),
    "request": ("Customer requests", "cis_requests", "assigned_to", "status IN ('OPEN','IN_PROGRESS','AWAITING_APPROVAL')", "ref"),
    "survey": ("New-connection surveys", "cis_applications", "surveyor",
               "status IN ('SUBMITTED','SURVEY','SURVEYED','QUOTED','PAID','APPROVED','INSTALLING')", "app_no"),
    "sewer": ("Sewer jobs", "cis_sewer_jobs", "crew", "status IN ('PENDING','ASSIGNED')", "job_no"),
    "lead": ("Sales leads", "cis_leads", "assigned_to", "status IN ('NEW','CONTACTED')", "lead_no"),
    "collection": ("Collection cases", "cis_collection_cases", "owner", "status='OPEN'", "acc_no"),
    "recon": ("Bank reconciliation breaks", "cis_recon_breaks", "owner", "status='OPEN'", "ref"),
    "route_book": ("Route books (open and coming months)", "cis_route_books", "reader", f"period >= {_OPEN_PERIOD}", "route || ' ' || to_char(period, 'Mon YYYY')"),
    "route_reader": ("Default reader of routes", "cis_schemes", "reader", "active", "zone || ' / ' || route"),
}


def is_active(username: str | None) -> bool:
    return bool(username) and bool(db.fetch_one(f"SELECT 1 FROM sys_users u WHERE lower(u.username)=lower(%s) AND {ACTIVE_SQL}", (username,)))


def require_active(username: str | None, role: str = "person") -> None:
    """Refuse an assignment to someone disabled, expired or unknown (empty = unassigning, allowed)."""
    if username and not is_active(username):
        raise HTTPException(400, f"{username} is not an active user: choose an active {role}")


def _plumber_routes(username: str) -> list[str]:
    from ..cis.common import setting
    s = setting("route_plumbers") or {}
    u = username.lower()
    out = [f"route {k}" for k, v in (s.get("routes") or {}).items() if (v or "").lower() == u]
    out += [f"zone {k}" for k, v in (s.get("zones") or {}).items() if (v or "").lower() == u]
    if (s.get("default") or "").lower() == u:
        out.append("default plumber")
    return out


def workload(username: str) -> dict:
    """Open work held by a user, by kind (counts and up to 30 references each)."""
    items = []
    for key, (label, table, col, cond, ref) in SOURCES.items():
        try:
            rows = db.fetch_all(f"SELECT {ref} r FROM {table} WHERE lower({col})=lower(%s) AND {cond} ORDER BY 1 LIMIT 31", (username,))
            n = db.fetch_one(f"SELECT count(*) n FROM {table} WHERE lower({col})=lower(%s) AND {cond}", (username,))["n"] if len(rows) > 30 else len(rows)
        except Exception:  # noqa: BLE001 - a module not installed here has no work
            continue
        if n:
            items.append({"key": key, "label": label, "count": n, "refs": [r["r"] for r in rows[:30]]})
    pl = _plumber_routes(username)
    if pl:
        items.append({"key": "plumber", "label": "Plumber in charge (meter-reading tickets)", "count": len(pl), "refs": pl})
    return {"username": username, "items": items, "total": sum(i["count"] for i in items)}


def transfer(username: str, body: dict, by: str) -> dict:
    """Hand the user's open work over: body {to: user for everything, per: {kind: user}} (per wins). Kinds without a target stay."""
    from ..cis.common import audit, save_setting, setting
    default_to = (body.get("to") or "").strip() or None
    per = {k: (v or "").strip() for k, v in (body.get("per") or {}).items() if (v or "").strip()}
    targets = {k: per.get(k) or default_to for k in [*SOURCES, "plumber"]}
    for k, t in targets.items():
        if t and t.lower() == username.lower():
            raise HTTPException(400, "Choose someone other than the user whose work is being handed over")
        if t:
            require_active(t)
    moved, skipped = {}, []
    with db.connect() as c:
        for key, (label, table, col, cond, ref) in SOURCES.items():
            to = targets.get(key)
            if not to:
                continue
            extra, args = "", [to, username]
            if key == "field_job":           # a re-read must not go back to the reader who took the original reading
                bad = c.execute(f"""SELECT id FROM cis_field_jobs WHERE lower(assigned_to)=lower(%s) AND {cond} AND kind='REREAD'
                                    AND lower(coalesce(original_reader,''))=lower(%s)""", (username, to)).fetchall()
                if bad:
                    skipped.append({"kind": label, "count": len(bad), "why": f"{to} took the original reading (a re-read needs a different reader)"})
                    extra = " AND NOT (kind='REREAD' AND lower(coalesce(original_reader,''))=lower(%s))"
                    args.append(to)
            try:
                ids = [r[0] for r in c.execute(f"SELECT id FROM crm.ticket WHERE lower(assigned_to)=lower(%s) AND {cond}", (username,)).fetchall()]                     if key == "crm_ticket" else []
                n = c.execute(f"UPDATE {table} SET {col}=%s WHERE lower({col})=lower(%s) AND {cond}{extra}", args).rowcount
            except Exception as e:  # noqa: BLE001
                skipped.append({"kind": label, "count": None, "why": str(e)[:200]})
                continue
            if n:
                moved[key] = n
                if key == "crm_ticket":
                    from ..crm.tickets import _history
                    for tid, st in c.execute("SELECT id, status FROM crm.ticket WHERE id = ANY(%s)", (ids,)).fetchall():
                        _history(c, tid, st, st, f"Handed over from {username} to {to}", by)
                    c.execute("""INSERT INTO crm.notification (event, channel, to_user, body, status, sent_at)
                                 VALUES ('STAFF','STAFF',%s,%s,'SENT',now())""", (to, f"{n} ticket(s) handed over to you from {username}"))
    if targets.get("plumber"):
        s = setting("route_plumbers") or {}
        u, to, n = username.lower(), targets["plumber"], 0
        for part in ("routes", "zones"):
            for k, v in list((s.get(part) or {}).items()):
                if (v or "").lower() == u:
                    s[part][k] = to; n += 1
        if (s.get("default") or "").lower() == u:
            s["default"] = to; n += 1
        if n:
            save_setting("route_plumbers", s, by)
            moved["plumber"] = n
    audit("user", username, "WORK_TRANSFER", {"to": default_to, "per": per or None, "moved": moved, "skipped": skipped or None}, by)
    left = workload(username)
    return {"moved": moved, "moved_total": sum(moved.values()), "skipped": skipped, "remaining": left}


def guard_disable(username: str) -> None:
    w = workload(username)
    if w["total"]:
        what = ", ".join(f"{i['count']} {i['label'].lower()}" for i in w["items"])
        raise HTTPException(409, {"message": f"{username} still has open work ({what}). Transfer it to someone else first.", "workload": w})
