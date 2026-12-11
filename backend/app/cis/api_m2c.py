"""HTTP endpoints (v4.1): meter to cash — approvals inbox, dashboard, field jobs, bill controls and dispatch, estimated billing,
the invoice register, and billing policy settings under maker-checker."""
from datetime import date

from fastapi import APIRouter, Body, Header, HTTPException

from . import billing as B, changes as CH, m2c as M, screening as SC, series as SR
from .common import need_user

router = APIRouter(prefix="/api/cis", tags=["meter to cash"])


def _p(s: str) -> date:
    try:
        return date.fromisoformat(s[:10] if len(s) >= 10 else s + "-01").replace(day=1)
    except ValueError:
        raise HTTPException(400, f"Bad period {s}") from None


@router.get("/my-approvals")
def my_approvals(x_user: str = Header(None)):
    return M.my_approvals(need_user(x_user))


@router.get("/m2c/dashboard")
def dashboard(period: str):
    return M.dashboard(_p(period))


# ------------------------------------------------------------------ re-reads and verifications
@router.get("/field-jobs")
def jobs(status: str = "OPEN", kind: str = "", assigned: str = "", q: str = "", mine: bool = False, x_user: str = Header(None)):
    return SC.jobs(status, kind, x_user if mine else assigned, q)


@router.post("/field-jobs")
def job_new(body: dict = Body(...), x_user: str = Header(None)):
    """A re-read or verification raised by hand (a customer's special reading, a supervisor's check)."""
    from .. import db
    by = need_user(x_user)
    kind = (body.get("kind") or "REREAD").upper()
    if kind not in ("REREAD", "VERIFY"):
        raise HTTPException(400, "Kind must be REREAD or VERIFY")
    acc = db.fetch_one("SELECT acc_no FROM cis_accounts WHERE acc_no=%s", (body.get("acc_no"),))
    if not acc:
        raise HTTPException(404, "Account not found")
    period = db.fetch_one("SELECT period FROM cis_cycles ORDER BY period DESC LIMIT 1")
    with db.connect() as c:
        jid = SC.create_job(c, kind, acc["acc_no"], period and period["period"], None, body.get("reason") or "requested",
                            (body.get("source") or "SUPERVISOR").upper(), by, None, body.get("ticket_ref"), body.get("assigned_to"))
    inv = None
    if body.get("charge_code") and (body.get("source") or "").upper() == "CUSTOMER":
        from .charges import charge
        ch = charge(body["charge_code"])
        if ch:
            inv = B.create_manual({"acc_nos": [acc["acc_no"]], "lines": [{"bill_type": ch["bill_type"], "charge_code": ch["code"], "qty": 1}],
                                   "note": f"special reading requested (job {jid})"}, by)["invoices"][0]
            db.execute("UPDATE cis_field_jobs SET charge_invoice=%s WHERE id=%s", (inv, jid))
    return {"id": jid, "invoice": inv}


@router.post("/field-jobs/{jid}/assign")
def job_assign(jid: int, body: dict = Body(...), x_user: str = Header(None)):
    return SC.assign_job(jid, body.get("assigned_to"), x_user)


@router.post("/field-jobs/{jid}/complete")
def job_complete(jid: int, body: dict = Body(...), x_user: str = Header(None)):
    return SC.complete_job(jid, body, x_user)


@router.post("/field-jobs/{jid}/cancel")
def job_cancel(jid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return SC.cancel_job(jid, body.get("reason") or "", x_user)


# ------------------------------------------------------------------ bill run: controls, dispatch, estimates
@router.get("/billing/{period}/controls")
def bill_controls(period: str):
    return B.controls(_p(period))


@router.post("/billing/{period}/controls/sign")
def bill_controls_sign(period: str, body: dict = Body(...), x_user: str = Header(None)):
    return B.sign_controls(_p(period), body.get("note") or "", x_user)


@router.post("/billing/{period}/dispatch")
def bill_dispatch(period: str, body: dict = Body(default={}), x_user: str = Header(None)):
    return B.dispatch(_p(period), x_user, not body.get("resend"))


@router.get("/billing/{period}/estimated")
def estimated(period: str, q: str = "", policy: str = ""):
    rows = B.drafts(_p(period), "", q, 2000, estimated=True)
    if policy:
        rows = [r for r in rows if (r.get("policy") or "") == policy]
    pol = {}
    for r in rows:
        k = r.get("policy") or r.get("basis")
        p = pol.setdefault(k, {"policy": k, "n": 0, "m3": 0.0, "kes": 0.0})
        p["n"] += 1
        p["m3"] += float(r.get("m3") or 0)
        p["kes"] += float(r.get("total") or 0)
    return {"rows": rows, "by_policy": list(pol.values())}


# ------------------------------------------------------------------ invoice register and number series
@router.get("/invoice-register")
def register(series: str = "", q: str = ""):
    return SR.register(series, q)


# ------------------------------------------------------------------ billing policy settings (maker-checker)
@router.get("/billing-settings")
def billing_settings():
    from .common import rules
    return {"screening": SC.settings(), "defaults": SC.DEFAULTS, "rules": SC.RULES, "failure_codes": {k: v[0] for k, v in SC.FAILURE_CODES.items()},
            "observations": SC.OBSERVATIONS, "series": SR.current(), "series_labels": SR.SERIES, "pending": CH.pending(),
            "history": CH.history(), "validation": rules(), "verify_outcomes": SC.VERIFY_OUTCOMES}


@router.post("/billing-settings/propose")
def billing_settings_propose(body: dict = Body(...), x_user: str = Header(None)):
    key = body.get("key")
    val = body.get("value") or {}
    if key == "screening":
        val = {**SC.settings(), **val}
    if key == "integrity":
        from .integrity import settings as isx
        cur = isx()
        val = {k: val.get(k, cur[k]) for k in cur}
    if key == "collections":
        from .collections import settings as cs
        cur = cs()
        val = {k: val.get(k, cur[k]) for k in cur}
    return CH.propose(key, val, x_user, body.get("note"))


@router.post("/billing-settings/{cid}/approve")
def billing_settings_approve(cid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return CH.decide(cid, True, x_user, body.get("note"))


@router.post("/billing-settings/{cid}/reject")
def billing_settings_reject(cid: int, body: dict = Body(default={}), x_user: str = Header(None)):
    return CH.decide(cid, False, x_user, body.get("note"))
