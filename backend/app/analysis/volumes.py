"""Billed volumes per zone: water and sewer cubic metres by zone and route for one month, from the reconciled
billing listing (the posted listing when it is loaded, otherwise the pre-billing listing with the validation
corrections written into it). Same layout as the billing system's BILLING WATER METER CUBIC PER ZONE report,
plus accounts billed, the change on the previous month and the accounts with a negative billed volume.
"""
import io
from datetime import date

from fastapi import HTTPException
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .. import db
from .. import documents as D

WATER_C = colors.HexColor("#1E73BE")      # validated pair (dataviz palette check, light surface)
SEWER_C = colors.HexColor("#D9480F")


# check meters measure water that is billed on other accounts: their volume is not billed volume.
# Marked by the status 'CHECK METER' in the billing report, or as a check/master meter in the account master.
CHECK_SQL = ("(coalesce(upper(trim(acc_status)), '') = 'CHECK METER' OR acc_no IN "
             "(SELECT acc_no FROM cis_accounts WHERE meter_role IN ('CHECK', 'MASTER')))")


def _check_meters(period, stage):
    try:
        return db.fetch_one(f"""SELECT count(*) n, coalesce(sum(coalesce(water_billed, consp, 0)), 0) w
                                FROM billing_listing WHERE period=%s AND stage=%s AND {CHECK_SQL}""", (period, stage))
    except Exception:  # pragma: no cover
        return {"n": 0, "w": 0}


def periods() -> list[dict]:
    return [{"period": r["period"].isoformat(), "stage": r["stage"]} for r in db.fetch_all(
        """SELECT period, CASE WHEN bool_or(stage='POSTED') THEN 'POSTED' ELSE 'PRE' END stage
           FROM billing_listing GROUP BY 1 ORDER BY 1 DESC""")]


def _stage(period: date) -> str | None:
    r = db.fetch_one("SELECT CASE WHEN bool_or(stage='POSTED') THEN 'POSTED' ELSE 'PRE' END s FROM billing_listing WHERE period=%s",
                     (period,))
    return r and r["s"]


def _prev(period: date) -> date:
    return date(period.year - (period.month == 1), 12 if period.month == 1 else period.month - 1, 1)


def _by_route(period: date, stage: str):
    return db.fetch_all(
        """SELECT coalesce(nullif(trim(zone), ''), '(no zone)') zone, coalesce(nullif(trim(route), ''), '(no route)') route,
                  coalesce(sum(sewer_billed), 0) sewer, coalesce(sum(water_billed), 0) water,
                  count(*) FILTER (WHERE coalesce(water_billed, 0) <> 0 OR coalesce(sewer_billed, 0) <> 0) accounts,
                  count(*) FILTER (WHERE coalesce(sewer_billed, 0) <> 0) sewer_accounts
           FROM billing_listing WHERE period=%s AND stage=%s AND NOT {CHECK} GROUP BY 1, 2 ORDER BY 1, 2""".replace("{CHECK}", CHECK_SQL),
        (period, stage))


def report(period: date):
    stage = _stage(period)
    if not stage:
        raise HTTPException(404, f"No billing listing loaded for {period:%B %Y}")
    rows = _by_route(period, stage)
    prev_p = _prev(period)
    prev_stage = _stage(prev_p)
    prev = {(r["zone"], r["route"]): r for r in (_by_route(prev_p, prev_stage) if prev_stage else [])}
    zones = {}
    for r in rows:
        z = zones.setdefault(r["zone"], {"zone": r["zone"], "routes": [], "sewer": 0.0, "water": 0.0, "accounts": 0,
                                          "prev_total": 0.0 if prev_stage else None})
        p = prev.get((r["zone"], r["route"]))
        total = float(r["sewer"]) + float(r["water"])
        pt = (float(p["sewer"]) + float(p["water"])) if p else (0.0 if prev_stage else None)
        z["routes"].append({"route": r["route"], "sewer": float(r["sewer"]), "water": float(r["water"]), "total": total,
                            "accounts": r["accounts"], "prev_total": pt})
        z["sewer"] += float(r["sewer"])
        z["water"] += float(r["water"])
        z["accounts"] += r["accounts"]
    if prev_stage:
        for (zn, _), p in prev.items():
            if zn in zones:
                zones[zn]["prev_total"] += float(p["sewer"]) + float(p["water"])
    out = []
    for z in zones.values():
        z["total"] = z["sewer"] + z["water"]
        if z["total"] == 0 and z["accounts"] == 0:
            continue                      # e.g. EXHAUSTER: no metered volume
        out.append(z)
    tot = {"sewer": sum(z["sewer"] for z in out), "water": sum(z["water"] for z in out), "accounts": sum(z["accounts"] for z in out)}
    tot["total"] = tot["sewer"] + tot["water"]
    tot["prev_total"] = sum((float(p["sewer"]) + float(p["water"])) for p in prev.values()) if prev_stage else None
    neg = db.fetch_all(
        """SELECT acc_no, customer_name, zone, route, category, acc_status, prev_rdg, cur_rdg, consp, water_billed, sewer_billed
           FROM billing_listing WHERE period=%s AND stage=%s AND (water_billed < 0 OR sewer_billed < 0) AND NOT """ + CHECK_SQL + """
           ORDER BY least(coalesce(water_billed, 0), coalesce(sewer_billed, 0))""", (period, stage))
    reviewed = db.fetch_one("SELECT count(*) n, count(corrected_volume) c FROM validation_reviews WHERE period=%s", (period,))
    return {"period": period.isoformat(), "stage": stage,
            "source": "Posted billing listing" if stage == "POSTED" else "Pre-billing listing, reconciled (validation corrections applied)",
            "prev_period": prev_p.isoformat() if prev_stage else None, "prev_stage": prev_stage,
            "zones": out, "totals": tot, "negative": [{k: (float(v) if isinstance(v, (int, float)) or hasattr(v, "as_tuple") else v)
                                                        for k, v in r.items()} for r in neg],
            "reviews": reviewed, "check_meters": {k: float(v) if k == "w" else v for k, v in _check_meters(period, stage).items()}}


# ------------------------------------------------------------------ PDF
def _n(v, dp=2):
    """Volumes the way the billing system prints them: no trailing zeros, brackets for negatives."""
    if v is None:
        return "–"
    s = f"{abs(v):,.{dp}f}".rstrip("0").rstrip(".") if dp else f"{abs(v):,.0f}"
    return f"({s})" if v < 0 else s


M3 = "m<super>3</super>"
_HS = None


def _h(text, right=True):
    """Heading cell: white bold, with a real superscript 3 (the PDF base font has no ³ character)."""
    from reportlab.lib.styles import ParagraphStyle
    st = ParagraphStyle("vh", fontName=D.BOLD, fontSize=7.4, leading=9, textColor=colors.white,
                        alignment=TA_RIGHT if right else 0)
    return Paragraph(D._esc(text).replace("m3", M3), st)


def _chg(cur, prev):
    if prev in (None, 0):
        return "–"
    c = (cur - prev) / abs(prev) * 100
    return f"{'+' if c > 0 else ''}{c:.1f}%"


def _chart(zones, width):
    zs = sorted(zones, key=lambda z: z["total"])
    h = 14 + 13 * len(zs) + 26
    d = Drawing(width, h)
    ch = HorizontalBarChart()
    ch.x, ch.y, ch.width, ch.height = 78, 24, width - 78 - 60, 13 * len(zs)
    ch.data = [[max(z["water"], 0) for z in zs], [max(z["sewer"], 0) for z in zs]]
    ch.categoryAxis.categoryNames = [z["zone"] for z in zs]
    ch.categoryAxis.style = "stacked"
    ch.categoryAxis.labels.fontName, ch.categoryAxis.labels.fontSize = D.FONT, 7
    ch.categoryAxis.labels.fillColor = D.INK
    ch.categoryAxis.strokeColor = D.RULE
    ch.valueAxis.valueMin = 0
    ch.valueAxis.labels.fontName, ch.valueAxis.labels.fontSize = D.FONT, 6.5
    ch.valueAxis.labels.fillColor = D.MUTED
    ch.valueAxis.labelTextFormat = lambda v: f"{v / 1000:,.0f}k" if v else "0"
    ch.valueAxis.strokeColor = D.RULE
    ch.valueAxis.visibleGrid, ch.valueAxis.gridStrokeColor, ch.valueAxis.gridStrokeWidth = True, colors.HexColor("#E7ECF2"), 0.4
    ch.bars[0].fillColor, ch.bars[1].fillColor = WATER_C, SEWER_C
    ch.bars.strokeColor = colors.white
    ch.bars.strokeWidth = 0.6
    ch.barWidth = 9
    ch.groupSpacing = 4
    d.add(ch)
    # total at the end of each bar (selective direct labels)
    mx = ch.valueAxis.valueMax or max(z["total"] for z in zs)
    for i, z in enumerate(zs):
        x = ch.x + ch.width * (max(z["water"], 0) + max(z["sewer"], 0)) / mx + 3
        y = ch.y + 13 * i + 13 / 2 - 2.5
        d.add(String(x, y, _n(z["total"], 0), fontName=D.FONT, fontSize=6.5, fillColor=D.INK))
    # legend
    for j, (lab, c) in enumerate((("Water", WATER_C), ("Sewer", SEWER_C))):
        from reportlab.graphics.shapes import Rect
        d.add(Rect(ch.x + j * 62, 4, 8, 8, fillColor=c, strokeColor=None))
        d.add(String(ch.x + j * 62 + 11, 5.5, lab, fontName=D.FONT, fontSize=7, fillColor=D.INK))
    d.add(String(ch.x + ch.width, 5.5, "cubic metres", fontName=D.FONT, fontSize=6.5, fillColor=D.MUTED, textAnchor="end"))
    return d


def _kpis(width, items):
    cw = width / len(items)
    cells = [[Paragraph((f'<font size="6.8" color="#5B6B7B">{D._esc(k).upper()}</font><br/>'
                         f'<font size="14" color="#17375E"><b>{D._esc(v)}</b></font>'
                         + (f'<br/><font size="6.8" color="#5B6B7B">{D._esc(s)}</font>' if s else "")).replace(" m3", " " + M3),
                        D._ps("kp", 8, leading=15)) for k, v, s in items]]
    t = Table(cells, colWidths=[cw] * len(items))
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, D.RULE), ("INNERGRID", (0, 0), (-1, -1), 0.6, D.RULE),
                           ("BACKGROUND", (0, 0), (-1, -1), D.TINT), ("TOPPADDING", (0, 0), (-1, -1), 5),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 7)]))
    return t


def pdf(period: date) -> bytes:
    r = report(period)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=11 * mm, bottomMargin=15 * mm,
                            title=f"Billed volumes per zone {period:%B %Y}", author=D.COMPANY["name"])
    W = A4[0] - 24 * mm
    p0 = date.fromisoformat(r["period"])
    t = r["totals"]
    prev_lab = date.fromisoformat(r["prev_period"]).strftime("%b %Y") if r["prev_period"] else None
    story = [D._header(W, "BILLED VOLUMES", [("Report", "Water and sewer per zone"), ("Period", p0.strftime("%B %Y")),
                                             ("Source", "Posted listing" if r["stage"] == "POSTED" else "Pre-billing (reconciled)"),
                                             ("Units", "Cubic metres"), ("Run", date.today().strftime("%d %b %Y"))]),
             Spacer(1, 4 * mm)]
    story.append(_kpis(W, [
        ("Water billed", _n(t["water"], 0) + " m3", f"{t['water'] / t['total'] * 100:.1f}% of the total" if t["total"] else ""),
        ("Sewer billed", _n(t["sewer"]) + " m3", f"{t['sewer'] / t['total'] * 100:.1f}% of the total" if t["total"] else ""),
        ("Total billed", _n(t["total"]) + " m3", f"{_chg(t['total'], t['prev_total'])} vs {prev_lab} ({_n(t['prev_total'], 0)} m3)" if prev_lab else ""),
        ("Accounts billed", f"{t['accounts']:,}", f"{len(r['zones'])} zones"),
    ]))
    story += [Spacer(1, 4 * mm), Paragraph("SUMMARY BY ZONE", D.S["sec"]), Spacer(1, 1.5 * mm)]
    vs = f"vs {prev_lab}" if prev_lab else "Change"
    head = [_h("Zone", False), _h("Routes"), _h("Accounts"), _h("Sewer m3"), _h("Water m3"), _h("Total m3"), _h("Share"), _h(vs)]
    data = [head]
    for z in r["zones"]:
        data.append([z["zone"], str(len(z["routes"])), f"{z['accounts']:,}", _n(z["sewer"]), _n(z["water"]), _n(z["total"]),
                     f"{z['total'] / t['total'] * 100:.1f}%" if t["total"] else "", _chg(z["total"], z["prev_total"])])
    data.append(["Total", str(sum(len(z["routes"]) for z in r["zones"])), f"{t['accounts']:,}", _n(t["sewer"]), _n(t["water"]),
                 _n(t["total"]), "100%", _chg(t["total"], t["prev_total"])])
    cw = [44 * mm, 15 * mm, 19 * mm, 24 * mm, 24 * mm, 24 * mm, 16 * mm, W - 166 * mm]
    story.append(D._grid(data, cw, num_cols=range(1, 8), total_row=True, size=8))
    story += [Spacer(1, 5 * mm), Paragraph(f"VOLUME BY ZONE ({M3})", D.S["sec"]), Spacer(1, 1 * mm), _chart(r["zones"], W)]
    cm = r.get("check_meters") or {}
    note = ((f"Check meters left out: {cm['n']} account(s) with {_n(cm['w'])} m3 measured (status CHECK METER - their water "
             "is billed on the accounts they serve). " if cm.get("n") else "") + f"Source: {r['source']}. Billed volume = the volume charged on each account (water: metered or assessed "
            "consumption; sewer: the sewer volume billed). Negative volumes are credits for over-billing in earlier months "
            "and are included, as in the billing system's report; they are listed at the end."
            + (f" The comparison is with {prev_lab} from the {'posted' if r['prev_stage'] == 'POSTED' else 'pre-billing'} listing." if prev_lab else ""))
    story += [Spacer(1, 2 * mm), Paragraph(D._esc(note).replace(" m3", " " + M3), D.S["note"])]

    # detail: zone and route
    story += [PageBreak(), D._header(W, "VOLUMES BY ROUTE", [("Report", "Water and sewer per zone and route"),
                                                             ("Period", p0.strftime("%B %Y")), ("Units", "Cubic metres")]), Spacer(1, 4 * mm)]
    head = [_h("Zone", False), _h("Route", False), _h("Accounts"), _h("Sewer m3"), _h("Water m3"), _h("Total m3"), _h(vs)]
    data, zone_rows, sub_rows, neg_cells = [head], [], [], []
    for z in r["zones"]:
        first = True
        for rt in z["routes"]:
            data.append([z["zone"] if first else "", rt["route"], f"{rt['accounts']:,}", _n(rt["sewer"]), _n(rt["water"]),
                         _n(rt["total"]), _chg(rt["total"], rt["prev_total"])])
            if first:
                zone_rows.append(len(data) - 1)
            for c, v in ((3, rt["sewer"]), (4, rt["water"]), (5, rt["total"])):
                if v < 0:
                    neg_cells.append((c, len(data) - 1))
            first = False
        data.append(["", f"Total {z['zone']}", f"{z['accounts']:,}", _n(z["sewer"]), _n(z["water"]), _n(z["total"]),
                     _chg(z["total"], z["prev_total"])])
        sub_rows.append(len(data) - 1)
    data.append(["Totals", "", f"{t['accounts']:,}", _n(t["sewer"]), _n(t["water"]), _n(t["total"]), _chg(t["total"], t["prev_total"])])
    cw = [32 * mm, 42 * mm, 19 * mm, 24 * mm, 24 * mm, 24 * mm, W - 165 * mm]
    g = D._grid(data, cw, num_cols=range(2, 7), total_row=True, zebra=False, size=7.8)
    st = []
    for i in sub_rows:
        st += [("FONT", (1, i), (-1, i), D.BOLD, 7.8), ("BACKGROUND", (0, i), (-1, i), D.TINT), ("LINEBELOW", (0, i), (-1, i), 0.8, D.RULE)]
    for i in zone_rows:
        st += [("FONT", (0, i), (0, i), D.BOLD, 7.8), ("TEXTCOLOR", (0, i), (0, i), D.NAVY)]
    for c, i in neg_cells:
        st.append(("TEXTCOLOR", (c, i), (c, i), colors.HexColor("#B42318")))
    g.setStyle(TableStyle(st))
    story.append(g)

    if r["negative"]:
        rows = [[_h("Account", False), _h("Customer", False), _h("Zone / route", False), _h("Status", False), _h("Prev rdg"),
                 _h("Cur rdg"), _h("Consp."), _h("Water m3"), _h("Sewer m3")]]
        for a in r["negative"][:60]:
            rows.append([a["acc_no"], (a["customer_name"] or "")[:34], f"{a['zone'] or ''} / {a['route'] or ''}", a["acc_status"] or "",
                         _n(a["prev_rdg"]), _n(a["cur_rdg"]), _n(a["consp"]), _n(a["water_billed"]), _n(a["sewer_billed"])])
        cw = [18 * mm, 44 * mm, 36 * mm, 12 * mm, 15 * mm, 15 * mm, 17 * mm, 15 * mm, W - 172 * mm]
        story += [Spacer(1, 6 * mm), KeepTogether([
            Paragraph("ACCOUNTS WITH A NEGATIVE BILLED VOLUME", D.S["sec"]), Spacer(1, 1 * mm),
            Paragraph(D._esc(f"{len(r['negative'])} account(s). A negative volume credits back consumption billed in earlier months "
                             "(e.g. an estimate replaced by a reading). Large ones deserve a check: they reduce the zone's volume."),
                      D.S["note"]), Spacer(1, 1.5 * mm),
            D._grid(rows, cw, num_cols=range(4, 9), size=7.3)])]
    D._build(doc, story)
    return buf.getvalue()


# ------------------------------------------------------------------ Excel
def xlsx(period: date) -> bytes:
    import xlsxwriter
    r = report(period)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    h1 = wb.add_format({"bold": True, "font_size": 13, "font_color": "#17375E"})
    mu = wb.add_format({"italic": True, "font_color": "#5B6B7B"})
    hd = wb.add_format({"bold": True, "bg_color": "#17375E", "font_color": "white", "border": 1})
    num = wb.add_format({"num_format": "#,##0.00;(#,##0.00);-"})
    pct = wb.add_format({"num_format": "+0.0%;-0.0%;0.0%"})
    zb = wb.add_format({"bold": True, "font_color": "#17375E"})
    sub = wb.add_format({"bold": True, "bg_color": "#EEF3F9", "num_format": "#,##0.00;(#,##0.00);-"})
    subl = wb.add_format({"bold": True, "bg_color": "#EEF3F9"})
    tot = wb.add_format({"bold": True, "top": 2, "bottom": 6, "num_format": "#,##0.00;(#,##0.00);-"})
    p0 = date.fromisoformat(r["period"])
    ws = wb.add_worksheet("By zone and route")
    ws.write(0, 0, f"{D.COMPANY['name']} - billed volumes per zone, {p0:%B %Y}", h1)
    ws.write(1, 0, f"Cubic metres. Source: {r['source']}.", mu)
    cols = ["Zone", "Route", "Accounts", "Sewer m³", "Water m³", "Total m³", "Previous month m³", "Change"]
    ws.write_row(3, 0, cols, hd)
    row = 4
    for z in r["zones"]:
        for i, rt in enumerate(z["routes"]):
            ws.write(row, 0, z["zone"] if i == 0 else "", zb)
            ws.write(row, 1, rt["route"])
            ws.write_number(row, 2, rt["accounts"])
            for c, k in ((3, "sewer"), (4, "water"), (5, "total")):
                ws.write_number(row, c, rt[k], num)
            if rt["prev_total"] is not None:
                ws.write_number(row, 6, rt["prev_total"], num)
                if rt["prev_total"]:
                    ws.write_number(row, 7, (rt["total"] - rt["prev_total"]) / abs(rt["prev_total"]), pct)
            row += 1
        ws.write(row, 0, "", subl)
        ws.write(row, 1, f"Total {z['zone']}", subl)
        ws.write_number(row, 2, z["accounts"], subl)
        for c, k in ((3, "sewer"), (4, "water"), (5, "total")):
            ws.write_number(row, c, z[k], sub)
        ws.write(row, 6, z["prev_total"] if z["prev_total"] is not None else "", sub)
        ws.write(row, 7, "", subl)
        row += 1
    t = r["totals"]
    ws.write(row, 0, "Totals", tot)
    ws.write(row, 1, "", tot)
    ws.write_number(row, 2, t["accounts"], tot)
    for c, k in ((3, "sewer"), (4, "water"), (5, "total")):
        ws.write_number(row, c, t[k], tot)
    if t["prev_total"] is not None:
        ws.write_number(row, 6, t["prev_total"], tot)
    ws.set_column(0, 0, 18)
    ws.set_column(1, 1, 24)
    ws.set_column(2, 2, 10)
    ws.set_column(3, 7, 14)
    ws.freeze_panes(4, 2)
    ws2 = wb.add_worksheet("Negative volumes")
    cols = ["Account", "Customer", "Zone", "Route", "Category", "Status", "Prev rdg", "Cur rdg", "Consumption", "Water m³", "Sewer m³"]
    ws2.write_row(0, 0, cols, hd)
    for i, a in enumerate(r["negative"], 1):
        ws2.write_row(i, 0, [a["acc_no"], a["customer_name"], a["zone"], a["route"], a["category"], a["acc_status"]])
        for c, k in enumerate(("prev_rdg", "cur_rdg", "consp", "water_billed", "sewer_billed"), 6):
            if a[k] is not None:
                ws2.write_number(i, c, a[k], num)
    ws2.set_column(1, 1, 32)
    ws2.set_column(2, 4, 16)
    ws2.set_column(6, 10, 12)
    wb.close()
    return buf.getvalue()
