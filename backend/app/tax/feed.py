"""Tax returns waiting for approval, for the one approvals inbox."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("tax_return")
def _returns(ctx):
    return [{"ref": f"{r['obligation']}-{r['period']:%Y-%m}", "title": f"{r['name']} {r['period']:%B %Y}: due {r['due_date']:%d %b}",
             "amount": float(abs(r["amount"] or 0)), "maker": r["prepared_by"], "since": r["prepared_at"], "path": f"/finance/tax?tab=returns&r={r['id']}",
             "detail": "a credit carried forward" if (r["amount"] or 0) < 0 else None}
            for r in db.fetch_all("""SELECT r.*, o.name FROM tax_returns r JOIN tax_obligations o ON o.code=r.obligation WHERE r.status='PREPARED'""")]
