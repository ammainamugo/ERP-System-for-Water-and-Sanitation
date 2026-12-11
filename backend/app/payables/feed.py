"""What is waiting in payables, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("supplier_bank")
def _bank(ctx):
    return [{"ref": s["code"], "title": f"Payment details of {s['name']} ({(s['pending_bank'] or {}).get('method', '').lower()})", "maker": s["pending_by"],
             "since": s["pending_at"], "path": f"/finance/payables?tab=suppliers&s={s['code']}"}
            for s in db.fetch_all("SELECT * FROM ap_suppliers WHERE pending_bank IS NOT NULL")]


@provider("purchase_order")
def _orders(ctx):
    return [{"ref": o["po_no"], "title": f"Order {o['po_no']} to {o['name']}", "amount": float(o["total"]), "maker": o["created_by"], "since": o["created_at"],
             "path": f"/finance/payables?tab=orders&o={o['po_no']}"}
            for o in db.fetch_all("SELECT o.*, s.name FROM ap_orders o JOIN ap_suppliers s ON s.id=o.supplier_id WHERE o.status='SUBMITTED'")]


@provider("ap_invoice")
def _invoices(ctx):
    return [{"ref": i["inv_no"], "title": f"Invoice {i['supplier_ref']} from {i['name']}" + ("" if i["etims_status"] in ("VALID", "EXEMPT") else " (eTIMS not valid)"),
             "amount": float(i["total"]), "maker": i["created_by"], "since": i["created_at"], "path": f"/finance/payables?tab=invoices&i={i['inv_no']}"}
            for i in db.fetch_all("SELECT i.*, s.name FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id WHERE i.status='SUBMITTED'")]


@provider("payment_voucher")
def _vouchers(ctx):
    return [{"ref": v["voucher_no"], "title": f"Payment voucher {v['voucher_no']} to {v['name']}", "amount": float(v["net"]), "maker": v["prepared_by"],
             "since": v["prepared_at"], "path": f"/finance/payables?tab=vouchers&v={v['voucher_no']}"}
            for v in db.fetch_all("SELECT v.*, s.name FROM ap_vouchers v JOIN ap_suppliers s ON s.id=v.supplier_id WHERE v.status='SUBMITTED'")]


@provider("payment_run")
def _runs(ctx):
    return [{"ref": r["run_no"], "title": f"Payment run {r['run_no']}: {r['count']} payments on {r['pay_date']:%d %b}", "amount": float(r["total"]),
             "maker": r["created_by"], "since": r["created_at"], "path": f"/finance/payables?tab=runs&r={r['run_no']}"}
            for r in db.fetch_all("SELECT * FROM ap_runs WHERE status='SUBMITTED'")]
