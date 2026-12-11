"""Sending bills, statements and ledgers to customers: SMS, WhatsApp, email and the customer mobile app.

Documents are not attached to SMS / WhatsApp / app messages; they carry a signed link (valid 14 days by default)
that opens the PDF without signing in. The link names one document for one account and cannot be altered: the
signature (HMAC-SHA256 with the server secret) covers the account, the document and the expiry.

Channels and what they need in .env (nothing is sent until set; the message is kept with status NOT_CONFIGURED):
  SMS        AT_USERNAME, AT_API_KEY (Africa's Talking)                      - via the SMS outbox
  WhatsApp   WHATSAPP_TOKEN, WHATSAPP_PHONE_ID (Meta WhatsApp Cloud API)     - otherwise a click-to-chat link is
             returned so the officer can send it from WhatsApp on their own phone / desktop (status MANUAL)
  Email      SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM          - the PDF is attached
  App        PUSH_PROVIDER=expo (default, no key) or PUSH_WEBHOOK_URL         - always saved to the in-app inbox;
             a push is sent to the customer's registered iPhone / Android devices
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import smtplib
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from email.message import EmailMessage

from fastapi import HTTPException

from .. import config, db, documents
from .common import audit, need_user
from .messaging import phone254, queue_sms, send_queued, sms_configured

CHANNELS = ("SMS", "WHATSAPP", "EMAIL", "APP")
DOC_KINDS = {"BILL": "Water bill", "STATEMENT": "Statement of account", "LEDGER": "Customer ledger", "NONE": "Message only"}


# ------------------------------------------------------------------ signed links
def _secret() -> bytes:
    s = os.getenv("APP_SECRET")
    if not s:      # generated once, kept in the database (never written to the audit trail)
        r = db.fetch_one("SELECT value->>'v' v FROM cis_settings WHERE key='link_secret'")
        if not r or not r["v"]:
            db.execute("INSERT INTO cis_settings (key, value, updated_by) VALUES ('link_secret', %s, 'system') ON CONFLICT (key) DO NOTHING",
                       (json.dumps({"v": secrets.token_hex(32)}),))
            r = db.fetch_one("SELECT value->>'v' v FROM cis_settings WHERE key='link_secret'")
        s = r["v"]
    return s.encode() if isinstance(s, str) else str(s).encode()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(kind: str, acc_no: str, params: dict, days: int = 14) -> str:
    body = _b64(json.dumps({"k": kind, "a": acc_no, "p": params, "e": int(time.time()) + days * 86400}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest()[:18])
    return f"{body}.{sig}"


def read_token(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
        good = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest()[:18])
        if not hmac.compare_digest(sig, good):
            raise ValueError
        d = json.loads(_unb64(body))
    except Exception:  # noqa: BLE001
        raise HTTPException(404, "This link is not valid") from None
    if d["e"] < time.time():
        raise HTTPException(410, "This link has expired: ask for a new one or sign in to the customer portal")
    return d


def public_url(token: str, base: str | None = None) -> str:
    base = (os.getenv("PUBLIC_BASE_URL") or base or "").rstrip("/")
    return f"{base}/api/public/d/{token}"


# ------------------------------------------------------------------ documents
def render(kind: str, acc_no: str, p: dict) -> tuple[bytes, str]:
    from .billing import invoice_pdf
    try:
        if kind == "BILL":
            if p.get("invoice_no"):
                return invoice_pdf(p["invoice_no"]), f"bill_{p['invoice_no']}.pdf"
            per = date.fromisoformat(p["period"][:10]).replace(day=1)
            inv = db.fetch_one("""SELECT invoice_no FROM cis_invoices WHERE acc_no=%s AND period=%s AND kind='PERIODIC' AND status <> 'CANCELLED'
                                  ORDER BY id DESC LIMIT 1""", (acc_no, per))
            if inv:
                return invoice_pdf(inv["invoice_no"]), f"bill_{acc_no}_{per:%b_%Y}.pdf"
            return documents.water_bill(acc_no, per), f"bill_{acc_no}_{per:%b_%Y}.pdf"
        start, end = date.fromisoformat(p["start"][:10]), date.fromisoformat(p["end"][:10])
        if kind == "STATEMENT":
            return documents.statement(acc_no, start, end), f"statement_{acc_no}.pdf"
        if kind == "LEDGER":
            return documents.ledger(acc_no, start, end), f"ledger_{acc_no}.pdf"
    except documents.NotFound as e:
        raise HTTPException(404, str(e)) from e
    raise HTTPException(400, "Unknown document")


def _doc_params(doc: dict, acc_no: str) -> dict:
    k = (doc.get("kind") or "NONE").upper()
    if k == "BILL":
        if doc.get("invoice_no"):
            return {"invoice_no": doc["invoice_no"]}
        per = doc.get("period")
        if not per:
            last = db.fetch_one("""SELECT max(p) p FROM (SELECT max(period) p FROM cis_invoices WHERE acc_no=%(a)s AND kind='PERIODIC'
                                   UNION ALL SELECT max(period) FROM billing_listing WHERE acc_no=%(a)s AND stage='POSTED') x""", {"a": acc_no})
            if not last or not last["p"]:
                raise HTTPException(404, "This account has no bill yet")
            per = last["p"].isoformat()
        return {"period": str(per)[:10]}
    if k in ("STATEMENT", "LEDGER"):
        end = doc.get("end") or date.today().isoformat()
        start = doc.get("start") or (date.fromisoformat(end[:10]) - timedelta(days=365)).replace(day=1).isoformat()
        return {"start": str(start)[:10], "end": str(end)[:10]}
    return {}


# ------------------------------------------------------------------ providers
def _whatsapp_configured():
    return bool(os.getenv("WHATSAPP_TOKEN") and os.getenv("WHATSAPP_PHONE_ID"))


def _smtp_configured():
    return bool(os.getenv("SMTP_HOST"))


def _post_json(url, payload, headers=None, timeout=8):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed provider URLs
        return json.loads(r.read() or b"{}")


def _send_whatsapp(to: str, text: str, link: str | None, filename: str | None):
    url = f"https://graph.facebook.com/v19.0/{os.getenv('WHATSAPP_PHONE_ID')}/messages"
    hdr = {"Authorization": f"Bearer {os.getenv('WHATSAPP_TOKEN')}"}
    if link:
        body = {"messaging_product": "whatsapp", "to": to, "type": "document", "document": {"link": link, "filename": filename, "caption": text[:1000]}}
    else:
        body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text[:4000]}}
    r = _post_json(url, body, hdr)
    return (r.get("messages") or [{}])[0].get("id")


def _send_email(to: str, subject: str, text: str, pdf: bytes | None, filename: str | None):
    m = EmailMessage()
    m["From"] = os.getenv("SMTP_FROM") or config.COMPANY.get("email")
    m["To"], m["Subject"] = to, subject
    m.set_content(text)
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    port = int(os.getenv("SMTP_PORT") or 587)
    with (smtplib.SMTP_SSL if port == 465 else smtplib.SMTP)(os.getenv("SMTP_HOST"), port, timeout=15) as s:
        if port != 465:
            s.starttls()
        if os.getenv("SMTP_USER"):
            s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD") or "")
        s.send_message(m)


def _send_push(tokens: list[str], title: str, body: str, data: dict):
    if not tokens:
        return "no devices registered"
    hook = os.getenv("PUSH_WEBHOOK_URL")
    if hook:
        _post_json(hook, {"tokens": tokens, "title": title, "body": body, "data": data})
        return None
    expo = [t for t in tokens if t.startswith("ExponentPushToken")]
    if expo:
        _post_json("https://exp.host/--/api/v2/push/send", [{"to": t, "title": title, "body": body, "data": data, "sound": "default"} for t in expo])
        return None
    return "devices use a push service that is not configured (set PUSH_WEBHOOK_URL)"


# ------------------------------------------------------------------ send
def options(acc_no: str) -> dict:
    a = db.fetch_one("SELECT acc_no, name, mobile, mobile2, email FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not a:
        raise HTTPException(404, "Account not found")
    users = db.fetch_all("""SELECT u.id, u.name, u.phone, (SELECT count(*) FROM portal_devices d WHERE d.user_id=u.id AND d.active) devices
                            FROM portal_accounts p JOIN portal_users u ON u.id=p.user_id WHERE p.acc_no=%s AND p.status='LINKED' AND u.active""", (acc_no,))
    periods = [r["p"].isoformat() for r in db.fetch_all("""SELECT DISTINCT period p FROM (SELECT period FROM cis_invoices WHERE acc_no=%(a)s AND kind='PERIODIC'
                                                          AND status <> 'CANCELLED' UNION SELECT period FROM billing_listing WHERE acc_no=%(a)s
                                                          AND stage='POSTED') x ORDER BY 1 DESC LIMIT 24""", {"a": acc_no}) if r["p"]]
    return {"account": dict(a), "app_users": [dict(u) for u in users], "periods": periods, "doc_kinds": DOC_KINDS,
            "configured": {"SMS": sms_configured(), "WHATSAPP": _whatsapp_configured(), "EMAIL": _smtp_configured(), "APP": True}}


def _default_text(kind, acc, p, link):
    first = (acc["name"] or "Customer").split()[0].title()
    from .accounts import balance
    b = balance(acc["acc_no"])["balance"]
    what = {"BILL": f"your water bill{' for ' + date.fromisoformat(p['period']).strftime('%B %Y') if p.get('period') else ''}",
            "STATEMENT": "your statement of account", "LEDGER": "your account ledger"}.get(kind)
    s = f"Dear {first}, " + (f"{what} for account {acc['acc_no']} is ready: {link} . " if what else "")
    s += f"Balance KES {b:,.0f}. Pay via M-Pesa Paybill {config.COMPANY['paybill']}, account {acc['acc_no']}."
    return s


def send(acc_no: str, body: dict, by) -> dict:
    by = need_user(by)
    chans = [c.upper() for c in (body.get("channels") or [])]
    if not chans or any(c not in CHANNELS for c in chans):
        raise HTTPException(400, "Choose at least one channel: SMS, WhatsApp, email or app")
    acc = db.fetch_one("SELECT acc_no, name, mobile, mobile2, email FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not acc:
        raise HTTPException(404, "Account not found")
    doc = body.get("doc") or {}
    kind = (doc.get("kind") or "NONE").upper()
    if kind not in DOC_KINDS:
        raise HTTPException(400, "Unknown document")
    params = _doc_params(doc, acc_no) if kind != "NONE" else {}
    pdf = fname = link = None
    if kind != "NONE":
        pdf, fname = render(kind, acc_no, params)          # fails early if the document does not exist
        days = max(1, min(int(body.get("valid_days") or 14), 90))
        link = public_url(make_token(kind, acc_no, params, days), body.get("_base"))
    text = (body.get("message") or "").strip() or _default_text(kind, acc, params, link)
    if body.get("message") and link and link not in text:
        text += f" {link}"
    subject = body.get("subject") or (f"{DOC_KINDS[kind]} – account {acc_no}" if kind != "NONE" else f"Message about account {acc_no}")
    phone = phone254(body.get("phone") or acc["mobile"] or acc["mobile2"])
    email = (body.get("email") or acc["email"] or "").strip()
    out = []
    with db.connect() as c:
        def log(ch, to, status, ref=None, err=None, extra=None):
            mid = c.execute("""INSERT INTO cis_messages (acc_no, channel, to_addr, subject, body, doc_kind, doc_ref, link, status, provider_ref, error, created_by, sent_at)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s='SENT' THEN now() END) RETURNING id""",
                            (acc_no, ch, to, subject, text, kind if kind != "NONE" else None, json.dumps(params) if params else None, link,
                             status, ref, err, by, status)).fetchone()[0]
            out.append({"channel": ch, "to": to, "status": status, "error": err, "id": mid, **(extra or {})})
            return mid

        for ch in chans:
            if ch == "SMS":
                if not phone:
                    out.append({"channel": ch, "status": "FAILED", "error": "no valid mobile number on the account"}); continue
                queue_sms(c, phone, text, acc_no, f"DOC_{kind}" if kind != "NONE" else "MESSAGE", by)
                out.append({"channel": ch, "to": phone, "status": "QUEUED" if sms_configured() else "NOT_CONFIGURED"})
            elif ch == "WHATSAPP":
                if not phone:
                    out.append({"channel": ch, "status": "FAILED", "error": "no valid mobile number on the account"}); continue
                if _whatsapp_configured():
                    try:
                        log(ch, phone, "SENT", _send_whatsapp(phone, text, link, fname))
                    except Exception as e:  # noqa: BLE001
                        log(ch, phone, "FAILED", err=str(e)[:300])
                else:
                    log(ch, phone, "MANUAL", extra={"open": f"https://wa.me/{phone}?text={urllib.parse.quote(text)}"})
            elif ch == "EMAIL":
                if not email or "@" not in email:
                    out.append({"channel": ch, "status": "FAILED", "error": "no email address on the account"}); continue
                if not _smtp_configured():
                    log(ch, email, "NOT_CONFIGURED")
                    continue
                try:
                    _send_email(email, subject, text, pdf, fname)
                    log(ch, email, "SENT")
                except Exception as e:  # noqa: BLE001
                    log(ch, email, "FAILED", err=str(e)[:300])
            elif ch == "APP":
                users = c.execute("""SELECT u.id FROM portal_accounts p JOIN portal_users u ON u.id=p.user_id
                                     WHERE p.acc_no=%s AND p.status='LINKED' AND u.active""", (acc_no,)).fetchall()
                if not users:
                    out.append({"channel": ch, "status": "FAILED", "error": "the customer has not linked this account in the app / portal"}); continue
                mid = log(ch, f"{len(users)} app user(s)", "SENT")
                title = subject
                tokens = []
                for (uid,) in users:
                    c.execute("INSERT INTO portal_notifications (user_id, acc_no, title, body, link, message_id) VALUES (%s,%s,%s,%s,%s,%s)",
                              (uid, acc_no, title, text, link, mid))
                    tokens += [t for (t,) in c.execute("SELECT token FROM portal_devices WHERE user_id=%s AND active", (uid,)).fetchall()]
                try:
                    err = _send_push(tokens, title, text[:180], {"acc_no": acc_no, "link": link or ""})
                    if err:
                        c.execute("UPDATE cis_messages SET error=%s WHERE id=%s", (f"in-app inbox only: {err}", mid))
                        out[-1]["error"] = f"saved to the app inbox; {err}"
                except Exception as e:  # noqa: BLE001
                    c.execute("UPDATE cis_messages SET error=%s WHERE id=%s", (f"in-app inbox only: push failed: {str(e)[:200]}", mid))
                    out[-1]["error"] = "saved to the app inbox; push failed"
        audit("account", acc_no, "SEND", {"acc_no": acc_no, "channels": chans, "doc": kind, "params": params}, by, c)
    if "SMS" in chans and sms_configured():
        try:
            send_queued(50)
        except Exception:  # noqa: BLE001 - the outbox keeps it for the next run
            pass
    return {"results": out, "link": link, "text": text}
