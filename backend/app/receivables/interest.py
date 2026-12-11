"""Interest on overdue debts, only where the contract allows it (a rate and the clause on the debtor).

For a month, each of the debtor's invoices that is past its due date plus the grace days earns simple interest for the days of the
month it was overdue, on what was outstanding on each of those days (receipts dated in the month reduce it from their date). The
month's interest becomes one interest note (posted at once: Dr the debtor, Cr interest income), at most one per debtor and month.
Interest is not charged on interest.
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import HTTPException

from .. import db
from ..hub import core as hub
from . import common as C
from . import invoices as I


def compute(debtor: dict, month: date) -> tuple[C.Decimal, list[dict]]:
    m0 = C.month1(month)
    m1 = C.add_months(m0, 1) - timedelta(days=1)
    rate = C.d(debtor["interest_rate"] or 0)
    if not rate:
        return C.d(0), []
    out, total = [], C.d(0)
    for i in db.fetch_all("""SELECT id, inv_no, total, due_date FROM ar_invoices WHERE debtor_id=%s AND kind='INVOICE' AND status IN ('APPROVED','PARTLY_PAID','PAID')
                             AND due_date + %s < %s""", (debtor["id"], debtor["interest_grace"], m1)):
        start = max(m0, i["due_date"] + timedelta(days=debtor["interest_grace"] + 1))
        allocs = db.fetch_all("SELECT alloc_date, amount FROM ar_allocations WHERE invoice_id=%s AND status='ACTIVE' ORDER BY alloc_date", (i["id"],))
        amt, days = C.Decimal(0), 0
        d = start
        while d <= m1:
            owed = C.d(i["total"]) - sum((C.d(a["amount"]) for a in allocs if a["alloc_date"] <= d), C.d(0))
            if owed > 0:
                amt += owed * rate / 100 / 365
                days += 1
            d += timedelta(days=1)
        amt = C.d(amt)
        if amt > 0:
            out.append({"inv_no": i["inv_no"], "days": days, "interest": float(amt)})
            total += amt
    return total, out


def run(month, by) -> dict:
    by = C.user(by)
    m0 = C.month1(month)
    if C.add_months(m0, 1) > date.today():
        raise HTTPException(400, "Interest for a month is charged once the month is over")
    made = []
    for x in db.fetch_all("SELECT * FROM ar_debtors WHERE interest_rate > 0 AND status <> 'INACTIVE'"):
        if db.fetch_one("SELECT 1 FROM ar_interest_runs WHERE month=%s AND debtor_id=%s", (m0, x["id"])):
            continue
        total, detail = compute(x, m0)
        if total <= 0:
            continue
        end = C.add_months(m0, 1) - timedelta(days=1)
        inv = I.create({"debtor_id": x["id"], "inv_date": str(end), "due_date": str(end + timedelta(days=x["terms_days"])), "reference": x["interest_basis"],
                        "description": f"Interest on overdue invoices, {m0:%B %Y}, at {C.d(x['interest_rate'])} % a year ({x['interest_basis']})",
                        "lines": [{"item": "OTHER", "description": f"Interest {m0:%b %Y}: " + ", ".join(f"{d['inv_no']} {d['days']}d" for d in detail)[:180],
                                   "qty": 1, "unit_price": float(total), "vat_rate": 0, "account_no": C.setting("interest_account")}]}, by, kind="INTEREST")
        I.approve(inv["id"], by, "interest run", system=True)
        db.execute("INSERT INTO ar_interest_runs (month, debtor_id, invoice_id, amount, detail, created_by) VALUES (%s,%s,%s,%s,%s,%s)",
                   (m0, x["id"], inv["id"], total, __import__("json").dumps(detail), by))
        made.append({"debtor": x["name"], "inv_no": inv["inv_no"], "amount": total})
    return {"month": m0, "notes": made}


@hub.job("ar_interest", 24 * 3600, "Receivables: interest on overdue debts (last month, where contracts allow)")
def _job() -> dict:
    return run(C.add_months(C.month1(date.today()), -1), "system")
