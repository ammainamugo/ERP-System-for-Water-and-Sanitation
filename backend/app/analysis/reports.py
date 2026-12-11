"""Report queries. Each function returns plain dicts/lists ready for JSON and
for the Excel exporter. Definitions follow the existing workbooks:

* Active connection  = status ON or CONP
* Dormant connection = any other status
* Volume billed      = sum of WATER BILLED (m3) ; sewer volume = SEWER BILLED
* Average tariff     = water bill / volume billed
"""
from datetime import date

import pandas as pd

from .. import db

from .. import refdata  # billed statuses and service groups: Settings
CORE_BILL_TYPES = ("Water Bill", "Sewer Bill", "Sanitation Levy")


def _months(start: date, end: date):
    return [p.date() for p in pd.date_range(start, end, freq="MS")]


def _f(v):
    return float(v) if v is not None else 0.0


# ------------------------------------------------------------------
# Periods available
# ------------------------------------------------------------------

def periods():
    q = lambda sql: [r["p"].isoformat() for r in db.fetch_all(sql)]
    return {
        "posted": q("SELECT DISTINCT period p FROM billing_listing WHERE stage='POSTED' ORDER BY 1"),
        "pre": q("SELECT DISTINCT period p FROM billing_listing WHERE stage='PRE' ORDER BY 1"),
        "sales": q("SELECT DISTINCT period p FROM sales WHERE period IS NOT NULL ORDER BY 1"),
        "collections": q("SELECT DISTINCT period p FROM collections ORDER BY 1"),
        "adjustments": q("SELECT DISTINCT period p FROM adjustments ORDER BY 1"),
    }


# ------------------------------------------------------------------
# BILLING REPORT (zonal monthly trend)
# ------------------------------------------------------------------

ZONAL_METRICS = [
    ("active_water_only", "Connections active - water only"),
    ("active_water_sewer", "Connections active - water & sewer"),
    ("active_sewer_only", "Connections active - sewer only"),
    ("dormant", "Connections dormant / inactive"),
    ("volume", "Volume billed (m³)"),
    ("water", "Water bill (KES)"),
    ("sewer", "Sewer bill (KES)"),
    ("levy", "Sanitation levy (KES)"),
    ("meter_rent", "Meter rent (KES)"),
]


def billing_report(start: date, end: date):
    R = refdata
    act = R.sql_in(R.status_codes("billed"))
    wo, ws, so = (R.sql_in(R.service_codes_exact(True, False)), R.sql_in(R.service_codes_exact(True, True)),
                  R.sql_in(R.service_codes_exact(False, True)))
    rows = db.fetch_all(
        f"""
        SELECT period, coalesce(zone,'(blank)') zone,
          count(*) FILTER (WHERE acc_status IN {act} AND service IN {wo}) active_water_only,
          count(*) FILTER (WHERE acc_status IN {act} AND service IN {ws}) active_water_sewer,
          count(*) FILTER (WHERE acc_status IN {act} AND service IN {so}) active_sewer_only,
          count(*) FILTER (WHERE coalesce(acc_status,'') NOT IN {act}) dormant,
          sum(water_billed) volume, sum(water) water, sum(sewer) sewer,
          sum(sanitation_levy) levy, sum(meter_rent) meter_rent
        FROM billing_listing
        WHERE stage='POSTED' AND period BETWEEN %(s)s AND %(e)s
        GROUP BY 1,2
        """, {"s": start, "e": end})
    months = _months(start, end)
    mkeys = [m.isoformat() for m in months]
    df = pd.DataFrame(rows)
    zonal = []
    if not df.empty:
        df["period"] = df["period"].map(lambda d: d.isoformat())
        for key, label in ZONAL_METRICS:
            pv = df.pivot_table(index="zone", columns="period", values=key, aggfunc="sum").reindex(columns=mkeys)
            pv = pv.astype(float).fillna(0)
            zrows = [{"zone": z, "values": [round(v, 2) for v in pv.loc[z].tolist()]} for z in pv.index]
            total = [round(v, 2) for v in pv.sum().tolist()]
            zonal.append({"metric": key, "label": label, "rows": zrows, "total": total})

    # per category, split by service group
    cat = pd.DataFrame(db.fetch_all(
        f"""
        SELECT period,
          CASE WHEN service IN {wo} THEN 'Water only'
               WHEN service IN {ws} THEN 'Water + sewer'
               WHEN service IN {so} THEN 'Sewer only' ELSE 'Other' END grp,
          coalesce(category,'(blank)') category,
          sum(water) water, sum(sewer) sewer, sum(water_billed) volume, sum(sewer_billed) sewer_volume
        FROM billing_listing
        WHERE stage='POSTED' AND period BETWEEN %(s)s AND %(e)s
        GROUP BY 1,2,3
        """, {"s": start, "e": end}))
    by_category = []
    if not cat.empty:
        cat["period"] = cat["period"].map(lambda d: d.isoformat())
        for c in ["water", "sewer", "volume", "sewer_volume"]:
            cat[c] = cat[c].astype(float).fillna(0)
        cat["sales"] = cat["water"] + cat["sewer"]
        for grp in ["Water only", "Water + sewer", "Sewer only"]:
            g = cat[cat.grp == grp]
            if g.empty:
                continue
            for key, label in [("sales", "Sales (KES)"),
                               ("volume" if grp != "Sewer only" else "sewer_volume", "Volume (m³)")]:
                pv = g.pivot_table(index="category", columns="period", values=key, aggfunc="sum") \
                      .reindex(columns=mkeys).fillna(0)
                by_category.append({
                    "group": grp, "label": f"{grp} - {label}",
                    "rows": [{"category": i, "values": [round(v, 2) for v in pv.loc[i].tolist()]} for i in pv.index],
                    "total": [round(v, 2) for v in pv.sum().tolist()],
                })
        w = cat[cat.grp != "Sewer only"].groupby(["category", "period"])[["water", "volume"]].sum()
        w["tariff"] = w["water"] / w["volume"].where(w["volume"] > 0)
        pv = w["tariff"].unstack().reindex(columns=mkeys)
        tot = cat[cat.grp != "Sewer only"].groupby("period")[["water", "volume"]].sum()
        tot_t = (tot["water"] / tot["volume"].where(tot["volume"] > 0)).reindex(mkeys)
        by_category.append({
            "group": "Tariff", "label": "Average water tariff (KES/m³)",
            "rows": [{"category": i, "values": [None if pd.isna(v) else round(v, 2) for v in pv.loc[i].tolist()]}
                     for i in pv.index],
            "total": [None if pd.isna(v) else round(v, 2) for v in tot_t.tolist()],
        })

    # other sales from invoices
    other = pd.DataFrame(db.fetch_all(
        """SELECT period, bill_type, sum(amount) amount, count(*) n FROM sales
           WHERE period BETWEEN %(s)s AND %(e)s AND bill_type <> ALL(%(core)s)
           GROUP BY 1,2""", {"s": start, "e": end, "core": list(CORE_BILL_TYPES)}))
    other_sales = {"rows": [], "total": [0.0] * len(mkeys)}
    if not other.empty:
        other["period"] = other["period"].map(lambda d: d.isoformat())
        pv = other.pivot_table(index="bill_type", columns="period", values="amount", aggfunc="sum") \
                  .reindex(columns=mkeys).astype(float).fillna(0)
        other_sales = {"rows": [{"bill_type": i, "values": pv.loc[i].round(2).tolist()} for i in pv.index],
                       "total": pv.sum().round(2).tolist()}

    return {"months": mkeys, "zonal": zonal, "by_category": by_category, "other_sales": other_sales}


# ------------------------------------------------------------------
# SALES SUMMARY (one month, by scheme / zone, and by bill type)
# ------------------------------------------------------------------

def sales_summary(period: date, stage: str = "POSTED"):
    zone_rows = db.fetch_all(
        """
        SELECT coalesce(m.report_group,'UNMAPPED') report_group, coalesce(m.scheme,'UNMAPPED') scheme,
               coalesce(l.zone,'(blank)') zone,
               sum(l.water) water, sum(l.water_billed) volume, sum(l.sanitation_levy) levy,
               sum(l.sewer) sewer, sum(l.sewer_billed) sewer_volume,
               count(*) FILTER (WHERE l.water > 0) water_bills,
               count(*) FILTER (WHERE l.sewer > 0) sewer_bills
        FROM billing_listing l LEFT JOIN zone_map m ON m.zone = l.zone
        WHERE l.stage=%(st)s AND l.period=%(p)s
        GROUP BY 1,2,3 ORDER BY 1,3
        """, {"p": period, "st": stage})

    def add_tariffs(r):
        r = {k: (_f(v) if k not in ("report_group", "scheme", "zone") else v) for k, v in r.items()}
        r["avg_tariff"] = r["water"] / r["volume"] if r["volume"] else None
        r["avg_tariff_sewer"] = r["sewer"] / r["sewer_volume"] if r["sewer_volume"] else None
        return r

    zones = [add_tariffs(r) for r in zone_rows]
    groups = {}
    for z in zones:
        g = groups.setdefault(z["report_group"], {"report_group": z["report_group"], "water": 0, "volume": 0,
                                                 "levy": 0, "sewer": 0, "sewer_volume": 0,
                                                 "water_bills": 0, "sewer_bills": 0})
        for k in ["water", "volume", "levy", "sewer", "sewer_volume", "water_bills", "sewer_bills"]:
            g[k] += z[k]
    group_rows = [add_tariffs({**g}) for g in groups.values()]
    total = {"water": 0, "volume": 0, "levy": 0, "sewer": 0, "sewer_volume": 0, "water_bills": 0, "sewer_bills": 0}
    for z in zones:
        for k in total:
            total[k] += z[k]
    total = add_tariffs({"report_group": "TOTAL", "scheme": "", "zone": "TOTAL", **total})

    bt = db.fetch_all(
        """
        SELECT coalesce(scheme,'UNMAPPED') scheme,
          CASE WHEN bill_type = ANY(%(core)s) AND username ILIKE 'SYSTEM%%' THEN 'MONTHLY'
               WHEN bill_type = ANY(%(core)s) THEN 'FINAL' ELSE 'OTHERS' END section,
          bill_type, count(*) n, sum(amount) amount
        FROM sales WHERE period=%(p)s GROUP BY 1,2,3 ORDER BY 1,2,3
        """, {"p": period, "core": list(CORE_BILL_TYPES)})
    by_bill_type = [{**r, "n": int(r["n"]), "amount": _f(r["amount"])} for r in bt]
    return {"period": period.isoformat(), "stage": stage, "groups": group_rows, "zones": zones,
            "total": total, "by_bill_type": by_bill_type}


# ------------------------------------------------------------------
# COLLECTIONS
# ------------------------------------------------------------------

def collections_report(start: date, end: date):
    months = [m.isoformat() for m in _months(start, end)]
    by_bt = pd.DataFrame(db.fetch_all(
        """SELECT period, coalesce(bill_type,'(blank)') bill_type, sum(amount) amount, count(*) n
           FROM collections WHERE period BETWEEN %(s)s AND %(e)s GROUP BY 1,2""",
        {"s": start, "e": end}))
    by_cat = pd.DataFrame(db.fetch_all(
        """SELECT c.period, coalesce(c.category, d.category, '(unknown account)') category, sum(c.amount) amount
           FROM collections c LEFT JOIN account_dim d ON d.acc_no = c.acc_no
           WHERE c.period BETWEEN %(s)s AND %(e)s GROUP BY 1,2""",
        {"s": start, "e": end}))
    billed = {r["period"].isoformat(): _f(r["amount"]) for r in db.fetch_all(
        """SELECT period, sum(amount) amount FROM sales
           WHERE period BETWEEN %(s)s AND %(e)s GROUP BY 1""", {"s": start, "e": end})}
    billed_listing = {r["period"].isoformat(): _f(r["amount"]) for r in db.fetch_all(
        """SELECT period, sum(coalesce(water,0)+coalesce(sewer,0)+coalesce(sanitation_levy,0)) amount
           FROM billing_listing WHERE stage='POSTED' AND period BETWEEN %(s)s AND %(e)s GROUP BY 1""",
        {"s": start, "e": end})}

    def piv(df, idx):
        if df.empty:
            return [], [0.0] * len(months)
        df = df.copy()
        df["period"] = df["period"].map(lambda d: d.isoformat())
        pv = df.pivot_table(index=idx, columns="period", values="amount", aggfunc="sum") \
               .reindex(columns=months).astype(float).fillna(0)
        pv = pv.loc[pv.sum(axis=1).sort_values(ascending=False).index]
        return ([{idx: i, "values": pv.loc[i].round(2).tolist()} for i in pv.index],
                pv.sum().round(2).tolist())

    bt_rows, totals = piv(by_bt, "bill_type")
    cat_rows, _ = piv(by_cat, "category")
    eff = []
    for i, m in enumerate(months):
        b = billed.get(m) or billed_listing.get(m)
        eff.append({"period": m, "collected": totals[i], "billed": b,
                    "billed_source": "sales" if m in billed else ("listing" if m in billed_listing else None),
                    "efficiency": (totals[i] / b) if b else None})
    return {"months": months, "by_bill_type": bt_rows, "by_category": cat_rows,
            "total": totals, "efficiency": eff}


# ------------------------------------------------------------------
# ADJUSTMENTS
# ------------------------------------------------------------------

# reason of an adjustment, from its particulars (first match wins)
ADJ_REASONS = [
    ("Reversal of an earlier adjustment", ["%correct the adjustment%", "%reverse%", "%reversal%"]),
    ("Refund / overpayment", ["%refund%", "%overpa%", "%over pa%", "%over-pa%", "%reimburse%"]),
    ("Misposted payment", ["%instead of%", "%paid to this account%", "%receipted to%", "%wrong account%", "%wrongly%",
                           "%transfer%payment%", "%two accounts%"]),
    ("Bad debt write-off", ["%write off%", "%written off%", "%write-off%", "%bad debt%"]),
    ("Billing on average / estimate", ["%average%", "%estimat%"]),
    ("Meter reading / consumption correction", ["%meter%", "%reading%", "%registering%", "%consumption%", "%over bill%",
                                                "%overbill%", "%over-bill%"]),
    ("Billing complaint / dispute", ["%complain%", "%disput%", "%high bill%", "%multi dwelling%", "%not billed%"]),
    ("New connection invoice", ["%new connection%", "%invoiced for new%"]),
    ("Materials / fittings", ["%material%", "%fitting%"]),
    ("Contra entry (water supplied)", ["%contra%"]),
    ("Sewer charge", ["%sewer%"]),
    ("Penalty / reconnection", ["%penalt%", "%reconnect%", "%disconnect%"]),
    ("Committee / board approval", ["%committee%", "%board%"]),
]


def _reason_sql():
    parts = []
    for name, pats in ADJ_REASONS:
        cond = " OR ".join(f"particulars ILIKE '{p.replace('%', '%%')}'" for p in pats)   # %% = a literal % for psycopg
        parts.append(f"WHEN {cond} THEN '{name}'")
    return "CASE " + " ".join(parts) + " ELSE 'Other' END"


REASON = _reason_sql()


def _adj_where(start, end, zone=None, reason=None, adj_type=None, period=None, category=None):
    w, prm = ["period BETWEEN %(s)s AND %(e)s"], {"s": start, "e": end}
    if zone:
        w.append("coalesce(zone,'(blank)') = %(z)s"); prm["z"] = zone
    if reason:
        w.append(f"({REASON}) = %(r)s"); prm["r"] = reason
    if adj_type:
        w.append("adj_type = %(t)s"); prm["t"] = adj_type
    if period:
        w.append("period = %(p)s"); prm["p"] = period
    if category:
        w.append("coalesce(category,'(blank)') = %(c)s"); prm["c"] = category
    return " AND ".join(w), prm


def adjustments_report(start: date, end: date, zone: str | None = None, reason: str | None = None):
    """Monthly trend of debit and credit adjustments, by reason, zone and category. The items behind any
    figure come from adjustments_items()."""
    where, prm = _adj_where(start, end, zone, reason)
    conv = lambda rows: [{k: (_f(v) if k in ("amount", "dr", "cr", "net") else (v.isoformat() if hasattr(v, "isoformat") else v))
                          for k, v in r.items()} for r in rows]
    summary = db.fetch_all(f"SELECT period, adj_type, count(*) n, sum(amount) amount FROM adjustments WHERE {where} GROUP BY 1,2 ORDER BY 1,2", prm)
    trend = db.fetch_all(f"""SELECT period, count(*) FILTER (WHERE adj_type='DR') dr_n, count(*) FILTER (WHERE adj_type='CR') cr_n,
                                    coalesce(sum(amount) FILTER (WHERE adj_type='DR'),0) dr, coalesce(sum(amount) FILTER (WHERE adj_type='CR'),0) cr,
                                    coalesce(sum(amount),0) net, count(DISTINCT acc_no) accounts
                             FROM adjustments WHERE {where} GROUP BY 1 ORDER BY 1""", prm)
    def grouped(expr):
        return conv(db.fetch_all(f"""SELECT {expr} k, count(*) FILTER (WHERE adj_type='DR') dr_n, count(*) FILTER (WHERE adj_type='CR') cr_n,
                                            coalesce(sum(amount) FILTER (WHERE adj_type='DR'),0) dr, coalesce(sum(amount) FILTER (WHERE adj_type='CR'),0) cr,
                                            coalesce(sum(amount),0) net FROM adjustments WHERE {where} GROUP BY 1 ORDER BY abs(sum(amount)) DESC NULLS LAST""", prm))
    by_zone = conv(db.fetch_all(f"SELECT coalesce(zone,'(blank)') zone, adj_type, count(*) n, sum(amount) amount FROM adjustments WHERE {where} GROUP BY 1,2 ORDER BY 1,2", prm))
    totals = db.fetch_one(f"""SELECT count(*) n, count(DISTINCT acc_no) accounts, coalesce(sum(amount) FILTER (WHERE adj_type='DR'),0) dr,
                                     coalesce(sum(amount) FILTER (WHERE adj_type='CR'),0) cr, coalesce(sum(amount),0) net
                              FROM adjustments WHERE {where}""", prm)
    zones = [r["z"] for r in db.fetch_all("SELECT DISTINCT coalesce(zone,'(blank)') z FROM adjustments WHERE period BETWEEN %(s)s AND %(e)s ORDER BY 1",
                                          {"s": start, "e": end})]
    return {"summary": conv(summary), "trend": conv(trend), "by_zone": by_zone, "by_zone_t": grouped("coalesce(zone,'(blank)')"),
            "by_reason": grouped(REASON), "by_category": grouped("coalesce(category,'(blank)')"),
            "totals": {k: (_f(v) if k in ("dr", "cr", "net") else v) for k, v in totals.items()},
            "zones": zones, "reasons": [r[0] for r in ADJ_REASONS] + ["Other"]}


def adjustments_items(start: date, end: date, zone=None, reason=None, adj_type=None, period=None, category=None, limit: int = 5000):
    where, prm = _adj_where(start, end, zone, reason, adj_type, period, category)
    rows = db.fetch_all(f"""SELECT period, acc_no, name, adj_date, adj_type, amount, particulars, {REASON} reason, zone, category,
                                   requested_by, approver_1, approver_2
                            FROM adjustments WHERE {where} ORDER BY period, adj_date, acc_no LIMIT {int(limit) + 1}""", prm)
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [{k: (_f(v) if k == "amount" else (v.isoformat() if hasattr(v, "isoformat") else v)) for k, v in r.items()} for r in rows],
            "truncated": more}


# ------------------------------------------------------------------
# DASHBOARD
# ------------------------------------------------------------------

def dashboard():
    latest = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE stage='POSTED'")["p"]
    trend = []
    if latest:
        start = date(latest.year - 1, latest.month, 1)
        trend = db.fetch_all(
            f"""SELECT period, sum(water) water, sum(sewer) sewer, sum(sanitation_levy) levy,
                      sum(water_billed) volume,
                      count(*) FILTER (WHERE acc_status IN {refdata.sql_in(refdata.status_codes("billed"))}) active
               FROM billing_listing WHERE stage='POSTED' AND period BETWEEN %(s)s AND %(e)s
               GROUP BY 1 ORDER BY 1""", {"s": start, "e": latest})
    coll = db.fetch_all(
        "SELECT period, sum(amount) amount FROM collections GROUP BY 1 ORDER BY 1 DESC LIMIT 12")
    run = db.fetch_one("SELECT id, period, summary, created_at FROM validation_runs ORDER BY id DESC LIMIT 1")
    counts = db.fetch_one(
        """SELECT (SELECT count(*) FROM uploads) uploads,
                  (SELECT count(*) FROM uploads WHERE status='failed') failed,
                  (SELECT count(*) FROM uploads WHERE status IN ('queued','processing')) pending""")
    iso = lambda r: {k: (v.isoformat() if hasattr(v, "isoformat") else (_f(v) if k != "active" else int(v)))
                     for k, v in r.items()}
    return {
        "latest_posted": latest.isoformat() if latest else None,
        "trend": [iso(r) for r in trend],
        "collections": [iso(r) for r in reversed(coll)],
        "latest_run": ({"id": run["id"], "period": run["period"].isoformat(), "summary": run["summary"],
                        "created_at": run["created_at"].isoformat()} if run else None),
        "uploads": counts,
    }


# ------------------------------------------------------------------
# ACCOUNT LOOKUP
# ------------------------------------------------------------------

def account(acc_no: str):
    listing = db.fetch_all(
        """SELECT period, stage, customer_name, zone, route, category, acc_status, service,
                  prev_rdg, cur_rdg, consp, water_billed, water, sewer, sanitation_levy, total_bill,
                  closing_bal, reading, exempt_type
           FROM billing_listing WHERE acc_no=%(a)s ORDER BY period DESC, stage LIMIT 72""", {"a": acc_no})
    sales = db.fetch_all(
        """SELECT period, invo_date, invoice_code, bill_type, amount, balance FROM sales
           WHERE acc_no=%(a)s ORDER BY invo_date DESC LIMIT 200""", {"a": acc_no})
    coll = db.fetch_all(
        """SELECT rcpt_date, rcpt_code, reference, bill_type, amount FROM collections
           WHERE acc_no=%(a)s ORDER BY rcpt_date DESC LIMIT 200""", {"a": acc_no})
    adj = db.fetch_all(
        """SELECT adj_date, adj_type, amount, particulars FROM adjustments
           WHERE acc_no=%(a)s ORDER BY adj_date DESC""", {"a": acc_no})
    val = db.fetch_all(
        """SELECT r.run_id, v.period, r.computed_water, r.computed_sewer, r.computed_levy,
                  r.billing_note, r.water_match, r.sewer_match, r.levy_match, r.flags
           FROM validation_results r JOIN validation_runs v ON v.id=r.run_id
           WHERE r.acc_no=%(a)s ORDER BY r.run_id DESC LIMIT 3""", {"a": acc_no})
    sewer = db.fetch_one("SELECT * FROM sewer_billing_method WHERE acc_no=%(a)s", {"a": acc_no})

    def clean(rows):
        out = []
        for r in rows:
            out.append({k: (v.isoformat() if hasattr(v, "isoformat") else
                            (float(v) if v.__class__.__name__ == "Decimal" else v)) for k, v in r.items()})
        return out
    return {"acc_no": acc_no, "listing": clean(listing), "sales": clean(sales), "collections": clean(coll),
            "adjustments": clean(adj), "validation": clean(val),
            "sewer_method": clean([sewer])[0] if sewer else None}
