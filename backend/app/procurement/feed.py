"""Procurement decisions waiting, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("proc_plan")
def _plans(ctx):
    return [{"ref": f"PLAN-{r['fy']}", "title": f"Procurement plan FY {r['fy']}/{str(r['fy'] + 1)[2:]}" + (f" (amendment {r['version']})" if r["version"] else ""),
             "amount": float(r["total"] or 0), "maker": r["submitted_by"], "since": r["submitted_at"], "path": "/procurement?tab=plan", "detail": None}
            for r in db.fetch_all("""SELECT p.*, (SELECT sum(estimate) FROM proc_plan_lines l WHERE l.plan_id=p.id AND l.status='PROPOSED') total
                                     FROM proc_plans p WHERE p.status='SUBMITTED'""")]


@provider("proc_award")
def _awards(ctx):
    return [{"ref": r["tender_no"], "title": f"Award {r['tender_no']}: {r['title']} to {r['name']}", "amount": float(r["amount"] or 0), "maker": r["opinion_by"] or r["created_by"],
             "since": r["opinion_at"], "path": f"/procurement?tab=tenders&t={r['id']}", "detail": None if r["opinion_concurs"] is not False else "the professional opinion does not concur"}
            for r in db.fetch_all("""SELECT t.*, b.amount, s.name FROM proc_tenders t JOIN proc_bids b ON b.id=t.recommended_bid JOIN ap_suppliers s ON s.id=b.supplier_id
                                     WHERE t.status='OPINION'""")]


@provider("proc_variation")
def _vars(ctx):
    return [{"ref": r["var_no"], "title": f"Variation {r['var_no']} on {r['contract_no']}: {r['title']}", "amount": float(abs(r["amount"])), "maker": r["created_by"],
             "since": r["created_at"], "path": f"/procurement?tab=contracts&c={r['contract_no']}", "detail": r["reason"]}
            for r in db.fetch_all("""SELECT v.*, k.contract_no, k.title FROM proc_variations v JOIN proc_contracts k ON k.id=v.contract_id WHERE v.status='SUBMITTED'""")]
