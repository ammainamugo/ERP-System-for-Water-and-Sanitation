"""What is waiting in budget control, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("requisition")
def _requisitions(ctx):
    return [{"ref": r["req_no"], "title": f"Requisition {r['req_no']}: {r['title']}" + (f" ({r['dept']})" if r["dept"] else ""), "amount": float(r["total"]),
             "maker": r["requested_by"], "since": r["submitted_at"], "path": f"/budget/requisitions?r={r['req_no']}"}
            for r in db.fetch_all("SELECT * FROM bc_requisitions WHERE status='SUBMITTED'")]


@provider("budget_override")
def _overrides(ctx):
    return [{"ref": o["override_no"], "title": f"Budget override {o['override_no']}: {o['code']} for {o['source']} {o['source_ref']}", "amount": float(o["amount"]),
             "maker": o["requested_by"], "since": o["requested_at"], "path": "/budget/control?tab=overrides", "detail": o["reason"][:160]}
            for o in db.fetch_all("SELECT * FROM bc_overrides WHERE status='REQUESTED'")]
