"""Financial-year helpers. A financial year runs 1 July - 30 June; fy = starting year."""
import calendar
from datetime import date, timedelta

MONTH_LABELS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]


def fy_of(d: date) -> int:
    return d.year if d.month >= 7 else d.year - 1


def fy_label(fy: int) -> str:
    return f"{fy}/{str(fy + 1)[-2:]}"


def months(fy: int) -> list[date]:
    return [date(fy if m >= 7 else fy + 1, m, 1) for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6)]


def month_index(d: date) -> int:
    """0 = July ... 11 = June."""
    return (d.month - 7) % 12


def fy_start(fy: int) -> date:
    return date(fy, 7, 1)


def fy_end(fy: int) -> date:
    return date(fy + 1, 6, 30)


def month_end(m: date) -> date:
    return date(m.year, m.month, calendar.monthrange(m.year, m.month)[1])


def days_in(m: date) -> list[date]:
    n = calendar.monthrange(m.year, m.month)[1]
    return [date(m.year, m.month, d) for d in range(1, n + 1)]


def first_of(d: date) -> date:
    return date(d.year, d.month, 1)


def parse_month(s) -> date:
    if isinstance(s, date):
        return first_of(s)
    s = str(s)[:10]
    y, m = int(s[:4]), int(s[5:7])
    return date(y, m, 1)


def prev_month(m: date) -> date:
    return first_of(m - timedelta(days=1))
