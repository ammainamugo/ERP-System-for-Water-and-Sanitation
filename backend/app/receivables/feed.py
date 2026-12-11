"""What is waiting in receivables, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("ar_invoice")
def _invoices(ctx):
    return [{"ref": i["inv_no"], "title": f"{'Credit note' if i['kind'] == 'CREDIT_NOTE' else 'Invoice'} {i['inv_no']} to {i['name']}", "amount": float(i["total"]),
             "maker": i["created_by"], "since": i["created_at"], "path": f"/finance/receivables?tab=invoices&i={i['inv_no']}", "detail": i["description"]}
            for i in db.fetch_all("SELECT i.*, x.name FROM ar_invoices i JOIN ar_debtors x ON x.id=i.debtor_id WHERE i.status='SUBMITTED'")]


@provider("staff_advance")
def _advances(ctx):
    return [{"ref": a["adv_no"], "title": f"{a['kind'].title()} {a['adv_no']} to {a['name']}: {a['months']} month(s)", "amount": float(a["principal"]),
             "maker": a["requested_by"], "excluded": [a["staff_username"]], "since": a["requested_at"], "path": "/finance/receivables?tab=staff", "detail": a["purpose"]}
            for a in db.fetch_all("SELECT a.*, x.name, x.staff_username FROM ar_advances a JOIN ar_debtors x ON x.id=a.debtor_id WHERE a.status='REQUESTED'")]
