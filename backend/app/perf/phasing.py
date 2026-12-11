"""Daily phasing: how a monthly budget or target is spread over the days of the month.

  calendar   equal amount every day
  workday    equal amount Monday-Friday, nothing at weekends
  month_end  the whole month on the last day (salaries, rent, provisions, depreciation)
  billing    the day-of-month pattern of water billing over the last 12 months
  collection the day-of-month pattern of receipts over the last 12 months
The daily figures always add up exactly to the month.
"""
from datetime import date

from .. import db
from ..analysis import aging
from . import periods

PHASINGS = {"calendar": "Every day equal", "workday": "Working days (Mon-Fri)", "month_end": "Last day of the month",
            "billing": "Billing pattern (history)", "collection": "Collection pattern (history)"}

_hist: dict = {}


def _history(kind: str):
    key = (kind, aging._data_version())
    if key in _hist:
        return _hist[key]
    if kind == "billing":
        sql = ("SELECT extract(day FROM invo_date)::int d, sum(amount) v FROM sales "
               "WHERE bill_type = 'Water Bill' AND invo_date >= (SELECT max(invo_date) FROM sales) - 365 "
               "AND date_trunc('month', invo_date) = period GROUP BY 1")
    else:
        sql = ("SELECT extract(day FROM rcpt_date)::int d, sum(amount) v FROM collections "
               "WHERE rcpt_date >= (SELECT max(rcpt_date) FROM collections) - 365 GROUP BY 1")
    rows = db.fetch_all(sql)
    w = {r["d"]: float(r["v"] or 0) for r in rows}
    _hist.clear() if len(_hist) > 8 else None
    _hist[key] = w
    return w


def weights(phasing: str, month: date) -> dict:
    days = periods.days_in(month)
    if phasing == "month_end":
        raw = {d: (1.0 if d == days[-1] else 0.0) for d in days}
    elif phasing == "workday":
        raw = {d: (1.0 if d.weekday() < 5 else 0.0) for d in days}
    elif phasing in ("billing", "collection"):
        h = _history(phasing)
        raw = {d: max(h.get(d.day, 0.0), 0.0) for d in days}
        if sum(raw.values()) <= 0:
            raw = {d: 1.0 for d in days}
    else:
        raw = {d: 1.0 for d in days}
    tot = sum(raw.values()) or 1.0
    return {d: v / tot for d, v in raw.items()}


def spread(amount, phasing: str, month: date) -> dict:
    if amount is None:
        return {}
    return {d: amount * w for d, w in weights(phasing, month).items()}
