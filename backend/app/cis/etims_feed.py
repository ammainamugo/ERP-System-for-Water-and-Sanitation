"""What the customer system sells, for KRA eTIMS (v4.21).

Three sources, each read from where the last reading stopped and only from the eTIMS go-live date:
  CIS_INVOICE   every invoice (bill run and counter invoices) — a sale; bill runs through the VSCU, counter invoices the OSCU
  CIS_NOTE      approved credit / debit notes — a credit note against the invoice it corrects (the line's invoice, else the
                account's latest invoice on or before the note), or a sale for a debit note
  CIS_CANCEL    cancelled invoices — a credit note for the whole invoice
Each line's item is BILL:<bill type>, mapped in the eTIMS item map.
"""
from __future__ import annotations

from datetime import date

from .. import db
from ..etims import core as etims


def _lines(rows) -> list[dict]:
    return [{"item_key": f"BILL:{r['bill_type']}", "name": r.get("description") or r["bill_type"].replace("_", " ").title(),
             "qty": float(r.get("qty") or 1) if (r.get("qty") or 0) > 0 else 1, "amount": float(r["amount"])} for r in rows if float(r["amount"] or 0) != 0]


def _customer(acc_no: str | None, fallback: str | None) -> tuple[str | None, str | None]:
    if not acc_no:
        return None, fallback
    a = db.fetch_one("SELECT name, kra_pin FROM cis_accounts WHERE acc_no=%s", (acc_no,)) or {}
    return (a.get("kra_pin") or None), (a.get("name") or fallback)


def _invoice_lines(iid: int, kind: str, amount) -> list[dict]:
    ls = db.fetch_all("SELECT bill_type, description, qty, amount FROM cis_invoice_lines WHERE invoice_id=%s ORDER BY line", (iid,))
    return _lines(ls) or [{"item_key": "BILL:WATER" if kind == "PERIODIC" else "BILL:MISCELLANEOUS", "name": "Water bill" if kind == "PERIODIC" else "Invoice",
                           "qty": 1, "amount": float(amount)}]


@etims.source("CIS_INVOICE", "Invoices (bill runs and counter invoices)")
def _invoices(cursor: str | None, start: date, limit: int):
    after = int(cursor or 0)
    rows = db.fetch_all("""SELECT id, invoice_no, acc_no, customer, inv_date, kind, amount FROM cis_invoices
                           WHERE id > %s AND inv_date >= %s ORDER BY id LIMIT %s""", (after, start, limit))
    out = []
    for r in rows:
        pin, name = _customer(r["acc_no"], r["customer"])
        out.append({"ref": r["invoice_no"], "kind": "SALE", "channel": "VSCU" if r["kind"] == "PERIODIC" else "OSCU", "date": r["inv_date"],
                    "acc_no": r["acc_no"], "cust_pin": pin, "cust_name": name, "lines": _invoice_lines(r["id"], r["kind"], r["amount"])})
    return out, str(rows[-1]["id"]) if rows else cursor


@etims.source("CIS_NOTE", "Credit and debit notes")
def _notes(cursor: str | None, start: date, limit: int):
    after = int(cursor or 0)
    rows = db.fetch_all("""SELECT id, adj_no, doc_no, acc_no, kind, total, decided_at FROM cis_adjustments
                           WHERE id > %s AND doc_no IS NOT NULL AND status IN ('APPROVED','REVERSED') AND decided_at::date >= %s
                           ORDER BY id LIMIT %s""", (after, start, limit))
    out = []
    for r in rows:
        ls = db.fetch_all("SELECT bill_type, description, qty, amount, invoice_no FROM cis_adjustment_lines WHERE adj_id=%s ORDER BY line", (r["id"],))
        pin, name = _customer(r["acc_no"], None)
        d = {"ref": r["doc_no"], "kind": "CREDIT_NOTE" if r["kind"] == "CREDIT" else "SALE", "channel": "OSCU", "date": r["decided_at"].date(),
             "acc_no": r["acc_no"], "cust_pin": pin, "cust_name": name,
             "lines": [{**x, "amount": abs(x["amount"])} for x in _lines(ls)] or [{"item_key": "BILL:WATER", "name": "Adjustment", "qty": 1, "amount": float(r["total"])}]}
        if d["kind"] == "CREDIT_NOTE":
            inv = next((x["invoice_no"] for x in ls if x.get("invoice_no")), None)
            if not inv:
                inv = (db.fetch_one("""SELECT invoice_no FROM cis_invoices WHERE acc_no=%s AND inv_date <= %s AND status <> 'CANCELLED'
                                       ORDER BY inv_date DESC, id DESC LIMIT 1""", (r["acc_no"], r["decided_at"].date())) or {}).get("invoice_no")
            d["original"] = ("CIS_INVOICE", inv) if inv else None
        out.append(d)
    return out, str(rows[-1]["id"]) if rows else cursor


@etims.source("CIS_CANCEL", "Cancelled invoices")
def _cancellations(cursor: str | None, start: date, limit: int):
    after = cursor or "1970-01-01T00:00:00+00:00"
    rows = db.fetch_all("""SELECT id, invoice_no, credit_note_no, acc_no, customer, kind, amount, cancelled_at FROM cis_invoices
                           WHERE status='CANCELLED' AND cancelled_at > %s::timestamptz AND inv_date >= %s ORDER BY cancelled_at LIMIT %s""",
                        (after, start, limit))
    out = []
    for r in rows:
        pin, name = _customer(r["acc_no"], r["customer"])
        out.append({"ref": r["credit_note_no"] or f"CANCEL-{r['invoice_no']}", "kind": "CREDIT_NOTE", "channel": "OSCU", "date": r["cancelled_at"].date(),
                    "acc_no": r["acc_no"], "cust_pin": pin, "cust_name": name, "lines": _invoice_lines(r["id"], r["kind"], r["amount"]),
                    "original": ("CIS_INVOICE", r["invoice_no"])})
    return out, rows[-1]["cancelled_at"].isoformat() if rows else cursor


def bill_run(period: date) -> dict:
    """v4.26: the bills of a month's bill run, and where each stands at KRA (signed, in the retry queue, or needing someone)."""
    period = period.replace(day=1)
    refs = [r["invoice_no"] for r in db.fetch_all("SELECT invoice_no FROM cis_invoices WHERE kind='PERIODIC' AND period=%s ORDER BY id", (period,))]
    return {"period": period, "bills": len(refs), **etims.coverage("CIS_INVOICE", refs)}


def latest_bill_run() -> date | None:
    r = db.fetch_one("SELECT max(period) p FROM cis_invoices WHERE kind='PERIODIC'")
    return r["p"] if r else None
