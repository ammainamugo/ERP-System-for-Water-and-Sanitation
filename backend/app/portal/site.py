"""Public customer website API (v4.4): company details, service interruptions, tariffs and charges, pay-by-M-Pesa
with confirmation of payee (masked name), receipt verification. No personal data leaves without a sign-in."""
from datetime import date

from fastapi import APIRouter, HTTPException, Request

from .. import config, db
from ..cis.common import plain

router = APIRouter(prefix="/api/public/site", tags=["customer website"])


@router.get("")
def site():
    c = config.COMPANY
    outages = db.fetch_all("""SELECT ref, kind, zones, cause, starts_at, eta FROM crm_api.active_outages ORDER BY starts_at DESC""")
    return plain({"company": {k: c[k] for k in ("name", "short", "phone", "phone_2", "email", "website", "paybill", "slogan", "po_box", "town")},
                  "outages": outages, "hours": "Monday–Friday 8:00–17:00, Saturday 9:00–13:00",
                  "offices": [{"name": "Head office", "where": "Naivasha town, Moi Avenue", "phone": c["phone"]}]})


@router.get("/tariffs")
def tariffs():
    from ..cis.charges import schedule
    s = schedule(date.today())
    keep = ("code", "name", "group", "amount", "unit", "basis", "percent", "applies")
    return {"tariff": s["tariff"], "water": s["water"], "charges": [{k: x.get(k) for k in keep} for x in s["charges"] if x.get("active", True)],
            "criteria": s["criteria"], "criteria_labels": s["criteria_labels"]}


def _rate_ok(key: str, n: int = 3) -> bool:
    return db.fetch_one("SELECT count(*) n FROM cis_payment_requests WHERE (phone=%s OR acc_no=%s) AND created_at > now() - interval '10 minutes'",
                        (key, key))["n"] < n


@router.post("/pay/lookup")
def pay_lookup(req: Request, body: dict):
    """Confirmation of payee: the masked name of the account holder, never the balance."""
    from ..ratelimit import client_ip, limit
    limit(f"site-lookup:{client_ip(req)}", 30, 600)          # stops walking the account numbers for names
    from ..cis.integrity import validate
    v = validate(str(body.get("acc_no") or ""))
    if not v["ok"]:
        raise HTTPException(404, "We could not find that account or new-connection number")
    return v


@router.post("/pay/stk")
def pay_stk(req: Request, body: dict):
    """Send an M-Pesa PIN prompt to the customer's own phone; the payment is receipted by the call-back."""
    from ..cis.integrity import validate
    from ..cis.messaging import mpesa_configured, phone254
    from ..cis.revenue import _stk
    acc = str(body.get("acc_no") or "").strip().upper()
    phone = phone254(body.get("phone"))
    amt = float(body.get("amount") or 0)
    if not validate(acc)["ok"]:
        raise HTTPException(404, "Unknown account")
    if not phone:
        raise HTTPException(400, "Enter a Safaricom number (07xx xxx xxx)")
    if not 10 <= amt <= 300000:
        raise HTTPException(400, "Enter an amount between KES 10 and 300,000")
    if not _rate_ok(phone) or not _rate_ok(acc):
        raise HTTPException(429, "Several prompts were sent recently: please wait a few minutes")
    from ..ratelimit import client_ip, limit                 # v4.11.1: also per network, so many numbers cannot be prompted from one place
    limit(f"site-stk:{client_ip(req)}", 5, 600, "Several prompts were sent from your network recently: please wait a few minutes")
    with db.connect() as c:
        r = _stk(c, acc, phone, amt, "WEBSITE", "website")
    if r["status"] == "NOT_CONFIGURED" or not mpesa_configured():
        return {"status": "NOT_CONFIGURED", "message": f"Online prompts are not switched on yet. Pay with M-Pesa: Lipa na M-Pesa → Paybill {config.COMPANY['paybill']} → account {acc}."}
    return {"status": r["status"], "message": "Check your phone and enter your M-Pesa PIN." if r["status"] == "SENT" else "The prompt could not be sent; please use the Paybill."}
