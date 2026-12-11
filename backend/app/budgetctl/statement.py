"""The statement of comparison of budget and actual amounts (IPSAS 24, in the PSASB template's columns):

  (a) original budget  (b) adjustments  (c) final budget = a + b  (d) actual on a comparable basis  (e) performance difference
  = c − d  (f) % of the final budget used = d / c

Receipts by group, payments by group (expenses, then capital), totals and the surplus / deficit. Revised budgets keep the original
beside them, so (b) shows every revision. Commitments and what is left are given beside the statement (not part of the template).
The year to date can be shown instead of the whole year (budget phased to the month).
"""
from __future__ import annotations

import io
from datetime import date

from ..perf import periods
from . import core as C


def build(fy: int, to_month: date | None = None) -> dict:
    final = C.budget_lines(fy)
    orig = C.original_lines(fy)
    if not final:
        return {"fy": fy, "label": periods.fy_label(fy), "sections": [], "note": "No approved budget for this year"}
    k = periods.month_index(to_month) + 1 if to_month and periods.fy_of(to_month) == fy else 12
    act = C.actual_months(fy, final)
    com = C.committed(fy, list(final))
    sections = []
    for title, types in (("Receipts", ("INCOME",)), ("Payments", ("EXPENSE",)), ("Capital expenditure", ("CAPEX",))):
        groups: dict[str, list] = {}
        for code, ln in sorted(final.items(), key=lambda kv: (kv[1]["sort"], kv[0])):
            if ln["line_type"] not in types:
                continue
            a = sum((orig.get(code) or {"months": [0] * 12})["months"][:k])
            c = sum(ln["months"][:k])
            d = sum(act[code][:k])
            row = {"code": code, "name": ln["name"], "original": round(a, 2), "adjustments": round(c - a, 2), "final": round(c, 2), "actual": round(d, 2),
                   "difference": round(c - d, 2), "pct": round(d / c * 100, 1) if c else None,
                   "committed": float(com.get(code, 0)) if types != ("INCOME",) else None}
            row["available"] = round(c - d - (row["committed"] or 0), 2) if types != ("INCOME",) else None
            groups.setdefault(ln["grp"], []).append(row)
        gs = []
        for g, rows in groups.items():
            tot = {f: round(sum(r[f] or 0 for r in rows), 2) for f in ("original", "adjustments", "final", "actual", "difference", "committed", "available")}
            tot["pct"] = round(tot["actual"] / tot["final"] * 100, 1) if tot["final"] else None
            gs.append({"group": g, "rows": rows, "total": tot})
        tot = {f: round(sum(x["total"][f] for x in gs), 2) for f in ("original", "adjustments", "final", "actual", "difference", "committed", "available")}
        tot["pct"] = round(tot["actual"] / tot["final"] * 100, 1) if tot["final"] else None
        sections.append({"title": title, "groups": gs, "total": tot})
    rec, pay, cap = (s["total"] for s in sections)
    surplus = {f: round(rec[f] - pay[f] - cap[f], 2) for f in ("original", "final", "actual")}
    return {"fy": fy, "label": periods.fy_label(fy), "months": k, "to": periods.months(fy)[k - 1], "sections": sections, "surplus": surplus,
            "revised": bool(set(final) and any(abs(r["adjustments"]) > 0.004 for s in sections for g in s["groups"] for r in g["rows"]))}


def xlsx(fy: int, to_month: date | None = None, entity: str = "") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    st = build(fy, to_month)
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget vs actual"
    bold = Font(bold=True)
    head = PatternFill("solid", fgColor="E8EEF4")
    thin = Border(top=Side(style="thin"))
    ws.append([entity or "Statement of comparison of budget and actual amounts"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Statement of comparison of budget and actual amounts for the {'year' if st.get('months', 12) == 12 else 'period'} ended "
               f"{(st.get('to') and periods.month_end(st['to'])) or ''} (FY {st['label']})"])
    ws.append([])
    cols = ["", "Original budget (a)", "Adjustments (b)", "Final budget (c = a + b)", "Actual on comparable basis (d)",
            "Performance difference (e = c − d)", "% of utilisation (f = d / c)", "Committed", "Available"]
    ws.append(cols)
    for c in ws[4]:
        c.font = bold
        c.fill = head
        c.alignment = Alignment(wrap_text=True, vertical="top")
    money = "#,##0.00;[Red](#,##0.00)"

    def put(label, r, b=False, indent=0):
        ws.append([("   " * indent) + label, r["original"], r["adjustments"], r["final"], r["actual"], r["difference"],
                   (r["pct"] / 100) if r.get("pct") is not None else None, r.get("committed"), r.get("available")])
        row = ws.max_row
        for i in range(2, 7):
            ws.cell(row, i).number_format = money
        ws.cell(row, 7).number_format = "0.0%"
        for i in (8, 9):
            ws.cell(row, i).number_format = money
        if b:
            for c in ws[row]:
                c.font = bold
                c.border = thin
    for s in st["sections"]:
        ws.append([s["title"]])
        ws.cell(ws.max_row, 1).font = bold
        for g in s["groups"]:
            for r in g["rows"]:
                put(f"{r['name']} ({r['code']})", r, indent=1)
            put(f"Total {g['group'].lower()}", g["total"], True, indent=1)
        put(f"Total {s['title'].lower()}", s["total"], True)
        ws.append([])
    if st["sections"]:
        sp = st["surplus"]
        ws.append(["Surplus / (deficit)", sp["original"], None, sp["final"], sp["actual"]])
        for i in range(2, 6):
            ws.cell(ws.max_row, i).number_format = money
        for c in ws[ws.max_row]:
            c.font = bold
    ws.column_dimensions["A"].width = 46
    for col in "BCDEFGHI":
        ws.column_dimensions[col].width = 18
    ws.row_dimensions[4].height = 46
    ws.freeze_panes = "B5"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
