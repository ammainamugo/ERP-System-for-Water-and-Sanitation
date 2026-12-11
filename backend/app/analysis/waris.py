"""WARIS / WASREB reports (the '25.26' workbooks), for any From / To month range.

Each report returns the same shape, so one screen and one Excel exporter serve all:
  {"key", "title", "source", "months": [iso...], "tables": [
      {"title", "unit", "kind": "flow"|"stock", "rows": [{"label", "values", "total"}],
       "total": {"values", "total"} | None, "bold": [labels]}],
   "notes": [...]}

Definitions reproduce the workbooks (checked against Jul 2025 - Jun 2026):
  * Active connection status = ON, CONP, CHECK METER, CORT; inactive = any other status
  * Volume billed excludes CHECK METER accounts
  * Sewer figures from the listing cover WATER_AND_SEWER + SEWER_ONLY accounts
  * Other revenue / collections are grouped into WASREB lines with the bill_type_map
"""
from collections import defaultdict
from datetime import date

import pandas as pd

from .. import db
from . import wasreb_map

from .. import refdata  # active statuses and water / sewer services: Settings

REPORTS = {
    "revenue": "Revenue (sales) – WASREB",
    "collections": "Collections – WASREB",
    "adjustments": "Adjustments",
    "volume": "Volume billed",
    "billing_sales": "Billing sales (listing)",
    "water_coverage": "Water coverage (connections)",
    "sewer_coverage": "Sewer coverage (connections)",
    "active": "Active connections",
}


def months_between(start: date, end: date):
    return [p.date() for p in pd.date_range(start, end, freq="MS")]


def _pivot(rows, months, label_key="label", value_key="v"):
    """rows: [{period, label, v}] -> {label: [values per month]}"""
    idx = {m: i for i, m in enumerate(months)}
    out = defaultdict(lambda: [0.0] * len(months))
    for r in rows:
        i = idx.get(r["period"])
        if i is not None:
            out[r[label_key] or "(blank)"][i] += float(r[value_key] or 0)
    return out


def _lines(rows, months):
    """[{period, bill_type, v}] -> {WASREB line: [values per month]} using the mapping rules."""
    m = wasreb_map.mapping()
    cache = {}
    for r in rows:
        bt = r["bill_type"]
        if bt not in cache:
            cache[bt] = wasreb_map.line_for(bt, m)
        r["label"] = cache[bt]
    return _pivot(rows, months)


def _table(title, data: dict, months, unit="KES", kind="flow", order=None, total=True, bold=()):
    labels = order if order is not None else sorted(data)
    rows = []
    for lab in labels:
        vals = data.get(lab, [0.0] * len(months))
        rows.append({"label": lab, "values": [round(v, 2) for v in vals],
                     "total": round(sum(vals), 2) if kind == "flow" else round(vals[-1], 2) if vals else 0})
    tot = None
    if total:
        cols = [round(sum(r["values"][i] for r in rows if r["label"] not in bold), 2) for i in range(len(months))]
        tot = {"values": cols, "total": round(sum(cols), 2) if kind == "flow" else (cols[-1] if cols else 0)}
    return {"title": title, "unit": unit, "kind": kind, "rows": rows, "total": tot, "bold": list(bold)}


def _zone_filter(alias="l", zone=None, scheme=None):
    sql, params = "", {}
    if zone:
        sql += f" AND {alias}.zone = %(zone)s"
        params["zone"] = zone
    if scheme:
        sql += f" AND {alias}.zone IN (SELECT zone FROM zone_map WHERE scheme = %(scheme)s)"
        params["scheme"] = scheme
    return sql, params


# ------------------------------------------------------------------ revenue (sales)

def revenue(start, end, zone=None, scheme=None):
    months = months_between(start, end)
    zf, zp = _zone_filter("s", zone, scheme)
    p = {"s": start, "e": end, **zp}
    base = f"FROM sales s WHERE s.period BETWEEN %(s)s AND %(e)s{zf}"
    water = _pivot(db.fetch_all(f"SELECT period, category label, sum(amount) v {base} AND bill_type='Water Bill' GROUP BY 1,2", p), months)
    sewer = _pivot(db.fetch_all(f"SELECT period, category label, sum(amount) v {base} AND bill_type='Sewer Bill' GROUP BY 1,2", p), months)
    other = _pivot(db.fetch_all(f"SELECT period, bill_type label, sum(amount) v {base} AND bill_type NOT IN ('Water Bill','Sewer Bill') GROUP BY 1,2", p), months)
    lines = _lines(db.fetch_all(f"SELECT period, bill_type, sum(amount) v {base} GROUP BY 1,2", p), months)
    adj_zf, adj_p = _zone_filter("a", zone, scheme)
    adj = _pivot(db.fetch_all(
        f"SELECT period, 'Adjustments' label, sum(amount) v FROM adjustments a "
        f"WHERE period BETWEEN %(s)s AND %(e)s{adj_zf} GROUP BY 1,2", {"s": start, "e": end, **adj_p}), months)

    z = [0.0] * len(months)
    add = lambda *xs: [sum(v) for v in zip(*xs)] if xs else z
    other_op = add(*[lines.get(l, z) for l in wasreb_map.OPERATING_OTHER])
    operating = add(lines.get("Water", z), lines.get("Sewer", z), other_op, adj.get("Adjustments", z))
    total_rev = add(operating, lines.get("Sanitation levy", z), lines.get("Materials/Fittings", z))
    all_inv = add(*lines.values()) if lines else z
    summary = {"Water sales": lines.get("Water", z), "Sewer sales": lines.get("Sewer", z),
               **{l: lines.get(l, z) for l in wasreb_map.OPERATING_OTHER},
               "Total other operating revenue": other_op, "Adjustments": adj.get("Adjustments", z),
               "Total operating revenues": operating, "Water deposits": lines.get("Water deposits", z),
               "Sanitation levy": lines.get("Sanitation levy", z),
               "Materials/Fittings": lines.get("Materials/Fittings", z),
               "Total revenue (operating + levy + materials)": total_rev,
               "All invoices (incl. deposits)": all_inv}
    order = list(summary)
    bold = ["Total other operating revenue", "Total operating revenues",
            "Total revenue (operating + levy + materials)", "All invoices (incl. deposits)"]
    return {"tables": [
        _table("WASREB revenue summary", summary, months, order=order, total=False, bold=bold),
        _table("Water sales by category", water, months),
        _table("Sewer sales by category", sewer, months),
        _table("Other sales by bill type", other, months),
    ], "months": months, "notes": [
        "Source: invoices (Sales summary per bill type), grouped by the invoice month.",
        "Total operating revenues = water + sewer + other operating lines + adjustments; "
        "total revenue adds sanitation levy and materials/fittings (deposits excluded), as in the 25.26 workbook.",
        "Bill types map to WASREB lines in Settings > WASREB mapping.",
    ]}


# ------------------------------------------------------------------ collections

def collections(start, end, zone=None, scheme=None):
    months = months_between(start, end)
    zf, zp = _zone_filter("d", zone, scheme)
    p = {"s": start, "e": end, **zp}
    base = (f"FROM collections c LEFT JOIN account_dim d ON d.acc_no = c.acc_no "
            f"WHERE c.period BETWEEN %(s)s AND %(e)s{zf}")
    ws = _pivot(db.fetch_all(
        f"SELECT c.period, coalesce(c.category, d.category, '(unknown account)') label, sum(c.amount) v {base} "
        f"AND c.bill_type IN ('Water Bill','Sewer Bill') GROUP BY 1,2", p), months)
    by_type = _pivot(db.fetch_all(
        f"SELECT c.period, c.bill_type label, sum(c.amount) v {base} GROUP BY 1,2", p), months)
    lines = _lines(db.fetch_all(f"SELECT c.period, c.bill_type, sum(c.amount) v {base} GROUP BY 1,2", p), months)
    z = [0.0] * len(months)
    add = lambda *xs: [sum(v) for v in zip(*xs)] if xs else z
    op_lines = [l for l in wasreb_map.OPERATING_OTHER if l != "Others"]
    op = add(*[lines.get(l, z) for l in op_lines])
    non_op = ["Water deposits", "Materials/Fittings", "Sanitation levy", "Others"]
    nonop = add(*[lines.get(l, z) for l in non_op])
    ws_total = add(lines.get("Water", z), lines.get("Sewer", z))
    other_total = add(op, nonop)
    summary = {"Water & sewer collections": ws_total,
               **{l: lines.get(l, z) for l in op_lines},
               "Total other operating collections": op,
               "Deposits": lines.get("Water deposits", z), "Materials/Fittings": lines.get("Materials/Fittings", z),
               "Sanitation levy": lines.get("Sanitation levy", z), "Other collection": lines.get("Others", z),
               "Total deposits, levy, materials and other": nonop,
               "Total other collections": other_total,
               "Total collection": add(ws_total, other_total)}
    bold = ["Total other operating collections", "Total deposits, levy, materials and other",
            "Total other collections", "Total collection"]
    return {"tables": [
        _table("WASREB collection summary", summary, months, order=list(summary), total=False, bold=bold),
        _table("Water & sewer collections by category", ws, months),
        _table("Collections by bill type", by_type, months),
    ], "months": months, "notes": [
        "Source: receipts (Collection per bill type details), by receipt month.",
        "Category comes from the receipt file when present, otherwise from the account's latest billing listing.",
    ]}


# ------------------------------------------------------------------ adjustments

def adjustments(start, end, zone=None, scheme=None):
    months = months_between(start, end)
    zf, zp = _zone_filter("a", zone, scheme)
    p = {"s": start, "e": end, **zp}
    base = (f"FROM adjustments a LEFT JOIN account_dim d ON d.acc_no = a.acc_no "
            f"WHERE a.period BETWEEN %(s)s AND %(e)s{zf}")
    cat = "coalesce(a.category, d.category, '(unknown account)')"
    amount = _pivot(db.fetch_all(f"SELECT a.period, {cat} label, sum(a.amount) v {base} GROUP BY 1,2", p), months)
    count = _pivot(db.fetch_all(f"SELECT a.period, {cat} label, count(*) v {base} GROUP BY 1,2", p), months)
    typ = _pivot(db.fetch_all(f"SELECT a.period, CASE WHEN a.adj_type='DR' THEN 'Debits (DR)' ELSE 'Credits (CR)' END label, "
                              f"sum(a.amount) v {base} GROUP BY 1,2", p), months)
    return {"tables": [
        _table("Sum of adjustments by category", amount, months),
        _table("Number of adjustments by category", count, months, unit="count"),
        _table("Debits and credits", typ, months),
    ], "months": months, "notes": ["Source: adjustment reports. Category from the account's billing listing."]}


# ------------------------------------------------------------------ listing based

def _listing(sql_select, where, start, end, zone, scheme, months):
    zf, zp = _zone_filter("l", zone, scheme)
    return _pivot(db.fetch_all(
        f"SELECT l.period, l.category label, {sql_select} v FROM billing_listing l "
        f"WHERE l.stage='POSTED' AND l.period BETWEEN %(s)s AND %(e)s AND {where}{zf} GROUP BY 1,2",
        {"s": start, "e": end, "a4": refdata.status_codes("active_connection"), "w": refdata.service_codes("water"),
         "sw": refdata.service_codes("sewer"), **zp}), months)


def volume(start, end, zone=None, scheme=None):
    months = months_between(start, end)
    R = refdata
    excl = f"coalesce(l.acc_status,'') NOT IN {R.sql_in(R.status_codes(group='CHECK'))}"
    wo_in, ws_in, so_in = R.sql_in(R.service_codes_exact(True, False)), R.sql_in(R.service_codes_exact(True, True)), R.sql_in(R.service_codes_exact(False, True))
    wo = _listing("sum(l.water_billed)", f"l.service IN {wo_in} AND {excl}", start, end, zone, scheme, months)
    ws = _listing("sum(l.water_billed)", f"l.service IN {ws_in} AND {excl}",
                  start, end, zone, scheme, months)
    tw = _listing("sum(l.water_billed)", f"l.service = ANY(%(w)s) AND {excl}", start, end, zone, scheme, months)
    so = _listing("sum(l.sewer_billed)", f"l.service IN {so_in} AND {excl}", start, end, zone, scheme, months)
    sw = _listing("sum(l.sewer_billed)", f"l.service IN {ws_in} AND {excl}",
                  start, end, zone, scheme, months)
    return {"tables": [
        _table("Water volume billed – water only accounts", wo, months, unit="m3"),
        _table("Water volume billed – water & sewer accounts", ws, months, unit="m3"),
        _table("Total water volume billed", tw, months, unit="m3"),
        _table("Sewer volume billed – sewer only accounts", so, months, unit="m3"),
        _table("Sewer volume billed – water & sewer accounts", sw, months, unit="m3"),
    ], "months": months, "notes": ["Source: posted billing listings (Water Billed / Sewer Billed columns). "
                                   "CHECK METER accounts are excluded, as in the VOL BILLED ANALYSIS sheet."]}


def billing_sales(start, end, zone=None, scheme=None):
    months = months_between(start, end)
    water = _listing("sum(l.water)", "TRUE", start, end, zone, scheme, months)
    sewer = _listing("sum(l.sewer)", "l.service = ANY(%(sw)s)", start, end, zone, scheme, months)
    tw = _table("Water sales by category", water, months)
    ts = _table("Sewer sales by category (water & sewer and sewer only accounts)", sewer, months)
    both = {"Water": tw["total"]["values"], "Sewer": ts["total"]["values"]}
    tot = _table("Water + sewer", both, months)
    return {"tables": [tw, ts, tot], "months": months,
            "notes": ["Source: posted billing listings (Water and Sewer columns)."]}


def _coverage(services_param, label, start, end, zone, scheme):
    months = months_between(start, end)
    total = _listing("count(*)", f"l.service = ANY(%({services_param})s)", start, end, zone, scheme, months)
    inactive = _listing("count(*)", f"l.service = ANY(%({services_param})s) AND coalesce(l.acc_status,'') <> ALL(%(a4)s)",
                        start, end, zone, scheme, months)
    active = {k: [t - i for t, i in zip(v, inactive.get(k, [0] * len(months)))] for k, v in total.items()}
    return {"tables": [
        _table(f"{label} connections – all statuses", total, months, unit="count", kind="stock"),
        _table(f"{label} connections – inactive", inactive, months, unit="count", kind="stock"),
        _table(f"{label} connections – active", active, months, unit="count", kind="stock"),
    ], "months": months, "notes": [
        "Active = ON, CONP, CHECK METER or CORT; inactive = every other status. "
        "The Total column shows the last month in the range."]}


def water_coverage(start, end, zone=None, scheme=None):
    r = _coverage("w", "Water", start, end, zone, scheme)
    r["notes"].insert(0, "Water connections = WATER_ONLY and WATER_AND_SEWER accounts.")
    return r


def sewer_coverage(start, end, zone=None, scheme=None):
    r = _coverage("sw", "Sewer", start, end, zone, scheme)
    r["notes"].insert(0, "Sewer connections = WATER_AND_SEWER and SEWER_ONLY accounts.")
    return r


def active(start, end, zone=None, scheme=None):
    months = months_between(start, end)
    allsvc = _listing("count(*)", "l.acc_status = ANY(%(a4)s)", start, end, zone, scheme, months)
    water = _listing("count(*)", "l.acc_status = ANY(%(a4)s) AND l.service = ANY(%(w)s)", start, end, zone, scheme, months)
    sewer = _listing("count(*)", "l.acc_status = ANY(%(a4)s) AND l.service = ANY(%(sw)s)", start, end, zone, scheme, months)
    return {"tables": [
        _table("Active connections – all services", allsvc, months, unit="count", kind="stock"),
        _table("Active water connections", water, months, unit="count", kind="stock"),
        _table("Active sewer connections", sewer, months, unit="count", kind="stock"),
    ], "months": months, "notes": ["Active = ON, CONP, CHECK METER or CORT. The Total column shows the last month."]}


FUNCS = {"revenue": revenue, "collections": collections, "adjustments": adjustments, "volume": volume,
         "billing_sales": billing_sales, "water_coverage": water_coverage, "sewer_coverage": sewer_coverage,
         "active": active}
SOURCES = {"revenue": "sales", "collections": "collections", "adjustments": "adjustments"}


def run(key, start, end, zone=None, scheme=None):
    r = FUNCS[key](start, end, zone, scheme)
    r["months"] = [m.isoformat() for m in r["months"]]
    r["key"], r["title"] = key, REPORTS[key]
    return r
