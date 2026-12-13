"""The WASREB indicator pack and the board pack, from live data.

WASREB pack: the regulator's key performance indicators for any period, each with its numerator, denominator, where the figure
comes from in this system and the benchmark, as Excel and PDF. "Complete" means every indicator could be worked out from the
system's own data (the service-area population is a setting) — the roadmap's Phase 4 exit test.
Board pack: highlights, finance, commercial, operations, people, the WASREB indicators and the phase gates, as one PDF.
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db
from ..perf import periods as PP

EAT = ZoneInfo("Africa/Nairobi")
DEFAULTS = {"service_area_population": 0, "persons_per_connection": 5.0, "payroll_budget_words": "salar,wage,allowance,gratuity,nssf,housing levy,pension"}
ACTIVE = ("ON", "CONP", "CHECK METER", "CORT")


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM rpt_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def save_settings(body: dict, by: str) -> dict:
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        v = str(v) if isinstance(DEFAULTS[k], str) else float(v)
        db.execute("""INSERT INTO rpt_settings (key, value, updated_by) VALUES (%s,%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value,
                      updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def _f(x) -> float:
    return float(x or 0)


def _pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def wasreb(d0: date, d1: date) -> dict:
    cfg = settings()
    m0, m1 = d0.replace(day=1), d1.replace(day=1)
    act = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE meter_no IS NOT NULL AND meter_no<>'' AND coalesce(meter_status,'') NOT IN ('REMOVED','NONE','NO METER'))
                                 metered, sum(coalesce(households,1) * coalesce(persons_per_hh, %s)) persons,
                                 count(*) FILTER (WHERE service ILIKE '%%SEWER%%') sewer
                          FROM cis_accounts WHERE status = ANY(%s)""", (cfg["persons_per_connection"], list(ACTIVE)))
    billed = db.fetch_one("SELECT sum(amount) s, sum(m3) m3 FROM cis_invoices WHERE period BETWEEN %s AND %s AND status<>'CANCELLED'", (m0, m1))
    coll = _f(db.fetch_one("""SELECT sum(amount) s FROM cis_payments WHERE status='POSTED' AND (paid_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s""",
                           (d0, d1))["s"])
    prod = db.fetch_one("""SELECT sum(l.volume_m3) v, avg(l.supply_hours) h FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works
                           WHERE w.kind<>'STP' AND l.log_date BETWEEN %s AND %s""", (d0, d1))
    rd = db.fetch_one("""SELECT sum(billed_m3) b FROM cis_readings WHERE period BETWEEN %s AND %s""", (m0, m1))
    q = {p: db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE passed) ok FROM ops_tests WHERE param=%s
                            AND (sampled_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s""", (p, d0, d1)) for p in ("RCL", "ECOLI")}
    gl = db.fetch_one("""SELECT sum(l.credit-l.debit) FILTER (WHERE a.class='REVENUE') rev,
                                sum(l.debit-l.credit) FILTER (WHERE a.class='EXPENSE' AND a.name NOT ILIKE '%%depreciation%%' AND a.name NOT ILIKE '%%amortis%%') om
                         FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
                         WHERE p.posting_date BETWEEN %s AND %s""", (d0, d1))
    pay = _f(db.fetch_one("""SELECT sum(s.gross + s.nssf_er + s.ahl_er) c FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id
                             WHERE r.status IN ('APPROVED','PAID') AND r.period BETWEEN %s AND %s""", (m0, m1))["c"])
    staff = db.fetch_one("""SELECT count(*) n FROM hr_employees WHERE hire_date <= %s AND (exit_date IS NULL OR exit_date >= %s)""", (d1, d1))["n"]
    pop = _f(cfg["service_area_population"])
    siv, bm3 = _f(prod["v"]), _f(rd["b"])
    rows = [
        ("Water coverage", "%", _pct(_f(act["persons"]), pop), _f(act["persons"]), pop, "people served (active connections × persons) ÷ service-area population (setting)", "≥ 90 %"),
        ("Drinking water quality: residual chlorine", "%", _pct(q["RCL"]["ok"], q["RCL"]["n"]), q["RCL"]["ok"], q["RCL"]["n"], "tests within limit ÷ tests (Operations → Quality)", "≥ 95 %"),
        ("Drinking water quality: bacteriological", "%", _pct(q["ECOLI"]["ok"], q["ECOLI"]["n"]), q["ECOLI"]["ok"], q["ECOLI"]["n"], "E. coli tests passed ÷ tests", "≥ 98 %"),
        ("Hours of supply", "h/day", round(_f(prod["h"]), 1) if prod["h"] is not None else None, None, None, "average hours of supply in the plant logs", "≥ 21"),
        ("Non-revenue water", "%", _pct(siv - bm3, siv), siv - bm3, siv, "(water produced − billed) ÷ produced (plant logs, readings)", "≤ 25 %"),
        ("Metering ratio", "%", _pct(act["metered"], act["n"]), act["metered"], act["n"], "active connections with a working meter ÷ active connections", "100 %"),
        ("Revenue collection efficiency", "%", _pct(coll, _f(billed["s"])), coll, _f(billed["s"]), "collections ÷ billing in the period", "≥ 95 %"),
        ("O&M cost coverage", "%", _pct(_f(gl["rev"]), _f(gl["om"])), _f(gl["rev"]), _f(gl["om"]), "operating revenue ÷ O&M costs (ledger, excluding depreciation)", "≥ 150 %"),
        ("Personnel cost as share of O&M", "%", _pct(pay, _f(gl["om"])), pay, _f(gl["om"]), "payroll gross + employer contributions ÷ O&M costs", "≤ 40 %"),
        ("Staff per 1,000 connections", "", round(1000 * staff / act["n"], 1) if act["n"] else None, staff, act["n"], "staff serving at the end of the period ÷ active connections × 1,000", "≤ 7"),
        ("Water produced", "m³", round(siv), None, None, "plant logs", ""),
        ("Water billed", "m³", round(_f(billed["m3"])), None, None, "bills in the period", ""),
        ("Active water connections", "", act["n"], None, None, "customer accounts with an active status", ""),
        ("Sewer connections", "", act["sewer"], None, None, "active accounts with sewer service", ""),
        ("Average tariff", "KES/m³", round(_f(billed["s"]) / _f(billed["m3"]), 2) if _f(billed["m3"]) else None, _f(billed["s"]), _f(billed["m3"]), "billing ÷ m³ billed", ""),
    ]
    ind = [{"indicator": a, "unit": u, "value": v, "numerator": n, "denominator": dd, "source": s, "benchmark": bm} for a, u, v, n, dd, s, bm in rows]
    missing = [i["indicator"] for i in ind if i["value"] is None]
    return {"from": d0, "to": d1, "indicators": ind, "complete": not missing, "missing": missing, "generated_at": datetime.now(EAT)}


def wasreb_xlsx(p: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "WASREB KPIs"
    ws.append([f"WASREB key performance indicators, {p['from']:%d %b %Y} – {p['to']:%d %b %Y}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Generated {p['generated_at']:%d %b %Y %H:%M} from the system's data" + ("" if p["complete"] else f"; missing: {', '.join(p['missing'])}")])
    ws.append([])
    ws.append(["Indicator", "Value", "Unit", "Numerator", "Denominator", "Benchmark", "Source"])
    for c in ws[4]:
        c.font = Font(bold=True)
    for i in p["indicators"]:
        ws.append([i["indicator"], i["value"], i["unit"], i["numerator"], i["denominator"], i["benchmark"], i["source"]])
    for col, w in zip("ABCDEFG", (42, 12, 8, 16, 16, 12, 70)):
        ws.column_dimensions[col].width = w
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _doc(title: str, story_fn) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate
    b = io.BytesIO()
    doc = SimpleDocTemplate(b, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm, title=title)
    doc.build(story_fn())
    return b.getvalue()


def _table(data, widths=None, money_cols=()):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17375E")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9D3DD")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           *[("ALIGN", (c, 1), (c, -1), "RIGHT") for c in money_cols]]))
    return t


def _n(v, d=0):
    return "—" if v is None else f"{float(v):,.{d}f}"


def wasreb_pdf(p: dict) -> bytes:
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, Spacer
    from .. import config
    st = getSampleStyleSheet()

    def story():
        rows = [["Indicator", "Value", "Benchmark", "Numerator / denominator"]] + [
            [Paragraph(i["indicator"], st["BodyText"]), f"{_n(i['value'], 1)} {i['unit']}".strip(), i["benchmark"],
             Paragraph((f"{_n(i['numerator'])} / {_n(i['denominator'])} — " if i["numerator"] is not None else "") + i["source"], st["BodyText"])]
            for i in p["indicators"]]
        return [Paragraph((config.COMPANY.get("name") or "").rstrip("."), st["Normal"]), Paragraph("WASREB key performance indicators", st["Title"]),
                Paragraph(f"{p['from']:%d %B %Y} to {p['to']:%d %B %Y} · generated {p['generated_at']:%d %b %Y %H:%M} from the system's own data", st["Normal"]),
                Spacer(1, 8), _table(rows, [150, 70, 60, 230], (1,))]
    return _doc("WASREB KPIs", story)


def board_pack(d0: date, d1: date, by: str = "system") -> bytes:
    """Highlights, finance, commercial, operations, people, the WASREB indicators and the phase gates for the period."""
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, Spacer
    from .. import config
    from . import dashboards as DB
    from . import gates as G
    st = getSampleStyleSheet()
    tiles = DB._tiles(min(d1, DB._today()))
    m0 = d0.replace(day=1)
    bill = db.fetch_all("""SELECT to_char(period,'Mon YYYY') m, period, sum(amount) billed FROM cis_invoices WHERE period BETWEEN %s AND %s AND status<>'CANCELLED'
                           GROUP BY 1,2 ORDER BY 2""", (m0, d1))
    paid = {r["m"]: r["s"] for r in db.fetch_all("""SELECT to_char(date_trunc('month', paid_at AT TIME ZONE 'Africa/Nairobi'),'Mon YYYY') m, sum(amount) s FROM cis_payments
                                                   WHERE status='POSTED' AND (paid_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s GROUP BY 1""", (d0, d1))}
    cls = db.fetch_all("""SELECT a.class, sum(l.debit-l.credit) net FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
                          WHERE p.posting_date BETWEEN %s AND %s AND a.class IN ('REVENUE','EXPENSE') GROUP BY 1""", (d0, d1))
    prod = db.fetch_all("""SELECT w.name, sum(l.volume_m3) m3, avg(l.supply_hours) h FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works
                           WHERE l.log_date BETWEEN %s AND %s GROUP BY 1 ORDER BY 2 DESC""", (d0, d1))
    hc = db.fetch_all("SELECT coalesce(department,'—') d, count(*) n FROM hr_employees WHERE status='ACTIVE' GROUP BY 1 ORDER BY 2 DESC")
    wo = db.fetch_all("""SELECT kind, count(*) n, sum(cost) cost FROM ops_work_orders WHERE (opened_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s
                         GROUP BY 1 ORDER BY 2 DESC""", (d0, d1))
    wr = wasreb(d0, d1)
    gates = G.status()

    def story():
        s = [Paragraph((config.COMPANY.get("name") or "").rstrip("."), st["Normal"]), Paragraph("Board pack", st["Title"]),
             Paragraph(f"{d0:%d %B %Y} to {d1:%d %B %Y} · prepared from live data on {datetime.now(EAT):%d %B %Y %H:%M} by {by}", st["Normal"]), Spacer(1, 10),
             Paragraph("1. Highlights", st["Heading2"]),
             _table([["Measure", "Value", "Note"]] + [[t["label"], f"{_n(t['value'], 1 if t['unit'] == '%' else 0)} {t['unit']}".strip(), Paragraph(t["hint"] or "", st["BodyText"])]
                                                     for t in tiles.values() if "MD" in t["roles"]], [170, 100, 240], (1,)),
             Paragraph("2. Finance", st["Heading2"]),
             _table([["", "KES"]] + [["Income" if r["class"] == "REVENUE" else "Expenditure", _n(-r["net"] if r["class"] == "REVENUE" else r["net"])] for r in cls]
                    + [["Surplus", _n(-sum(_f(r["net"]) for r in cls))]], [200, 120], (1,)),
             Paragraph("3. Billing and collections", st["Heading2"]),
             _table([["Month", "Billed", "Collected", "Efficiency"]] + [[r["m"], _n(r["billed"]), _n(paid.get(r["m"])), f"{_pct(_f(paid.get(r['m'])), _f(r['billed'])) or 0}%"]
                                                                      for r in bill], [100, 110, 110, 80], (1, 2, 3)),
             Paragraph("4. Operations", st["Heading2"]),
             _table([["Works", "m³", "Hours of supply"]] + [[r["name"], _n(r["m3"]), _n(r["h"], 1)] for r in prod], [220, 100, 100], (1, 2)), Spacer(1, 6),
             _table([["Work orders", "Number", "Cost KES"]] + [[r["kind"].title(), r["n"], _n(r["cost"])] for r in wo], [220, 100, 100], (1, 2)),
             Paragraph("5. People", st["Heading2"]),
             _table([["Department", "Staff"]] + [[r["d"], r["n"]] for r in hc], [220, 100], (1,)),
             Paragraph(tiles["payroll_cost"]["hint"] or "", st["BodyText"]), PageBreak(),
             Paragraph("6. WASREB indicators", st["Heading2"]),
             _table([["Indicator", "Value", "Benchmark"]] + [[i["indicator"], f"{_n(i['value'], 1)} {i['unit']}".strip(), i["benchmark"]] for i in wr["indicators"]],
                    [260, 100, 100], (1,)),
             Paragraph("7. Phase gates (go-live 1 July 2028)", st["Heading2"]),
             _table([["Phase", "Exit test", "Live result", "Signed off"]] + [[g["phase"], Paragraph(g["title"], st["BodyText"]), "PASS" if g["passed"] else "FAIL",
                                                                              f"{g['signoff']['signed_by']} {g['signoff']['at']:%d %b %Y}" if g.get("signoff") else "—"]
                                                                             for g in gates], [40, 280, 60, 120])]
        return s
    return _doc("Board pack", story)
