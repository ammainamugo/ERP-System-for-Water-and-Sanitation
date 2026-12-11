"""Excel templates for figures entered by hand, and their imports.

Every template has an Instructions sheet. Imports check each value (known code, number, month in
the financial year, month not locked) and report the rows they could not take.
"""
import io
from datetime import date, datetime

import openpyxl
import xlsxwriter
from fastapi import HTTPException

from .. import db
from . import budget, kpi, periods


def _book():
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    f = wb.add_format
    fm = {"head": f({"bold": True, "bg_color": "#1F3864", "font_color": "white", "border": 1, "text_wrap": True}),
          "lock": f({"bg_color": "#EDEDED", "font_color": "#7F7F7F", "border": 1}),
          "lock_num": f({"bg_color": "#EDEDED", "font_color": "#7F7F7F", "border": 1, "num_format": "#,##0.00"}),
          "in": f({"bg_color": "#FFF2CC", "border": 1, "num_format": "#,##0.00"}),
          "txt": f({"border": 1}), "title": f({"bold": True, "font_size": 13, "font_color": "#1F3864"}),
          "note": f({"italic": True, "font_color": "#595959", "text_wrap": True}),
          "date": f({"num_format": "yyyy-mm-dd", "bg_color": "#FFF2CC", "border": 1})}
    return buf, wb, fm


def _instructions(wb, fm, lines):
    ws = wb.add_worksheet("Instructions")
    ws.set_column(0, 0, 110)
    ws.write(0, 0, "How to fill in this template", fm["title"])
    for i, t in enumerate(lines):
        ws.write(2 + i, 0, t, fm["note"])


def _num(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("%", "").strip()
    return float(s) / (100 if str(v).strip().endswith("%") else 1)


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and 20000 < v < 80000:
        return (datetime(1899, 12, 30) + __import__("datetime").timedelta(days=int(v))).date()
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unreadable date {v!r}")


def _month_cols(ws_row):
    """Map header cells like 'Jul 2026' / 'Jul' / datetime to month index."""
    out = {}
    for c, h in enumerate(ws_row):
        if h is None:
            continue
        if isinstance(h, (datetime, date)):
            out[c] = periods.month_index(h)
            continue
        s = str(h).strip()[:3].title()
        if s in periods.MONTH_LABELS:
            out[c] = periods.MONTH_LABELS.index(s)
    return out


# ------------------------------------------------------------------ shared: About sheet, daily grid
def _about(wb, fm, info: dict):
    """A small sheet the import reads back: what the template is for (department, year, month)."""
    ws = wb.add_worksheet("About")
    ws.set_column(0, 0, 18)
    ws.set_column(1, 1, 40)
    for r, (k, v) in enumerate(info.items()):
        ws.write(r, 0, k, fm["head"])
        ws.write(r, 1, "" if v is None else str(v), fm["txt"])


def _read_about(wb) -> dict:
    if "About" not in wb.sheetnames:
        return {}
    out = {}
    for row in wb["About"].iter_rows(values_only=True):
        if row and row[0]:
            out[str(row[0]).strip()] = row[1] if len(row) > 1 else None
    return out


def _about_month(wb, fy: int):
    """The month a single-month template was made for (None for a whole-year template)."""
    v = _read_about(wb).get("Month")
    if not v or str(v).strip().lower().startswith("whole"):
        return None
    try:
        m = periods.parse_month(str(v)[:10])
    except Exception:
        return None
    return m if periods.fy_of(m) == fy else None


def _grid_dates(header) -> dict:
    """Column -> date for a 'Daily grid' header row (dates or text like 2026-11-03)."""
    out = {}
    for c, h in enumerate(header):
        if h is None or c < 2:
            continue
        try:
            out[c] = _date(h)
        except (ValueError, TypeError):
            continue
    return out


def _write_daily_grid(wb, fm, month: date, items: list, existing: dict, unit_of=lambda x: ""):
    """Rows = indicators / lines, columns = every day of the month (like the dashboards' Actual tab)."""
    ws = wb.add_worksheet("Daily grid")
    days = periods.days_in(month)
    heads = ["Code", "Name", "Site / group"]
    for c, h in enumerate(heads):
        ws.write(0, c, h, fm["head"])
    dfmt = wb.add_format({"bold": True, "bg_color": "#1F3864", "font_color": "white", "border": 1,
                          "num_format": "dd mmm", "align": "center"})
    for j, d in enumerate(days):
        ws.write_datetime(0, 3 + j, datetime(d.year, d.month, d.day), dfmt)
    ws.set_column(0, 0, 14)
    ws.set_column(1, 1, 40)
    ws.set_column(2, 2, 26)
    ws.set_column(3, 3 + len(days), 10)
    ws.freeze_panes(1, 3)
    for r, it in enumerate(items, start=1):
        ws.write(r, 0, it["code"], fm["txt"])
        ws.write(r, 1, it["name"], fm["txt"])
        ws.write(r, 2, it.get("section") or it.get("grp") or "", fm["txt"])
        vals = existing.get(it["code"], {})
        for j, d in enumerate(days):
            v = vals.get(d)
            ws.write(r, 3 + j, v, fm["in"]) if v is not None else ws.write_blank(r, 3 + j, None, fm["in"])
    return ws


# ------------------------------------------------------------------ KPI actuals
def kpi_actuals_template(dept: str, fy: int, month: date | None = None, scope: str = "manual", site: str | None = None):
    """Excel template for a department's actuals: the whole year (one column per month) or one month
    (that month's column plus a day-by-day grid). scope='manual' lists only the indicators that are
    typed in by hand; 'all' also lists the system-worked ones (grey) so a figure can be overridden."""
    e = kpi.engine(fy)
    # only the indicators that are typed in: the system works out the rest (billing data, budget, formulas)
    ds = [d for d in kpi.defs(None if dept == "ALL" else dept) if not kpi.is_locked(d)]
    if site:
        ds = [d for d in ds if (d["section"] or "") == site]
    ms = periods.months(fy)
    idx = [periods.month_index(month)] if month else list(range(12))
    buf, wb, fm = _book()
    what = f"{month:%B %Y}" if month else f"financial year {periods.fy_label(fy)}"
    _instructions(wb, fm, [
        f"Department: {'all departments' if dept == 'ALL' else dept}. Actuals for {what}.",
        "Sheet 'Monthly': type each month's figure in the yellow cells. Only indicators that are typed in are listed; "
        "the system works out the others (billing data, budget lines, formulas) and they cannot be entered.",
        "Percentages can be typed as 0.95 or 95%. Dates (e.g. billing closing date) are entered as the day of the month (e.g. 14).",
        ("Sheet 'Daily grid': one row per indicator and one column per day of the month - type the day's figure under its date. "
         "Daily figures add up to the month (sum, average or last value, as set for the indicator) unless a monthly figure is also given."
         if month else
         "Sheet 'Daily': one row per day and indicator (Date, Code, Value). Daily figures add up to the month "
         "(sum, average or last value, as set for the indicator) unless a monthly figure is also given."),
        "Leave a cell empty to keep what is in the system. To remove a figure, type DELETE.",
        (f"This template is for {month:%B %Y}: figures for other months in it are ignored on import." if month else
         "Upload the file under Budget & performance > a department's dashboard > Actuals, or Data entry > Import."),
    ])
    _about(wb, fm, {"Template": "KPI actuals", "Department": dept, "Financial year": fy,
                    "Month": month.isoformat() if month else "whole year", "Site": site or "all"})
    ws = wb.add_worksheet("Monthly")
    heads = ["Code", "Indicator", "Site / section", "Unit", "How it adds up", "Department"] + [f"{ms[i]:%b %Y}" for i in idx]
    for c, h in enumerate(heads):
        ws.write(0, c, h, fm["head"])
    ws.set_column(0, 0, 14)
    ws.set_column(1, 1, 50)
    ws.set_column(2, 5, 12)
    ws.set_column(6, 6 + len(idx), 13)
    ws.freeze_panes(1, 2)
    man = e.man_m
    for r, d in enumerate(ds, start=1):
        ws.write_row(r, 0, [d["code"], d["name"], d["section"] or "", d["unit"] or "", d["agg"], d["dept"]], fm["txt"])
        vals = man.get(d["code"], {})
        for j, i in enumerate(idx):
            v = vals.get(i)
            ws.write(r, 6 + j, v, fm["in"]) if v is not None else ws.write_blank(r, 6 + j, None, fm["in"])
    if month:
        i = periods.month_index(month)
        existing = {d["code"]: e.man_d.get(d["code"], {}).get(i, {}) for d in ds}
        _write_daily_grid(wb, fm, month, ds, existing)
    else:
        wd = wb.add_worksheet("Daily")
        for c, h in enumerate(["Date", "Code", "Value", "Note"]):
            wd.write(0, c, h, fm["head"])
        wd.set_column(0, 0, 12)
        wd.set_column(1, 1, 14)
        wd.set_column(2, 2, 14)
        wd.set_column(3, 3, 40)
        codes = [d["code"] for d in ds]
        wk = wb.add_worksheet("Codes")
        for i, d in enumerate(ds):
            wk.write(i, 0, d["code"])
            wk.write(i, 1, d["name"])
        wd.data_validation(1, 1, 2000, 1, {"validate": "list", "source": f"=Codes!$A$1:$A${max(len(codes), 1)}"})
        r = 1
        for d in ds:
            for i, days in e.man_d.get(d["code"], {}).items():
                for day, v in sorted(days.items()):
                    wd.write_datetime(r, 0, datetime(day.year, day.month, day.day), fm["date"])
                    wd.write(r, 1, d["code"])
                    wd.write(r, 2, v)
                    r += 1
    wb.close()
    return buf.getvalue()


def _daily_rows(wb):
    """(sheet row number, date, code, value, note) from a 'Daily' list sheet and / or a 'Daily grid' sheet."""
    out = []
    if "Daily" in wb.sheetnames:
        for rn, row in enumerate(wb["Daily"].iter_rows(min_row=2, values_only=True), start=2):
            if not row or not any(row[:3]):
                continue
            out.append((f"Daily row {rn}", row[0], row[1], row[2] if len(row) > 2 else None,
                        row[3] if len(row) > 3 else None))
    if "Daily grid" in wb.sheetnames:
        rows = list(wb["Daily grid"].iter_rows(values_only=True))
        if rows:
            cols = _grid_dates(rows[0])
            for rn, row in enumerate(rows[1:], start=2):
                code = row[0] if row else None
                if not code:
                    continue
                for c, d in cols.items():
                    v = row[c] if c < len(row) else None
                    if v is None or (isinstance(v, str) and not v.strip()):
                        continue
                    out.append((f"Daily grid row {rn} {d:%d %b}", d, code, v, None))
    return out


def import_kpi_actuals(content: bytes, fy: int, by: str | None, dept: str | None = None, month: date | None = None):
    """month (or the month a single-month template was made for) limits the import to that month:
    figures for other months are left out and counted."""
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    known = {d["code"]: d for d in kpi.defs(active_only=False)}
    ms = periods.months(fy)
    month = month or _about_month(wb, fy)
    only = periods.month_index(month) if month else None
    if dept == "ALL":
        dept = None
    saved, deleted, ignored, locked, errors = 0, 0, 0, 0, []
    e0 = kpi.engine(fy)                     # figures before the import, to skip unchanged values
    if "Monthly" in wb.sheetnames:
        ws = wb["Monthly"]
        rows = list(ws.iter_rows(values_only=True))
        cols = _month_cols(rows[0]) if rows else {}
        for rn, row in enumerate(rows[1:], start=2):
            code = str(row[0]).strip() if row and row[0] else None
            if not code:
                continue
            if code not in known:
                errors.append(f"Monthly row {rn}: unknown code {code}")
                continue
            if dept and known[code]["dept"] != dept:
                errors.append(f"Monthly row {rn}: {code} belongs to {known[code]['dept']}, not {dept}")
                continue
            if kpi.is_locked(known[code]):
                locked += 1                       # worked out by the system: never typed in
                continue
            for c, i in cols.items():
                v = row[c] if c < len(row) else None
                if v is None or (isinstance(v, str) and not v.strip()):
                    continue
                if only is not None and i != only:
                    ignored += 1
                    continue
                if isinstance(v, str) and v.strip().upper() == "DELETE":
                    kpi.save_actual(code, ms[i], None, "M", None, by)
                    deleted += 1
                    continue
                try:
                    val = _num(v)
                except ValueError:
                    errors.append(f"Monthly row {rn} {periods.MONTH_LABELS[i]}: {v!r} is not a number")
                    continue
                prev = e0.man_m.get(code, {}).get(i)
                if prev is not None and val is not None and abs(prev - val) < 1e-9:
                    continue                      # unchanged entered figure
                kpi.save_actual(code, ms[i], val, "M", "import", by, "IMPORT")
                saved += 1
    for where, d0, c0, v, note in _daily_rows(wb):
        try:
            day = _date(d0)
        except ValueError as ex:
            errors.append(f"{where}: {ex}")
            continue
        code = str(c0 or "").strip()
        if code not in known:
            errors.append(f"{where}: unknown code {code!r}")
            continue
        if dept and known[code]["dept"] != dept:
            errors.append(f"{where}: {code} belongs to {known[code]['dept']}, not {dept}")
            continue
        if periods.fy_of(day) != fy:
            errors.append(f"{where}: {day} is outside FY {periods.fy_label(fy)}")
            continue
        if kpi.is_locked(known[code]):
            locked += 1
            continue
        if only is not None and periods.month_index(day) != only:
            ignored += 1
            continue
        if isinstance(v, str) and v.strip().upper() == "DELETE":
            kpi.save_actual(code, day, None, "D", None, by)
            deleted += 1
            continue
        try:
            val = _num(v)
        except ValueError:
            errors.append(f"{where}: {v!r} is not a number")
            continue
        prev = e0.man_d.get(code, {}).get(periods.month_index(day), {}).get(day)
        if prev is not None and val is not None and abs(prev - val) < 1e-9:
            continue
        kpi.save_actual(code, day, val, "D", note or "import", by, "IMPORT")
        saved += 1
    kpi.bump()
    if ignored:
        errors.insert(0, f"{ignored} figure(s) for months other than {month:%B %Y} were left out")
    return {"saved": saved, "deleted": deleted, "ignored": ignored, "locked": locked,
            "month": month.isoformat() if month else None,
            "errors": errors[:200], "error_count": len(errors) - (1 if ignored else 0)}


# ------------------------------------------------------------------ KPI targets
def kpi_targets_template(dept: str, fy: int, vid: int):
    e = kpi.engine(fy, vid)
    v = budget.version(vid)
    lock = budget.locked_before(v)
    buf, wb, fm = _book()
    _instructions(wb, fm, [
        f"KPI targets for {dept}, {v['name']} ({v['status'].lower()}).",
        "Only targets that are typed in are listed; targets worked out from the budget lines, the collection model "
        "or a formula are left out. Grey cells are months before the revision's effective month.",
        "Targets can only be imported into a draft (a new budget or a mid-year revision).",
    ])
    ws = wb.add_worksheet("Monthly")
    ms = periods.months(fy)
    heads = ["Code", "Indicator", "Unit", "Lower is better?", "Target source"] + [f"{m:%b %Y}" for m in ms]
    for c, h in enumerate(heads):
        ws.write(0, c, h, fm["head"])
    ws.set_column(1, 1, 50)
    ws.set_column(5, 16, 13)
    for r, d in enumerate([x for x in kpi.defs(dept) if not x["target_source"]], start=1):
        derived = False
        ws.write_row(r, 0, [d["code"], d["name"], d["unit"] or "", "yes" if d["polarity"] == "L" else "",
                            d["target_source"] or "entered"], fm["lock"] if derived else fm["txt"])
        t = e.target(d["code"])
        for i in range(12):
            f_ = fm["lock_num"] if (derived or i < lock) else fm["in"]
            ws.write(r, 5 + i, t[i], f_) if t[i] is not None else ws.write_blank(r, 5 + i, None, f_)
    wb.close()
    return buf.getvalue()


def import_kpi_targets(content: bytes, vid: int):
    v = budget.version(vid)
    if v["status"] != "DRAFT":
        raise HTTPException(400, "Targets can only be imported into a draft budget or revision.")
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    ws = wb["Monthly"] if "Monthly" in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    cols = _month_cols(rows[0])
    known = {d["code"]: d for d in kpi.defs(active_only=False)}
    lock = budget.locked_before(v)
    ms = periods.months(v["fy"])
    saved, errors = 0, []
    for rn, row in enumerate(rows[1:], start=2):
        code = str(row[0]).strip() if row and row[0] else None
        if not code:
            continue
        if code not in known:
            errors.append(f"Row {rn}: unknown code {code}")
            continue
        if known[code]["target_source"]:
            continue
        for c, i in cols.items():
            val = row[c] if c < len(row) else None
            if val is None or (isinstance(val, str) and not val.strip()) or i < lock:
                continue
            try:
                kpi.save_target(code, ms[i], _num(val), vid)
                saved += 1
            except (ValueError, HTTPException) as ex:
                errors.append(f"Row {rn} {periods.MONTH_LABELS[i]}: {getattr(ex, 'detail', ex)}")
    return {"saved": saved, "errors": errors[:200], "error_count": len(errors)}


# ------------------------------------------------------------------ budget lines
def budget_template(vid: int):
    v = budget.version(vid)
    lock = budget.locked_before(v)
    buf, wb, fm = _book()
    _instructions(wb, fm, [
        f"{v['name']} ({v['status'].lower()}). One row per budget line, amounts per month July - June.",
        "Change the yellow cells; grey months are before a revision's effective month and cannot change.",
        "New lines: add a row with a new code (e.g. E-NEWLINE), its name, section (OPERATING REVENUE / OTHER INCOMES / "
        "EXPENSES / CAPITAL EXPENDITURE), group, type (INCOME / EXPENSE / CAPEX) and department.",
        "Phasing (how the month is spread over its days): calendar, workday, month_end, billing or collection.",
        "Give the reason for the changes in cell B1 of the Lines sheet - it is kept in the change log.",
        "Imports are only accepted into a draft (a new budget or a mid-year revision).",
    ])
    ws = wb.add_worksheet("Lines")
    ws.write(0, 0, "Reason:", fm["head"])
    ws.write(0, 1, "", fm["in"])
    ms = periods.months(v["fy"])
    heads = ["Code", "Line", "Section", "Group", "Type", "Department", "Phasing"] + [f"{m:%b %Y}" for m in ms] + ["Total"]
    for c, h in enumerate(heads):
        ws.write(2, c, h, fm["head"])
    ws.set_column(0, 0, 13)
    ws.set_column(1, 1, 40)
    ws.set_column(2, 6, 16)
    ws.set_column(7, 19, 13)
    ws.freeze_panes(3, 2)
    for r, ln in enumerate(budget.lines(vid), start=3):
        ws.write_row(r, 0, [ln["code"], ln["name"], ln["section"], ln["grp"], ln["line_type"], ln["dept"] or "", ln["phasing"]], fm["txt"])
        for i in range(12):
            ws.write(r, 7 + i, ln["months"][i], fm["lock_num"] if i < lock else fm["in"])
        ws.write_formula(r, 19, f"=SUM(H{r + 1}:S{r + 1})", fm["lock_num"])
    wb.close()
    return buf.getvalue()


def import_budget(content: bytes, vid: int, by: str | None):
    v = budget.version(vid)
    if v["status"] != "DRAFT":
        raise HTTPException(400, "Budget lines can only be imported into a draft budget or revision.")
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    ws = wb["Lines"] if "Lines" in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    reason = (rows[0][1] if rows and len(rows[0]) > 1 else None) or "imported from Excel"
    hdr = next((i for i, r in enumerate(rows) if r and str(r[0] or "").strip().lower() == "code"), None)
    if hdr is None:
        raise HTTPException(400, "Could not find the header row (Code, Line, ...).")
    cols = _month_cols(rows[hdr])
    have = {ln["code"]: ln for ln in budget.lines(vid)}
    changed, added, errors = 0, 0, []
    for rn, row in enumerate(rows[hdr + 1:], start=hdr + 2):
        code = str(row[0] or "").strip().upper()
        if not code:
            continue
        try:
            months = [_num(row[c]) or 0.0 if c < len(row) else 0.0 for c in sorted(cols, key=lambda k: cols[k])]
        except ValueError as ex:
            errors.append(f"Row {rn}: {ex}")
            continue
        if len(months) != 12:
            errors.append(f"Row {rn}: expected 12 months")
            continue
        try:
            if code in have:
                ln = have[code]
                ch = {str(i): months[i] for i in range(12) if abs(months[i] - ln["months"][i]) > 1e-6}
                fields = {"name": row[1], "dept": row[5] or None, "phasing": row[6] or ln["phasing"]}
                if ch or any(fields[k] and fields[k] != ln[k] for k in ("name", "dept", "phasing")):
                    budget.update_line(ln["id"], ch, reason, by, fields)
                    changed += 1
            else:
                budget.add_line(vid, {"code": code, "name": row[1], "section": row[2], "grp": row[3], "line_type": row[4],
                                      "dept": row[5], "phasing": row[6], "months": months, "reason": reason}, by)
                added += 1
        except HTTPException as ex:
            errors.append(f"Row {rn} ({code}): {ex.detail}")
    kpi.bump()
    return {"changed": changed, "added": added, "errors": errors, "error_count": len(errors)}


# ------------------------------------------------------------------ line actuals (ERP)
def line_actuals_template(fy: int, month: date | None = None, scope: str = "all", grp: str | None = None):
    """Budget-line actuals (e.g. expenditure from the ERP): the whole year or one month (with a
    day-by-day grid). scope='manual' leaves out lines that come from the billing data."""
    v = budget.current(fy)
    ls = [ln for ln in budget.lines(v["id"]) if not ln["auto_source"]]     # billing-data lines are not typed in
    if grp:
        ls = [ln for ln in ls if grp in (ln["grp"], ln["section"], ln.get("dept"))]
    acts = budget.line_actuals(fy, {ln["code"]: ln for ln in ls})
    ms = periods.months(fy)
    idx = [periods.month_index(month)] if month else list(range(12))
    buf, wb, fm = _book()
    what = f"{month:%B %Y}" if month else f"FY {periods.fy_label(fy)}"
    _instructions(wb, fm, [
        f"Actuals by budget line, {what} (e.g. expenditure from the Dynamics ERP trial balance).",
        "Sheet 'Monthly': one figure per line and month. Lines that come from the billing data (revenue) are left out.",
        ("Sheet 'Daily grid': one row per line and one column per day - for lines followed day by day (e.g. fuel, overtime). "
         "Daily figures add up to the month unless a monthly figure is also given." if month else
         "Sheet 'Daily': Date, Code, Amount, Note - for lines followed day by day (e.g. fuel, overtime)."),
        "Type DELETE in a cell to remove an entered figure.",
        (f"This template is for {month:%B %Y}: figures for other months in it are ignored on import." if month else
         "Upload the file under Budget & performance > Budget > Actuals, or Data entry > Import."),
    ])
    _about(wb, fm, {"Template": "Budget line actuals", "Financial year": fy,
                    "Month": month.isoformat() if month else "whole year", "Group": grp or "all"})
    ws = wb.add_worksheet("Monthly")
    heads = ["Code", "Line", "Group", "Department"] + [f"{ms[i]:%b %Y}" for i in idx]
    for c, h in enumerate(heads):
        ws.write(0, c, h, fm["head"])
    ws.set_column(0, 0, 13)
    ws.set_column(1, 1, 40)
    ws.set_column(2, 3, 18)
    ws.set_column(4, 4 + len(idx), 13)
    ws.freeze_panes(1, 2)
    for r, ln in enumerate(ls, start=1):
        ws.write_row(r, 0, [ln["code"], ln["name"], ln["grp"], ln.get("dept") or ""], fm["txt"])
        for j, i in enumerate(idx):
            val = acts[ln["code"]][i]
            ws.write(r, 4 + j, val, fm["in"]) if val is not None else ws.write_blank(r, 4 + j, None, fm["in"])
    if month:
        i = periods.month_index(month)
        _, dman = budget._manual(fy)
        existing = {ln["code"]: dman.get((ln["code"], i), {}) for ln in ls}
        _write_daily_grid(wb, fm, month, ls, existing)
    else:
        wd = wb.add_worksheet("Daily")
        for c, h in enumerate(["Date", "Code", "Amount", "Note"]):
            wd.write(0, c, h, fm["head"])
        wd.set_column(0, 3, 16)
    wb.close()
    return buf.getvalue()


def import_line_actuals(content: bytes, fy: int, by: str | None, month: date | None = None):
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    v = budget.current(fy)
    ls = {ln["code"]: ln for ln in budget.lines(v["id"])}
    acts = budget.line_actuals(fy, ls)
    m_rows = db.fetch_all("SELECT code, day FROM line_actuals WHERE granularity='M' AND day BETWEEN %s AND %s",
                          (periods.fy_start(fy), periods.fy_end(fy)))
    entered = {(r["code"], periods.month_index(r["day"])) for r in m_rows}
    _, dman = budget._manual(fy)
    ms = periods.months(fy)
    month = month or _about_month(wb, fy)
    only = periods.month_index(month) if month else None
    saved, deleted, ignored, locked, errors = 0, 0, 0, 0, []
    if "Monthly" in wb.sheetnames:
        rows = list(wb["Monthly"].iter_rows(values_only=True))
        cols = _month_cols(rows[0]) if rows else {}
        for rn, row in enumerate(rows[1:], start=2):
            code = str(row[0] or "").strip().upper()
            if not code:
                continue
            if code not in ls:
                errors.append(f"Monthly row {rn}: unknown line {code}")
                continue
            if ls[code]["auto_source"]:
                locked += 1
                continue
            for c, i in cols.items():
                val = row[c] if c < len(row) else None
                if val is None or (isinstance(val, str) and not val.strip()):
                    continue
                if only is not None and i != only:
                    ignored += 1
                    continue
                if isinstance(val, str) and val.strip().upper() == "DELETE":
                    budget.save_line_actual(code, ms[i], None, "M", None, by)
                    deleted += 1
                    continue
                try:
                    x = _num(val)
                except ValueError:
                    errors.append(f"Monthly row {rn} {periods.MONTH_LABELS[i]}: {val!r} is not a number")
                    continue
                if acts[code][i] is not None and x is not None and abs(acts[code][i] - x) < 0.005 and (
                        (code, i) in entered or ls[code]["auto_source"] or not dman.get((code, i))):
                    continue                      # unchanged figure
                budget.save_line_actual(code, ms[i], x, "M", "import", by, "IMPORT")
                saved += 1
    for where, d0, c0, val, note in _daily_rows(wb):
        try:
            day = _date(d0)
            code = str(c0 or "").strip().upper()
            if code not in ls:
                raise ValueError(f"unknown line {code!r}")
            if ls[code]["auto_source"]:
                locked += 1
                continue
            if periods.fy_of(day) != fy:
                raise ValueError(f"{day} is outside FY {periods.fy_label(fy)}")
            if only is not None and periods.month_index(day) != only:
                ignored += 1
                continue
            if isinstance(val, str) and val.strip().upper() == "DELETE":
                budget.save_line_actual(code, day, None, "D", None, by)
                deleted += 1
                continue
            x = _num(val)
            prev = dman.get((code, periods.month_index(day)), {}).get(day)
            if prev is not None and x is not None and abs(prev - x) < 0.005:
                continue
            budget.save_line_actual(code, day, x, "D", note or "import", by, "IMPORT")
            saved += 1
        except ValueError as ex:
            errors.append(f"{where}: {ex}")
    kpi.bump()
    if ignored:
        errors.insert(0, f"{ignored} figure(s) for months other than {month:%B %Y} were left out")
    return {"saved": saved, "deleted": deleted, "ignored": ignored, "locked": locked,
            "month": month.isoformat() if month else None,
            "errors": errors[:200], "error_count": len(errors) - (1 if ignored else 0)}


# ------------------------------------------------------------------ opening balance sheet
def opening_bs_template(fy: int):
    from . import finmodel
    rows = finmodel._opening_bs(fy)
    buf, wb, fm = _book()
    _instructions(wb, fm, [
        f"Opening balance sheet for FY {periods.fy_label(fy)} (balances at 30 June {fy}).",
        "Class decides where the item sits: " + ", ".join(f"{c} = {lab}" for c, lab, _ in finmodel.BS_CLASSES) + ".",
        "Assets and liabilities are positive numbers (a provision for depreciation is negative).",
    ])
    ws = wb.add_worksheet("Opening")
    for c, h in enumerate(["Class", "Item", "Amount"]):
        ws.write(0, c, h, fm["head"])
    ws.set_column(0, 0, 14)
    ws.set_column(1, 1, 40)
    ws.set_column(2, 2, 18)
    for r, x in enumerate(rows, start=1):
        ws.write(r, 0, x["grp"], fm["txt"])
        ws.write(r, 1, x["name"], fm["txt"])
        ws.write(r, 2, float(x["amount"]), fm["in"])
    wb.close()
    return buf.getvalue()


def import_opening_bs(content: bytes, fy: int):
    from . import finmodel
    classes = {c for c, _, _ in finmodel.BS_CLASSES}
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    ws = wb["Opening"] if "Opening" in wb.sheetnames else wb.worksheets[0]
    items, errors = [], []
    for rn, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not row or not row[1]:
            continue
        cls = str(row[0] or "").strip().upper()
        if cls not in classes:
            errors.append(f"Row {rn}: class {cls!r} is not one of {', '.join(sorted(classes))}")
            continue
        try:
            items.append((cls, str(row[1]).strip(), _num(row[2]) or 0.0))
        except ValueError:
            errors.append(f"Row {rn}: amount {row[2]!r} is not a number")
    if errors:
        return {"saved": 0, "errors": errors, "error_count": len(errors)}
    save_opening_bs(fy, [{"grp": c, "name": n, "amount": a} for c, n, a in items])
    return {"saved": len(items), "errors": [], "error_count": 0}


def save_opening_bs(fy: int, items: list):
    with db.connect() as conn:
        conn.execute("DELETE FROM bs_opening WHERE fy=%s", (fy,))
        with conn.cursor() as cur:
            for i, x in enumerate(items):
                cur.execute("INSERT INTO bs_opening (fy, sort, grp, name, amount) VALUES (%s,%s,%s,%s,%s)",
                            (fy, i + 1, x["grp"], x["name"], float(x["amount"] or 0)))
    kpi.bump()
