"""KRA GavaConnect (v4.21): the PIN checker and the TCC checker, for supplier registration and before every payment run (payables,
module 7), and for large customers. OAuth client credentials; sandbox https://sbx.kra.go.ke, production https://api.kra.go.ke.
Each check is kept (kra_checks) so a payment run can show when and by whom a supplier was last checked. A simulator answers for
tests: PINs of the right shape are valid; a TCC is valid when it starts with KRATCC and not when it ends in 000."""
from __future__ import annotations

import base64
import json
import re
import urllib.request
from datetime import date, timedelta

from fastapi import HTTPException

from .. import db
from ..hub import core as hub, vault
from ..hub.core import Connector, Rejected, Unavailable

PIN = re.compile(r"^[AP]\d{9}[A-Z]$")


def _base(s: dict) -> str:
    return (s.get("base_url") or ("https://api.kra.go.ke" if s.get("_mode") == "LIVE" else "https://sbx.kra.go.ke")).rstrip("/")


def _token(s: dict) -> str:
    k, sec = vault.get("GAVA_CONSUMER_KEY"), vault.get("GAVA_CONSUMER_SECRET")
    if not k or not sec:
        raise Unavailable("GavaConnect consumer key / secret not set")
    req = urllib.request.Request(_base(s) + "/v1/token/generate?grant_type=client_credentials",
                                 headers={"Authorization": "Basic " + base64.b64encode(f"{k}:{sec}".encode()).decode()})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())["access_token"]


def _send(c: Connector, s: dict, p: dict, op: str):
    if s.get("_mode") == "SIMULATOR":
        if s.get("simulate_down"):
            raise Exception("simulated GavaConnect outage")
        pin = p.get("pin", "").upper()
        if op == "PIN":
            if not PIN.match(pin):
                return {"valid": False, "message": "Invalid PIN format"}
            return {"valid": True, "pin": pin, "name": f"TAXPAYER {pin[-4:]} (SIMULATOR)", "type": "Company" if pin[0] == "P" else "Individual",
                    "status": "Active", "itax_status": "Normal", "obligations": ["Income Tax - Company", "VAT"] if pin[0] == "P" else ["Income Tax - Resident"]}
        if op == "TCC":
            tcc = (p.get("tcc") or "").upper()
            ok = PIN.match(pin) and tcc.startswith("KRATCC") and not tcc.endswith("000")
            return {"valid": bool(ok), "pin": pin, "tcc": tcc, "expiry": (date.today() + timedelta(days=200)).isoformat() if ok else None,
                    "message": "Valid tax compliance certificate" if ok else "No valid compliance certificate for this PIN"}
        if op == "PRN":
            if not PIN.match(pin) or float(p.get("amount") or 0) <= 0:
                raise Rejected("A payment slip needs our PIN and an amount")
            import secrets as _s
            return {"prn": f"{date.today():%Y}{_s.randbelow(10**10):010d}", "pin": pin, "tax_head": p.get("tax_head"), "period": p.get("period"),
                    "amount": float(p["amount"]), "expiry": (date.today() + timedelta(days=30)).isoformat(), "bank_code": "KRA-ITAX"}
        raise Rejected(f"unknown check {op}")
    tok = _token(s)
    if op == "PIN":
        url, body = _base(s) + "/checker/v1/pinbypin", {"KRAPIN": p["pin"]}
    elif op == "TCC":
        url, body = _base(s) + "/v1/kra-tcc/validate", {"kraPIN": p["pin"], "tccNumber": p.get("tcc")}
    elif op == "PRN":                 # GavaConnect's payment registration service, where KRA has enabled it for the PIN
        url, body = _base(s) + "/v1/payment/prn/generate", {"taxpayerPIN": p["pin"], "taxHead": p.get("tax_head"), "taxPeriod": p.get("period"),
                                                            "amount": p.get("amount")}
    else:
        raise Rejected(f"unknown check {op}")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())


hub.register(Connector("kra_gava", "KRA GavaConnect (PIN and TCC checks)", "TAX", "kra_checks", secrets=("GAVA_CONSUMER_KEY", "GAVA_CONSUMER_SECRET"),
                       settings={"base_url": "Address (blank = KRA's by mode)", "simulate_down": "Simulator only: pretend to be down"},
                       defaults={"simulate_down": False}, send=_send, test=lambda c, ctx: hub.call(c.key, "PIN", {"pin": "P051234567X"}), note="Approved-developer credentials from developer.go.ke (GavaConnect)."))


def check(kind: str, pin: str, by: str, tcc: str | None = None) -> dict:
    kind = kind.upper()
    pin = (pin or "").strip().upper()
    if not PIN.match(pin):
        raise HTTPException(400, "A KRA PIN is a letter (A or P), nine digits and a letter, e.g. P051234567X")
    try:
        _, res = hub.dispatch("kra_checks", kind, {"pin": pin, "tcc": tcc})
    except Unavailable as e:
        raise HTTPException(503, f"KRA could not be reached ({e}); try again later") from None
    ok = bool(res.get("valid", res.get("ResponseCode") in ("00", "23000")))
    r = db.fetch_one("INSERT INTO kra_checks (kind, subject, ok, result, checked_by) VALUES (%s,%s,%s,%s,%s) RETURNING *",
                     (kind, pin, ok, json.dumps(hub.redact_obj(res)), by))
    return r


def last(kind: str, pin: str) -> dict | None:
    return db.fetch_one("SELECT * FROM kra_checks WHERE kind=%s AND subject=%s ORDER BY checked_at DESC LIMIT 1", (kind.upper(), pin.strip().upper()))


def history(limit: int = 100) -> list[dict]:
    return db.fetch_all("SELECT * FROM kra_checks ORDER BY checked_at DESC LIMIT %s", (limit,))


def prn(pin: str, tax_head: str, period: str, amount, by: str) -> dict:
    """v4.26: a payment registration number (the payment slip) for a tax return, through GavaConnect where available. When KRA
    cannot be reached, the slip is generated on iTax and its PRN typed in instead."""
    try:
        _, res = hub.dispatch("kra_checks", "PRN", {"pin": (pin or "").upper(), "tax_head": tax_head, "period": period, "amount": float(amount)})
    except Unavailable as e:
        raise HTTPException(503, f"GavaConnect could not be reached ({e}): generate the slip on iTax and enter its PRN") from None
    except Rejected as e:
        raise HTTPException(400, f"KRA refused the payment slip: {e}") from None
    no = res.get("prn") or res.get("PRN") or (res.get("data") or {}).get("prn")
    if not no:
        raise HTTPException(502, "KRA answered without a payment registration number")
    db.execute("INSERT INTO kra_checks (kind, subject, ok, result, checked_by) VALUES ('PRN', %s, TRUE, %s, %s)", (pin.upper(), json.dumps(hub.redact_obj(res)), by))
    return {"prn": str(no), "expiry": res.get("expiry"), "raw": hub.redact_obj(res)}
