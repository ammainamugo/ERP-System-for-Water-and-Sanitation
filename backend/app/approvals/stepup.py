"""Step-up confirmation for high-value approvals (v4.19): the approver re-enters their password and may then approve items
above the chain's step-up amount for a few minutes. The password is checked by the auth package (POST /api/auth/step-up)."""
from __future__ import annotations

from fastapi import HTTPException

from .. import db

MINUTES = 5


def grant(username: str, minutes: int = MINUTES):
    db.execute("""INSERT INTO approval_stepups (username, until) VALUES (lower(%s), now() + make_interval(mins => %s))
                  ON CONFLICT (username) DO UPDATE SET until=EXCLUDED.until, at=now()""", (username, int(minutes)))
    db.execute("INSERT INTO approval_log (kind, ref, action, by_user, detail) VALUES ('step_up', NULL, 'STEP_UP', %s, %s)",
               (username, f'{{"minutes": {int(minutes)}}}'))


def valid(username: str) -> bool:
    return bool(db.fetch_one("SELECT 1 FROM approval_stepups WHERE username=lower(%s) AND until > now()", (username,)))


def clear(username: str):
    db.execute("DELETE FROM approval_stepups WHERE username=lower(%s)", (username,))


def require(username: str, what: str, amount: float | None, step_from: float | None):
    if not valid(username):
        raise HTTPException(428, {"code": "STEP_UP", "message":
                                  f"{what} of KES {amount:,.2f} is above KES {step_from:,.2f}: confirm your password to approve it",
                                  "minutes": MINUTES})
