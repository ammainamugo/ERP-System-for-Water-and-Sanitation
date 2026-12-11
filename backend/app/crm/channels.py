"""Self-service channels: USSD (Africa's Talking), inbound SMS / WhatsApp replies, and public tracking with a one-time code."""
import hashlib
import hmac
import os
import random
import re
from datetime import datetime, timedelta

from fastapi import HTTPException

from .. import db
from ..cis import port
from . import tickets
from .setup import OPEN, STATUSES

REF = re.compile(r"\b(TK\d{4}-\d{5})\b", re.I)


def _digits(p) -> str:
    return "".join(ch for ch in str(p or "") if ch.isdigit())[-9:]


def _same_phone(a, b) -> bool:
    return bool(_digits(a)) and _digits(a) == _digits(b)


def _ticket(ref: str) -> dict | None:
    return db.fetch_one("SELECT id, ref, status, contact_phone, acc_no FROM crm.ticket WHERE upper(ref)=upper(%s)", (ref,))


def _rate_ok(phone: str) -> bool:
    n = db.fetch_one("""SELECT count(*) n FROM crm.ticket WHERE right(regexp_replace(coalesce(contact_phone,''),'\\D','','g'),9) = %s
                        AND created_at > now() - interval '1 day' AND channel IN ('USSD','SMS','WHATSAPP','PORTAL','APP')""", (_digits(phone),))["n"]
    return n < 5


# ------------------------------------------------------------------ USSD
def ussd(phone: str, text: str) -> str:
    parts = [p for p in (text or "").split("*")] if text else []
    cats = [c for c in tickets.categories(include_restricted=True, public=True)]
    if not parts:
        return "CON Welcome to NAIVAWASCO\n1. Report a problem\n2. Track a complaint\n3. My balance"
    if parts[0] == "1":
        if len(parts) == 1:
            return "CON What is the problem?\n" + "\n".join(f"{i + 1}. {c['public_name']}" for i, c in enumerate(cats))
        try:
            cat = cats[int(parts[1]) - 1]
        except (ValueError, IndexError):
            return "END Invalid choice. Please dial again."
        if len(parts) == 2:
            return "CON " + cat["public_name"] + "\n" + "\n".join(f"{i + 1}. {s['public_name']}" for i, s in enumerate(cat["subs"]))
        try:
            sub = cat["subs"][int(parts[2]) - 1]
        except (ValueError, IndexError):
            return "END Invalid choice. Please dial again."
        if len(parts) == 3:
            mine = port.accounts_by_phone(phone)
            hint = f" (yours: {mine[0]['acc_no']})" if len(mine) == 1 else ""
            return f"CON Enter your account number{hint}, or 0 if you have none"
        if len(parts) == 4:
            return "CON Describe the problem briefly (where, since when)"
        if not _rate_ok(phone):
            return "END You have reported several problems today. Please call our office."
        acc = parts[3].strip()
        acc = None if acc in ("", "0") else acc
        if acc and not port.account(acc):
            return "END Account not found. Please dial again and check the number."
        try:
            t = tickets.create({"subcategory": sub["code"], "acc_no": acc, "contact_phone": phone, "short_message": "*".join(parts[4:])[:300] or sub["public_name"],
                                "force": True}, f"public:{phone}", "USSD", strict=False)
        except HTTPException as e:
            return f"END {e.detail if isinstance(e.detail, str) else 'Could not record the complaint'}"
        return f"END Received. Your reference is {t['ref']}. We will SMS you updates."
    if parts[0] == "2":
        if len(parts) == 1:
            return "CON Enter the complaint reference (e.g. TK2026-00012)"
        t = _ticket(parts[1].strip())
        if not t or not _same_phone(t["contact_phone"], phone):
            return "END No complaint with that reference for this phone number."
        d = tickets.detail(t["ref"], customer_view=True)
        due = d["resolution_due"][:16].replace("T", " ") if d.get("resolution_due") and t["status"] in OPEN else ""
        return f"END {t['ref']}: {d['status_public']}" + (f". Expected by {due}" if due else "") + (f". {d['resolution_public']}" if d.get("resolution_public") else "")
    if parts[0] == "3":
        if len(parts) == 1:
            return "CON Enter your account number"
        a = port.account(parts[1].strip())
        if not a or not (_same_phone(a["mobile"], phone) or _same_phone(a.get("mobile2"), phone)):
            return "END That account is not registered to this phone number."
        return f"END Account {a['acc_no']}: balance KES {port.balance(a['acc_no']):,.0f}"
    return "END Invalid choice."


# ------------------------------------------------------------------ inbound SMS / WhatsApp
def inbound(phone: str, text: str, channel: str = "SMS") -> dict:
    """Replies from customers: 'NO <ref>' reopens, '<ref> 1-5' rates, '<ref> message' adds to the ticket, anything else opens a ticket."""
    text = (text or "").strip()
    m = REF.search(text)
    if m:
        t = _ticket(m.group(1))
        if not t or not _same_phone(t["contact_phone"], phone):
            return {"reply": "We could not find that reference for your number."}
        rest = (text[:m.start()] + text[m.end():]).strip()
        by = f"public:{phone}"
        if re.match(r"^(no|hapana)\b", text, re.I):
            try:
                tickets.reopen(t["ref"], rest[2:].strip() or "Customer says not fixed", by, customer=True)
            except HTTPException as e:
                return {"reply": str(e.detail)}
            return {"reply": f"{t['ref']} has been reopened. We will update you."}
        if re.fullmatch(r"[1-5]", rest):
            try:
                tickets.feedback(t["ref"], int(rest), None, by)
            except HTTPException as e:
                return {"reply": str(e.detail)}
            return {"reply": "Thank you for your feedback."}
        tickets.comment(t["ref"], {"body": rest or text}, by, "CUSTOMER", channel)
        return {"reply": f"Thank you. Your message has been added to {t['ref']}."}
    if not _rate_ok(phone):
        return {"reply": "You have reported several problems today. Please call our office."}
    mine = port.accounts_by_phone(phone)
    t = tickets.create({"subcategory": "ADM-OTHER", "acc_no": mine[0]["acc_no"] if len(mine) == 1 else None, "contact_phone": phone,
                        "short_message": text[:300] or "Message received", "force": True}, f"public:{phone}", channel, strict=False)
    return {"reply": f"Received. Your reference is {t['ref']}. An officer will classify it and update you.", "ref": t["ref"]}


# ------------------------------------------------------------------ public tracking (reference + last 4 digits + one-time code)
def _h(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def track_start(ref: str, last4: str) -> dict:
    t = _ticket(ref or "")
    if not t or not t["contact_phone"] or _digits(t["contact_phone"])[-4:] != "".join(ch for ch in str(last4 or "") if ch.isdigit())[-4:]:
        raise HTTPException(404, "No complaint with that reference and phone number")
    # v4.11.1: one code a minute and 3 an hour per complaint; wrong tries carry over to the new code (no reset by re-asking)
    prev = db.fetch_one("""SELECT created_at, tries, sends FROM crm.otp WHERE ref=%s AND created_at > now() - interval '1 hour'
                           ORDER BY created_at DESC LIMIT 1""", (t["ref"],))
    if prev and prev["created_at"] > datetime.now(prev["created_at"].tzinfo) - timedelta(seconds=60):
        raise HTTPException(429, "A code was sent less than a minute ago: please wait before asking again")
    if prev and prev["sends"] >= 3:
        raise HTTPException(429, "Several codes were sent for this complaint in the last hour: please try later or call our office")
    tries, sends = (prev["tries"], prev["sends"] + 1) if prev else (0, 1)
    code = f"{random.SystemRandom().randint(0, 999999):06d}"
    from ..cis.messaging import queue_sms, sms_configured
    with db.connect() as c:
        c.execute("DELETE FROM crm.otp WHERE ref=%s OR created_at < now() - interval '1 day'", (t["ref"],))
        c.execute("INSERT INTO crm.otp (ref, code, expires_at, tries, sends) VALUES (%s,%s, now() + interval '10 minutes', %s, %s)",
                  (t["ref"], _h(code), tries, sends))
        queue_sms(c, t["contact_phone"], f"Your NAIVAWASCO code for {t['ref']} is {code}. It expires in 10 minutes.", t["acc_no"], "crm_otp", "crm")
    out = {"sent": True, "to": "***" + _digits(t["contact_phone"])[-3:]}
    if not sms_configured() and os.getenv("PORTAL_SHOW_OTP", "").lower() in ("1", "true", "yes"):
        out["code"] = code
    return out


def track_verify(ref: str, code: str) -> dict:
    t = _ticket(ref or "")
    if not t:
        raise HTTPException(404, "Not found")
    r = db.fetch_one("SELECT * FROM crm.otp WHERE ref=%s AND expires_at > now()", (t["ref"],))
    if not r or r["tries"] >= 5:
        raise HTTPException(400, "The code has expired. Ask for a new one.")
    if not hmac.compare_digest(r["code"], _h(str(code or "").strip())):
        db.execute("UPDATE crm.otp SET tries=tries+1 WHERE ref=%s", (t["ref"],))
        raise HTTPException(400, "Wrong code")
    db.execute("DELETE FROM crm.otp WHERE ref=%s", (t["ref"],))
    return tickets.detail(t["ref"], customer_view=True)


def public_report(body: dict) -> dict:
    phone = (body.get("contact_phone") or "").strip()
    if len(_digits(phone)) < 9:
        raise HTTPException(400, "Enter a phone number we can reach you on")
    if not _rate_ok(phone):
        raise HTTPException(429, "You have reported several problems today. Please call our office.")
    sub = tickets.category(body.get("subcategory") or "")
    if not sub["parent_id"]:
        raise HTTPException(400, "Choose the specific problem")
    return tickets.create({k: body.get(k) for k in ("subcategory", "acc_no", "contact_phone", "contact_name", "short_message", "detailed_message",
                                                     "latitude", "longitude", "landmark", "fields", "attachments", "language", "force")},
                          f"public:{phone}", "PORTAL", strict=True)


__all__ = ["ussd", "inbound", "track_start", "track_verify", "public_report", "STATUSES"]
