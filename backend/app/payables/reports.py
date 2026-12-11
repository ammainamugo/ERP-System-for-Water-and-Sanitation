"""Supplier statements, ageing, what falls due (also the cash-flow forecast's payables), and the monthly withholding returns."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from .. import db
from ..cash import forecast as CF
from . import common as C

BUCKETS = (("not_due", "Not yet due"), ("d30", "1–30 days"), ("d60", "31–60 days"), ("d90", "61–90 days"), ("over90", "Over 90 days"))


def statement(sid: int, d0: date | None = None, d1: date | None = None) -> dict:
    d1 = d1 or date.today()
    d0 = d0 or date(d1.year, 1, 1) - timedelta(days=365)
    rows = db.fetch_all("""SELECT inv_date d, CASE kind WHEN 'INVOICE' THEN 'Invoice' ELSE 'Credit note' END what, supplier_ref ref, inv_no ours,
                                  CASE kind WHEN 'INVOICE' THEN total ELSE -total END amount, due_date
                           FROM ap_invoices WHERE supplier_id=%s AND status IN ('APPROVED','PARTLY_PAID','PAID') AND inv_date <= %s
                           UNION ALL
                           SELECT paid_at::date, 'Payment', pay_ref, voucher_no, -gross, NULL FROM ap_vouchers WHERE supplier_id=%s AND status='PAID' AND paid_at::date <= %s
                           ORDER BY 1, 4""", (sid, d1, sid, d1))
    opening = sum(C.d(r["amount"]) for r in rows if r["d"] < d0)
    bal, out = opening, []
    for r in rows:
        if r["d"] < d0:
            continue
        bal += C.d(r["amount"])
        out.append({**r, "balance": bal})
    return {"from": d0, "to": d1, "opening": opening, "lines": out, "closing": bal}


def ageing(as_at: date | None = None) -> dict:
    as_at = as_at or date.today()
    rows = db.fetch_all("""SELECT s.id, s.code, s.name, i.due_date, CASE i.kind WHEN 'INVOICE' THEN 1 ELSE -1 END * (i.total - i.paid) left
                           FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id WHERE i.status IN ('APPROVED','PARTLY_PAID') AND i.inv_date <= %s""", (as_at,))
    sup: dict = {}
    for r in rows:
        days = (as_at - r["due_date"]).days
        b = "not_due" if days <= 0 else "d30" if days <= 30 else "d60" if days <= 60 else "d90" if days <= 90 else "over90"
        x = sup.setdefault(r["id"], {"supplier_id": r["id"], "code": r["code"], "name": r["name"], **{k: C.d(0) for k, _ in BUCKETS}, "total": C.d(0)})
        x[b] += C.d(r["left"])
        x["total"] += C.d(r["left"])
    rows = sorted(sup.values(), key=lambda x: -x["total"])
    return {"as_at": as_at, "buckets": BUCKETS, "suppliers": rows, "total": {k: sum((x[k] for x in rows), C.d(0)) for k, _ in BUCKETS + (("total", ""),)}}


def due(by: date) -> list[dict]:
    return db.fetch_all("""SELECT i.id, i.inv_no, i.supplier_ref, i.due_date, i.total - i.paid outstanding, s.name supplier_name, s.id supplier_id, i.etims_status, i.hold
                           FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id WHERE i.status IN ('APPROVED','PARTLY_PAID') AND i.kind='INVOICE' AND i.due_date <= %s
                           ORDER BY i.due_date""", (by,))


@CF.source("payables", "Supplier invoices due (approved)")
def _forecast(d0: date, d1: date) -> list[dict]:
    rows = db.fetch_all("""SELECT greatest(due_date, current_date) d, sum(CASE kind WHEN 'INVOICE' THEN 1 ELSE -1 END * (total - paid)) s FROM ap_invoices
                           WHERE status IN ('APPROVED','PARTLY_PAID') AND greatest(due_date, current_date) BETWEEN %s AND %s GROUP BY 1""", (d0, d1))
    out = [{"date": r["d"], "amount": -float(r["s"]), "label": "Supplier invoices due", "category": "SUPPLIERS"} for r in rows if float(r["s"]) > 0]
    return out


def wht_return(month: date, kind: str = "WHT") -> dict:
    """The month's withholding (or withholding VAT) by supplier, for the iTax return, and as the CSV to load."""
    m0 = month.replace(day=1)
    rows = db.fetch_all("""SELECT c.cert_no, c.kind, c.taxable, c.rate, c.amount, c.created_at::date d, s.pin, s.name, v.voucher_no, c.filed_ref
                           FROM ap_wht_certs c JOIN ap_suppliers s ON s.id=c.supplier_id JOIN ap_vouchers v ON v.id=c.voucher_id
                           WHERE c.period=%s AND c.kind=%s ORDER BY s.name""", (m0, kind))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["PIN of withholdee", "Name", "Certificate", "Date of payment", "Taxable amount", "Rate (%)", "Tax withheld", "Voucher"])
    for r in rows:
        w.writerow([r["pin"] or "", r["name"], r["cert_no"], r["d"], f"{C.d(r['taxable']):.2f}", f"{C.d(r['rate']):.2f}", f"{C.d(r['amount']):.2f}", r["voucher_no"]])
    return {"month": m0, "kind": kind, "rows": rows, "total": sum((C.d(r["amount"]) for r in rows), C.d(0)), "csv": buf.getvalue(),
            "due": (m0 + timedelta(days=32)).replace(day=20)}


def purchase_register(d0: date, d1: date) -> list[dict]:
    """v4.26: approved supplier invoices and credit notes dated in the range, for the VAT return: taxable value and VAT by rate
    (16 % standard, 8 % reduced, 0 % zero-rated or exempt). Input VAT is claimable only on an invoice KRA signed (eTIMS VALID)."""
    rows = db.fetch_all("""SELECT i.id, i.inv_no, i.kind, i.supplier_ref, i.inv_date, i.etims_no, i.etims_status, i.lines, i.subtotal, i.vat, i.total,
                                  i.status, s.pin, s.name, o.etims_no orig_etims, o.inv_date orig_date
                           FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id
                           LEFT JOIN LATERAL (SELECT etims_no, inv_date FROM ap_invoices x WHERE x.supplier_id=i.supplier_id AND x.kind='INVOICE'
                                              AND i.kind='CREDIT_NOTE' AND x.po_id IS NOT DISTINCT FROM i.po_id ORDER BY x.inv_date DESC LIMIT 1) o ON TRUE
                           WHERE i.status IN ('APPROVED','PARTLY_PAID','PAID') AND i.inv_date BETWEEN %s AND %s ORDER BY i.inv_date, i.inv_no""", (d0, d1))
    out = []
    for r in rows:
        sign = -1 if r["kind"] == "CREDIT_NOTE" else 1
        by = {"16": C.d(0), "8": C.d(0), "0": C.d(0)}
        vat = {"16": C.d(0), "8": C.d(0), "0": C.d(0)}
        for ln in r.pop("lines") or []:
            rate = str(int(float(ln.get("vat_rate") or 0)))
            k = rate if rate in by else "16"
            net = C.d(C.d(ln["qty"]) * C.d(ln["unit_price"]))
            by[k] += net
            vat[k] += C.vat_of(net, ln.get("vat_rate"))
        r.update({"taxable_16": by["16"] * sign, "vat_16": vat["16"] * sign, "taxable_8": by["8"] * sign, "vat_8": vat["8"] * sign,
                  "taxable_0": by["0"] * sign, "claimable": r["etims_status"] in ("VALID",) or (r["kind"] == "CREDIT_NOTE"),
                  "vat": C.d(r["vat"]) * sign, "total": C.d(r["total"]) * sign})
        out.append(r)
    return out


def wht_certificates(d0: date, d1: date) -> list[dict]:
    """v4.26: the withholding certificates issued in the range (WHT and WHVAT), with their PDF in the document library."""
    return db.fetch_all("""SELECT c.cert_no, c.kind, c.taxable, c.rate, c.amount, c.period, c.created_at::date issued_on, c.dms_id, c.filed_ref,
                                  s.pin, s.name, v.voucher_no
                           FROM ap_wht_certs c JOIN ap_suppliers s ON s.id=c.supplier_id JOIN ap_vouchers v ON v.id=c.voucher_id
                           WHERE c.period BETWEEN %s AND %s ORDER BY c.kind, s.name""", (d0.replace(day=1), d1))


def record_filed(cert_no: str, ref: str) -> int:
    """v4.26: the iTax certificate / acknowledgement number once the withholding return is filed."""
    return db.execute("UPDATE ap_wht_certs SET filed_ref=%s WHERE cert_no=%s", (ref, cert_no))


def overview() -> dict:
    a = ageing()
    nx = date.today() + timedelta(days=7)
    return {"ageing": a, "due_week": due(nx),
            "counts": db.fetch_one("""SELECT count(*) FILTER (WHERE status='SUBMITTED') invoices_waiting, count(*) FILTER (WHERE status IN ('DRAFT','SUBMITTED') AND etims_status NOT IN ('VALID','EXEMPT')) etims_missing,
                                             count(*) FILTER (WHERE match_status='VARIANCE' AND status NOT IN ('CANCELLED','REJECTED')) variances FROM ap_invoices"""),
            "vouchers": db.fetch_one("SELECT count(*) FILTER (WHERE status='SUBMITTED') waiting, count(*) FILTER (WHERE status='APPROVED') to_run, coalesce(sum(net) FILTER (WHERE status='APPROVED'),0) to_run_amount, count(*) FILTER (WHERE status='FAILED') failed FROM ap_vouchers"),
            "orders": db.fetch_one("SELECT count(*) FILTER (WHERE status='SUBMITTED') waiting, count(*) FILTER (WHERE status IN ('APPROVED','PARTLY_RECEIVED')) open FROM ap_orders"),
            "suppliers": db.fetch_one("SELECT count(*) n, count(*) FILTER (WHERE pending_bank IS NOT NULL) pending_bank FROM ap_suppliers WHERE status <> 'INACTIVE'"),
            "runs": db.fetch_one("SELECT count(*) FILTER (WHERE status IN ('DRAFT','SUBMITTED')) open FROM ap_runs")}
