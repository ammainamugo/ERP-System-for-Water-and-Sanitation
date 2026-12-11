"""Approval levels for cis approvals (v3.15) — since v4.17 a thin layer over the approvals service (app.approvals).

gated(kind, ref, by, fn, note): with 1 level (the default) fn() runs at once; with N levels the first N-1 approvals are
recorded and the action is carried out by the N-th person; the same person cannot give two levels. The number of levels per
approval is set under Settings → Approvals. Levels and the levels given are stored by the approvals service.
"""
from .. import db
from ..approvals import service as approvals
from ..approvals.registry import LEVELS
from .common import audit

REQUEST_KINDS = ("details_update", "closure", "incident", "add_service", "tariff_review", "connection")
GATES = {k: label for k, (label, _) in LEVELS.items() if k not in REQUEST_KINDS}
DEFAULTS = {k: d for k, (_, d) in LEVELS.items() if d != 1}


# who asked, per gated approval: checked at EVERY level (before v4.17 the check sat inside the final action, so with two or
# more levels the person who asked could give the first level)
MAKERS = {
    "billing": ("SELECT drafted_by m FROM cis_cycles WHERE period=%s::date", "drafted these bills"),
    "invoice_cancel": ("SELECT cancel_requested_by m FROM cis_invoices WHERE invoice_no=%s", "asked for the cancellation"),
    "refund": ("SELECT requested_by m FROM cis_refunds WHERE id=%s::bigint", "requested this refund"),
    "payment_exception": ("SELECT proposed_by m FROM cis_payment_exceptions WHERE id=%s::bigint", "proposed this allocation"),
    "termination": ("SELECT requested_by m FROM cis_terminations WHERE id=%s::bigint", "requested this termination"),
    "meter_job": ("SELECT requested_by m FROM cis_meter_jobs WHERE id=%s::bigint", "requested this meter"),
    "repair": ("SELECT plumber m FROM cis_repairs WHERE repair_no=%s", "recorded this repair"),
}


# the amount at stake, per gated approval (v4.19): picks the amount band and the step-up confirmation
AMOUNTS = {
    "billing": "SELECT coalesce(sum(total),0) a FROM cis_bill_drafts WHERE period=%s::date",
    "invoice_cancel": "SELECT amount a FROM cis_invoices WHERE invoice_no=%s",
    "refund": "SELECT amount a FROM cis_refunds WHERE id=%s::bigint",
    "payment_exception": "SELECT amount a FROM cis_payment_exceptions WHERE id=%s::bigint",
    "exception_close": "SELECT amount a FROM cis_payment_exceptions WHERE id=%s::bigint",
    "termination": "SELECT greatest(coalesce(refund_due,0), coalesce(deposit_held,0)) a FROM cis_terminations WHERE id=%s::bigint",
    "repair": "SELECT total a FROM cis_repairs WHERE repair_no=%s",
}


def amount_of(kind: str, ref):
    sql = AMOUNTS.get(kind)
    if not sql:
        return None
    try:
        r = db.fetch_one(sql, (_ref(kind, ref),))
    except Exception:  # noqa: BLE001 - a malformed reference: the action itself reports it
        return None
    return None if not r or r.get("a") is None else float(r["a"])


def _ref(kind: str, ref) -> str:
    ref = str(ref)
    return (ref[:7] + "-01") if kind == "billing" else ref


def maker_of(kind: str, ref) -> tuple[str | None, str | None]:
    if kind not in MAKERS:
        return None, None
    sql, what = MAKERS[kind]
    try:
        r = db.fetch_one(sql, (_ref(kind, ref),))
    except Exception:  # noqa: BLE001 - a malformed reference: the action itself reports it
        return None, None
    return (r or {}).get("m"), what


def levels(kind: str, amount=None) -> int:
    return approvals.levels(kind, amount)


def gated(kind: str, ref, by, fn, note: str | None = None, maker: str | None = None, what: str | None = None, amount=None):
    """Run fn() when this approval is the last level needed; otherwise record the level and say who is next."""
    if maker is None and what is None:
        maker, what = maker_of(kind, ref)
    if amount is None:
        amount = amount_of(kind, ref)

    def on_level(level, need):
        audit(f"gate:{kind}", str(ref), f"APPROVE_L{level}", {"needed": need, "note": note}, by)
    return approvals.gated(kind, ref, by, fn, note, maker=maker, what=what, on_level=on_level, amount=amount)


def pending(kind: str, ref) -> list:
    return approvals.pending(kind, ref)
