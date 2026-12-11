"""Billing analysis: a month's listing compared with an earlier month, as in the
"Pre_Billing_Analysis" workbook (Analysis tab), plus a financial-year comparison.

Sections, with the same account selections as the workbook's pivot tables:

  reading_water   meter reading completion, water accounts: status ON/CONP/CORT/CHECK METER
                  this month and last, service water-only or water & sewer, routes other than
                  CBD / NO ROUTE / NO ROUTE KBT
  consumption     volume billed (m3): status ON/CONP/CORT, water services
  water           water bill: water services, all statuses
  sewer           sewer bill: sewer-only and water & sewer
  total           total bill: every account
  reading_sewer   meter reading completion, sewer-only accounts: active both months
  estimates       estimated reads by field reason (exempt type): status ON/CONP/CORT, water
                  services, reasons recorded by readers (system codes such as OVER-CONSUMPTION
                  or LAST-BILL-ESTIMATE are left out)

Each account in the chosen month is matched to the same account in the comparison
month; accounts new this month count as 0 last month (as the workbook's IFERROR does).
"""
from datetime import date
from io import BytesIO

import pandas as pd

from .. import db
from .aging import _data_version

from .. import refdata  # status and service meanings: Settings → Account statuses / Service types


def _act4():   # active connections
    return refdata.status_codes("active_connection")


def _act3():   # active connections that are customers (not check meters)
    return refdata.status_codes("active_connection", exclude_group="CHECK")
UNREAD_ROUTES = ["CBD", "NO ROUTE", "NO ROUTE KBT"]
SYSTEM_EXEMPT = ["INSTITUTION", "LAST-BILL-ESTIMATE", "METER-REVERSING", "NONE", "OVER-CONSUMPTION", "UNDER-"]

SECTIONS = {
    "reading_water": {"title": "Meter reading status – water", "kind": "reading",
                      "rule": "Status ON, CONP, CORT or CHECK METER this month and last; water-only or water & sewer; "
                              "routes other than CBD, NO ROUTE and NO ROUTE KBT."},
    "consumption": {"title": "Consumption (m³ billed)", "kind": "compare", "cur": "water_billed", "prev": "p_water_billed",
                    "unit": "m3", "rule": "Status ON, CONP or CORT; water-only or water & sewer."},
    "water": {"title": "Water bill", "kind": "compare", "cur": "water", "prev": "p_water", "unit": "KES",
              "rule": "Water-only or water & sewer; all statuses."},
    "sewer": {"title": "Sewer bill", "kind": "compare", "cur": "sewer", "prev": "p_sewer", "unit": "KES",
              "rule": "Sewer-only or water & sewer; all statuses."},
    "total": {"title": "Total billing", "kind": "compare", "cur": "total_bill", "prev": "p_total", "unit": "KES",
              "rule": "Every account."},
    "reading_sewer": {"title": "Meter reading status – sewer only", "kind": "reading",
                      "rule": "Sewer-only; status ON, CONP, CORT or CHECK METER this month and last."},
    "estimates": {"title": "Exception analysis – estimates", "kind": "matrix",
                  "rule": "Estimated reads by the reason the reader recorded (exempt type); status ON, CONP or CORT; "
                          "water services. System codes (" + ", ".join(SYSTEM_EXEMPT) + ") are left out."},
}
GROUPS = {"zone": "Zone", "scheme": "Scheme", "route": "Route", "category": "Category", "service": "Service"}
FILTER_COLS = {"scheme": "scheme", "zone": "zone", "route": "route", "category": "category",
               "service": "service", "status": "acc_status"}
NUM = ["water_billed", "water", "sewer", "sanitation_levy", "total_bill", "consp", "cur_rdg", "prev_rdg",
       "p_water_billed", "p_water", "p_sewer", "p_total", "p_cur_rdg"]


# ------------------------------------------------------------------ data

def months():
    """Months with a listing, and which stages each has."""
    rows = db.fetch_all("SELECT period, array_agg(DISTINCT stage) stages FROM billing_listing GROUP BY 1 ORDER BY 1")
    return [{"period": r["period"].isoformat(), "stages": sorted(r["stages"])} for r in rows]


def default_args(period: date | None, stage: str | None, compare: date | None):
    ms = months()
    if not ms:
        raise ValueError("No billing listing loaded yet")
    if period is None:
        period = date.fromisoformat(ms[-1]["period"])
    have = next((m["stages"] for m in ms if m["period"] == period.isoformat()), [])
    if not have:
        raise ValueError(f"No listing loaded for {period:%B %Y}")
    if stage not in have:
        stage = "PRE" if "PRE" in have else "POSTED"
    if compare is None:
        earlier = [date.fromisoformat(m["period"]) for m in ms
                   if "POSTED" in m["stages"] and date.fromisoformat(m["period"]) < period]
        compare = earlier[-1] if earlier else None
    return period, stage, compare


_cache: dict = {}


def frame(period: date, stage: str, compare: date | None) -> pd.DataFrame:
    key = (period, stage, compare, _data_version())
    if key not in _cache:
        if len(_cache) > 6:
            _cache.pop(next(iter(_cache)))
        _cache[key] = db.query_df(
            """SELECT c.acc_no, c.customer_name, c.zone, coalesce(z.scheme, 'UNMAPPED') scheme, c.route,
                      c.category, c.service, c.acc_status, nullif(trim(c.reading), '') reading, c.exempt_type,
                      c.cur_rdg, c.prev_rdg, c.consp, c.water_billed, c.water, c.sewer, c.sanitation_levy,
                      c.total_bill, (p.acc_no IS NOT NULL) in_prev, p.acc_status p_status,
                      nullif(trim(p.reading), '') p_reading, p.cur_rdg p_cur_rdg, p.water_billed p_water_billed,
                      p.water p_water, p.sewer p_sewer, p.total_bill p_total
               FROM billing_listing c
               LEFT JOIN billing_listing p ON p.acc_no = c.acc_no AND p.stage = 'POSTED' AND p.period = %(cmp)s
               LEFT JOIN zone_map z ON z.zone = c.zone
               WHERE c.stage = %(st)s AND c.period = %(p)s""",
            {"p": period, "st": stage, "cmp": compare})
        df = _cache[key]
        for c in NUM:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
        for c in ["p_water_billed", "p_water", "p_sewer", "p_total"]:
            df[c] = df[c].fillna(0.0)
    return _cache[key].copy()


def _filter(df: pd.DataFrame, filters: dict) -> pd.DataFrame:
    for k, vals in filters.items():
        if vals:
            df = df[df[FILTER_COLS[k]].isin(vals)]
    return df


def section_mask(df: pd.DataFrame, key: str) -> pd.Series:
    st, pst, svc = df["acc_status"], df["p_status"], df["service"]
    ACT4, ACT3 = _act4(), _act3()
    WATER, SEWER = refdata.service_codes("water"), refdata.service_codes("sewer")
    if key == "reading_water":
        return st.isin(ACT4) & pst.isin(ACT4) & svc.isin(WATER) & ~df["route"].fillna("").isin(UNREAD_ROUTES)
    if key == "reading_sewer":
        return st.isin(ACT4) & pst.isin(ACT4) & svc.isin(refdata.service_codes_exact(False, True))
    if key == "consumption":
        return st.isin(ACT3) & svc.isin(WATER)
    if key == "water":
        return svc.isin(WATER)
    if key == "sewer":
        return svc.isin(SEWER)
    if key == "total":
        return pd.Series(True, index=df.index)
    if key == "estimates":
        ex = df["exempt_type"].fillna("").str.strip()
        return st.isin(ACT3) & svc.isin(WATER) & (ex != "") & ~ex.str.upper().isin(SYSTEM_EXEMPT)
    raise ValueError(f"Unknown section {key}")


def _var(cur, prev):
    return float((cur - prev) / prev) if prev else None


# ------------------------------------------------------------------ summaries

def analysis(period=None, stage=None, compare=None, group="zone", filters=None):
    period, stage, compare = default_args(period, stage, compare)
    group = group if group in GROUPS else "zone"
    df = _filter(frame(period, stage, compare), filters or {})
    df["g"] = df[group].fillna("(blank)")
    out = {"period": period.isoformat(), "stage": stage, "compare": compare.isoformat() if compare else None,
           "group": group, "group_label": GROUPS[group], "months": months(), "sections": {},
           "accounts": int(len(df)), "new_accounts": int((~df["in_prev"]).sum())}
    for key, meta in SECTIONS.items():
        d = df[section_mask(df, key)]
        if meta["kind"] == "reading":
            rt = d["reading"].fillna("").str.upper()
            g = pd.DataFrame({"g": d["g"], "n": 1, "read": (rt != "").astype(int), "actual": (rt == "ACTUAL").astype(int),
                              "estimate": (rt == "ESTIMATE").astype(int), "average": (rt == "AVERAGE").astype(int)})
            rows = g.groupby("g").sum().reset_index()
            rows["not_read"] = rows["n"] - rows["read"]
            tot = rows[["n", "read", "not_read", "actual", "estimate", "average"]].sum()
            sec = {"rows": [{"label": r.g, **{k: int(getattr(r, k)) for k in ("n", "read", "not_read", "actual", "estimate", "average")},
                             "rate": float(r.read / r.n) if r.n else None} for r in rows.sort_values("n", ascending=False).itertuples()],
                   "total": {**{k: int(v) for k, v in tot.items()}, "rate": float(tot["read"] / tot["n"]) if tot["n"] else None}}
        elif meta["kind"] == "compare":
            c, p = meta["cur"], meta["prev"]
            dd = pd.DataFrame({"g": d["g"], "cur": d[c].fillna(0.0), "prev": d[p], "n": 1,
                               "up": (d[c].fillna(0) > d[p]).astype(int), "down": (d[c].fillna(0) < d[p]).astype(int)})
            rows = dd.groupby("g").sum().reset_index().sort_values("cur", ascending=False)
            tc, tp = float(dd["cur"].sum()), float(dd["prev"].sum())
            sec = {"unit": meta["unit"],
                   "rows": [{"label": r.g, "prev": float(r.prev), "cur": float(r.cur), "diff": float(r.cur - r.prev),
                             "var": _var(r.cur, r.prev), "n": int(r.n), "up": int(r.up), "down": int(r.down)}
                            for r in rows.itertuples()],
                   "total": {"prev": tp, "cur": tc, "diff": tc - tp, "var": _var(tc, tp), "n": int(len(dd)),
                             "up": int(dd["up"].sum()), "down": int(dd["down"].sum())}}
        else:
            ex = d["exempt_type"].str.strip()
            ct = pd.crosstab(ex, d["g"])
            groups = list(ct.sum().sort_values(ascending=False).index)
            types = list(ct.sum(axis=1).sort_values(ascending=False).index)
            sec = {"groups": groups, "types": types,
                   "cells": {t: {g: int(ct.at[t, g]) for g in groups if ct.at[t, g]} for t in types},
                   "row_totals": {t: int(ct.loc[t].sum()) for t in types},
                   "col_totals": {g: int(ct[g].sum()) for g in groups}, "total": int(ct.values.sum()) if len(ct) else 0}
        out["sections"][key] = {**meta, **sec}
    return out


# ------------------------------------------------------------------ accounts behind a figure

DETAIL = ["acc_no", "customer_name", "zone", "route", "category", "service", "acc_status", "p_status",
          "reading", "p_reading", "exempt_type"]


def cell(period, stage, compare, group, filters, section, label=None, measure="n", exempt=None):
    """Accounts making up one figure of the analysis."""
    period, stage, compare = default_args(period, stage, compare)
    if section not in SECTIONS:
        raise ValueError(f"Unknown section {section}")
    meta = SECTIONS[section]
    df = _filter(frame(period, stage, compare), filters or {})
    df = df[section_mask(df, section)]
    if label is not None:
        df = df[df[group].fillna("(blank)") == label]
    title = [meta["title"], label or "All"]
    if meta["kind"] == "reading":
        rt = df["reading"].fillna("").str.upper()
        sel = {"n": rt == rt, "read": rt != "", "not_read": rt == "", "actual": rt == "ACTUAL",
               "estimate": rt == "ESTIMATE", "average": rt == "AVERAGE"}.get(measure, rt == rt)
        df = df[sel]
        title.append({"n": "Accounts", "read": "Read", "not_read": "Not read", "actual": "Actual reads",
                      "estimate": "Estimated reads", "average": "Average reads"}.get(measure, ""))
        cols = DETAIL + ["prev_rdg", "p_cur_rdg", "cur_rdg", "consp"]
        df = df.sort_values(["zone", "route", "acc_no"])
    elif meta["kind"] == "compare":
        c, p = meta["cur"], meta["prev"]
        df = df.assign(cur=df[c].fillna(0.0), prev=df[p])
        df = df.assign(diff=df["cur"] - df["prev"])
        df = df.assign(var=[_var(a, b) for a, b in zip(df["cur"], df["prev"])])
        sel = {"up": df["diff"] > 0, "down": df["diff"] < 0, "new": ~df["in_prev"],
               "cur": df["cur"] != 0, "prev": df["prev"] != 0}.get(measure)
        if sel is not None:
            df = df[sel]
        title.append({"up": "Increased", "down": "Decreased", "new": "New this month", "cur": "This month",
                      "prev": "Last month", "diff": "Change"}.get(measure, "Accounts"))
        cols = DETAIL + ["prev", "cur", "diff", "var"]
        df = df.reindex(df["diff"].abs().sort_values(ascending=False).index)
    else:
        if exempt:
            df = df[df["exempt_type"].str.strip() == exempt]
            title.append(exempt)
        cols = DETAIL + ["prev_rdg", "cur_rdg", "consp", "water_billed"]
        df = df.sort_values(["zone", "route", "acc_no"])
    return " · ".join(t for t in title if t), meta, df[cols]


def cell_json(*a, **k):
    title, meta, df = cell(*a, **k)
    rows = df.astype(object).where(df.notna(), None).to_dict("records")
    s = {}
    if meta["kind"] == "compare":
        s = {"prev": float(df["prev"].sum()), "cur": float(df["cur"].sum()), "diff": float(df["diff"].sum())}
    return {"title": title, "kind": meta["kind"], "unit": meta.get("unit"), "count": len(df), "sums": s, "rows": rows}


HEAD = {"acc_no": "Account", "customer_name": "Customer name", "zone": "Zone", "route": "Route", "category": "Category",
        "service": "Service", "acc_status": "Status", "p_status": "Status last month", "reading": "Reading",
        "p_reading": "Reading last month", "exempt_type": "Exempt type", "prev_rdg": "Previous reading",
        "p_cur_rdg": "Last month's current reading", "cur_rdg": "Current reading", "consp": "Consumption",
        "water_billed": "Water billed (m³)", "prev": "Last month", "cur": "This month", "diff": "Change", "var": "Variance %"}


def cell_workbook(*a, **k) -> bytes:
    title, meta, df = cell(*a, **k)
    out = df.rename(columns=HEAD)
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        out.to_excel(xw, sheet_name="Accounts", index=False, startrow=2)
        wb, ws = xw.book, xw.sheets["Accounts"]
        ws.write(0, 0, title, wb.add_format({"bold": True, "font_size": 13}))
        ws.write(1, 0, f"{len(out):,} account{'s' if len(out) != 1 else ''}")
        money, pctf = wb.add_format({"num_format": "#,##0.00"}), wb.add_format({"num_format": "0.0%"})
        ws.set_column(0, 0, 12); ws.set_column(1, 1, 32); ws.set_column(2, len(out.columns) - 1, 15)
        for i, c in enumerate(df.columns):
            if c in ("prev", "cur", "diff", "consp", "water_billed", "prev_rdg", "cur_rdg", "p_cur_rdg"):
                ws.set_column(i, i, 15, money)
            if c == "var":
                ws.set_column(i, i, 12, pctf)
        ws.autofilter(2, 0, len(out) + 2, len(out.columns) - 1)
        ws.freeze_panes(3, 2)
    return buf.getvalue()


# ------------------------------------------------------------------ whole-analysis workbook

GROUP_FILL = {"acct": "#E9EEF5", "status": "#EDE7F6", "read": "#FFF4D6", "vol": "#E3F2E8",
              "water": "#DDEFFB", "sewer": "#FDE9DC", "total": "#FFF8C4"}


def workbook(period=None, stage=None, compare=None, group="zone", filters=None) -> bytes:
    a = analysis(period, stage, compare, group, filters)
    p, st, cmp = default_args(period, stage, compare)
    cur_l, prev_l = f"{p:%b %Y}", (f"{cmp:%b %Y}" if cmp else "previous")
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        wb = xw.book
        ws = wb.add_worksheet("Analysis")
        h1 = wb.add_format({"bold": True, "font_size": 12, "font_color": "#13294B"})
        hd = wb.add_format({"bold": True, "bg_color": "#13294B", "font_color": "#FFFFFF", "border": 1, "text_wrap": True})
        num = wb.add_format({"num_format": "#,##0", "border": 1})
        money = wb.add_format({"num_format": "#,##0.00", "border": 1})
        pctf = wb.add_format({"num_format": "0.0%", "border": 1})
        txt = wb.add_format({"border": 1})
        tot = wb.add_format({"bold": True, "num_format": "#,##0.00", "top": 2, "border": 1})
        totp = wb.add_format({"bold": True, "num_format": "0.0%", "top": 2, "border": 1})
        note = wb.add_format({"italic": True, "font_color": "#667085"})
        ws.write(0, 0, f"Billing analysis: {cur_l} ({'pre-billing' if st == 'PRE' else 'posted'}) compared with {prev_l}", wb.add_format({"bold": True, "font_size": 14}))
        r = 2
        for key, s in a["sections"].items():
            ws.write(r, 0, s["title"], h1); ws.write(r + 1, 0, s["rule"], note); r += 2
            if s["kind"] == "reading":
                cols = [a["group_label"], "Accounts", "Read", "Not read", "Completion", "Actual", "Estimate", "Average"]
                for i, c in enumerate(cols): ws.write(r, i, c, hd)
                for row in s["rows"] + [{"label": "Total", **s["total"]}]:
                    r += 1; last = row["label"] == "Total"
                    ws.write(r, 0, row["label"], tot if last else txt)
                    for i, k in enumerate(["n", "read", "not_read"], 1): ws.write(r, i, row[k], tot if last else num)
                    ws.write(r, 4, row["rate"], totp if last else pctf)
                    for i, k in enumerate(["actual", "estimate", "average"], 5): ws.write(r, i, row[k], tot if last else num)
            elif s["kind"] == "compare":
                cols = [a["group_label"], prev_l, cur_l, "Change", "Variance", "Accounts", "Up", "Down"]
                for i, c in enumerate(cols): ws.write(r, i, c, hd)
                for row in s["rows"] + [{"label": "Total", **s["total"]}]:
                    r += 1; last = row["label"] == "Total"
                    ws.write(r, 0, row["label"], tot if last else txt)
                    for i, k in enumerate(["prev", "cur", "diff"], 1): ws.write(r, i, row[k], tot if last else money)
                    ws.write(r, 4, row["var"], totp if last else pctf)
                    for i, k in enumerate(["n", "up", "down"], 5): ws.write(r, i, row[k], tot if last else num)
            else:
                cols = ["Exempt type"] + s["groups"] + ["Total"]
                for i, c in enumerate(cols): ws.write(r, i, c, hd)
                for t in s["types"]:
                    r += 1; ws.write(r, 0, t, txt)
                    for i, g in enumerate(s["groups"], 1): ws.write(r, i, s["cells"][t].get(g, ""), num)
                    ws.write(r, len(s["groups"]) + 1, s["row_totals"][t], num)
                r += 1; ws.write(r, 0, "Total", tot)
                for i, g in enumerate(s["groups"], 1): ws.write(r, i, s["col_totals"][g], tot)
                ws.write(r, len(s["groups"]) + 1, s["total"], tot)
            r += 3
        ws.set_column(0, 0, 26); ws.set_column(1, 20, 15)

        # account sheet laid out like the workbook's month tab: this month beside last month and the variance
        df = _filter(frame(p, st, cmp), filters or {})
        spec = [("acct", "Account", "acc_no"), ("acct", "Customer name", "customer_name"), ("acct", "Zone", "zone"),
                ("acct", "Route", "route"), ("acct", "Category", "category"), ("acct", "Service", "service"),
                ("status", f"Status {cur_l}", "acc_status"), ("status", f"Status {prev_l}", "p_status"),
                ("read", f"Current rdg {prev_l}", "p_cur_rdg"), ("read", "Previous reading", "prev_rdg"),
                ("read", "Current reading", "cur_rdg"), ("read", "Consumption", "consp"),
                ("read", f"Reading {cur_l}", "reading"), ("read", f"Reading {prev_l}", "p_reading"),
                ("read", "Exempt type", "exempt_type"),
                ("vol", f"Water billed (m³) {cur_l}", "water_billed"), ("vol", f"Water billed (m³) {prev_l}", "p_water_billed"),
                ("vol", "Variance", ("water_billed", "p_water_billed")),
                ("water", f"Water bill {cur_l}", "water"), ("water", f"Water bill {prev_l}", "p_water"),
                ("water", "Variance", ("water", "p_water")),
                ("sewer", f"Sewer bill {cur_l}", "sewer"), ("sewer", f"Sewer bill {prev_l}", "p_sewer"),
                ("sewer", "Variance", ("sewer", "p_sewer")),
                ("total", f"Total bill {cur_l}", "total_bill"), ("total", f"Total bill {prev_l}", "p_total"),
                ("total", "Variance", ("total_bill", "p_total"))]
        acc = wb.add_worksheet("Accounts")
        for i, (grp, label, _) in enumerate(spec):
            acc.write(0, i, label, wb.add_format({"bold": True, "bg_color": GROUP_FILL[grp], "border": 1, "text_wrap": True}))
        fills = {g: (wb.add_format({"bg_color": c, "num_format": "#,##0.00"}), wb.add_format({"bg_color": c, "num_format": "0.0%"}),
                     wb.add_format({"bg_color": c})) for g, c in GROUP_FILL.items()}
        vals = df.astype(object).where(df.notna(), None)
        for rix, row in enumerate(vals.itertuples(index=False), start=1):
            rd = row._asdict()
            for i, (grp, _, src) in enumerate(spec):
                f_num, f_pct, f_txt = fills[grp]
                if isinstance(src, tuple):
                    c, pv = rd[src[0]] or 0, rd[src[1]] or 0
                    acc.write(rix, i, None if not pv else (c - pv) / pv, f_pct)
                else:
                    v = rd[src]
                    acc.write(rix, i, v, f_num if isinstance(v, float) else f_txt)
        acc.freeze_panes(1, 2)
        acc.set_row(0, 32)
        acc.set_column(0, 0, 11); acc.set_column(1, 1, 30); acc.set_column(2, len(spec) - 1, 14)
        acc.autofilter(0, 0, len(df), len(spec) - 1)
    return buf.getvalue()


# ------------------------------------------------------------------ financial years

FY_METRICS = {"water": ("sum(l.water)", "Water bill (KES)"), "sewer": ("sum(l.sewer)", "Sewer bill (KES)"),
              "levy": ("sum(l.sanitation_levy)", "Sanitation levy (KES)"),
              "total": ("sum(l.total_bill)", "Total billing (KES)"),
              "billed": ("sum(coalesce(l.water,0) + coalesce(l.sewer,0) + coalesce(l.sanitation_levy,0))", "Water + sewer + levy (KES)"),
              "volume": ("sum(l.water_billed)", "Volume billed (m³)"),
              "accounts": ("count(*)", "Accounts billed"),
              "active": ("count(*) FILTER (WHERE l.acc_status = ANY(%(act)s))", "Active accounts")}
FY_MONTHS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]


def fy_of(d: date) -> int:
    """Financial year by its starting calendar year: Jul 2025 - Jun 2026 -> 2025."""
    return d.year if d.month >= 7 else d.year - 1


def fy_label(y: int) -> str:
    return f"{y}/{str(y + 1)[-2:]}"


def fy_series(metric="water", fys=None, filters=None):
    from .dashboard import LISTING, _where
    if metric not in FY_METRICS:
        metric = "water"
    expr, label = FY_METRICS[metric]
    p = {"act": _act4()}
    w = _where(filters or {}, LISTING, p, "f")
    rows = db.fetch_all(f"SELECT l.period, {expr} v FROM billing_listing l WHERE l.stage='POSTED'{w} GROUP BY 1 ORDER BY 1", p)
    by = {}
    for r in rows:
        by.setdefault(fy_of(r["period"]), {})[(r["period"].month - 7) % 12] = float(r["v"] or 0)
    available = sorted(by)
    chosen = [y for y in (fys or available[-4:]) if y in by]
    series = []
    for y in chosen:
        vals = [by[y].get(i) for i in range(12)]
        n = sum(1 for v in vals if v is not None)
        total = sum(v for v in vals if v is not None)
        series.append({"fy": y, "label": fy_label(y), "values": vals, "months": n, "total": total,
                       "average": total / n if n else None})
    # same-months comparison: each year to date against the same months of the year before
    for s in series:
        prev = by.get(s["fy"] - 1)
        if prev:
            idx = [i for i, v in enumerate(s["values"]) if v is not None]
            pt = sum(prev.get(i, 0) for i in idx)
            s["prev_same_months"] = pt
            s["yoy"] = (s["total"] - pt) / pt if pt else None
    return {"metric": metric, "label": label, "months": FY_MONTHS,
            "available": [{"fy": y, "label": fy_label(y), "months": len(by[y])} for y in available],
            "series": series}
