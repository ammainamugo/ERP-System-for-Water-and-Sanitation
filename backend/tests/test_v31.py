"""v3.1: document helpers, templates' month handling (no database)."""
import io
from datetime import date

import xlsxwriter
import openpyxl

from app import documents as d
from app.perf import io as pio


def test_reading_dates_in_every_layout():
    assert d.parse_date("1-Apr-26") == date(2026, 4, 1)
    assert d.parse_date("2020-12-03 00:00:00") == date(2020, 12, 3)
    assert d.parse_date("Jan 14, 2026") == date(2026, 1, 14)
    assert d.fdate(date(2026, 10, 22)) == "22 Oct 2026"
    assert d.fdate(None) == ""


def test_categories_get_break_points():
    assert d._tidy("Residential(individual)") == "Residential (individual)"
    assert d._tidy("RESIDENTIAL/DOMESTIC") == "RESIDENTIAL / DOMESTIC"


def test_values_never_clipped_in_tables():
    # an eight-digit balance in a narrow column gets a smaller font rather than being cut off
    data = [["Balance"], [d.money(30707653.35)]]
    t = d._grid(data, [16 * d.mm])
    sizes = [c for c in t._cellStyles[1][0].__dict__.items() if c[0] == "fontsize"]
    assert sizes and sizes[0][1] < 8


def _book_with_about(month_text):
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet("About")
    ws.write(0, 0, "Month")
    ws.write(0, 1, month_text)
    wb.close()
    return openpyxl.load_workbook(io.BytesIO(buf.getvalue()))


def test_single_month_template_is_recognised():
    assert pio._about_month(_book_with_about("2026-11-01"), 2026) == date(2026, 11, 1)
    assert pio._about_month(_book_with_about("whole year"), 2026) is None
    assert pio._about_month(_book_with_about("2025-11-01"), 2026) is None   # other financial year


def test_daily_grid_header_dates():
    from datetime import datetime
    cols = pio._grid_dates(["Code", "Name", datetime(2026, 11, 1), "2026-11-02", "Note"])
    assert cols == {2: date(2026, 11, 1), 3: date(2026, 11, 2)}
