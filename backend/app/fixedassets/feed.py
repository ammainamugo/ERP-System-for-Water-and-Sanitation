"""What is waiting in the fixed asset register, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider

_LABEL = {"REVALUE": "Revaluation", "IMPAIR": "Impairment", "DISPOSE": "Disposal"}


@provider("fa_dep_run")
def _runs(ctx):
    return [{"ref": r["run_no"], "title": f"Depreciation {r['period']:%B %Y}: {r['assets']} assets", "amount": float(r["total"]), "maker": r["created_by"],
             "since": r["created_at"], "path": "/finance/fixed-assets?tab=depreciation", "detail": None}
            for r in db.fetch_all("SELECT * FROM fa_dep_runs WHERE status='DRAFT'")]


def _reqs(kind: str):
    return [{"ref": r["req_no"], "title": f"{_LABEL[kind]} of {r['asset_no']} {r['name']}", "amount": float(abs(float((r["body"].get("preview") or {}).get("carrying") or 0))),
             "maker": r["created_by"], "since": r["created_at"], "path": f"/finance/fixed-assets?tab=changes&r={r['req_no']}",
             "detail": r["body"].get("reason") or r["body"].get("valuer")}
            for r in db.fetch_all("""SELECT q.*, a.asset_no, a.name FROM fa_requests q JOIN fa_assets a ON a.id=q.asset_id
                                     WHERE q.status='SUBMITTED' AND q.kind=%s""", (kind,))]


@provider("fa_revaluation")
def _rev(ctx):
    return _reqs("REVALUE")


@provider("fa_impairment")
def _imp(ctx):
    return _reqs("IMPAIR")


@provider("fa_disposal")
def _dsp(ctx):
    return _reqs("DISPOSE")
