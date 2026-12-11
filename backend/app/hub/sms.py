"""SMS providers on the hub (v4.21): Africa's Talking first, any HTTP gateway as the second provider, and a simulator for tests
and demonstrations. The customer system's outbox (cis_sms_outbox) keeps the messages; this picks a provider that is up, falls back
to the next, and tells the outbox to wait (without spending its attempts) when none is."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

from . import core, vault
from .core import Connector, Rejected, Unavailable

SIM_SENT: list[dict] = []           # what the simulator "delivered" (tests and the demo)


def _at(c: Connector, s: dict, p: dict, op: str):
    user, key = vault.get("AT_USERNAME"), vault.get("AT_API_KEY")
    if not user or not key:
        raise Unavailable("Africa's Talking username / API key not set")
    url = "https://api.sandbox.africastalking.com/version1/messaging" if (user == "sandbox" or s.get("_mode") == "SANDBOX") \
        else "https://api.africastalking.com/version1/messaging"
    data = {"username": user, "to": "+" + p["to"], "message": p["message"]}
    if s.get("sender_id") or vault.get("AT_SENDER"):
        data["from"] = s.get("sender_id") or vault.get("AT_SENDER")
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"apiKey": key, "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"})
    res = json.loads(urllib.request.urlopen(req, timeout=20).read())
    rec = (res.get("SMSMessageData", {}).get("Recipients") or [{}])[0]
    if rec.get("status") == "Success":
        return {"ref": rec.get("messageId"), "cost": rec.get("cost")}
    if rec.get("statusCode") in (403, 404, 406, 407):          # invalid / blacklisted number, no route: retrying will not help
        raise Rejected(f"{rec.get('status')} ({rec.get('statusCode')})")
    raise Exception(json.dumps(rec)[:300])


def _http(c: Connector, s: dict, p: dict, op: str):
    url = s.get("url")
    if not url:
        raise Unavailable("the gateway URL is not set")
    body = json.dumps({s.get("to_field") or "to": p["to"], s.get("text_field") or "message": p["message"],
                       **({"sender": s["sender_id"]} if s.get("sender_id") else {})}).encode()
    headers = {"Content-Type": "application/json"}
    tok = vault.get("SMS2_API_KEY")
    if tok:
        headers[s.get("auth_header") or "Authorization"] = (s.get("auth_prefix") or "Bearer ") + tok
    res = urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=20).read()
    try:
        j = json.loads(res)
    except ValueError:
        j = {"raw": res[:200].decode(errors="replace")}
    return {"ref": str(j.get("id") or j.get("messageId") or j.get("message_id") or "")[:80] or None}


def _sim(c: Connector, s: dict, p: dict, op: str):
    if s.get("simulate_down"):
        raise Exception(f"simulated outage (key {vault.get('SMS_SIM_KEY') or 'none'})")
    if str(p.get("to", "")).endswith("0000000"):
        raise Rejected("the simulator refuses numbers ending 0000000")
    SIM_SENT.append(p)
    return {"ref": f"SIM{len(SIM_SENT):08d}"}


def _phone(p: str | None) -> str | None:
    import re
    d = re.sub(r"\D", "", p or "")
    if d.startswith("254") and len(d) == 12:
        return d
    if d.startswith("0") and len(d) == 10:
        return "254" + d[1:]
    return None


def _test(c: Connector, ctx: dict):
    from fastapi import HTTPException
    to = _phone((ctx.get("user") or {}).get("phone"))
    if not to:
        raise HTTPException(400, "Add your mobile number to your user first: the test message goes to you")
    return core.call(c.key, "send", {"to": to, "message": "Test message from the integration hub"})


core.register(Connector("sms_at", "Africa's Talking (SMS)", "MESSAGING", "sms", secrets=("AT_USERNAME", "AT_API_KEY", "AT_SENDER"),
                        settings={"sender_id": "Sender ID (alphanumeric, approved by the provider)"}, test=_test, send=_at,
                        note="Primary SMS provider. AT_USERNAME 'sandbox' uses the sandbox."))
core.register(Connector("sms_http", "Second SMS gateway (HTTP JSON)", "MESSAGING", "sms", secrets=("SMS2_API_KEY",),
                        settings={"url": "Send URL", "to_field": "Field for the number (default 'to')", "text_field": "Field for the text (default 'message')",
                                  "sender_id": "Sender ID", "auth_header": "Auth header (default Authorization)", "auth_prefix": "Auth prefix (default 'Bearer ')"},
                        test=_test, send=_http, note="Any provider with a JSON send API (e.g. Onfon, Advanta, Celcom): used when the first is down."))
core.register(Connector("sms_sim", "SMS simulator (tests and demonstrations)", "MESSAGING", "sms", secrets=("SMS_SIM_KEY",),
                        settings={"simulate_down": "Pretend to be down (true / false)"}, defaults={"simulate_down": False}, test=_test, send=_sim,
                        note="Delivers nowhere. Never switch it on in production."))


def available() -> bool:
    return bool(core.providers("sms"))


def send(to: str, message: str, outbox_id: int | None = None) -> tuple[str, dict]:
    """(provider, response). Unavailable: no provider can take it now (the outbox waits); Rejected: this message is refused."""
    return core.dispatch("sms", "send", {"to": to, "message": message}, outbox_id)
