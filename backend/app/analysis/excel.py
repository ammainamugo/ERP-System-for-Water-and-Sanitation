"""Excel exports (xlsxwriter). Each report becomes a formatted workbook."""
import io
from datetime import date

import xlsxwriter

from . import reports, validation_views


class Book:
    def __init__(self):
        self.buf = io.BytesIO()
        self.wb = xlsxwriter.Workbook(self.buf, {"in_memory": True, "nan_inf_to_errors": True})
        f = self.wb.add_format
        self.f_title = f({"bold": True, "font_size": 13, "font_color": "#1F3864"})
        self.f_head = f({"bold": True, "bg_color": "#1F3864", "font_color": "white", "border": 1,
                         "text_wrap": True, "valign": "vcenter"})
        self.f_num = f({"num_format": "#,##0.00", "border": 1})
        self.f_int = f({"num_format": "#,##0", "border": 1})
        self.f_pct = f({"num_format": "0.0%", "border": 1})
        self.f_txt = f({"border": 1})
        self.f_tot = f({"bold": True, "num_format": "#,##0.00", "top": 2, "bg_color": "#D9E1F2"})
        self.f_tot_txt = f({"bold": True, "top": 2, "bg_color": "#D9E1F2"})
        self.f_bad = f({"bg_color": "#F8CBAD", "border": 1})
        self.f_note = f({"italic": True, "font_color": "#595959"})

    def sheet(self, name):
        ws = self.wb.add_worksheet(name[:31])
        ws.row = 0
        return ws

    def title(self, ws, text, note=None):
        ws.write(ws.row, 0, text, self.f_title); ws.row += 1
        if note:
            ws.write(ws.row, 0, note, self.f_note); ws.row += 1
        ws.row += 0

    def table(self, ws, headers, rows, fmts=None, total=None, widths=None, freeze=False):
        """fmts: list of 'txt'|'num'|'int'|'pct' per column."""
        fmts = fmts or ["txt"] + ["num"] * (len(headers) - 1)
        fmap = {"txt": self.f_txt, "num": self.f_num, "int": self.f_int, "pct": self.f_pct}
        for c, h in enumerate(headers):
            ws.write(ws.row, c, h, self.f_head)
        if freeze:
            ws.freeze_panes(ws.row + 1, 1)
        ws.row += 1
        for r in rows:
            for c, v in enumerate(r):
                if v is None:
                    ws.write_blank(ws.row, c, None, fmap[fmts[c]])
                elif isinstance(v, (list, tuple)):
                    ws.write(ws.row, c, ", ".join(map(str, v)), self.f_txt)
                elif isinstance(v, bool):
                    ws.write(ws.row, c, "TRUE" if v else "FALSE", self.f_txt if v else self.f_bad)
                else:
                    ws.write(ws.row, c, v, fmap[fmts[c]])
            ws.row += 1
        if total is not None:
            for c, v in enumerate(total):
                ws.write(ws.row, c, v, self.f_tot if c and v is not None and not isinstance(v, str) else self.f_tot_txt)
            ws.row += 1
        ws.row += 1
        for c, w in enumerate(widths or [24] + [14] * (len(headers) - 1)):
            ws.set_column(c, c, w)

    def bytes(self):
        self.wb.close()
        return self.buf.getvalue()


def _mlabel(iso):
    return date.fromisoformat(iso).strftime("%b-%y")


# ------------------------------------------------------------------

def validation_workbook(run_id: int) -> bytes:
    run = validation_views.run(run_id)
    s = run["summary"]
    b = Book()

    ws = b.sheet("Summary")
    b.title(ws, f"Pre-billing validation - {_mlabel(run['period'])}",
            f"Run #{run_id} ({run['trigger']}) compared with posted {run['prev_period'] or 'n/a'}")
    n = s["accounts"]
    b.table(ws, ["Check", "Matches", "Accounts", "Match rate"],
            [[k.title() + " bill" if k != "levy" else "Sanitation levy", v, n, v / n if n else None]
             for k, v in s["matches"].items()], fmts=["txt", "int", "int", "pct"])
    b.table(ws, ["Amount", "Billed (listing)", "Computed (rules)", "Difference"],
            [[k.title(), s["billed"][k], s["computed"][k], s["billed"][k] - s["computed"][k]]
             for k in ["water", "sewer", "levy"]])
    b.table(ws, ["Flag", "Description", "Accounts"],
            [[k, run["flag_labels"].get(k, ""), v] for k, v in s["flags"].items()],
            fmts=["txt", "txt", "int"], widths=[26, 52, 12])

    ws = b.sheet("Zone analysis")
    b.title(ws, "Reading completion and month-on-month variance by zone")
    z = validation_views.zone_analysis(run_id)
    b.table(ws, ["Zone", "Active water accts", "Read", "Completion", "Actual", "Estimate", "Average",
                 "Vol prev", "Vol current", "Vol var", "Water prev", "Water current", "Water var",
                 "Sewer prev", "Sewer current", "Sewer var", "Total prev", "Total current", "Total var",
                 "Bill issues"],
            [[r["zone"], r["accounts"], r["read"], r["completion"], r["actual"], r["estimate"], r["average"],
              r["prev_volume"], r["volume"], r["volume_var"], r["prev_water"], r["water"], r["water_var"],
              r["prev_sewer"], r["sewer"], r["sewer_var"], r["prev_total"], r["total"], r["total_var"],
              r["bill_issues"]] for r in z],
            fmts=["txt", "int", "int", "pct", "int", "int", "int", "num", "num", "pct", "num", "num", "pct",
                  "num", "num", "pct", "num", "num", "pct", "int"], freeze=True)

    ws = b.sheet("Exceptions")
    b.title(ws, "ESTIMATE readings by exempt type and zone (active accounts)")
    m = validation_views.exceptions_matrix(run_id)
    b.table(ws, ["Exempt type"] + m["zones"] + ["Total"],
            [[r["exempt_type"]] + r["counts"] + [r["total"]] for r in m["rows"]],
            fmts=["txt"] + ["int"] * (len(m["zones"]) + 1))

    ws = b.sheet("Billing rules")
    b.title(ws, "Accounts by billing rule applied")
    b.table(ws, ["Rule", "Accounts", "Billed water", "Computed water", "Billed sewer", "Computed sewer",
                 "Water mismatches", "Sewer mismatches", "Levy mismatches"],
            [[r["note"], r["n"], r["billed_water"], r["computed_water"], r["billed_sewer"],
              r["computed_sewer"], r["water_mismatch"], r["sewer_mismatch"], r["levy_mismatch"]]
             for r in validation_views.note_breakdown(run_id)],
            fmts=["txt", "int", "num", "num", "num", "num", "int", "int", "int"], widths=[34] + [15] * 8)

    cols = ["acc_no", "customer_name", "zone", "route", "category", "acc_status", "prev_status", "service",
            "reading", "exempt_type", "prev_rdg", "prev_cur_rdg", "cur_rdg", "consp", "water_billed",
            "prev_water_billed", "water_billed_var", "computed_consumption", "water", "computed_water",
            "sewer", "computed_sewer", "sanitation_levy", "computed_levy", "others", "computed_exhauster",
            "total_bill", "prev_total", "total_var", "billing_note", "water_match", "sewer_match",
            "levy_match", "exhauster_match", "flags", "open_flags", "review_status", "review_reason",
            "review_comment", "reviewed_by", "corrected_volume", "original_volume"]
    fm = ["txt"] * 10 + ["num"] * 6 + ["pct"] + ["num"] * 11 + ["pct"] + ["txt"] * 11 + ["num", "num"]
    for name, issues in [("Discrepancies", True), ("All accounts", False)]:
        ws = b.sheet(name)
        res = validation_views.results(run_id, issues_only=issues, limit=10 ** 6)
        b.table(ws, [c.replace("_", " ").upper() for c in cols],
                [[r[c] for c in cols] for r in res["rows"]], fmts=fm, freeze=True,
                widths=[12, 28, 14, 14, 22] + [13] * (len(cols) - 5))
    return b.bytes()


def billing_report_workbook(start, end) -> bytes:
    rep = reports.billing_report(start, end)
    months = [_mlabel(m) for m in rep["months"]]
    b = Book()
    ws = b.sheet("Zonal billings")
    b.title(ws, f"Zonal billings {months[0]} to {months[-1]}")
    for blk in rep["zonal"]:
        ws.write(ws.row, 0, blk["label"], b.f_title); ws.row += 1
        fmt = "int" if blk["metric"].startswith(("active", "dormant")) else "num"
        b.table(ws, ["Zone"] + months, [[r["zone"]] + r["values"] for r in blk["rows"]],
                fmts=["txt"] + [fmt] * len(months), total=["Total"] + blk["total"])
    ws = b.sheet("Per category")
    b.title(ws, "Sales, volume and average tariff by category")
    for blk in rep["by_category"]:
        ws.write(ws.row, 0, blk["label"], b.f_title); ws.row += 1
        b.table(ws, ["Category"] + months, [[r["category"]] + r["values"] for r in blk["rows"]],
                total=["Total"] + blk["total"], widths=[28] + [14] * len(months))
    ws = b.sheet("Other sales")
    b.title(ws, "Other sales by bill type (invoices)")
    b.table(ws, ["Bill type"] + months, [[r["bill_type"]] + r["values"] for r in rep["other_sales"]["rows"]],
            total=["Total other sales"] + rep["other_sales"]["total"], widths=[40] + [14] * len(months))
    return b.bytes()


def sales_summary_workbook(period, stage="POSTED") -> bytes:
    rep = reports.sales_summary(period, stage)
    b = Book()
    ws = b.sheet("Per zone")
    b.title(ws, f"Sales summary - {_mlabel(rep['period'])} ({stage.lower()} listing)")
    hdr = ["", "Water bill", "Volume", "Avg tariff", "Sanitation levy", "Sewer bill", "Volume sewer",
           "Avg tariff sewer"]
    keys = ["water", "volume", "avg_tariff", "levy", "sewer", "sewer_volume", "avg_tariff_sewer"]
    t = rep["total"]
    b.table(ws, ["GLOBAL"] + hdr[1:], [[g["report_group"]] + [g[k] for k in keys] for g in rep["groups"]],
            total=["TOTAL"] + [t[k] for k in keys])
    b.table(ws, ["ZONE-WISE"] + hdr[1:], [[z["zone"]] + [z[k] for k in keys] for z in rep["zones"]],
            total=["TOTAL"] + [t[k] for k in keys])
    ws = b.sheet("By bill type")
    b.title(ws, "Invoices by scheme and bill type")
    b.table(ws, ["Scheme", "Section", "Bill type", "Count", "Amount"],
            [[r["scheme"], r["section"], r["bill_type"], r["n"], r["amount"]] for r in rep["by_bill_type"]],
            fmts=["txt", "txt", "txt", "int", "num"], widths=[14, 12, 44, 10, 16],
            total=["TOTAL", "", "", sum(r["n"] for r in rep["by_bill_type"]),
                   sum(r["amount"] for r in rep["by_bill_type"])])
    return b.bytes()


def collections_workbook(start, end) -> bytes:
    rep = reports.collections_report(start, end)
    months = [_mlabel(m) for m in rep["months"]]
    b = Book()
    ws = b.sheet("Collections")
    b.title(ws, f"Collections {months[0]} to {months[-1]}")
    b.table(ws, ["Bill type"] + months, [[r["bill_type"]] + r["values"] for r in rep["by_bill_type"]],
            total=["Total"] + rep["total"], widths=[30] + [14] * len(months))
    b.table(ws, ["Category"] + months, [[r["category"]] + r["values"] for r in rep["by_category"]],
            widths=[30] + [14] * len(months))
    b.table(ws, ["Month", "Collected", "Billed", "Billed source", "Collection efficiency"],
            [[_mlabel(e["period"]), e["collected"], e["billed"], e["billed_source"], e["efficiency"]]
             for e in rep["efficiency"]], fmts=["txt", "num", "num", "txt", "pct"])
    return b.bytes()


def adjustments_workbook(start, end, zone=None, reason=None) -> bytes:
    rep = reports.adjustments_report(start, end, zone, reason)
    rep["items"] = reports.adjustments_items(start, end, zone, reason, limit=500000)["items"]
    b = Book()
    ws = b.sheet("Summary")
    b.title(ws, "Adjustments summary")
    b.table(ws, ["Month", "Type", "Count", "Amount"],
            [[_mlabel(r["period"]), r["adj_type"], r["n"], r["amount"]] for r in rep["summary"]],
            fmts=["txt", "txt", "int", "num"])
    b.table(ws, ["Zone", "Type", "Count", "Amount"],
            [[r["zone"], r["adj_type"], r["n"], r["amount"]] for r in rep["by_zone"]],
            fmts=["txt", "txt", "int", "num"])
    ws = b.sheet("By reason")
    b.title(ws, "Adjustments by reason (from the particulars)")
    b.table(ws, ["Reason", "DR count", "DR amount", "CR count", "CR amount", "Net"],
            [[r["k"], r["dr_n"], r["dr"], r["cr_n"], r["cr"], r["net"]] for r in rep["by_reason"]],
            fmts=["txt", "int", "num", "int", "num", "num"])
    ws = b.sheet("Items")
    cols = ["period", "acc_no", "name", "adj_date", "adj_type", "amount", "particulars", "reason", "zone",
            "category", "requested_by", "approver_1", "approver_2"]
    b.table(ws, [c.replace("_", " ").upper() for c in cols], [[r[c] for c in cols] for r in rep["items"]],
            fmts=["txt"] * 5 + ["num"] + ["txt"] * 7, widths=[11, 11, 28, 11, 6, 12, 44, 26, 14, 22, 18, 14, 14])
    return b.bytes()


def waris_workbook(rep: dict, start, end) -> bytes:
    """Any WARIS/WASREB report: tables stacked on one sheet, months across."""
    months = [_mlabel(m) for m in rep["months"]]
    b = Book()
    ws = b.sheet(rep["title"].replace("–", "-")[:31].replace("/", "-"))
    b.title(ws, f"{rep['title']}  {months[0]} to {months[-1]}" if months else rep["title"])
    for t in rep["tables"]:
        ws.write(ws.row, 0, f"{t['title']} ({t['unit']})", b.f_title); ws.row += 1
        fmt = "int" if t["unit"] == "count" else "num"
        last = "Total" if t["kind"] == "flow" else "Latest"
        rows = [[r["label"]] + r["values"] + [r["total"]] for r in t["rows"]]
        total = (["Total"] + t["total"]["values"] + [t["total"]["total"]]) if t.get("total") else None
        b.table(ws, ["" if t["unit"] != "count" else "Category"] + months + [last], rows,
                fmts=["txt"] + [fmt] * (len(months) + 1), total=total,
                widths=[44] + [13] * (len(months) + 1))
    for note in rep.get("notes", []):
        ws.write(ws.row, 0, note, b.f_note); ws.row += 1
    return b.bytes()
