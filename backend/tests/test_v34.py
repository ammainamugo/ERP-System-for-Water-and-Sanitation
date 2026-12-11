"""v3.4: trial-balance reading, PSASB template reading and version carry-over (no database)."""
import io
from pathlib import Path

import openpyxl

from app.gl import frameworks as F
from app.gl import ifrs, tb

ASSETS = Path(__file__).resolve().parent.parent / "app" / "assets" / "psasb"


def _book(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_bc_trial_balance_totals_are_recognised():
    rows = [["Trial Balance"], ["Period: 07/01/26..10/31/26"], ["G/L Account: Net Change: <>0"], [],
            [None, None, "Net Change", None, "Balance", None],
            ["No.", "Name", "Debit", "Credit", "Debit", "Credit"],
            ["1000000", "REVENUE", None, None, None, None],
            ["1001110", "    Water sales", None, 900, None, 1900],
            ["1001200", "    Sewer charges", None, 100, None, 300],
            ["1999999", "TOTAL REVENUE", None, 1000, None, 2200],
            ["3001100", "    Salaries", 600, None, 1600, None],
            ["7000115", "    Bank", 400, None, 600, None]]
    p = tb.parse(_book(rows), "tb.xlsx")
    kinds = {r.no: r.kind for r in p.rows}
    assert kinds["1999999"] == "TOTAL" and kinds["1001110"] == "POSTING" and kinds["1000000"] == "HEADING"
    post = [r for r in p.rows if r.kind == "POSTING"]
    assert abs(sum(r.values["net"] for r in post)) < 1e-6           # debits equal credits
    assert p.filtered                                               # 'Net Change <> 0' noticed
    assert tb.class_of("1001110") == "INCOME" and tb.class_of("6000110") == "ASSET" and tb.class_of("8000200") == "LIABILITY"


def test_monthly_template_reads_only_filled_months():
    content = tb.template_xlsx(2026, [{"account_no": "1001110", "name": "Water", "kind": "POSTING"},
                                      {"account_no": "7000115", "name": "Bank", "kind": "POSTING"}])
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb.active
    ws["E5"], ws["E6"], ws["F5"], ws["F6"] = -1000, 1000, -500, 500     # Jul and Aug
    b = io.BytesIO()
    wb.save(b)
    p = tb.parse(b.getvalue(), "t.xlsx")
    assert p.format == "TEMPLATE" and p.months == [0, 1]
    assert str(p.period_to) == "2026-08-31"


def test_psasb_templates_are_read():
    for fn in ("Annual-IFRS-template-FY2025-26.docx", "Quarterly-IFRS-template-FY2026-27.docx"):
        lines = F.parse_docx((ASSETS / fn).read_bytes())
        keys = {l["key"] for l in lines}
        st = {l["statement"] for l in lines}
        assert {"SOPL", "SOFP", "SOCF", "BUDGET", "NOTE"} <= st
        assert "SOFP.NCA.PROPERTY_PLANT_AND_EQUIPMENT" in keys and "SOPL.REV.OPERATING_REVENUE" in keys
        f = {l["key"]: l.get("formula") for l in lines}
        ta = next(k for k in keys if k.endswith("TOTAL_ASSETS"))
        assert "SOFP.NCA.TOTAL_NON_CURRENT_ASSETS" in f[ta] and "SOFP.CA.TOTAL_CURRENT_ASSETS" in f[ta]
        assert not any("20xx" in l["label"].lower() for l in lines if l["statement"] == "NOTE")


def test_new_template_keeps_keys_of_renamed_and_moved_lines():
    old = F.parse_docx((ASSETS / "Annual-IFRS-template-FY2025-26.docx").read_bytes())
    new = F.carry_keys(F.parse_docx((ASSETS / "Quarterly-IFRS-template-FY2026-27.docx").read_bytes()), old)
    by = {l["label"]: l for l in new if l["statement"] == "SOFP"}
    rec = by["Trade and Other Receivables"]
    assert rec["key"] == "SOFP.CA.TRADE_AND_RECEIVABLE" and rec["change"] == "RENAMED"     # was 'Trade and receivable'
    ppe = by["Property, plant and equipment"]
    assert ppe["change"] == "RENUMBERED"                                                    # note 20 -> 19
    staff = next(l for l in new if l["statement"] == "BUDGET" and l["label"].lower().startswith("staff"))
    assert staff["key"] == "BUDGET.PAY.STAFF_COSTS" and staff["change"] == "MOVED"         # 'Payments' -> 'Expenses'


def test_formula_evaluation():
    v = {"A.X.ONE": 10.0, "A.X.TWO": 5.0}
    assert ifrs._eval("A.X.ONE+A.X.TWO", v) == 15.0
    assert ifrs._eval("A.X.ONE-A.X.TWO", v) == 5.0
    keys = {"SOPL.REV.OPERATING_REVENUE"}
    assert ifrs._resolve("N.SOPL.REV.OPERATING_REVENUE.WATER_SALES", keys, {}) == "SOPL.REV.OPERATING_REVENUE"
    assert ifrs._resolve("SOFP.CL.TAXATION", keys, {}) is None


def test_account_number_in_its_own_cell_and_unread_rows_are_kept():
    rows = [["Trial Balance by Period"], [], ["No.", "Name", "..06/30/26", "07/01/26 07/31/26"],
            [1001110, "Water sales", None, -1000], [7000115, "Bank", 5000, 1000], [9000430, "WSTF", -5000, None],
            [None, "Total", 0, 0], ["Unknown line", None, None, 250]]
    p = tb.parse(_book(rows), "p.xlsx")
    assert [r.no for r in p.rows] == ["1001110", "7000115", "9000430"]
    assert any(s["text"] == "Unknown line" and 250 in s["figures"] for s in p.skipped)
    q = tb.from_json(tb.to_json(p))                       # stored with the upload, re-applied after corrections
    assert q.months == p.months and q.rows[1].values == {"open": 5000.0, 0: 1000.0}


def test_adjustment_reasons_sql_escapes_wildcards():
    from app.analysis import reports
    assert "%%instead of%%" in reports.REASON and "'%instead" not in reports.REASON
    assert reports._adj_where("a", "b", reason="Other")[1]["r"] == "Other"


def test_report_filters_and_unfinished_months():
    from datetime import date as d_
    rows = [["Trial Balance by Period"], ["Indentation Level : 2"], ["G/L Account: Income/Balance: Income Statement"],
            ["", "", "", "..C06/30/26", "", "10/01/26 10/31/26", "", "11/01/26 11/30/26", "", "12/01/26 12/31/26"],
            ["1001120      Water", None, "", "-100.00", "", "-50.00", "", "-20.00", "", ""],
            ["2001000      Power", None, "", "", "", "30.00", "", "5.00", "", ""],
            ["4900999      Total Income Statement", None, "", "", "", "90.00", "", "5.00", "", ""]]
    text = " ".join(str(c) for r in rows for c in r if c not in (None, ""))
    p = tb._by_period(rows)
    tb._scope(p, text, today=d_(2026, 11, 29))
    assert p.filters == {"income_balance": "Income Statement", "indentation": 2}
    assert p.months == [3] and str(p.period_to) == "2026-10-31"                    # Nov not ended, Dec empty
    assert {x["month"] for x in p.dropped} == {4, 5}


def test_revenue_variance_status():
    from app.gl import revenue
    assert revenue._cell(0, 100.0, 100.4, "actual", True)["status"] == "matched"
    c = revenue._cell(0, 4710.0, -4710.0, "actual", True)
    assert c["status"] == "variance" and "opposite sign" in c["cause"]
    assert revenue._cell(0, None, 50.0, "actual", False)["status"] == "no billing"
    ms = [revenue._cell(0, 100.0, 90.0, "actual", True), revenue._cell(1, 100.0, 110.0, "actual", True)]
    revenue._timing(ms)
    assert ms[0]["status"] == ms[1]["status"] == "timing"


def test_volume_formatting():
    from app.analysis import volumes
    assert volumes._n(2671.5) == "2,671.5" and volumes._n(-2859) == "(2,859)" and volumes._n(1469.0) == "1,469"
    assert volumes._chg(110, 100) == "+10.0%" and volumes._chg(5, 0) == "–"
