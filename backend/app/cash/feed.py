"""What is waiting for approval in the treasury, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("cash_recon")
def _recons(ctx):
    return [{"ref": r["id"], "title": f"Reconciliation {r['code']} at {r['as_at']:%d %b %Y}" + (f" — difference {float(r['difference']):,.2f}" if r["difference"] else ""),
             "amount": abs(float(r["difference"] or 0)), "maker": r["prepared_by"], "since": r["prepared_at"], "path": f"/finance/cash?tab=recons&r={r['id']}"}
            for r in db.fetch_all("""SELECT r.id, r.as_at, r.difference, r.prepared_by, r.prepared_at, a.code FROM cash_recons r
                                     JOIN cash_accounts a ON a.id=r.account_id WHERE r.status='SUBMITTED'""")]


@provider("cash_transfer")
def _transfers(ctx):
    return [{"ref": t["transfer_no"], "title": f"Transfer {t['transfer_no']}: {t['f']} → {t['o']}", "amount": float(t["amount"]),
             "maker": t["requested_by"], "since": t["requested_at"], "path": "/finance/cash?tab=transfers", "detail": t["reason"]}
            for t in db.fetch_all("""SELECT t.*, f.code f, o.code o FROM cash_transfers t JOIN cash_accounts f ON f.id=t.from_account
                                     JOIN cash_accounts o ON o.id=t.to_account WHERE t.status='REQUESTED'""")]


@provider("petty_cash")
def _petty(ctx):
    return [{"ref": v["voucher_no"], "title": f"Petty cash {v['voucher_no']} ({v['code']}): {v['payee']}", "amount": float(v["total"]),
             "maker": v["requested_by"], "excluded": [v["custodian"]] if v["custodian"] else [], "since": v["requested_at"],
             "path": f"/finance/cash?tab=petty&v={v['voucher_no']}"}
            for v in db.fetch_all("""SELECT v.*, a.code, a.custodian FROM cash_petty_vouchers v JOIN cash_accounts a ON a.id=v.account_id
                                     WHERE v.status='SUBMITTED'""")]


@provider("imprest")
def _imprests(ctx):
    return [{"ref": i["imprest_no"], "title": f"Imprest {i['imprest_no']} for {i['holder']}", "amount": float(i["amount"]), "maker": i["holder"],
             "since": i["requested_at"], "path": f"/finance/cash?tab=imprests&i={i['imprest_no']}", "detail": i["purpose"][:160]}
            for i in db.fetch_all("SELECT * FROM cash_imprests WHERE status='REQUESTED'")]


@provider("imprest_surrender")
def _surrenders(ctx):
    return [{"ref": i["imprest_no"], "title": f"Imprest {i['imprest_no']} surrendered by {i['holder']}", "amount": float(i["amount"]),
             "maker": i["holder"], "since": i["surrendered_at"], "path": f"/finance/cash?tab=imprests&i={i['imprest_no']}"}
            for i in db.fetch_all("SELECT * FROM cash_imprests WHERE status='SURRENDER_SUBMITTED'")]
