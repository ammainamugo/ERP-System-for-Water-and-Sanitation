"""SLA clocks: round the clock (H24), calendar days (CALENDAR) or office hours (BUSINESS), in East Africa Time.

Office hours and public holidays come from CRM settings (Settings → CRM → Calendar)."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ..cis.common import setting

EAT = ZoneInfo("Africa/Nairobi")
DEFAULT_HOURS = {"0": ["08:00", "17:00"], "1": ["08:00", "17:00"], "2": ["08:00", "17:00"], "3": ["08:00", "17:00"], "4": ["08:00", "17:00"],
                 "5": ["08:00", "13:00"]}            # Monday = 0 … Saturday = 5; Sunday closed
# Kenyan public holidays (Public Holidays Act; Eid dates are announced and can be edited in settings)
DEFAULT_HOLIDAYS = ["2026-01-01", "2026-03-20", "2026-04-03", "2026-04-06", "2026-05-01", "2026-05-27", "2026-06-01", "2026-10-10",
                    "2026-10-20", "2026-12-12", "2026-12-25", "2026-12-26", "2027-01-01", "2027-03-10", "2027-03-26", "2027-03-29",
                    "2027-05-01", "2027-05-17", "2027-06-01", "2027-10-10", "2027-10-11", "2027-10-20", "2027-12-12", "2027-12-13",
                    "2027-12-25", "2027-12-27"]


def calendar() -> dict:
    s = (setting("crm") or {}).get("calendar") or {}
    return {"hours": s.get("hours") or DEFAULT_HOURS, "holidays": s.get("holidays") or DEFAULT_HOLIDAYS}


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _window(d: date, cal: dict):
    if d.isoformat() in cal["holidays"]:
        return None
    w = cal["hours"].get(str(d.weekday()))
    if not w:
        return None
    return datetime.combine(d, _t(w[0]), EAT), datetime.combine(d, _t(w[1]), EAT)


def now() -> datetime:
    return datetime.now(timezone.utc)


def minutes_between(a: datetime, b: datetime, clock: str, cal: dict | None = None) -> float:
    """Clock minutes from a to b (0 if b is before a)."""
    if b <= a:
        return 0.0
    if clock != "BUSINESS":
        return (b - a).total_seconds() / 60
    cal = cal or calendar()
    a, b = a.astimezone(EAT), b.astimezone(EAT)
    total, d = 0.0, a.date()
    while d <= b.date():
        w = _window(d, cal)
        if w:
            s, e = max(w[0], a), min(w[1], b)
            if e > s:
                total += (e - s).total_seconds() / 60
        d += timedelta(days=1)
    return total


def add_minutes(a: datetime, mins: float, clock: str, cal: dict | None = None) -> datetime:
    """The moment that is `mins` clock minutes after a."""
    if clock != "BUSINESS":
        return a + timedelta(minutes=mins)
    cal = cal or calendar()
    cur, left = a.astimezone(EAT), float(mins)
    for _ in range(3700):                       # ten years of days at most
        w = _window(cur.date(), cal)
        if w and cur < w[1]:
            start = max(cur, w[0])
            avail = (w[1] - start).total_seconds() / 60
            if left <= avail:
                return (start + timedelta(minutes=left)).astimezone(timezone.utc)
            left -= avail
        cur = datetime.combine(cur.date() + timedelta(days=1), time(0, 0), EAT)
    return cur.astimezone(timezone.utc)


def is_business_day(d: date, cal: dict) -> bool:
    """WASREB business days: Monday to Friday, public holidays excluded (Saturday office hours do not count)."""
    return d.weekday() < 5 and d.isoformat() not in cal["holidays"]


def business_days_between(a: datetime, b: datetime, cal: dict | None = None) -> int:
    cal = cal or calendar()
    n, d = 0, a.astimezone(EAT).date()
    while d < b.astimezone(EAT).date():
        d += timedelta(days=1)
        if is_business_day(d, cal):
            n += 1
    return n


def fmt(mins: float | None) -> str:
    if mins is None:
        return "–"
    mins = int(mins)
    if mins >= 1440 and mins % 1440 == 0:
        return f"{mins // 1440} d"
    if mins >= 60:
        return f"{mins // 60} h" + (f" {mins % 60} min" if mins % 60 else "")
    return f"{mins} min"


def add_business_days(a: datetime, n: int, cal: dict | None = None) -> datetime:
    """End of the n-th business day after a (WASREB's 14-business-day ceiling)."""
    cal = cal or calendar()
    d, left = a.astimezone(EAT).date(), int(n)
    while left > 0:
        d += timedelta(days=1)
        if is_business_day(d, cal):
            left -= 1
    w = _window(d, cal)
    end = w[1] if w else datetime.combine(d, time(17, 0), EAT)
    return end.astimezone(timezone.utc)


def fmt_date(d) -> str:
    """'Thu 4 Dec, 14:30' in East Africa Time, for messages."""
    if not d:
        return ""
    if isinstance(d, str):
        d = datetime.fromisoformat(d)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    d = d.astimezone(EAT)
    return d.strftime("%a %-d %b, %H:%M")
