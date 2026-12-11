"""Weekly billing per zone and scheme (report group), Friday to Thursday, across a financial year.

Weeks run Friday to Thursday. They are cut at the financial-year boundaries (1 July and
30 June) so that the weeks add up to the year: week 1 of FY 2026/27 is Wed 1 - Thu 2 July 2026.

Amounts come from the sales summary per bill type, by invoice date:
    Water bill = "Water Bill", Sanitation levy = "Sanitation Levy", Sewer bill = "Sewer Bill".
Volumes are not in the sales report, so they come from the billing listing of the invoice's
billing month (posted listing, or the pre-billing listing until it is posted): each account's
volume billed (water) and sewer volume, counted once, on the date of its water (or sewer) bill.

The month-by-month view follows the "WEEKLY REPORT PER ZONE" workbook: amounts by billing month
from the sales summary, volumes from the posted listing's zone totals. For a month whose listing
is not posted yet, the volumes of the accounts billed so far are used, as in the workbook's
month-to-date column.
"""
from datetime import date, timedelta
from io import BytesIO

import pandas as pd

from .. import db
from .billing_analysis import fy_label, fy_of

TYPES = {"Water Bill": "water", "Sanitation Levy": "levy", "Sewer Bill": "sewer"}
MEASURES = [  # key, label, kind
    ("water", "Water bill", "money"), ("volume", "Volume", "m3"), ("avg_water", "Avg tariff", "rate"),
    ("levy", "Sanitation levy", "money"), ("sewer", "Sewer bill", "money"), ("sewer_volume", "Volume sewer", "m3"),
    ("avg_sewer", "Avg tariff sewer", "rate"),
]
EXTRA = [("bills", "Water bills (count)", "count"), ("others", "Other charges", "money"), ("total", "Total billed", "money")]
GROUP_ORDER = ["CENTRAL", "EASTERN", "SOUTHERN", "HOPEWELL", "LAKEVIEW"]


def weeks(fy: int):
    """Friday-to-Thursday weeks of a financial year, cut at 1 July and 30 June."""
    start, end = date(fy, 7, 1), date(fy + 1, 6, 30)
    out, s, n = [], start, 1
    while s <= end:
        e = s + timedelta(days=(3 - s.weekday()) % 7)        # next Thursday (weekday 3), or s itself
        e = min(e, end)
        out.append({"n": n, "start": s.isoformat(), "end": e.isoformat(), "days": (e - s).days + 1,
                    "label": f"W{n}", "range": _range(s, e)})
        s, n = e + timedelta(days=1), n + 1
    return out


def _range(s: date, e: date):
    if s.month == e.month:
        return f"{s.day}–{e.day} {e:%b %Y}" if s != e else f"{e.day} {e:%b %Y}"
    return f"{s.day} {s:%b} – {e.day} {e:%b %Y}"


def week_of(d: date, wk: list[dict]):
    iso = d.isoformat()
    for w in wk:
        if w["start"] <= iso <= w["end"]:
            return w["n"]
    return None


def available_fys():
    r = db.fetch_one("SELECT min(invo_date) a, max(invo_date) b FROM sales")
    if not r or not r["a"]:
        return []
    return list(range(fy_of(r["a"]), fy_of(r["b"]) + 1))


def _groups():
    m = db.fetch_all("SELECT zone, coalesce(report_group, scheme) g FROM zone_map")
    return {r["zone"]: r["g"] for r in m}


def _linked(start: date, end: date) -> pd.DataFrame:
    """Water bill, levy, sewer and other invoices dated in [start, end], with the volume of the
    account's billing month attached once (to the account's first water / sewer bill of the month)."""
    return db.query_df(
        """WITH vol AS (
             SELECT DISTINCT ON (period, acc_no) period, acc_no, water_billed, sewer_billed, stage
             FROM billing_listing
             WHERE period BETWEEN %(ps)s AND %(e)s
             ORDER BY period, acc_no, (stage = 'POSTED') DESC
           ),
           s AS (
             SELECT s.invo_date, s.period, s.acc_no, s.zone, s.bill_type, s.amount,
                    row_number() OVER (PARTITION BY s.period, s.acc_no, s.bill_type ORDER BY s.invo_date, s.id) k
             FROM sales s WHERE s.invo_date BETWEEN %(s)s AND %(e)s
           )
           SELECT s.invo_date, s.zone,
                  sum(s.amount) FILTER (WHERE s.bill_type = 'Water Bill')::float8 water,
                  sum(s.amount) FILTER (WHERE s.bill_type = 'Sanitation Levy')::float8 levy,
                  sum(s.amount) FILTER (WHERE s.bill_type = 'Sewer Bill')::float8 sewer,
                  sum(s.amount) FILTER (WHERE s.bill_type NOT IN ('Water Bill', 'Sanitation Levy', 'Sewer Bill'))::float8 others,
                  count(*) FILTER (WHERE s.bill_type = 'Water Bill') bills,
                  sum(v.water_billed) FILTER (WHERE s.bill_type = 'Water Bill' AND s.k = 1)::float8 volume,
                  sum(v.sewer_billed) FILTER (WHERE s.bill_type = 'Sewer Bill' AND s.k = 1)::float8 sewer_volume
           FROM s LEFT JOIN vol v ON v.period = s.period AND v.acc_no = s.acc_no
           GROUP BY 1, 2""",
        {"s": start, "e": end, "ps": date(start.year - (1 if start.month == 1 else 0), (start.month - 2) % 12 + 1, 1)})


def _clean(rows: dict):
    out = {}
    for key, zones in rows.items():
        out[key] = {z: {k: (float(v) if v == v and v is not None else 0.0) for k, v in d.items()} for z, d in zones.items()}
    return out


_cache: dict = {}


def report(fy: int | None = None):
    from .aging import _data_version
    key = (fy, _data_version())
    if key not in _cache:
        if len(_cache) > 4:
            _cache.pop(next(iter(_cache)))
        _cache[key] = _report(fy)
    return _cache[key]


def _report(fy: int | None = None):
    fys = available_fys()
    if not fys:
        raise ValueError("No sales summary loaded yet")
    fy = fy if fy in fys else fys[-1]
    wk = weeks(fy)
    start, end = date(fy, 7, 1), date(fy + 1, 6, 30)
    groups = _groups()

    # ---- week by week, by invoice date
    df = _linked(start, end)
    week_data: dict = {}
    last_with_data = None
    if not df.empty:
        df["w"] = [week_of(d, wk) for d in df["invo_date"]]
        df = df.fillna(0.0)
        df["total"] = df["water"] + df["levy"] + df["sewer"] + df["others"]
        agg = df.groupby(["w", "zone"])[["water", "volume", "levy", "sewer", "sewer_volume", "others", "bills", "total"]].sum()
        for (w, z), r in agg.iterrows():
            week_data.setdefault(int(w), {})[z or "(blank)"] = r.to_dict()
        last_with_data = max(week_data)

    # ---- month by month, by billing month (as the workbook)
    months = [date(fy + (m < 7), m, 1) for m in list(range(7, 13)) + list(range(1, 7))]
    month_data, posted = months_data(months)

    # zones with water, sewer or levy billing in the year (others-only zones such as EXHAUSTER are left out)
    zones = sorted({z for wd in list(week_data.values()) + list(month_data.values()) for z, v in wd.items()
                    if any(v.get(k) for k in ("water", "levy", "sewer", "volume", "sewer_volume"))})
    grp_names = sorted({groups.get(z, "UNMAPPED") for z in zones},
                       key=lambda g: (GROUP_ORDER.index(g) if g in GROUP_ORDER else 99, g))
    return {
        "fy": fy, "fy_label": fy_label(fy), "fys": [{"fy": y, "label": fy_label(y)} for y in fys],
        "weeks": wk, "last_week": last_with_data,
        "months": [{"period": m.isoformat(), "label": f"{m:%b %Y}", "posted": m in posted} for m in months],
        "groups": [{"group": g, "zones": [z for z in zones if groups.get(z, "UNMAPPED") == g]} for g in grp_names],
        "measures": [{"key": k, "label": l, "kind": t} for k, l, t in MEASURES + EXTRA],
        "week_data": _clean(week_data), "month_data": _clean(month_data),
        "rule": "Weeks run Friday to Thursday and are cut at 1 July and 30 June. Amounts by invoice date from the sales "
                "summary; volumes from the billing listing of each account's billing month.",
    }


def months_data(months: list[date]):
    """Zone figures per billing month: amounts from the sales summary, volumes from the posted listing
    (or, for a month not posted yet, the volumes of the accounts billed so far)."""
    amt = db.query_df(
        """SELECT period, zone,
                  sum(amount) FILTER (WHERE bill_type = 'Water Bill')::float8 water,
                  sum(amount) FILTER (WHERE bill_type = 'Sanitation Levy')::float8 levy,
                  sum(amount) FILTER (WHERE bill_type = 'Sewer Bill')::float8 sewer,
                  sum(amount) FILTER (WHERE bill_type NOT IN ('Water Bill', 'Sanitation Levy', 'Sewer Bill'))::float8 others,
                  count(*) FILTER (WHERE bill_type = 'Water Bill') bills
           FROM sales WHERE period BETWEEN %(s)s AND %(e)s GROUP BY 1, 2""", {"s": months[0], "e": months[-1]})
    posted = {r["period"] for r in db.fetch_all(
        "SELECT DISTINCT period FROM billing_listing WHERE stage='POSTED' AND period BETWEEN %s AND %s", (months[0], months[-1]))}
    lvol = db.query_df(
        """SELECT period, zone, sum(water_billed)::float8 volume, sum(sewer_billed)::float8 sewer_volume
           FROM billing_listing WHERE stage='POSTED' AND period BETWEEN %(s)s AND %(e)s GROUP BY 1, 2""",
        {"s": months[0], "e": months[-1]})
    # months not yet posted: volumes of the accounts billed so far
    open_months = [m for m in months if m not in posted and m in set(amt["period"]) ] if not amt.empty else []
    ivol = pd.DataFrame(columns=["period", "zone", "volume", "sewer_volume"])
    if open_months:
        ivol = db.query_df(
            """WITH vol AS (SELECT DISTINCT ON (period, acc_no) period, acc_no, water_billed, sewer_billed
                            FROM billing_listing WHERE period = ANY(%(m)s) ORDER BY period, acc_no, (stage='POSTED') DESC),
                    s AS (SELECT DISTINCT period, acc_no, zone, bill_type FROM sales
                          WHERE period = ANY(%(m)s) AND bill_type IN ('Water Bill', 'Sewer Bill'))
               SELECT s.period, s.zone,
                      sum(v.water_billed) FILTER (WHERE s.bill_type = 'Water Bill')::float8 volume,
                      sum(v.sewer_billed) FILTER (WHERE s.bill_type = 'Sewer Bill')::float8 sewer_volume
               FROM s LEFT JOIN vol v USING (period, acc_no) GROUP BY 1, 2""", {"m": open_months})
    vol = pd.concat([f for f in (lvol, ivol) if not f.empty], ignore_index=True) if not (lvol.empty and ivol.empty) else lvol
    month_data: dict = {}
    for frame in (amt, vol):
        for r in frame.to_dict("records"):
            d = month_data.setdefault(r["period"].isoformat(), {}).setdefault(r["zone"] or "(blank)", {})
            for k, v in r.items():
                if k not in ("period", "zone"):
                    d[k] = (d.get(k) or 0.0) + (float(v) if v == v and v is not None else 0.0)
    for zones in month_data.values():
        for d in zones.values():
            d["total"] = sum(d.get(k, 0.0) for k in ("water", "levy", "sewer", "others"))

    return month_data, posted


# ------------------------------------------------------------------ Excel, laid out like the workbook

def workbook(fy: int | None = None, week: int | None = None) -> bytes:
    rep = report(fy)
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        wb = xw.book
        F = {
            "title": wb.add_format({"bold": True, "font_size": 13}),
            "band": wb.add_format({"bold": True, "align": "center", "valign": "vcenter", "bg_color": "#13294B", "font_color": "#FFFFFF", "border": 1}),
            "head": wb.add_format({"bold": True, "align": "center", "text_wrap": True, "bg_color": "#DDEFFB", "border": 1}),
            "lbl": wb.add_format({"bold": True, "border": 1, "bg_color": "#F2F4F7"}),
            "zone": wb.add_format({"border": 1}),
            "sec": wb.add_format({"bold": True, "italic": True, "font_color": "#13294B"}),
            "money": wb.add_format({"num_format": "#,##0.00", "border": 1}),
            "m3": wb.add_format({"num_format": "#,##0.00", "border": 1}),
            "rate": wb.add_format({"num_format": "#,##0.00", "border": 1, "font_color": "#475467"}),
            "count": wb.add_format({"num_format": "#,##0", "border": 1}),
            "gmoney": wb.add_format({"num_format": "#,##0.00", "border": 1, "bold": True, "bg_color": "#F2F4F7"}),
            "tmoney": wb.add_format({"num_format": "#,##0.00", "border": 1, "bold": True, "top": 2}),
            "chk": wb.add_format({"border": 1, "font_color": "#12805C", "align": "center"}),
        }

        def sheet(name, cols, data_for, title):
            """cols: list of (key, label); data_for(key) -> {zone: {measure: value}}."""
            ws = wb.add_worksheet(name)
            ms = MEASURES
            ws.write(0, 0, title, F["title"])
            ws.merge_range(1, 0, 2, 0, "SCHEME/ ZONE", F["band"])
            for i, (_, label) in enumerate(cols):
                c0 = 1 + i * len(ms)
                ws.merge_range(1, c0, 1, c0 + len(ms) - 1, label, F["band"])
                for j, (_, ml, _) in enumerate(ms):
                    ws.write(2, c0 + j, ml.upper(), F["head"])
            zones = [z for g in rep["groups"] for z in g["zones"]]
            r_global = 3
            ws.write(r_global, 0, "GLOBAL", F["sec"])
            g_rows = {g["group"]: r_global + 1 + i for i, g in enumerate(rep["groups"])}
            r_gtot = r_global + 1 + len(rep["groups"])
            r_zw = r_gtot + 1
            ws.write(r_zw, 0, "ZONE-WISE", F["sec"])
            z_rows = {z: r_zw + 1 + i for i, z in enumerate(zones)}
            r_ztot = r_zw + 1 + len(zones)
            r_chk = r_ztot + 1
            col = lambda c: _xl(c)
            for g, r in g_rows.items():
                ws.write(r, 0, g, F["lbl"])
            ws.write(r_gtot, 0, "", F["lbl"])
            for z, r in z_rows.items():
                ws.write(r, 0, z, F["zone"])
            ws.write(r_ztot, 0, "TOTAL", F["lbl"])
            ws.write(r_chk, 0, "CHECK", F["lbl"])
            for i, (key, _) in enumerate(cols):
                c0 = 1 + i * len(ms)
                d = data_for(key)
                for j, (mk, _, kind) in enumerate(ms):
                    c = c0 + j
                    if kind == "rate":   # average tariff = amount / volume
                        a, v = col(c - 2), col(c - 1)
                        for r in list(z_rows.values()) + list(g_rows.values()) + [r_gtot, r_ztot]:
                            ws.write_formula(r, c, f"=IFERROR({a}{r + 1}/{v}{r + 1},0)", F["rate"])
                        continue
                    for z, r in z_rows.items():
                        v = d.get(z, {}).get(mk)
                        if v:
                            ws.write_number(r, c, v, F[kind])
                    for g in rep["groups"]:
                        refs = "+".join(f"{col(c)}{z_rows[z] + 1}" for z in g["zones"]) or "0"
                        ws.write_formula(g_rows[g["group"]], c, f"={refs}", F["gmoney"])
                    ws.write_formula(r_gtot, c, f"=SUM({col(c)}{r_global + 2}:{col(c)}{r_gtot})", F["gmoney"])
                    ws.write_formula(r_ztot, c, f"=SUM({col(c)}{r_zw + 2}:{col(c)}{r_ztot})", F["tmoney"])
                    ws.write_formula(r_chk, c, f"=ROUND({col(c)}{r_ztot + 1}-{col(c)}{r_gtot + 1},2)=0", F["chk"])
            ws.set_column(0, 0, 18)
            ws.set_column(1, len(cols) * len(ms), 13)
            ws.freeze_panes(3, 1)
            ws.set_row(2, 30)
            return ws

        wk = rep["weeks"]
        upto = rep["last_week"] or 0
        shown = [w for w in wk if w["n"] <= max(upto, 1)]
        sheet("WEEKLY REPORT PER ZONE", [(w["n"], f"{w['label']}: {w['range']}") for w in shown],
              lambda n: rep["week_data"].get(n, {}),
              f"Weekly billing per zone, FY {rep['fy_label']} (weeks Friday to Thursday)")
        sheet("MONTHLY REPORT PER ZONE", [(m["period"], m["label"] + ("" if m["posted"] else " (to date)")) for m in rep["months"]],
              lambda p: rep["month_data"].get(p, {}), f"Monthly billing per zone, FY {rep['fy_label']}")
        if week or upto:
            w = next(x for x in wk if x["n"] == (week or upto))
            sheet(f"W{w['n']}", [(w["n"], f"{w['label']}: {w['range']}")], lambda n: rep["week_data"].get(n, {}),
                  f"Billing for week {w['n']} ({w['range']}), FY {rep['fy_label']}")
        notes = wb.add_worksheet("Notes")
        notes.write(0, 0, rep["rule"])
        notes.write(1, 0, "Average tariff = amount / volume. Group rows add up their zones; CHECK compares the zone total with the group total.")
        notes.set_column(0, 0, 140)
    return buf.getvalue()


def _xl(i: int) -> str:
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# ------------------------------------------------------------------ comparing two periods

import calendar  # noqa: E402

PRESETS = {
    "week_prev": "This week vs the week before",
    "week_month": "Week N of this month vs week N of last month",
    "week_year": "This week vs the same week last financial year",
    "mtd_prev": "Month to date vs the same days last month",
    "mtd_year": "Month to date vs the same days a year ago",
    "month_prev": "Billing month vs the previous billing month",
    "month_year": "Billing month vs the same month last year",
    "fytd_year": "Financial year to date vs the same period last year",
}


def _d(s):
    return s if isinstance(s, date) else date.fromisoformat(str(s)[:10])


def _month_shift(d: date, months: int, day: int | None = None):
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = calendar.monthrange(y, m)[1]
    return date(y, m, min(day or d.day, last))


def _thursdays(y: int, m: int):
    first = date(y, m, 1)
    t = first + timedelta(days=(3 - first.weekday()) % 7)
    out = []
    while t.month == m:
        out.append(t)
        t += timedelta(days=7)
    return out


def week_in_month(end: date):
    """Week number within the month for the Friday-to-Thursday week ending on `end`:
    week 1 is the week whose Thursday is the month's first Thursday."""
    return (end.day - 1) // 7 + 1


def _range_data(start: date, end: date):
    df = _linked(start, end)
    if df.empty:
        return {}
    df = df.fillna(0.0)
    df["total"] = df["water"] + df["levy"] + df["sewer"] + df["others"]
    agg = df.groupby("zone")[["water", "volume", "levy", "sewer", "sewer_volume", "others", "bills", "total"]].sum()
    return _clean({"x": {z or "(blank)": r.to_dict() for z, r in agg.iterrows()}})["x"]


def _side(kind, label, start=None, end=None, period=None):
    if kind == "month":
        data, posted = months_data([period])
        return {"basis": "billing month", "label": label, "period": period.isoformat(),
                "posted": period in posted, "data": _clean({"x": data.get(period.isoformat(), {})})["x"]}
    return {"basis": "invoice dates", "label": label, "start": start.isoformat(), "end": end.isoformat(),
            "days": (end - start).days + 1, "data": _range_data(start, end)}


def _rng(s: date, e: date):
    return _range(s, e)


def compare(preset: str | None = None, anchor: str | None = None,
            a_start=None, a_end=None, b_start=None, b_end=None, a_month=None, b_month=None):
    """Two periods side by side, by zone. anchor = the last day (Thursday) of the week the
    comparison is about; defaults to the latest week with bills."""
    if preset and preset not in PRESETS:
        raise ValueError(f"Unknown comparison {preset}")
    if not preset:
        if a_month and b_month:
            pa, pb = _d(a_month).replace(day=1), _d(b_month).replace(day=1)
            A, B = _side("month", f"{pa:%B %Y}", period=pa), _side("month", f"{pb:%B %Y}", period=pb)
        elif a_start and a_end and b_start and b_end:
            sa, ea, sb, eb = map(_d, (a_start, a_end, b_start, b_end))
            A, B = _side("range", _rng(sa, ea), sa, ea), _side("range", _rng(sb, eb), sb, eb)
        else:
            raise ValueError("Choose a comparison, or two date ranges, or two billing months")
        return _finish(None, None, A, B)

    if anchor:
        end = _d(anchor)
    else:
        r = db.fetch_one("SELECT max(invo_date) d FROM sales")
        if not r or not r["d"]:
            raise ValueError("No sales summary loaded yet")
        last = r["d"]
        end = last + timedelta(days=(3 - last.weekday()) % 7)        # Thursday closing that week
    fy = fy_of(end)
    wk = weeks(fy)
    w = next((x for x in wk if x["start"] <= end.isoformat() <= x["end"]), wk[-1])
    ws, we = _d(w["start"]), _d(w["end"])
    if preset == "week_prev":
        pe = ws - timedelta(days=1)
        ps = max(pe - timedelta(days=6), date(fy_of(pe), 7, 1))
        A = _side("range", f"{w['label']} · {_rng(ws, we)}", ws, we)
        pw = next((x for x in weeks(fy_of(pe)) if x["end"] == pe.isoformat()), None)
        B = _side("range", f"{pw['label'] if pw else 'Previous week'} · {_rng(ps, pe)}", ps, pe)
    elif preset == "week_month":
        k = week_in_month(we)
        prev_m = _month_shift(we.replace(day=1), -1)
        th = _thursdays(prev_m.year, prev_m.month)
        t = th[min(k, len(th)) - 1]
        A = _side("range", f"Week {k} of {we:%B %Y} · {_rng(we - timedelta(days=6), we)}", we - timedelta(days=6), we)
        B = _side("range", f"Week {min(k, len(th))} of {t:%B %Y} · {_rng(t - timedelta(days=6), t)}", t - timedelta(days=6), t)
    elif preset == "week_year":
        A = _side("range", f"{w['label']} FY {fy_label(fy)} · {_rng(ws, we)}", ws, we)
        lw = weeks(fy - 1)
        x = lw[min(w["n"], len(lw)) - 1]
        B = _side("range", f"{x['label']} FY {fy_label(fy - 1)} · {x['range']}", _d(x["start"]), _d(x["end"]))
    elif preset in ("mtd_prev", "mtd_year"):
        ms = we.replace(day=1)
        A = _side("range", f"{we:%B %Y} to date · {_rng(ms, we)}", ms, we)
        shift = -1 if preset == "mtd_prev" else -12
        bs = _month_shift(ms, shift, 1)
        be = _month_shift(ms, shift, we.day)
        B = _side("range", f"{bs:%B %Y}, same days · {_rng(bs, be)}", bs, be)
    elif preset in ("month_prev", "month_year"):
        pa = we.replace(day=1)
        pb = _month_shift(pa, -1 if preset == "month_prev" else -12, 1)
        A, B = _side("month", f"{pa:%B %Y}", period=pa), _side("month", f"{pb:%B %Y}", period=pb)
    else:  # fytd_year
        fs = date(fy, 7, 1)
        A = _side("range", f"FY {fy_label(fy)} to date · {_rng(fs, we)}", fs, we)
        ls, le = date(fy - 1, 7, 1), _month_shift(we, -12)
        B = _side("range", f"FY {fy_label(fy - 1)}, same period · {_rng(ls, le)}", ls, le)
    return _finish(preset, {"week": w, "fy": fy, "fy_label": fy_label(fy)}, A, B)


def _finish(preset, anchor, A, B):
    groups = _groups()
    zones = sorted({z for side in (A, B) for z, v in side["data"].items()
                    if any(v.get(k) for k in ("water", "levy", "sewer", "volume", "sewer_volume"))})
    grp_names = sorted({groups.get(z, "UNMAPPED") for z in zones},
                       key=lambda g: (GROUP_ORDER.index(g) if g in GROUP_ORDER else 99, g))
    notes = []
    for s in (A, B):
        if s["basis"] == "billing month" and not s["posted"]:
            notes.append(f"{s['label']} has no posted listing yet: its figures are the bills raised so far.")
    if A.get("days") and B.get("days") and A["days"] != B["days"]:
        notes.append(f"The periods differ in length ({A['days']} and {B['days']} days).")
    return {"preset": preset, "presets": PRESETS, "anchor": anchor, "a": A, "b": B,
            "groups": [{"group": g, "zones": [z for z in zones if groups.get(z, "UNMAPPED") == g]} for g in grp_names],
            "measures": [{"key": k, "label": l, "kind": t} for k, l, t in MEASURES + EXTRA], "notes": notes}


def compare_workbook(**kw) -> bytes:
    c = compare(**kw)
    keys = ["water", "volume", "avg_water", "levy", "sewer", "sewer_volume", "avg_sewer", "total"]
    lab = {m["key"]: m["label"] for m in c["measures"]}

    def val(data, zones, k):
        if k == "avg_water":
            v = sum(data.get(z, {}).get("volume", 0) for z in zones)
            return sum(data.get(z, {}).get("water", 0) for z in zones) / v if v else 0
        if k == "avg_sewer":
            v = sum(data.get(z, {}).get("sewer_volume", 0) for z in zones)
            return sum(data.get(z, {}).get("sewer", 0) for z in zones) / v if v else 0
        return sum(data.get(z, {}).get(k, 0) for z in zones)

    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        wb = xw.book
        ws = wb.add_worksheet("Comparison")
        band = wb.add_format({"bold": True, "align": "center", "bg_color": "#13294B", "font_color": "#FFFFFF", "border": 1})
        head = wb.add_format({"bold": True, "align": "center", "bg_color": "#DDEFFB", "border": 1, "text_wrap": True})
        num = wb.add_format({"num_format": "#,##0.00", "border": 1})
        bold = wb.add_format({"num_format": "#,##0.00", "border": 1, "bold": True, "bg_color": "#F2F4F7"})
        pctf = wb.add_format({"num_format": "+0.0%;-0.0%;0.0%", "border": 1})
        lbl = wb.add_format({"border": 1}); lblb = wb.add_format({"border": 1, "bold": True, "bg_color": "#F2F4F7"})
        title = c["presets"].get(c["preset"], "Custom comparison") if c["preset"] else "Custom comparison"
        ws.write(0, 0, f"{title}: A = {c['a']['label']} ({c['a']['basis']}), B = {c['b']['label']} ({c['b']['basis']})",
                 wb.add_format({"bold": True, "font_size": 13}))
        for i, n in enumerate(c["notes"]):
            ws.write(1 + i, 0, n, wb.add_format({"italic": True, "font_color": "#667085"}))
        r0 = 2 + len(c["notes"])
        ws.merge_range(r0, 0, r0 + 1, 0, "SCHEME/ ZONE", band)
        for j, k in enumerate(keys):
            c0 = 1 + j * 4
            ws.merge_range(r0, c0, r0, c0 + 3, lab[k].upper(), band)
            for i, h in enumerate(["A", "B", "Change", "Change %"]):
                ws.write(r0 + 1, c0 + i, h, head)
        rows = [(g["group"], g["zones"], True) for g in c["groups"]]
        allz = [z for g in c["groups"] for z in g["zones"]]
        rows += [("Total", allz, True)] + [(z, [z], False) for z in allz]
        for i, (name, zs, b) in enumerate(rows):
            r = r0 + 2 + i
            ws.write(r, 0, name, lblb if b else lbl)
            for j, k in enumerate(keys):
                a, bb = val(c["a"]["data"], zs, k), val(c["b"]["data"], zs, k)
                c0 = 1 + j * 4
                ws.write(r, c0, a, bold if b else num); ws.write(r, c0 + 1, bb, bold if b else num)
                ws.write(r, c0 + 2, a - bb, bold if b else num)
                ws.write(r, c0 + 3, (a - bb) / bb if bb else None, pctf)
        ws.set_column(0, 0, 18); ws.set_column(1, len(keys) * 4, 13)
        ws.freeze_panes(r0 + 2, 1)
    return buf.getvalue()
