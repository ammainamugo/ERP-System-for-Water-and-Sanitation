"""Customer and staff notifications for tickets.

Customer messages are rendered from templates (English / Kiswahili), held back during quiet hours (except P1) and throttled
per phone per day, then handed to the SMS outbox by the engine. Staff alerts are in-app (the bell)."""
from collections import defaultdict
from datetime import datetime, time, timedelta

from psycopg.rows import dict_row

from . import sla


def _cfg():
    from .setup import settings
    return settings()


def _template(c, event: str, lang: str) -> str | None:
    with c.cursor(row_factory=dict_row) as cur:
        cur.execute("""SELECT body FROM crm.template WHERE event=%s AND channel='SMS' AND active AND language IN (%s,'en')
                       ORDER BY (language=%s) DESC LIMIT 1""", (event, lang or "en", lang or "en"))
        r = cur.fetchone()
    return r["body"] if r else None


def _send_after(c, t: dict, phone: str, delay_minutes: int = 0) -> datetime:
    cfg = _cfg()
    at = sla.now() + timedelta(minutes=delay_minutes)
    if t.get("priority") == "P1":
        return at
    local = at.astimezone(sla.EAT)
    q_from, q_to = int(cfg["quiet_from"]), int(cfg["quiet_to"])
    if local.hour >= q_from or local.hour < q_to:
        day = local.date() + timedelta(days=1 if local.hour >= q_from else 0)
        at = datetime.combine(day, time(q_to, 0), sla.EAT)
    sent_today = c.execute("""SELECT count(*) FROM crm.notification WHERE to_addr=%s AND channel='SMS'
                              AND send_after::date = %s::date AND event NOT IN ('CREATED','RESOLVED')""", (phone, at)).fetchone()[0]
    if sent_today >= int(cfg["throttle_per_day"]):
        at = datetime.combine(at.astimezone(sla.EAT).date() + timedelta(days=1), time(q_to, 0), sla.EAT)
    return at


def variables(t: dict, extra: dict | None = None) -> dict:
    cfg = _cfg()
    name = (t.get("contact_name") or "Customer").split()
    return defaultdict(str, {
        "first_name": name[0].title() if name else "Customer", "ref": t["ref"], "short_category": (t.get("public_name") or t.get("sub_name") or "complaint").lower(),
        "due_date": sla.fmt_date(t.get("resolution_due")), "ussd": cfg.get("ussd_code") or "", "portal_link": cfg.get("portal_link") or "our customer portal",
        "officer_first_name": (t.get("assigned_to") or "").split(".")[0].capitalize(), "resolution_public": t.get("resolution_public") or "",
        "location": t.get("landmark") or "", **(extra or {})})


def customer(c, t: dict, event: str, extra: dict | None = None, delay_minutes: int = 0):
    body = _template(c, event, t.get("language") or "en")
    if not body:
        return None
    if event in ("CREATED", "ASSIGNED", "VISIT") and t.get("restricted"):
        extra = {**(extra or {}), "short_category": "complaint"}
    return customer_text(c, t, body.format_map(variables(t, extra)), event, delay_minutes)


def customer_text(c, t: dict, text: str, event: str, delay_minutes: int = 0):
    phone = t.get("contact_phone")
    if not phone:
        return None
    at = _send_after(c, t, phone, delay_minutes)
    return c.execute("""INSERT INTO crm.notification (ticket_id, event, channel, to_addr, body, send_after) VALUES (%s,%s,'SMS',%s,%s,%s) RETURNING id""",
                     (t["id"], event, phone, text[:640], at)).fetchone()[0]


def staff(c, t: dict | None, username: str, text: str):
    if not username:
        return None
    return c.execute("""INSERT INTO crm.notification (ticket_id, event, channel, to_user, body, status, sent_at) VALUES (%s,'STAFF','STAFF',%s,%s,'SENT',now())
                        RETURNING id""", ((t or {}).get("id"), username, text[:500])).fetchone()[0]


def dispatch(limit: int = 200) -> int:
    """Hand due customer messages to the SMS outbox (sent by the messaging module)."""
    from .. import db
    from ..cis.messaging import queue_sms
    n = 0
    with db.connect() as c:
        rows = c.execute("""SELECT n.id, n.to_addr, n.body, t.acc_no FROM crm.notification n LEFT JOIN crm.ticket t ON t.id=n.ticket_id
                            WHERE n.status='QUEUED' AND n.channel='SMS' AND n.send_after <= now() ORDER BY n.id LIMIT %s FOR UPDATE OF n SKIP LOCKED""",
                         (limit,)).fetchall()
        for nid, to, body, acc in rows:
            sid = queue_sms(c, to, body, acc, "crm", "crm")
            c.execute("UPDATE crm.notification SET status=%s, sent_at=now(), error=%s WHERE id=%s",
                      ("SENT" if sid else "FAILED", None if sid else "Invalid phone number", nid))
            n += 1
    return n
