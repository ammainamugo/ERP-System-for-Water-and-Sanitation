"""SMS (Africa's Talking) and M-Pesa (Daraja STK push and paybill C2B) connections.

Nothing is sent unless the credentials are set in .env; until then messages stay in the outbox (status
NOT_CONFIGURED, exportable for a bulk-SMS portal) and payment prompts are recorded but not sent.
"""
import base64
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime

from .. import db


def phone254(p: str | None) -> str | None:
    d = re.sub(r"\D", "", p or "")
    if d.startswith("254") and len(d) == 12:
        return d
    if d.startswith("0") and len(d) == 10:
        return "254" + d[1:]
    if len(d) == 9 and d[0] in "71":
        return "254" + d
    return None


# ------------------------------------------------------------------ SMS
def sms_configured() -> bool:
    """v4.21: an SMS provider is switched on in the integration hub (Africa's Talking, a second gateway, or the simulator)."""
    from ..hub import bootstrap, sms
    bootstrap.ensure()
    return sms.available()


def queue_sms(conn, phone, message, acc_no=None, kind=None, by=None):
    """v4.3 Communications Hub: every message has an idempotency key (recipient, kind, account, text, day), so the same
    notice is never queued twice; returns the id of the message (new or the one already queued)."""
    import hashlib
    to = phone254(phone)
    if not to:
        return None
    key = hashlib.sha1(f"{to}|{kind}|{acc_no}|{message}|{datetime.now():%Y-%m-%d}".encode()).hexdigest()
    r = conn.execute("""INSERT INTO cis_sms_outbox (to_phone, message, acc_no, kind, created_by, status, idem_key, next_attempt_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT (idem_key) WHERE idem_key IS NOT NULL DO NOTHING RETURNING id""",
                     (to, message[:640], acc_no, kind, by, "QUEUED" if sms_configured() else "NOT_CONFIGURED", key)).fetchone()
    if r:
        return r[0]
    return conn.execute("SELECT id FROM cis_sms_outbox WHERE idem_key=%s", (key,)).fetchone()[0]


MAX_ATTEMPTS = 5


def send_queued(limit: int = 500) -> dict:
    """Send what is due, oldest first, through the integration hub (v4.21: provider fallback and circuit breakers).
    When no provider is answering the batch stops and the messages wait in order, without spending their attempts; a message a
    provider refuses outright is dead-lettered; any other failure is retried with back-off (1, 2, 4, 8 minutes)."""
    from ..hub import sms
    from ..hub.core import Rejected, Unavailable
    if not sms_configured():
        return {"sent": 0, "note": "No SMS provider is switched on (Integrations): messages stay in the outbox"}
    db.execute("UPDATE cis_sms_outbox SET status='QUEUED', next_attempt_at=now() WHERE status='NOT_CONFIGURED'")
    rows = db.fetch_all("""SELECT * FROM cis_sms_outbox WHERE status IN ('QUEUED','RETRYING') AND coalesce(next_attempt_at, now()) <= now()
                           ORDER BY id LIMIT %s""", (limit,))
    sent = failed = 0
    waiting = None
    for r in rows:
        try:
            provider, res = sms.send(r["to_phone"], r["message"])
        except Unavailable as e:
            waiting = str(e)
            break
        except Rejected as e:
            db.execute("UPDATE cis_sms_outbox SET status='DEAD', error=%s, attempts=attempts+1 WHERE id=%s", (str(e)[:300], r["id"]))
            failed += 1
            continue
        except Exception as e:  # noqa: BLE001
            n = (r.get("attempts") or 0) + 1
            db.execute("""UPDATE cis_sms_outbox SET status=%s, error=%s, attempts=%s, next_attempt_at=now() + make_interval(mins => %s) WHERE id=%s""",
                       ("DEAD" if n >= MAX_ATTEMPTS else "RETRYING", str(e)[:300], n, 2 ** (n - 1), r["id"]))
            failed += 1
            continue
        db.execute("UPDATE cis_sms_outbox SET status='SENT', provider_ref=%s, error=NULL, sent_at=now(), attempts=attempts+1 WHERE id=%s",
                   (f"{provider}:{(res or {}).get('ref') or ''}"[:120], r["id"]))
        sent += 1
    out = {"sent": sent, "failed": failed}
    if waiting:
        out["waiting"] = f"paused: {waiting}"
    return out


# ------------------------------------------------------------------ M-Pesa Daraja
def _secret(name: str):
    """v4.21: from the integration hub's vault, else the environment."""
    from ..hub import vault
    return vault.get(name)


def mpesa_configured() -> bool:
    return all(_secret(k) for k in ("MPESA_CONSUMER_KEY", "MPESA_CONSUMER_SECRET", "MPESA_SHORTCODE", "MPESA_PASSKEY", "MPESA_CALLBACK_URL"))


def _base():
    return "https://api.safaricom.co.ke" if os.getenv("MPESA_ENV", "sandbox") == "production" else "https://sandbox.safaricom.co.ke"


def _token():
    auth = base64.b64encode(f"{_secret('MPESA_CONSUMER_KEY')}:{_secret('MPESA_CONSUMER_SECRET')}".encode()).decode()
    req = urllib.request.Request(_base() + "/oauth/v1/generate?grant_type=client_credentials", headers={"Authorization": f"Basic {auth}"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())["access_token"]


def stk_push(phone: str, amount: float, account: str, desc: str = "Water bill") -> dict:
    """Ask the customer's phone to pay (M-Pesa PIN prompt). Returns CheckoutRequestID or an error."""
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    sc = os.getenv("MPESA_SHORTCODE")
    pw = base64.b64encode(f"{sc}{_secret('MPESA_PASSKEY')}{ts}".encode()).decode()
    body = {"BusinessShortCode": sc, "Password": pw, "Timestamp": ts, "TransactionType": "CustomerPayBillOnline",
            "Amount": int(round(amount)), "PartyA": phone, "PartyB": sc, "PhoneNumber": phone,
            "CallBackURL": os.getenv("MPESA_CALLBACK_URL").rstrip("/") + f"/api/public/mpesa/stk/{_secret('MPESA_CALLBACK_TOKEN') or 'x'}",
            "AccountReference": account[:12], "TransactionDesc": desc[:13]}
    req = urllib.request.Request(_base() + "/mpesa/stkpush/v1/processrequest", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())
