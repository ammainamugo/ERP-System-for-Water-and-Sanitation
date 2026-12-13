"""The integration guide: every way an outside system talks to this one, written from the running application so it cannot drift.

    python -m app.integration_docs            writes docs/INTEGRATIONS.md and docs/integrations.json (used by the user manual)

Part 1 is the guide (how each integration is set up and what it sends and receives), part 2 lists every public and partner
endpoint the application serves (from its routes), part 3 every connector in the integration hub with the names of its settings
and secrets (never values: secrets live in .env or the hub's vault). tests/test_v432 fails if a public or partner endpoint is
missing from the guide.
"""
from __future__ import annotations

import inspect
import json
import re
import sys
from pathlib import Path

PREFIXES = ("/api/public/", "/api/integration/")

PRINCIPLES = [
    "**One door.** Every outside system enters through the endpoints in part 2 and leaves through the connectors in part 3. Nothing else is reachable from the internet except the customer website and apps.",
    "**Stored first, processed once.** Each inbound message is written raw to the integration hub (Admin → Integrations → Inbound) before it is processed, keyed by the sender's own reference (M-Pesa TransID, CheckoutRequestID, X-Event-Id …). The same message again is answered without being processed twice. An authorised user can replay a stored message.",
    "**Outages delay work, never lose it.** Outbound work goes to the hub's outbox with retries and back-off; where two connectors do the same job (two SMS providers, eTIMS VSCU and OSCU) the second takes over when the first is down.",
    "**Secrets by name only.** Keys, passwords and tokens are set in `.env` (or the hub's vault, Admin → Integrations); this guide, the screens and the logs show only their names. Share setting names with partners, never values.",
    "**Authentication.** Partner calls carry `X-CRM-Key` (the integration key, made in Settings → CRM link and shown once). Call-backs carry a token in the URL path (`MPESA_CALLBACK_TOKEN`, `CRM_WEBHOOK_TOKEN`) and, for signed webhooks, `X-Signature` = hex HMAC-SHA256 of the raw body with `<CONNECTOR>_WEBHOOK_SECRET`. Safaricom call-backs can also be held to Safaricom's IP addresses (connector setting `enforce_ip_allowlist`).",
    "**Formats.** JSON in UTF-8 unless stated (USSD gateways post form fields and get plain text). Dates ISO 8601; times with their offset (Nairobi is +03:00); money in KES with two decimals; volumes in m³.",
    "**Limits.** Public endpoints are rate-limited per caller (HTTP 429 with a message); partner endpoints by key. Errors come back as HTTP 4xx with `{\"detail\": \"…\"}` in plain words.",
]

GUIDES = [
    ("M-Pesa (Safaricom Daraja)", "PAYMENTS", [
        "**Customer payments (C2B, paybill).** Register with Safaricom: validation URL `https://SERVER:8001/api/public/mpesa/validate/<MPESA_CALLBACK_TOKEN>` and confirmation URL `…/api/public/mpesa/c2b/<MPESA_CALLBACK_TOKEN>`. Validation accepts only an account number (or new-connection application) that exists (`ResultCode 0`), else `C2B00012`. Confirmation stores the message, posts the receipt once per `TransID` and answers `{\"ResultCode\":0}`; a payment that cannot be matched is kept for reconciliation (Payments → Exceptions).",
        "**Payment prompts (STK push)** from the customer apps, cashiers and exhauster bookings: `MPESA_CONSUMER_KEY`, `MPESA_CONSUMER_SECRET`, `MPESA_SHORTCODE`, `MPESA_PASSKEY`, `MPESA_ENV` (sandbox / production) and `MPESA_CALLBACK_URL` = `…/api/public/mpesa/stk/<MPESA_CALLBACK_TOKEN>`. The result is matched by `CheckoutRequestID`.",
        "**Payouts (B2C / B2B)** for refunds and supplier payments: connector `mpesa_payouts` (`MPESA_B2C_CONSUMER_KEY`, `MPESA_B2C_CONSUMER_SECRET`, `MPESA_B2C_SECURITY_CREDENTIAL`); results to `/api/public/hub/mpesa_payout_result`.",
        "`MPESA_SANDBOX_AUTOPAY` exists only for the sandbox and must never be switched on in production.",
    ]),
    ("SMS", "MESSAGING", [
        "Primary provider Africa's Talking (`AT_USERNAME`, `AT_API_KEY`, `AT_SENDER`); a second provider with any JSON send API (connector `sms_http`: `url`, `to_field`, `text_field`, `sender_id`, `auth_header`, `auth_prefix` and the key `SMS2_API_KEY`) takes over when the first is down. Every message is in Customer care → SMS outbox with its status.",
        "Inbound SMS (short code) and WhatsApp messages from a gateway: `POST /api/public/crm/inbound/<CRM_WEBHOOK_TOKEN>` with `{\"from\": \"+2547…\", \"text\": \"…\", \"channel\": \"SMS\"|\"WHATSAPP\"}`; the reply text is sent back to the customer.",
    ]),
    ("USSD", "MESSAGING", [
        "The USSD gateway (e.g. Africa's Talking) posts each step to `POST /api/public/crm/ussd/<CRM_WEBHOOK_TOKEN>` as form fields `sessionId`, `serviceCode`, `phoneNumber`, `text` (the answers so far joined by `*`). The reply is plain text starting `CON ` (more to come) or `END ` (finished).",
    ]),
    ("WhatsApp (Meta Cloud API)", "MESSAGING", [
        "Outbound bills, receipts and messages: `WHATSAPP_TOKEN` and `WHATSAPP_PHONE_ID`; without them a click-to-chat link is offered instead.",
    ]),
    ("Email", "MESSAGING", [
        "SMTP (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`): remittance advices, statements, payslips, scheduled reports, backup failures. Messages wait in the outbox when the server is unreachable.",
    ]),
    ("KRA eTIMS and GavaConnect", "TAX", [
        "**eTIMS**: the virtual sales control unit on our server (connector `etims_vscu`, key `ETIMS_CMC_KEY_VSCU`) signs bill runs in bulk; KRA's online unit (`etims_oscu`, `ETIMS_CMC_KEY_OSCU`) signs counter invoices and takes over when the VSCU is down. Settings: `tin`, `bhf_id`, `dvc_srl_no`, `base_url`. Supplier invoices are checked against eTIMS before approval.",
        "**GavaConnect** (`GAVA_CONSUMER_KEY`, `GAVA_CONSUMER_SECRET`): PIN and tax-compliance checks of suppliers, payment slips for returns.",
    ]),
    ("Banks", "BANKS", [
        "Statement lines are pulled every six hours for each cash account that names a bank connector (`bank_equity` Jenga, `bank_kcb` Buni, `bank_coop` Connect, `bank_ncba`): key and secret named `<BANK>_…_API_KEY` / `_API_SECRET`; the field names of the bank's JSON are settings, so a change on the bank's side is a setting, not a code change. Banks that push instead post signed JSON to `/api/public/hub/<connector>` (see the hub's signed webhooks).",
    ]),
    ("Partners and the CRM link (integration API)", "PARTNERS", [
        "Base `https://SERVER:8000/api/integration/v1`, header `X-CRM-Key`. A marketing CRM, call centre or partner can read the catalogue (services, zones, ticket categories), create and update leads, read an account's balance and status, open tickets, pull business events after the last id it has seen (`GET /events?after=`) and acknowledge them (`POST /events/ack`). Events can also be pushed to a webhook (Settings → CRM link).",
        "**Meter data gateway**: smart (AMI) and walk-by (AMR) meter head-ends post reads to `POST /api/integration/v1/meter-reads` with `{\"vendor\": \"…\", \"reads\": [{\"meter_no\", \"read_at\", \"value\", \"unit\": \"m3\"|\"l\", \"flags\": [\"LEAK\", …], \"source\": \"AMI\"|\"AMR\"}]}`; reads are validated like any other.",
    ]),
    ("Exhauster bookings (web, USSD, WhatsApp)", "OPERATIONS", [
        "`GET /api/public/ops/exhauster/quote?tank_m3=&distance_km=&informal=` returns the loads, the charge per load and the total from the gazetted tariff. `POST /api/public/ops/exhauster` with `name`, `phone`, `tank_m3`, `distance_km`, `latitude`, `longitude`, `landmark`, `channel` (WEB, USSD, WHATSAPP, APP) books it and returns the job number and quote (also sent by SMS). At most three open quotes per phone a day; an account number from the web is not trusted.",
    ]),
    ("Fleet tracking (Wialon)", "FLEET", [
        "Connector `wialon` (secret `token`, setting `host`): trips of every unit are pulled each hour and matched to work tickets; fuel-card statements and Pesapal Drive exports are imported as files.",
    ]),
    ("Identity and registration checks", "PEOPLE", [
        "**IPRS** (national ID) at hiring: job `iprs`; the simulator `iprs_sim` serves training; a licensed gateway is added as a connector with the same job. **BRS** company searches for suppliers: connector `brs` (secret `token`, setting `base_url`).",
    ]),
    ("Signed webhooks into the hub", "HUB", [
        "Any connector marked inbound accepts `POST /api/public/hub/<connector>` with a JSON body, `X-Event-Id` (the sender's id, for de-duplication) and `X-Signature` (hex HMAC-SHA256 of the raw body with `<CONNECTOR>_WEBHOOK_SECRET`). The answer is `{\"ok\": true, \"duplicate\": false, \"id\": …}` once the message is stored; processing follows.",
    ]),
    ("Backups to a second place", "ADMIN", [
        "Not an API but an outside system: `BACKUP_DIR` (where backups are written), `BACKUP_COPY_DIR` (a second disk or NAS share mounted on the server, written after each backup and checked byte for byte) and `BACKUP_PASSPHRASE` (encrypts every backup file; keep it in the safe — without it a backup cannot be read). Decrypt anywhere with `python -m app.backups decrypt <file.enc> <file>`.",
    ]),
]


SUMMARY = {   # plain words for endpoints whose code has no description
    ("GET", "/api/integration/v1/accounts/{acc}"): "An account's status, balance and last payment (for a call centre or partner).",
    ("GET", "/api/integration/v1/applications/{tag}"): "A new-connection application by its payment tag: stage and amount due.",
    ("GET", "/api/integration/v1/catalog"): "The reference lists: services, zones, lead statuses and sources, ticket categories, campaigns.",
    ("POST", "/api/integration/v1/events/ack"): "Acknowledge events by id (`{\"ids\": [..]}`) so they are not sent again.",
    ("GET", "/api/integration/v1/leads/{key}"): "A lead by the CRM's own id or our lead number.",
    ("GET", "/api/public/access-points/qr.svg"): "A QR code (SVG) for one of the front doors, to install the apps.",
    ("GET", "/api/public/consent/{token}"): "A payer's consent request (opened from the SMS link).",
    ("POST", "/api/public/consent/{token}"): "The payer's answer to a consent request.",
    ("GET", "/api/public/crm/categories"): "The complaint categories a customer can choose.",
    ("POST", "/api/public/crm/report"): "Report a problem from the website (leak, burst, no water …): opens a ticket, reference by SMS.",
    ("POST", "/api/public/crm/track"): "Track a complaint: reference and the last four digits of the phone; a code is sent by SMS.",
    ("POST", "/api/public/crm/track/verify"): "The code from the SMS: the complaint's status.",
    ("POST", "/api/public/crm/ussd/{token}"): "USSD gateway step (form fields sessionId, serviceCode, phoneNumber, text); replies `CON …` or `END …`.",
    ("GET", "/api/public/maps/config"): "Map tiles and routing settings for the apps.",
    ("GET", "/api/public/maps/route/{profile}/{coords}"): "Directions from our routing server (driving, walking, bicycle).",
    ("POST", "/api/public/mpesa/stk/{token}"): "M-Pesa STK push result (Daraja call-back), matched by CheckoutRequestID.",
    ("POST", "/api/public/ops/exhauster"): "Book an exhauster (web, USSD, WhatsApp, app): job number and quote by SMS.",
    ("GET", "/api/public/ops/exhauster/quote"): "Exhauster quote from the gazetted tariff (loads, charge per load, total).",
    ("GET", "/api/public/pay-tag/{tag}"): "What a payment tag (new-connection application) is for and how much is due.",
    ("GET", "/api/public/receipts/verify/{code}"): "Check that a receipt is genuine (code printed on it).",
    ("GET", "/api/public/site"): "The customer website's settings (company, paybill, contacts).",
    ("GET", "/api/public/site/tariffs"): "The tariff in force (bands and charges).",
}


def _auth(path: str, fn) -> str:
    src = inspect.getsource(fn) if fn else ""
    if "{token}" in path:
        return "token in the path"
    if "x_crm_key" in src:
        return "X-CRM-Key header"
    if path.startswith("/api/public/hub/"):
        return "X-Signature (HMAC), X-Event-Id"
    return "none (public, rate-limited)"


def _walk(routes, pre=""):
    for r in routes:
        if hasattr(r, "original_router"):                   # FastAPI 0.165 wraps included routers
            ctx = getattr(r, "include_context", None)
            yield from _walk(r.original_router.routes, pre + (getattr(ctx, "prefix", "") or ""))
        else:
            yield r, pre + getattr(r, "path", "")


def endpoints(app=None) -> list[dict]:
    if app is None:
        from .main import app
    out, seen = [], set()
    for r, p in _walk(app.routes):
        if not p.startswith(PREFIXES):
            continue
        fn = getattr(r, "endpoint", None)
        doc = (inspect.getdoc(fn) or "").split("\n\n")[0].replace("\n", " ") if fn else ""
        for m in sorted(getattr(r, "methods", []) or []):
            if m in ("HEAD", "OPTIONS") or (m, p) in seen:
                continue
            seen.add((m, p))
            out.append({"method": m, "path": p, "auth": _auth(p, fn), "summary": SUMMARY.get((m, p)) or doc or (fn.__name__.replace("_", " ") if fn else ""),
                        "group": next((t for t in getattr(r, "tags", []) or []), "")})
    return sorted(out, key=lambda e: (e["path"], e["method"]))


def connectors() -> list[dict]:
    from . import main  # noqa: F401 - every module registers its connectors on import
    from .hub import core
    return [{"key": c.key, "label": c.label, "group": c.group, "job": c.job, "direction": c.direction, "secrets": list(c.secrets),
             "settings": list((c.settings or {}).keys()), "note": c.note} for c in sorted(core.CONNECTORS.values(), key=lambda c: (c.group, c.job, c.key))]


def markdown() -> str:
    from .main import app
    L = ["# Integration guide", "", f"Water Billing & Customer Management System {app.version}. Generated from the running application by "
         "`python -m app.integration_docs`; the same content is chapter 26 of the user manual.", "", "## Principles", ""]
    L += [f"- {p}" for p in PRINCIPLES]
    L += ["", "## Part 1 — The integrations", ""]
    for title, _, paras in GUIDES:
        L += [f"### {title}", ""] + [f"{p}\n" for p in paras]
    L += ["## Part 2 — Endpoints served to outside systems", "", "| Method | Path | Authentication | What it does |", "|---|---|---|---|"]
    for e in endpoints(app):
        L.append(f"| {e['method']} | `{e['path']}` | {e['auth']} | {e['summary'].replace('|', '/')} |")
    L += ["", "## Part 3 — Connectors in the integration hub", "", "Switched on, tested and watched in Admin → Integrations. Secrets are named only.", "",
          "| Connector | Group | Job | Secrets (names) | Settings | Note |", "|---|---|---|---|---|---|"]
    for c in connectors():
        L.append(f"| `{c['key']}` {c['label']} | {c['group']} | {c['job']} | {', '.join(c['secrets']) or '—'} | {', '.join(c['settings']) or '—'} | {c['note'].replace('|', '/')} |")
    return "\n".join(L) + "\n"


def data() -> dict:
    from .main import app
    return {"version": app.version, "principles": PRINCIPLES, "guides": [{"title": t, "group": g, "paragraphs": p} for t, g, p in GUIDES],
            "endpoints": endpoints(app), "connectors": connectors()}


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "docs"
    (root / "INTEGRATIONS.md").write_text(markdown(), encoding="utf-8")
    (root / "integrations.json").write_text(json.dumps(data(), indent=1, default=str), encoding="utf-8")
    print("wrote", root / "INTEGRATIONS.md")
