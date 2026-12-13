"""What waits in operations, for the one approvals inbox: jobs done and waiting to be closed by a supervisor."""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider


@provider("wo_close")
def _done(ctx):
    return [{"ref": r["no"], "title": f"Close {r['no']}: {r['title']}", "amount": None, "maker": r["assigned_to"], "since": r["done_at"],
             "path": f"/operations?tab=maintenance&wo={r['no']}", "detail": r["findings"]}
            for r in db.fetch_all("SELECT * FROM ops_work_orders WHERE status='DONE'")]
