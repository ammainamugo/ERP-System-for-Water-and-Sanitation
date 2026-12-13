"""What waits in the fleet, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("fleet_ticket")
def _tickets(ctx):
    return [{"ref": r["no"], "title": f"Trip {r['no']}: {r['purpose']}", "amount": None, "maker": r["requested_by"], "since": r["created_at"],
             "path": f"/fleet?tab=tickets&t={r['id']}", "detail": f"{r['target_kind'].lower()} {r['target']}" + (f" · to {r['destination']}" if r["destination"] else "")}
            for r in db.fetch_all("SELECT * FROM fleet_tickets WHERE status='REQUESTED'")]


@provider("fleet_allocation")
def _alloc(ctx):
    return [{"ref": r["run_no"], "title": f"Vehicle costs per km, {r['period']:%B %Y}", "amount": float(r["total"]), "maker": r["created_by"],
             "since": r["created_at"], "path": "/fleet?tab=costs", "detail": None}
            for r in db.fetch_all("SELECT * FROM fleet_alloc_runs WHERE status='DRAFT'")]
