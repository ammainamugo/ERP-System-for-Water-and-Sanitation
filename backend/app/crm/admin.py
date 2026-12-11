"""CRM settings: categories (with fields, documents and stage templates), SLA policies, routing, escalation matrix, templates,
departments and members. Every change is audited."""
import json

from fastapi import HTTPException

from .. import db
from ..cis.common import audit, plain
from . import setup, sla

TRIGGERS = {"PCT": "Share of resolution time used (%)", "UNASSIGNED_MINS": "Unassigned for (minutes)", "P1_BREACH": "P1 past its time",
            "AGE_BUSINESS_DAYS": "Open for (business days)", "REOPENED": "Reopened (times)", "LOW_CSAT": "Customer rating at or below"}
RECIPIENTS = {"ASSIGNEE": "Assignee", "SUPERVISOR": "Department supervisor", "DEPT_MANAGER": "Department manager",
              "CRM_MANAGER": "CRM manager", "MD": "Managing director"}
CLOCKS = {"H24": "Round the clock", "CALENDAR": "Calendar days", "BUSINESS": "Office hours only"}


def everything() -> dict:
    return {
        "general": setup.settings(), "calendar": sla.calendar(),
        "categories": plain(db.fetch_all("SELECT * FROM crm.category ORDER BY sort, id")),
        "policies": plain(db.fetch_all("SELECT * FROM crm.sla_policy ORDER BY resolution_mins NULLS LAST, code")),
        "routing": plain(db.fetch_all("SELECT * FROM crm.routing_rule ORDER BY sort, id")),
        "escalation": plain(db.fetch_all("SELECT * FROM crm.escalation_rule ORDER BY level, id")),
        "templates": plain(db.fetch_all("SELECT * FROM crm.template ORDER BY event, language")),
        "departments": plain(db.fetch_all("SELECT * FROM crm.department ORDER BY name")),
        "members": plain(db.fetch_all("""SELECT m.*, u.full_name FROM crm.member m LEFT JOIN sys_users u ON lower(u.username)=lower(m.username)
                                          ORDER BY m.dept, m.is_supervisor DESC, m.username""")),
        "users": plain(db.fetch_all("SELECT username, full_name FROM sys_users WHERE active AND (expires_at IS NULL OR expires_at > now()) ORDER BY username")),
        "lists": {"channels": setup.CHANNELS, "priorities": setup.PRIORITIES, "statuses": setup.STATUSES, "resolution_codes": setup.RESOLUTION_CODES,
                  "pending_reasons": setup.PENDING_REASONS, "cancel_reasons": setup.CANCEL_REASONS, "task_kinds": setup.TASK_KINDS,
                  "doc_types": setup.DOC_TYPES, "triggers": TRIGGERS, "recipients": RECIPIENTS, "clocks": CLOCKS,
                  "events": list(setup.TEMPLATES), "auto_events": ["AccountReconnected", "PaymentReceived"],
                  "service_kinds": ["DETAILS_UPDATE", "CLOSURE", "OWNERSHIP", "ADD_SERVICE", "TARIFF_REVIEW"]},
    }


def stage_budget(stages: list, resolution_mins: int | None) -> dict:
    total = sum(int(s.get("limit") or 0) for s in stages or [])
    return {"stages_total": total, "resolution_mins": resolution_mins, "ok": not resolution_mins or total <= resolution_mins}


def save_category(body: dict, by: str) -> dict:
    code = (body.get("code") or "").strip().upper()
    if not code or not (body.get("name") or "").strip():
        raise HTTPException(400, "Code and name are required")
    stages = body.get("stages") or []
    keys = [s.get("key") for s in stages]
    if len(set(keys)) != len(keys) or any(not k for k in keys):
        raise HTTPException(400, "Each stage needs its own key")
    if body.get("sla_code") and body["sla_code"] != "CHANNEL":
        pol = db.fetch_one("SELECT resolution_mins FROM crm.sla_policy WHERE code=%s", (body["sla_code"],))
        if not pol:
            raise HTTPException(400, "Unknown SLA policy")
        b = stage_budget(stages, pol["resolution_mins"])
        if not b["ok"]:
            raise HTTPException(400, f"The stage limits add up to {sla.fmt(b['stages_total'])}, more than the policy's {sla.fmt(b['resolution_mins'])}")
    if body.get("default_priority") and body["default_priority"] not in setup.PRIORITIES:
        raise HTTPException(400, "Unknown priority")
    vals = (code, body["name"].strip(), body.get("parent_id") or None, body.get("public_name") or body["name"], body.get("default_priority"),
            body.get("default_dept"), body.get("sla_code"), bool(body.get("requires_dispatch")), bool(body.get("restricted")),
            body.get("required_docs") or [], json.dumps(body.get("fields") or []), body.get("phrases") or [], json.dumps(stages),
            body.get("auto_events") or [], body.get("service_kind") or None, body.get("icon"), int(body.get("sort") or 100), body.get("active", True))
    with db.connect() as c:
        if body.get("id"):
            old = c.execute("SELECT code FROM crm.category WHERE id=%s", (body["id"],)).fetchone()
            if not old:
                raise HTTPException(404, "Category not found")
            c.execute("""UPDATE crm.category SET code=%s, name=%s, parent_id=%s, public_name=%s, default_priority=%s, default_dept=%s, sla_code=%s,
                            requires_dispatch=%s, restricted=%s, required_docs=%s, fields=%s, phrases=%s, stages=%s, auto_events=%s, service_kind=%s, icon=%s,
                            sort=%s, active=%s, version=version+1 WHERE id=%s""", (*vals, body["id"]))
            cid = body["id"]
        else:
            if c.execute("SELECT 1 FROM crm.category WHERE code=%s", (code,)).fetchone():
                raise HTTPException(400, f"Code {code} is already used")
            cid = c.execute("""INSERT INTO crm.category (code, name, parent_id, public_name, default_priority, default_dept, sla_code, requires_dispatch,
                                  restricted, required_docs, fields, phrases, stages, auto_events, service_kind, icon, sort, active)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", vals).fetchone()[0]
        audit("crm_settings", f"category:{code}", "SAVE", body, by, c)
    return {"id": cid}


def save_policy(body: dict, by: str) -> dict:
    code = (body.get("code") or "").strip().upper()
    if not code or not body.get("name"):
        raise HTTPException(400, "Code and name are required")
    if body.get("clock") not in CLOCKS:
        raise HTTPException(400, "Choose the clock")
    mins = int(body.get("resolution_mins") or 0) or None
    if mins and mins > 14 * 9 * 60 and body["clock"] == "BUSINESS":
        raise HTTPException(400, "More than WASREB's 14 business days")
    with db.connect() as c:
        c.execute("""INSERT INTO crm.sla_policy (code, name, resolution_mins, clock, no_breach, source, active) VALUES (%s,%s,%s,%s,%s,%s,%s)
                     ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, resolution_mins=EXCLUDED.resolution_mins, clock=EXCLUDED.clock,
                     no_breach=EXCLUDED.no_breach, source=EXCLUDED.source, active=EXCLUDED.active, version=crm.sla_policy.version+1""",
                  (code, body["name"], mins, body["clock"], bool(body.get("no_breach")), body.get("source"), body.get("active", True)))
        audit("crm_settings", f"sla:{code}", "SAVE", body, by, c)
    return {"ok": True}


def _replace(table: str, cols: tuple, rows: list, by: str, key: str):
    with db.connect() as c:
        c.execute(f"DELETE FROM crm.{table}")
        for r in rows:
            c.execute(f"INSERT INTO crm.{table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", tuple(r.get(k) for k in cols))
        audit("crm_settings", key, "SAVE", rows, by, c)
    return {"ok": True}


def save_routing(rows: list, by: str):
    for r in rows:
        if r.get("target_type") not in ("DEPT", "USER") or not r.get("target"):
            raise HTTPException(400, "Each rule needs a department or user")
        r["method"] = r.get("method") or "LEAST_LOADED"
        r["active"] = r.get("active", True)
        r["sort"] = int(r.get("sort") or 100)
        for k in ("category_code", "zone", "customer_type"):
            r[k] = r.get(k) or None
    return _replace("routing_rule", ("sort", "category_code", "zone", "customer_type", "target_type", "target", "method", "active"), rows, by, "routing")


def save_escalation(rows: list, by: str):
    for r in rows:
        if r.get("trigger_type") not in TRIGGERS or not r.get("recipient"):
            raise HTTPException(400, "Each rule needs a trigger and a recipient")
        if not 0 <= int(r.get("level") or 0) <= 4:
            raise HTTPException(400, "Levels run from 0 to 4")
        r["actions"] = r.get("actions") or ["NOTIFY"]
        r["active"] = r.get("active", True)
        r["category_code"] = r.get("category_code") or None
        r["trigger_value"] = r.get("trigger_value") if r.get("trigger_value") not in ("", None) else None
    return _replace("escalation_rule", ("category_code", "level", "trigger_type", "trigger_value", "recipient", "actions", "active"), rows, by, "escalation")


def save_template(body: dict, by: str):
    if not body.get("event") or not (body.get("body") or "").strip():
        raise HTTPException(400, "Event and text are required")
    if len(body["body"]) > 480:
        raise HTTPException(400, "Keep messages under 480 characters (3 SMS)")
    db.execute("""INSERT INTO crm.template (event, channel, language, body, active) VALUES (%s,%s,%s,%s,%s)
                  ON CONFLICT (event, channel, language) DO UPDATE SET body=EXCLUDED.body, active=EXCLUDED.active""",
               (body["event"], body.get("channel") or "SMS", body.get("language") or "en", body["body"].strip(), body.get("active", True)))
    audit("crm_settings", f"template:{body['event']}:{body.get('language') or 'en'}", "SAVE", body, by)
    return {"ok": True}


def save_department(body: dict, by: str):
    code = (body.get("code") or "").strip().upper()
    if not code or not body.get("name"):
        raise HTTPException(400, "Code and name are required")
    db.execute("""INSERT INTO crm.department (code, name, email, active) VALUES (%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, email=EXCLUDED.email, active=EXCLUDED.active""",
               (code, body["name"], body.get("email"), body.get("active", True)))
    audit("crm_settings", f"dept:{code}", "SAVE", body, by)
    return {"ok": True}


def save_members(dept: str, rows: list, by: str):
    with db.connect() as c:
        c.execute("DELETE FROM crm.member WHERE dept=%s", (dept,))
        for r in rows:
            if not r.get("username"):
                continue
            c.execute("INSERT INTO crm.member (username, dept, zones, is_supervisor) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                      (r["username"], dept, [z for z in (r.get("zones") or []) if z] or None, bool(r.get("is_supervisor"))))
        audit("crm_settings", f"members:{dept}", "SAVE", rows, by, c)
    return {"ok": True}
