"""Marketing (v3.13): campaigns, the lead pipeline, follow-ups, conversion to applications and the link to the CRM.

Pipeline   NEW -> CONTACTED -> QUALIFIED -> APPLIED (application registered) -> CONNECTED (account ON); LOST with a reason
Campaigns  channel, target areas and service, budget and targets; results: leads, applications, connections, cost per connection
Prospects  ready-made target lists from the customer base: water-only accounts in sewered zones (add sewer), sewer-only
           accounts (add water), dormant / closed accounts (win back)

CRM link (the CRM module comes later; everything it needs is here):
  inbound   /api/integration/v1/...  with the X-CRM-Key header (key issued under Marketing -> CRM link): create / update leads by the CRM's
            id, look up an application by its payment tag, an account summary, raise a complaint ticket, read the catalogue
  outbound  every business event (lead.created, lead.updated, application.submitted, application.stage, account.opened) goes to the
            outbox (cis_crm_events). With a webhook URL set, events are POSTed with an HMAC-SHA256 signature (X-Signature);
            without one the CRM pulls them (GET /api/integration/v1/events?after=ID) and acknowledges them.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import urllib.request
from datetime import date, timedelta

from fastapi import HTTPException

from .. import config, db, refdata
from .common import audit, need_user, next_ref, plain, save_setting, setting

CHANNELS = {"DOOR_TO_DOOR": "Door to door", "SMS": "Bulk SMS", "RADIO": "Radio / TV", "SOCIAL": "Social media", "ROADSHOW": "Roadshow / open day",
            "BARAZA": "Community baraza", "REFERRAL": "Customer referral", "DEVELOPER": "Developers & landlords", "BILL_INSERT": "Message on the bill",
            "OTHER": "Other"}
SOURCES = {"WALK_IN": "Walk-in", "PHONE": "Phone call", "PORTAL": "Self-service portal", "FIELD": "Field staff", "CAMPAIGN": "Campaign",
           "REFERRAL": "Referral", "CRM": "External CRM", "CUSTOMER_CARE": "Customer care (CRM ticket)", "DATA": "Customer data (prospect list)",
           "SOCIAL": "Social media"}
# v4.10: who the request comes from; it sets the applicant type (and for government the tariff category) on the application
REQUEST_FROM = {"OWNER": "Property owner", "TENANT": "Tenant", "INSTITUTION": "Institution / company", "GOVERNMENT": "Government agency"}
APPLICANT_OF = {"OWNER": "OWNER", "TENANT": "TENANT", "INSTITUTION": "COMPANY", "GOVERNMENT": "GOVERNMENT"}
STATUSES = ["NEW", "CONTACTED", "QUALIFIED", "APPLIED", "CONNECTED", "LOST"]
STATUS_LABEL = {"NEW": "New", "CONTACTED": "Contacted", "QUALIFIED": "Qualified", "APPLIED": "Applied", "CONNECTED": "Connected", "LOST": "Lost"}
SEGMENTS = {"DOMESTIC": "Domestic household", "LANDLORD": "Landlord / flats", "DEVELOPER": "Developer / estate", "COMMERCIAL": "Commercial",
            "INSTITUTION": "School / institution", "INFORMAL": "Informal settlement (yard tap / kiosk)"}
INTERESTS = {"NEW_WATER": "New water connection", "NEW_SEWER": "New sewer connection", "WATER_SEWER": "Water and sewer",
             "ADD_SEWER": "Add sewer to a water account", "ADD_WATER": "Add water to a sewer account", "RECONNECT": "Win back (reconnection)"}
LOST_REASONS = ["Too expensive", "No network near the plot", "Has another source (borehole / vendor)", "Not interested now",
                "Ownership / landlord issue", "Could not reach", "Duplicate"]
ACTIVITY_KINDS = {"CALL": "Call", "SMS": "SMS", "VISIT": "Site visit", "MEETING": "Meeting", "NOTE": "Note"}
EVENTS = ["lead.created", "lead.updated", "application.submitted", "application.stage", "account.opened"]


def options():
    return {"channels": CHANNELS, "sources": SOURCES, "statuses": STATUS_LABEL, "segments": SEGMENTS, "interests": INTERESTS,
            "lost_reasons": LOST_REASONS, "activity_kinds": ACTIVITY_KINDS, "events": EVENTS, "request_from": REQUEST_FROM,
            "staff": plain(db.fetch_all("""SELECT u.username, u.full_name FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                                           WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND (p.rights->'marketing') ? 'edit' ORDER BY 1""")),
            "campaigns": plain(db.fetch_all("SELECT id, code, name, status FROM cis_campaigns ORDER BY status='CLOSED', id DESC"))}


# ------------------------------------------------------------------ CRM outbox
def crm_settings(public: bool = True) -> dict:
    s = setting("crm") or {}
    if public:
        cc = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE t.status NOT IN ('RESOLVED','CLOSED','CANCELLED')) open
                               FROM cis_leads l JOIN crm.ticket t ON t.ref=l.crm_ticket""")
        return {"customer_care": s.get("customer_care", True), "linked": plain(cc),
                "linked_rows": plain(db.fetch_all("""SELECT l.id, l.lead_no, l.name, l.status lead_status, t.ref, t.status, t.assigned_to, t.updated_at
                                                     FROM cis_leads l JOIN crm.ticket t ON t.ref=l.crm_ticket ORDER BY t.updated_at DESC LIMIT 30""")),
                "enabled": bool(s.get("enabled")), "webhook_url": s.get("webhook_url") or "", "events": s.get("events") or EVENTS,
                "key_set": bool(s.get("key_hash")), "key_hint": s.get("key_hint"), "key_at": s.get("key_at"),
                "secret_set": bool(s.get("webhook_secret")),
                "outbox": {r["status"]: r["n"] for r in db.fetch_all("SELECT status, count(*) n FROM cis_crm_events GROUP BY 1")},
                "base_url": (os.getenv("PUBLIC_BASE_URL") or "").rstrip("/") + "/api/integration/v1"}
    return s


def save_crm_settings(body: dict, by):
    by = need_user(by)
    s = crm_settings(False)
    if "webhook_url" in body:
        u = (body.get("webhook_url") or "").strip()
        if u and not u.startswith("https://") and not u.startswith("http://localhost"):
            raise HTTPException(400, "The webhook must be an https:// address")
        s["webhook_url"] = u
    if "enabled" in body:
        s["enabled"] = bool(body["enabled"])
    if "customer_care" in body:
        s["customer_care"] = bool(body["customer_care"])
    if "events" in body:
        s["events"] = [e for e in body["events"] if e in EVENTS]
    if not s.get("webhook_secret"):
        s["webhook_secret"] = secrets.token_hex(24)
    save_setting("crm", {k: v for k, v in s.items()}, by)
    return crm_settings()


def new_key(by):
    """Issue a new API key for the CRM (shown once; only its hash is kept). The old key stops working."""
    by = need_user(by)
    s = crm_settings(False)
    key = "crm_" + secrets.token_urlsafe(32)
    s.update(key_hash=hashlib.sha256(key.encode()).hexdigest(), key_hint=key[:8] + "…" + key[-4:], key_at=date.today().isoformat())
    if not s.get("webhook_secret"):
        s["webhook_secret"] = secrets.token_hex(24)
    db.execute("INSERT INTO cis_settings (key, value, updated_by) VALUES ('crm',%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, "
               "updated_by=EXCLUDED.updated_by, updated_at=now()", (json.dumps(s), by))
    audit("settings", "crm", "NEW_KEY", {"hint": s["key_hint"]}, by)      # never the key itself
    return {"key": key, "hint": s["key_hint"], "webhook_secret": s["webhook_secret"]}


def check_key(key: str | None):
    s = crm_settings(False)
    if not s.get("enabled") or not s.get("key_hash"):
        raise HTTPException(503, "The CRM link is not switched on")
    if not key or not hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), s["key_hash"]):
        raise HTTPException(401, "Invalid CRM key")


def emit(conn, event: str, entity: str, ref: str, payload: dict):
    """Record a business event for the CRM (inside the caller's transaction); pushed to the webhook when one is set."""
    try:
        conn.execute("INSERT INTO cis_crm_events (event, entity, ref, payload) VALUES (%s,%s,%s,%s)",
                     (event, entity, ref, json.dumps(payload, default=str)))
    except Exception:       # noqa: BLE001 - the CRM must never block the business transaction
        return
    _to_ticket(conn, event, entity, ref, payload)
    s = setting("crm") or {}
    if s.get("enabled") and s.get("webhook_url"):
        threading.Timer(1.5, lambda: _safe_dispatch()).start()


EVENT_TEXT = {"lead.created": "Lead registered", "lead.updated": "Lead updated", "application.submitted": "Application registered",
              "application.stage": "Application moved on", "account.opened": "Account opened — connected"}


def _to_ticket(conn, event: str, entity: str, ref: str, payload: dict):
    """v4.10: the built-in Customer care module is the CRM. A lead linked to a ticket gets every marketing event as an internal
    note on that ticket, so customer care sees the lead's progress (contacts, application, stage, account) where they work."""
    if not (setting("crm") or {}).get("customer_care", True):
        return
    try:
        if entity == "lead":
            row = conn.execute("SELECT crm_ticket FROM cis_leads WHERE lead_no=%s", (ref,)).fetchone()
        else:
            row = conn.execute("""SELECT l.crm_ticket FROM cis_applications a JOIN cis_leads l ON l.id=a.lead_id
                                  WHERE a.app_no=%s OR a.pay_tag=%s OR a.acc_no=%s LIMIT 1""", (ref, ref, ref)).fetchone()
        if not row or not row[0]:
            return
        t = conn.execute("SELECT id FROM crm.ticket WHERE ref=%s", (row[0],)).fetchone()
        if not t:
            return
        bits = [f"{k.replace('_', ' ')}: {v}" for k, v in payload.items() if v not in (None, "") and k not in ("lead_no", "crm_id", "note")][:8]
        conn.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body, visibility) VALUES (%s,'SYSTEM','marketing',%s,'INTERNAL')",
                     (t[0], f"{EVENT_TEXT.get(event, event)} ({ref})" + (" — " + "; ".join(bits) if bits else "")))
        conn.execute("UPDATE crm.ticket SET updated_at=now() WHERE id=%s", (t[0],))
    except Exception:       # noqa: BLE001 - never block the business transaction
        return


def to_customer_care(lid: int, by) -> dict:
    """Open (or show) the Customer care ticket for a lead: a 'New connection follow-up' enquiry that carries the lead's details."""
    by = need_user(by)
    ld = db.fetch_one("SELECT * FROM cis_leads WHERE id=%s", (lid,))
    if not ld:
        raise HTTPException(404, "Lead not found")
    if ld.get("crm_ticket") and db.fetch_one("SELECT 1 FROM crm.ticket WHERE ref=%s", (ld["crm_ticket"],)):
        return {"ref": ld["crm_ticket"], "existing": True}
    from ..crm import tickets as T
    t = T.create({"subcategory": "CON-NEW-FU", "kind": "ENQUIRY", "acc_no": ld["acc_no"] if ld["acc_no"] else None,
                  "contact_name": ld["name"], "contact_phone": ld["phone"], "contact_email": ld["email"], "zone": ld["zone"],
                  "latitude": plain(ld["latitude"]), "longitude": plain(ld["longitude"]), "landmark": ld["location"],
                  "short_message": f"New connection enquiry — lead {ld['lead_no']} ({INTERESTS.get(ld['interest'] or '', ld['interest'] or 'new connection').lower()})",
                  "detailed_message": "\n".join(f"{k}: {v}" for k, v in (("From", REQUEST_FROM.get(ld.get("request_from") or "", "")),
                                                                        ("Plot", ld["plot_no"]), ("Scheme / zone / route", " / ".join(x for x in (ld.get("scheme"), ld["zone"], ld.get("route")) if x)),
                                                                        ("Houses / units", ld["households"]), ("Note", ld["note"])) if v),
                  "fields": {"lead_no": ld["lead_no"]}, "force": True, "lead_id": lid}, by, "WALK_IN", strict=False)
    db.execute("UPDATE cis_leads SET crm_ticket=%s, updated_at=now() WHERE id=%s", (t["ref"] if "ref" in t else t["ticket"]["ref"], lid))
    ref = t.get("ref") or t["ticket"]["ref"]
    audit("lead", ld["lead_no"], "CUSTOMER_CARE", {"ticket": ref}, by)
    return {"ref": ref, "existing": False}


def lead_from_ticket(c, t: dict, by: str):
    """A Customer care 'New connection follow-up' ticket with no account becomes a lead in Marketing (and they stay linked)."""
    if not (setting("crm") or {}).get("customer_care", True):
        return None
    if c.execute("SELECT 1 FROM cis_leads WHERE crm_ticket=%s", (t["ref"],)).fetchone():
        return None
    no = next_ref(c, "LD")
    c.execute("""INSERT INTO cis_leads (lead_no, name, phone, email, zone, latitude, longitude, location, source, interest, status, note, crm_ticket, created_by)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'CUSTOMER_CARE','NEW_WATER','NEW',%s,%s,%s)""",
              (no, t.get("contact_name") or "(from Customer care)", t.get("contact_phone"), t.get("contact_email"), t.get("zone"), t.get("latitude"),
               t.get("longitude"), t.get("landmark"), t.get("short_message"), t["ref"], by))
    c.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body, visibility) VALUES (%s,'SYSTEM','marketing',%s,'INTERNAL')",
              (t["id"], f"Lead {no} opened in Marketing for the follow-up; its progress is noted here."))
    return no


def nearest(lat: float, lon: float, limit: int = 5) -> dict:
    """The network nearest a point: the routes of the closest metered accounts (distance in metres), best first."""
    rows = db.fetch_all("""WITH p AS (SELECT a.scheme, a.zone, a.route,
                                 6371000 * 2 * asin(sqrt(power(sin(radians(a.latitude::float8 - %s) / 2), 2)
                                   + cos(radians(%s)) * cos(radians(a.latitude::float8)) * power(sin(radians(a.longitude::float8 - %s) / 2), 2))) d
                             FROM cis_accounts a
                            WHERE a.latitude IS NOT NULL AND a.longitude IS NOT NULL AND a.latitude <> 0 AND a.route IS NOT NULL
                              AND a.latitude BETWEEN %s - 0.2 AND %s + 0.2 AND a.longitude BETWEEN %s - 0.2 AND %s + 0.2)
                           SELECT scheme, zone, route, round(min(d)) metres, count(*) FILTER (WHERE d < 500) within_500m
                             FROM p GROUP BY 1, 2, 3 ORDER BY min(d) LIMIT %s""", (lat, lat, lon, lat, lat, lon, lon, limit))
    out = plain(rows)
    return {"routes": out, "best": out[0] if out else None,
            "note": None if out else "No metered accounts with GPS within about 20 km: choose the scheme, zone and route yourself."}


def _safe_dispatch():
    try:
        dispatch()
    except Exception:       # noqa: BLE001
        pass


def dispatch(limit: int = 50, ids: list | None = None):
    s = crm_settings(False)
    if not (s.get("enabled") and s.get("webhook_url")):
        return {"sent": 0, "failed": 0, "note": "No webhook set: the CRM pulls the events"}
    rows = db.fetch_all("SELECT * FROM cis_crm_events WHERE status IN ('PENDING','FAILED') AND attempts < 10 "
                        + ("AND id = ANY(%s) " if ids else "") + "ORDER BY id LIMIT %s", ((ids, limit) if ids else (limit,)))
    allowed = set(s.get("events") or EVENTS)
    sent = failed = 0
    for r in rows:
        if r["event"] not in allowed:
            db.execute("UPDATE cis_crm_events SET status='SENT', sent_at=now(), error='not subscribed' WHERE id=%s", (r["id"],))
            continue
        body = json.dumps({"id": r["id"], "event": r["event"], "entity": r["entity"], "ref": r["ref"], "at": str(r["created_at"]),
                           "data": r["payload"]}, default=str).encode()
        sig = hmac.new((s.get("webhook_secret") or "").encode(), body, hashlib.sha256).hexdigest()
        req = urllib.request.Request(s["webhook_url"], data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-Signature": sig, "X-Event": r["event"]})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:      # noqa: S310 - admin-configured https URL
                ok = 200 <= resp.status < 300
                err = None if ok else f"HTTP {resp.status}"
        except Exception as e:      # noqa: BLE001
            ok, err = False, str(e)[:300]
        db.execute("UPDATE cis_crm_events SET status=%s, attempts=attempts+1, error=%s, sent_at=CASE WHEN %s THEN now() END WHERE id=%s",
                   ("SENT" if ok else "FAILED", err, ok, r["id"]))
        sent += ok
        failed += not ok
    return {"sent": sent, "failed": failed}


def events(status: str = "", after: int = 0, limit: int = 200):
    w, a = ["id > %s"], [after]
    if status:
        w.append("status=%s"); a.append(status)
    return plain(db.fetch_all(f"SELECT * FROM cis_crm_events WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT %s", (*a, min(limit, 1000))))


# ------------------------------------------------------------------ campaigns
def campaigns():
    rows = db.fetch_all("""SELECT cp.*,
              (SELECT count(*) FROM cis_leads l WHERE l.campaign_id=cp.id) leads,
              (SELECT count(*) FROM cis_leads l WHERE l.campaign_id=cp.id AND l.status NOT IN ('NEW')) contacted,
              (SELECT count(*) FROM cis_applications ap WHERE ap.campaign_id=cp.id) applied,
              (SELECT count(*) FROM cis_applications ap WHERE ap.campaign_id=cp.id AND ap.status='ACTIVE') connected,
              (SELECT coalesce(sum(p.amount),0) FROM cis_payments p JOIN cis_applications ap ON ap.id=p.application_id
                 WHERE ap.campaign_id=cp.id AND p.status='POSTED') collected
           FROM cis_campaigns cp ORDER BY (cp.status IN ('RUNNING','PLANNED')) DESC, cp.id DESC""")
    out = plain(rows)
    for r in out:
        r["conversion"] = round(100 * r["connected"] / r["leads"], 1) if r["leads"] else None
        r["cost_per_connection"] = round(float(r["budget"]) / r["connected"], 0) if r.get("budget") and r["connected"] else None
        r["progress"] = round(100 * r["connected"] / r["target_connections"], 0) if r.get("target_connections") else None
    return {"rows": out, "channels": CHANNELS}


def save_campaign(body: dict, by):
    by = need_user(by)
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Name the campaign")
    if body.get("channel") and body["channel"] not in CHANNELS:
        raise HTTPException(400, "Choose the channel from the list")
    if body.get("start_date") and body.get("end_date") and body["end_date"] < body["start_date"]:
        raise HTTPException(400, "The campaign ends before it starts")
    if body.get("status") and body["status"] not in ("PLANNED", "RUNNING", "PAUSED", "CLOSED"):
        raise HTTPException(400, "Unknown campaign status")
    for k in ("budget", "target_leads", "target_connections"):
        if body.get(k) not in (None, "") and float(body[k]) < 0:
            raise HTTPException(400, f"{k.replace('_', ' ').capitalize()} cannot be negative")
    cols = ["name", "channel", "target_service", "zones", "start_date", "end_date", "budget", "target_leads", "target_connections", "offer",
            "status", "crm_id", "note"]
    vals = {k: (body.get(k) if body.get(k) != "" else None) for k in cols if k in body}
    with db.connect() as c:
        if body.get("id"):
            c.execute(f"UPDATE cis_campaigns SET {', '.join(f'{k}=%s' for k in vals)} WHERE id=%s", (*vals.values(), body["id"]))
            code = c.execute("SELECT code FROM cis_campaigns WHERE id=%s", (body["id"],)).fetchone()[0]
            cid = body["id"]
        else:
            n = next_ref(c, "CMP")
            code = "CMP" + n[5:7] + n.split("-")[1]
            cid = c.execute(f"INSERT INTO cis_campaigns (code, created_by, {', '.join(vals)}) VALUES (%s,%s,{', '.join(['%s'] * len(vals))}) RETURNING id",
                            (code, by, *vals.values())).fetchone()[0]
        audit("campaign", code, "SAVE", vals, by, c)
    return {"id": cid, "code": code}


# ------------------------------------------------------------------ leads
LEAD_SQL = """SELECT l.*, cp.name campaign_name, ap.app_no, ap.status app_status, ap.acc_no app_acc,
                     (current_date - l.created_at::date) age_days
              FROM cis_leads l LEFT JOIN cis_campaigns cp ON cp.id=l.campaign_id LEFT JOIN cis_applications ap ON ap.id=l.application_id"""


def leads(status: str = "", q: str = "", campaign_id: int | None = None, assigned_to: str = "", due: str = "", source: str = "",
          limit: int = 500):
    w, a = ["TRUE"], []
    if status == "OPEN":
        w.append("l.status IN ('NEW','CONTACTED','QUALIFIED')")
    elif status:
        w.append("l.status=%s"); a.append(status)
    if campaign_id:
        w.append("l.campaign_id=%s"); a.append(campaign_id)
    if assigned_to:
        w.append("lower(l.assigned_to)=lower(%s)"); a.append(assigned_to)
    if source:
        w.append("l.source=%s"); a.append(source)
    if due == "TODAY":
        w.append("l.follow_up = current_date AND l.status IN ('NEW','CONTACTED','QUALIFIED')")
    elif due == "OVERDUE":
        w.append("l.follow_up < current_date AND l.status IN ('NEW','CONTACTED','QUALIFIED')")
    if q:
        w.append("(l.name ILIKE %s OR l.phone ILIKE %s OR l.location ILIKE %s OR l.lead_no ILIKE %s OR l.plot_no ILIKE %s OR l.crm_id ILIKE %s)")
        a += [f"%{q}%"] * 6
    rows = db.fetch_all(f"{LEAD_SQL} WHERE {' AND '.join(w)} ORDER BY l.follow_up NULLS LAST, l.id DESC LIMIT %s", (*a, limit))
    funnel = {r["status"]: r["n"] for r in db.fetch_all("SELECT status, count(*) n FROM cis_leads GROUP BY 1")}
    return {"rows": plain(rows), "funnel": funnel, "statuses": STATUS_LABEL}


def lead(lid: int):
    r = db.fetch_one(f"{LEAD_SQL} WHERE l.id=%s", (lid,))
    if not r:
        raise HTTPException(404, "Lead not found")
    acts = db.fetch_all("SELECT * FROM cis_lead_activities WHERE lead_id=%s ORDER BY at DESC", (lid,))
    t = db.fetch_one("SELECT ref, status, assigned_to, dept, resolution_due FROM crm.ticket WHERE ref=%s", (r["crm_ticket"],)) if r.get("crm_ticket") else None
    return {"lead": plain(r), "activities": plain(acts), "ticket": plain(t) if t else None}


def _norm_phone(p):
    p = "".join(ch for ch in str(p or "") if ch.isdigit())
    return p[-9:] if len(p) >= 9 else p


def save_lead(body: dict, by, channel: str = "STAFF"):
    by = need_user(by)
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Enter the prospect's name")
    if not (body.get("phone") or body.get("email")) and not body.get("id") and not body.get("acc_no"):
        raise HTTPException(400, "Enter a phone number or an email to follow up")
    if body.get("status") and body["status"] not in STATUSES:
        raise HTTPException(400, "Unknown lead status")
    if body.get("status") == "LOST" and not (body.get("lost_reason") or "").strip():
        raise HTTPException(400, "Say why the lead was lost")
    if body.get("interest") and body["interest"] not in INTERESTS and body["interest"] not in INTERESTS.values():
        pass        # free text is kept (older leads)
    if body.get("campaign_id") and not db.fetch_one("SELECT 1 FROM cis_campaigns WHERE id=%s", (body["campaign_id"],)):
        raise HTTPException(400, "Unknown campaign")
    if not body.get("id") and body.get("phone") and not body.get("force"):
        dup = db.fetch_one("""SELECT lead_no, name, status FROM cis_leads WHERE status IN ('NEW','CONTACTED','QUALIFIED')
                              AND right(regexp_replace(coalesce(phone,''),'\\D','','g'), 9) = %s LIMIT 1""", (_norm_phone(body["phone"]),))
        if dup:
            raise HTTPException(409, f"{dup['name']} ({dup['lead_no']}) is an open lead with this phone: update it instead, or save again to add anyway")
    if body.get("request_from") and body["request_from"] not in REQUEST_FROM:
        raise HTTPException(400, "Choose who the request comes from: owner, tenant, institution or government agency")
    if body.get("route") or body.get("zone"):          # v4.10: scheme / zone / route are the network's own, kept consistent
        from .schemes import check
        body["scheme"] = check(body.get("scheme") or None, body.get("zone") or None, body.get("route") or None) or body.get("scheme")
    cols = ["name", "phone", "email", "location", "zone", "plot_no", "latitude", "longitude", "source", "campaign", "campaign_id", "interest",
            "status", "assigned_to", "follow_up", "note", "service", "category", "segment", "households", "lost_reason", "crm_id", "acc_no",
            "request_from", "scheme", "route", "crm_ticket"]
    vals = {k: (body.get(k) if body.get(k) != "" else None) for k in cols if k in body}
    if vals.get("assigned_to"):                  # v4.12: only an active user can be given a lead (unchanged values pass)
        was = (db.fetch_one("SELECT assigned_to FROM cis_leads WHERE id=%s", (body["id"],)) or {}).get("assigned_to") if body.get("id") else None
        if (was or "").lower() != str(vals["assigned_to"]).lower():
            from ..auth.workload import require_active
            require_active(vals["assigned_to"], "officer")
    if vals.get("campaign_id") and not vals.get("campaign"):
        vals["campaign"] = db.fetch_one("SELECT name FROM cis_campaigns WHERE id=%s", (vals["campaign_id"],))["name"]
    with db.connect() as c:
        if body.get("id"):
            old = c.execute("SELECT lead_no, status FROM cis_leads WHERE id=%s", (body["id"],)).fetchone()
            if not old:
                raise HTTPException(404, "Lead not found")
            c.execute(f"UPDATE cis_leads SET {', '.join(f'{k}=%s' for k in vals)}, updated_at=now() WHERE id=%s", (*vals.values(), body["id"]))
            no, lid = old[0], body["id"]
            if vals.get("status") and vals["status"] != old[1]:
                c.execute("INSERT INTO cis_lead_activities (lead_id, kind, outcome, note, by_user) VALUES (%s,'STATUS',%s,%s,%s)",
                          (lid, vals["status"], vals.get("lost_reason"), by))
            emit(c, "lead.updated", "lead", no, {"lead_no": no, "crm_id": vals.get("crm_id"), **{k: v for k, v in vals.items() if k != "note"}})
        else:
            no = next_ref(c, "LD")
            vals.setdefault("status", "NEW")
            vals.setdefault("source", "CAMPAIGN" if vals.get("campaign_id") else ("CRM" if channel == "CRM" else "WALK_IN"))
            lid = c.execute(f"INSERT INTO cis_leads (lead_no, created_by, {', '.join(vals)}) VALUES (%s,%s,{', '.join(['%s'] * len(vals))}) RETURNING id",
                            (no, by, *vals.values())).fetchone()[0]
            if channel != "CRM":
                emit(c, "lead.created", "lead", no, {"lead_no": no, **{k: v for k, v in vals.items()}})
        audit("lead", no, "SAVE", vals, by, c)
    return {"id": lid, "lead_no": no}


def add_activity(lid: int, body: dict, by):
    by = need_user(by)
    kind = (body.get("kind") or "").upper()
    if kind not in ACTIVITY_KINDS:
        raise HTTPException(400, "Choose call, SMS, visit, meeting or note")
    if not (body.get("note") or body.get("outcome") or "").strip():
        raise HTTPException(400, "Write what happened")
    ld = db.fetch_one("SELECT * FROM cis_leads WHERE id=%s", (lid,))
    if not ld:
        raise HTTPException(404, "Lead not found")
    with db.connect() as c:
        c.execute("INSERT INTO cis_lead_activities (lead_id, kind, outcome, note, next_date, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
                  (lid, kind, body.get("outcome"), body.get("note"), body.get("next_date") or None, by))
        c.execute("""UPDATE cis_leads SET last_contact=now(), updated_at=now(), follow_up=coalesce(%s, follow_up),
                     status=CASE WHEN status='NEW' AND %s <> 'NOTE' THEN 'CONTACTED' ELSE status END WHERE id=%s""",
                  (body.get("next_date") or None, kind, lid))
        if kind == "SMS" and body.get("send") and ld["phone"]:
            from .messaging import queue_sms
            queue_sms(c, ld["phone"], body.get("note"), None, "marketing", by)
        emit(c, "lead.updated", "lead", ld["lead_no"], {"lead_no": ld["lead_no"], "crm_id": ld["crm_id"], "activity": kind,
                                                        "outcome": body.get("outcome"), "next_date": body.get("next_date")})
    return lead(lid)


def convert(lid: int):
    """What the new connection form (or the add-service request) is pre-filled with."""
    ld = db.fetch_one("SELECT * FROM cis_leads WHERE id=%s", (lid,))
    if not ld:
        raise HTTPException(404, "Lead not found")
    if ld["status"] in ("APPLIED", "CONNECTED"):
        raise HTTPException(400, "This lead already has an application")
    if ld["interest"] in ("ADD_SEWER", "ADD_WATER") and ld["acc_no"]:
        return {"kind": "ADD_SERVICE", "acc_no": ld["acc_no"], "service": "SEWER" if ld["interest"] == "ADD_SEWER" else "WATER", "lead_id": lid}
    svc = ld["service"] or {"NEW_SEWER": "SEWER_ONLY", "WATER_SEWER": "WATER_AND_SEWER"}.get(ld["interest"] or "", "WATER_ONLY")
    return {"kind": "APPLICATION", "lead_id": lid, "campaign_id": ld["campaign_id"], "crm_id": ld["crm_id"],
            "prefill": {"name": ld["name"], "phone": ld["phone"], "email": ld["email"], "zone": ld["zone"], "plot_no": ld["plot_no"],
                        "scheme": ld.get("scheme"), "route": ld.get("route"), "request_from": ld.get("request_from"),
                        "applicant_type": APPLICANT_OF.get(ld.get("request_from") or "", "OWNER"),
                        "landmark": ld["location"], "latitude": plain(ld["latitude"]), "longitude": plain(ld["longitude"]), "service": svc,
                        "category": ld["category"] or ("GOVERNMENT" if ld.get("request_from") == "GOVERNMENT" else None), "households": ld["households"], "lead_id": lid, "campaign_id": ld["campaign_id"],
                        "crm_id": ld["crm_id"]}}


# ------------------------------------------------------------------ dashboard & prospects
def dashboard(days: int = 90):
    since = date.today() - timedelta(days=days)
    funnel = {r["status"]: r["n"] for r in db.fetch_all("SELECT status, count(*) n FROM cis_leads WHERE created_at >= %s GROUP BY 1", (since,))}
    total = sum(funnel.values())
    reached = total - funnel.get("NEW", 0)
    applied = funnel.get("APPLIED", 0) + funnel.get("CONNECTED", 0)
    by_source = db.fetch_all("""SELECT coalesce(source,'OTHER') k, count(*) n, count(*) FILTER (WHERE status IN ('APPLIED','CONNECTED')) won,
                                       count(*) FILTER (WHERE status='CONNECTED') connected
                                FROM cis_leads WHERE created_at >= %s GROUP BY 1 ORDER BY 2 DESC""", (since,))
    by_zone = db.fetch_all("""SELECT coalesce(zone,'(not set)') k, count(*) n, count(*) FILTER (WHERE status IN ('APPLIED','CONNECTED')) won
                              FROM cis_leads WHERE created_at >= %s GROUP BY 1 ORDER BY 2 DESC LIMIT 12""", (since,))
    lost = db.fetch_all("SELECT coalesce(lost_reason,'(none given)') k, count(*) n FROM cis_leads WHERE status='LOST' AND created_at >= %s GROUP BY 1 ORDER BY 2 DESC",
                        (since,))
    weekly = db.fetch_all("""SELECT to_char(date_trunc('week', created_at),'YYYY-MM-DD') wk, count(*) n,
                                    count(*) FILTER (WHERE status IN ('APPLIED','CONNECTED')) won
                             FROM cis_leads WHERE created_at >= %s GROUP BY 1 ORDER BY 1""", (date.today() - timedelta(weeks=12),))
    speed = db.fetch_one("""SELECT avg(extract(epoch FROM ap.created_at - l.created_at)/86400) lead_to_app,
                                   avg(extract(epoch FROM ap.paid_at - ap.created_at)/86400) app_to_paid
                            FROM cis_leads l JOIN cis_applications ap ON ap.id=l.application_id WHERE l.created_at >= %s""", (since,))
    due = db.fetch_one("""SELECT count(*) FILTER (WHERE follow_up = current_date) today, count(*) FILTER (WHERE follow_up < current_date) overdue,
                                 count(*) FILTER (WHERE assigned_to IS NULL) unassigned
                          FROM cis_leads WHERE status IN ('NEW','CONTACTED','QUALIFIED')""")
    apps = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE status='ACTIVE') connected, count(*) FILTER (WHERE lead_id IS NOT NULL) from_leads
                           FROM cis_applications WHERE created_at >= %s""", (since,))
    return {"days": days, "funnel": funnel, "total": total, "reach_rate": round(100 * reached / total, 1) if total else None,
            "conversion": round(100 * applied / total, 1) if total else None, "by_source": plain(by_source), "by_zone": plain(by_zone),
            "lost": plain(lost), "weekly": plain(weekly), "speed": plain(speed), "due": plain(due), "applications": plain(apps),
            "sources": SOURCES, "statuses": STATUS_LABEL}


PROSPECTS = {"ADD_SEWER": "Water-only accounts in zones with a sewer line (offer the sewer connection)",
             "ADD_WATER": "Sewer-only accounts (offer a water connection)",
             "WIN_BACK": "Dormant or closed accounts (win back)"}


def prospects(kind: str, zone: str = "", limit: int = 500):
    if kind not in PROSPECTS:
        raise HTTPException(400, "Unknown prospect list")
    w, a = ["NOT EXISTS (SELECT 1 FROM cis_leads l WHERE l.acc_no=x.acc_no AND l.status IN ('NEW','CONTACTED','QUALIFIED','APPLIED'))"], []
    if kind == "ADD_SEWER":
        w += ["x.service = ANY(%s)", "x.status = ANY(%s)",
              "x.zone IN (SELECT DISTINCT zone FROM cis_accounts WHERE service = ANY(%s) AND zone IS NOT NULL)"]
        a += [refdata.service_codes_exact(True, False), refdata.status_codes("active_connection"), refdata.service_codes("sewer")]
        w.append("NOT EXISTS (SELECT 1 FROM cis_requests r WHERE r.acc_no=x.acc_no AND r.kind='ADD_SERVICE' AND r.status IN ('OPEN','IN_PROGRESS','AWAITING_APPROVAL'))")
    elif kind == "ADD_WATER":
        w += ["x.service = ANY(%s)", "x.status = ANY(%s)"]
        a += [refdata.service_codes_exact(False, True), refdata.status_codes("active_connection")]
    else:
        st = [r["code"] for r in refdata.statuses() if r.get("grp") in ("DORMANT", "CLOSED", "DISCONNECTED")]
        w.append("x.status = ANY(%s)"); a.append(st)
    if zone:
        w.append("x.zone=%s"); a.append(zone)
    rows = db.fetch_all(f"""SELECT x.acc_no, x.name, x.mobile phone, x.email, x.zone, x.route, x.plot_no, x.landmark, x.category, x.service, x.status,
                                   x.latitude, x.longitude
                            FROM cis_accounts x WHERE {' AND '.join(w)} ORDER BY x.zone, x.route, x.acc_no LIMIT %s""", (*a, limit))
    zones = db.fetch_all(f"SELECT x.zone k, count(*) n FROM cis_accounts x WHERE {' AND '.join(w)} GROUP BY 1 ORDER BY 2 DESC", a) if not zone else []
    return {"kind": kind, "label": PROSPECTS[kind], "rows": plain(rows), "zones": plain(zones), "kinds": PROSPECTS}


def import_prospects(body: dict, by):
    by = need_user(by)
    kind = body.get("kind")
    accs = [str(x) for x in (body.get("acc_nos") or [])][:2000]
    if not accs:
        raise HTTPException(400, "Choose the accounts to add as leads")
    pool = {r["acc_no"]: r for r in prospects(kind, limit=100000)["rows"]}
    interest = {"ADD_SEWER": "ADD_SEWER", "ADD_WATER": "ADD_WATER", "WIN_BACK": "RECONNECT"}[kind]
    made = []
    for acc in accs:
        r = pool.get(acc)
        if not r:
            continue
        made.append(save_lead({"name": r["name"], "phone": r["phone"], "email": r["email"], "zone": r["zone"], "plot_no": r["plot_no"],
                               "location": r["landmark"], "latitude": r["latitude"], "longitude": r["longitude"], "source": "DATA",
                               "campaign_id": body.get("campaign_id") or None, "interest": interest, "acc_no": acc, "category": r["category"],
                               "assigned_to": body.get("assigned_to") or None, "follow_up": body.get("follow_up") or None,
                               "note": f"From the customer base ({PROSPECTS[kind].split(' (')[0].lower()})", "force": True}, by)["lead_no"])
    return {"created": len(made), "skipped": len(accs) - len(made)}


# ------------------------------------------------------------------ payment tag
def pay_tag(tag: str):
    """What a payment tag (application reference) stands for: for the paybill validation, USSD, agents and the CRM."""
    t = str(tag or "").strip().upper().replace(" ", "").replace("-", "")
    a = db.fetch_one("SELECT * FROM cis_applications WHERE pay_tag=%s OR app_no=%s", (t, t))
    if not a:
        raise HTTPException(404, "No application with this payment tag")
    from .connections import STAGES, _decorate, LIST_SQL
    r = _decorate(db.fetch_all(f"{LIST_SQL} WHERE ap.id=%s", (a["id"],)))[0]
    paid = float(r.get("paid") or 0)
    due_now = max(0.0, float(a["upfront_amount"] or 0) - paid) if a["status"] == "APPROVED" else 0.0
    if a["status"] in ("SUBMITTED", "SURVEY") and float(a.get("survey_fee") or 0) > paid:
        due_now = float(a["survey_fee"]) - paid
    name = a["name"] or ""
    masked = " ".join(w[:1] + "*" * max(0, len(w) - 1) if i else w for i, w in enumerate(name.split()))
    return {"tag": a["pay_tag"] or a["app_no"], "name": masked, "stage": r["stage"], "stage_label": STAGES[r["stage"]],
            "accepts_payment": a["status"] not in ("REJECTED", "CANCELLED"), "amount_due_now": round(due_now, 2), "paid": paid,
            "acc_no": a["acc_no"], "paybill": config.COMPANY["paybill"],
            "note": (f"Account {a['acc_no']} is open: payments with this tag go to it." if a["acc_no"] else
                     "Use this tag as the account number until the account number is issued.")}
