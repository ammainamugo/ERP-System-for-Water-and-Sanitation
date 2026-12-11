"""Actuals that come straight from the billing data already in the system.

Keys
  sales:<item>[:zone=Z|:region=R]       invoiced amounts (by invoice date, within the billing month)
  salescount:<item>[:zone=..]           number of invoices (e.g. new connections)
  coll:total[:zone=..|:region=..]       receipts, excluding deposits and materials/fittings
  coll:all                              all receipts
  adj:gross | adj:net | adj:net_all     account adjustments (gross corrections and net, excluding
                                        payment transfers; net_all includes transfers)
  listing:<metric>[:zone=..|:region=..] figures from the posted billing listing (pre-billing if the
                                        month is not posted yet) - monthly only
Months with no data return None; days are available for sales, collections and adjustments.
"""
from collections import defaultdict
from datetime import date

import pandas as pd

from .. import db
from ..analysis import aging
from . import periods

SALES_GROUPS = {
    "water": ["water"], "water_all": ["water", "bulk", "kiosk"], "bulk": ["bulk"], "kiosk": ["kiosk"],
    "sewer": ["sewer"], "levy": ["levy"], "conn_w": ["conn_w"], "conn_s": ["conn_s"],
    "recon_w": ["recon_w"], "recon_s": ["recon_s"], "recon": ["recon_w", "recon_s"],
    "penalties": ["illegal", "misc", "other_pen"], "illegal": ["illegal"],
    "w": ["meter_test", "stolen", "misc", "other_pen"],
    "exh_cu": ["exh_cu"], "exh_co": ["exh_co"], "unblock": ["unblock"], "stolen": ["stolen"],
    "materials": ["materials"], "meter_test": ["meter_test"], "deposit": ["deposit"], "meter_rent": ["meter_rent"],
}
NOT_BILLED = {"deposit", "materials"}
NOT_OTHER = {"water", "bulk", "kiosk", "sewer", "deposit", "materials"}

LISTING_METRICS = ("water_conn", "sewer_conn", "active_water", "active_sewer", "active_accounts", "accounts_billed",
                   "meters_read", "water_m3", "water_kes", "sewer_kes", "tariff", "sewer_per_conn", "accounts")

ZONE_ALIASES = {"SITE": "SITE & SERVICE", "SITE AND SERVICES": "SITE & SERVICE", "HELLSGATE": "HELLS GATE",
                "MAI-MAHIU": "MAI MAHIU", "MAIMAHIU": "MAI MAHIU"}


def zone_name(z: str) -> str:
    z = (z or "").strip().upper()
    return ZONE_ALIASES.get(z, z)


def classify(bill_type: str, category: str) -> str:
    b = " ".join(str(bill_type or "").lower().split())
    c = str(category or "").lower()
    if b == "water bill":
        if "bulk" in c:
            return "bulk"
        if "prepaid" in c:
            return "kiosk"
        return "water"
    table = {"sewer bill": "sewer", "sanitation levy": "levy", "new connection water": "conn_w",
             "sewer-connection": "conn_s", "sewer connection": "conn_s", "reconnection fee water": "recon_w",
             "reconnection fee sewer": "recon_s", "miscellaneous": "misc", "other penalties": "other_pen",
             "exhauster services": "exh_cu", "company exhauster": "exh_co", "sewer unblocking": "unblock",
             "stolen meters": "stolen", "material / fittings": "materials", "meter test": "meter_test",
             "deposit": "deposit", "meter rent": "meter_rent"}
    if b in table:
        return table[b]
    if b.startswith("illegal connection"):
        return "illegal"
    return "other"


_cache: dict = {}


def _facts(fy: int):
    key = (fy, aging._data_version())
    if key in _cache:
        return _cache[key]
    if len(_cache) > 6:
        _cache.pop(next(iter(_cache)))
    lo, hi = periods.fy_start(fy), periods.fy_end(fy)
    zones = {r["zone"]: r["scheme"] for r in db.fetch_all("SELECT zone, scheme FROM zone_map")}

    s = db.query_df(
        "SELECT period, invo_date, bill_type, category, zone, sum(amount) amount, count(*) n "
        "FROM sales WHERE period BETWEEN %s AND %s GROUP BY 1,2,3,4,5", (lo, hi))
    if len(s):
        s["item"] = [classify(b, c) for b, c in zip(s["bill_type"], s["category"])]
        s["day"] = [_in_month(d, p) for d, p in zip(s["invo_date"], s["period"])]
        s["zone"] = s["zone"].fillna("").map(zone_name)
        s["region"] = s["zone"].map(lambda z: zones.get(z, ""))
        s["amount"] = s["amount"].astype(float)
    c = db.query_df(
        "SELECT date_trunc('month', c.rcpt_date)::date period, c.rcpt_date, c.bill_type, coalesce(a.zone,'') zone, "
        "sum(c.amount) amount FROM collections c LEFT JOIN account_dim a ON a.acc_no = c.acc_no "
        "WHERE c.rcpt_date BETWEEN %s AND %s GROUP BY 1,2,3,4", (lo, hi))
    if len(c):
        c["item"] = [classify(b, "") for b in c["bill_type"]]
        c["day"] = c["rcpt_date"]
        c["zone"] = c["zone"].map(zone_name)
        c["region"] = c["zone"].map(lambda z: zones.get(z, ""))
        c["amount"] = c["amount"].astype(float)
    a = db.query_df(
        "SELECT period, adj_date, amount, coalesce(particulars,'') particulars FROM adjustments "
        "WHERE period BETWEEN %s AND %s", (lo, hi))
    if len(a):
        a["day"] = [_adj_day(d, p) for d, p in zip(a["adj_date"], a["period"])]
        a["transfer"] = a["particulars"].str.contains("transfer", case=False)
        a["amount"] = a["amount"].astype(float)
    from .. import refdata  # water / sewer services and billed statuses: Settings
    W, S = refdata.service_codes("water"), refdata.service_codes("sewer")
    A, B = refdata.status_codes("billed"), refdata.service_codes("billing_run")
    listing = db.query_df(
        """WITH p AS (SELECT period, CASE WHEN bool_or(stage='POSTED') THEN 'POSTED' ELSE 'PRE' END stage
                      FROM billing_listing WHERE period BETWEEN %s AND %s GROUP BY period)
           SELECT l.period, coalesce(l.zone,'') zone,
             count(*) accounts,
             count(*) FILTER (WHERE l.service = ANY(%s)) water_conn,
             count(*) FILTER (WHERE l.service = ANY(%s)) sewer_conn,
             count(*) FILTER (WHERE l.service = ANY(%s) AND l.acc_status = ANY(%s)) active_water,
             count(*) FILTER (WHERE l.service = ANY(%s) AND l.acc_status = ANY(%s)) active_sewer,
             count(*) FILTER (WHERE l.acc_status = ANY(%s) AND l.service = ANY(%s)) active_accounts,
             count(*) FILTER (WHERE coalesce(l.reading,'') <> '') accounts_billed,
             count(*) FILTER (WHERE upper(coalesce(l.reading,'')) = 'ACTUAL') meters_read,
             coalesce(sum(l.water_billed),0) water_m3, coalesce(sum(l.water),0) water_kes, coalesce(sum(l.sewer),0) sewer_kes
           FROM billing_listing l JOIN p ON p.period = l.period AND p.stage = l.stage
           GROUP BY 1,2""", (lo, hi, W, S, W, A, S, A, A, B))
    if len(listing):
        listing["zone"] = listing["zone"].map(zone_name)
        listing["region"] = listing["zone"].map(lambda z: zones.get(z, ""))
        for col in ("water_m3", "water_kes", "sewer_kes"):
            listing[col] = listing[col].astype(float)
    f = {"sales": s, "coll": c, "adj": a, "listing": listing, "months": periods.months(fy),
         "sales_months": set(s["period"]) if len(s) else set(),
         "coll_months": set(c["period"]) if len(c) else set(),
         "adj_months": set(a["period"]) if len(a) else set(),
         "listing_months": set(listing["period"]) if len(listing) else set()}
    _cache[key] = f
    return f


def _in_month(d, p):
    if d is None or pd.isna(d):
        return periods.month_end(p)
    if (d.year, d.month) == (p.year, p.month):
        return d
    return periods.month_end(p) if d > p else p


def _adj_day(d, p):
    """Adjustment dates in some files were read month-first; put a date that falls outside its
    month back in (swapping day and month when that fits)."""
    if d is None or pd.isna(d):
        return periods.month_end(p)
    if (d.year, d.month) == (p.year, p.month):
        return d
    if d.day == p.month and d.month <= 28:
        try:
            return date(p.year, p.month, d.month)
        except ValueError:
            pass
    return periods.month_end(p)


def _parse(key: str):
    parts = key.split(":")
    kind, item = parts[0], (parts[1] if len(parts) > 1 else "")
    flt = {}
    for p in parts[2:]:
        if "=" in p:
            k, v = p.split("=", 1)
            flt[k] = zone_name(v) if k == "zone" else v.upper()
    return kind, item, flt


def _filter(df, flt):
    for k, v in flt.items():
        if k in df.columns:
            df = df[df[k] == v]
    return df


def _sales_items(item):
    if item == "billed":
        return lambda x: x not in NOT_BILLED
    if item == "other":
        return lambda x: x not in NOT_OTHER
    items = set(SALES_GROUPS.get(item, [item]))
    return lambda x: x in items


def is_daily(key: str) -> bool:
    return key.split(":")[0] in ("sales", "salescount", "coll", "adj")


def monthly(fy: int, key: str) -> list:
    """12 monthly values (None where the month has no data)."""
    f = _facts(fy)
    kind, item, flt = _parse(key)
    out = [None] * 12
    if kind in ("sales", "salescount"):
        df = f["sales"]
        have = f["sales_months"]
        if len(df):
            pick = _sales_items(item)
            df = _filter(df[df["item"].map(pick)], flt)
            col = "n" if kind == "salescount" else "amount"
            g = df.groupby("period")[col].sum()
        for i, m in enumerate(f["months"]):
            if m in have:
                out[i] = float(g.get(m, 0.0)) if len(f["sales"]) else 0.0
    elif kind == "coll":
        df = f["coll"]
        have = f["coll_months"]
        if len(df):
            if item != "all":
                df = df[~df["item"].isin(NOT_BILLED)]
            df = _filter(df, flt)
            g = df.groupby("period")["amount"].sum()
        for i, m in enumerate(f["months"]):
            if m in have:
                out[i] = float(g.get(m, 0.0))
    elif kind == "adj":
        df = f["adj"]
        have = f["adj_months"] | f["sales_months"]
        g = _adj_group(df, item, "period")
        for i, m in enumerate(f["months"]):
            if m in have:
                out[i] = float(g.get(m, 0.0)) if g is not None else 0.0
    elif kind == "listing":
        df = f["listing"]
        have = f["listing_months"]
        if len(df):
            df = _filter(df, flt)
            g = df.groupby("period").sum(numeric_only=True)
        for i, m in enumerate(f["months"]):
            if m not in have:
                continue
            r = g.loc[m] if len(df) and m in g.index else None
            if r is None:
                out[i] = 0.0
            elif item == "tariff":
                out[i] = float(r["water_kes"] / r["water_m3"]) if r["water_m3"] else None
            elif item == "sewer_per_conn":
                out[i] = float(r["sewer_kes"] / r["active_sewer"]) if r["active_sewer"] else None
            else:
                out[i] = float(r[item])
    return out


def _adj_group(df, item, by):
    if not len(df):
        return None
    if item == "net_all":
        return df.groupby(by)["amount"].sum()
    d = df[~df["transfer"]]
    if item == "gross":
        return d.assign(a=d["amount"].abs()).groupby(by)["a"].sum()
    return d.groupby(by)["amount"].sum()          # net


def daily(fy: int, key: str, month: date) -> dict:
    """{day: value} for one month, or {} if the key has no daily figures."""
    f = _facts(fy)
    kind, item, flt = _parse(key)
    out = defaultdict(float)
    if kind in ("sales", "salescount") and month in f["sales_months"]:
        df = f["sales"]
        df = _filter(df[(df["period"] == month) & df["item"].map(_sales_items(item))], flt)
        col = "n" if kind == "salescount" else "amount"
        for d, v in df.groupby("day")[col].sum().items():
            out[d] += float(v)
    elif kind == "coll" and month in f["coll_months"]:
        df = f["coll"]
        df = df[df["period"] == month]
        if item != "all":
            df = df[~df["item"].isin(NOT_BILLED)]
        for d, v in _filter(df, flt).groupby("day")["amount"].sum().items():
            out[d] += float(v)
    elif kind == "adj":
        df = f["adj"]
        if len(df):
            g = _adj_group(df[df["period"] == month], item, "day")
            for d, v in (g.items() if g is not None else []):
                out[d] += float(v)
    else:
        return {}
    return dict(out)


def available_months(fy: int) -> list[date]:
    f = _facts(fy)
    return sorted(f["sales_months"] | f["coll_months"])
