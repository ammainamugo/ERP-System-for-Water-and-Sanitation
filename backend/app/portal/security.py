"""Customer sign-in security (v4.9): one-time codes, the human check, trusted devices and rate limits.

One-time codes (NIST SP 800-63B-4 out-of-band, OWASP ASVS V6):
  * 6 digits from a CSPRNG; stored only as an HMAC (server secret + verification id + phone + purpose), compared in constant time;
  * bound to ONE request: a verification id, a purpose (REGISTER / LOGIN / LINK) and, for LINK, the account;
  * valid 10 minutes, usable once; a new request for the same phone and purpose SUPERSEDES every earlier code, so only the latest
    code works — even if an older SMS arrives later;
  * 5 wrong tries lock that code; 10 wrong tries on a number in an hour block it for an hour;
  * sending is throttled: 60 s between codes, 5 per number per hour, 10 per day, 20 per network address per hour (protects
    customers from code bombing and the utility from SMS-pumping fraud);
  * the SMS names the company, says staff never ask for it, and ends with the site-bound form "@host #123456" so phones offer it
    only on the real site; once expired the code is masked in the outbox.
Human check: a self-hosted proof-of-work challenge (ALTCHA-style). The browser must find the number whose SHA-256 with a server
salt matches a signed target before any SMS is sent or a password is tried; the challenge is signed, expires in 5 minutes and can
be used once. Invisible to most people; the "slide to verify" control only starts it and shows progress. No third party, no
tracking, works on low-end phones in about a second.
Trusted devices: signing in with a password on a phone or computer not seen before needs a code sent to the registered number;
the device can then be remembered for 90 days (a separate, revocable cookie).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from .. import config, db

TTL_MIN = 10
MAX_TRIES = 5
COOLDOWN_S = int(os.getenv("OTP_COOLDOWN_S", "60"))
PER_HOUR, PER_DAY, PER_IP_HOUR = 5, 10, 20
POW_MAX = int(os.getenv("POW_MAX_NUMBER", "120000"))      # average work ≈ half of this (about 0.3–1.5 s on a phone)
DEVICE_COOKIE = "pdev"
DEVICE_DAYS = 90


def _secret() -> bytes:
    s = os.getenv("PORTAL_SECRET")
    if s:
        return s.encode()
    r = db.fetch_one("SELECT value FROM cis_settings WHERE key='portal_secret'")
    if r and r["value"]:
        return str(r["value"]).encode()
    v = secrets.token_hex(32)
    db.execute("INSERT INTO cis_settings (key, value) VALUES ('portal_secret', %s) ON CONFLICT (key) DO NOTHING", (json.dumps(v),))
    r = db.fetch_one("SELECT value FROM cis_settings WHERE key='portal_secret'")
    return str(r["value"]).encode()


def _mac(*parts) -> str:
    return hmac.new(_secret(), "|".join(str(p) for p in parts).encode(), hashlib.sha256).hexdigest()


def mask(phone: str | None) -> str:
    d = "".join(c for c in str(phone or "") if c.isdigit())
    return ("0" + d[3:5] + "• ••• " + d[-3:]) if len(d) >= 12 else "•••" + d[-3:]


# ------------------------------------------------------------------------------------------------ human check (proof of work)
def challenge() -> dict:
    salt = secrets.token_hex(12) + "?expires=" + str(int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()))
    number = secrets.randbelow(POW_MAX)
    target = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
    return {"algorithm": "SHA-256", "salt": salt, "challenge": target, "maxnumber": POW_MAX, "signature": _mac("pow", target)}


def check_human(h: dict | None, honeypot: str | None = None):
    """Raise unless the proof of work is valid, unexpired, signed by us and not used before."""
    if honeypot:
        raise HTTPException(400, "Please try again")
    if not isinstance(h, dict):
        raise HTTPException(400, "Please complete the 'I am human' check")
    salt, target, sig, num = str(h.get("salt", "")), str(h.get("challenge", "")), str(h.get("signature", "")), h.get("number")
    if not hmac.compare_digest(sig, _mac("pow", target)):
        raise HTTPException(400, "The human check is not valid: slide again")
    try:
        exp = int(salt.split("?expires=")[1])
    except (IndexError, ValueError):
        raise HTTPException(400, "The human check is not valid: slide again") from None
    if exp < datetime.now(timezone.utc).timestamp():
        raise HTTPException(400, "The human check expired: slide again")
    if hashlib.sha256(f"{salt}{num}".encode()).hexdigest() != target:
        raise HTTPException(400, "The human check failed: slide again")
    used = db.fetch_one("INSERT INTO portal_pow_used (sig, expires_at) VALUES (%s, to_timestamp(%s)) ON CONFLICT DO NOTHING RETURNING sig", (sig, exp))
    if not used:
        raise HTTPException(400, "This human check was already used: slide again")


# ------------------------------------------------------------------------------------------------ one-time codes
def _throttle(phone: str, ip: str | None):
    r = db.fetch_one("""SELECT count(*) FILTER (WHERE created_at > now() - interval '1 hour') h,
                               count(*) FILTER (WHERE created_at > now() - interval '1 day') d,
                               max(created_at) last FROM portal_otps WHERE phone=%s""", (phone,))
    if r["last"] and r["last"] > datetime.now(r["last"].tzinfo) - timedelta(seconds=COOLDOWN_S):
        wait = COOLDOWN_S - int((datetime.now(r["last"].tzinfo) - r["last"]).total_seconds())
        raise HTTPException(429, f"Please wait {wait} seconds before asking for another code")
    if r["h"] >= PER_HOUR or r["d"] >= PER_DAY:
        raise HTTPException(429, "Too many codes for this number. Try again later, or call customer service.")
    if ip and db.fetch_one("SELECT count(*) n FROM portal_otps WHERE ip=%s AND created_at > now() - interval '1 hour'", (ip,))["n"] >= PER_IP_HOUR:
        raise HTTPException(429, "Too many requests from your network. Try again later.")
    blocked = db.fetch_one("""SELECT count(*) n FROM portal_otp_failures WHERE phone=%s AND at > now() - interval '1 hour'""", (phone,))["n"]
    if blocked >= 10:
        raise HTTPException(429, "Too many wrong codes for this number. Try again in an hour.")


def issue(phone: str, purpose: str, ip: str | None = None, host: str | None = None, acc_no: str | None = None,
          user_id: int | None = None) -> dict:
    """Send a new code; every earlier code for this number and purpose stops working at once."""
    from ..cis.messaging import queue_sms, send_queued, sms_configured
    _throttle(phone, ip)
    vid = secrets.token_urlsafe(18)
    code = f"{secrets.randbelow(10**6):06d}"
    short = config.COMPANY["short"].split(" ")[0].title()
    what = {"REGISTER": "to verify your number", "LOGIN": "to sign in on a new device", "LINK": f"to add account {acc_no} to your profile",
            "RESET": "to reset your password",
            "CLOSURE_TRANSFER": f"to approve moving the deposit refund of closed account {acc_no} to another account"}.get(purpose, "")
    msg = f"{code} is your {short} Water code {what}. It expires in {TTL_MIN} minutes. We will never ask you for it."
    if host:
        msg += f"\n\n@{host} #{code}"          # WebOTP: phones offer the code only on this site
    with db.connect() as c:
        c.execute("UPDATE portal_otps SET superseded=TRUE WHERE phone=%s AND purpose=%s AND NOT used AND NOT superseded", (phone, purpose))
        oid = queue_sms(c, phone, msg, acc_no, "otp", "portal")
        c.execute("""INSERT INTO portal_otps (phone, purpose, code_hash, expires_at, vid, outbox_id, ip, acc_no, user_id)
                     VALUES (%s,%s,%s, now() + make_interval(mins => %s), %s,%s,%s,%s,%s)""",
                  (phone, purpose, _mac("otp", vid, phone, purpose, code), TTL_MIN, vid, oid, ip, acc_no, user_id))
    if sms_configured():
        send_queued(20)
    _purge()
    out = {"verification_id": vid, "sent_to": mask(phone), "expires_in": TTL_MIN * 60, "resend_in": COOLDOWN_S, "sms": sms_configured()}
    if not sms_configured():
        if os.getenv("PORTAL_SHOW_OTP", "").lower() in ("1", "true", "yes"):
            out["dev_code"] = code               # test systems only
        out["note"] = (f"SMS is not switched on yet, so the code was not sent. Call customer service on {config.COMPANY['phone']} "
                       f"(or visit our office) from {mask(phone)}: they will read you the latest code. It works for {TTL_MIN} minutes.")
    return out


def verify(vid: str, code: str, purpose: str) -> dict:
    """Check a code against the request it was issued for. Returns the code record; raises on any failure."""
    r = db.fetch_one("SELECT * FROM portal_otps WHERE vid=%s", (vid or "",))
    if not r or r["purpose"] != purpose:
        raise HTTPException(400, "This code request is not valid: ask for a new code")
    if r["used"]:
        raise HTTPException(400, "This code was already used: ask for a new one")
    if r["superseded"]:
        raise HTTPException(400, "A newer code was sent: use the latest code you received")
    if r["locked"] or r["attempts"] >= MAX_TRIES:
        raise HTTPException(400, "Too many wrong tries for this code: ask for a new one")
    if r["expires_at"] < datetime.now(r["expires_at"].tzinfo):
        raise HTTPException(400, "The code has expired: ask for a new one")
    given = "".join(ch for ch in str(code or "") if ch.isdigit())
    if not hmac.compare_digest(r["code_hash"], _mac("otp", vid, r["phone"], purpose, given)):
        db.execute("UPDATE portal_otps SET attempts=attempts+1, locked=(attempts+1 >= %s) WHERE id=%s", (MAX_TRIES, r["id"]))
        db.execute("INSERT INTO portal_otp_failures (phone) VALUES (%s)", (r["phone"],))
        left = MAX_TRIES - r["attempts"] - 1
        raise HTTPException(400, f"Wrong code. {left} tr{'y' if left == 1 else 'ies'} left." if left > 0 else "Wrong code. Ask for a new one.")
    n = db.execute("UPDATE portal_otps SET used=TRUE, verified_at=now() WHERE id=%s AND NOT used AND NOT superseded", (r["id"],))
    if not n:
        raise HTTPException(400, "This code is no longer valid: ask for a new one")
    _mask_outbox(r["outbox_id"])
    return r


def _mask_outbox(oid):
    if oid:
        db.execute(r"""UPDATE cis_sms_outbox SET message = regexp_replace(message, '\d{6}', '••••••', 'g')
                       WHERE id=%s AND status IN ('NOT_CONFIGURED','SENT','DELIVERED','DEAD','FAILED')""", (oid,))


def _purge():
    """Codes are kept in plain text in the outbox only until they can no longer be used."""
    db.execute(r"""UPDATE cis_sms_outbox o SET message = regexp_replace(message, '\d{6}', '••••••', 'g')
                   WHERE kind IN ('otp','crm_otp') AND created_at < now() - interval '15 minutes' AND message ~ '\d{6}'
                     AND status <> 'QUEUED'""")
    db.execute("DELETE FROM portal_pow_used WHERE expires_at < now() - interval '1 day'")


def desk_codes(phone: str) -> list:
    """For the customer-service code desk: the codes of the last 15 minutes for one number, with whether each still works."""
    return db.fetch_all("""SELECT o.id, o.purpose, o.acc_no, o.created_at, o.expires_at, o.used, o.superseded, o.locked, o.attempts, m.message, m.status sms
                           FROM portal_otps o LEFT JOIN cis_sms_outbox m ON m.id=o.outbox_id
                           WHERE o.phone=%s AND o.created_at > now() - interval '15 minutes' ORDER BY o.id DESC LIMIT 5""", (phone,))


# ------------------------------------------------------------------------------------------------ trusted devices
def device_trusted(user_id: int, token: str | None) -> bool:
    if not token:
        return False
    r = db.fetch_one("""UPDATE portal_trusted_devices SET last_seen=now() WHERE user_id=%s AND token_hash=%s AND NOT revoked AND expires_at > now()
                        RETURNING id""", (user_id, hashlib.sha256(token.encode()).hexdigest()))
    return bool(r)


def trust_device(user_id: int, label: str | None) -> str:
    tok = secrets.token_urlsafe(32)
    db.execute("""INSERT INTO portal_trusted_devices (user_id, token_hash, label, expires_at) VALUES (%s,%s,%s, now() + make_interval(days => %s))""",
               (user_id, hashlib.sha256(tok.encode()).hexdigest(), (label or "")[:120], DEVICE_DAYS))
    return tok
