"""Customer requests and complaint tickets, from the portal, the counter, the phone or the field.

Kinds and what approving one does:
  COMPLAINT      ticket with a conversation; resolved with a resolution note
  DETAILS_UPDATE requested changes (name, phone, ID, location ...) are applied to the account, each with a change record
  CLOSURE        the final reading is billed and the account closure (termination) starts: deposit set off, refund
  INCIDENT       meter theft (police abstract), leak, burst, damaged meter, illegal connection -> servicing queue or
                 meter replacement requisition
  ADD_SERVICE    sewer (or water) added to the account; connection fee invoiced
  TARIFF_REVIEW  category changed (e.g. commercial during construction -> residential); the deposit difference is
                 refunded in cash or set against the bill
"""
import json
from datetime import datetime, timedelta

from fastapi import HTTPException

from .. import db
from . import docs
from .common import audit, need_user, next_ref, not_same, plain

KINDS = {
    "COMPLAINT": "Complaint / enquiry", "DETAILS_UPDATE": "Update account details", "CLOSURE": "Close the account",
    "INCIDENT": "Report an incident", "ADD_SERVICE": "Add a service (water / sewer)", "TARIFF_REVIEW": "Tariff (category) review",
}
COMPLAINT_CATS = ["BILLING", "NO_WATER", "LOW_PRESSURE", "WATER_QUALITY", "METER", "SEWER_BLOCKAGE", "STAFF_CONDUCT", "PAYMENT", "OTHER"]
INCIDENT_CATS = {"METER_THEFT": "Meter stolen", "METER_DAMAGED": "Meter damaged", "LEAK": "Leak", "BURST": "Burst pipe",
                 "ILLEGAL_CONNECTION": "Illegal connection", "SEWER_OVERFLOW": "Sewer overflow", "OTHER": "Other"}
UPDATABLE = {"name": "Name", "mobile": "Mobile", "mobile2": "Second mobile", "email": "Email", "id_no": "ID / passport no",
             "id_type": "ID type", "kra_pin": "KRA PIN", "plot_no": "Plot no", "landmark": "Landmark", "households": "Households",
             "scheme": "Scheme", "zone": "Zone", "route": "Route", "latitude": "Latitude", "longitude": "Longitude",
             "category": "Tariff category", "status": "Account status"}
SLA_HOURS = {"COMPLAINT": 72, "DETAILS_UPDATE": 120, "CLOSURE": 168, "INCIDENT": 24, "ADD_SERVICE": 336, "TARIFF_REVIEW": 336}
OPEN = ("OPEN", "IN_PROGRESS", "AWAITING_APPROVAL")


def addable_service(service: str | None) -> tuple[str | None, str]:
    """The only service an account can add: sewer to a water-only account, water to a sewer-only account.
    Water-and-sewer and exhauster (and any type with neither) cannot add a service."""
    from .. import refdata
    sv = refdata.service(service or "")
    w, s = bool(sv.get("water")), bool(sv.get("sewer"))
    if w and not s:
        return "SEWER", ""
    if s and not w:
        return "WATER", ""
    if w and s:
        return None, "The account already has water and sewer"
    return None, f"{(service or 'This').replace('_', ' ').capitalize()} accounts cannot add water or sewer"


def create(body: dict, by: str, channel: str = "WALK_IN", portal_user_id: int | None = None) -> dict:
    kind = (body.get("kind") or "").upper()
    if kind not in KINDS:
        raise HTTPException(400, "Choose what the request is about")
    acc = body.get("acc_no") or None
    if kind != "COMPLAINT" and not acc:
        raise HTTPException(400, "Choose the account")
    if acc and not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (acc,)):
        raise HTTPException(404, "Account not found")
    details = dict(body.get("details") or {})
    files = body.get("documents") or []
    if kind == "DETAILS_UPDATE":
        details = {k: v for k, v in details.items() if k in UPDATABLE and v not in (None, "")}
        if not details:
            raise HTTPException(400, "Enter the new details")
        if any(k in details for k in ("name", "id_no")) and not any(f.get("kind") in ("ID", "CERTIFICATE") for f in files) and channel == "PORTAL":
            raise HTTPException(400, "Attach a copy of the ID (or company certificate) to change the name or ID number")
    if kind == "DETAILS_UPDATE" and "status" in details:
        from .. import refdata
        st = refdata.canonical_status(details["status"])
        if refdata.status(st or "").get("grp") == "CLOSED":
            raise HTTPException(400, "To close an account use “Close the account”: final bill, meter removal and deposit refund follow")
        details["status"] = st
    if kind == "CLOSURE":                       # v4.10: a closure carries the customer's request as a Customer care ticket
        from .closures import OPEN as C_OPEN
        a_ = db.fetch_one("SELECT status FROM cis_accounts WHERE acc_no=%s", (acc,))
        from .. import refdata
        if refdata.status(a_["status"]).get("grp") == "CLOSED":
            raise HTTPException(400, "The account is already closed")
        if db.fetch_one("SELECT 1 FROM cis_terminations WHERE acc_no=%s AND stage = ANY(%s)", (acc, list(C_OPEN))) or \
                db.fetch_one("SELECT 1 FROM cis_requests WHERE acc_no=%s AND kind='CLOSURE' AND status IN ('OPEN','IN_PROGRESS','AWAITING_APPROVAL')", (acc,)):
            raise HTTPException(400, "A closure is already open for this account")
        t = (details.get("crm_ticket") or "").strip().upper()
        if t:
            row = db.fetch_one("SELECT acc_no FROM crm.ticket WHERE ref=%s", (t,))
            if not row:
                raise HTTPException(400, f"Customer care ticket {t} not found")
            if row["acc_no"] and row["acc_no"] != acc:
                raise HTTPException(400, f"Ticket {t} is for account {row['acc_no']}")
        else:
            from ..crm import tickets as T
            r_ = T.create({"subcategory": "ADM-CLOSE", "acc_no": acc, "short_message": (body.get("description") or f"Customer asks to close account {acc}")[:300],
                           "force": True, "attachments": [{"kind": f.get("kind"), "data": f.get("data"), "name": f.get("name")} for f in files]},
                          by, channel if channel in ("WALK_IN", "PHONE", "EMAIL", "PORTAL") else "WALK_IN", strict=False)
            t = r_.get("ref") or r_["ticket"]["ref"]
        details["crm_ticket"] = t
        if details.get("refund_as") and details["refund_as"] not in ("CASH", "TRANSFER"):
            raise HTTPException(400, "The deposit balance is refunded in cash or moved to another account")
        if details.get("refund_as") == "TRANSFER":
            to = (details.get("transfer_to") or "").strip()
            if not to or to == acc or not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (to,)):
                raise HTTPException(400, "Choose the other account the deposit refund moves to")
    if kind == "INCIDENT":
        if (body.get("category") or "") not in INCIDENT_CATS:
            raise HTTPException(400, "Choose the type of incident")
        if body["category"] == "METER_THEFT" and not any(f.get("kind") == "POLICE_ABSTRACT" for f in files):
            raise HTTPException(400, "Attach the police abstract for a stolen meter")
    if kind == "ADD_SERVICE":
        cur = db.fetch_one("SELECT service FROM cis_accounts WHERE acc_no=%s", (acc,))
        allowed, why = addable_service(cur["service"] if cur else None)
        if not allowed:
            raise HTTPException(400, why)
        asked = (details.get("service") or allowed).upper()
        if asked != allowed:
            raise HTTPException(400, f"This account can only add {allowed.lower()} (it is {cur['service'].replace('_', ' ').lower()})")
        if db.fetch_one("SELECT ref FROM cis_requests WHERE acc_no=%s AND kind='ADD_SERVICE' AND status IN ('OPEN','IN_PROGRESS','AWAITING_APPROVAL')", (acc,)):
            raise HTTPException(400, "There is already an open request to add a service on this account")
        details["service"] = allowed
    if kind == "TARIFF_REVIEW" and not details.get("new_category"):
        raise HTTPException(400, "Choose the category requested")
    if kind == "COMPLAINT" and not (body.get("description") or "").strip():
        raise HTTPException(400, "Describe the problem")
    with db.connect() as c:
        n = next_ref(c, "SR")
        ref = "SR" + n[4:6] + n.split("-")[1]
        rid = c.execute("""INSERT INTO cis_requests (ref, kind, category, acc_no, portal_user_id, channel, subject, description, details,
                               priority, due_at, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (ref, kind, body.get("category"), acc, portal_user_id, channel, body.get("subject") or KINDS[kind],
                         body.get("description"), json.dumps(details), "HIGH" if kind == "INCIDENT" else body.get("priority") or "NORMAL",
                         datetime.now() + timedelta(hours=SLA_HOURS[kind]), by)).fetchone()[0]
        docs.save_many("REQUEST", ref, files, by, c)
        audit("request", ref, "CREATE", {"kind": kind, "acc_no": acc, "channel": channel, "details": details}, by, c)
        _notify(c, acc, portal_user_id, f"We have received your request {ref} ({KINDS[kind].lower()}). We will update you.")
    return {"id": rid, "ref": ref}


def _notify(c, acc_no, portal_user_id, text):
    from .messaging import queue_sms
    phone = None
    if portal_user_id:
        r = c.execute("SELECT phone FROM portal_users WHERE id=%s", (portal_user_id,)).fetchone()
        phone = r[0] if r else None
    if not phone and acc_no:
        r = c.execute("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (acc_no,)).fetchone()
        phone = r[0] if r else None
    if phone:
        queue_sms(c, phone, text, acc_no, "request", "system")


def listing(kind: str = "", status: str = "", q: str = "", assigned_to: str = "", acc_no: str = "", portal_user_id: int | None = None, limit: int = 500):
    w, a = ["TRUE"], []
    if kind:
        w.append("r.kind=%s"); a.append(kind)
    if status == "OPEN":
        w.append("r.status = ANY(%s)"); a.append(list(OPEN))
    elif status and status != "ALL":
        w.append("r.status=%s"); a.append(status)
    if assigned_to:
        w.append("lower(r.assigned_to)=lower(%s)"); a.append(assigned_to)
    if acc_no:
        w.append("r.acc_no=%s"); a.append(acc_no)
    if portal_user_id is not None:
        w.append("r.portal_user_id=%s"); a.append(portal_user_id)
    if q:
        w.append("(r.ref ILIKE %s OR r.acc_no ILIKE %s OR c.name ILIKE %s OR r.subject ILIKE %s OR r.description ILIKE %s)"); a += [f"%{q}%"] * 5
    rows = db.fetch_all(f"""SELECT r.*, c.name, c.mobile, (r.due_at < now() AND r.status = ANY(%s)) overdue,
                                   (SELECT count(*) FROM cis_documents d WHERE d.owner_type='REQUEST' AND d.owner_ref=r.ref) docs
                            FROM cis_requests r LEFT JOIN cis_accounts c USING (acc_no) WHERE {' AND '.join(w)}
                            ORDER BY (r.status = ANY(%s)) DESC, r.due_at, r.id DESC LIMIT %s""", (list(OPEN), *a, list(OPEN), limit))
    counts = db.fetch_all("""SELECT kind, count(*) FILTER (WHERE status = ANY(%s)) open, count(*) FILTER (WHERE status = ANY(%s) AND due_at < now()) overdue
                             FROM cis_requests GROUP BY 1""", (list(OPEN), list(OPEN)))
    return {"rows": plain(rows), "counts": plain(counts), "kinds": KINDS}


def _get(ref: str):
    r = db.fetch_one("SELECT * FROM cis_requests WHERE ref=%s", (ref,))
    if not r:
        raise HTTPException(404, "Request not found")
    return r


def detail(ref: str, customer_view: bool = False):
    from .customers import deposit_held, fees
    r = _get(ref)
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (r["acc_no"],)) if r["acc_no"] else None
    notes = db.fetch_all("SELECT * FROM cis_request_notes WHERE request_id=%s" + (" AND NOT internal" if customer_view else "") + " ORDER BY at",
                         (r["id"],))
    out = {"request": plain(r), "notes": plain(notes), "documents": docs.listing("REQUEST", ref), "kinds": KINDS}
    if customer_view:
        return out
    out["account"] = plain(acc)
    out["trail"] = plain(db.fetch_all("SELECT * FROM cis_audit WHERE entity='request' AND ref=%s ORDER BY at", (ref,)))
    out["approvals"] = plain(db.fetch_all("SELECT * FROM cis_approvals WHERE entity='request' AND ref=%s ORDER BY at", (ref,)))
    if r["kind"] == "TARIFF_REVIEW" and acc:
        dep = deposit_held(acc["acc_no"])
        f = fees()["deposit"]
        new_dep = float(f.get(r["details"].get("new_category"), f.get("_default", 0)))
        out["tariff"] = {"current": acc["category"], "requested": r["details"].get("new_category"), "deposit_held": dep,
                         "deposit_new": new_dep, "refund": round(max(0.0, dep - new_dep), 2), "top_up": round(max(0.0, new_dep - dep), 2)}
    if r["kind"] == "DETAILS_UPDATE" and acc:
        out["changes"] = [{"field": k, "label": UPDATABLE.get(k, k), "old": acc.get(k), "new": v} for k, v in r["details"].items()]
    return out


def note(ref: str, text: str, by: str, internal: bool = False, from_customer: bool = False):
    r = _get(ref)
    if not (text or "").strip():
        raise HTTPException(400, "Write the message")
    with db.connect() as c:
        c.execute("INSERT INTO cis_request_notes (request_id, by_user, from_customer, internal, note) VALUES (%s,%s,%s,%s,%s)",
                  (r["id"], by, from_customer, internal, text.strip()[:4000]))
        st = "IN_PROGRESS" if r["status"] == "OPEN" and not from_customer else r["status"]
        c.execute("UPDATE cis_requests SET updated_at=now(), status=%s WHERE id=%s", (st, r["id"]))
        if not internal and not from_customer:
            _notify(c, r["acc_no"], r["portal_user_id"], f"Update on {ref}: {text.strip()[:120]}")
    return {"ok": True}


def assign(ref: str, to: str, by):
    by = need_user(by)
    r = _get(ref)
    if r["status"] not in OPEN:
        raise HTTPException(400, "This request is closed")
    from ..auth.workload import require_active
    require_active(to, "officer")
    db.execute("UPDATE cis_requests SET assigned_to=%s, status=CASE WHEN status='OPEN' THEN 'IN_PROGRESS' ELSE status END, updated_at=now() WHERE id=%s",
               (to, r["id"]))
    audit("request", ref, "ASSIGN", {"to": to}, by)
    return {"ok": True}


def approvals_needed(kind: str) -> int:
    from ..approvals import service as approvals
    return approvals.levels(kind.lower())


def decide(ref: str, approve: bool, body: dict, by):
    """Approve (one or more levels, by different people) or reject. The last approval carries the request out."""
    by = need_user(by)
    r = _get(ref)
    if r["status"] not in OPEN:
        raise HTTPException(400, "This request is closed")
    if r["kind"] == "COMPLAINT":
        raise HTTPException(400, "Resolve a complaint with a resolution note")
    if r["channel"] != "PORTAL":
        not_same(r["created_by"], by, "registered this request")
    done = db.fetch_all("SELECT by_user FROM cis_approvals WHERE entity='request' AND ref=%s AND decision='APPROVED'", (ref,))
    if any(d["by_user"].lower() == by.lower() for d in done):
        raise HTTPException(403, "You have already approved this request: the next level needs another person")
    if not approve:
        with db.connect() as c:
            c.execute("INSERT INTO cis_approvals (entity, ref, level, decision, by_user, note) VALUES ('request',%s,%s,'REJECTED',%s,%s)",
                      (ref, len(done) + 1, by, body.get("note")))
            c.execute("UPDATE cis_requests SET status='REJECTED', resolution=%s, closed_at=now(), updated_at=now() WHERE id=%s", (body.get("note"), r["id"]))
            audit("request", ref, "REJECT", {"note": body.get("note")}, by, c)
            _notify(c, r["acc_no"], r["portal_user_id"], f"Your request {ref} was not approved. {body.get('note') or ''}".strip())
        return {"status": "REJECTED"}
    need = approvals_needed(r["kind"])
    level = len(done) + 1
    from ..approvals import service as approvals      # v4.19: roles per level, delegation, step-up
    approvals.authorise(r["kind"].lower(), ref, by, level, None,
                        r["created_by"] if r["channel"] != "PORTAL" else None, "registered this request")
    db.execute("INSERT INTO cis_approvals (entity, ref, level, decision, by_user, note) VALUES ('request',%s,%s,'APPROVED',%s,%s)",
               (ref, level, by, body.get("note")))
    if level < need:
        db.execute("UPDATE cis_requests SET status='AWAITING_APPROVAL', updated_at=now() WHERE id=%s", (r["id"],))
        audit("request", ref, f"APPROVE_L{level}", {"note": body.get("note")}, by)
        return {"status": "AWAITING_APPROVAL", "level": level, "needed": need}
    try:
        outcome = _carry_out(r, body, by)
    except HTTPException:
        db.execute("DELETE FROM cis_approvals WHERE entity='request' AND ref=%s AND level=%s AND by_user=%s", (ref, level, by))
        raise
    with db.connect() as c:
        c.execute("UPDATE cis_requests SET status='DONE', outcome=%s, resolution=coalesce(%s, resolution), closed_at=now(), updated_at=now() WHERE id=%s",
                  (json.dumps(outcome, default=str), body.get("note"), r["id"]))
        audit("request", ref, "DONE", outcome, by, c)
        _notify(c, r["acc_no"], r["portal_user_id"], f"Your request {ref} has been approved. {outcome.get('message', '')}".strip())
    return {"status": "DONE", **outcome}


def resolve(ref: str, resolution: str, by):
    by = need_user(by)
    r = _get(ref)
    if not (resolution or "").strip():
        raise HTTPException(400, "Write the resolution")
    with db.connect() as c:
        c.execute("UPDATE cis_requests SET status='DONE', resolution=%s, closed_at=now(), updated_at=now() WHERE id=%s", (resolution, r["id"]))
        c.execute("INSERT INTO cis_request_notes (request_id, by_user, note) VALUES (%s,%s,%s)", (r["id"], by, f"Resolved: {resolution}"))
        audit("request", ref, "RESOLVE", {"resolution": resolution}, by, c)
        _notify(c, r["acc_no"], r["portal_user_id"], f"Your request {ref} has been resolved: {resolution[:110]}")
    return {"ok": True}


def cancel(ref: str, reason: str, by, customer: bool = False):
    r = _get(ref)
    if r["status"] not in OPEN:
        raise HTTPException(400, "This request is closed")
    db.execute("UPDATE cis_requests SET status='CANCELLED', resolution=%s, closed_at=now(), updated_at=now() WHERE id=%s",
               (("withdrawn by the customer: " if customer else "") + (reason or ""), r["id"]))
    audit("request", ref, "CANCEL", {"reason": reason, "customer": customer}, by)
    return {"ok": True}


# ------------------------------------------------------------------ carrying out an approved request
def _change_owner(r: dict, ch: dict, body: dict, by: str) -> dict:
    from .archive import archive_owner, retention_days
    from .common import balances
    acc = r["acc_no"]
    bal = float((balances([acc]).get(acc) or {}).get("balance") or 0)
    if bal > 0.5 and not body.get("accept_arrears"):
        raise HTTPException(400, f"The account owes KES {bal:,.2f}: have it cleared first, or tick that the new owner takes over the balance")
    personal = {"name", "mobile", "mobile2", "email", "id_no", "id_type", "kra_pin"}
    with db.connect() as c:
        arc = archive_owner(c, acc, r["ref"], by)
        cur = c.execute("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc,))
        old = dict(zip([d.name for d in cur.description], cur.fetchone()))
        for k in personal:                      # the previous owner's personal details are not left on the account
            if k not in ch and old.get(k) is not None and k != "id_type":
                ch[k] = None
        sets = {k: (v if v != "" else None) for k, v in ch.items()}
        c.execute(f"UPDATE cis_accounts SET {', '.join(f'{k}=%s' for k in sets)}, updated_by=%s, updated_at=now() WHERE acc_no=%s",
                  (*sets.values(), by, acc))
        for k, v in sets.items():
            if str(old.get(k) if old.get(k) is not None else "") != str(v if v is not None else ""):
                o = f"(archived {arc})" if k in personal else old.get(k)
                c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
                          (acc, k, None if o is None else str(o), None if v is None else str(v), f"change of ownership {r['ref']}", by))
        c.execute("""INSERT INTO cis_documents (owner_type, owner_ref, kind, filename, stored, mime, size, uploaded_by, dms_id)
                     SELECT 'ACCOUNT', %s, kind, filename, stored, mime, size, uploaded_by, dms_id FROM cis_documents WHERE owner_type='REQUEST' AND owner_ref=%s""",
                  (acc, r["ref"]))
        from ..dms import core as dms        # v4.20: the same documents now also belong to the account
        for x in c.execute("SELECT dms_id FROM cis_documents WHERE owner_type='REQUEST' AND owner_ref=%s AND dms_id IS NOT NULL", (r["ref"],)).fetchall():
            dms.link(x[0], "ACCOUNT", acc, by)
        if bal > 0.5:
            audit("account", acc, "ARREARS_TAKEN_OVER", {"balance": bal, "request": r["ref"]}, by, c)
    return {"changed": list(ch), "archive": arc, "balance_taken_over": bal if bal > 0.5 else 0,
            "message": f"The account is now in the new owner's name. The previous owner's details are archived ({arc}) for {retention_days()} days, then deleted."}



def _carry_out(r: dict, body: dict, by: str) -> dict:
    kind, acc = r["kind"], r["acc_no"]
    if kind == "DETAILS_UPDATE":
        from .accounts import update
        from .schemes import check
        ch = {k: v for k, v in r["details"].items() if k in UPDATABLE}
        if "route" in ch or "zone" in ch:
            cur = db.fetch_one("SELECT scheme, zone, route FROM cis_accounts WHERE acc_no=%s", (acc,))
            ch["scheme"] = check(ch.get("scheme"), ch.get("zone", cur["zone"]), ch.get("route", cur["route"]))
        if r["details"].get("ownership_change"):      # v3.15: change of ownership — old owner's data archived, documents replaced
            return _change_owner(r, ch, body, by)
        update(acc, ch, f"request {r['ref']}", by)
        return {"changed": list(ch), "message": "Your account details have been updated."}
    if kind == "CLOSURE":                       # v4.10: the closure case opens in the Account closures queue
        from .closures import start
        cs = start(acc, by, r["description"] or None, (r["details"] or {}).get("crm_ticket"), r["ref"])
        return {"closure": cs["term_no"], "closure_id": cs["id"], "crm_ticket": cs["crm_ticket"],
                "message": f"Closure {cs['term_no']} opened: final reading and bill, meter removal, deposit refund, then approval."}
    if kind == "INCIDENT":
        cat = r["category"]
        if cat in ("METER_THEFT", "METER_DAMAGED") and body.get("action", "REPLACE") == "REPLACE":
            from .ops import requisition
            j = requisition({"acc_no": acc, "reason": f"{INCIDENT_CATS[cat]} ({r['ref']})", "priority": "HIGH"}, by)
            return {"job_no": j["job_no"], "message": f"A replacement meter has been requested ({j['job_no']})."}
        with db.connect() as c:
            c.execute("INSERT INTO cis_service_requests (acc_no, reason, source, created_by) VALUES (%s,%s,'REQUEST',%s)",
                      (acc, cat, by))
        return {"message": "Our team has been sent to attend to it."}
    if kind == "ADD_SERVICE":
        from .billing import create_manual
        svc = r["details"]["service"].upper()
        from .. import refdata
        a = db.fetch_one("SELECT service FROM cis_accounts WHERE acc_no=%s", (acc,))
        allowed, why = addable_service(a["service"])
        if allowed != svc:
            raise HTTPException(400, why or f"This account can only add {allowed.lower()}")
        cur = refdata.service(a["service"])
        if (svc == "SEWER" and cur.get("sewer")) or (svc == "WATER" and cur.get("water")):
            raise HTTPException(400, f"The account already has {svc.lower()}")
        new = refdata.service_with(bool(cur.get("water")) or svc == "WATER", bool(cur.get("sewer")) or svc == "SEWER")
        if not new:
            raise HTTPException(400, "No service type under Settings has both water and sewer")
        if new == a["service"]:
            raise HTTPException(400, f"The account already has {svc.lower()}")
        from .accounts import update
        update(acc, {"service": new}, f"request {r['ref']}", by, source=("ADD_SERVICE", r["ref"]))
        fee = float(body.get("fee") or (db.fetch_one("SELECT default_amount FROM cis_bill_types WHERE code=%s",
                                                     ("SEWER_CONNECTION" if svc == "SEWER" else "NEW_CONNECTION_WATER",)) or {}).get("default_amount") or 0)
        inv = None
        if fee > 0:
            inv = create_manual({"acc_nos": [acc], "lines": [{"bill_type": "SEWER_CONNECTION" if svc == "SEWER" else "NEW_CONNECTION_WATER",
                                                              "qty": 1, "rate": fee, "description": f"{svc.lower()} connection ({r['ref']})"}]}, by)["invoices"][0]
        return {"service": new, "invoice": inv, "message": f"{svc.title()} added to your account" + (f"; connection fee invoice {inv} KES {fee:,.0f}." if inv else ".")}
    if kind == "TARIFF_REVIEW":
        return tariff_change(r, body, by)
    raise HTTPException(400, "Nothing to carry out for this request")


def tariff_change(r: dict, body: dict, by: str) -> dict:
    """Category changed; the deposit difference is refunded in cash or set against the bill (or a top-up invoiced)."""
    from .accounts import update
    from .billing import create_manual
    from .customers import deposit_held, fees
    acc = r["acc_no"]
    new_cat = r["details"]["new_category"]
    dep = deposit_held(acc)
    f = fees()["deposit"]
    new_dep = float(f.get(new_cat, f.get("_default", 0)))
    update(acc, {"category": new_cat}, f"tariff review {r['ref']}", by)
    diff = round(dep - new_dep, 2)
    how = (body.get("refund_as") or r["details"].get("refund_as") or "OFFSET").upper()
    out = {"category": new_cat, "deposit_held": dep, "deposit_new": new_dep, "message": f"Your category is now {new_cat}."}
    if diff > 0:
        with db.connect() as c:
            if how == "CASH":
                no = next_ref(c, "RF")
                c.execute("""INSERT INTO cis_refunds (refund_no, acc_no, reason, amount, payee, method, pay_to, requested_by)
                             VALUES (%s,%s,'DEPOSIT',%s,%s,%s,%s,%s)""",
                          (no, acc, diff, body.get("payee"), body.get("method") or "MPESA", body.get("pay_to"), by))
                out.update(refund_no=no, message=out["message"] + f" KES {diff:,.0f} of your deposit will be refunded ({no}).")
            else:
                c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, amount, method, reference, note, received_by)
                             VALUES (%s,%s,%s,'DEPOSIT',%s,%s,%s)""",
                          (next_ref(c, "RC"), acc, diff, r["ref"], f"deposit difference after tariff review {r['ref']}", by))
                out.update(offset=diff, message=out["message"] + f" KES {diff:,.0f} of your deposit has been credited to your bill.")
    elif diff < 0:
        inv = create_manual({"acc_nos": [acc], "lines": [{"bill_type": "DEPOSIT", "qty": 1, "rate": -diff,
                                                          "description": f"deposit top-up for {new_cat} ({r['ref']})"}]}, by)["invoices"][0]
        out.update(top_up_invoice=inv, message=out["message"] + f" A deposit top-up of KES {-diff:,.0f} has been invoiced ({inv}).")
    return out


def settings():
    """Levels of every approval whose number of approvers can be set (kept by the approvals service since v4.17)."""
    from ..approvals import service as approvals
    return approvals.all_levels()


def approval_labels():
    from ..approvals.registry import LEVELS
    return {k: label for k, (label, _) in LEVELS.items()}


def save_settings(body: dict, by):
    from ..approvals import service as approvals
    cur = settings()
    return approvals.set_levels({k: body[k] for k in cur if k in body}, need_user(by))
