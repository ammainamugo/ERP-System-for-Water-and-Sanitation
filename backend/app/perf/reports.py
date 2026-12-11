"""Budget monitoring report (the monthly management format), financial statements and the
management pack, on screen and as Excel."""
import io
from datetime import date

import xlsxwriter

from . import budget, finmodel, kpi, periods, settings

INCOME_GROUPS = [("OPERATING REVENUE", ["Water sales", "Sewer sales"], "TOTAL WATER & SEWER SALES"),
                 ("OPERATING REVENUE", ["Billing other services"], None)]


def _row(kind, label, codes, B, A, i, polarity, comment=None, orig=None, level=0):
    def tot(src, j):
        vs = [src[c][j] for c in codes if c in src and src[c][j] is not None]
        return sum(vs) if vs else (0.0 if src is B else None)
    mb = tot(B, i)
    ma = tot(A, i)
    yb = sum(tot(B, j) or 0.0 for j in range(i + 1))
    ya_vals = [tot(A, j) for j in range(i + 1)]
    ya = sum(x for x in ya_vals if x is not None) if any(x is not None for x in ya_vals) else None
    annual = sum(tot(B, j) or 0.0 for j in range(12))
    oa = sum(sum(orig[c][j] for c in codes if c in orig) for j in range(12)) if orig else None

    def pct(a, b):
        return (a / b) if (a is not None and b) else None
    return {"kind": kind, "label": label, "codes": codes, "level": level, "polarity": polarity,
            "m_budget": mb, "m_actual": ma, "m_var": (ma - mb) if ma is not None else None, "m_pct": pct(ma, mb),
            "y_budget": yb, "y_actual": ya, "y_var": (ya - yb) if ya is not None else None, "y_pct": pct(ya, yb),
            "annual": annual, "original_annual": oa,
            "m_rag": kpi.rag(ma, mb, polarity, 0.9) if mb else None,
            "y_rag": kpi.rag(ya, yb, polarity, 0.9) if yb else None,
            "comment": comment}


def monitoring(fy: int, month: date | None = None, vid: int | None = None):
    v = budget.version(vid) if vid else budget.current(fy)
    if not v:
        return None
    month = periods.first_of(month or settings.reporting_month(fy))
    i = periods.month_index(month)
    ls = budget.line_months(v["id"])
    acts = budget.line_actuals(fy, ls)
    B = {c: ln["months"] for c, ln in ls.items()}
    A = acts
    orig_v = budget.original(fy)
    orig = {c: ln["months"] for c, ln in budget.line_months(orig_v["id"]).items()} if orig_v and orig_v["id"] != v["id"] else None
    com = budget.comments(fy)
    rows = []
    order = sorted(ls.values(), key=lambda x: x["sort"])

    def group_lines(pred):
        return [ln for ln in order if pred(ln)]

    def emit_group(title, lns, pol, total_label=None):
        if not lns:
            return []
        if title:
            rows.append({"kind": "header", "label": title})
        for ln in lns:
            rows.append(_row("line", ln["name"], [ln["code"]], B, A, i, pol, com.get((ln["code"], month)), orig))
            rows[-1]["code"] = ln["code"]
            rows[-1]["auto"] = bool(ln["auto_source"])
            rows[-1]["dept"] = ln["dept"]
        codes = [ln["code"] for ln in lns]
        if total_label:
            rows.append(_row("subtotal", total_label, codes, B, A, i, pol, None, orig))
        return codes

    inc = lambda g: group_lines(lambda ln: ln["line_type"] == "INCOME" and ln["grp"] == g)  # noqa: E731
    rows.append({"kind": "section", "label": "OPERATING REVENUE"})
    w = emit_group(None, inc("Water sales"), "H", "Total water sales")
    s = emit_group(None, inc("Sewer sales"), "H", "Total sewer sales")
    rows.append(_row("total", "TOTAL WATER & SEWER SALES", w + s, B, A, i, "H", None, orig))
    o = emit_group("Billing other services", inc("Billing other services"), "H", "Total billing other services")
    rows.append(_row("total", "TOTAL OPERATING REVENUE", w + s + o, B, A, i, "H", None, orig))
    emit_group("Other incomes", inc("Other incomes"), "H", "Total other incomes")
    other_groups = sorted({ln["grp"] for ln in order if ln["line_type"] == "INCOME"} -
                          {"Water sales", "Sewer sales", "Billing other services", "Other incomes"})
    og = []
    for g in other_groups:
        og += emit_group(None, inc(g), "H")
    all_inc = [ln["code"] for ln in order if ln["line_type"] == "INCOME"]
    rows.append(_row("grand", "TOTAL REVENUE", all_inc, B, A, i, "H", None, orig))

    rows.append({"kind": "section", "label": "EXPENSES"})
    groups = []
    for ln in order:
        if ln["line_type"] == "EXPENSE" and ln["grp"] not in groups:
            groups.append(ln["grp"])
    for g in groups:
        emit_group(g, group_lines(lambda ln, g=g: ln["line_type"] == "EXPENSE" and ln["grp"] == g), "L", f"Total {g.lower()}")
    all_exp = [ln["code"] for ln in order if ln["line_type"] == "EXPENSE"]
    rows.append(_row("grand", "TOTAL EXPENDITURE", all_exp, B, A, i, "L", None, orig))
    # profit / loss
    rb = [sum(B[c][j] for c in all_inc) - sum(B[c][j] for c in all_exp) for j in range(12)]
    ra = [None if all(A[c][j] is None for c in all_inc + all_exp) else
          sum(A[c][j] or 0.0 for c in all_inc) - sum(A[c][j] or 0.0 for c in all_exp) for j in range(12)]
    pl = _row("result", "PROFIT / (LOSS)", ["__pl"], {"__pl": rb}, {"__pl": ra}, i, "H", None,
              {"__pl": [sum(orig[c][j] for c in all_inc if c in orig) - sum(orig[c][j] for c in all_exp if c in orig)
                        for j in range(12)]} if orig else None)
    rows.append(pl)
    capex = group_lines(lambda ln: ln["line_type"] == "CAPEX")
    if capex:
        rows.append({"kind": "section", "label": "CAPITAL EXPENDITURE"})
        emit_group(None, capex, "H", "Total capital expenditure")
    # memo: new connections (number) from the Sales dashboard
    e = kpi.engine(fy, v["id"])
    memo = []
    for code, label in (("SALES.73(2)", "New connections - water (No.)"), ("SALES.75(2)", "New connections - sewer (No.)")):
        if code in e.defs:
            t, a = e.target(code), e.actual(code)
            memo.append(_row("memo", label, [code], {code: [x or 0.0 for x in t]}, {code: a}, i, "H"))
    return {"version": budget.to_json(v), "month": month, "fy": fy, "rows": rows + ([{"kind": "section", "label": "NEW CONNECTIONS"}] + memo if memo else []),
            "has_original": orig is not None, "original_name": orig_v["name"] if orig_v else None,
            "reporting_month": settings.reporting_month(fy)}


# ------------------------------------------------------------------ Excel
class _Book:
    def __init__(self):
        self.buf = io.BytesIO()
        self.wb = xlsxwriter.Workbook(self.buf, {"in_memory": True, "nan_inf_to_errors": True})
        f = self.wb.add_format
        self.title = f({"bold": True, "font_size": 14, "font_color": "#1F3864"})
        self.sub = f({"italic": True, "font_color": "#595959"})
        self.head = f({"bold": True, "bg_color": "#1F3864", "font_color": "white", "border": 1, "text_wrap": True,
                       "valign": "vcenter", "align": "center"})
        self.txt = f({"border": 1})
        self.num = f({"num_format": "#,##0;[Red]-#,##0", "border": 1})
        self.dec = f({"num_format": "#,##0.00;[Red]-#,##0.00", "border": 1})
        self.pct = f({"num_format": "0%", "border": 1, "align": "center"})
        self.sec = f({"bold": True, "bg_color": "#D9E1F2", "border": 1})
        self.sub_t = f({"bold": True, "num_format": "#,##0;[Red]-#,##0", "top": 1, "bottom": 1, "bg_color": "#F2F2F2"})
        self.sub_l = f({"bold": True, "top": 1, "bottom": 1, "bg_color": "#F2F2F2"})
        self.tot_t = f({"bold": True, "num_format": "#,##0;[Red]-#,##0", "top": 2, "bottom": 2, "bg_color": "#D9E1F2"})
        self.tot_l = f({"bold": True, "top": 2, "bottom": 2, "bg_color": "#D9E1F2"})
        self.rag = {"green": f({"bg_color": "#C6EFCE", "font_color": "#006100", "border": 1, "num_format": "0%", "align": "center"}),
                    "amber": f({"bg_color": "#FFEB9C", "font_color": "#9C5700", "border": 1, "num_format": "0%", "align": "center"}),
                    "red": f({"bg_color": "#FFC7CE", "font_color": "#9C0006", "border": 1, "num_format": "0%", "align": "center"})}
        self.wrap = f({"text_wrap": True, "border": 1, "valign": "top", "font_size": 9})

    def done(self):
        self.wb.close()
        return self.buf.getvalue()


def _monitoring_sheet(b: _Book, m: dict):
    ws = b.wb.add_worksheet("Budget monitoring")
    month = m["month"]
    ws.write(0, 0, "NAIVASHA WATER AND SANITATION COMPANY - BUDGET MONITORING", b.title)
    ws.write(1, 0, f"{m['version']['name']} | Monthly: {month:%B %Y} | Accumulated: July until {month:%B %Y}", b.sub)
    heads = ["Line", "Budget", "Actual", "Difference", "% realisation", "Budget (acc.)", "Actual (acc.)",
             "Difference (acc.)", "% realisation (acc.)", "Annual budget"] + (["Original annual"] if m["has_original"] else []) + ["Comments"]
    for c, h in enumerate(heads):
        ws.write(3, c, h, b.head)
    ws.set_row(3, 32)
    ws.set_column(0, 0, 40)
    ws.set_column(1, len(heads) - 2, 14)
    ws.set_column(len(heads) - 1, len(heads) - 1, 50)
    ws.freeze_panes(4, 1)
    r = 4
    for x in m["rows"]:
        k = x["kind"]
        if k in ("section", "header"):
            ws.merge_range(r, 0, r, len(heads) - 1, x["label"], b.sec) if k == "section" else ws.write(r, 0, x["label"], b.sec)
            r += 1
            continue
        lf, nf = ((b.tot_l, b.tot_t) if k in ("total", "grand", "result") else (b.sub_l, b.sub_t) if k == "subtotal" else (b.txt, b.num))
        ws.write(r, 0, ("    " if k == "line" else "") + x["label"], lf)
        vals = [x["m_budget"], x["m_actual"], x["m_var"]]
        for c, v in enumerate(vals):
            ws.write(r, 1 + c, v, nf) if v is not None else ws.write_blank(r, 1 + c, None, nf)
        ws.write(r, 4, x["m_pct"], b.rag.get(x["m_rag"], b.pct)) if x["m_pct"] is not None else ws.write_blank(r, 4, None, b.pct)
        for c, v in enumerate([x["y_budget"], x["y_actual"], x["y_var"]]):
            ws.write(r, 5 + c, v, nf) if v is not None else ws.write_blank(r, 5 + c, None, nf)
        ws.write(r, 8, x["y_pct"], b.rag.get(x["y_rag"], b.pct)) if x["y_pct"] is not None else ws.write_blank(r, 8, None, b.pct)
        ws.write(r, 9, x["annual"], nf)
        c = 10
        if m["has_original"]:
            ws.write(r, c, x.get("original_annual"), nf) if x.get("original_annual") is not None else ws.write_blank(r, c, None, nf)
            c += 1
        ws.write(r, c, x.get("comment") or "", b.wrap)
        r += 1
    ws.write(r + 1, 0, "% realisation: green = on or better than budget (income at or above, expenditure at or below); "
                       "amber = within 10%; red = more than 10% adverse.", b.sub)


def monitoring_xlsx(fy, month=None, vid=None):
    b = _Book()
    _monitoring_sheet(b, monitoring(fy, month, vid))
    return b.done()


def _statement_sheets(b: _Book, st: dict, upto: int):
    ms = st["months"]
    # income statement by month
    ws = b.wb.add_worksheet("Income statement")
    ws.write(0, 0, f"Income statement - {st['version']['name']}", b.title)
    heads = ["", *[f"{m:%b %y}" for m in ms], "Total"]
    for kind, row0 in (("budget", 2), ("actual", 8)):
        ws.write(row0, 0, "Budget" if kind == "budget" else "Actual", b.sec)
        for c, h in enumerate(heads):
            ws.write(row0 + 1, c, h, b.head)
        d = st[kind]
        n = len(d["income"])
        for k, (lab, arr) in enumerate((("Revenue", d["income"]), ("Expenditure", d["expense"]), ("Net result", d["net"]))):
            ws.write(row0 + 2 + k, 0, lab, b.sub_l if lab != "Net result" else b.tot_l)
            for j in range(n):
                ws.write(row0 + 2 + k, 1 + j, arr[j], b.num if lab != "Net result" else b.tot_t)
            ws.write(row0 + 2 + k, 13, sum(arr), b.tot_t)
    ws.set_column(0, 0, 22)
    ws.set_column(1, 13, 13)
    # balance sheet and cash flow
    for name, key in (("Balance sheet", "bs"), ("Cash flow", "cf")):
        ws = b.wb.add_worksheet(name)
        ws.write(0, 0, f"{name} - budget and actual ({st['version']['name']})", b.title)
        r = 2
        for kind in ("budget", "actual"):
            d = st[kind]
            n = len(d[key])
            ws.write(r, 0, "Budget" if kind == "budget" else "Actual", b.sec)
            r += 1
            for c, h in enumerate(["", "Opening", *[f"{m:%b %y}" for m in ms[:n]]] if key == "bs" else ["", *[f"{m:%b %y}" for m in ms[:n]]]):
                ws.write(r, c, h, b.head)
            r += 1
            if key == "bs":
                items = st["bs_classes"]
                for side, side_label in (("A", "Total assets"), ("LE", "Total equity and liabilities")):
                    for code, label, sd in items:
                        if (side == "A") != (sd == "A"):
                            continue
                        ws.write(r, 0, label, b.txt)
                        ws.write(r, 1, d["opening"].get(code, 0.0), b.num)
                        for j in range(n):
                            ws.write(r, 2 + j, d["bs"][j].get(code, 0.0), b.num)
                        r += 1
                    ws.write(r, 0, side_label, b.tot_l)
                    cl = [c for c, _, sd in items if (sd == "A") == (side == "A")]
                    ws.write(r, 1, sum(d["opening"].get(c, 0) for c in cl), b.tot_t)
                    for j in range(n):
                        ws.write(r, 2 + j, sum(d["bs"][j].get(c, 0) for c in cl), b.tot_t)
                    r += 2
            else:
                for k, lab in (("opening_cash", "Opening cash"), ("collections", "Collections from customers"),
                               ("other_receipts", "Other receipts"), ("payments", "Operating payments"),
                               ("operating", "Net cash from operations"), ("investing", "Capital expenditure"),
                               ("financing", "Loan repayments"), ("net", "Net cash flow"), ("closing_cash", "Closing cash")):
                    bold = k in ("operating", "net", "closing_cash")
                    ws.write(r, 0, lab, b.tot_l if bold else b.txt)
                    for j in range(n):
                        v = d["cf"][j][k]
                        ws.write(r, 1 + j, -v if k == "payments" else v, b.tot_t if bold else b.num)
                    r += 1
                r += 1
        ws.set_column(0, 0, 34)
        ws.set_column(1, 14, 14)


def statements_xlsx(fy, vid=None):
    b = _Book()
    st = finmodel.statements(fy, vid)
    _statement_sheets(b, st, st["upto"])
    return b.done()


def _dash_sheet(b: _Book, d: dict, title: str):
    ws = b.wb.add_worksheet(title[:31])
    ws.write(0, 0, f"{title} - {d['month']:%B %Y}", b.title)
    heads = ["Ref", "Indicator", "Unit", "Target", "Actual", "Index", "Target (acc.)", "Actual (acc.)", "Index (acc.)",
             "Last year", "Comment / action"]
    for c, h in enumerate(heads):
        ws.write(2, c, h, b.head)
    ws.set_column(0, 0, 8)
    ws.set_column(1, 1, 46)
    ws.set_column(2, 2, 10)
    ws.set_column(3, 9, 14)
    ws.set_column(10, 10, 50)
    ws.freeze_panes(3, 2)
    r, sec = 3, None
    for x in d["rows"]:
        if x["section"] != sec:
            sec = x["section"]
            ws.merge_range(r, 0, r, len(heads) - 1, sec or "", b.sec)
            r += 1
        pctu = (x["unit"] or "").strip() == "%"
        nf = b.pct if pctu else (b.dec if x["m_target"] is not None and abs(x["m_target"] or 0) < 100 else b.num)
        ws.write(r, 0, x["ref"] or "", b.txt)
        ws.write(r, 1, x["name"] + ("  (lower is better)" if x["polarity"] == "L" else ""), b.txt)
        ws.write(r, 2, x["unit"] or "", b.txt)
        for c, v in ((3, x["m_target"]), (4, x["m_actual"]), (6, x["c_target"]), (7, x["c_actual"]), (9, x["prev_month"])):
            ws.write(r, c, v, nf) if v is not None else ws.write_blank(r, c, None, nf)
        for c, v, rg in ((5, x["m_pi"], x["m_rag"]), (8, x["c_pi"], x["c_rag"])):
            ws.write(r, c, v, b.rag.get(rg, b.pct)) if v is not None else ws.write_blank(r, c, None, b.rag.get(rg, b.pct))
        note = " | ".join(t for t in (x.get("comment"), ("Action: " + x["action"]) if x.get("action") else None) if t)
        ws.write(r, 10, note, b.wrap)
        r += 1


def management_pack(fy: int, month: date | None = None):
    month = periods.first_of(month or settings.reporting_month(fy))
    b = _Book()
    depts = kpi.departments()
    dashes = [(d, kpi.dashboard(d["code"], fy, month)) for d in depts]
    # summary
    ws = b.wb.add_worksheet("Summary")
    ws.write(0, 0, f"MANAGEMENT PERFORMANCE PACK - {month:%B %Y}", b.title)
    v = budget.current(fy)
    ws.write(1, 0, f"Budget in force: {v['name'] if v else '-'}  |  Financial year {periods.fy_label(fy)}", b.sub)
    for c, h in enumerate(["Department", "KPIs", "Green", "Amber", "Red", "No target / data"]):
        ws.write(3, c, h, b.head)
    r = 4
    for d, dash in dashes:
        c_ = dash["counts"]
        ws.write_row(r, 0, [d["name"], len(dash["rows"]), c_["green"], c_["amber"], c_["red"], c_["none"]], b.txt)
        r += 1
    r += 1
    ws.write(r, 0, "Headline indicators", b.sec)
    r += 1
    for c, h in enumerate(["Department", "Indicator", "Target", "Actual", "Index", "Target (acc.)", "Actual (acc.)", "Index (acc.)"]):
        ws.write(r, c, h, b.head)
    r += 1
    for d, dash in dashes:
        for x in dash["rows"]:
            if not x["headline"]:
                continue
            pctu = (x["unit"] or "").strip() == "%"
            nf = b.pct if pctu else b.num
            ws.write(r, 0, d["name"], b.txt)
            ws.write(r, 1, x["name"], b.txt)
            for c, val in ((2, x["m_target"]), (3, x["m_actual"]), (5, x["c_target"]), (6, x["c_actual"])):
                ws.write(r, c, val, nf) if val is not None else ws.write_blank(r, c, None, nf)
            for c, val, rg in ((4, x["m_pi"], x["m_rag"]), (7, x["c_pi"], x["c_rag"])):
                ws.write(r, c, val, b.rag.get(rg, b.pct)) if val is not None else ws.write_blank(r, c, None, b.pct)
            r += 1
    ws.set_column(0, 0, 26)
    ws.set_column(1, 1, 50)
    ws.set_column(2, 7, 14)
    # exceptions
    ws = b.wb.add_worksheet("Exceptions")
    ws.write(0, 0, f"Indicators off target - {month:%B %Y} (red first)", b.title)
    for c, h in enumerate(["Department", "Indicator", "Target", "Actual", "Index", "Status", "Comment", "Action"]):
        ws.write(2, c, h, b.head)
    r = 3
    exc = [(d, x) for d, dash in dashes for x in dash["rows"] if x["m_rag"] in ("red", "amber")]
    exc.sort(key=lambda t: (t[1]["m_rag"] != "red", t[0]["sort"]))
    for d, x in exc:
        ws.write_row(r, 0, [d["name"], x["name"]], b.txt)
        for c, val in ((2, x["m_target"]), (3, x["m_actual"])):
            ws.write(r, c, val, b.num) if val is not None else ws.write_blank(r, c, None, b.num)
        ws.write(r, 4, x["m_pi"], b.rag[x["m_rag"]])
        ws.write(r, 5, x["m_rag"].upper(), b.rag[x["m_rag"]])
        ws.write(r, 6, x.get("comment") or "", b.wrap)
        ws.write(r, 7, x.get("action") or "", b.wrap)
        r += 1
    ws.set_column(0, 0, 24)
    ws.set_column(1, 1, 48)
    ws.set_column(2, 5, 13)
    ws.set_column(6, 7, 40)
    _monitoring_sheet(b, monitoring(fy, month))
    st = finmodel.statements(fy)
    _statement_sheets(b, st, st["upto"])
    # collection model
    m = finmodel.collection_model(fy)
    ws = b.wb.add_worksheet("Collection targets")
    ws.write(0, 0, "Collection, arrears and receivables targets", b.title)
    ws.write(1, 0, f"Collect {m['current_rate']:.0%} of the previous month's billing plus {m['arrears_rate']:.0%} of the "
                   f"opening arrears per year ({m['arrears_basis']}). Opening receivables {m['opening_receivables']:,.0f}, "
                   f"opening arrears {m['opening_arrears']:,.0f}.", b.sub)
    heads = ["Month", "Billing budget", "Billing actual", "Collection target", "of which current", "of which arrears",
             "Arrears (budget)", "Receivables target", "Adjustment cap"]
    for c, h in enumerate(heads):
        ws.write(3, c, h, b.head)
    for j, mm in enumerate(periods.months(fy)):
        ws.write(4 + j, 0, f"{mm:%b %Y}", b.txt)
        for c, k in enumerate(["billing_budget", "billing_actual", "collections_target", "collections_current_part",
                               "collections_arrears_part", "arrears_budget", "receivables_target", "adjustments_target"]):
            val = m[k][j]
            ws.write(4 + j, 1 + c, val, b.num) if val is not None else ws.write_blank(4 + j, 1 + c, None, b.num)
    ws.set_column(0, 0, 12)
    ws.set_column(1, 8, 16)
    for d, dash in dashes:
        _dash_sheet(b, dash, d["name"])
    return b.done()
