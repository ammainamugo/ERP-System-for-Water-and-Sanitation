# Integration guide

Water Billing & Customer Management System 4.32.0. Generated from the running application by `python -m app.integration_docs`; the same content is chapter 26 of the user manual.

## Principles

- **One door.** Every outside system enters through the endpoints in part 2 and leaves through the connectors in part 3. Nothing else is reachable from the internet except the customer website and apps.
- **Stored first, processed once.** Each inbound message is written raw to the integration hub (Admin → Integrations → Inbound) before it is processed, keyed by the sender's own reference (M-Pesa TransID, CheckoutRequestID, X-Event-Id …). The same message again is answered without being processed twice. An authorised user can replay a stored message.
- **Outages delay work, never lose it.** Outbound work goes to the hub's outbox with retries and back-off; where two connectors do the same job (two SMS providers, eTIMS VSCU and OSCU) the second takes over when the first is down.
- **Secrets by name only.** Keys, passwords and tokens are set in `.env` (or the hub's vault, Admin → Integrations); this guide, the screens and the logs show only their names. Share setting names with partners, never values.
- **Authentication.** Partner calls carry `X-CRM-Key` (the integration key, made in Settings → CRM link and shown once). Call-backs carry a token in the URL path (`MPESA_CALLBACK_TOKEN`, `CRM_WEBHOOK_TOKEN`) and, for signed webhooks, `X-Signature` = hex HMAC-SHA256 of the raw body with `<CONNECTOR>_WEBHOOK_SECRET`. Safaricom call-backs can also be held to Safaricom's IP addresses (connector setting `enforce_ip_allowlist`).
- **Formats.** JSON in UTF-8 unless stated (USSD gateways post form fields and get plain text). Dates ISO 8601; times with their offset (Nairobi is +03:00); money in KES with two decimals; volumes in m³.
- **Limits.** Public endpoints are rate-limited per caller (HTTP 429 with a message); partner endpoints by key. Errors come back as HTTP 4xx with `{"detail": "…"}` in plain words.

## Part 1 — The integrations

### M-Pesa (Safaricom Daraja)

**Customer payments (C2B, paybill).** Register with Safaricom: validation URL `https://SERVER:8001/api/public/mpesa/validate/<MPESA_CALLBACK_TOKEN>` and confirmation URL `…/api/public/mpesa/c2b/<MPESA_CALLBACK_TOKEN>`. Validation accepts only an account number (or new-connection application) that exists (`ResultCode 0`), else `C2B00012`. Confirmation stores the message, posts the receipt once per `TransID` and answers `{"ResultCode":0}`; a payment that cannot be matched is kept for reconciliation (Payments → Exceptions).

**Payment prompts (STK push)** from the customer apps, cashiers and exhauster bookings: `MPESA_CONSUMER_KEY`, `MPESA_CONSUMER_SECRET`, `MPESA_SHORTCODE`, `MPESA_PASSKEY`, `MPESA_ENV` (sandbox / production) and `MPESA_CALLBACK_URL` = `…/api/public/mpesa/stk/<MPESA_CALLBACK_TOKEN>`. The result is matched by `CheckoutRequestID`.

**Payouts (B2C / B2B)** for refunds and supplier payments: connector `mpesa_payouts` (`MPESA_B2C_CONSUMER_KEY`, `MPESA_B2C_CONSUMER_SECRET`, `MPESA_B2C_SECURITY_CREDENTIAL`); results to `/api/public/hub/mpesa_payout_result`.

`MPESA_SANDBOX_AUTOPAY` exists only for the sandbox and must never be switched on in production.

### SMS

Primary provider Africa's Talking (`AT_USERNAME`, `AT_API_KEY`, `AT_SENDER`); a second provider with any JSON send API (connector `sms_http`: `url`, `to_field`, `text_field`, `sender_id`, `auth_header`, `auth_prefix` and the key `SMS2_API_KEY`) takes over when the first is down. Every message is in Customer care → SMS outbox with its status.

Inbound SMS (short code) and WhatsApp messages from a gateway: `POST /api/public/crm/inbound/<CRM_WEBHOOK_TOKEN>` with `{"from": "+2547…", "text": "…", "channel": "SMS"|"WHATSAPP"}`; the reply text is sent back to the customer.

### USSD

The USSD gateway (e.g. Africa's Talking) posts each step to `POST /api/public/crm/ussd/<CRM_WEBHOOK_TOKEN>` as form fields `sessionId`, `serviceCode`, `phoneNumber`, `text` (the answers so far joined by `*`). The reply is plain text starting `CON ` (more to come) or `END ` (finished).

### WhatsApp (Meta Cloud API)

Outbound bills, receipts and messages: `WHATSAPP_TOKEN` and `WHATSAPP_PHONE_ID`; without them a click-to-chat link is offered instead.

### Email

SMTP (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`): remittance advices, statements, payslips, scheduled reports, backup failures. Messages wait in the outbox when the server is unreachable.

### KRA eTIMS and GavaConnect

**eTIMS**: the virtual sales control unit on our server (connector `etims_vscu`, key `ETIMS_CMC_KEY_VSCU`) signs bill runs in bulk; KRA's online unit (`etims_oscu`, `ETIMS_CMC_KEY_OSCU`) signs counter invoices and takes over when the VSCU is down. Settings: `tin`, `bhf_id`, `dvc_srl_no`, `base_url`. Supplier invoices are checked against eTIMS before approval.

**GavaConnect** (`GAVA_CONSUMER_KEY`, `GAVA_CONSUMER_SECRET`): PIN and tax-compliance checks of suppliers, payment slips for returns.

### Banks

Statement lines are pulled every six hours for each cash account that names a bank connector (`bank_equity` Jenga, `bank_kcb` Buni, `bank_coop` Connect, `bank_ncba`): key and secret named `<BANK>_…_API_KEY` / `_API_SECRET`; the field names of the bank's JSON are settings, so a change on the bank's side is a setting, not a code change. Banks that push instead post signed JSON to `/api/public/hub/<connector>` (see the hub's signed webhooks).

### Partners and the CRM link (integration API)

Base `https://SERVER:8000/api/integration/v1`, header `X-CRM-Key`. A marketing CRM, call centre or partner can read the catalogue (services, zones, ticket categories), create and update leads, read an account's balance and status, open tickets, pull business events after the last id it has seen (`GET /events?after=`) and acknowledge them (`POST /events/ack`). Events can also be pushed to a webhook (Settings → CRM link).

**Meter data gateway**: smart (AMI) and walk-by (AMR) meter head-ends post reads to `POST /api/integration/v1/meter-reads` with `{"vendor": "…", "reads": [{"meter_no", "read_at", "value", "unit": "m3"|"l", "flags": ["LEAK", …], "source": "AMI"|"AMR"}]}`; reads are validated like any other.

### Exhauster bookings (web, USSD, WhatsApp)

`GET /api/public/ops/exhauster/quote?tank_m3=&distance_km=&informal=` returns the loads, the charge per load and the total from the gazetted tariff. `POST /api/public/ops/exhauster` with `name`, `phone`, `tank_m3`, `distance_km`, `latitude`, `longitude`, `landmark`, `channel` (WEB, USSD, WHATSAPP, APP) books it and returns the job number and quote (also sent by SMS). At most three open quotes per phone a day; an account number from the web is not trusted.

### Fleet tracking (Wialon)

Connector `wialon` (secret `token`, setting `host`): trips of every unit are pulled each hour and matched to work tickets; fuel-card statements and Pesapal Drive exports are imported as files.

### Identity and registration checks

**IPRS** (national ID) at hiring: job `iprs`; the simulator `iprs_sim` serves training; a licensed gateway is added as a connector with the same job. **BRS** company searches for suppliers: connector `brs` (secret `token`, setting `base_url`).

### Signed webhooks into the hub

Any connector marked inbound accepts `POST /api/public/hub/<connector>` with a JSON body, `X-Event-Id` (the sender's id, for de-duplication) and `X-Signature` (hex HMAC-SHA256 of the raw body with `<CONNECTOR>_WEBHOOK_SECRET`). The answer is `{"ok": true, "duplicate": false, "id": …}` once the message is stored; processing follows.

### Backups to a second place

Not an API but an outside system: `BACKUP_DIR` (where backups are written), `BACKUP_COPY_DIR` (a second disk or NAS share mounted on the server, written after each backup and checked byte for byte) and `BACKUP_PASSPHRASE` (encrypts every backup file; keep it in the safe — without it a backup cannot be read). Decrypt anywhere with `python -m app.backups decrypt <file.enc> <file>`.

## Part 2 — Endpoints served to outside systems

| Method | Path | Authentication | What it does |
|---|---|---|---|
| GET | `/api/integration/v1/accounts/{acc}` | X-CRM-Key header | An account's status, balance and last payment (for a call centre or partner). |
| GET | `/api/integration/v1/applications/{tag}` | X-CRM-Key header | A new-connection application by its payment tag: stage and amount due. |
| GET | `/api/integration/v1/catalog` | X-CRM-Key header | The reference lists: services, zones, lead statuses and sources, ticket categories, campaigns. |
| GET | `/api/integration/v1/events` | X-CRM-Key header | Pull mode: events after the last id the CRM has seen (oldest first). |
| POST | `/api/integration/v1/events/ack` | X-CRM-Key header | Acknowledge events by id (`{"ids": [..]}`) so they are not sent again. |
| POST | `/api/integration/v1/leads` | X-CRM-Key header | Create or update a lead by the CRM's own id (crm_id). |
| GET | `/api/integration/v1/leads/{key}` | X-CRM-Key header | A lead by the CRM's own id or our lead number. |
| POST | `/api/integration/v1/meter-reads` | X-CRM-Key header | Meter Data Gateway (v4.1): smart (AMI) and walk-by radio (AMR) meter reads from any head-end system. Body: {"vendor": "...", "reads": [{"meter_no", "read_at" (ISO), "value", "unit": "m3"/"l", "flags": ["LEAK", ...], "source": "AMI"/"AMR"}]} |
| POST | `/api/integration/v1/tickets` | X-CRM-Key header | A complaint / enquiry from an outside system: opens a ticket in the CRM module (v4.0). Send `subcategory` (a CRM code such as TEC-NOWATER) or one of the older `category` values; the reply carries the ticket reference. |
| GET | `/api/public/access-points` | none (public, rate-limited) | v4.7: the address of every front door (for the Apps & portals page and QR codes to install the apps). |
| GET | `/api/public/access-points/qr.svg` | none (public, rate-limited) | A QR code (SVG) for one of the front doors, to install the apps. |
| GET | `/api/public/consent/{token}` | token in the path | A payer's consent request (opened from the SMS link). |
| POST | `/api/public/consent/{token}` | token in the path | The payer's answer to a consent request. |
| GET | `/api/public/crm/categories` | none (public, rate-limited) | The complaint categories a customer can choose. |
| POST | `/api/public/crm/inbound/{token}` | token in the path | SMS short code / WhatsApp webhook: {"from": "+2547…", "text": "…", "channel": "SMS"/"WHATSAPP"}. |
| POST | `/api/public/crm/report` | none (public, rate-limited) | Report a problem from the website (leak, burst, no water …): opens a ticket, reference by SMS. |
| POST | `/api/public/crm/track` | none (public, rate-limited) | Track a complaint: reference and the last four digits of the phone; a code is sent by SMS. |
| POST | `/api/public/crm/track/verify` | none (public, rate-limited) | The code from the SMS: the complaint's status. |
| POST | `/api/public/crm/ussd/{token}` | token in the path | USSD gateway step (form fields sessionId, serviceCode, phoneNumber, text); replies `CON …` or `END …`. |
| GET | `/api/public/d/{token}` | token in the path | A document link sent to the customer (SMS, WhatsApp, email, app). Signed and time-limited; no sign-in. |
| POST | `/api/public/hub/{connector}` | X-Signature (HMAC), X-Event-Id | For banks, meter head-ends and other partners: a signed JSON callback (X-Signature: hex HMAC-SHA256 of the body with the connector's secret <CONNECTOR>_WEBHOOK_SECRET; X-Event-Id: the sender's id for de-duplication). Public, answered after the message is stored. |
| GET | `/api/public/maps/config` | none (public, rate-limited) | Map tiles and routing settings for the apps. |
| GET | `/api/public/maps/route/{profile}/{coords}` | none (public, rate-limited) | Directions from our routing server (driving, walking, bicycle). |
| POST | `/api/public/mpesa/c2b/{token}` | token in the path | v4.21: stored raw by the integration hub first; the same TransID again is answered without posting twice. |
| POST | `/api/public/mpesa/stk/{token}` | token in the path | M-Pesa STK push result (Daraja call-back), matched by CheckoutRequestID. |
| POST | `/api/public/mpesa/validate/{token}` | token in the path | Validation at the door: only references that resolve to an account or application are accepted. |
| POST | `/api/public/ops/exhauster` | none (public, rate-limited) | Book an exhauster (web, USSD, WhatsApp, app): job number and quote by SMS. |
| GET | `/api/public/ops/exhauster/quote` | none (public, rate-limited) | Exhauster quote from the gazetted tariff (loads, charge per load, total). |
| GET | `/api/public/pay-tag/{tag}` | none (public, rate-limited) | What a payment tag (new-connection application) is for and how much is due. |
| GET | `/api/public/receipts/verify/{code}` | none (public, rate-limited) | Check that a receipt is genuine (code printed on it). |
| GET | `/api/public/site` | none (public, rate-limited) | The customer website's settings (company, paybill, contacts). |
| POST | `/api/public/site/pay/lookup` | none (public, rate-limited) | Confirmation of payee: the masked name of the account holder, never the balance. |
| POST | `/api/public/site/pay/stk` | none (public, rate-limited) | Send an M-Pesa PIN prompt to the customer's own phone; the payment is receipted by the call-back. |
| GET | `/api/public/site/tariffs` | none (public, rate-limited) | The tariff in force (bands and charges). |

## Part 3 — Connectors in the integration hub

Switched on, tested and watched in Admin → Integrations. Secrets are named only.

| Connector | Group | Job | Secrets (names) | Settings | Note |
|---|---|---|---|---|---|
| `bank_coop` Co-operative Bank (Co-op Connect) | BANKS | bank_statements | COOP_CONNECT_API_KEY, COOP_CONNECT_API_SECRET | base_url, statement_path, token_path, lines_field, date_field, amount_field, credit_field, debit_field, ref_field, details_field, balance_field | Statement lines pulled every six hours for the cash accounts that name this connector. |
| `bank_equity` Equity Bank (Jenga API) | BANKS | bank_statements | EQUITY_JENGA_API_KEY, EQUITY_JENGA_API_SECRET | base_url, statement_path, token_path, lines_field, date_field, amount_field, credit_field, debit_field, ref_field, details_field, balance_field | Statement lines pulled every six hours for the cash accounts that name this connector. |
| `bank_kcb` KCB (Buni) | BANKS | bank_statements | KCB_BUNI_API_KEY, KCB_BUNI_API_SECRET | base_url, statement_path, token_path, lines_field, date_field, amount_field, credit_field, debit_field, ref_field, details_field, balance_field | Statement lines pulled every six hours for the cash accounts that name this connector. |
| `bank_ncba` NCBA | BANKS | bank_statements | NCBA_API_API_KEY, NCBA_API_API_SECRET | base_url, statement_path, token_path, lines_field, date_field, amount_field, credit_field, debit_field, ref_field, details_field, balance_field | Statement lines pulled every six hours for the cash accounts that name this connector. |
| `bank_sim` Bank statement simulator | BANKS | bank_statements | — | simulate_down | For tests and demonstrations: returns the lines queued for an account. |
| `gps_sim` GPS trips simulator | FLEET | fleet_gps | — | simulate_down | for tests and training: a day of plausible trips per tracked vehicle |
| `wialon` Wialon (GPS trips) | FLEET | fleet_gps | token | host | Wialon Hosting or Wialon Local: trips of every unit, pulled each hour |
| `email_sim` Email simulator | MESSAGING | email | — | simulate_down | For tests and demonstrations: keeps the messages instead of sending them. |
| `email_smtp` Email (SMTP) | MESSAGING | email | SMTP_USER, SMTP_PASSWORD | host, port, from | Remittance advices, withholding certificates and statements to suppliers. |
| `sms_at` Africa's Talking (SMS) | MESSAGING | sms | AT_USERNAME, AT_API_KEY, AT_SENDER | sender_id | Primary SMS provider. AT_USERNAME 'sandbox' uses the sandbox. |
| `sms_http` Second SMS gateway (HTTP JSON) | MESSAGING | sms | SMS2_API_KEY | url, to_field, text_field, sender_id, auth_header, auth_prefix | Any provider with a JSON send API (e.g. Onfon, Advanta, Celcom): used when the first is down. |
| `sms_sim` SMS simulator (tests and demonstrations) | MESSAGING | sms | SMS_SIM_KEY | simulate_down | Delivers nowhere. Never switch it on in production. |
| `mpesa_c2b` M-Pesa paybill confirmations (C2B) | PAYMENTS | mpesa_in | MPESA_CALLBACK_TOKEN | ip_allowlist, enforce_ip_allowlist | Each confirmation is stored first and posted once, however many times Safaricom sends it. |
| `mpesa_stk` M-Pesa payment prompts (STK callbacks) | PAYMENTS | mpesa_in | MPESA_CALLBACK_TOKEN | ip_allowlist, enforce_ip_allowlist |  |
| `mpesa_daraja` M-Pesa Daraja (payment prompts out) | PAYMENTS | mpesa_out | MPESA_CONSUMER_KEY, MPESA_CONSUMER_SECRET, MPESA_PASSKEY | shortcode, callback_url | MPESA_SANDBOX_AUTOPAY must never be switched on in production. |
| `mpesa_payout_result` M-Pesa payout results (callback) | PAYMENTS | payout_results | — | — | Safaricom posts the B2C / B2B result here. |
| `mpesa_payouts` M-Pesa B2C / B2B (pay suppliers and staff) | PAYMENTS | payouts | MPESA_B2C_CONSUMER_KEY, MPESA_B2C_CONSUMER_SECRET, MPESA_B2C_SECURITY_CREDENTIAL | shortcode, initiator, callback_url | Results come back on /api/public/hub/mpesa_payout_result. |
| `payouts_sim` M-Pesa payout simulator | PAYMENTS | payouts | — | simulate_down, hold_results | For tests and demonstrations: a phone or shortcode ending 999 fails. |
| `iprs_sim` IPRS check simulator | PEOPLE | iprs | — | simulate_down | for tests and training: confirms a national ID and name at hiring; switch on the licensed IPRS gateway in production |
| `brs` Business Registration Service (company and business name search) | TAX | brs_checks | token | base_url | eCitizen BRS search API, where the utility has access; otherwise the officer records the search printout |
| `brs_sim` BRS simulator | TAX | brs_checks | — | simulate_down | for tests and training: numbers ending in X are not found |
| `etims_oscu` KRA eTIMS — OSCU (counter invoices, fallback) | TAX | etims | ETIMS_CMC_KEY_OSCU | tin, bhf_id, dvc_srl_no, base_url, start_date, hold_unsigned_bills, simulate_down, timeout | KRA's online unit: counter invoices, and bill runs when the VSCU is down. |
| `etims_vscu` KRA eTIMS — VSCU (bill runs) | TAX | etims | ETIMS_CMC_KEY_VSCU | tin, bhf_id, dvc_srl_no, base_url, start_date, hold_unsigned_bills, simulate_down, timeout | The virtual sales control unit installed on our server: signs bill runs in bulk. |
| `kra_gava` KRA GavaConnect (PIN and TCC checks) | TAX | kra_checks | GAVA_CONSUMER_KEY, GAVA_CONSUMER_SECRET | base_url, simulate_down | Approved-developer credentials from developer.go.ke (GavaConnect). |
