"""What waits in people, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("hr_change")
def _changes(ctx):
    return [{"ref": r["no"], "title": f"{'Bank details' if r['kind'] == 'BANK' else 'Details'} change: {r['full_name']}", "amount": None,
             "maker": r["requested_by"], "since": r["requested_at"], "path": "/people?tab=changes", "detail": r["staff_no"]}
            for r in db.fetch_all("""SELECT h.*, e.full_name, e.staff_no FROM hr_changes h JOIN hr_employees e ON e.id=h.employee_id WHERE h.status='PENDING'""")]


@provider("leave")
def _leave(ctx):
    return [{"ref": r["no"], "title": f"{r['name']}: {r['full_name']}, {r['days']:g} day(s)", "amount": None, "maker": r["requested_by"],
             "since": r["requested_at"], "path": "/people?tab=leave", "detail": f"{r['starts_on']:%d %b} – {r['ends_on']:%d %b %Y}" + (f" · {r['warning']}" if r["warning"] else "")}
            for r in db.fetch_all("""SELECT l.*, e.full_name, t.name FROM leave_requests l JOIN hr_employees e ON e.id=l.employee_id JOIN leave_types t ON t.code=l.type
                                     WHERE l.status='REQUESTED'""")]


@provider("payroll")
def _payroll(ctx):
    return [{"ref": r["run_no"], "title": f"Payroll {r['period']:%B %Y} ({r['employees']} staff)", "amount": float(r["gross"]), "maker": r["prepared_by"],
             "since": r["prepared_at"], "path": "/people?tab=payroll", "detail": f"net KES {float(r['net']):,.2f}"}
            for r in db.fetch_all("SELECT * FROM pay_runs WHERE status='DRAFT'")]


@provider("stat_rate")
def _rates(ctx):
    return [{"ref": str(r["id"]), "title": f"Statutory rate {r['code']} from {r['effective_from']:%d %b %Y}", "amount": None, "maker": r["proposed_by"],
             "since": r["proposed_at"], "path": "/people?tab=rates", "detail": r["source"]}
            for r in db.fetch_all("SELECT * FROM stat_rates WHERE status='PROPOSED'")]
