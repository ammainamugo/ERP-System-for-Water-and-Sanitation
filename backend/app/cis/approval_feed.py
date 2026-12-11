"""What is waiting for approval in the customer and billing system, for the one approvals inbox (v4.19).

One provider per approval in the register (app.approvals.registry). Each returns the items waiting, whoever may decide them;
the inbox engine applies the common rules (right, maker, levels given, roles, delegation). Flows with their own level matrices
(readings, integrity cases, arrangements, new connections) apply them here and mark the items "checked".
"""
from __future__ import annotations

from .. import db
from ..approvals.inbox import provider
from ..approvals.service import pending


def _given(entity: str, ref) -> list[str]:
    return [r["by_user"] for r in db.fetch_all(
        "SELECT by_user FROM cis_approvals WHERE entity=%s AND ref=%s AND decision='APPROVED' ORDER BY level", (entity, str(ref)))]


def _can(ctx: dict, module: str, action: str = "approve") -> bool:
    return action in ((ctx["rights"] or {}).get(module) or [])


# ------------------------------------------------------------------------------------------------ billing
@provider("billing")
def _billing(ctx):
    out = []
    for c in db.fetch_all("""SELECT c.period, c.drafted_by, c.drafted_at, (SELECT coalesce(sum(total),0) FROM cis_bill_drafts d WHERE d.period=c.period) total,
                                    (SELECT count(*) FROM cis_bill_drafts d WHERE d.period=c.period AND d.total > 0) bills
                             FROM cis_cycles c WHERE c.status='DRAFT' ORDER BY c.period"""):
        ref = c["period"].isoformat()[:7]
        given = [r["by_user"] for r in pending("billing", ref) + pending("billing", c["period"].isoformat())]
        out.append({"ref": ref, "title": f"Bill run {c['period']:%B %Y}: {c['bills']:,} bills", "amount": float(c["total"] or 0),
                    "maker": c["drafted_by"], "since": c["drafted_at"], "path": "/cis/billing", "level": len(given) + 1, "given_by": given})
    return out


@provider("invoice_cancel")
def _invoice_cancel(ctx):
    return [{"ref": i["invoice_no"], "title": f"Cancel invoice {i['invoice_no']} ({i['acc_no']})", "amount": float(i["amount"]),
             "maker": i["cancel_requested_by"], "since": i["cancel_requested_at"], "path": f"/cis/invoices?q={i['invoice_no']}",
             "detail": i["cancel_reason"]}
            for i in db.fetch_all("""SELECT invoice_no, acc_no, amount, cancel_reason, cancel_requested_by, cancel_requested_at FROM cis_invoices
                                     WHERE status='CANCEL_PENDING' ORDER BY cancel_requested_at""")]


@provider("adjustment")
def _adjustment(ctx):
    out = []
    for a in db.fetch_all("""SELECT id, adj_no, acc_no, kind, total, levels_done, levels_needed, created_by, created_at, particulars
                             FROM cis_adjustments WHERE status='PENDING' ORDER BY created_at"""):
        given = _given("adjustment", a["adj_no"])
        out.append({"ref": a["adj_no"], "title": f"{a['adj_no']}: {a['kind'].lower()} note on {a['acc_no']}", "amount": float(a["total"]),
                    "maker": a["created_by"], "since": a["created_at"], "path": f"/cis/adjustments?q={a['adj_no']}",
                    "level": len(given) + 1, "needed": a["levels_needed"], "given_by": given, "detail": a["particulars"]})
    return out


@provider("billing_settings")
def _billing_settings(ctx):
    return [{"ref": ch["id"], "title": f"Billing policy change: {ch['key']}", "maker": ch["proposed_by"], "since": ch["proposed_at"],
             "path": "/cis/settings", "detail": ch["note"]}
            for ch in db.fetch_all("SELECT id, key, proposed_by, proposed_at, note FROM cis_setting_changes WHERE status='PENDING' ORDER BY proposed_at")]


@provider("reading")
def _reading(ctx):
    """Meter-reading exceptions, as one line: the reading approval matrix decides the level each person may give."""
    lv = max([n for n, m in ((1, "reading_l1"), (2, "reading_l2"), (3, "reading_l3")) if _can(ctx, m)] or [0])
    if not lv:
        return []
    r = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE sla_due < now()) overdue, min(received_at) since, min(sla_due) due,
                               coalesce(sum(impact_kes),0) impact
                        FROM cis_readings WHERE status='FLAGGED' AND least(coalesce(level,1),3) <= %s
                          AND coalesce(lower(reader),'') <> lower(%s)""", (lv, ctx["user"]))
    if not r["n"]:
        return []
    return [{"ref": f"readings-L{lv}", "title": f"{r['n']:,} meter-reading exception(s) at your level (up to level {lv})",
             "count": r["n"], "amount": float(r["impact"] or 0), "since": r["since"], "due": r["due"], "overdue": bool(r["overdue"]),
             "path": "/cis/approvals", "checked": True, "level": 1, "needed": 1,
             "detail": f"{r['overdue']:,} past their deadline" if r["overdue"] else None}]


# ------------------------------------------------------------------------------------------------ payments
@provider("refund")
def _refund(ctx):
    return [{"ref": r["id"], "title": f"Refund {r['refund_no']} to {r['payee'] or r['acc_no']}", "amount": float(r["amount"]),
             "maker": r["requested_by"], "since": r["requested_at"], "path": f"/cis/refunds?q={r['refund_no']}", "detail": r["reason"]}
            for r in db.fetch_all("""SELECT id, refund_no, acc_no, payee, amount, reason, requested_by, requested_at FROM cis_refunds
                                     WHERE status='REQUESTED' ORDER BY requested_at""")]


@provider("payment_exception")
def _payment_exception(ctx):
    return [{"ref": e["id"], "title": f"Allocate {e['exc_no']} to {e['proposed_acc'] or 'a new connection'}", "amount": float(e["amount"]),
             "maker": e["proposed_by"], "since": e["proposed_at"], "path": "/cis/payments/exceptions", "detail": e["proposal_note"]}
            for e in db.fetch_all("""SELECT id, exc_no, amount, proposed_acc, proposed_by, proposed_at, proposal_note FROM cis_payment_exceptions
                                     WHERE status='PROPOSED' ORDER BY proposed_at""")]


@provider("integrity_case")
def _integrity_case(ctx):
    from .integrity import LEVEL_RIGHT
    out = []
    for k in db.fetch_all("""SELECT id, case_no, kind, status, level, amount, created_by, created_at, from_acc, to_acc FROM cis_money_cases
                             WHERE status IN ('PENDING','BLOCKED') ORDER BY created_at"""):
        mod, act = LEVEL_RIGHT.get(k["level"], ("payments", "approve"))
        if not _can(ctx, mod, act):
            continue
        out.append({"ref": k["id"], "title": f"{k['case_no']}: {k['kind'].lower().replace('_', ' ')} {k['from_acc'] or ''} → {k['to_acc'] or ''}".strip(),
                    "amount": float(k["amount"]), "maker": k["created_by"], "since": k["created_at"], "path": "/cis/money-cases",
                    "checked": True, "detail": "blocked: needs a decision on the red flags" if k["status"] == "BLOCKED" else None})
    return out


@provider("recon_import")
def _recon_import(ctx):
    return [{"ref": i["id"], "title": f"Statement import {i['import_no']} ({i['channel']}, {i['lines']:,} lines)", "amount": float(i["total"]),
             "maker": i["uploaded_by"], "since": i["created_at"], "path": "/cis/reconciliation"}
            for i in db.fetch_all("""SELECT id, import_no, channel, lines, total, uploaded_by, created_at FROM cis_statement_imports
                                     WHERE status='PENDING' ORDER BY created_at""")]


@provider("till")
def _till(ctx):
    return [{"ref": t["id"], "title": f"Till {t['session_no']} of {t['cashier']}", "amount": float(t["declared"] or 0),
             "maker": t["cashier"], "since": t["declared_at"], "path": "/cis/cash-office",
             "detail": f"variance KES {float(t['variance']):,.2f}" if t["variance"] else None}
            for t in db.fetch_all("""SELECT id, session_no, cashier, declared, declared_at, variance FROM cis_till_sessions
                                     WHERE status='DECLARED' ORDER BY declared_at""")]


@provider("guarantee")
def _guarantee(ctx):
    return [{"ref": g["id"], "title": f"Guarantee credits {g['run_no']}: {g['accounts']:,} accounts", "amount": float(g["total"]),
             "maker": g["created_by"], "since": g["created_at"], "path": "/cis/guarantee", "detail": g["description"]}
            for g in db.fetch_all("""SELECT id, run_no, accounts, total, description, created_by, created_at FROM cis_guarantee_runs
                                     WHERE status='PROPOSED' ORDER BY created_at""")]


@provider("access_review")
def _access_review(ctx):
    out = []
    for r in db.fetch_all("""SELECT cycle, count(*) n, min(id) first FROM sys_access_reviews WHERE decision IS NULL AND lower(username) <> lower(%s)
                             GROUP BY cycle ORDER BY cycle""", (ctx["user"],)):
        out.append({"ref": r["cycle"], "title": f"Access recertification {r['cycle']}: {r['n']:,} user(s) to keep or revoke",
                    "count": r["n"], "path": "/admin/access", "level": 1, "needed": 1})
    return out


@provider("recon_run")
def _recon_run(ctx):
    return [{"ref": r["id"], "title": f"Bank reconciliation {r['run_no']} ({r['channel']}, {r['period_from']:%d %b} to {r['period_to']:%d %b %Y})",
             "amount": float(r["closing_balance"]) if r["closing_balance"] is not None else None,
             "maker": r["uploaded_by"], "since": r["created_at"], "path": "/cis/reconciliation"}
            for r in db.fetch_all("""SELECT id, run_no, channel, period_from, period_to, closing_balance, uploaded_by, created_at FROM cis_recon_runs
                                     WHERE status='DRAFT' ORDER BY created_at""")]


# ------------------------------------------------------------------------------------------------ collection
@provider("arrangement")
def _arrangement(ctx):
    from .collections import LEVEL_RIGHT
    out = []
    for p in db.fetch_all("""SELECT p.id, p.plan_no, p.acc_no, c.name, p.arrears, p.approval_level, p.created_by, p.created_at
                             FROM cis_payment_plans p LEFT JOIN cis_accounts c USING (acc_no)
                             WHERE p.plan_type='ARREARS' AND p.status='PENDING' ORDER BY p.created_at"""):
        mod, act = LEVEL_RIGHT.get(p["approval_level"], ("debt", "approve"))
        if not _can(ctx, mod, act):
            continue
        out.append({"ref": p["id"], "title": f"Arrangement {p['plan_no']}: {p['acc_no']} {p['name'] or ''}".strip(),
                    "amount": float(p["arrears"]), "maker": p["created_by"], "since": p["created_at"],
                    "path": "/cis/collections/arrangements", "checked": True})
    return out


@provider("provision")
def _provision(ctx):
    return [{"ref": r["id"], "title": f"Bad-debt provision as at {r['as_at']:%d %b %Y}", "amount": float(r["provision"]),
             "maker": r["created_by"], "since": r["created_at"], "path": "/cis/collections/dashboard"}
            for r in db.fetch_all("SELECT id, as_at, provision, created_by, created_at FROM cis_provision_runs WHERE status='DRAFT' ORDER BY created_at")]


@provider("termination")
def _termination(ctx):
    return [{"ref": t["id"], "title": f"Close account {t['acc_no']} ({t['term_no']})",
             "amount": float(max(t["refund_due"] or 0, t["deposit_held"] or 0)), "maker": t["requested_by"], "since": t["requested_at"],
             "path": "/cis/customers?tab=old", "detail": t["reason"]}
            for t in db.fetch_all("""SELECT id, term_no, acc_no, reason, refund_due, deposit_held, requested_by, requested_at FROM cis_terminations
                                     WHERE status='REQUESTED' AND stage IS NULL ORDER BY requested_at""")]


@provider("closure")
def _closure(ctx):
    return [{"ref": t["id"], "title": f"Close account {t['acc_no']} ({t['term_no']}): all stages done",
             "amount": float(max(t["refund_due"] or 0, t["deposit_held"] or 0)), "maker": t["requested_by"],
             "since": t["stage_at"] or t["requested_at"], "path": "/cis/customers", "level": 1, "needed": 1}
            for t in db.fetch_all("""SELECT id, term_no, acc_no, refund_due, deposit_held, requested_by, requested_at, stage_at FROM cis_terminations
                                     WHERE stage='APPROVAL' ORDER BY stage_at""")]


# ------------------------------------------------------------------------------------------------ customers
@provider("request")
def _request(ctx):
    from ..approvals import chains
    out = []
    for r in db.fetch_all("""SELECT id, ref, kind, acc_no, channel, created_by, created_at, status FROM cis_requests
                             WHERE status IN ('OPEN','IN_PROGRESS','AWAITING_APPROVAL') AND kind <> 'COMPLAINT' ORDER BY created_at"""):
        given = _given("request", r["ref"])
        out.append({"ref": r["ref"], "title": f"{r['ref']}: {r['kind'].lower().replace('_', ' ')} on {r['acc_no'] or 'a new account'}",
                    "maker": r["created_by"] if r["channel"] != "PORTAL" else None, "since": r["created_at"],
                    "path": f"/cis/requests?q={r['ref']}", "levels_kind": r["kind"].lower(), "level": len(given) + 1,
                    "needed": chains.chain(r["kind"].lower())["levels"], "given_by": given,
                    "detail": "from the customer portal" if r["channel"] == "PORTAL" else None})
    return out


@provider("connection")
def _connection(ctx):
    from .connections import approval_module, components, settings
    need_default = settings()["approvals"]
    out = []
    for a in db.fetch_all("""SELECT * FROM cis_applications WHERE status='SURVEYED' ORDER BY survey_at NULLS LAST"""):
        comps = components(a)
        rows = db.fetch_all("SELECT component, by_user FROM cis_approvals WHERE entity='application' AND ref=%s AND decision='APPROVED'", (a["app_no"],))
        done = {c: [r["by_user"] for r in rows if (r["component"] or comps[0]) == c] for c in comps}
        need = a["approvals_needed"] or need_default
        mine = [c for c in comps if len(done[c]) < need and _can(ctx, approval_module(c, len(done[c]) + 1))
                and ctx["user"].lower() not in {u.lower() for u in done[c]}]
        if not mine:
            continue
        if (a["survey_by"] or "").lower() == ctx["user"].lower():
            continue
        c = mine[0]
        out.append({"ref": a["app_no"], "title": f"New connection {a['app_no']}: {a['name']} ({', '.join(x.lower() for x in mine)} part)",
                    "amount": float(a["quote_amount"]) if a["quote_amount"] is not None else None,
                    "maker": a["created_by"] if a["source"] != "PORTAL" else None, "since": a["survey_at"] or a["created_at"],
                    "path": "/cis/connections", "level": len(done[c]) + 1, "needed": need, "given_by": done[c], "checked": True})
    return out


# ------------------------------------------------------------------------------------------------ field
@provider("meter_job")
def _meter_job(ctx):
    return [{"ref": j["id"], "title": f"Meter {j['kind'].lower().replace('_', ' ')} {j['job_no']} for {j['acc_no'] or 'a new connection'}",
             "maker": j["requested_by"], "since": j["requested_at"], "path": "/cis/meters"}
            for j in db.fetch_all("SELECT id, job_no, kind, acc_no, requested_by, requested_at FROM cis_meter_jobs WHERE status='REQUESTED' ORDER BY requested_at")]


@provider("repair")
def _repair(ctx):
    return [{"ref": r["repair_no"], "title": f"Repair {r['repair_no']} on {r['acc_no']}: charge or not", "amount": float(r["total"]),
             "maker": r["plumber"], "since": r["created_at"], "path": "/cis/repairs"}
            for r in db.fetch_all("SELECT repair_no, acc_no, total, plumber, created_at FROM cis_repairs WHERE status='SUBMITTED' ORDER BY created_at")]
