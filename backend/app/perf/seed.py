"""First-start seed of the budget & performance module from assets/perf_seed.json
(built by tools/build_perf_seed.py from the budget workbooks and dashboards)."""
from ..units import normalize
import json
import logging
import re
from pathlib import Path

from .. import db
from . import periods

log = logging.getLogger(__name__)
SEED = Path(__file__).resolve().parents[1] / "assets" / "perf_seed.json"

DEPARTMENTS = [("FIN", "Finance & billing"), ("SALES", "Sales & customer care"), ("PROD", "Production & water quality"),
               ("DIST", "Distribution & NRW"), ("STP", "Sewerage & STP"), ("PROPOOR", "Pro-poor services"),
               ("HR", "HR & administration"), ("ICT", "ICT"), ("PROC", "Procurement & stores")]

ZONES = ["MAI-MAHIU", "MAI MAHIU", "HELLSGATE", "HELLS GATE", "SITE", "CBD", "CCCR", "KABATI", "KIHOTO", "LAKEVIEW",
         "HOPEWELL", "KAMERE", "LONGONOT", "KAYOLE", "IHINDU", "KINAMBA"]
REGIONS = ["CENTRAL", "SOUTHERN", "EASTERN"]

# --- Finance dashboard: where each KPI's actual and target come from -----------------------------
FIN = {
    "FIN.1": ("BUDGET:R-WATER+R-BULK+R-KIOSK", "BUDGET:R-WATER+R-BULK+R-KIOSK", "Total water sales (incl. bulk and prepaid kiosks)"),
    "FIN.2": ("BUDGET:R-SEWER", "BUDGET:R-SEWER", None),
    "FIN.a": ("BUDGET:R-BULK", "BUDGET:R-BULK", None),
    "FIN.b1": ("BUDGET:R-LEVY", "BUDGET:R-LEVY", None),
    "FIN.c": ("BUDGET:R-CONN-W", "BUDGET:R-CONN-W", None),
    "FIN.e": ("BUDGET:R-CONN-S", "BUDGET:R-CONN-S", None),
    "FIN.k": ("BUDGET:R-RECON-W+R-RECON-S", "BUDGET:R-RECON-W+R-RECON-S", None),
    "FIN.y": ("BUDGET:R-KIOSK", "BUDGET:R-KIOSK", None),
    "FIN.w": ("AUTO:sales:w", None, "Misc income (meter test, stolen meters, miscellaneous, other penalties)"),
    "FIN.z": ("BUDGET:R-UNBLOCK", "BUDGET:R-UNBLOCK", None),
    "FIN.j": ("AUTO:sales:illegal", None, "Penalties - illegal connections (water + sewer)"),
    "FIN.4(i)": ("BUDGET:R-EXH-CO", "BUDGET:R-EXH-CO", None),
    "FIN.4(ii)": ("BUDGET:R-EXH-CU", "BUDGET:R-EXH-CU", None),
    "FIN.5": ("AUTO:sales:billed", "BUDGET:@billing", "Total billed (excl. deposits and materials)"),
    "FIN.6": ("AUTO:coll:total", "MODEL:collections", "Total collection for the month (excl. deposits and materials)"),
    "FIN.9": ("FORMULA:{FIN.6}/{FIN.5@-1}", "MODEL:coll_eff", "Collection efficiency (collections / previous month's billing)"),
    "FIN.q": ("AUTO:receivables", "MODEL:receivables", "Receivables at close of the month"),
    "FIN.v": ("AUTO:adj:gross", "MODEL:adjustments", "Billing corrections - credits + debits (excl. payment transfers)"),
}
for reg, (w, s_, o, t, c, e) in {"CENTRAL": ("10", "11", "11a", "12", "13", "14"),
                                 "SOUTHERN": ("15", "16", "16A", "17", "18", "14(2)"),
                                 "EASTERN": ("10(2)", "11(2)", "11a(2)", "12(2)", "13(2)", "14(3)")}.items():
    FIN[f"FIN.{w}"] = (f"AUTO:sales:water_all:region={reg}", None, None)
    FIN[f"FIN.{s_}"] = (f"AUTO:sales:sewer:region={reg}", None, None)
    FIN[f"FIN.{o}"] = (f"AUTO:sales:other:region={reg}", None, f"Other sales - {reg.title()} (excl. deposits and materials)")
    FIN[f"FIN.{t}"] = (f"FORMULA:{{FIN.{w}}}+{{FIN.{s_}}}+{{FIN.{o}}}", None, None)
    FIN[f"FIN.{c}"] = (f"AUTO:coll:total:region={reg}", f"MODEL:coll_region={reg}", None)
    FIN[f"FIN.{e}"] = (f"FORMULA:{{FIN.{c}}}/{{FIN.{t}@-1}}", f"FORMULA:{{FIN.{c}}}/{{FIN.{t}@-1}}", None)

NEW_KPIS = [  # dept, code, section, name, unit, polarity, agg, actual_source, target_source, default target, tolerance
    ("FIN", "FIN.vpct", "AMOUNT RECEIVABLES", "Billing corrections as % of billing", "%", "L", "AVG",
     "FORMULA:{FIN.v}/{FIN.5}", "MODEL:adj_pct", None, 0.5),
    ("FIN", "FIN.vnet", "AMOUNT RECEIVABLES", "Net adjustments incl. payment transfers (for information)", "Ksh", "H", "SUM",
     "AUTO:adj:net_all", None, None, None),
    ("FIN", "FIN.REV", "BUDGET PERFORMANCE", "Total revenue", "Ksh", "H", "SUM", "BUDGET:@income", "BUDGET:@income", None, None),
    ("FIN", "FIN.OPEX", "BUDGET PERFORMANCE", "Total expenditure", "Ksh", "L", "SUM", "BUDGET:@expense", "BUDGET:@expense", None, None),
    ("FIN", "FIN.NET", "BUDGET PERFORMANCE", "Net result (surplus / deficit)", "Ksh", "H", "SUM",
     "FORMULA:{FIN.REV}-{FIN.OPEX}", "FORMULA:{FIN.REV}-{FIN.OPEX}", None, None),
    ("FIN", "FIN.CAPEX", "BUDGET PERFORMANCE", "Capital expenditure (absorption)", "Ksh", "H", "SUM", "BUDGET:@capex", "BUDGET:@capex", None, None),
    # HR
    ("HR", "HR.STAFFCOST", "STAFF COSTS", "Personnel costs", "Ksh", "L", "SUM", "BUDGET:@grp=Personnel expenses", "BUDGET:@grp=Personnel expenses", None, None),
    ("HR", "HR.STAFFPCT", "STAFF COSTS", "Personnel costs as % of revenue", "%", "L", "AVG", "FORMULA:{HR.STAFFCOST}/{FIN.REV}", "FORMULA:{HR.STAFFCOST}/{FIN.REV}", None, None),
    ("HR", "HR.OVERTIME", "STAFF COSTS", "Overtime", "Ksh", "L", "SUM", "BUDGET:E-OT", "BUDGET:E-OT", None, None),
    ("HR", "HR.CASUALS", "STAFF COSTS", "Casual / temporary wages", "Ksh", "L", "SUM", "BUDGET:E-CASUAL", "BUDGET:E-CASUAL", None, None),
    ("HR", "HR.HEADCOUNT", "STAFFING", "Staff in post (headcount)", "No.", "H", "LAST", None, None, None, None),
    ("HR", "HR.STAFF1000", "STAFFING", "Staff per 1,000 active water connections", "No.", "L", "AVG",
     "FORMULA:{HR.HEADCOUNT}/{SALES.75}*1000", None, 7, None),
    ("HR", "HR.TURNOVER", "STAFFING", "Staff turnover (%)", "%", "L", "AVG", None, None, 0.01, None),
    ("HR", "HR.ABSENT", "STAFFING", "Absenteeism (%)", "%", "L", "AVG", None, None, 0.02, None),
    ("HR", "HR.TRAINED", "TRAINING & DISCIPLINE", "Staff trained", "No.", "H", "SUM", None, None, 10, None),
    ("HR", "HR.TRAINING", "TRAINING & DISCIPLINE", "Training spend (absorption)", "Ksh", "H", "SUM", "BUDGET:E-TRAINING", "BUDGET:E-TRAINING", None, None),
    ("HR", "HR.DISC", "TRAINING & DISCIPLINE", "Disciplinary cases", "No.", "L", "SUM", None, None, 0, None),
    ("HR", "HR.OPEX", "BUDGET PERFORMANCE", "HR & administration expenditure", "Ksh", "L", "SUM", "BUDGET:@dept=HR", "BUDGET:@dept=HR", None, None),
    ("HR", "HR.CAPEX", "BUDGET PERFORMANCE", "HR & administration capex (absorption)", "Ksh", "H", "SUM", "BUDGET:@dept=HR:CAPEX", "BUDGET:@dept=HR:CAPEX", None, None),
    # ICT
    ("ICT", "ICT.UPTIME_BILL", "SYSTEMS", "Billing system availability", "%", "H", "AVG", None, None, 0.99, None),
    ("ICT", "ICT.UPTIME_ERP", "SYSTEMS", "ERP (Dynamics) availability", "%", "H", "AVG", None, None, 0.99, None),
    ("ICT", "ICT.NETWORK", "SYSTEMS", "Network / internet availability", "%", "H", "AVG", None, None, 0.98, None),
    ("ICT", "ICT.BACKUP", "SYSTEMS", "Successful backups", "%", "H", "AVG", None, None, 1, None),
    ("ICT", "ICT.SECURITY", "SYSTEMS", "Security incidents", "No.", "L", "SUM", None, None, 0, None),
    ("ICT", "ICT.TICKETS", "SUPPORT", "Support requests logged", "No.", "L", "SUM", None, None, None, None),
    ("ICT", "ICT.SLA", "SUPPORT", "Requests resolved within SLA", "%", "H", "AVG", None, None, 0.9, None),
    ("ICT", "ICT.RESTIME", "SUPPORT", "Average resolution time (hours)", "Hours", "L", "AVG", None, None, 24, None),
    ("ICT", "ICT.OPEX", "BUDGET PERFORMANCE", "ICT expenditure", "Ksh", "L", "SUM", "BUDGET:@dept=ICT", "BUDGET:@dept=ICT", None, None),
    ("ICT", "ICT.CAPEX", "BUDGET PERFORMANCE", "ICT capex (absorption)", "Ksh", "H", "SUM", "BUDGET:@dept=ICT:CAPEX", "BUDGET:@dept=ICT:CAPEX", None, None),
    # Procurement
    ("PROC", "PROC.PLAN", "PROCUREMENT PLAN", "Procurement plan executed (cumulative %)", "%", "H", "LAST", None, None, "plan", None),
    ("PROC", "PROC.LPO", "PROCUREMENT PLAN", "Orders issued (LPO / LSO)", "No.", "H", "SUM", None, None, None, None),
    ("PROC", "PROC.LEADTIME", "EFFICIENCY", "Average procurement lead time (days)", "Days", "L", "AVG", None, None, 30, None),
    ("PROC", "PROC.PAYDAYS", "EFFICIENCY", "Average supplier payment period (days)", "Days", "L", "AVG", None, None, 30, None),
    ("PROC", "PROC.AGPO", "EFFICIENCY", "AGPO share of procurement value", "%", "H", "AVG", None, None, 0.3, None),
    ("PROC", "PROC.STOCKOUT", "STORES", "Stock-outs of critical items", "No.", "L", "SUM", None, None, 0, None),
    ("PROC", "PROC.CAPEX", "BUDGET PERFORMANCE", "Capital expenditure - all departments (absorption)", "Ksh", "H", "SUM", "BUDGET:@capex", "BUDGET:@capex", None, None),
    ("PROC", "PROC.OPEX", "BUDGET PERFORMANCE", "Procurement & stores expenditure", "Ksh", "L", "SUM", "BUDGET:@dept=PROC", "BUDGET:@dept=PROC", None, None),
    # Sewerage / STP
    ("STP", "STP.INFLUENT", "TREATMENT", "Sewage treated", "m3", "H", "SUM", None, None, None, None),
    ("STP", "STP.BOD", "TREATMENT", "Effluent BOD compliance", "%", "H", "AVG", None, None, 1, None),
    ("STP", "STP.COD", "TREATMENT", "Effluent COD compliance", "%", "H", "AVG", None, None, 1, None),
    ("STP", "STP.TSS", "TREATMENT", "Effluent TSS compliance", "%", "H", "AVG", None, None, 1, None),
    ("STP", "STP.BLOCK", "SEWER NETWORK", "Sewer blockages reported", "No.", "L", "SUM", None, None, None, None),
    ("STP", "STP.BLOCK24", "SEWER NETWORK", "Blockages cleared within 24 hours", "%", "H", "AVG", None, None, 0.9, None),
    ("STP", "STP.NEWSEWER", "SEWER NETWORK", "New sewer connections", "No.", "H", "SUM", "AUTO:salescount:conn_s", None, None, None),
    ("STP", "STP.EXHTRIPS", "EXHAUSTER SERVICES", "Exhauster trips", "No.", "H", "SUM", "AUTO:salescount:exh_cu", None, None, None),
    ("STP", "STP.EXHREV", "EXHAUSTER SERVICES", "Exhauster revenue", "Ksh", "H", "SUM", "BUDGET:R-EXH-CU+R-EXH-CO", "BUDGET:R-EXH-CU+R-EXH-CO", None, None),
    ("STP", "STP.SEWREV", "REVENUE", "Sewerage sales", "Ksh", "H", "SUM", "BUDGET:R-SEWER", "BUDGET:R-SEWER", None, None),
    ("STP", "STP.POWER", "COSTS", "STP electricity", "Ksh", "L", "SUM", "BUDGET:E-ELEC-S", "BUDGET:E-ELEC-S", None, None),
    ("STP", "STP.RM", "COSTS", "STP repairs & maintenance", "Ksh", "L", "SUM", "BUDGET:E-RM-STP", "BUDGET:E-RM-STP", None, None),
    ("STP", "STP.OPEX", "BUDGET PERFORMANCE", "Sewerage & STP expenditure", "Ksh", "L", "SUM", "BUDGET:@dept=STP", "BUDGET:@dept=STP", None, None),
    ("STP", "STP.CAPEX", "BUDGET PERFORMANCE", "Sewerage capex (absorption)", "Ksh", "H", "SUM", "BUDGET:@dept=STP:CAPEX", "BUDGET:@dept=STP:CAPEX", None, None),
    # budget absorption on the existing dashboards
    ("PROD", "PROD.OPEX", "BUDGET PERFORMANCE", "Production expenditure", "Ksh", "L", "SUM", "BUDGET:@dept=PROD", "BUDGET:@dept=PROD", None, None),
    ("PROD", "PROD.CAPEX", "BUDGET PERFORMANCE", "Production capex (absorption)", "Ksh", "H", "SUM", "BUDGET:@dept=PROD:CAPEX", "BUDGET:@dept=PROD:CAPEX", None, None),
    ("DIST", "DIST.OPEX", "BUDGET PERFORMANCE", "Distribution expenditure", "Ksh", "L", "SUM", "BUDGET:@dept=DIST", "BUDGET:@dept=DIST", None, None),
    ("DIST", "DIST.CAPEX", "BUDGET PERFORMANCE", "Distribution capex (meters, NRW) absorption", "Ksh", "H", "SUM", "BUDGET:@dept=DIST:CAPEX", "BUDGET:@dept=DIST:CAPEX", None, None),
    ("SALES", "SALES.REV", "BUDGET PERFORMANCE", "Water & sewer sales", "Ksh", "H", "SUM", "BUDGET:R-WATER+R-BULK+R-KIOSK+R-SEWER", "BUDGET:R-WATER+R-BULK+R-KIOSK+R-SEWER", None, None),
]


def _zone_region(name: str):
    n = name.upper()
    for z in ZONES:
        if n.startswith(z):
            return f":zone={z}"
    for r in REGIONS:
        if r in n:
            return f":region={r}"
    return ""


def sales_source(name: str, section: str):
    n = re.sub(r"\s+", " ", name.upper())
    sec = (section or "").upper()
    where = _zone_region(n)
    if "NEW WATER" in n or "NEW W CONNECTION" in n or "TOTAL NEW CONNECTION WATER" in n:
        return f"AUTO:salescount:conn_w{where}"
    if "NEW SEWER" in n or "NEW S CONNECTION" in n or "TOTAL NEW CONNECTIONS SEWER" in n:
        return f"AUTO:salescount:conn_s{where}"
    if "EXHAUSTER SALES" in n:
        return f"AUTO:sales:exh_cu{where}"
    if "KSH/M3" in n:
        return f"AUTO:listing:tariff{where}"
    if "WATER(M3)" in n.replace(" ", ""):
        return f"AUTO:listing:water_m3{where}"
    if "WATER(KES)" in n.replace(" ", ""):
        return f"AUTO:listing:water_kes{where}"
    if "SEWER(KES)" in n.replace(" ", "") or "SEWER SALES" in n:
        return f"AUTO:listing:sewer_kes{where}"
    if "ACTIVE" in n and "WATER" in n and "SEWER" not in n:
        return f"AUTO:listing:active_water{where}"
    if "ACTIVE" in n and "SEWER" in n and "WATER" not in n:
        return f"AUTO:listing:active_sewer{where}"
    if n == "TOTAL VOLUME BILLED":
        return "AUTO:listing:water_m3"
    if n == "TOTAL WATER SALES":
        return "AUTO:listing:water_kes"
    if n.startswith("AVG TARIFF WATER"):
        return "AUTO:listing:tariff"
    if n.startswith("AVG TARIFF SEWER"):
        return "AUTO:listing:sewer_per_conn"
    if n == "METERS READ":
        return "AUTO:listing:meters_read"
    if n.startswith("NO. OF ACTIVE ACCOUNTS"):
        return "AUTO:listing:active_accounts"
    if n == "ACCOUNTS BILLED":
        return "AUTO:listing:accounts_billed"
    if "CONNECTIONS-WATER" in sec or n.startswith("TOTALWATER CONNECTION") or n.startswith("TOTAL WATER CONNECTION"):
        if "SEWER" not in n:
            return f"AUTO:listing:water_conn{where}"
    if "CONNECTIONS-SEWER" in sec or "SEWER CONNECTION" in n or re.search(r"-\s*SEWER$", n):
        if "ACTIVE" not in n and "&" not in n:
            return f"AUTO:listing:sewer_conn{where}"
    if re.search(r"-\s*WATER$", n):
        return f"AUTO:listing:water_conn{where}"
    return None


def _link_dist(kpis):
    """Distribution: volume sold from the billing listing, NRW from supplied - sold."""
    out = {}
    by_sec = {}
    for k in kpis:
        by_sec.setdefault(k["section"], []).append(k)
    for sec, ks in by_sec.items():
        s_up = (sec or "").upper()
        where = ""
        for r in REGIONS:
            if s_up.startswith(r):
                where = f":region={r}"
        if s_up.startswith("ZONE - "):
            where = f":zone={s_up[7:].strip().replace('SITE AND SERVICES', 'SITE')}"
        elif s_up in ("KIHOTO", "KAYOLE", "MAI-MAHIU", "LONGONOT", "IHINDU", "KINAMBA"):
            where = f":zone={s_up}"
        sup = next((k for k in ks if "SUPPLIED" in k["name"].upper() or "AVAILABLE FOR SALES" in k["name"].upper()
                    or "AVAILED FOR SALE" in k["name"].upper()), None)
        sold = next((k for k in ks if "SOLD" in k["name"].upper() or "BILLED" in k["name"].upper()), None)
        if sold and (where or s_up.startswith(("GLOBAL", "REGIONAL"))) and s_up not in ("KINUNGI", "GONDI", "NYONJORO"):
            out[sold["code"]] = (f"AUTO:listing:water_m3{where}", None)
        if sup and "AVAILED FOR SALE" in sup["name"].upper():
            out[sup["code"]] = ("FORMULA:{PROD.16b}", None)
        for k in ks:
            if k["name"].upper().startswith("NRW") or k["name"].upper().startswith("GLOBAL") or "LOSS" in k["name"].upper():
                if not (sup and sold):
                    continue
                if k["unit"].strip() == "%":
                    out[k["code"]] = (f"FORMULA:({{{sup['code']}}}-{{{sold['code']}}})/{{{sup['code']}}}", None)
                else:
                    out[k["code"]] = (f"FORMULA:{{{sup['code']}}}-{{{sold['code']}}}", None)
    # transmission loss uses availed (production) vs available for sale (regions)
    tr = [k for k in kpis if (k["section"] or "").upper().startswith("TRANSMISSION")]
    a = next((k for k in tr if "AVAILED" in k["name"].upper()), None)
    b = next((k for k in tr if "REGIONS" in k["name"].upper()), None)
    c = next((k for k in tr if k["unit"].strip() == "%"), None)
    if a and b and c:
        out[a["code"]] = ("FORMULA:{PROD.16b}", None)
        out[c["code"]] = (f"FORMULA:({{{a['code']}}}-{{{b['code']}}})/{{{a['code']}}}", None)
    return out


def _link_prod(kpis):
    """Production sites: totals, % solar, kWh per m³ and production loss from the entered figures."""
    out = {}
    by_sec = {}
    for k in kpis:
        by_sec.setdefault(k["section"], []).append(k)
    for sec, ks in by_sec.items():
        def find(*words):
            return next((k for k in ks if all(w in k["name"].upper() for w in words)), None)
        ab, sup = find("ABSTRACTED"), find("SUPPLIED") or find("SUPLIED")
        grid, solar = find("POWER GRID"), find("POWER SOLAR")
        total = find("TOTAL POWER") or find("POWER CONSUMPTION")
        pct, eff, loss = find("% SOLAR"), find("EFFICIENCY"), find("PRODUCTION LOSS")
        if total and grid and solar and "TOTAL" in total["name"].upper():
            out[total["code"]] = (f"FORMULA:{{{grid['code']}}}+{{{solar['code']}}}", None)
        if pct and solar and total:
            out[pct["code"]] = (f"FORMULA:{{{solar['code']}}}/{{{total['code']}}}", None)
        if eff and total and ab and eff["unit"].upper().startswith("KWH"):
            out[eff["code"]] = (f"FORMULA:{{{total['code']}}}/{{{ab['code']}}}", None)
        if loss and ab and sup and loss["unit"].upper() == "M3":
            out[loss["code"]] = (f"FORMULA:{{{ab['code']}}}-{{{sup['code']}}}", None)
    return out


def _link_propoor(kpis):
    out = {}
    billed = coll = None
    for k in kpis:
        n = k["name"].upper()
        if "AMOUNT" in n and "BILLED" in n and "MATERIAL" not in n:
            billed = k
        elif n.endswith("AMOUNT COLLECTED"):
            coll = k
        elif "COLLECTION EFFICIENCY" in n and "SOCIAL" not in n and billed and coll:
            out[k["code"]] = (f"FORMULA:{{{coll['code']}}}/{{{billed['code']}}}", None)
            billed = coll = None
    return out


def _sales_links(kpis):
    out = {}
    codes = {k["name"].upper(): k["code"] for k in kpis}
    for k in kpis:
        src = sales_source(k["name"], k["section"])
        if src:
            out[k["code"]] = (src, None)
    mr, act, billed = codes.get("METERS READ"), codes.get("NO. OF ACTIVE ACCOUNTS W,W&S &S"), codes.get("ACCOUNTS BILLED")
    act = act or next((c for n, c in codes.items() if n.startswith("NO. OF ACTIVE ACCOUNTS")), None)
    for n, c in codes.items():
        if n.startswith("METER READING EFFICIENCY") and mr and act:
            out[c] = (f"FORMULA:{{{mr}}}/{{{act}}}", None)
        if n.startswith("BILLING EFFICIENCY") and billed and act:
            out[c] = (f"FORMULA:{{{billed}}}/{{{act}}}", None)
        if n.startswith("% RESOLUTION"):
            bk, sv = codes.get("NO. COMPLAINTS BOOKED"), codes.get("NO. COMPLAINTS SOLVED")
            if bk and sv:
                out[c] = (f"FORMULA:{{{sv}}}/{{{bk}}}", None)
    return out


def seed_if_empty():
    if db.fetch_one("SELECT EXISTS (SELECT 1 FROM budget_versions) x")["x"]:
        return
    if not SEED.exists():
        log.warning("perf_seed.json not found - budget module starts empty")
        _departments()
        return
    s = json.loads(SEED.read_text())
    log.info("Seeding budget & performance data…")
    fy = int(s["fy"])
    with db.connect() as conn:
        _departments(conn)
        vid = conn.execute(
            "INSERT INTO budget_versions (fy, name, kind, status, effective_month, reference, notes, created_by, approved_by, approved_at) "
            "VALUES (%s,%s,'ORIGINAL','APPROVED',%s,%s,%s,'system','system',now()) RETURNING id",
            (fy, f"Approved budget {periods.fy_label(fy)}", periods.fy_start(fy), "Budget monitoring report Oct 2026; WIP draft budget",
             "Seeded from the Finance dashboard budget (revenue), the October 2026 budget monitoring report and the WIP draft "
             "(expenditure). Review each line's source and adjust where needed.")).fetchone()[0]
        pvid = conn.execute(
            "INSERT INTO budget_versions (fy, name, kind, status, effective_month, reference, notes, created_by, approved_by, approved_at) "
            "VALUES (%s,%s,'ORIGINAL','APPROVED',%s,%s,%s,'system','system',now()) RETURNING id",
            (fy - 1, f"Budget {periods.fy_label(fy - 1)} (dashboard targets)", periods.fy_start(fy - 1), "FY 2025/26 dashboards",
             "Prior year: KPI targets and actuals from the June 2026 dashboards. Budget lines carry no amounts - "
             "import the 2025/26 budget to compare line by line.")).fetchone()[0]
        with conn.cursor() as cur:
            for ln in s["lines"]:
                months = ln["months"] or [0.0] * 12
                for v_, ms in ((vid, months), (pvid, [0.0] * 12)):
                    cur.execute(
                        "INSERT INTO budget_lines (version_id, code, name, section, grp, line_type, dept, sort, months, phasing, "
                        "auto_source, is_cash, is_billing, source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (v_, ln["code"], ln["name"], ln["section"], ln["group"], ln["type"], ln["dept"], ln["sort"], ms,
                         ln["phasing"], ln["auto"], ln["cash"] and ln["code"] != "O-ADJUST", ln["billing"],
                         ln["source"] if v_ == vid else "structure only"))
            for a in s["line_actuals"]:
                cur.execute("INSERT INTO line_actuals (code, day, granularity, amount, source, note, entered_by) "
                            "VALUES (%s,%s,'M',%s,'IMPORT',%s,'seed') ON CONFLICT DO NOTHING",
                            (a["code"], a["month"], a["amount"], a["note"]))
            for c in s["comments"]:
                cur.execute("INSERT INTO line_comments (code, month, comment, updated_by) VALUES (%s,%s,%s,'seed') "
                            "ON CONFLICT DO NOTHING", (c["code"], c["month"], c["comment"]))
            for x in s["loan"]:
                cur.execute("INSERT INTO loan_schedule (month, interest, principal) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            (x["month"], x["interest"], x["principal"]))
            _opening_bs(cur, fy, s["opening_bs"]["items"])
            rec = s["receivables"]
            cur.execute("INSERT INTO perf_settings (fy, data) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                        (fy, json.dumps({"collection": {"opening_receivables": rec["opening"], "opening_billing": rec["opening_billing"],
                                                        "as_at": rec["as_at"]},
                                         "opening_bs_note": f"Provisional: balances as at {s['opening_bs']['as_at']} from the WIP "
                                                            "PROJECTION sheet. Replace with the audited 30 June 2026 balances."})))
            _kpis(cur, s["kpis"], fy, vid, pvid)
    log.info("Budget & performance data seeded.")


def _departments(conn=None):
    if conn is None:
        with db.connect() as own:
            return _departments(own)
    with conn.cursor() as cur:
        for i, (c, n) in enumerate(DEPARTMENTS):
            cur.execute("INSERT INTO perf_departments (code, name, sort) VALUES (%s,%s,%s) ON CONFLICT (code) DO NOTHING",
                        (c, n, i + 1))


def _opening_bs(cur, fy, items):
    seen_recv = False
    for i, it in enumerate(items):
        g, n = it["group"], it["name"]
        if g.startswith("Non-Current"):
            cls = "NCA"
        elif g.startswith("Bank"):
            if n.lower().startswith("accounts receivable"):
                cls, seen_recv = "RECEIVABLES", True
            else:
                cls = "OCA" if seen_recv else "CASH"
        elif g.startswith("Capital"):
            cls = "RETAINED" if "retained" in n.lower() else "BORROWING" if "borrowing" in n.lower() else "EQUITY"
        elif g.startswith("Payroll"):
            cls = "PAYROLL"
        else:
            cls = "PROV_BD" if "bad debt" in n.lower() else "CL"
        cur.execute("INSERT INTO bs_opening (fy, sort, grp, name, amount) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (fy, i + 1, cls, n, it["amount"]))


def _kpis(cur, kpis, fy, vid, pvid):
    links = {}
    by_dept = {}
    for k in kpis:
        by_dept.setdefault(k["dept"], []).append(k)
    links.update(_sales_links(by_dept.get("SALES", [])))
    links.update(_link_dist(by_dept.get("DIST", [])))
    links.update(_link_prod(by_dept.get("PROD", [])))
    links.update(_link_propoor(by_dept.get("PROPOOR", [])))
    for code, (a, t, _n) in FIN.items():
        links[code] = (a, t)
    months_cur, months_prev = periods.months(fy), periods.months(fy - 1)
    for k in kpis:
        code = k["code"]
        a_src, t_src = links.get(code, (None, None))
        name = FIN.get(code, (None, None, None))[2] or k["name"]
        pol, tol, unit = k["polarity"], 0.9, k["unit"]
        if code in ("FIN.q", "FIN.v"):
            pol = "L"
        if k["dept"] == "PROD":                   # the workbook's colour rules are not consistent across sites
            n = name.upper()
            if any(w in n for w in ("POWER GRID", "TOTAL POWER", "POWER CONSUMPTION", "EFFICIENCY", "LOSS", "COST")):
                pol = "L"
            elif any(w in n for w in ("ABSTRACTED", "SUPPLIED", "SUPLIED", "SOLAR", "AVAILABLE", "TESTS", "COMPLIANCE")):
                pol = "H"
        if code == "FIN.v":
            tol = 0.5
        agg = "LAST" if code == "FIN.q" else k["agg"]
        active = not (code == "FIN.19" or name.strip() in ("Collection Efficiency-",))
        cur.execute(
            "INSERT INTO kpi_defs (code, dept, section, sort, ref, name, unit, polarity, tolerance, agg, phasing, "
            "actual_source, target_source, active) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (code, k["dept"], k["section"], k["sort"], k["ref"], name, normalize(unit), pol, tol, agg,
             "billing" if (a_src or "").startswith(("AUTO:sales", "BUDGET:R-")) else
             "collection" if (a_src or "").startswith("AUTO:coll") else "calendar",
             a_src, t_src, active))
        for i, v in enumerate(k["fy2627"]["target"]):
            if v is not None:
                cur.execute("INSERT INTO kpi_targets VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (code, months_cur[i], vid, v))
        for i, v in enumerate(k["fy2526"]["target"] or []):
            if v is not None:
                cur.execute("INSERT INTO kpi_targets VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (code, months_prev[i], pvid, v))
        # this year's reported figures are kept only where the system has no source of its own
        # (receivables are the ERP's month-end figures and always kept)
        keep_cur = (a_src is None) or code == "FIN.q"
        if code != "FIN.v":
            if keep_cur:
                for i, v in enumerate(k["fy2627"]["actual"]):
                    if v is not None:
                        cur.execute("INSERT INTO kpi_actuals (kpi_code, day, granularity, value, source, note, entered_by) "
                                    "VALUES (%s,%s,'M',%s,'IMPORT','2026/27 dashboard','seed') ON CONFLICT DO NOTHING",
                                    (code, months_cur[i], v))
            for i, v in enumerate(k["fy2526"]["actual"] or []):
                if v is not None:
                    cur.execute("INSERT INTO kpi_actuals (kpi_code, day, granularity, value, source, note, entered_by) "
                                "VALUES (%s,%s,'M',%s,'IMPORT','2025/26 dashboard','seed') ON CONFLICT DO NOTHING",
                                (code, months_prev[i], v))
    for j, (dept, code, sec, name, unit, pol, agg, a_src, t_src, tgt, tol) in enumerate(NEW_KPIS):
        cur.execute(
            "INSERT INTO kpi_defs (code, dept, section, sort, name, unit, polarity, tolerance, agg, phasing, actual_source, "
            "target_source, active) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true) ON CONFLICT DO NOTHING",
            (code, dept, sec, 900 + j, name, normalize(unit), pol, tol or 0.9, agg,
             "month_end" if (a_src or "").startswith("BUDGET:") else "calendar", a_src, t_src))
        if tgt is not None:
            for i, m in enumerate(months_cur):
                val = (i + 1) / 12 if tgt == "plan" else tgt
                cur.execute("INSERT INTO kpi_targets VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (code, m, vid, val))
    cur.execute("UPDATE kpi_defs SET headline = true WHERE code IN ('FIN.1','FIN.2','FIN.5','FIN.6','FIN.9','FIN.q','FIN.v',"
                "'FIN.NET','DIST.C','DIST.128','PROD.16a','PROD.16e','SALES.73(2)','SALES.126(E)','HR.STAFFPCT','STP.BOD',"
                "'PROPOOR.6','ICT.UPTIME_BILL','PROC.CAPEX')")


def reset():
    """Remove all budget & performance data and seed again (used by the developer / tests)."""
    with db.connect() as conn:
        conn.execute("TRUNCATE kpi_notes, kpi_actuals, kpi_targets, kpi_defs, line_comments, line_actuals, "
                     "budget_line_changes, budget_lines, budget_versions, perf_settings, bs_opening, loan_schedule, "
                     "perf_departments RESTART IDENTITY CASCADE")
    seed_if_empty()
