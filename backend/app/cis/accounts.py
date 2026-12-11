"""Account master: migrated once from the latest billing listing, then maintained here with every change recorded."""
from datetime import date

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, plain

EDITABLE = ["name", "parent_acc", "legacy_acc", "status", "meter_role", "meter_status", "meter_no", "meter_size", "meter_dials",
            "service", "category", "sub_category", "zone", "route", "households", "persons_per_hh", "meter_rent",
            "mobile", "mobile2", "email", "plot_no", "landmark", "latitude", "longitude", "sewer_disconnected",
            "water_disconnected", "assessed_m3", "scheme", "id_no", "id_type", "kra_pin"]
# statuses and service types are defined under Settings (refdata)


def migrated() -> bool:
    return bool(db.fetch_one("SELECT 1 FROM cis_accounts LIMIT 1"))


def migrate(by: str | None = None) -> dict:
    """Accounts from the latest listing row of each account (posted rather than pre-billing); balance brought
    forward = that row's closing balance; history = every posted month (pre-billing where not posted)."""
    with db.connect() as conn:
        n = conn.execute("""
            INSERT INTO cis_accounts (acc_no, name, status, meter_role, meter_no, service, category, sub_category, zone, route,
                                      households, meter_rent, mobile, latitude, longitude, created_on, opening_balance,
                                      opening_date, last_reading, source, updated_by)
            SELECT DISTINCT ON (l.acc_no) l.acc_no, coalesce(nullif(trim(l.customer_name), ''), l.acc_no),
                   coalesce(nullif(upper(trim(l.acc_status)), ''), 'ON'),
                   CASE WHEN upper(trim(l.acc_status)) = 'CHECK METER' THEN 'CHECK'
                        WHEN upper(trim(l.exempt_type)) = 'MASTER METER' THEN 'MASTER' ELSE 'NORMAL' END,
                   nullif(trim(l.meter_no), ''), l.service, l.category, l.sub_category, l.zone, l.route,
                   l.households, coalesce(l.meter_rent, 0), nullif(trim(l.mobile), ''), l.latitude, l.longitude,
                   d.first_period, coalesce(l.closing_bal, 0), (l.period + interval '1 month')::date,
                   coalesce(l.closing_rdg, l.cur_rdg), 'MIGRATED', %s
            FROM billing_listing l LEFT JOIN account_dim d ON d.acc_no = l.acc_no
            ORDER BY l.acc_no, l.period DESC, (l.stage = 'POSTED') DESC
            ON CONFLICT (acc_no) DO NOTHING""", (by,)).rowcount
        h = conn.execute("""
            INSERT INTO cis_history (acc_no, period, prev_rdg, cur_rdg, consumption, kind, source)
            SELECT DISTINCT ON (acc_no, period) acc_no, period, prev_rdg, cur_rdg, coalesce(water_billed, consp),
                   CASE WHEN upper(trim(reading)) = 'ACTUAL' THEN 'ACTUAL'
                        WHEN upper(trim(reading)) IN ('ESTIMATE', 'AVERAGE') THEN 'ESTIMATE'
                        WHEN coalesce(water_billed, consp, 0) = 0 THEN 'NONE' ELSE 'ESTIMATE' END,
                   'LISTING'
            FROM billing_listing
            ORDER BY acc_no, period, (stage = 'POSTED') DESC
            ON CONFLICT (acc_no, period) DO NOTHING""").rowcount
        conn.execute("""UPDATE cis_accounts a SET assessed_m3 = h.consumption FROM (
                            SELECT DISTINCT ON (acc_no) acc_no, consumption FROM cis_history ORDER BY acc_no, period DESC) h
                        WHERE h.acc_no = a.acc_no AND a.service = ANY(%s) AND a.assessed_m3 IS NULL""",
                     (refdata.service_codes("sewer", without="metered"),))
        # raw values from the listings take the standard codes set under Settings (e.g. WATER_AND_SEWE -> WATER_AND_SEWER)
        for r in refdata.statuses():
            if r["aliases"]:
                conn.execute("UPDATE cis_accounts SET status=%s WHERE upper(status) = ANY(%s)", (r["code"], list(r["aliases"])))
        for r in refdata.services():
            if r["aliases"]:
                conn.execute("UPDATE cis_accounts SET service=%s WHERE upper(service) = ANY(%s)", (r["code"], list(r["aliases"])))
        conn.execute("UPDATE cis_accounts a SET scheme = z.scheme FROM zone_map z WHERE z.zone = a.zone")
        audit("account", "*", "MIGRATE", {"accounts": n, "history_rows": h}, by, conn)
    return {"accounts": n, "history": h}


# v4.12: best known position of each meter: the account's own, else the latest field reading with GPS, else the latest
# uploaded coordinates report (flagged when that report's meter number did not match the account's)
_LOC_JOIN = """LEFT JOIN LATERAL (SELECT latitude, longitude, period FROM cis_readings WHERE acc_no=a.acc_no AND latitude IS NOT NULL AND latitude <> 0
                                  ORDER BY period DESC, id DESC LIMIT 1) r ON nullif(a.latitude, 0) IS NULL
               LEFT JOIN LATERAL (SELECT latitude, longitude, period FROM billing_listing WHERE acc_no=a.acc_no AND stage='POSTED'
                                  AND latitude IS NOT NULL AND latitude <> 0 ORDER BY period DESC LIMIT 1) l ON nullif(a.latitude, 0) IS NULL AND r.latitude IS NULL
               LEFT JOIN LATERAL (SELECT latitude, longitude, period, meter_mismatch FROM cis_reading_geo WHERE acc_no=a.acc_no
                                  ORDER BY period DESC LIMIT 1) g ON nullif(a.latitude, 0) IS NULL AND r.latitude IS NULL AND l.latitude IS NULL"""
_LOC_COLS = """coalesce(nullif(a.latitude, 0), r.latitude, l.latitude, g.latitude) latitude, coalesce(nullif(a.longitude, 0), r.longitude, l.longitude, g.longitude) longitude,
               CASE WHEN nullif(a.latitude, 0) IS NOT NULL THEN 'ACCOUNT' WHEN r.latitude IS NOT NULL THEN 'READING' WHEN l.latitude IS NOT NULL THEN 'LISTING'
                    WHEN g.latitude IS NOT NULL THEN 'UPLOAD' END loc_src, coalesce(r.period, l.period, g.period) loc_period, g.meter_mismatch loc_mismatch"""


def search(q: str = "", zone: str = "", route: str = "", status: str = "", role: str = "", limit: int = 200, gps: str = ""):
    w, a = ["TRUE"], []
    if q:
        w.append("(a.acc_no ILIKE %s OR a.name ILIKE %s OR a.meter_no ILIKE %s OR a.mobile ILIKE %s OR a.legacy_acc ILIKE %s OR a.plot_no ILIKE %s OR a.landmark ILIKE %s)")
        a += [f"%{q}%"] * 7
    for col, v in (("zone", zone), ("route", route), ("status", status), ("meter_role", role)):
        if v:
            w.append(f"a.{col} = %s")
            a.append(v)
    gps = (gps or "").upper()
    where = " AND ".join(w)
    if gps in ("YES", "NO"):          # any known position (account, field reading, billing listing or uploaded coordinates)
        inner = f"""SELECT a.acc_no, a.name, a.status, a.meter_role, a.meter_no, a.service, a.category, a.zone, a.route, a.mobile,
                           a.plot_no, a.landmark, a.households, {_LOC_COLS} FROM cis_accounts a {_LOC_JOIN} WHERE {where}"""
        keep = "latitude IS NOT NULL" if gps == "YES" else "latitude IS NULL"
        rows = db.fetch_all(f"SELECT * FROM ({inner}) s WHERE {keep} ORDER BY acc_no LIMIT %s", (*a, limit))
        total = db.fetch_one(f"SELECT count(*) n FROM ({inner}) s WHERE {keep}", a)["n"]
        return {"rows": plain(rows), "total": total}
    rows = db.fetch_all(f"""SELECT a.acc_no, a.name, a.status, a.meter_role, a.meter_no, a.service, a.category, a.zone, a.route, a.mobile,
                                   a.plot_no, a.landmark, a.households, {_LOC_COLS}
                            FROM cis_accounts a {_LOC_JOIN} WHERE {where}
                            ORDER BY a.acc_no LIMIT %s""", (*a, limit))
    total = db.fetch_one(f"SELECT count(*) n FROM cis_accounts a WHERE {where}", a)["n"]
    return {"rows": plain(rows), "total": total}


def get(acc_no: str):
    a = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not a:
        raise HTTPException(404, f"Account {acc_no} not found")
    return plain(a)


def options():
    q = lambda col: [r["v"] for r in db.fetch_all(f"SELECT DISTINCT {col} v FROM cis_accounts WHERE {col} IS NOT NULL ORDER BY 1")]
    # zones and routes as defined under Settings
    routes = db.fetch_all("""SELECT s.zone, s.route, z.scheme, (SELECT count(*) FROM cis_accounts a WHERE a.zone=s.zone AND a.route=s.route) n
                             FROM cis_schemes s JOIN zone_map z ON z.zone=s.zone WHERE s.active ORDER BY 1, 2""")
    zones = [r["zone"] for r in db.fetch_all("SELECT zone FROM zone_map ORDER BY scheme, zone")]
    return {"zones": zones, "routes": plain(routes), "schemes": sorted({r["scheme"] for r in routes}), "categories": q("category"), "statuses": [r["code"] for r in refdata.statuses()], "services": [r["code"] for r in refdata.services()],
            "status_labels": {r["code"]: r["label"] for r in refdata.statuses()}, "service_labels": {r["code"]: r["label"] for r in refdata.services()}}


def update(acc_no: str, changes: dict, reason: str | None, by: str | None, source: tuple | None = None):
    """source: (type, ref) of what caused a service change, kept on the sewer recurring bill (e.g. ("ADD_SERVICE", "SR2600012"))."""
    by = need_user(by)
    cur = get(acc_no)
    bad = [k for k in changes if k not in EDITABLE]
    if bad:
        raise HTTPException(400, f"These fields cannot be changed here: {', '.join(bad)}")
    if "status" in changes:
        changes["status"] = refdata.canonical_status(changes["status"])
        if changes["status"] not in [r["code"] for r in refdata.statuses()]:
            raise HTTPException(400, "Unknown status: define it under Settings → Account statuses")
    if "service" in changes:
        changes["service"] = refdata.canonical_service(changes["service"])
        if changes["service"] not in [r["code"] for r in refdata.services()]:
            raise HTTPException(400, "Unknown service type: define it under Settings → Service types")
    if changes.get("meter_role") == "CHECK" and "status" not in changes:
        changes["status"] = "CHECK METER"
    if any(k in changes for k in ("zone", "route", "scheme")):
        from .schemes import check
        sch = check(changes.get("scheme") or None, changes.get("zone", cur.get("zone")), changes.get("route", cur.get("route")))
        if sch and not changes.get("scheme"):
            changes["scheme"] = sch
    diff = {k: v for k, v in changes.items() if str(cur.get(k) if cur.get(k) is not None else "") != str(v if v is not None else "")}
    if not diff:
        return cur
    with db.connect() as conn:
        sets = ", ".join(f"{k}=%s" for k in diff)
        conn.execute(f"UPDATE cis_accounts SET {sets}, updated_by=%s, updated_at=now() WHERE acc_no=%s",
                     (*[(v if v != "" else None) for v in diff.values()], by, acc_no))
        for k, v in diff.items():
            conn.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
                         (acc_no, k, None if cur.get(k) is None else str(cur.get(k)), None if v is None else str(v), reason, by))
        if "service" in diff:
            from .recurring import sync_service
            st, sr = source or ("ACCOUNT_CHANGE", reason)
            sync_service(conn, acc_no, diff["service"], st, sr, by)
        if "meter_rent" in diff:
            conn.execute("""INSERT INTO cis_recurring_bills (acc_no, code, description, basis, amount, active, source_type, source_ref, created_by)
                            VALUES (%s,'METER_RENT','Meter rent','ACCOUNT',%s,%s,'ACCOUNT_CHANGE',%s,%s)
                            ON CONFLICT (acc_no, code) DO UPDATE SET amount=EXCLUDED.amount, changed_by=%s, changed_at=now(), change_reason=%s""",
                         (acc_no, diff["meter_rent"], float(diff["meter_rent"] or 0) > 0, reason, by, by, reason))
    return get(acc_no)


def changes(acc_no: str):
    return plain(db.fetch_all("SELECT * FROM cis_account_changes WHERE acc_no=%s ORDER BY at DESC LIMIT 500", (acc_no,)))


def history(acc_no: str, months: int = 36):
    return plain(db.fetch_all("""SELECT * FROM (SELECT * FROM cis_history WHERE acc_no=%s ORDER BY period DESC LIMIT %s) h
                                 ORDER BY period""", (acc_no, months)))


def balance(acc_no: str) -> dict:
    from .common import balances
    a = get(acc_no)
    since = a.get("opening_date")
    inv = db.fetch_one("SELECT coalesce(sum(amount), 0) s FROM cis_invoices WHERE acc_no=%s AND status <> 'CANCELLED'", (acc_no,))["s"]
    adj = db.fetch_one("SELECT coalesce(sum(amount), 0) s FROM adjustments WHERE acc_no=%s AND period >= %s",
                       (acc_no, since or date(1900, 1, 1)))["s"]
    b = balances([acc_no]).get(acc_no) or {"balance": a["opening_balance"] or 0, "paid": 0, "last_paid": None}
    return {"opening_balance": a["opening_balance"], "opening_date": since, "invoiced": float(inv), "adjustments": float(adj),
            "paid": float(b["paid"]), "last_paid": b["last_paid"], "balance": float(b["balance"])}
