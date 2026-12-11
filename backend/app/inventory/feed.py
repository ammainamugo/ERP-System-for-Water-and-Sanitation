"""What is waiting in the stores, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider
from . import common as C


@provider("inv_count")
def _counts(ctx):
    return [{"ref": r["count_no"], "title": f"Stock take {r['count_no']} of {r['store']}: surplus {float(r['gain'] or 0):,.2f}, shortage {float(r['loss'] or 0):,.2f}",
             "amount": float((r["gain"] or 0) + (r["loss"] or 0)), "maker": r["submitted_by"], "since": r["submitted_at"],
             "path": f"/finance/inventory?tab=counts&c={r['id']}", "detail": r["note"]}
            for r in db.fetch_all("SELECT * FROM inv_counts WHERE status='SUBMITTED'")]


@provider("inv_method")
def _policy(ctx):
    return [{"ref": str(r["fy"]), "title": f"Inventory valuation {r['previous']} → {r['method']} from FY {C.fy_label(r['fy'])}", "amount": None,
             "maker": r["proposed_by"], "since": r["proposed_at"], "path": "/finance/inventory?tab=valuation", "detail": r["reason"]}
            for r in db.fetch_all("SELECT * FROM inv_policy WHERE status='PROPOSED'")]
