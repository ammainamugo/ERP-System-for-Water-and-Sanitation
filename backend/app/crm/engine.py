"""The CRM clock: SLA warnings and breaches, the escalation matrix, stage limits, auto-close, progress updates, message dispatch,
and the consumer of Billing's events (integration.events). Runs every minute in a background thread."""
import logging
import threading
import time

from psycopg.rows import dict_row

from .. import db
from ..cis import port
from . import notify, sla, tickets
from .setup import OPEN, PAUSED, settings

log = logging.getLogger(__name__)
CONSUMER = "crm"
LEVEL_NAMES = {0: "L0 assignee", 1: "L1 supervisor", 2: "L2 department manager", 3: "L3 CRM manager", 4: "L4 managing director"}
_started = False


def users_with(module: str, action: str) -> list:
    return [r["username"] for r in db.fetch_all("""SELECT u.username FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                                                    WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND (p.rights::jsonb -> %s) ? %s""", (module, action))]


def recipients(t: dict, who: str) -> list:
    if who == "ASSIGNEE":
        return [t["assigned_to"]] if t["assigned_to"] else recipients(t, "SUPERVISOR")
    sup = [r["username"] for r in db.fetch_all("SELECT username FROM crm.member WHERE dept=%s AND is_supervisor", (t["dept"] or "",))]
    if who == "SUPERVISOR":
        return sup or users_with("crm_supervise", "approve")[:3]
    if who == "DEPT_MANAGER":
        return list(dict.fromkeys(sup + users_with("crm_supervise", "approve")))
    if who == "CRM_MANAGER":
        return users_with("crm_settings", "approve")
    if who == "MD":
        return users_with("crm_reports", "approve")
    return [who]


def _matches(rule: dict, t: dict, st: dict, now) -> bool:
    v = float(rule["trigger_value"] or 0)
    k = rule["trigger_type"]
    if k == "PCT":
        return st["pct"] is not None and st["pct"] >= v and not t["no_breach"]
    if k == "UNASSIGNED_MINS":
        return not t["assigned_to"] and (now - t["created_at"]).total_seconds() / 60 >= v
    if k == "P1_BREACH":
        return t["priority"] == "P1" and bool(t["breached"])
    if k == "AGE_BUSINESS_DAYS":
        return sla.business_days_between(t["created_at"], now) >= v
    if k == "REOPENED":
        return t["reopened_count"] >= v
    if k == "LOW_CSAT":
        return t["csat_score"] is not None and t["csat_score"] <= v
    return False


def sla_pass(now=None) -> dict:
    now = now or sla.now()
    cfg = settings()
    warned = breached = escalated = 0
    rules = db.fetch_all("SELECT * FROM crm.escalation_rule WHERE active ORDER BY level, id")
    rows = db.fetch_all("""SELECT t.*, s.code sub_code, s.name sub_name, p.code cat_code, s.public_name, s.restricted, coalesce(pol.no_breach, FALSE) no_breach
                           FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id
                           LEFT JOIN crm.sla_policy pol ON pol.code=t.sla_code
                           WHERE t.status = ANY(%s) OR (t.csat_score IS NOT NULL AND t.resolved_at > now() - interval '7 days')""", (list(OPEN),))
    with db.connect() as c:
        for t in rows:
            st = tickets.sla_state(t, now)
            is_open = t["status"] in OPEN
            if is_open and not t["paused_at"] and not t["no_breach"] and st["pct"] is not None:
                if st["pct"] >= int(cfg["warn_pct"]) and not t["warned"]:
                    c.execute("UPDATE crm.ticket SET warned=TRUE WHERE id=%s", (t["id"],))
                    t["warned"] = True
                    warned += 1
                if st["pct"] >= 100 and not t["breached"]:
                    c.execute("UPDATE crm.ticket SET breached=TRUE WHERE id=%s", (t["id"],))
                    c.execute("INSERT INTO crm.status_history (ticket_id, from_status, to_status, reason, by_user) VALUES (%s,%s,%s,%s,'system')",
                              (t["id"], t["status"], t["status"], "Resolution time passed (SLA breached)"))
                    t["breached"] = True
                    breached += 1
            for r in rules:
                if r["category_code"] and r["category_code"] not in (t["sub_code"], t["cat_code"]):
                    continue
                if r["trigger_type"] != "LOW_CSAT" and (not is_open or t["paused_at"]):
                    continue
                if r["trigger_type"] == "LOW_CSAT" and is_open:
                    continue
                if not _matches(r, t, st, now):
                    continue
                trig = f"{r['trigger_type']}:{r['trigger_value'] if r['trigger_value'] is not None else ''}"
                to = recipients(t, r["recipient"])
                ins = c.execute("""INSERT INTO crm.escalation (ticket_id, level, trigger, notified_to) VALUES (%s,%s,%s,%s)
                                   ON CONFLICT (ticket_id, level, trigger) DO NOTHING RETURNING id""",
                                (t["id"], r["level"], trig, ", ".join(to))).fetchone()
                if not ins:
                    continue
                escalated += 1
                what = {"PCT": f"{st['pct']}% of the resolution time used", "UNASSIGNED_MINS": f"unassigned for {int(r['trigger_value'])} min",
                        "P1_BREACH": "critical ticket past its time", "AGE_BUSINESS_DAYS": f"open {int(r['trigger_value'])} business days (WASREB limit)",
                        "REOPENED": f"reopened {t['reopened_count']} times", "LOW_CSAT": f"customer rated {t['csat_score']}/5"}[r["trigger_type"]]
                for u in to:
                    notify.staff(c, t, u, f"{'⚠ ' if r['level'] else ''}{t['ref']} ({t['priority']}, {t['sub_name']}): {what}"
                                          + (f". Escalated to {LEVEL_NAMES.get(r['level'])}." if r["level"] else ""))
                sets = ["escalation_level=GREATEST(escalation_level, %s)"]
                if "RAISE_PRIORITY" in (r["actions"] or []) and t["priority"] != "P1":
                    sets.append(f"priority='P{max(1, int(t['priority'][1]) - 1)}'")
                c.execute(f"UPDATE crm.ticket SET {', '.join(sets)} WHERE id=%s", (r["level"], t["id"]))
                if r["level"]:
                    c.execute("INSERT INTO crm.status_history (ticket_id, from_status, to_status, reason, by_user) VALUES (%s,%s,%s,%s,'system')",
                              (t["id"], t["status"], t["status"], f"Escalated to {LEVEL_NAMES.get(r['level'])}: {what}"))
        # stage limits
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT l.id, l.stage, t.id tid, t.ref, t.assigned_to, t.dept, t.priority FROM crm.stage_log l JOIN crm.ticket t ON t.id=l.ticket_id
                           WHERE l.left_at IS NULL AND NOT l.breached AND l.limit_mins IS NOT NULL AND t.paused_at IS NULL AND t.status = ANY(%s)
                           AND now() > l.entered_at + make_interval(mins => l.limit_mins)""", (list(OPEN),))
            for s in cur.fetchall():
                c.execute("UPDATE crm.stage_log SET breached=TRUE WHERE id=%s", (s["id"],))
                for u in recipients({**s, "assigned_to": s["assigned_to"]}, "ASSIGNEE"):
                    notify.staff(c, {"id": s["tid"]}, u, f"{s['ref']}: the {s['stage'].lower()} stage is past its time limit")
    return {"warned": warned, "breached": breached, "escalated": escalated}


def housekeeping() -> dict:
    cfg = settings()
    closed = updates = 0
    with db.connect() as c:
        with c.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT id, ref, status FROM crm.ticket WHERE status='RESOLVED' AND resolved_at < now() - make_interval(days => %s)""",
                        (int(cfg["autoclose_days"]),))
            for t in cur.fetchall():
                c.execute("UPDATE crm.ticket SET status='CLOSED', closed_at=now(), updated_at=now() WHERE id=%s", (t["id"],))
                c.execute("INSERT INTO crm.status_history (ticket_id, from_status, to_status, reason, by_user) VALUES (%s,'RESOLVED','CLOSED',%s,'system')",
                          (t["id"], f"Closed automatically after {cfg['autoclose_days']} days"))
                closed += 1
            cur.execute("""SELECT t.*, s.public_name, s.name sub_name, s.restricted FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id
                           WHERE t.status = ANY(%s) AND t.status <> ALL(%s) AND t.next_update_due < now()""", (list(OPEN), list(PAUSED)))
            for t in cur.fetchall():
                notify.customer(c, t, "UPDATE")
                c.execute("UPDATE crm.ticket SET next_update_due = now() + make_interval(hours => %s) WHERE id=%s", (int(cfg["next_update_hours"]), t["id"]))
                updates += 1
    return {"closed": closed, "updates": updates}


# ------------------------------------------------------------------ Billing events → tickets
def _open_for(acc_no: str, event: str) -> list:
    return [r["ref"] for r in db.fetch_all("""SELECT t.ref FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id
                                              WHERE t.acc_no=%s AND t.status = ANY(%s) AND %s = ANY(s.auto_events)""", (acc_no, list(OPEN), event))]


def handle(ev: dict) -> None:
    p, topic = ev["payload"] or {}, ev["topic"]
    acc = p.get("acc_no")
    if topic == "AccountStatusChanged" and acc:
        if port.status_group(p.get("to")) == "ACTIVE" and port.status_group(p.get("from")) != "ACTIVE":
            for ref in _open_for(acc, "AccountReconnected"):
                tickets.resolve(ref, {"resolution_code": "SERVICE_DONE", "resolution_public": "Your water supply has been reconnected"}, "system")
    elif topic == "PaymentReceived" and acc:
        refs = _open_for(acc, "PaymentReceived")
        for ref in refs:
            t = db.fetch_one("SELECT fields FROM crm.ticket WHERE ref=%s", (ref,))
            want = str((t["fields"] or {}).get("payment_ref") or "").strip().upper()
            if not want or want == str(p.get("reference") or "").strip().upper():
                tickets.resolve(ref, {"resolution_code": "FIXED",
                                      "resolution_public": f"Your payment {p.get('reference') or ''} of KES {float(p.get('amount') or 0):,.0f} is now on account {acc} (receipt {p.get('receipt_no')})"},
                                "system")
        others = db.fetch_all("SELECT id FROM crm.ticket WHERE acc_no=%s AND status = ANY(%s) AND ref <> ALL(%s)", (acc, list(OPEN), refs))
        with db.connect() as c:
            for o in others:
                c.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body) VALUES (%s,'SYSTEM','billing',%s)",
                          (o["id"], f"Payment received: KES {float(p.get('amount') or 0):,.0f} ({p.get('method') or ''} {p.get('reference') or ''}, receipt {p.get('receipt_no')})"))
    elif topic == "FieldJobDone" and p.get("ticket_ref"):
        t = db.fetch_one("SELECT id, ref, assigned_to FROM crm.ticket WHERE ref=%s", (p["ticket_ref"],))
        if t:
            ev = port.last_reading_evidence(p.get("acc_no")) or {}
            text = (f"Billing {'re-read' if p.get('kind') == 'REREAD' else 'verified'} the meter: {str(p.get('outcome') or '').replace('_', ' ').lower()}"
                    + (f" — reading {ev.get('reading')} ({ev.get('status', '').lower()}, risk {ev.get('risk_score')})" if ev.get("reading") is not None else "")
                    + (f". {p['notes']}" if p.get("notes") else ""))
            with db.connect() as c:
                c.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body) VALUES (%s,'SYSTEM','billing',%s)", (t["id"], text))
                if t["assigned_to"]:
                    notify.staff(c, t, t["assigned_to"], f"{t['ref']}: {text}")
    elif topic == "AdjustmentDecided" and p.get("ticket_ref"):
        t = db.fetch_one("SELECT id, ref, assigned_to, status FROM crm.ticket WHERE ref=%s", (p["ticket_ref"],))
        if t:
            text = f"Billing {p.get('status', '').lower()} adjustment {p.get('adj_no')}" + (f" (note {p['doc_no']})" if p.get("doc_no") else "") + \
                   f": KES {float(p.get('total') or 0):,.2f}" + (f". {p['note']}" if p.get("note") else "")
            with db.connect() as c:
                c.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body) VALUES (%s,'SYSTEM','billing',%s)", (t["id"], text))
                if t["assigned_to"]:
                    notify.staff(c, t, t["assigned_to"], f"{t['ref']}: {text}" + (". You can resolve the ticket as 'Bill adjusted'." if p.get("status") == "APPROVED" else ""))


def consume(limit: int = 500) -> int:
    """Read Billing's events after our offset; the offset moves only after each event is handled."""
    db.execute("INSERT INTO integration.offsets (consumer) VALUES (%s) ON CONFLICT DO NOTHING", (CONSUMER,))
    last = db.fetch_one("SELECT last_id FROM integration.offsets WHERE consumer=%s", (CONSUMER,))["last_id"]
    evs = db.fetch_all("SELECT * FROM integration.events WHERE id > %s AND producer <> 'crm' ORDER BY id LIMIT %s", (last, limit))
    for ev in evs:
        try:
            handle(ev)
        except Exception as e:  # noqa: BLE001  one bad event must not stop the stream; it is logged and skipped
            log.warning("CRM could not handle event %s %s: %s", ev["id"], ev["topic"], e)
        db.execute("UPDATE integration.offsets SET last_id=%s, at=now() WHERE consumer=%s", (ev["id"], CONSUMER))
    return len(evs)


def tick() -> dict:
    out = {"events": consume()}
    out.update(sla_pass())
    out.update(housekeeping())
    out["sent"] = notify.dispatch()
    return out


def start():
    global _started
    if _started:
        return
    _started = True

    def loop():
        time.sleep(15)
        while True:
            try:
                tick()
            except Exception as e:  # noqa: BLE001
                log.warning("CRM tick failed: %s", e)
            time.sleep(60)
    threading.Thread(target=loop, daemon=True, name="crm-engine").start()


def status() -> dict:
    off = db.fetch_one("SELECT last_id, at FROM integration.offsets WHERE consumer=%s", (CONSUMER,))
    mx = db.fetch_one("SELECT max(id) m FROM integration.events")["m"] or 0
    return {"consumer": CONSUMER, "offset": (off or {}).get("last_id", 0), "latest_event": mx, "lag": mx - ((off or {}).get("last_id") or 0),
            "last_run": (off or {}).get("at")}
