"""Money out through M-Pesa (v4.24): Daraja B2C (to a phone) and B2B (to a paybill or till), and a simulator. Daraja answers in two
steps: the request is accepted (ConversationID), then the result arrives on the callback, stored by the hub first (connector
mpesa_payout_result) and handed to whoever registered for it (payables)."""
from __future__ import annotations

import base64
import secrets
import json
import urllib.request

from . import core, vault
from .core import Connector, Rejected, Unavailable

SIM_SENT: list[dict] = []
RESULTS: dict = {}                     # "fn" -> fn(conversation_id, ok, receipt, raw) registered by payables


def on_result(fn):
    RESULTS["fn"] = fn
    return fn


def _base(s: dict) -> str:
    return "https://sandbox.safaricom.co.ke" if s.get("_mode") == "SANDBOX" else "https://api.safaricom.co.ke"


def _token(s: dict) -> str:
    k, sec = vault.get("MPESA_B2C_CONSUMER_KEY"), vault.get("MPESA_B2C_CONSUMER_SECRET")
    if not k or not sec:
        raise Unavailable("MPESA_B2C_CONSUMER_KEY / SECRET are not set")
    req = urllib.request.Request(_base(s) + "/oauth/v1/generate?grant_type=client_credentials",
                                 headers={"Authorization": "Basic " + base64.b64encode(f"{k}:{sec}".encode()).decode()})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())["access_token"]


def _daraja(c: Connector, s: dict, p: dict, op: str):
    cred = vault.get("MPESA_B2C_SECURITY_CREDENTIAL")
    if not cred or not s.get("shortcode") or not s.get("initiator"):
        raise Unavailable("shortcode, initiator and security credential are needed")
    cb = (s.get("callback_url") or "").rstrip("/")
    if op == "B2C":
        path, body = "/mpesa/b2c/v3/paymentrequest", {"OriginatorConversationID": p["ref"], "InitiatorName": s["initiator"], "SecurityCredential": cred,
                                                      "CommandID": "BusinessPayment", "Amount": int(round(p["amount"])), "PartyA": s["shortcode"], "PartyB": p["phone"],
                                                      "Remarks": p.get("remarks", "Payment")[:100], "Occasion": p["ref"]}
    elif op == "B2B":
        path, body = "/mpesa/b2b/v1/paymentrequest", {"Initiator": s["initiator"], "SecurityCredential": cred, "CommandID":
                                                      "BusinessPayBill" if p.get("kind") == "PAYBILL" else "BusinessBuyGoods", "SenderIdentifierType": "4",
                                                      "RecieverIdentifierType": "4", "Amount": int(round(p["amount"])), "PartyA": s["shortcode"],
                                                      "PartyB": p["shortcode"], "AccountReference": (p.get("account") or p["ref"])[:13],
                                                      "Remarks": p.get("remarks", "Payment")[:100]}
    else:
        raise Rejected(f"unknown operation {op}")
    body.update({"QueueTimeOutURL": cb + "/api/public/hub/mpesa_payout_result", "ResultURL": cb + "/api/public/hub/mpesa_payout_result"})
    req = urllib.request.Request(_base(s) + path, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + _token(s), "Content-Type": "application/json"})
    res = json.loads(urllib.request.urlopen(req, timeout=30).read())
    if str(res.get("ResponseCode")) != "0":
        raise Rejected(res.get("ResponseDescription") or json.dumps(res)[:200])
    return {"conversation_id": res.get("ConversationID"), "accepted": True}


def _sim(c: Connector, s: dict, p: dict, op: str):
    if s.get("simulate_down"):
        raise Unavailable("simulated outage")
    SIM_SENT.append({"op": op, **p})
    conv = f"AG_SIM_{secrets.token_hex(8).upper()}"
    fn = RESULTS.get("fn")
    if fn and not s.get("hold_results"):                          # the simulator answers at once
        ok = not str(p.get("phone") or p.get("shortcode") or "").endswith("999")
        fn(conv, ok, f"SIM{secrets.token_hex(4).upper()}" if ok else None, {"simulated": True, "ref": p["ref"]})
    return {"conversation_id": conv, "accepted": True}


core.register(Connector("mpesa_payouts", "M-Pesa B2C / B2B (pay suppliers and staff)", "PAYMENTS", "payouts",
                        secrets=("MPESA_B2C_CONSUMER_KEY", "MPESA_B2C_CONSUMER_SECRET", "MPESA_B2C_SECURITY_CREDENTIAL"),
                        settings={"shortcode": "B2C / B2B shortcode", "initiator": "Initiator name", "callback_url": "Public address of this system"},
                        send=_daraja, note="Results come back on /api/public/hub/mpesa_payout_result."))
core.register(Connector("payouts_sim", "M-Pesa payout simulator", "PAYMENTS", "payouts", settings={"simulate_down": "Simulate an outage",
                        "hold_results": "Do not answer at once"}, defaults={"simulate_down": False, "hold_results": False}, send=_sim,
                        note="For tests and demonstrations: a phone or shortcode ending 999 fails."))
core.register(Connector("mpesa_payout_result", "M-Pesa payout results (callback)", "PAYMENTS", "payout_results", "IN",
                        note="Safaricom posts the B2C / B2B result here."))


@core.inbound("mpesa_payout_result")
def _result(body: dict, row: dict):
    r = (body or {}).get("Result") or {}
    conv = r.get("ConversationID")
    ok = str(r.get("ResultCode")) == "0"
    fn = RESULTS.get("fn")
    if fn and conv:
        return fn(conv, ok, r.get("TransactionID"), body)
    return {"ignored": True}
