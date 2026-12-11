"""Build backend/app/assets/perf_seed.json from the budget workbooks, dashboards and the
October 2026 budget monitoring report.

Run once by the developer; the JSON ships with the system and is loaded the first time
the server starts with empty budget tables.

    python tools/build_perf_seed.py <uploads folder>

What it extracts
  * Chart of accounts (the Budget Monitoring layout) with FY 2026/27 monthly budgets:
      - revenue lines: the Finance dashboard budget (BUDGET2627), all 12 months;
      - other lines: Oct 2026 and Jul-Oct accumulated from the monitoring report, Nov-Jun
        from the WIP draft BUDGET sheet when it agrees with the report for October,
        otherwise the October figure carried forward.
  * Expense / other-income actuals Jul-Oct 2026 from the monitoring report (October as
    reported, Jul-Sep = accumulated minus October, split evenly - flagged as estimated).
  * Capex lines and the Co-op Bank loan schedule.
  * KPI register, targets and actuals (FY 2026/27 and FY 2025/26) from the five dashboards.
  * Opening balance sheet (March 2026 balances from the WIP PROJECTION sheet, provisional).
"""
import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import openpyxl

UP = Path(sys.argv[1] if len(sys.argv) > 1 else "/mnt/user-data/uploads")
OUT = Path(__file__).resolve().parents[1] / "backend/app/assets/perf_seed.json"


def f(name):
    hits = sorted(UP.glob(f"*{name}*"))
    if not hits:
        raise SystemExit(f"missing file: {name}")
    return hits[-1]


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


# ---------------------------------------------------------------- monitoring report (PDF)
def parse_monitoring():
    txt = subprocess.run(["pdftotext", "-layout", str(f("Budget_Monitoring")), "-"],
                         capture_output=True, text=True).stdout
    NUM = r"-?[\d,]+(?:\.\d+)?%?"
    out = {}
    for line in txt.splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z&()/,.\-' ]*?[A-Za-z)])\s{2,}((?:" + NUM + r"\s+){3,8}" + NUM + r")(.*)$", line)
        if not m:
            continue
        name, nums, rest = m.group(1).strip(), m.group(2).split(), m.group(3).strip()
        vals = [num(x) for x in nums if not x.endswith("%")]
        if len(vals) == 8:                      # no % signs: budget, actual, diff, ratio, ytd budget, ytd actual, ...
            b, a, yb, ya = vals[0], vals[1], vals[4], vals[5]
        elif len(vals) >= 6:
            b, a, _d, yb, ya = vals[0], vals[1], vals[2], vals[3], vals[4]
        elif len(vals) == 5 and name.startswith("Surch"):
            b, a, yb, ya = vals[0], vals[1], 0.0, vals[3]
        else:
            continue
        out.setdefault(name.lower(), {"budget": b, "actual": a, "ytd_budget": yb, "ytd_actual": ya,
                                      "comment": rest if re.search(r"[A-Za-z]{3}", rest) else ""})
    return out


# ---------------------------------------------------------------- chart of accounts
# code, name, section, group, type, dept, phasing, auto source, finance-dashboard KPI sheet, WIP BUDGET row
L = []


def line(code, name, section, group, typ, dept, phasing="calendar", auto=None, fin=None, wip=None, pdf=None,
         cash=True, billing=False):
    L.append(dict(code=code, name=name, section=section, group=group, type=typ, dept=dept, phasing=phasing,
                  auto=auto, fin=fin, wip=wip, pdf=(pdf or name).lower(), cash=cash, billing=billing))


S_REV, S_EXP = "OPERATING REVENUE", "EXPENSES"
line("R-WATER", "Water sales", S_REV, "Water sales", "INCOME", "SALES", "billing", "sales:water", "KPI 1", 10, billing=True)
line("R-BULK", "Bulk sales - water trucks", S_REV, "Water sales", "INCOME", "SALES", "billing", "sales:bulk", "KPI a", 11, billing=True)
line("R-KIOSK", "Prepaid kiosk", S_REV, "Water sales", "INCOME", "PROPOOR", "calendar", "sales:kiosk", "KPI y", None)
line("R-SEWER", "Sewerage sales", S_REV, "Sewer sales", "INCOME", "SALES", "billing", "sales:sewer", "KPI 2", 12, billing=True)
line("R-LEVY", "Sanitation levy", S_REV, "Billing other services", "INCOME", "SALES", "billing", "sales:levy", "KPI b1", 13, billing=True)
line("R-CONN-W", "Connection fees water", S_REV, "Billing other services", "INCOME", "SALES", "workday", "sales:conn_w", "KPI c", None, billing=True)
line("R-RECON-W", "Reconnection fees water", S_REV, "Billing other services", "INCOME", "FIN", "workday", "sales:recon_w", None, None, billing=True)
line("R-MISC", "MISC other & penalties water", S_REV, "Billing other services", "INCOME", "FIN", "workday", "sales:penalties", "KPI j", None, pdf="MISC other & Penalties water", billing=True)
line("R-CONN-S", "Connection fees sewer", S_REV, "Billing other services", "INCOME", "SALES", "workday", "sales:conn_s", "KPI e", None, billing=True)
line("R-RECON-S", "Reconnection fees sewer", S_REV, "Billing other services", "INCOME", "FIN", "workday", "sales:recon_s", None, None, billing=True)
line("R-EXH-CO", "Company exhauster", S_REV, "Billing other services", "INCOME", "STP", "workday", "sales:exh_co", "KPI 4(i)", None, billing=True)
line("R-EXH-CU", "Customer exhausters", S_REV, "Billing other services", "INCOME", "STP", "workday", "sales:exh_cu", "KPI 4 (ii)", None, billing=True)
line("R-UNBLOCK", "Sewerage unblockage", S_REV, "Billing other services", "INCOME", "STP", "workday", "sales:unblock", "KPI z", None, billing=True)
S_OI = "OTHER INCOMES"
line("O-SURCH", "Surcharges (stolen meters)", S_OI, "Other incomes", "INCOME", "FIN", "workday", "sales:stolen", None, None, pdf="Surchages", billing=True)
line("O-RENT", "Rent recovered", S_OI, "Other incomes", "INCOME", "FIN", "month_end", None, None, 31)
line("O-LEASE", "Leasing & welding machine", S_OI, "Other incomes", "INCOME", "FIN", "month_end", None, None, 33, pdf="Leasing & Welding Machine")
line("O-INTEREST", "Interest income", S_OI, "Other incomes", "INCOME", "FIN", "month_end", None, None, None)
line("O-MATERIAL", "Materials and fittings", S_OI, "Other incomes", "INCOME", "SALES", "workday", "sales:materials", None, None, pdf="Material and Fiitings", billing=True)
line("O-ADJUST", "Billing adjustment", S_OI, "Other incomes", "INCOME", "FIN", "calendar", "adj:net", None, None, billing=True)
line("O-METERTEST", "Meter test charges", S_OI, "Other incomes", "INCOME", "SALES", "workday", "sales:meter_test", None, None, billing=True)
line("O-GRANTS", "Revenue grants (opex)", "GRANTS", "Grants", "INCOME", "FIN", "month_end", None, None, None, pdf="Revenue grants (opex)")

G_P, G_D, G_T, G_G, G_F, G_V = ("Personnel expenses", "Distribution department O&M", "Technical department O&M",
                                 "General expenses", "Finance costs", "Provisions")
for code, name, wip, pdf in [("E-SAL", "Salaries (basic)", 55, None), ("E-ALLOW", "Allowances", 56, None),
                             ("E-OT", "Overtime", 59, None), ("E-LEAVE", "Leave allowance", 57, None),
                             ("E-PENSION", "Pension", 60, None), ("E-NSSF", "NSSF", 65, None),
                             ("E-HOUSING", "Housing levy", 63, None), ("E-BONUS", "Bonus", None, None),
                             ("E-CASUAL", "Wages of temporary contracts/casuals", 69, None),
                             ("E-GRATUITY", "Gratuity", 62, None), ("E-INTERN", "Internship", 64, None)]:
    line(code, name, S_EXP, G_P, "EXPENSE", "HR", "month_end", None, None, wip, pdf)
for code, name, dept, wip, pdf in [("E-RM-DIST", "Repair & maintenance - distribution", "DIST", None, "Repair & Maintenance-Distribution"),
                                   ("E-MAT", "Material and fittings (purchases)", "PROC", None, "Material and Fittings"),
                                   ("E-FUELGEN", "Fuel generator", "DIST", 78, None)]:
    line(code, name, S_EXP, G_D, "EXPENSE", dept, "calendar", None, None, wip, pdf)
for code, name, dept, wip, pdf in [("E-ELEC-W", "Electricity - water", "PROD", 74, "Electricity-Water"),
                                   ("E-ELEC-S", "Electricity - sewer", "STP", 75, "Electricity-Sewer"),
                                   ("E-RM-PROD", "R&M water production sites", "PROD", None, "R&M Water Production sites"),
                                   ("E-RM-STP", "R&M sewer treatment plant", "STP", None, "R&M Sewer treatment plant"),
                                   ("E-SEWERLINES", "Distribution sewer lines", "STP", None, "Distribution Sewer Lines"),
                                   ("E-ONSITE", "Onsite sanitation", "STP", None, None),
                                   ("E-CHEM", "Chemicals", "PROD", 76, None),
                                   ("E-EFFLUENT", "Effluent fees & permit fees", "STP", 49, "Effluent Fees& Permit Fees"),
                                   ("E-ABSTRACT", "Abstraction fees", "PROD", 48, None)]:
    line(code, name, S_EXP, G_T, "EXPENSE", dept, "calendar", None, None, wip, pdf)
for code, name, dept, wip, pdf in [
        ("E-ELEC-OFF", "Electricity office", "HR", 90, None), ("E-RENT", "Rent", "HR", 91, None),
        ("E-RM-OFF", "Repair & maintenance office", "HR", None, "Repair & Maintenance office"),
        ("E-MCYCLE", "Motor cycle expenses", "HR", None, None), ("E-MV", "Motor vehicle expenses", "HR", None, None),
        ("E-EXH-OPS", "Exhauster operational expenses", "STP", 109, None),
        ("E-COMPUTER", "Computer expenses", "ICT", 83, None),
        ("E-WASREB", "WASREB operating licence/tariff review", "FIN", 100, "WASREB Operating License/tariff review"),
        ("E-TEL", "Telephone", "ICT", 80, None), ("E-STATIONERY", "Stationery and printing", "PROC", 81, None),
        ("E-INSURANCE", "Insurance", "FIN", 84, None), ("E-SECURITY", "Security", "HR", 85, None),
        ("E-SUBS", "Subscription", "FIN", 86, None), ("E-MEMBER", "Membership subscription", "FIN", 97, None),
        ("E-POSTAGE", "Postage and deliveries", "PROC", 82, None), ("E-SMS", "Billing SMS units", "ICT", None, None),
        ("E-TRAINING", "Training", "HR", 66, None), ("E-WELFARE", "Staff welfare", "HR", 68, None),
        ("E-TRAVEL", "Travel and accommodation", "HR", 67, "Travel and accomodation"),
        ("E-CONF", "Conferences and meeting", "HR", 92, None), ("E-MARKETING", "Marketing", "SALES", 101, "marketing"),
        ("E-ENTERTAIN", "Entertainment", "HR", 93, None), ("E-ADVERT", "Advertisement", "PROC", 94, None),
        ("E-REGLEVY", "Regulatory levy", "FIN", 46, None), ("E-LEGAL", "Legal fees and consultancy", "FIN", 95, None),
        ("E-AUDIT", "Audit fee", "FIN", 96, None), ("E-BOARD", "Board expenses", "FIN", 98, None),
        ("E-AGM", "Annual general meeting", "FIN", None, None), ("E-TARIFF", "Tariff review", "FIN", None, "Tarrif review"),
        ("E-PROJECT", "Project costs", "FIN", 103, None), ("E-CLSG", "CLSG grant expense", "FIN", None, None),
        ("E-RAPLANDS", "RAPLANDS project grant", "FIN", None, None),
        ("E-INTWATER", "NAIVAWASCO internal water usage", "FIN", 87, "NAIVAWASCO Internal Water Usage Expense"),
        ("E-CSR", "Corporate social responsibility", "FIN", 88, None),
        ("E-ENFORCE", "Enforcement fee & other expenses", "FIN", 106, "Enforcement fee & Other Expenses")]:
    line(code, name, S_EXP, G_G, "EXPENSE", dept, "calendar", None, None, wip, pdf)
line("E-INTEREST", "Interest on loan", S_EXP, G_F, "EXPENSE", "FIN", "month_end", None, None, None)
line("E-BANK", "Bank charges", S_EXP, G_F, "EXPENSE", "FIN", "calendar", None, None, 99, "Bank Charges")
line("E-PROV-VAT", "Provision for unrecoverable VAT", S_EXP, G_V, "EXPENSE", "FIN", "month_end", None, None, 108, cash=False)
line("E-PROV-BD", "Provision for bad debts", S_EXP, G_V, "EXPENSE", "FIN", "month_end", None, None, None, cash=False)
line("E-DEPREC", "Depreciation", S_EXP, G_V, "EXPENSE", "FIN", "month_end", None, None, 102, cash=False)

CAPEX = [("C-PIPES", "Pipes, fittings & structures", "PROD", 196), ("C-PUMPS", "Water pumps and motors", "PROD", 197),
         ("C-STP", "STP & DTF (desludging pump, aerators)", "STP", 198), ("C-METERS", "New meters", "DIST", 202),
         ("C-NRW", "NRW capex items", "DIST", 203), ("C-ICT", "Computers and ICT assets", "ICT", 208),
         ("C-FURNITURE", "Office furniture & fittings", "HR", None), ("C-MOTORBIKES", "Purchase of motorbikes", "HR", 218)]

MONTHS_2627 = [date(2026 + (m > 6 and 0 or 1) if False else (2026 if m >= 7 else 2027), m, 1)
               for m in [7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6]]


def round2(x):
    return None if x is None else round(float(x), 2)


def build_lines(mon):
    wip = openpyxl.load_workbook(f("WIP_DRAFT_BUDGET_2026-2027"), data_only=True)
    wb_ = wip["BUDGET"]
    fin = openpyxl.load_workbook(f("FINANCE_DASHBOARD_2627_OCT"), data_only=True)

    def fin_row(sheet):
        ws = fin[sheet]
        return [num(ws.cell(19, c).value) or 0.0 for c in range(5, 17)]

    lines, actuals, comments, notes = [], [], [], []
    for i, ln in enumerate(L):
        rep = mon.get(ln["pdf"]) or mon.get(ln["name"].lower())
        months, how = None, ""
        if ln["fin"]:
            months, how = fin_row(ln["fin"]), "Finance dashboard budget 2026/27"
        elif ln["code"] in ("R-RECON-W", "R-RECON-S"):
            k = fin_row("KPI k")                       # water + sewer reconnection, split as in the report
            sew = [30000.0] * 12
            months = [x - 30000.0 for x in k] if ln["code"] == "R-RECON-W" else sew
            how = "Finance dashboard KPI k split water/sewer as in the monitoring report"
        elif ln["code"] == "E-INTEREST":
            months, how = None, "loan schedule"
        else:
            w = [num(wb_.cell(ln["wip"], c).value) or 0.0 for c in range(13, 25)] if ln["wip"] else None
            if rep:
                oct_b, ytd = rep["budget"] or 0.0, rep["ytd_budget"] or 0.0
                if ytd < oct_b or (oct_b > 0 and ytd > 20 * oct_b):      # implausible accumulated figure in the report
                    notes.append(f"{ln['name']}: accumulated budget {ytd:,.0f} in the report looks wrong; used 4 x October")
                    ytd = 4 * oct_b
                rest = (ytd - oct_b) / 3.0
                if w and abs(w[3] - oct_b) <= 1:
                    tail, how = w[4:], "Monitoring report (Jul-Oct) + WIP draft (Nov-Jun)"
                else:
                    tail, how = [oct_b] * 8, "Monitoring report: Jul-Oct, October carried forward Nov-Jun"
                months = [rest, rest, rest, oct_b] + tail
            elif w:
                months, how = w, "WIP draft BUDGET"
            else:
                months, how = [0.0] * 12, "no source - enter manually"
        if ln["code"] == "E-INTEREST":
            months = None
        lines.append({**{k: ln[k] for k in ("code", "name", "section", "group", "type", "dept", "phasing", "auto", "cash", "billing")},
                      "sort": i + 1, "months": [round2(x) for x in months] if months else None, "source": how})
        # actuals Jul-Oct 2026 for lines without an automatic source
        if rep and not ln["auto"]:
            oct_a, ytd_a = rep["actual"] or 0.0, rep["ytd_actual"] or 0.0
            rest = (ytd_a - oct_a) / 3.0
            for mi, v in enumerate([rest, rest, rest, oct_a]):
                actuals.append({"code": ln["code"], "month": MONTHS_2627[mi].isoformat(), "amount": round2(v),
                                "note": "Monitoring report Oct 2026" if mi == 3 else "Jul-Sep: accumulated less October, split evenly (estimate)"})
        if rep and rep.get("comment"):
            comments.append({"code": ln["code"], "month": "2026-10-01", "comment": rep["comment"]})

    # loan schedule: interest (expense) and principal (financing)
    ls = wip["Loan Schedule "]
    loan = []
    for r in range(15, 48):
        d = ls.cell(r, 1).value
        if isinstance(d, datetime):
            flow, intr = num(ls.cell(r, 3).value), num(ls.cell(r, 6).value)
            loan.append({"month": date(d.year, d.month, 1).isoformat(), "interest": intr, "principal": round(flow - intr, 2)})
    lmap = {x["month"]: x for x in loan}
    for ln in lines:
        if ln["code"] == "E-INTEREST":
            rep = mon.get("interest on loan")
            ln["months"] = [round2(lmap.get(m.isoformat(), {}).get("interest", 0.0)) for m in MONTHS_2627]
            ln["source"] = "Co-operative Bank loan schedule"
            if rep:
                oct_a, ytd_a = rep["actual"] or 0.0, rep["ytd_actual"] or 0.0
                for mi, v in enumerate([(ytd_a - oct_a) / 3] * 3 + [oct_a]):
                    actuals.append({"code": "E-INTEREST", "month": MONTHS_2627[mi].isoformat(), "amount": round2(v),
                                    "note": "Monitoring report Oct 2026"})
    # capex
    for j, (code, name, dept, row) in enumerate(CAPEX):
        if row:
            annual = num(wb_.cell(row, 12).value) or 0.0
        else:
            annual = sum(num(wb_.cell(r, 12).value) or 0.0 for r in range(210, 218))
        lines.append({"code": code, "name": name, "section": "CAPITAL EXPENDITURE", "group": "Capex", "type": "CAPEX",
                      "dept": dept, "phasing": "month_end", "auto": None, "cash": True, "billing": False,
                      "sort": 500 + j, "months": [round(annual / 12, 2)] * 12, "source": "WIP draft capex (annual / 12)"})
    return lines, actuals, comments, loan, notes


# ---------------------------------------------------------------- dashboards -> KPI register
DASHES = [  # dept, FY26/27 file, FY25/26 file
    ("FIN", "FINANCE_DASHBOARD_2627_OCT", "FINANCE_DASHBOARD_2526_JUN"),
    ("PROD", "57efcfa1-PRODUCTION_DASHBOARD_2627_OCT", "PRODUCTION_DASHBOARD_JUN_2026"),
    ("DIST", "DISTRIBUTION_DASHBOARD_2627_OCT", "DISTRIBUTION_DASHBOARD_2526_JUN"),
    ("SALES", "SALES__CC_DASHBOARD_2026-27", None),
    ("PROPOOR", "PRO_POOR_DASHBOARD_OCTOBER_26", None),
]


def low_ranges(ws):
    lows = set()
    for rng, rules in ws.conditional_formatting._cf_rules.items():
        for r in rules:
            for fm in r.formula or []:
                if "<=" in fm and "AND" not in fm:
                    for part in str(rng.sqref).split():
                        if part.startswith("D"):
                            a = re.findall(r"\d+", part)
                            lo, hi = int(a[0]), int(a[-1])
                            lows.update(range(lo, hi + 1))
    return lows


def day_of(v):
    if isinstance(v, (int, float)) and 20000 < v < 80000:      # Excel date serial
        return float((datetime(1899, 12, 30) + __import__("datetime").timedelta(days=int(v))).day)
    if isinstance(v, datetime):
        return float(v.day)
    if isinstance(v, str):
        m = re.findall(r"(\d+)", v)
        return float(m[-1]) if m else None
    return None


def kpi_rows(wbf, wbv, dept):
    ws, vs = wbf.worksheets[0], wbv.worksheets[0]
    lows = low_ranges(ws)
    section, sub = None, None
    seen, out = set(), []
    for r in range(3, ws.max_row + 1):
        a, b, c = vs.cell(r, 1).value, vs.cell(r, 2).value, vs.cell(r, 3).value
        g = ws.cell(r, 7).value
        sheet = None
        if isinstance(g, str):
            m = re.search(r"INDEX\('?([^'!]+)'?!", g)
            sheet = m.group(1) if m else None
        if not sheet:
            label = a if isinstance(a, str) and (b is None or a.isupper()) else (b if isinstance(b, str) else None)
            if label and len(label) > 3 and not label.startswith("Prepared") and "Production&" not in label:
                if dept == "PROPOOR" and r > 25 and not a:
                    sub = label
                else:
                    section = label.strip().rstrip(":")
            continue
        if sheet in seen or sheet not in wbv.sheetnames:
            continue
        seen.add(sheet)
        k = wbv[sheet]
        months = [k.cell(18, cc).value for cc in range(5, 17)]
        tgt = [k.cell(19, cc).value for cc in range(5, 17)]
        act = [k.cell(20, cc).value for cc in range(5, 17)]
        prev = [k.cell(21, cc).value for cc in range(5, 17)]
        cumt = [k.cell(26, cc).value for cc in range(5, 17)]
        unit = str(c or k.cell(2, 3).value or "").strip()
        is_date = unit.upper() == "DATE" or any(isinstance(x, datetime) for x in act[:4] + tgt[:4] if x) and "DATE" in unit.upper()
        if unit.upper() == "DATE" or any(isinstance(x, str) and re.search(r"\d+(st|nd|rd|th)", x) for x in tgt):
            is_date = True
        conv = day_of if is_date else num
        tgt_n, act_n, prev_n = [conv(x) for x in tgt], [conv(x) for x in act], [conv(x) for x in prev]
        # aggregation from the cumulative budget row: compare the running total with the months
        agg = "SUM"
        tn = [x or 0.0 for x in tgt_n]
        cn = [num(x) for x in cumt]
        if is_date or unit.strip() == "%" or "/" in unit:
            agg = "AVG"
        else:
            for i in range(1, 12):
                if cn[i] is None or not any(tn[: i + 1]):
                    continue
                s_ = sum(tn[: i + 1])
                if abs(cn[i] - s_) <= 0.01 * max(abs(s_), 1):
                    agg = "SUM"
                elif abs(cn[i] - tn[i]) <= 0.01 * max(abs(tn[i]), 1):
                    agg = "LAST"
                else:
                    agg = "AVG"
                break
        flow_unit = unit.strip().lower() in ("ksh", "ksh.", "kes", "m3", "kwh")
        if agg == "AVG" and flow_unit and not re.search(r"efficien|%|rate|average|avg", str(b), re.I):
            agg = "SUM"
        if re.search(r"efficien|%|resolution", str(b), re.I) and not is_date:
            agg = "AVG"
        name = str(b).strip()
        if sub and dept == "PROPOOR":
            name = f"{sub.title()} - {name}"
        pol = "L" if (r in lows or is_date) else "H"
        out.append({"sheet": sheet, "row": r, "ref": str(a).strip() if a is not None else "", "name": name,
                    "unit": "Day of month" if is_date else unit, "section": section, "polarity": pol, "agg": agg,
                    "target": tgt_n, "actual": act_n, "prev": prev_n, "is_date": is_date})
    return out


def build_kpis():
    kpis = []
    for dept, cur, prev in DASHES:
        p = f(cur)
        wbf, wbv = openpyxl.load_workbook(p), openpyxl.load_workbook(p, data_only=True)
        rows = kpi_rows(wbf, wbv, dept)
        n_with = [sum(1 for x in rows if x["actual"][i] not in (None, 0, 0.0)) for i in range(12)]
        try:
            set_month = int(wbv["General"]["B3"].value) - 1
        except Exception:  # noqa: BLE001
            set_month = -1
        last = max([set_month] + [i for i in range(12) if n_with[i] >= 0.3 * len(rows)])
        for x in rows:
            x["actual"] = [v if i <= last else None for i, v in enumerate(x["actual"])]
        print(dept, "actuals up to month", last + 1)
        prevmap = {}
        if prev:
            pp = f(prev)
            pf, pv = openpyxl.load_workbook(pp), openpyxl.load_workbook(pp, data_only=True)
            for x in kpi_rows(pf, pv, dept):
                prevmap[(x["sheet"], x["name"].lower())] = x
        for i, x in enumerate(rows):
            px = prevmap.get((x["sheet"], x["name"].lower()))
            kpis.append({"code": f"{dept}.{x['sheet'].replace('KPI ', '').replace(' ', '')}", "dept": dept,
                         "ref": x["ref"], "name": x["name"], "unit": x["unit"], "section": x["section"],
                         "polarity": x["polarity"], "agg": x["agg"], "sort": i + 1, "sheet": x["sheet"],
                         "fy2627": {"target": x["target"], "actual": x["actual"]},
                         "fy2526": {"target": px["target"] if px else None, "actual": x["prev"]}})
        print(dept, len(rows), "KPIs")
    return kpis


# ---------------------------------------------------------------- opening balance sheet
def build_bs():
    ws = openpyxl.load_workbook(f("WIP_DRAFT_BUDGET_2026-2027"), data_only=True)["PROJECTION"]
    items = []
    group = None
    for r in range(236, 332):
        b, d = ws.cell(r, 2).value, num(ws.cell(r, 4).value)
        if not b:
            continue
        b = str(b).strip()
        if b.lower().startswith(("total", "assets", "equity and liabilities")):
            continue
        if d is None:
            group = b
            continue
        items.append({"group": group, "name": b, "amount": d})
    return items


def main():
    mon = parse_monitoring()
    lines, actuals, comments, loan, notes = build_lines(mon)
    seed = {"built": datetime.now().isoformat(timespec="seconds"), "fy": 2026,
            "lines": lines, "line_actuals": actuals, "comments": comments, "loan": loan, "notes": notes,
            "kpis": build_kpis(), "opening_bs": {"as_at": "2026-03-31", "items": build_bs()},
            "receivables": {"opening": 208165473.0, "opening_billing": 27315652.0,
                            "as_at": "2026-06-30", "source": "Finance dashboard: receivables and total billed, June 2026"}}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(seed, indent=1, default=str))
    print("lines", len(lines), "actuals", len(actuals), "kpis", len(seed["kpis"]), "bs", len(seed["opening_bs"]["items"]))
    for n in notes:
        print("note:", n)


if __name__ == "__main__":
    main()
