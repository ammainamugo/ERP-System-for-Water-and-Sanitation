"""The ERP ledger (gl_postings) read the way the PSASB statements read Business Central's uploads (v4.18).

Same functions as gl.ledger (accounts, months_loaded, month_amounts, closing, opening), so ifrs.compute can build the
statements from either source. Amounts are signed debit +. Reversals are postings too, so a replaced month nets out.

Opening balances posted by an OPENING journal (event OPENING_BALANCE) sit in the first month of the year but are opening
balances, not the year's movement: they count in opening() and closing(), never in month_amounts(), so the cash flow and the
income statement are not distorted by them.
"""
from __future__ import annotations

from collections import defaultdict

from .. import db
from ..perf import periods
from . import ledger

OPENING_EVENT = "OPENING_BALANCE"


def accounts():
    return ledger.accounts()


def months_loaded(fy: int) -> dict:
    ms = periods.months(fy)
    out = {}
    for r in db.fetch_all("SELECT DISTINCT period FROM gl_postings WHERE period BETWEEN %s AND %s AND event_type <> %s",
                          (ms[0], ms[-1], OPENING_EVENT)):
        out[periods.month_index(r["period"])] = "actual"
    return out


def month_amounts(fy: int, upto: int = 11) -> dict:
    ms = periods.months(fy)
    have = months_loaded(fy)
    out = defaultdict(lambda: [None] * 12)
    for r in db.fetch_all("""SELECT l.account_no, p.period, sum(l.debit - l.credit) s FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                             WHERE p.period BETWEEN %s AND %s AND p.event_type <> %s GROUP BY 1, 2""", (ms[0], ms[upto], OPENING_EVENT)):
        out[r["account_no"]][periods.month_index(r["period"])] = float(r["s"])
    for v in out.values():
        for m in have:
            if m <= upto and v[m] is None:
                v[m] = 0.0
    return out


def opening(fy: int) -> dict:
    ms = periods.months(fy)
    return {r["account_no"]: float(r["s"]) for r in db.fetch_all(
        """SELECT l.account_no, sum(l.debit - l.credit) s FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
           WHERE p.period < %s OR (p.period BETWEEN %s AND %s AND p.event_type = %s) GROUP BY 1""", (ms[0], ms[0], ms[-1], OPENING_EVENT))}


def closing(fy: int, upto: int = 11) -> dict:
    ms = periods.months(fy)
    return {r["account_no"]: float(r["s"]) for r in db.fetch_all(
        """SELECT l.account_no, sum(l.debit - l.credit) s FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
           WHERE p.period <= %s GROUP BY 1""", (ms[upto],))}
