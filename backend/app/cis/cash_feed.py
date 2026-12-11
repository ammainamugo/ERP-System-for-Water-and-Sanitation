"""The customer system's side of cash and bank (v4.22): its receipts for the cash book, posting a receipt when the cash office
identifies money on the statement, and expected collections for the 13-week forecast."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .. import db, refdata
from ..cash import book as cash_book
from ..cash import forecast as cash_forecast
from . import recon


@cash_book.receipts_source
def _receipts(channel: str, d0: date, d1: date) -> list[dict]:
    """Every receipt of the channel (the system's own, the old system's file, and the counters' bankings), one per reference."""
    return [r for r in recon.system_receipts(channel, d0, d1, pad=0) if r["in_period"]]


@cash_book.receipt_maker
def _post(channel: str, ref: str, amount: float, payer, acc_no: str, on: date, raw: dict) -> dict:
    """A receipt for money the cash office identified. The account is checked first, so money that cannot be placed stays with the
    cash office (suspense) instead of opening a payment exception here as well."""
    from .integrity import ingest, resolve
    t, _ = resolve(acc_no, None)
    if not t or not t.get("acc_no"):
        return {"status": "UNKNOWN_ACCOUNT", "message": f"no account {acc_no}"}
    if refdata.status(t.get("status") or "").get("grp") == "CLOSED":
        return {"status": "CLOSED_ACCOUNT", "message": f"account {t['acc_no']} is closed"}
    res = ingest(channel, ref, amount, None, payer, t["acc_no"], datetime.combine(on, datetime.min.time()), raw, source="RECONCILIATION")
    if res.get("duplicate"):
        return {"status": "DUPLICATE", "message": f"reference {ref} is already receipted ({res.get('receipt_no')})", "receipt_no": res.get("receipt_no")}
    return res


@cash_forecast.source("collections", "Customer collections (last 13 weeks' pattern)")
def _collections(d0: date, d1: date) -> list[dict]:
    """Each future day: the average day of the last 91 days, shaped by when in the month customers pay (the weeks after payday
    collect more than the middle of the month)."""
    since = date.today() - timedelta(days=91)
    rows = db.fetch_all("""SELECT paid_at::date d, sum(amount) s FROM cis_payments WHERE status='POSTED' AND amount > 0
                           AND paid_at::date >= %s AND paid_at::date < current_date GROUP BY 1""", (since,))
    if not rows:
        return []
    total = sum(float(r["s"]) for r in rows)
    daily = total / 91
    bucket = lambda d: min((d.day - 1) // 7, 3)                                      # noqa: E731  days 1–7, 8–14, 15–21, 22–end
    days_in: dict[int, int] = {}
    d = since
    while d < date.today():
        days_in[bucket(d)] = days_in.get(bucket(d), 0) + 1
        d += timedelta(days=1)
    got: dict[int, float] = {}
    for r in rows:
        got[bucket(r["d"])] = got.get(bucket(r["d"]), 0) + float(r["s"])
    # shaped by the week of the month, but only halfway (a quiet fortnight in the sample is not a promise of none), and only with
    # enough receipt days to learn from
    raw = {b: (got.get(b, 0) / days_in[b]) / daily if daily and days_in.get(b) else 1 for b in range(4)}
    factor = {b: 0.5 + 0.5 * raw[b] for b in range(4)} if len(rows) >= 30 else {b: 1 for b in range(4)}
    out = []
    d = max(d0, date.today())
    while d <= d1:
        out.append({"date": d, "amount": round(daily * factor.get(bucket(d), 1), 2), "label": "Customer collections (expected)",
                    "category": "COLLECTIONS"})
        d += timedelta(days=1)
    return out
