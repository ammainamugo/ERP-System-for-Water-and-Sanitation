"""Dashboard figures with filters.

Every filter is optional and takes one or more values (comma separated in the
query string): scheme, zone, route, category, service, status, plus a From/To
month range. Billing figures come from posted listings; collections and sales
are matched to accounts through account_dim (latest account details), so the
status filter uses each account's latest status for those two.
"""
from datetime import date

from .. import db

from .. import refdata  # statuses counted as active connections: Settings → Account statuses
DIMS = ("scheme", "zone", "route", "category", "service", "status")


def _f(v):
    return float(v) if v is not None else 0.0


def options():
    """Values for the filter lists, with the parent of each so the UI can cascade."""
    zones = db.fetch_all(
        """SELECT z.zone, coalesce(m.scheme, 'UNMAPPED') scheme
           FROM (SELECT DISTINCT zone FROM account_dim WHERE zone IS NOT NULL) z
           LEFT JOIN zone_map m ON m.zone = z.zone ORDER BY 2, 1""")
    routes = db.fetch_all(
        "SELECT DISTINCT route, zone FROM account_dim WHERE route IS NOT NULL ORDER BY zone, route")
    col = lambda c: [r["v"] for r in db.fetch_all(
        f"SELECT DISTINCT {c} v FROM account_dim WHERE {c} IS NOT NULL ORDER BY 1")]
    months = [r["period"].isoformat() for r in db.fetch_all(
        "SELECT DISTINCT period FROM billing_listing WHERE stage='POSTED' ORDER BY 1")]
    return {
        "schemes": sorted({z["scheme"] for z in zones}),
        "zones": zones,
        "routes": routes,
        "categories": col("category"),
        "services": col("service"),
        "statuses": col("acc_status"),
        "months": months,
    }


def _scheme_zones(schemes):
    """Zones belonging to the chosen schemes ('UNMAPPED' = zones not in the zone map)."""
    mapped = db.fetch_all("SELECT zone, scheme FROM zone_map")
    zones = [r["zone"] for r in mapped if r["scheme"] in schemes]
    if "UNMAPPED" in schemes:
        known = {r["zone"] for r in mapped}
        zones += [r["zone"] for r in db.fetch_all("SELECT DISTINCT zone FROM account_dim WHERE zone IS NOT NULL")
                  if r["zone"] not in known]
    return zones


def _where(f: dict, cols: dict, params: dict, tag: str):
    """SQL conditions for the chosen filters. cols maps a filter to its SQL expression."""
    sql = []
    for dim in DIMS:
        vals = f.get(dim)
        if not vals:
            continue
        key = f"{tag}_{dim}"
        if dim == "scheme":
            params[key] = _scheme_zones(set(vals)) or ["\x00none"]
            sql.append(f"{cols['zone']} = ANY(%({key})s)")
        else:
            params[key] = list(vals)
            sql.append(f"{cols[dim]} = ANY(%({key})s)")
    return "".join(f" AND {s}" for s in sql)


LISTING = {"zone": "l.zone", "route": "l.route", "category": "l.category",
           "service": "l.service", "status": "l.acc_status"}
ACCOUNT = {"zone": "d.zone", "route": "d.route", "category": "d.category",
           "service": "d.service", "status": "d.acc_status"}
SALES = {"zone": "coalesce(d.zone, s.zone)", "route": "coalesce(d.route, s.route)",
         "category": "coalesce(d.category, s.category)", "service": "coalesce(d.service, s.service)",
         "status": "d.acc_status"}


def _months(start: date, end: date):
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def dashboard(start: date | None, end: date | None, filters: dict):
    latest = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE stage='POSTED'")["p"]
    if latest is None:
        return {"empty": True}
    end = end or latest
    start = start or date(end.year - 1 + (end.month == 12), end.month % 12 + 1, 1)
    if start > end:
        start, end = end, start
    p = {"s": start, "e": end, "act": refdata.status_codes("active_connection")}
    lw = _where(filters, LISTING, p, "l")
    aw = _where(filters, ACCOUNT, p, "a")
    sw = _where(filters, SALES, p, "s")

    trend = db.fetch_all(
        f"""SELECT l.period, sum(l.water) water, sum(l.sewer) sewer, sum(l.sanitation_levy) levy,
                   sum(l.water_billed) volume, count(*) accounts,
                   count(*) FILTER (WHERE l.acc_status = ANY(%(act)s)) active
            FROM billing_listing l
            WHERE l.stage='POSTED' AND l.period BETWEEN %(s)s AND %(e)s{lw}
            GROUP BY 1 ORDER BY 1""", p)
    coll = {r["period"]: _f(r["amount"]) for r in db.fetch_all(
        f"""SELECT c.period, sum(c.amount) amount FROM collections c
            LEFT JOIN account_dim d ON d.acc_no = c.acc_no
            WHERE c.period BETWEEN %(s)s AND %(e)s{aw} GROUP BY 1""", p)}
    sales = {r["period"]: _f(r["amount"]) for r in db.fetch_all(
        f"""SELECT s.period, sum(s.amount) amount FROM sales s
            LEFT JOIN account_dim d ON d.acc_no = s.acc_no
            WHERE s.period BETWEEN %(s)s AND %(e)s{sw} GROUP BY 1""", p)}
    by_month = {r["period"]: r for r in trend}
    series = []
    for m in _months(start, end):
        r = by_month.get(m, {})
        series.append({"period": m.isoformat(), "water": _f(r.get("water")), "sewer": _f(r.get("sewer")),
                       "levy": _f(r.get("levy")), "volume": _f(r.get("volume")),
                       "accounts": int(r.get("accounts") or 0), "active": int(r.get("active") or 0),
                       "collected": coll.get(m, 0.0), "invoiced": sales.get(m, 0.0)})

    last_month = max((m for m in by_month), default=None)
    p["last"] = last_month or end

    def breakdown(dim_sql, label):
        rows = db.fetch_all(
            f"""SELECT {dim_sql} label, sum(l.water) water, sum(l.sewer) sewer,
                       sum(l.sanitation_levy) levy, sum(l.water_billed) volume,
                       count(*) FILTER (WHERE l.period = %(last)s AND l.acc_status = ANY(%(act)s)) active,
                       count(*) FILTER (WHERE l.period = %(last)s) accounts
                FROM billing_listing l
                WHERE l.stage='POSTED' AND l.period BETWEEN %(s)s AND %(e)s{lw}
                GROUP BY 1 ORDER BY sum(l.water) DESC NULLS LAST""", p)
        return [{"label": r["label"] or "(blank)", **{k: _f(r[k]) for k in ("water", "sewer", "levy", "volume")},
                 "active": int(r["active"]), "accounts": int(r["accounts"])} for r in rows]

    coll_by = lambda col: {r["label"] or "(blank)": _f(r["amount"]) for r in db.fetch_all(
        f"""SELECT {col} label, sum(c.amount) amount FROM collections c
            LEFT JOIN account_dim d ON d.acc_no = c.acc_no
            WHERE c.period BETWEEN %(s)s AND %(e)s{aw} GROUP BY 1""", p)}

    zones = breakdown("l.zone", "zone")
    zc = coll_by("d.zone")
    for z in zones:
        z["collected"] = zc.get(z["label"], 0.0)
    cats = breakdown("l.category", "category")
    cc = coll_by("coalesce(d.category, c.category)")
    for c in cats:
        c["collected"] = cc.get(c["label"], 0.0)

    status = db.fetch_all(
        f"""SELECT coalesce(l.acc_status, '(blank)') label, count(*) n FROM billing_listing l
            WHERE l.stage='POSTED' AND l.period = %(last)s{lw} GROUP BY 1 ORDER BY 2 DESC""", p)
    service = db.fetch_all(
        f"""SELECT coalesce(l.service, '(blank)') label, count(*) n FROM billing_listing l
            WHERE l.stage='POSTED' AND l.period = %(last)s AND l.acc_status = ANY(%(act)s){lw}
            GROUP BY 1 ORDER BY 2 DESC""", p)

    run = db.fetch_one("SELECT id, period, summary, created_at FROM validation_runs ORDER BY id DESC LIMIT 1")
    counts = db.fetch_one(
        """SELECT (SELECT count(*) FROM uploads) uploads,
                  (SELECT count(*) FROM uploads WHERE status='failed') failed,
                  (SELECT count(*) FROM uploads WHERE status IN ('queued','processing')) pending""")
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "latest_posted": latest.isoformat(),
        "last_month": last_month.isoformat() if last_month else None,
        "filters": {k: v for k, v in filters.items() if v},
        "trend": series,
        "zones": zones, "categories": cats,
        "status": [{"label": r["label"], "n": int(r["n"])} for r in status],
        "service": [{"label": r["label"], "n": int(r["n"])} for r in service],
        "latest_run": ({"id": run["id"], "period": run["period"].isoformat(), "summary": run["summary"],
                        "created_at": run["created_at"].isoformat()} if run else None),
        "uploads": counts,
    }
