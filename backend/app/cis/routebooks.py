"""Route books (v4.4): which meter reader reads which route in which month.

* A supervisor assigns routes to readers for a cycle, by hand or automatically (balanced by number of meters,
  preferring the reader's own zones).
* Rotation: a reader who has read the same route for the last N cycles (default 3) is not given it again without a
  recorded reason — the standard control against a reader and a customer settling the reading between them.
* Once a cycle has route books, a reader's phone shows only their routes, and a field reading on someone else's route
  is refused (office and supervisor entries are not affected).
"""
from datetime import date

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, plain, save_setting, setting

DEFAULTS = {"rotate_after": 3, "max_meters": 700, "enforce": True}


def settings() -> dict:
    return {**DEFAULTS, **(setting("routebooks") or {})}


def save_settings(body: dict, by) -> dict:
    s = settings()
    new = {k: body.get(k, s[k]) for k in DEFAULTS}
    if int(new["rotate_after"]) < 1:
        raise HTTPException(400, "Rotation must be at least every cycle (1)")
    save_setting("routebooks", new, need_user(by))
    return settings()


def _p(period) -> date:
    return period if isinstance(period, date) else date.fromisoformat(str(period)[:10]).replace(day=1)


def readers() -> list:
    """Active users who can capture readings in the phone app (system administrators, who hold every right, are not readers)."""
    return plain(db.fetch_all("""SELECT u.username, u.full_name, u.zones, p.name profile FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                                 WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND p.rights->'cis_readings' ? 'add'
                                   AND p.rights->'field' ? 'add' AND p.rights->'mobile_app' ? 'view' AND p.name <> 'Administrator'
                                 ORDER BY u.full_name"""))


def _routes() -> list:
    return db.fetch_all("""SELECT zone, route, count(*) n FROM cis_accounts WHERE status = ANY(%s) AND service = ANY(%s) AND route IS NOT NULL
                           GROUP BY 1, 2 ORDER BY 1, 2""", (refdata.status_codes("read_meter"), refdata.service_codes("metered")))


def _history(period: date, cycles: int) -> dict:
    """Route -> readers of the previous cycles, newest first (from route books, else from who actually read it)."""
    out: dict = {}
    for r in db.fetch_all("""SELECT route, period, reader FROM cis_route_books WHERE period < %s AND period >= %s::date - make_interval(months => %s)
                             ORDER BY period DESC""", (period, period, cycles)):
        out.setdefault(r["route"], {})[r["period"]] = r["reader"]
    for r in db.fetch_all("""SELECT a.route, r.period, mode() WITHIN GROUP (ORDER BY r.reader) reader FROM cis_readings r JOIN cis_accounts a USING (acc_no)
                             WHERE r.period < %s AND r.period >= %s::date - make_interval(months => %s) AND r.source='FIELD' AND r.reader IS NOT NULL
                             GROUP BY 1, 2""", (period, period, cycles)):
        out.setdefault(r["route"], {}).setdefault(r["period"], r["reader"])
    return {k: [v[p] for p in sorted(v, reverse=True)] for k, v in out.items()}


def _streak(hist: list, reader: str) -> int:
    n = 0
    for h in hist:
        if (h or "").lower() != reader.lower():
            break
        n += 1
    return n


def book(period) -> dict:
    p = _p(period)
    s = settings()
    books = {r["route"]: r for r in db.fetch_all("SELECT * FROM cis_route_books WHERE period=%s", (p,))}
    done = {r["route"]: r for r in db.fetch_all("""SELECT a.route, count(DISTINCT r.acc_no) n, count(DISTINCT r.acc_no) FILTER (WHERE r.status='FLAGGED') flagged
                                                   FROM cis_readings r JOIN cis_accounts a USING (acc_no)
                                                   WHERE r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED') GROUP BY 1""", (p,))}
    hist = _history(p, int(s["rotate_after"]) + 1)
    rows = []
    for r in _routes():
        b = books.get(r["route"])
        h = hist.get(r["route"], [])
        st = _streak(h, b["reader"]) if b else 0
        rows.append({"zone": r["zone"], "route": r["route"], "meters": r["n"], "reader": b["reader"] if b else None,
                     "assigned_by": b["assigned_by"] if b else None, "override_reason": b["override_reason"] if b else None,
                     "read": (done.get(r["route"]) or {}).get("n", 0), "flagged": (done.get(r["route"]) or {}).get("flagged", 0),
                     "previous": h[:int(s["rotate_after"])], "streak": st, "rotation_due": st >= int(s["rotate_after"])})
    load: dict = {}
    for x in rows:
        if x["reader"]:
            v = load.setdefault(x["reader"].lower(), {"reader": x["reader"], "routes": 0, "meters": 0, "read": 0, "flagged": 0})
            v["routes"] += 1
            v["meters"] += x["meters"]
            v["read"] += x["read"]
            v["flagged"] += x["flagged"]
    rd = readers()
    names = {r["username"].lower(): r["full_name"] for r in rd}
    for v in load.values():
        v["name"] = names.get(v["reader"].lower(), v["reader"])
        v["progress"] = round(100 * v["read"] / v["meters"], 1) if v["meters"] else 0
        v["over"] = v["meters"] > int(s["max_meters"])
    return {"period": p.isoformat(), "rows": rows, "readers": rd, "load": sorted(load.values(), key=lambda v: -v["meters"]), "settings": s,
            "unassigned": sum(1 for x in rows if not x["reader"]), "has_books": bool(books)}


def assign(body: dict, by) -> dict:
    """Assign routes to a reader (or clear them). Rotation and zone are checked; a reason overrides."""
    by = need_user(by)
    p = _p(body.get("period"))
    s = settings()
    routes = body.get("routes") or []
    reader = (body.get("reader") or "").strip().lower() or None
    if not routes:
        raise HTTPException(400, "Choose the routes")
    meta = {r["route"]: r for r in _routes()}
    if reader is None:
        db.execute("DELETE FROM cis_route_books WHERE period=%s AND route = ANY(%s)", (p, routes))
        audit("route_book", p.isoformat(), "CLEAR", {"routes": routes}, by)
        return {"cleared": len(routes)}
    rd = next((r for r in readers() if r["username"].lower() == reader), None)
    if not rd:
        raise HTTPException(400, "Not an active meter reader (the profile needs readings 'add' and the phone app)")
    hist = _history(p, int(s["rotate_after"]) + 1)
    problems = []
    for rt in routes:
        if rt not in meta:
            raise HTTPException(400, f"Unknown route {rt}")
        st = _streak(hist.get(rt, []), reader)
        if st >= int(s["rotate_after"]):
            problems.append(f"{rd['full_name']} has read {rt} for the last {st} cycles (rotation every {s['rotate_after']})")
        if rd["zones"] and meta[rt]["zone"] not in rd["zones"]:
            problems.append(f"{rt} is in {meta[rt]['zone']}, outside {rd['full_name']}'s zones ({', '.join(rd['zones'])})")
    reason = (body.get("override_reason") or "").strip()
    if problems and not reason:
        raise HTTPException(409, "; ".join(problems) + ". Give a reason to assign anyway.")
    with db.connect() as c:
        for rt in routes:
            c.execute("""INSERT INTO cis_route_books (period, zone, route, reader, accounts, assigned_by, override_reason) VALUES (%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (period, route) DO UPDATE SET reader=EXCLUDED.reader, accounts=EXCLUDED.accounts, assigned_by=EXCLUDED.assigned_by,
                         assigned_at=now(), override_reason=EXCLUDED.override_reason""",
                      (p, meta[rt]["zone"], rt, reader, meta[rt]["n"], by, reason or None))
        audit("route_book", p.isoformat(), "ASSIGN", {"routes": routes, "reader": reader, "override": reason or None, "problems": problems}, by, c)
    return {"assigned": len(routes), "reader": reader, "overridden": problems if reason else []}


def auto_assign(body: dict, by) -> dict:
    """Unassigned routes go to the least-loaded reader who has not read that route in the last cycles, preferring the
    reader's own zones. Biggest routes first. dry_run shows the plan without saving it."""
    by = need_user(by)
    p = _p(body.get("period"))
    s = settings()
    rd = [r for r in readers() if not body.get("readers") or r["username"] in body["readers"]]
    if not rd:
        raise HTTPException(400, "No active meter readers")
    taken = {r["route"]: r["reader"] for r in db.fetch_all("SELECT route, reader FROM cis_route_books WHERE period=%s", (p,))}
    load = {r["username"].lower(): 0 for r in rd}
    for rt, who in taken.items():
        if who.lower() in load:
            load[who.lower()] += next((x["n"] for x in _routes() if x["route"] == rt), 0)
    hist = _history(p, int(s["rotate_after"]) + 1)
    plan, skipped = [], []
    for r in sorted([x for x in _routes() if x["route"] not in taken], key=lambda x: -x["n"]):
        recent = [h.lower() for h in hist.get(r["route"], [])[:1]]          # never the same reader as last cycle

        def rank(u):
            own = 0 if (not u["zones"] or r["zone"] in u["zones"]) else 1
            return (u["username"].lower() in recent, own, load[u["username"].lower()])
        cand = sorted(rd, key=rank)
        best = cand[0]
        if best["username"].lower() in recent and len(rd) > 1:
            best = cand[1]
        if load[best["username"].lower()] + r["n"] > int(s["max_meters"]) * 1.15 and all(load[u["username"].lower()] + r["n"] > int(s["max_meters"]) * 1.15 for u in rd):
            skipped.append({"route": r["route"], "meters": r["n"], "why": "every reader would be over the workload limit"})
            continue
        load[best["username"].lower()] += r["n"]
        plan.append({"route": r["route"], "zone": r["zone"], "meters": r["n"], "reader": best["username"], "name": best["full_name"],
                     "was": (hist.get(r["route"]) or [None])[0]})
    if not body.get("dry_run") and plan:
        with db.connect() as c:
            for x in plan:
                c.execute("""INSERT INTO cis_route_books (period, zone, route, reader, accounts, assigned_by, note) VALUES (%s,%s,%s,%s,%s,%s,'automatic')
                             ON CONFLICT (period, route) DO NOTHING""", (p, x["zone"], x["route"], x["reader"].lower(), x["meters"], by))
            audit("route_book", p.isoformat(), "AUTO_ASSIGN", {"routes": len(plan)}, by, c)
    return {"plan": plan, "skipped": skipped, "saved": not body.get("dry_run"),
            "load": [{"reader": u["username"], "name": u["full_name"], "meters": load[u["username"].lower()]} for u in rd]}


def my_routes(username: str, period) -> list | None:
    """None when the cycle has no route books (every route is open); otherwise the reader's routes."""
    p = _p(period)
    if not db.fetch_one("SELECT 1 FROM cis_route_books WHERE period=%s", (p,)):
        return None
    return [r["route"] for r in db.fetch_all("SELECT route FROM cis_route_books WHERE period=%s AND lower(reader)=lower(%s)", (p, username))]


def check_capture(acc_no: str, period, reader: str, source: str):
    """A field reading on a route booked to another reader is refused."""
    if source not in ("FIELD",) or not settings()["enforce"] or not reader:
        return
    r = db.fetch_one("""SELECT b.reader FROM cis_route_books b JOIN cis_accounts a ON a.route=b.route WHERE a.acc_no=%s AND b.period=%s""",
                     (acc_no, _p(period)))
    if r and r["reader"].lower() != reader.lower():
        raise HTTPException(403, f"This route is booked to {r['reader']} this month: ask your supervisor to re-assign it")
