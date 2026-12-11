"""CRM tickets: complaints, enquiries and service requests from every channel, with SLA clocks, routing, tasks and a full trail.

Billing is reached only through app.cis.port (read views + commands); documents through app.cis.docs; SMS through messaging.
"""
import json
from datetime import timedelta

from fastapi import HTTPException
from psycopg.rows import dict_row

from .. import db
from ..cis import docs, port
from ..cis.common import audit, next_ref, plain
from . import notify, sla
from .setup import (CANCEL_REASONS, OPEN, PAUSED, PENDING_REASONS, PRIORITIES, RESOLUTION_CODES, SPOKEN, STATUSES, TASK_KINDS, settings)

ADJ_CATEGORY = {"BIL-READ": "WRONG_READING", "BIL-EST": "ESTIMATE_REVERSAL", "BIL-TARIFF": "WRONG_TARIFF", "BIL-HIGH": "METER_OVER_REGISTRATION",
                "TEC-LEAK-BM": "LEAK_WAIVER", "CON-DISC-PAID": "DISCONNECTED_BILLED"}
PUBLIC_CHANNELS = ("PORTAL", "APP", "USSD", "WHATSAPP", "SMS", "EMAIL")
NEXT = {
    "NEW": ("VALIDATED", "ASSIGNED", "CANCELLED"),
    "VALIDATED": ("ASSIGNED", "CANCELLED"),
    "ASSIGNED": ("IN_PROGRESS", "AWAITING_CUSTOMER", "AWAITING_THIRD_PARTY", "RESOLVED", "CANCELLED"),
    "IN_PROGRESS": ("AWAITING_CUSTOMER", "AWAITING_THIRD_PARTY", "RESOLVED", "CANCELLED"),
    "AWAITING_CUSTOMER": ("IN_PROGRESS", "RESOLVED", "CANCELLED"),
    "AWAITING_THIRD_PARTY": ("IN_PROGRESS", "RESOLVED", "CANCELLED"),
    "RESOLVED": ("CLOSED", "IN_PROGRESS"),
    "CLOSED": ("IN_PROGRESS",),
    "CANCELLED": (),
}
LEGACY = {  # categories of the older request screens -> CRM sub-categories
    "BILLING": "BIL-ARREARS", "NO_WATER": "TEC-NOWATER", "LOW_PRESSURE": "TEC-PRESSURE", "WATER_QUALITY": "TEC-QUALITY", "METER": "MTR-STUCK",
    "SEWER_BLOCKAGE": "SEW-BLOCK", "STAFF_CONDUCT": "STF-RUDE", "PAYMENT": "BIL-NOTREFL", "OTHER": "ADM-OTHER",
    "METER_THEFT": "MTR-THEFT", "METER_DAMAGED": "MTR-DAMAGED", "LEAK": "TEC-BURST-S", "BURST": "TEC-BURST-S",
    "ILLEGAL_CONNECTION": "TEC-ILLEGAL", "SEWER_OVERFLOW": "SEW-OVERFLOW",
}


# ------------------------------------------------------------------ helpers
def _one(c, sql, args=()):
    with c.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def _all(c, sql, args=()):
    with c.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def rights(username: str | None) -> dict:
    r = db.fetch_one("""SELECT p.rights FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id
                        WHERE lower(u.username)=lower(%s) AND u.active""", (username or "",))
    v = (r or {}).get("rights") or {}
    return json.loads(v) if isinstance(v, str) else v


def can(username: str | None, module: str, action: str = "view") -> bool:
    if username and str(username).startswith(("portal:", "system", "public:")):
        return False
    return action in rights(username).get(module, [])


def depts_of(username: str) -> list:
    return [r["dept"] for r in db.fetch_all("SELECT dept FROM crm.member WHERE lower(username)=lower(%s)", (username or "",))]


def category(code_or_id) -> dict:
    col = "id" if str(code_or_id).isdigit() else "code"
    r = db.fetch_one(f"""SELECT c.*, p.code parent_code, p.name parent_name FROM crm.category c LEFT JOIN crm.category p ON p.id=c.parent_id
                         WHERE c.{col}=%s""", (code_or_id if col == "code" else int(code_or_id),))
    if not r:
        raise HTTPException(404, "Category not found")
    return r


def categories(include_restricted: bool = True, public: bool = False) -> list:
    rows = plain(db.fetch_all("""SELECT c.*, p.code parent_code FROM crm.category c LEFT JOIN crm.category p ON p.id=c.parent_id
                                 WHERE c.active ORDER BY c.sort, c.id"""))
    out = []
    for p in [r for r in rows if not r["parent_id"]]:
        if p["restricted"] and not include_restricted:
            continue
        subs = [r for r in rows if r["parent_id"] == p["id"]]
        if public:
            p = {k: p[k] for k in ("id", "code", "public_name", "icon")}
            subs = [{k: s[k] for k in ("id", "code", "public_name", "icon", "required_docs", "fields")} for s in subs]
        out.append({**p, "subs": subs})
    return out


def policy(cat: dict, channel: str) -> dict:
    code = cat["sla_code"] or "CHANNEL"
    if code == "CHANNEL":
        code = "C12H" if channel in SPOKEN else "F3D"
    p = db.fetch_one("SELECT * FROM crm.sla_policy WHERE code=%s AND active", (code,))
    if not p:
        p = {"code": code, "resolution_mins": 4320, "clock": "CALENDAR", "no_breach": False, "version": 1}
    return p


def sla_state(t: dict, at=None) -> dict:
    """Percentage of the resolution time used, remaining time, and whether the clock is paused."""
    at = at or sla.now()
    if t.get("status") in ("RESOLVED", "CLOSED", "CANCELLED"):
        at = t.get("resolved_at") or t.get("closed_at") or at
    if t.get("paused_at"):
        at = t["paused_at"]
    start, due, clock = t["created_at"], t["resolution_due"], t.get("clock") or "CALENDAR"
    if not due:
        return {"pct": None, "remaining_mins": None, "paused": bool(t.get("paused_at")), "overdue": False}
    total = max(sla.minutes_between(start, due, clock), 1)
    used = sla.minutes_between(start, at, clock)
    remaining = sla.minutes_between(at, due, clock) if due > at else -sla.minutes_between(due, at, clock)
    return {"pct": round(used * 100 / total), "remaining_mins": round(remaining), "remaining": sla.fmt(abs(remaining)),
            "paused": bool(t.get("paused_at")), "overdue": remaining < 0}


def _history(c, tid, frm, to, reason, by):
    c.execute("INSERT INTO crm.status_history (ticket_id, from_status, to_status, reason, by_user) VALUES (%s,%s,%s,%s,%s)", (tid, frm, to, reason, by))


def _comment(c, tid, body, by, visibility="INTERNAL", author_type="SYSTEM", channel=None):
    c.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body, visibility, channel) VALUES (%s,%s,%s,%s,%s,%s)",
              (tid, author_type, by, body, visibility, channel))


def emit(c, topic: str, t: dict, extra: dict | None = None):
    """CRM events for other modules (Billing, reports, outbound integrations) in the shared outbox."""
    c.execute("INSERT INTO integration.events (topic, key, payload, producer) VALUES (%s,%s,%s,'crm')",
              (topic, t.get("acc_no") or "", json.dumps({"ref": t["ref"], "acc_no": t.get("acc_no"), "status": t.get("status"),
                                                        "category": t.get("sub_code"), **(extra or {})}, default=str)))


def _load(c, ref, lock=False) -> dict:
    t = _one(c, f"""SELECT t.*, s.code sub_code, s.name sub_name, s.public_name, s.restricted, s.stages stage_tpl, s.requires_dispatch,
                          s.service_kind, s.auto_events, p.code cat_code, p.name cat_name
                   FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id
                   WHERE t.ref=%s {'FOR UPDATE OF t' if lock else ''}""", (ref,))
    if not t:
        raise HTTPException(404, f"Ticket {ref} not found")
    return t


def _guard_view(t: dict, by: str | None):
    if t["restricted"] and not can(by, "crm_restricted", "view"):
        raise HTTPException(403, "This ticket is restricted (staff conduct)")


def _guard_work(t: dict, by: str):
    """Who may work a ticket: the assignee, members of its department, supervisors."""
    _guard_view(t, by)
    if can(by, "crm_supervise", "edit") or (t["assigned_to"] or "").lower() == by.lower() or t["dept"] in depts_of(by):
        return
    if t["created_by"] == by and t["status"] in ("NEW", "VALIDATED"):
        return
    if db.fetch_one("SELECT 1 FROM crm.task WHERE ticket_id=%s AND lower(assigned_to)=lower(%s)", (t["id"], by)):
        return
    raise HTTPException(403, f"Only the assignee, the {t['dept'] or 'department'} team or a supervisor can work on {t['ref']}")


# ------------------------------------------------------------------ routing
def route(c, cat: dict, zone: str | None) -> tuple[str | None, str | None]:
    """(department, officer) from the first matching routing rule; officer = least-loaded member covering the zone."""
    codes = [cat["code"], cat.get("parent_code")]
    rules = _all(c, "SELECT * FROM crm.routing_rule WHERE active ORDER BY sort, id")
    dept, user = cat.get("default_dept"), None
    for r in rules:
        if r["category_code"] and r["category_code"] not in codes:
            continue
        if r["zone"] and (zone or "") != r["zone"]:
            continue
        if r["target_type"] == "USER":
            user = r["target"]
            m = _one(c, "SELECT dept FROM crm.member WHERE lower(username)=lower(%s) LIMIT 1", (user,))
            dept = (m or {}).get("dept") or dept
            return dept, user
        dept = cat.get("default_dept") if r["category_code"] != cat["code"] and cat.get("default_dept") else r["target"]
        if r["method"] == "QUEUE":
            return dept, None
        break
    if dept:
        m = _one(c, """SELECT m.username, (SELECT count(*) FROM crm.ticket t WHERE lower(t.assigned_to)=lower(m.username) AND t.status = ANY(%s)) load
                       FROM crm.member m JOIN sys_users u ON lower(u.username)=lower(m.username) AND u.active AND (u.expires_at IS NULL OR u.expires_at > now())
                       WHERE m.dept=%s AND NOT m.is_supervisor AND (m.zones IS NULL OR cardinality(m.zones)=0 OR %s = ANY(m.zones))
                       ORDER BY load, m.username LIMIT 1""", (list(OPEN), dept, zone or ""))
        user = (m or {}).get("username")
    return dept, user


# ------------------------------------------------------------------ create
def create(body: dict, by: str, channel: str = "WALK_IN", portal_user_id: int | None = None, strict: bool = True,
           internal: bool = False) -> dict:
    """internal (v4.12): a ticket the system raises for field work (meter-reading exceptions): no SMS to the customer,
    assigned straight to body['assign_to'] (the route's plumber), the caller checks for duplicates; returns {ref, assigned_to}."""
    cfg = settings()
    channel = (channel or body.get("channel") or "WALK_IN").upper()
    sub_key = body.get("subcategory") or body.get("subcategory_id") or body.get("category")
    if not sub_key:
        raise HTTPException(400, "Choose what the complaint is about")
    sub = category(sub_key)
    if not sub["parent_id"]:
        raise HTTPException(400, "Choose the specific issue (sub-category)")
    short = (body.get("short_message") or body.get("description") or "").strip()
    if not short:
        raise HTTPException(400, "Describe the problem in a sentence")
    acc = (body.get("acc_no") or "").strip() or None
    panel = port.panel(acc) if acc else None
    if acc and not panel:
        raise HTTPException(404, f"Account {acc} not found")
    a = (panel or {}).get("account") or {}
    phone = (body.get("contact_phone") or a.get("mobile") or "").strip() or None
    if not acc and not phone:
        raise HTTPException(400, "Give the account number or a phone number we can reach the customer on")
    fields = body.get("fields") or {}
    if strict:
        missing = [f["label"] for f in (sub["fields"] or []) if f.get("required") and fields.get(f["key"]) in (None, "")]
        if missing:
            raise HTTPException(400, "Fill in: " + ", ".join(missing))
    files = [f for f in (body.get("attachments") or body.get("documents") or []) if f.get("data")]
    if channel in PUBLIC_CHANNELS and len(files) > int(cfg["attachment_slots"]):
        raise HTTPException(400, f"Attach at most {cfg['attachment_slots']} files")
    have = {(f.get("doc_type") or f.get("kind") or "").upper() for f in files}
    docs_missing = [d for d in (sub["required_docs"] or []) if d not in have]
    if acc and not body.get("force") and not internal:
        dup = db.fetch_one("""SELECT ref, status, created_at FROM crm.ticket WHERE acc_no=%s AND subcategory_id=%s AND status = ANY(%s)
                              AND created_at > now() - make_interval(days => %s) ORDER BY id DESC LIMIT 1""",
                           (acc, sub["id"], list(OPEN), int(cfg["dup_days"])))
        if dup:
            raise HTTPException(409, {"message": f"{dup['ref']} is already open for this account and issue. Add to it, or confirm this is a new problem.",
                                      "duplicate": dup["ref"]})
    priority = (body.get("priority") or sub["default_priority"] or "P3").upper()
    if priority not in PRIORITIES:
        raise HTTPException(400, "Unknown priority")
    pol = policy(sub, channel)
    start = sla.now()
    clock, mins = pol["clock"], int(pol["resolution_mins"] or 4320)
    due = sla.add_minutes(start, mins, clock)
    ceiling = sla.add_business_days(start, int(cfg["wasreb_ceiling_days"]))
    due = min(due, ceiling)
    fr_mins = int((cfg["first_response"] or {}).get(priority, 720))
    zone = body.get("zone") or a.get("zone")
    trusted = channel not in PUBLIC_CHANNELS
    with db.connect() as c:
        ref = next_ref(c, "TK")
        dept, user = route(c, {**sub, "parent_code": sub["parent_code"]}, zone)
        if body.get("assign_to") and (internal or can(by, "crm_supervise", "edit")):
            from ..auth.workload import is_active
            if is_active(body["assign_to"]):
                user = body["assign_to"]
            elif not internal:
                raise HTTPException(400, f"{body['assign_to']} is not an active user: choose an active officer")
        status = "ASSIGNED" if (trusted and user) else ("VALIDATED" if trusted else "NEW")
        stages = sub["stages"] or []
        outage = _one(c, """SELECT id, ref, kind, eta FROM crm.outage WHERE status='ACTIVE' AND %s = ANY(zones) ORDER BY id DESC LIMIT 1""",
                      (zone or "",)) if sub["code"] in ("TEC-NOWATER", "TEC-PRESSURE") and zone else None
        snapshot = {"account": a, "balance": (panel or {}).get("balance"), "last_reading": (panel or {}).get("last_reading"),
                    "last_status_change": (panel or {}).get("last_status_change")} if panel else {}
        tid = c.execute("""INSERT INTO crm.ticket (ref, kind, acc_no, contact_name, contact_phone, contact_email, preferred_channel, language, channel,
                               category_id, subcategory_id, priority, status, short_message, detailed_message, fields, latitude, longitude, landmark,
                               zone, route, scheme, snapshot, dept, assigned_to, outage_id, sla_code, sla_version, clock, resolution_mins,
                               first_response_mins, first_response_due, resolution_due, next_update_due, stage, stage_entered_at, portal_user_id, created_by,
                               pending_reason)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           RETURNING id""",
                        (ref, (body.get("kind") or ("ENQUIRY" if sub["code"].startswith("ENQ") else "SERVICE" if sub["service_kind"] else "COMPLAINT")).upper(),
                         acc, body.get("contact_name") or a.get("name"), phone, body.get("contact_email") or a.get("email"),
                         (body.get("preferred_channel") or "SMS").upper(), (body.get("language") or "en").lower()[:2], channel,
                         sub["parent_id"], sub["id"], priority, status, short[:300], body.get("detailed_message"), json.dumps(fields),
                         body.get("latitude") or a.get("latitude"), body.get("longitude") or a.get("longitude"), body.get("landmark") or a.get("landmark"),
                         zone, a.get("route"), a.get("scheme"), json.dumps(snapshot, default=str), dept, user if status == "ASSIGNED" else None,
                         (outage or {}).get("id"), pol["code"], pol.get("version") or 1, clock, mins, fr_mins,
                         start + timedelta(minutes=fr_mins), due, start + timedelta(hours=int(cfg["next_update_hours"])),
                         stages[0]["key"] if stages else None, start if stages else None, portal_user_id, by,
                         "DOCUMENT" if docs_missing and not strict else None)).fetchone()[0]
        _history(c, tid, None, status, f"Received by {CHANNELS_LABEL(channel)}", by)
        if stages:
            c.execute("INSERT INTO crm.stage_log (ticket_id, stage, limit_mins, by_user) VALUES (%s,%s,%s,%s)", (tid, stages[0]["key"], stages[0].get("limit"), by))
        for i, f in enumerate(files):
            kind = (f.get("doc_type") or f.get("kind") or "OTHER").upper()
            did = docs.save("CRM", ref, kind if kind in docs.KINDS else "OTHER", f["data"], f.get("name"), by, c)
            c.execute("INSERT INTO crm.attachment (ticket_id, slot, doc_type, caption, document_id, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s)",
                      (tid, i + 1, kind, f.get("caption"), did, by))
        t = _load(c, ref)
        audit("crm_ticket", ref, "CREATE", {"channel": channel, "category": sub["code"], "acc_no": acc, "dept": dept, "assigned_to": t["assigned_to"]}, by, c)
        emit(c, "TicketCreated", t)
        if sub["code"] == "CON-NEW-FU" and not acc and not body.get("lead_id"):      # v4.10: new connection enquiries become leads
            port.new_connection_enquiry(c, t, by)
        if not internal:
            notify.customer(c, t, "CREATED")
        if outage and not internal:
            notify.customer(c, t, "OUTAGE_LINKED", {"outage_type": "supply interruption", "eta": sla.fmt_date(outage["eta"]) if outage["eta"] else "soon"})
        if acc and sub["code"] in (cfg.get("reread_categories") or []):
            jid = port.request_reread(acc, f"customer dispute ({sub['name'].lower()}): {short[:120]}", by if not str(by).startswith(("portal:", "public:")) else "crm", ref)
            c.execute("UPDATE crm.ticket SET billing_refs = array_append(billing_refs, %s) WHERE id=%s", (f"JOB{jid}", tid))
            _comment(c, tid, f"Billing was asked to re-read the meter (job {jid}); the result comes back on this ticket.", "system")
        if t["assigned_to"]:
            notify.staff(c, t, t["assigned_to"], f"New ticket {ref} assigned to you: {sub['name']} ({priority})")
            if not internal:
                notify.customer(c, t, "ASSIGNED")
        elif dept:
            for s in _all(c, "SELECT username FROM crm.member WHERE dept=%s AND is_supervisor", (dept,)):
                notify.staff(c, t, s["username"], f"New {priority} ticket {ref} in the {dept} queue: {sub['name']}")
    if internal:
        return {"ref": ref, "assigned_to": t["assigned_to"], "dept": dept, "status": t["status"]}
    if body.get("resolve_now") and trusted:
        resolve(ref, {"resolution_code": body.get("resolution_code") or "FIRST_CONTACT",
                      "resolution_public": body.get("resolution_public") or body.get("resolution") or "Resolved on first contact"}, by, first_contact=True)
    customer = str(by).startswith(("portal:", "public:", "integration"))
    if not customer and sub["restricted"] and not can(by, "crm_restricted", "view"):
        return {"ref": ref, "status": "RECEIVED", "restricted": True, "docs_missing": docs_missing,
                "message": f"{ref} was recorded and sent to the CRM manager. Staff-conduct tickets are restricted, so it will not show in your lists."}
    out = detail(ref, None if customer else by, customer_view=customer)
    out["docs_missing"] = docs_missing
    return out


def CHANNELS_LABEL(ch):
    from .setup import CHANNELS
    return CHANNELS.get(ch, ch)


def from_legacy(body: dict, by: str, channel: str, portal_user_id: int | None = None) -> dict:
    """Complaints and incidents raised on the older request screens (and the portal) become CRM tickets."""
    code = LEGACY.get((body.get("category") or "OTHER").upper(), "ADM-OTHER")
    if (body.get("kind") or "").upper() == "INCIDENT" and code == "ADM-OTHER":
        code = "TEC-BURST-S" if "leak" in (body.get("description") or "").lower() else "ADM-OTHER"
    text = (body.get("description") or body.get("subject") or "").strip()
    return create({**body, "subcategory": code, "short_message": text[:300], "detailed_message": text if len(text) > 300 else None,
                   "attachments": body.get("documents") or []}, by, channel, portal_user_id, strict=False)


# ------------------------------------------------------------------ read
def detail(ref: str, by: str | None = None, customer_view: bool = False) -> dict:
    with db.connect() as c:
        t = _load(c, ref)
        if by:
            _guard_view(t, by)
        tid = t["id"]
        comments = _all(c, "SELECT * FROM crm.comment WHERE ticket_id=%s ORDER BY at, id", (tid,))
        hist = _all(c, "SELECT * FROM crm.status_history WHERE ticket_id=%s ORDER BY at, id", (tid,))
        atts = _all(c, """SELECT a.*, d.filename, d.mime FROM crm.attachment a LEFT JOIN cis_documents d ON d.id=a.document_id
                          WHERE a.ticket_id=%s ORDER BY a.id""", (tid,))
        state = sla_state(t)
        if customer_view:
            return plain({"ref": t["ref"], "status": t["status"], "status_public": STATUSES.get(t["status"], t["status"]),
                          "category": t["public_name"] or t["sub_name"], "acc_no": t["acc_no"], "short_message": t["short_message"],
                          "created_at": t["created_at"], "resolution_due": t["resolution_due"], "resolved_at": t["resolved_at"],
                          "resolution_public": t["resolution_public"], "csat_score": t["csat_score"], "pending_reason": t["pending_reason"],
                          "stage_public": next((s.get("public") for s in (t["stage_tpl"] or []) if s["key"] == t["stage"]), None),
                          "officer": (t["assigned_to"] or "").split(".")[0].capitalize() or None,
                          "can_reopen": _can_reopen(t), "can_rate": t["status"] in ("RESOLVED", "CLOSED") and not t["csat_score"],
                          "comments": [{"at": x["at"], "from": "You" if x["author_type"] == "CUSTOMER" else "NAIVAWASCO", "body": x["body"]}
                                       for x in comments if x["visibility"] == "PUBLIC"],
                          "timeline": [{"at": h["at"], "status": STATUSES.get(h["to_status"], h["to_status"])} for h in hist],
                          "attachments": [{"id": x["document_id"], "doc_type": x["doc_type"], "filename": x["filename"]} for x in atts]})
        tasks = _all(c, "SELECT * FROM crm.task WHERE ticket_id=%s ORDER BY seq, id", (tid,))
        stages = _all(c, "SELECT * FROM crm.stage_log WHERE ticket_id=%s ORDER BY id", (tid,))
        esc = _all(c, "SELECT * FROM crm.escalation WHERE ticket_id=%s ORDER BY at", (tid,))
        notes = _all(c, "SELECT id, event, channel, to_addr, to_user, status, send_after, sent_at, body FROM crm.notification WHERE ticket_id=%s ORDER BY id", (tid,))
        links = _all(c, """SELECT ref, status, short_message FROM crm.ticket WHERE parent_id=%s OR id=%s OR related_ticket_id=%s OR id=%s""",
                     (tid, t["parent_id"] or 0, tid, t["related_ticket_id"] or 0))
        outage = _one(c, "SELECT ref, kind, cause, eta, status FROM crm.outage WHERE id=%s", (t["outage_id"],)) if t["outage_id"] else None
    adjustments = [port.adjustment_status(r) for r in (t["billing_refs"] or []) if r.startswith(("ADJ", "CN", "DN"))]
    jobs = [port.field_job(int(r[3:])) for r in (t["billing_refs"] or []) if r.startswith("JOB") and r[3:].isdigit()]
    evidence = port.last_reading_evidence(t["acc_no"]) if t["acc_no"] and (t["cat_code"] == "BIL" or t["sub_code"].startswith("MTR")) else None
    nxt = list(NEXT.get(t["status"], ()))
    return plain({**{k: v for k, v in t.items() if k not in ("stage_tpl",)}, "stage_template": t["stage_tpl"], "sla": state,
                  "comments": comments, "history": hist, "attachments": atts, "tasks": tasks, "stages": stages, "escalations": esc,
                  "notifications": notes, "links": [x for x in links if x["ref"] != t["ref"]], "outage": outage,
                  "adjustments": [x for x in adjustments if x], "field_jobs": [j for j in jobs if j], "reading_evidence": evidence, "next": nxt, "status_label": STATUSES.get(t["status"]),
                  "panel": port.panel(t["acc_no"]) if t["acc_no"] else None, "can_reopen": _can_reopen(t),
                  "can_work": _can_work(t, by) if by else False})


def _can_work(t, by):
    try:
        _guard_work(t, by)
        return True
    except HTTPException:
        return False


def _can_reopen(t) -> bool:
    if t["status"] not in ("RESOLVED", "CLOSED") or not t["resolved_at"]:
        return False
    return sla.now() - t["resolved_at"] <= timedelta(days=int(settings()["reopen_days"]))


VIEWS = {
    "mine": "lower(t.assigned_to)=lower(%(me)s) AND t.status = ANY(%(open)s)",
    "team": "t.dept = ANY(%(depts)s) AND t.status = ANY(%(open)s)",
    "unassigned": "t.assigned_to IS NULL AND t.status = ANY(%(open)s)",
    "open": "t.status = ANY(%(open)s)",
    "at_risk": "t.status = ANY(%(open)s) AND NOT t.breached AND t.warned",
    "breached": "t.status = ANY(%(open)s) AND t.breached",
    "awaiting": "t.status = ANY(%(paused)s)",
    "escalated": "t.status = ANY(%(open)s) AND t.escalation_level >= 1",
    "resolved": "t.status = 'RESOLVED'",
    "closed": "t.status IN ('CLOSED','CANCELLED')",
    "all": "TRUE",
}


def listing(by: str, view: str = "open", q: str = "", dept: str = "", status: str = "", priority: str = "", category: str = "",
            acc_no: str = "", channel: str = "", zone: str = "", limit: int = 300) -> dict:
    a = {"me": by, "depts": depts_of(by), "open": list(OPEN), "paused": list(PAUSED)}
    w = [VIEWS.get(view, VIEWS["open"])]
    if not can(by, "crm_restricted", "view"):
        w.append("NOT s.restricted")
    for key, col in (("dept", "t.dept"), ("status", "t.status"), ("priority", "t.priority"), ("acc_no", "t.acc_no"), ("channel", "t.channel"), ("zone", "t.zone")):
        v = locals()[key]
        if v:
            w.append(f"{col} = %({key})s")
            a[key] = v
    if category:
        w.append("(s.code = %(cat)s OR p.code = %(cat)s)")
        a["cat"] = category
    if q:
        w.append("(t.ref ILIKE %(q)s OR t.acc_no ILIKE %(q)s OR t.contact_name ILIKE %(q)s OR t.contact_phone ILIKE %(q)s OR t.short_message ILIKE %(q)s)")
        a["q"] = f"%{q.strip()}%"
    a["limit"] = limit
    rows = db.fetch_all(f"""SELECT t.id, t.ref, t.kind, t.acc_no, t.contact_name, t.contact_phone, t.channel, t.priority, t.status, t.pending_reason, t.short_message,
                                   t.zone, t.dept, t.assigned_to, t.created_at, t.resolution_due, t.resolved_at, t.paused_at, t.clock, t.breached, t.warned,
                                   t.escalation_level, t.stage, t.reopened_count, t.csat_score, t.outage_id, s.code sub_code, s.name sub_name, p.name cat_name, s.restricted
                            FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id
                            WHERE {' AND '.join(w)}
                            ORDER BY (t.status = ANY(%(open)s)) DESC, t.priority, t.resolution_due NULLS LAST, t.id DESC LIMIT %(limit)s""", a)
    for r in rows:
        r["sla"] = sla_state(r)
    base = "FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id WHERE " + ("TRUE" if can(by, "crm_restricted", "view") else "NOT s.restricted")
    counts = db.fetch_one(f"""SELECT count(*) FILTER (WHERE lower(t.assigned_to)=lower(%(me)s) AND t.status = ANY(%(open)s)) mine,
                                     count(*) FILTER (WHERE t.dept = ANY(%(depts)s) AND t.status = ANY(%(open)s)) team,
                                     count(*) FILTER (WHERE t.assigned_to IS NULL AND t.status = ANY(%(open)s)) unassigned,
                                     count(*) FILTER (WHERE t.status = ANY(%(open)s)) "open",
                                     count(*) FILTER (WHERE t.status = ANY(%(open)s) AND NOT t.breached AND t.warned) at_risk,
                                     count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.breached) breached,
                                     count(*) FILTER (WHERE t.status = ANY(%(paused)s)) awaiting,
                                     count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.escalation_level >= 1) escalated,
                                     count(*) FILTER (WHERE t.status = 'RESOLVED') resolved {base}""", a)
    return {"rows": plain(rows), "counts": plain(counts), "depts": a["depts"]}


def for_account(acc_no: str, by: str | None = None) -> list:
    rows = db.fetch_all("""SELECT t.ref, t.kind, t.status, t.priority, t.channel, t.short_message, t.created_at, t.resolved_at, t.resolution_due, t.breached,
                                  t.assigned_to, s.name sub_name, s.restricted, t.clock, t.paused_at
                           FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id WHERE t.acc_no=%s ORDER BY t.id DESC LIMIT 100""", (acc_no,))
    show_restricted = can(by, "crm_restricted", "view") if by else False
    out = []
    for r in rows:
        if r["restricted"] and not show_restricted:
            r = {**r, "short_message": "Restricted ticket", "sub_name": "Staff conduct"}
        out.append(r)
    return plain(out)


# ------------------------------------------------------------------ lifecycle
def _set_status(c, t: dict, to: str, by: str, reason: str | None = None, extra_sql: str = "", extra_args=()):
    now = sla.now()
    sets, args = ["status=%s", "updated_at=now()"], [to]
    if t["status"] in PAUSED and to not in PAUSED and t["paused_at"]:
        paused = sla.minutes_between(t["paused_at"], now, t["clock"] or "CALENDAR")
        new_due = sla.add_minutes(t["resolution_due"], paused, t["clock"] or "CALENDAR") if t["resolution_due"] else None
        sets += ["paused_at=NULL", "paused_mins=paused_mins+%s", "resolution_due=%s", "pending_reason=NULL"]
        args += [paused, new_due]
    if to in PAUSED and t["status"] not in PAUSED:
        sets.append("paused_at=now()")
    if extra_sql:
        sets.append(extra_sql)
        args += list(extra_args)
    c.execute(f"UPDATE crm.ticket SET {', '.join(sets)} WHERE id=%s", (*args, t["id"]))
    _history(c, t["id"], t["status"], to, reason, by)


def _first_response(c, t):
    if not t["first_response_at"]:
        c.execute("UPDATE crm.ticket SET first_response_at=now() WHERE id=%s", (t["id"],))


def validate(ref: str, body: dict, by: str) -> dict:
    """Confirm the category / priority of a ticket received on a self-service channel (NEW → VALIDATED)."""
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        _guard_work(t, by) if t["dept"] else None
        if t["status"] != "NEW":
            raise HTTPException(400, f"{ref} is already {STATUSES.get(t['status'])}")
        sets, args = [], []
        if body.get("subcategory"):
            sub = category(body["subcategory"])
            pol = policy(sub, t["channel"])
            due = min(sla.add_minutes(t["created_at"], int(pol["resolution_mins"] or 4320), pol["clock"]),
                      sla.add_business_days(t["created_at"], int(settings()["wasreb_ceiling_days"])))
            sets += ["category_id=%s", "subcategory_id=%s", "sla_code=%s", "clock=%s", "resolution_mins=%s", "resolution_due=%s", "dept=%s"]
            args += [sub["parent_id"], sub["id"], pol["code"], pol["clock"], pol["resolution_mins"], due, sub["default_dept"]]
        if body.get("complex"):
            pol = db.fetch_one("SELECT * FROM crm.sla_policy WHERE code='CPLX'")
            if pol:
                sets += ["sla_code='CPLX'", "clock=%s", "resolution_mins=%s", "resolution_due=%s"]
                args += [pol["clock"], pol["resolution_mins"], sla.add_minutes(t["created_at"], pol["resolution_mins"], pol["clock"])]
        if body.get("priority") in PRIORITIES:
            sets.append("priority=%s")
            args.append(body["priority"])
        if sets:
            c.execute(f"UPDATE crm.ticket SET {', '.join(sets)} WHERE id=%s", (*args, t["id"]))
        _set_status(c, t, "VALIDATED", by, body.get("note") or "Validated")
        audit("crm_ticket", ref, "VALIDATE", body, by, c)
        t2 = _load(c, ref)
        if not t2["assigned_to"]:
            dept, user = route(c, {**category(t2["subcategory_id"]), "parent_code": t2["cat_code"]}, t2["zone"])
            if user:
                _assign(c, t2, user, dept, "Routed after validation", by)
    return detail(ref, by)


def _assign(c, t, user, dept, reason, by):
    from ..auth.workload import require_active
    require_active(user, "officer")
    if t["restricted"] and user and (t["fields"] or {}).get("staff_name", "").lower() == user.lower():
        raise HTTPException(400, "A staff-conduct complaint cannot be assigned to the staff member it is about")
    c.execute("UPDATE crm.ticket SET assigned_to=%s, dept=coalesce(%s, dept), updated_at=now() WHERE id=%s", (user, dept, t["id"]))
    if t["status"] in ("NEW", "VALIDATED") and user:
        _set_status(c, t, "ASSIGNED", by, reason)
    else:
        _history(c, t["id"], t["status"], t["status"], f"Reassigned to {user or dept}: {reason}", by)
    t2 = _load(c, t["ref"])
    if user:
        notify.staff(c, t2, user, f"Ticket {t['ref']} assigned to you: {t['sub_name']} ({t['priority']}). {reason or ''}".strip())
        if not t["assigned_to"]:
            notify.customer(c, t2, "ASSIGNED")


def assign(ref: str, body: dict, by: str) -> dict:
    user, dept, reason = (body.get("assigned_to") or "").strip() or None, body.get("dept") or None, (body.get("reason") or "").strip()
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        _guard_work(t, by)
        if t["status"] in ("CLOSED", "CANCELLED"):
            raise HTTPException(400, f"{ref} is {t['status'].lower()}")
        if t["assigned_to"] and not reason:
            raise HTTPException(400, "Give the reason for reassigning")
        self_pick = user and user.lower() == by.lower()
        if not self_pick and not can(by, "crm_supervise", "edit") and t["dept"] not in depts_of(by):
            raise HTTPException(403, "Only a supervisor or the department team can assign this ticket")
        if user and not db.fetch_one("SELECT 1 FROM sys_users WHERE lower(username)=lower(%s) AND active", (user,)):
            raise HTTPException(404, f"No active user {user}")
        _assign(c, t, user, dept, reason or "Assigned", by)
        audit("crm_ticket", ref, "ASSIGN", {"from": t["assigned_to"], "to": user, "dept": dept, "reason": reason}, by, c)
    return detail(ref, by)


def move(ref: str, body: dict, by: str) -> dict:
    """Status change: start work, wait for the customer / a third party (clock paused), resume, close, cancel, reopen."""
    to = (body.get("to") or "").upper()
    if to == "RESOLVED":
        return resolve(ref, body, by)
    if to == "IN_PROGRESS" and body.get("reopen"):
        return reopen(ref, body.get("reason") or "", by)
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        _guard_work(t, by)
        if to not in NEXT.get(t["status"], ()):
            raise HTTPException(400, f"{ref} cannot go from {STATUSES.get(t['status'])} to {STATUSES.get(to, to)}")
        reason = (body.get("reason") or "").strip()
        extra, xargs = "", ()
        if to in PAUSED:
            code = (body.get("pending_reason") or "").upper()
            if code not in PENDING_REASONS[to]:
                raise HTTPException(400, "Choose what the ticket is waiting for")
            extra, xargs = "pending_reason=%s", (code,)
            reason = reason or PENDING_REASONS[to][code]
        if to == "CANCELLED":
            code = (body.get("cancel_reason") or "").upper()
            if code not in CANCEL_REASONS:
                raise HTTPException(400, "Choose why the ticket is cancelled")
            if not can(by, "crm_supervise", "edit") and not (t["created_by"] == by and t["status"] in ("NEW", "VALIDATED")):
                raise HTTPException(403, "Only a supervisor can cancel a ticket that is being worked on")
            reason = f"{CANCEL_REASONS[code]}. {reason}".strip()
            extra, xargs = "closed_at=now()", ()
        if to == "CLOSED":
            extra, xargs = "closed_at=now()", ()
        if to == "IN_PROGRESS" and t["status"] == "ASSIGNED" and not t["assigned_to"]:
            raise HTTPException(400, "Assign the ticket first")
        _set_status(c, t, to, by, reason, extra, xargs)
        if to == "IN_PROGRESS":
            _first_response(c, t)
        t2 = _load(c, ref)
        if to == "AWAITING_CUSTOMER":
            notify.customer(c, t2, "INFO_NEEDED", {"what": (body.get("what") or PENDING_REASONS[to][xargs[0]]).lower()})
        if to == "CLOSED":
            notify.customer(c, t2, "CLOSED")
            emit(c, "TicketClosed", t2)
        audit("crm_ticket", ref, to, {"reason": reason}, by, c)
    return detail(ref, by)


def resolve(ref: str, body: dict, by: str, first_contact: bool = False) -> dict:
    code = (body.get("resolution_code") or "").upper()
    text = (body.get("resolution_public") or body.get("resolution") or "").strip()
    if code not in RESOLUTION_CODES:
        raise HTTPException(400, "Choose the resolution code")
    if not text:
        raise HTTPException(400, "Write the resolution the customer will read")
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        if by not in ("system",):
            _guard_work(t, by)
        if "RESOLVED" not in NEXT.get(t["status"], ()) and not ((first_contact or by == "system") and t["status"] in OPEN):
            raise HTTPException(400, f"{ref} cannot be resolved from {STATUSES.get(t['status'])}")
        open_tasks = _all(c, "SELECT kind FROM crm.task WHERE ticket_id=%s AND mandatory AND status NOT IN ('DONE','CANCELLED')", (t["id"],))
        if open_tasks:
            raise HTTPException(400, "Finish the mandatory tasks first: " + ", ".join(TASK_KINDS.get(x["kind"], x["kind"]) for x in open_tasks))
        if code == "ADJUSTED":
            pend = [r for r in (t["billing_refs"] or []) if (port.adjustment_status(r) or {}).get("status") == "PENDING"]
            if pend:
                raise HTTPException(400, f"The bill adjustment {', '.join(pend)} is still waiting for approval in Billing")
        if first_contact and t["status"] in ("NEW", "VALIDATED") and not t["assigned_to"]:
            c.execute("UPDATE crm.ticket SET assigned_to=%s WHERE id=%s", (by, t["id"]))
        _set_status(c, t, "RESOLVED", by, RESOLUTION_CODES[code], "resolution_code=%s, resolution_public=%s, resolved_at=now()", (code, text))
        _first_response(c, t)
        if t["stage"]:
            c.execute("UPDATE crm.stage_log SET left_at=now() WHERE ticket_id=%s AND left_at IS NULL", (t["id"],))
        _comment(c, t["id"], text, by, "PUBLIC", "STAFF" if by != "system" else "SYSTEM")
        t2 = _load(c, ref)
        notify.customer(c, t2, "RESOLVED")
        notify.customer(c, t2, "SURVEY", delay_minutes=60)
        emit(c, "TicketResolved", t2, {"resolution_code": code})
        audit("crm_ticket", ref, "RESOLVE", {"code": code, "text": text}, by, c)
        for child in _all(c, "SELECT ref FROM crm.ticket WHERE parent_id=%s AND status = ANY(%s)", (t["id"], list(OPEN))):
            ct = _load(c, child["ref"], lock=True)
            _set_status(c, ct, "RESOLVED", by, f"Resolved with {ref}", "resolution_code=%s, resolution_public=%s, resolved_at=now()", (code, text))
            notify.customer(c, _load(c, child["ref"]), "RESOLVED")
    return detail(ref, by) if by != "system" else {"ref": ref, "status": "RESOLVED"}


def reopen(ref: str, reason: str, by: str, customer: bool = False) -> dict:
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        if not customer:
            _guard_view(t, by)
        if not _can_reopen(t):
            raise HTTPException(400, f"{ref} can be reopened only within {settings()['reopen_days']} days of being resolved")
        to = "IN_PROGRESS" if t["assigned_to"] else "VALIDATED"
        _set_status(c, t, to, by, f"Reopened: {reason}".strip(": "),
                    "reopened_count=reopened_count+1, resolved_at=NULL, closed_at=NULL, breached=FALSE, warned=FALSE")
        _comment(c, t["id"], f"Reopened{' by the customer' if customer else ''}: {reason}", by, "INTERNAL", "CUSTOMER" if customer else "STAFF")
        t2 = _load(c, ref)
        notify.customer(c, t2, "REOPENED")
        if t2["assigned_to"]:
            notify.staff(c, t2, t2["assigned_to"], f"{ref} was reopened: {reason}")
        audit("crm_ticket", ref, "REOPEN", {"reason": reason, "customer": customer}, by, c)
    return detail(ref, None, customer_view=True) if customer else detail(ref, by)


def comment(ref: str, body: dict, by: str, author_type: str = "STAFF", channel: str | None = None) -> dict:
    text = (body.get("body") or body.get("note") or "").strip()
    vis = (body.get("visibility") or ("PUBLIC" if author_type == "CUSTOMER" else "INTERNAL")).upper()
    if not text:
        raise HTTPException(400, "Write the note")
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        if author_type == "STAFF":
            _guard_view(t, by)
        if t["status"] == "CANCELLED":
            raise HTTPException(400, f"{ref} was cancelled")
        _comment(c, t["id"], text, by, vis, author_type, channel)
        if author_type == "STAFF" and vis == "PUBLIC":
            _first_response(c, t)
            c.execute("UPDATE crm.ticket SET last_public_at=now(), next_update_due=now() + make_interval(hours => %s) WHERE id=%s",
                      (int(settings()["next_update_hours"]), t["id"]))
            notify.customer_text(c, t, f"{ref}: {text}", "COMMENT")
        if author_type == "CUSTOMER":
            if t["assigned_to"]:
                notify.staff(c, t, t["assigned_to"], f"The customer replied on {ref}: {text[:120]}")
            if t["status"] == "AWAITING_CUSTOMER":
                _set_status(c, t, "IN_PROGRESS", by, "Customer replied")
    return {"ok": True}


def attach(ref: str, files: list, by: str, customer: bool = False, task_id: int | None = None) -> dict:
    files = [f for f in files or [] if f.get("data")]
    if not files:
        raise HTTPException(400, "Choose a file")
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        if not customer:
            _guard_view(t, by)
        n = _one(c, "SELECT count(*) n FROM crm.attachment WHERE ticket_id=%s AND (uploaded_by LIKE 'portal:%%' OR uploaded_by LIKE 'public:%%')", (t["id"],))["n"]
        if customer and n + len(files) > int(settings()["attachment_slots"]):
            raise HTTPException(400, f"Each ticket takes up to {settings()['attachment_slots']} files from the customer")
        for i, f in enumerate(files):
            kind = (f.get("doc_type") or f.get("kind") or "OTHER").upper()
            did = docs.save("CRM", ref, kind if kind in docs.KINDS else "OTHER", f["data"], f.get("name"), by, c)
            c.execute("""INSERT INTO crm.attachment (ticket_id, task_id, slot, doc_type, caption, document_id, latitude, longitude, uploaded_by)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (t["id"], task_id, n + i + 1, kind, f.get("caption"), did, f.get("latitude"), f.get("longitude"), by))
        if customer and t["status"] == "AWAITING_CUSTOMER" and t["pending_reason"] == "DOCUMENT":
            _set_status(c, t, "IN_PROGRESS", by, "Customer sent the document")
    return {"ok": True}


def extend(ref: str, body: dict, by: str) -> dict:
    """Supervisor extension with a public reason; never past WASREB's ceiling."""
    hours = float(body.get("hours") or 0)
    reason = (body.get("reason_public") or "").strip()
    if hours <= 0 or not reason:
        raise HTTPException(400, "Give the extra time and the reason the customer will read")
    if not can(by, "crm_supervise", "approve"):
        raise HTTPException(403, "Only a supervisor can extend the resolution time")
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        _guard_view(t, by)
        if t["status"] not in OPEN:
            raise HTTPException(400, f"{ref} is not open")
        new_due = sla.add_minutes(t["resolution_due"], hours * 60, t["clock"] or "CALENDAR")
        ceiling = sla.add_business_days(t["created_at"], int(settings()["wasreb_ceiling_days"]))
        if new_due > ceiling:
            raise HTTPException(400, f"That passes WASREB's {settings()['wasreb_ceiling_days']}-business-day limit ({sla.fmt_date(ceiling)}). Escalate instead.")
        c.execute("UPDATE crm.ticket SET resolution_due=%s, extended_count=extended_count+1, breached=FALSE, warned=FALSE WHERE id=%s", (new_due, t["id"]))
        _history(c, t["id"], t["status"], t["status"], f"Extended by {hours:g} h: {reason}", by)
        notify.customer(c, _load(c, ref), "EXTENDED", {"reason_public": reason, "new_due": sla.fmt_date(new_due)})
        audit("crm_ticket", ref, "EXTEND", {"hours": hours, "reason": reason, "from": t["resolution_due"], "to": new_due}, by, c)
    return detail(ref, by)


def set_stage(ref: str, stage: str, by: str) -> dict:
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        _guard_work(t, by)
        tpl = t["stage_tpl"] or []
        st = next((s for s in tpl if s["key"] == stage), None)
        if not st:
            raise HTTPException(400, "Unknown stage")
        c.execute("""UPDATE crm.stage_log SET left_at=now(), breached = (limit_mins IS NOT NULL AND now() > entered_at + make_interval(mins => limit_mins))
                     WHERE ticket_id=%s AND left_at IS NULL""", (t["id"],))
        c.execute("INSERT INTO crm.stage_log (ticket_id, stage, limit_mins, by_user) VALUES (%s,%s,%s,%s)", (t["id"], stage, st.get("limit"), by))
        c.execute("UPDATE crm.ticket SET stage=%s, stage_entered_at=now(), updated_at=now() WHERE id=%s", (stage, t["id"]))
        if t["status"] == "ASSIGNED":
            _set_status(c, t, "IN_PROGRESS", by, f"Stage: {st['name']}")
            _first_response(c, t)
    return detail(ref, by)


def feedback(ref: str, score: int, text: str | None, by: str) -> dict:
    score = int(score)
    if not 1 <= score <= 5:
        raise HTTPException(400, "Rate from 1 to 5")
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        if t["status"] not in ("RESOLVED", "CLOSED"):
            raise HTTPException(400, "Rate a ticket once it is resolved")
        c.execute("UPDATE crm.ticket SET csat_score=%s, csat_comment=%s WHERE id=%s", (score, text, t["id"]))
        _history(c, t["id"], t["status"], t["status"], f"Customer rated {score}/5", by)
    return {"ok": True}


def merge(ref: str, into: str, by: str) -> dict:
    if ref == into:
        raise HTTPException(400, "Choose another ticket")
    with db.connect() as c:
        t, m = _load(c, ref, lock=True), _load(c, into)
        _guard_work(t, by)
        if t["status"] not in OPEN:
            raise HTTPException(400, f"{ref} is not open")
        _set_status(c, t, "CANCELLED", by, f"Duplicate of {into}", "parent_id=%s, closed_at=now()", (m["id"],))
        _comment(c, m["id"], f"{ref} merged into this ticket (customer {t['contact_name'] or t['contact_phone'] or ''}).", by)
        audit("crm_ticket", ref, "MERGE", {"into": into}, by, c)
    return detail(into, by)


def link(ref: str, other: str, by: str) -> dict:
    with db.connect() as c:
        t, o = _load(c, ref), _load(c, other)
        _guard_view(t, by)
        c.execute("UPDATE crm.ticket SET related_ticket_id=%s WHERE id=%s", (o["id"], t["id"]))
        _history(c, t["id"], t["status"], t["status"], f"Linked to {other}", by)
    return detail(ref, by)


# ------------------------------------------------------------------ tasks (field and back-office work)
def add_task(ref: str, body: dict, by: str) -> dict:
    kind = (body.get("kind") or "").upper()
    if kind not in TASK_KINDS:
        raise HTTPException(400, "Choose the task type")
    with db.connect() as c:
        t = _load(c, ref, lock=True)
        _guard_work(t, by)
        if t["status"] not in OPEN:
            raise HTTPException(400, f"{ref} is not open")
        seq = _one(c, "SELECT coalesce(max(seq),0)+1 n FROM crm.task WHERE ticket_id=%s", (t["id"],))["n"]
        tid = c.execute("""INSERT INTO crm.task (ticket_id, kind, seq, mandatory, dept, assigned_to, due_at, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                           RETURNING id""", (t["id"], kind, seq, body.get("mandatory", True), body.get("dept") or t["dept"], body.get("assigned_to") or None,
                                             body.get("due_at") or None, by)).fetchone()[0]
        _history(c, t["id"], t["status"], t["status"], f"Task added: {TASK_KINDS[kind]}{' → ' + body['assigned_to'] if body.get('assigned_to') else ''}", by)
        if body.get("assigned_to"):
            notify.staff(c, t, body["assigned_to"], f"Task on {ref}: {TASK_KINDS[kind]} at {t['landmark'] or t['acc_no'] or t['zone'] or ''}")
        if t["status"] == "ASSIGNED":
            _set_status(c, t, "IN_PROGRESS", by, "Work started")
            _first_response(c, t)
    return {"id": tid}


TASK_FLOW = {"OPEN": ("ACCEPTED", "ON_THE_WAY", "ON_SITE", "DONE", "CANCELLED"), "ACCEPTED": ("ON_THE_WAY", "ON_SITE", "DONE", "CANCELLED"),
             "ON_THE_WAY": ("ON_SITE", "DONE", "CANCELLED"), "ON_SITE": ("DONE", "CANCELLED"), "DONE": (), "CANCELLED": ()}


def update_task(task_id: int, body: dict, by: str) -> dict:
    with db.connect() as c:
        k = _one(c, "SELECT k.*, t.ref FROM crm.task k JOIN crm.ticket t ON t.id=k.ticket_id WHERE k.id=%s FOR UPDATE OF k", (task_id,))
        if not k:
            raise HTTPException(404, "Task not found")
        t = _load(c, k["ref"])
        if (k["assigned_to"] or "").lower() != by.lower():
            _guard_work(t, by)
        to = (body.get("status") or k["status"]).upper()
        if to != k["status"] and to not in TASK_FLOW.get(k["status"], ()):
            raise HTTPException(400, f"The task cannot go from {k['status']} to {to}")
        if body.get("assigned_to") is not None:
            if body["assigned_to"] and (k["assigned_to"] or "").lower() != body["assigned_to"].lower():
                from ..auth.workload import require_active
                require_active(body["assigned_to"], "officer")
            c.execute("UPDATE crm.task SET assigned_to=%s WHERE id=%s", (body["assigned_to"] or None, task_id))
            if body["assigned_to"]:
                notify.staff(c, t, body["assigned_to"], f"Task on {t['ref']}: {TASK_KINDS.get(k['kind'])}")
        materials = port.stock_issue(body.get("materials") or [], t["ref"], by) if body.get("materials") else None
        if to == "DONE":
            if not (body.get("findings") or k["findings"] or "").strip():
                raise HTTPException(400, "Record what was found and done")
        c.execute("""UPDATE crm.task SET status=%s, findings=coalesce(%s, findings), materials=coalesce(%s, materials), signoff=coalesce(%s, signoff),
                        latitude=coalesce(%s, latitude), longitude=coalesce(%s, longitude),
                        started_at = CASE WHEN %s IN ('ON_THE_WAY','ON_SITE') AND started_at IS NULL THEN now() ELSE started_at END,
                        done_at = CASE WHEN %s='DONE' THEN now() ELSE done_at END WHERE id=%s""",
                  (to, body.get("findings"), json.dumps(materials) if materials is not None else None, body.get("signoff"),
                   body.get("latitude"), body.get("longitude"), to, to, task_id))
        if to != k["status"]:
            _history(c, t["id"], t["status"], t["status"], f"Task {TASK_KINDS.get(k['kind'])}: {to.replace('_', ' ').lower()}", by)
        if to == "ON_THE_WAY":
            officer = k["assigned_to"] or by
            ph = db.fetch_one("SELECT phone FROM sys_users WHERE lower(username)=lower(%s)", (officer,)) if _has_phone_col() else None
            p = (ph or {}).get("phone") or ""
            notify.customer(c, t, "VISIT", {"officer_first_name": officer.split(".")[0].capitalize(),
                                            "officer_phone_masked": (p[:4] + "***" + p[-3:]) if len(p) > 7 else "",
                                            "location": t["landmark"] or t["acc_no"] or "your premises"})
        if body.get("photos"):
            attach_rows = [{**f, "doc_type": "PHOTO"} for f in body["photos"]]
            c.commit()
            attach(t["ref"], attach_rows, by, task_id=task_id)
    return {"ok": True}


_PHONE = None


def _has_phone_col():
    global _PHONE
    if _PHONE is None:
        _PHONE = bool(db.fetch_one("SELECT 1 FROM information_schema.columns WHERE table_name='sys_users' AND column_name='phone'"))
    return _PHONE


def my_tasks(by: str) -> list:
    return plain(db.fetch_all("""SELECT k.*, t.ref, t.acc_no, t.contact_name, t.contact_phone, t.landmark, t.latitude, t.longitude, t.zone, t.priority,
                                        t.short_message, s.name sub_name
                                 FROM crm.task k JOIN crm.ticket t ON t.id=k.ticket_id JOIN crm.category s ON s.id=t.subcategory_id
                                 WHERE lower(k.assigned_to)=lower(%s) AND k.status NOT IN ('DONE','CANCELLED') ORDER BY t.priority, k.due_at NULLS LAST, k.id""", (by,)))


# ------------------------------------------------------------------ Billing commands from a ticket
def request_adjustment(ref: str, body: dict, by: str) -> dict:
    """A credit / debit note asked for from the ticket. Billing's own rules, limits and approvals apply; the outcome
    comes back as an AdjustmentDecided event and is written on the ticket."""
    with db.connect() as c:
        t = _load(c, ref)
        _guard_work(t, by)
    if not t["acc_no"]:
        raise HTTPException(400, "Link the ticket to an account first")
    pending = [r for r in (t["billing_refs"] or []) if r.startswith("ADJ") and (port.adjustment_status(r) or {}).get("status") == "PENDING"]
    if pending and not body.get("another"):
        raise HTTPException(409, f"{pending[0]} from this ticket is still waiting for approval in Billing")
    r = port.request_adjustment(t["acc_no"], body.get("kind") or "CREDIT", body.get("category") or ADJ_CATEGORY.get(t["sub_code"], "OTHER"), body.get("lines") or [],
                                body.get("particulars") or f"{t['sub_name']}: {t['short_message']}", by, ref, body.get("documents"))
    no = r.get("adj_no") or r.get("doc_no") or str(r.get("id"))
    with db.connect() as c:
        c.execute("UPDATE crm.ticket SET billing_refs = array_append(billing_refs, %s) WHERE id=%s", (no, t["id"]))
        _comment(c, t["id"], f"Bill adjustment {no} requested in Billing ({r.get('status', 'pending').lower()}); total {r.get('total')}", by)
        if t["status"] == "ASSIGNED":
            _set_status(c, t, "IN_PROGRESS", by, "Adjustment requested")
    return r


def request_service(ref: str, body: dict, by: str) -> dict:
    """Change of details, closure, ownership … raised in Billing's request workflow (with its approvals)."""
    with db.connect() as c:
        t = _load(c, ref)
        _guard_work(t, by)
    kind = body.get("kind") or t["service_kind"]
    if not kind or not t["acc_no"]:
        raise HTTPException(400, "This ticket has no account service to request")
    if kind == "OWNERSHIP":
        kind = "DETAILS_UPDATE"
    r = port.request_service(kind, t["acc_no"], {"details": body.get("details") or {}, "description": f"From CRM ticket {ref}",
                                                 "documents": body.get("documents") or []}, by)
    with db.connect() as c:
        c.execute("UPDATE crm.ticket SET billing_refs = array_append(billing_refs, %s) WHERE id=%s", (r["ref"], t["id"]))
        _comment(c, t["id"], f"Service request {r['ref']} raised in Billing ({kind.replace('_', ' ').lower()})", by)
    return r


# ------------------------------------------------------------------ outages (one master ticket, many customers)
def outages(status: str = "ACTIVE") -> list:
    return plain(db.fetch_all("""SELECT o.*, (SELECT count(*) FROM crm.ticket t WHERE t.outage_id=o.id) tickets FROM crm.outage o
                                 WHERE (%s='' OR o.status=%s) ORDER BY o.id DESC LIMIT 100""", (status, status)))


def create_outage(body: dict, by: str) -> dict:
    zones = [z for z in body.get("zones") or [] if z]
    if not zones:
        raise HTTPException(400, "Choose the affected zones")
    with db.connect() as c:
        ref = next_ref(c, "OUT")
        oid = c.execute("""INSERT INTO crm.outage (ref, kind, zones, cause, public_text, eta, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (ref, (body.get("kind") or "UNPLANNED").upper(), zones, body.get("cause"), body.get("public_text"), body.get("eta") or None, by)).fetchone()[0]
        n = c.execute("""UPDATE crm.ticket t SET outage_id=%s FROM crm.category s WHERE s.id=t.subcategory_id AND s.code IN ('TEC-NOWATER','TEC-PRESSURE')
                         AND t.zone = ANY(%s) AND t.status = ANY(%s) AND t.outage_id IS NULL""", (oid, zones, list(OPEN))).rowcount
        audit("crm_outage", ref, "CREATE", body, by, c)
    return {"id": oid, "ref": ref, "linked": n}


def restore_outage(ref: str, body: dict, by: str) -> dict:
    text = (body.get("resolution_public") or "Water supply has been restored in your area").strip()
    with db.connect() as c:
        o = _one(c, "SELECT * FROM crm.outage WHERE ref=%s FOR UPDATE", (ref,))
        if not o or o["status"] != "ACTIVE":
            raise HTTPException(400, "Outage not found or already restored")
        c.execute("UPDATE crm.outage SET status='RESTORED', restored_at=now() WHERE id=%s", (o["id"],))
        refs = [r["ref"] for r in _all(c, "SELECT ref FROM crm.ticket WHERE outage_id=%s AND status = ANY(%s)", (o["id"], list(OPEN)))]
        audit("crm_outage", ref, "RESTORE", {"tickets": refs}, by, c)
    for r in refs:
        resolve(r, {"resolution_code": "FIXED", "resolution_public": text}, "system")
    return {"resolved": len(refs)}


# ------------------------------------------------------------------ staff notifications (the bell)
def my_notifications(by: str, unread_only: bool = False) -> dict:
    rows = db.fetch_all(f"""SELECT n.id, n.body, n.created_at, n.read_at, t.ref FROM crm.notification n LEFT JOIN crm.ticket t ON t.id=n.ticket_id
                            WHERE n.channel='STAFF' AND lower(n.to_user)=lower(%s) {'AND n.read_at IS NULL' if unread_only else ''}
                            ORDER BY n.id DESC LIMIT 50""", (by,))
    n = db.fetch_one("SELECT count(*) n FROM crm.notification WHERE channel='STAFF' AND lower(to_user)=lower(%s) AND read_at IS NULL", (by,))["n"]
    return {"rows": plain(rows), "unread": n}


def read_notifications(by: str, ids: list | None = None):
    if ids:
        db.execute("UPDATE crm.notification SET read_at=now() WHERE channel='STAFF' AND lower(to_user)=lower(%s) AND id = ANY(%s)", (by, ids))
    else:
        db.execute("UPDATE crm.notification SET read_at=now() WHERE channel='STAFF' AND lower(to_user)=lower(%s) AND read_at IS NULL", (by,))
    return {"ok": True}
