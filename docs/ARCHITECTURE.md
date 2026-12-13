# Billing and CRM integration: decision record (v4.0)

## The question

Should the CRM and Billing each have their own database, linked by APIs? Or should they share one database?

## The decision

**One PostgreSQL database and one application, built as a *modular monolith*.** Each module owns a schema, and the boundaries between modules are enforced in code, in SQL and in the build. Self-service channels (portal, app, USSD, SMS, WhatsApp) and outside systems reach both modules only through the REST API.

The AMUGO CRM proposal recommends "API + events" and allows a shared database in one case: "CRM and Billing run as one application with one codebase and one release. Even then, the portal, app, USSD and WhatsApp must still go through the API." This ERP is exactly that case. Billing, customers, connections, budget, GL and now CRM are one FastAPI application with one codebase and one release. They are deployed with one `docker compose up`.

The proposal's objections to a shared database are real. They come from *unowned* shared tables. So v4.0 keeps one database but builds in the protections that an API would otherwise give:

| Proposal's concern | How v4.0 handles it in one database |
|---|---|
| A shared table becomes an unowned contract; a Billing schema change silently breaks CRM | Billing publishes a read model in the **`billing_api`** schema: views for accounts, readings, bills, payments, adjustments, disconnections and payment plans. These views are the contract. CRM reads only them, through `app/cis/port.py`. `tests/test_boundaries.py` fails the build if CRM code imports Billing internals or names a Billing table in SQL. If Billing changes a table, it rewrites the view, and CRM is not affected. |
| Any CRM bug can write to the billing ledger (integrity) | CRM never writes Billing tables. It asks Billing through **commands** in `port.py`: `request_adjustment`, `request_service` and `stock_issue`. These call Billing's own functions, so Billing's validation, limits, maker-checker approvals, numbering and audit all apply. Billing alone writes money. |
| Events between the systems | Database triggers write an **outbox** in the same transaction as the Billing change. The events go into `integration.events`: `AccountStatusChanged`, `AccountUpdated`, `PaymentReceived`, `PaymentReversed`, `BillIssued` and `AdjustmentDecided`. The CRM engine consumes them in order and keeps its position in `integration.offsets`, so nothing is lost or handled twice, even across restarts. CRM publishes its own events to the same outbox (`TicketCreated`, `TicketResolved`, `TicketClosed`) for Billing, reports and outside systems. |
| Database credentials expose every table (confidentiality) | Every staff call goes through the sign-in and rights middleware, with new rights `crm_tickets`, `crm_supervise`, `crm_reports`, `crm_settings` and `crm_restricted`. Portal customers see only their own linked accounts and tickets. Staff-conduct tickets are restricted. For defence in depth at the database level, `docs/db_roles.sql` creates separate roles: `crm_app` can use only `crm`, `integration` and read-only `billing_api`. |
| Heavy CRM reports compete with billing runs (speed) | CRM dashboards and reports read only the `crm` schema, which is small and indexed. Account look-ups use the `billing_api` views over Billing's indexes. If reporting load grows, point reports at a read replica. No code change is needed. |
| Billing maintenance stops CRM (reliability) | Both modules are one service, so this risk is accepted and is no worse than today. The event consumer resumes from its offset after any outage. |
| Independent scaling and deployment (availability) | Not needed at NAIVAWASCO's size. The **extraction path** below keeps this option open. |

### Why not two databases now

- **Two databases would need a second deployment, a message broker, a cache, and a second backup and restore plan.** All of these would run on the same hardware and be run by the same small team.
- **A credit note raised from a complaint would cross a network boundary.** It would then need idempotency keys, retries and reconciliation. Today it is one database transaction under Billing's rules.
- **Account search, the account panel and the WASREB complaints return would read cached copies of Billing data.** The data would be minutes old, and there would be cache invalidation to maintain. Today they read live data through the published views.
- **The proposal itself scores the shared database as acceptable for exactly this setup.**

### Extraction path (if CRM ever becomes a separate service)

1. Give `port.py` the same functions but implement them as HTTP calls to Billing. The published read API is already modelled on the `billing_api` views.
2. Relay `integration.events` to a broker such as RabbitMQ or Kafka. The consumer code does not change, because it already works from offsets.
3. Move the `crm` schema to its own database. It has no foreign keys into Billing tables. It refers to accounts only by `acc_no` and to files only by document id.

## Module map

```
app/cis/            Billing, customers, connections, payments …  (owns public.cis_* tables)
app/cis/port.py     Billing's published interface: reads from billing_api.*, commands into Billing's rules
app/crm/            CRM module                                     (owns the crm schema)
  setup.py          starter configuration: charter SLAs, categories, routing, escalation matrix, SMS templates (en / sw)
  sla.py            clocks: round the clock, calendar, office hours; Kenyan holidays; WASREB 14 business days
  tickets.py        ticket lifecycle, routing, tasks, comments, files, merge / link, outages, Billing commands
  notify.py         customer SMS (quiet hours, throttling, templates) and staff alerts
  engine.py         every minute: event consumer, SLA warnings and breaches, escalation matrix, stage limits,
                    auto-close, progress updates, message dispatch
  channels.py       USSD, inbound SMS / WhatsApp, public tracking with a one-time code
  reports.py        dashboards, charter compliance, WASREB complaints return, escalation log, Excel export
  api.py            /api/crm (staff), /api/public/crm (self-service), /api/portal/tickets (customers)
schema.sql          crm.*, billing_api.* (views), integration.* (outbox, offsets, triggers)
```

## Ticket lifecycle

```
NEW ─validate→ VALIDATED ─assign→ ASSIGNED ─start→ IN_PROGRESS ─resolve→ RESOLVED ─(7 days)→ CLOSED
                                     │                 │  ↑                    │
                                     └──── AWAITING_CUSTOMER / AWAITING_THIRD_PARTY (clock paused)
                                                                               └─ reopen (within 7 days)
any open state ─cancel (reason)→ CANCELLED
```

Tickets raised by staff (walk-in, call, field) start validated, and assigned when routing finds an officer. Tickets from self-service channels start as NEW and are validated by an officer.

**Resolution targets** come from the NAIVAWASCO Service Charter:
- 12 hours for a query or complaint by phone or in person, and 3 days in writing.
- 36 hours for bursts on pipes under 100 mm, and 72 hours for pipes of 100 to 250 mm.
- 24 hours after payment for a reconnection.
- 4 days for a new water connection, and 10 days for a new sewer connection.

Every target is capped at WASREB's ceiling of 14 business days. A supervisor can extend a target, with a reason the customer reads, but never past that ceiling.

## Changes to existing behaviour

- **Complaints and incidents are now CRM tickets.** The old request screens, the portal's request form and the external `POST /tickets` all create CRM tickets. Old complaints stay readable under Customers → Account service requests.
- **The external integration API moved from `/api/crm/v1/...` to `/api/integration/v1/...`.** It keeps the same `X-CRM-Key` header. Update any outside system that calls it.

---

# Meter reading and billing: one pipeline (v4.1)

## The question

The meter-reading proposal treats field reading and billing as two parts of one meter-to-cash process, currently spread over nine screens. Should meter reading become a separate system that feeds billing, or should the two stay together?

## The decision

**Keep them together, as one pipeline inside the Billing module.** Meter reading is not a separate system: a reading exists only to become a bill. Every reading follows one status path from task to invoice, in the same transaction space as the bill run:

```
task → captured (field app / office / upload / customer self-read / AMR / AMI)
     → screened (risk score 0–100) ─┬─ 0–19 and small impact → auto-pass ──────────────┐
                                    ├─ L1 / L2 / L3 approver (matrix: score, KES, customer) ─┤→ draft → bill controls → approve → post (numbered) → dispatch
                                    ├─ re-read (different reader) ─┐                   │
                                    ├─ ground verification ────────┴→ screened again   │
                                    ├─ hold (out of this run) / reject (void)           │
                                    └─ 100 = blocked until corrected                    │
     not read at close → named estimate policy → E-marked bill → true-up on the next actual reading
```

What the proposal adds, and how it fits the existing design:

| Proposal | v4.1 implementation |
|---|---|
| One Reading Workbench, not nine screens | **Billing → Reading workbench.** It has tabs for All, Not read, Synced, Flagged, Blocked, Approved, Re-read, Verification, Estimated, Held, Billed and Cancelled, plus Reading tasks and Meter servicing. It replaces the separate exception, re-read and estimate screens. |
| Rules engine and risk score | `cis/screening.py`. Validation (against each account's own history) produces the anomaly flags. Screening adds evidence rules: serial mismatch, meter capacity, OCR mismatch, no photo, geofence, clock and window, reader pattern, seasonal and large-customer changes. Every rule's points and thresholds are settings, with thresholds per customer category. |
| Read-failure codes kept apart from anomalies | Failure codes (gate locked, buried, refused…) carry an action: re-read, verify, service or estimate. Anomalies carry points. |
| Approval matrix, MyApprovals inbox, SLA, segregation, delegation, bulk ceiling | The matrix comes from the score, the KES impact and the customer. The rights **Reading approvals L1 / L2 / L3** go on profiles. **My approvals** gathers readings, bill runs, invoice cancellations, credit and debit notes and policy changes. Readings past their SLA climb a level. The reader can't approve their own reading, the re-reader can't approve the re-read, and L2+ can't correct readings in their own zones. Bulk approval is allowed only up to the ceiling, and each bulk action is logged as a batch. |
| A reading is never overwritten | A correction writes `cis_reading_versions` and keeps the original. A re-read or verification creates a new reading that supersedes the old one. |
| Re-read and verification jobs | `cis_field_jobs`. A re-read always goes to a different reader, preferring one already on that route. A verification records a checklist and an outcome, which can create job cards (meter servicing). The phone app has a **Re-reads** tab. |
| Estimates with policies, cap, true-up | Named policies: average, category default, pro-rated new connection, carried-forward new connection, per house or metered source. After 2 estimates in a row, a ground verification is raised and the next estimate needs L2. When an actual reading arrives, it is billed less what the estimates already charged. If the estimates over-billed, a credit note is raised through the adjustment approvals. |
| Staged bill run, gapless series | Draft → **bill controls** (count, m³, KES and estimated share vs the last cycle, plus the top 20 changes; a sign-off is needed beyond ±10%) → approve → post → **dispatch** (SMS). BILL, SW, INV, CN and DN each have their own gapless series. A number is taken only at posting, and there is a gap check in the **Invoice register**. |
| Smart-meter readiness | The **Meter Data Gateway** (`POST /api/integration/v1/meter-reads`) accepts AMI and AMR reads. The billing read becomes a screened reading. Interval data is stored, and alert flags create job cards. A silent smart meter goes back on the manual route. |
| 360° account and CRM | A CRM billing dispute (wrong reading, high or estimated bill) asks Billing for a re-read through `port.request_reread`. The result returns as a **FieldJobDone** event and is written on the ticket. The ticket shows the reading's photo next to the complaint. |
| Maker-checker on settings | Screening rules, the approval matrix, estimates, the calendar and numbering are proposed by one person and approved by another. The history is kept. |

The CRM boundary from v4.0 still holds: CRM reads the new `billing_api.readings_full`, `billing_api.field_jobs` and `billing_api.cycles` views, and asks for re-reads only through `port.py`.

## Not built yet

- **On-device OCR:** the app sends an `ocr_value` once an OCR SDK is chosen. The screening rule is ready.
- **Bluetooth AMR walk-by pairing.**
- **Route sequencing and the live reader map.**
- **Customer self-read in the app with a QR card.** The server accepts source `SELF`.
- **KRA eTIMS.** This is a decision for your tax advisor.

## Menu changes

- **Analysis & reports** is a module of its own. It holds the pre-billing checks, billing analysis, account history, the billing, weekly, sales, volume and adjustment reports, and the collection reports.
- **Billing setup** (Tariffs, Sewer billing, Billing settings) has moved under **Admin**.


# v4.2 — Collections & Disconnection Management

## The integration decision

The proposal describes debt collection and disconnection as two systems that hand accounts to each other (a debtor
list goes to a disconnection list, the disconnection list comes back as "paid / not paid"). That hand-off is where
wrongful disconnections, double contact and lost reconnections come from. They are now **one sub-module of Billing**:

| Choice | Why |
|---|---|
| **One case per account** (`cis_collection_cases`) | Stage, score, strategy, holds, owner and next action live in one place; the workbench, the orders board, the field app and CRM all read the same row. |
| **One order life cycle** (`cis_disconnections`: NOTICE → ORDERED → DISCONNECTED → RECONNECT → RECONNECTED, or CANCELLED / REMOVED) | Notice, order, cut, reconnection and fee are steps of one record, with the eligibility check stored at each step. |
| **Synchronous with Billing and Payments** (same database, same transaction space) | A receipt calls `collections.after_payment` in the same request: the notice is cancelled or the reconnection ordered before the cashier's screen refreshes. Money and supply must never disagree. |
| **Events and published views with CRM** (the v4.0 boundary, now in both directions) | Billing reads CRM only through `crm_api.open_disputes`, `crm_api.active_outages`, `crm_api.tickets`. CRM reads Billing through `billing_api.collection_cases`, `collection_orders`, `arrangements` and `port.collection_status`. CRM's `TicketCreated / Resolved / Closed` events reach the collections consumer (`integration.offsets` consumer `collections`), which holds or releases orders; Billing publishes `CollectionOrderChanged` and `ArrangementChanged`. |
| **Field jobs for tamper** | A reading above the disconnection reading opens a VERIFY job (source TAMPER) through the v4.1 job pipeline; the TAMPER outcome triggers the penalty and the mains order. No second job system. |
| **Policy as data, maker-checker** | Key `collections` in `cis_settings`, proposed and approved through `cis_setting_changes` like the screening rules. |

## Engine

`app/cis/collections.py`. A background thread (started with the CRM engine) consumes events every minute and runs
the full pass once a day; **Run strategy now** does it on demand (≈10 s for 12,000 cases).

1. **Facts** in a fixed number of queries: balance, FIFO ageing over invoices and the legacy listing, average bill,
   months with a payment, broken promises / arrangements, past disconnections, open order, plan, promise, CRM
   disputes, outage in the zone, manual holds, vulnerability, last message.
2. **Stage** from days past due of the oldest unpaid charge (immaterial remainders below `min_case` do not count).
3. **Scorecard** — every point from a named factor (shown in the customer 360 as "why this score").
4. **Band** (low / medium / high) and **value tier** (top 10 % / next 30 % of overdue).
5. **Strategy** from the matrix and the **next action** from its ladder, then bounded: an order in progress decides;
   arrangements and promises are monitored; below the disconnection threshold it stays a reminder; holds turn
   enforcement into HOLD; protected customers need a manager; no mobile → collect one on the next reading round
   (small debts) or visit; write-off review when the criteria are met.
6. **Capacity** per officer per day (calls, visits); **automated messages** within contact hours, at the cadence, under
   the daily cap, never to the control group.
7. Arrangements refreshed, promises refreshed, tamper sweep, reconnection SLA alerts, month-end **snapshot**.

## Eligibility (the hard rules)

`eligibility(acc, stage)` runs at NOTICE, ORDER and FIELD: connected and pursued account; overdue ≥ max(KES 1,000,
one average bill); oldest bill ≥ 30 days past due; notice served ≥ 7 days with proof (SMS delivery, hand delivery
with photo, post, email); no open billing dispute; no outage in the zone; no arrangement or promise; no hold or
moratorium; protected customer approved by a commercial manager; no payment in the last 48 hours; permitted day,
hour and not a holiday (field). A failed check at the meter returns **409 — do not disconnect** with the reasons.

## Tables and views added

`cis_collection_cases`, `cis_collection_holds`, `cis_vulnerable`, `cis_collection_snapshots`, `cis_provision_runs`,
`cis_collection_runs`, `cis_collection_alerts`; columns on `cis_debt_actions` (disposition, rpc, reason_code, rule_id,
stage), `cis_disconnections` (kind, notice proof, eligibility snapshots, seal, photo before, distance, outcome,
attempts, planned date, reconnect due / seal / reading / fee code, cancel code, protected approval, wrongful,
self-reconnection, penalty invoice, hold) and `cis_payment_plans` (segment, reason, acceptance, approval level,
misses, waiver). Schema `crm_api`; views `billing_api.collection_cases / collection_orders / arrangements`;
triggers `tg_int_disconnection`, `tg_int_plan`.

## What changed for existing screens

- *Debt follow-up* became **Promises & messages** (promises, outbox, message wording); debtors are worked in the
  **Collections workbench**, payment plans in **Payment arrangements**.
- *Disconnections* became the **orders board** (`/cis/disconnections` redirects).
- The old API (`/api/cis/debt/*`, `/api/cis/disconnections/*`, `/api/cis/field/disconnections/*`) still works and
  goes through the new rules.
- Phone app: live check before the cut, seal, photos before and after, geofence, outcome codes; meter readers see
  **ask for mobile** on accounts collections cannot reach.
- Customer portal: **Clear your balance in instalments** — the customer sets up an arrangement online.

## Not built yet

- Legal / debt-collection-agency hand-off file and agency portal.
- Smart-meter remote disconnection (the order life cycle has room for it: method `REMOTE`).
- Payment-probability model trained on outcomes (the scorecard is deliberately rule-based and explainable until
  there is a year of outcome data in `cis_collection_snapshots`).


# v4.3 — Revenue Integrity Suite

## The integration decision

The blueprint draws the suite as "cooperating services around an immutable event ledger", with a separate Payments
Hub, workflow engine, risk service and reconciliation service. For this ERP the better design is **one money ledger
inside Billing, made immutable by the database itself**, with the suite's controls as modules around it:

| Blueprint idea | How it is built here | Why |
|---|---|---|
| Event-sourced ledger, no UPDATE / DELETE | `cis_payments` stays the receipt ledger; triggers `tg_payment_guard` and `tg_no_delete_*` refuse deletes and any change to amount, reference, date, receipter or account; status only POSTED → REVERSED. Balances already come from receipts (they were never stored). | The control sits below every code path (API, scripts, a DBA at a psql prompt) — a separate service would only protect its own API. Receipting, collections and disconnection stay in one transaction space (v4.2). |
| Hash-chained receipts, daily anchor, QR | `tg_receipt_chain` computes SHA-256(prev hash ‖ fixed facts) under an advisory lock; `verify_chain()` checks every row and every link; `cis_receipt_anchors`; `/verify/<code>` public page; QR on the receipt PDF. | Tamper-evident without new infrastructure. |
| Payments Hub with UPID | `cis_payment_inbox` (raw payload, hash, UPID, unique on channel + transaction) and `integrity.ingest()`; C2B confirmation and validation go through it; reconciliation recovers missed callbacks through the same path. | One door for every channel; the resolution rule is recorded on the receipt. |
| Re-allocation / reversal / refund workflows | `cis_money_cases` (+ the existing `cis_refunds` with the same controls). The old transfer and reverse endpoints now open cases. | No second approval engine: approval limits are a policy setting (maker-checker key `integrity`). |
| Integrity Risk Engine, case management | `integrity.scan()` (nightly with the collections run, and on demand) + per-case scoring; `cis_risk_events` with review by someone other than the person concerned. | Explainable rules, every score with its reasons. |
| SoD engine, recertification, PAM | `assurance.sod_conflicts` checked when a profile is assigned (409 unless justified, logged); `sys_access_reviews`; `sys_users.expires_at / vendor` enforced at login and on every session. | Built into the existing auth layer. |
| CRM integration | Guarantee credits read `crm_api.outages_history` and `crm_api.sla_breaches`; "paid but not reflected" tickets are traced through `crm_api.tickets`; CRM sees receipts through `billing_api.receipts`. | The v4.0 boundary holds in both directions. |

## Controls, end to end

1. **At the door** — validation rejects unknown references; confirmations are stored raw, de-duplicated on TransID and
   resolved account → application → old account → meter → invoice → payer phone → suspense (with an SMS to the payer).
2. **Receipt** — gapless number, hash, verification code; cash only inside an open till session; cheques uncleared until cleared.
3. **Correction** — a money case: reason code and evidence; payer consent by code or link for every move (threshold
   configurable); risk score; checker ≠ maker ≠ receipter, not linked; level by amount, one level up if the money moved
   before; paired posting; both customers notified; sampling to internal audit.
4. **Refund** — refund-to-source; KYC for third parties; staff-phone and shared-beneficiary blocks; cooling-off;
   AML; offsets; three people.
5. **Detection** — the sweep raises events once (unique on rule + object) for audit review.
6. **Reconciliation** — statement imports with control totals and maker-checker; matched, recovered, suspense, breaks.

## Not built yet

- B2C refund payout and bank host-to-host APIs (the refund release records the payment reference; payouts stay manual).
- MFA / SSO and a WORM vault outside the database (the audit trail is in the database; the daily anchor is the bridge).
- KRA eTIMS — still a decision for the tax advisor.
- Check digits on new account numbers (the resolution order and validation catch most typos today).


# v4.4 — Customer website & apps, employee mobile app, workforce assignment

## The integration decision

**Three front doors on separate ports, one back end and one database.** The customer site, the staff phone app and the
back office are three small ASGI applications in one process (`app/serve.py` runs them with `asyncio.gather`, so they
start and stop together; `SERVE_ONLY` runs a subset when they are split across hosts later). Each mounts only the routers
it needs and shares the same modules, rules, audit trail and database — there is no second copy of any business logic
and nothing to synchronise.

| Port | App | Routers mounted | Gate |
|---|---|---|---|
| 8000 | `app.main` | everything | sign-in + rights (unchanged) |
| 8001 | `app.customer_main` | public site, CRM public + portal, portal, receipt verification / consent, connections public, account public | middleware returns 404 for any `/api/*` that is not `/api/public/*` or `/api/portal/*`; security headers |
| 8002 | `app.staff_main` | mobile, meter-to-cash, collections, integrity (cases), ops, customers, CRM, CIS, auth | sign-in → **Gate**: path allow-list, `mobile_app` view right, `X-Device-Id` required and not blocked |

Why separate ports rather than paths on one port: the customer port can be published on the internet (behind a reverse
proxy / WAF) while 8000 stays on the office network; a fault or overload on the public site cannot exhaust the back office;
and a staff API simply does not exist on the public port, rather than being protected by a rule that could be got wrong.

The front end stays **one code base** built into three entry pages (`index.html`, `customer.html`, `staff.html`), so the
portal, receipt check and the field screens are the same components everywhere.

## Employee mobile app: rights decide the features

* The admin switches the app on per profile (`mobile_app` view). Each feature has the rights that unlock it
  (`app/mobile.py: FEATURES`); `/api/mobile/home` returns the features and counts for the signed-in user, and the app shows
  only those tabs. Changing a profile's ordinary rights changes the app — there is no separate mobile permission model.
* Every call from the app carries the phone's id. Phones register on sign-in (`sys_devices`); blocking a phone revokes the
  user's sessions and refuses that phone at the gate.
* Approvals on the phone use the same endpoints and limits as the back office (reading levels, money-case levels,
  arrangement and refund rights); the phone adds no new way to approve.

## Workforce assignment

* **Route books** (`cis_route_books`, one row per month and route): readers see only their routes (`/cis/routes?mine=1`),
  opening another route or capturing a FIELD reading on it is refused (`routebooks.check_capture`). Rotation is computed
  from the previous months' books; assigning past the limit needs an override reason, which is stored and audited.
  Until a month has books, readers see every route (no change for sites that do not use them).
* **Order re-assignment** (`cis_order_assignments`): supervisor right, reason, COI check; the order keeps its notice, checks,
  attempts and number.
* **Officer zones**: `sys_users.zones` now also routes collection cases to the officer covering that zone.

## Not built yet

* Native store apps (the apps are installable PWAs; a Capacitor wrapper can reuse them unchanged).
* Push notifications to staff phones; per-feature offline packs beyond readings.
* Route books by walk sequence / GPS optimisation.


# v4.5 — One ledger and statement reconciliation

## The problem

Two sets of tables grew side by side: the analytical tables loaded from the old system's reports (`billing_listing`, `sales`,
`collections`, `adjustments`) and the operational tables of the billing system (`cis_readings`, `cis_invoices`, `cis_payments`,
`cis_adjustments`). Each screen read one set or a hand-made union of both, so after go-live the analysis stopped at the last
uploaded month, the account statement missed receipts taken at the counter, uploaded months after go-live did not reach the
accounts, and re-uploading an adjustments month deleted the adjustments raised in the system.

## The integration decision

**The analytical tables hold both origins; the operational tables stay the record of what the system did.**

* `origin` (FILE | SYSTEM) on `collections`, `sales`, `billing_listing` (`adjustments.source` already marked system rows).
* Database triggers mirror every posted / reversed receipt (split over bill types like the account's latest bill; a reversal is a
  negative row on the day) and every issued / cancelled invoice, in the same transaction. The bill run writes the month's listing
  (`ledger.system_listing`), chaining balances from the previous month.
* Loading a file replaces only FILE rows of its months; rows the system already holds (receipt reference, invoice number + bill type,
  account-month) are skipped and reported; the mirror skips a receipt whose reference already came by file.
* `ledger.transactions()` is the one list of money movements since the opening date (system + uploaded, de-duplicated); the balance
  SQL, statement, account ledger and portal use the same rule. After a file loads, `ledger.after_load` refreshes reading history,
  notes unknown accounts and re-scores the collections cases of the accounts it touched.
* Analysis code did not change: it keeps reading the analytical tables, which are now complete.

Rejected: views unioning the two sets for every report (dozens of queries to rewrite, slow on 1M+ rows) and copying uploaded rows
into the operational tables (would push unverified history through billing rules, numbering and the receipt hash chain).

## Statement reconciliation (`app/cis/recon.py`)

Upload → parse (header row found anywhere in the first 40 rows; synonyms for date / reference / details / paid in / withdrawn /
amount / status / account / payer) → classify (non-customer credits excluded) → match against `system_receipts(channel, period)`:
system receipts by payment reference + uploaded receipts grouped by reference + (bank) cash-office banking → items stored with
status. Re-match keeps explanations; sign-off by a second person opens `cis_recon_breaks`. The v4.3 control-total import
remains for its breaks and cash banking view.

## Not built yet

* Bank statements by API (Equity / KCB / Co-op open banking) and the M-Pesa *Pull Transactions* API instead of files.
* Re-taking opening balances when pre-go-live months are uploaded after the opening balances were set.


# v4.6 — Customer self-service on the one ledger

## The integration decision

The customer channels (portal at `/portal`, customer app on port 8001, staff app look-up) read **the same functions** the back
office uses — `ledger.transactions / receipts / invoices`, `common.balances`, `cis_history`, `readings.capture`,
`revenue.pay_prompt` — through `app/portal/selfservice.py`. There is no customer-side copy of any figure, so a receipt taken at
the counter, an M-Pesa callback, an uploaded collections file or a credit note shows to the customer the moment it exists, and the
customer's own actions (a meter reading, a payment, a ticket) enter the normal staff workflows.

* **Access**: every account route calls `_mine(user, acc_no)` (account LINKED to the signed-in customer); receipts and payment
  requests are checked through the account they belong to. A test fails the build if a new account route forgets it.
* **Self-reading**: `source='SELF'` readings go through the same screening (risk score, levels); accepted ones bill, doubtful ones
  raise a re-read for the route's reader; the response gives m³ and the estimated bill (`billing.compute_one`).
* **Pay → receipt**: `POST /accounts/{acc}/pay` returns the request id; `GET /payments/{id}` turns PAID when the STK callback
  posts the receipt, and returns the receipt and new balance.
* **Messages**: payment-received by database trigger (same transaction as the receipt); bill and high-usage after bills are
  dispatched (`notify_bills`); due-date reminders in the nightly collections run (`send_reminders`).

## Ideas taken from leading utilities

High-usage alerts and usage tracking, bill explanation and comparison, paperless billing with reminders, payment status that
answers "did my payment go through?", and pay from every screen. Adapted to Kenya: M-Pesa PIN prompt with Paybill fallback,
meter photo reading for estimated accounts, SMS-first messages.

## Not built yet

* Native push notifications (the app shows messages in-app; SMS goes through the outbox).
* M-Pesa Ratiba (standing order) for automatic monthly payment.
* Pay several accounts in one prompt (M-Pesa takes one account reference per payment).


# v4.7 — Four front doors on their own ports

| Port | Server | Page | APIs reachable |
|---|---|---|---|
| 8000 | `app.main:app` | `index.html` (back office) | all, behind staff sign-in and rights; `/portal`, `/field` forward to 8001 / 8002 |
| 8001 | `app.customer_main:app` | `customer.html` (website + `/portal`) | `/api/public/*`, `/api/portal/*` only |
| 8002 | `app.staff_main:app` | `staff.html` (staff app) | the phone's APIs, mobile-app right, registered phone |
| 8003 | `app.customer_main:customer_app` | `app.html` (customer app shell) | `/api/public/*`, `/api/portal/*` only |

8001 and 8003 are two instances of the same `build()` (same routers, middleware and rules); only the entry page differs, so the
web portal and the customer app cannot drift apart. `app/access.py` knows every door's public address (env override, else the
browser's host with the port swapped) for redirects, the Apps & portals page, QR codes and the website's app link.


# v4.9 — Verified sign-up and sign-in

**Proof of ownership replaces manual checks.** Possession of the phone registered on an account is what links it: the customer's
own number (code to it at sign-up) links every account registered to that number automatically (`portal.api.sync_accounts`, run at
sign-up and on every `/me`); any other account is approved by a code to the phone registered on *that* account. Customer service
only handles accounts with no phone on record. Links made through the number end when the account's number changes.

`app/portal/security.py`: codes (CSPRNG, HMAC with a server key over verification id + phone + purpose + code, constant-time
compare, 10 min, single use, superseded by any newer code for the same phone and purpose, 5 tries, per-number and per-address
throttles, failures table), proof-of-work challenge (SHA-256, HMAC-signed, expiring, single-use) and trusted-device tokens
(hashed, 90 days, separate cookie restricted to the sign-in path). Flows: `/auth/challenge` → `/auth/start` → `/auth/verify`
(ticket) → `/auth/complete`; `/auth/login` (+ `/auth/login/verify` on a new device); `/accounts/link` (+ `/accounts/link/verify`).
The old `/auth/code`, `/auth/register`, `/auth/reset` are retired.

Why proof-of-work and not an image or slider puzzle on its own: puzzles are now solved by machine-learning bots and shut out people
with poor sight; a proof-of-work makes each automated request cost computing time, is invisible to most people and keeps no data
about them. The slider only starts it. The decisive controls for SMS abuse remain the send throttles.

Not built: passkeys (WebAuthn) as a phishing-resistant alternative to SMS codes; showing customers their remembered devices
with a "sign out everywhere" button (sessions are revoked on a password change).

# v4.10 — Maps that work, leads to closures, account changes on the record

## The integration decisions

* **Maps (`frontend/src/cis/geo.tsx`)**. The "403 Access blocked" tiles came from our own `Referrer-Policy: same-origin`
  header: cross-origin tile requests carried no Referer, which the OpenStreetMap tile usage policy requires. The header is now
  `strict-origin-when-cross-origin` (origin only, never the path) and the tile layer asks for the same. Every map is built by one
  `makeMap()` with three free, key-less basemaps and a remembered switch: **Streets** (OpenStreetMap, canonical host),
  **Light** (CARTO Voyager, OpenStreetMap data) and **Satellite** (Esri World Imagery with road and place labels). A basemap that
  keeps failing is swapped for the next one, each tried once; with no internet one note says so. OpenFreeMap (vector tiles, no
  limits) was considered: it needs MapLibre GL (WebGL), which is heavier on the field phones — it is the upgrade path.
* **GPS accuracy**: `bestFix()` uses `watchPosition` with high accuracy and no cached position, keeps the best fix and stops at
  ±8–10 m or 25–30 s; the accuracy circle and a good / fair / poor badge are shown, the pin can be dragged, and the satellite view
  lets staff put it on the right roof. The phone's first fix is often a cell-tower guess hundreds of metres off — that was the
  "accuracy is very off".
* **Directions inside the app**: every "Directions" link (including those in map pop-ups and the staff app) is caught by one
  `DirectionsHost` per app and opens the route on our map — OSRM on the FOSSGIS servers (`routing.openstreetmap.de`; car, foot,
  bike; no key), with distance, time, turn-by-turn steps, follow-me and re-routing when the user leaves the route. **Google Maps**
  stays one tap away, and a user can choose to always open Google Maps instead (remembered on the device). For heavy use point
  `ROUTER` at a self-hosted OSRM or an openrouteservice instance. The map code loads only when a map or route is opened.
* **Leads**: who the request comes from (owner, tenant, institution, government agency) becomes the application's applicant type
  (and the government tariff); scheme / zone / route are the network's own lists, suggested from the GPS point by the nearest
  metered accounts (`/cis/marketing/nearest`).
* **Customer care is the CRM**: a lead can open a "New connection follow-up" ticket; such a ticket raised in Customer care without
  an account opens a lead. Every lead event (contacts, application, stage, account opened) is written as an internal note on the
  ticket. The CRM still reaches Billing only through `cis.port` (`port.new_connection_enquiry`); the external-CRM webhook and
  integration API are unchanged and optional.
* **Connection form**: customer before landlord; "the customer is the landlord" copies (and keeps in step) name, phone, ID, KRA
  PIN and email into the landlord section, unticking clears it; customer type (tariff category) comes before the deposit, and the
  deposit class is taken from the tariff in force — one class is chosen for you; where the tariff splits by premises and volume,
  the expected monthly use picks the band.
* **Account requests**: the account is found by number, old number, meter, phone, ID, name or plot (`/cis/requests/lookup`) and
  its current values fill in; staff tick what is changing and see now → new. Status can change here except to a closed status.
* **Accounts audit trail** (`/cis/account-audit`): every row of `cis_account_changes`, typed (details, tariff, service, status,
  meter, ownership, closure), joined to the request or closure behind it, who asked and who approved.
* **Closures** (`app/cis/closures.py`): one case per closure in **Account closures**, stage by stage — final reading and final bill
  → meter removed and returned to the store (serial checked; good back to stock, faulty set aside) → deposit set against the final
  balance and the rest refunded in cash (a refund in the Refunds queue) or **moved to another account as a payment after the
  customer gives the one-time code** sent to the account's registered phone (same code rules as sign-in: latest only, single use,
  10 minutes) → approval by a different person → closed, SMS to the customer. The customer's request is a Customer care ticket
  ("Close of account"), opened automatically when none is given; each stage is noted on it.
* **Closed accounts on the customer apps** (`portal.api.access`): a better rule than "visible only with another open account" —
  a closed account stays **read-only** (bills, statement, receipts, refund status; no readings, no changes; paying only what is
  still owed) while anything is unsettled and for 90 days after closing (setting `portal.closed_grace_days`), so the customer can
  see the final bill and refund; after that it shows only next to another open account (as history); otherwise it is no longer
  shown at all. A new holder of the same number or property never sees it (links follow the verified phone, v4.9).
* **Units**: one way everywhere — KES, m³, kWh, No., KES/m³ (`app/units.py`, `frontend/src/units.ts`); KPI units in the database
  were converted, new and imported ones are normalised. **Captions**: every back-office page and every staff-app screen has a
  title and a one-line caption.

## v4.10.1 — our own routing servers and the OpenFreeMap option

* **Routing through our server** (`app/maps.py`): every app asks `/api/public/maps/route/{car|foot|bike}/{lon,lat;lon,lat}`
  on its own port; the billing server forwards to **our OSRM servers** (`osrm-car`, `osrm-foot`, `osrm-bike`, docker compose
  profile `routing`, graphs built from the Geofabrik OpenStreetMap extract of Kenya by `routing/build.sh`, MLD pipeline).
  Admin → Settings → Maps chooses *ours, then public* (default), *ours only* or *public only*. Answers are cached 10 minutes,
  limited to 60 a minute per address (`ROUTE_PER_MIN`), and both points must lie inside the service area — the customer ports
  are public, so this stops our servers becoming a free routing service for others. The browser never calls a routing
  service directly any more, so the server address and the fallback can change without an app update.
* **Monthly refresh without downtime**: `build.sh` builds into a dated folder, checks the download's checksum, test-routes each
  graph in a throw-away container, and only then switches `routing/data/current` and restarts the servers; a failed build leaves
  the running servers untouched. The two newest builds are kept (roll back by pointing `current` at the older one).
* **OpenFreeMap vector basemap** as an option beside Streets / Light / Satellite: offered only where the device has WebGL;
  MapLibre GL (~1 MB) is its own file, downloaded only when someone picks the vector map; if the style cannot load the map falls
  back to Streets without forgetting the person's choice. Admin sets which basemaps are offered, the vector style
  (Liberty / Bright / Positron) and the default per app (back office, staff phones, customer apps — `body data-app`).
  `OPENFREEMAP_URL` points it at our own OpenFreeMap / tile server later.

## Not built yet

* Offline map packs for the field app.
* Self-hosting OpenFreeMap tiles (their full-planet images are large; a Kenya-only tile set with Planetiler is the lighter path).
* Field-app screens for the closure steps (final reading and meter removal are recorded in the back office today).

# v4.11 — Debt ageing by bill type; billed-but-not-paying aged

* **Debt ageing by bill type** (`analysis/aging.py: by_type`). The ageing itself is unchanged (closing balance matched to the
  charges newest first). Each month's aged amount is shared over what that month was billed for: the account's invoices of
  the month by bill type (`sales`, names unified with Settings → Bill types), or — where no invoice detail is on record — the
  listing's charge columns (water, sewer, meter rent, sanitation levy, fittings, connection, others). Debit adjustments are
  their own type, debt older than the first listing is "Brought forward (before records)", credit balances are not split.
  The split reconciles to the ageing account by account and band by band (tested). Bill type is a grouping like any other
  (combine with scheme, zone, status …) and the cell drill-down lists the accounts owing that type.
* **Billed, not paying** keeps its rule (billed in the last N months, no payment for N+ months) and its months-without-payment
  bands, and now carries each account's debt aged in the Debt ageing bands ("Debt by age" view, Excel, CSV and the account
  list) plus Bill type as a grouping. Per-account figures (billed in window, billed since payment, closing balance) are not
  split by bill type; account counts under bill types overlap (an account owing water and sewer is under both) and the page
  says so.
* An index on `sales (acc_no, period)` keeps the split to a few seconds on the full ledger; results are cached until the
  data changes.

# v4.12 — Meter-reading exceptions as field work; active users only; where the customer is

* **Exception policy as rules, not code** (`cis/common.py: DEFAULT_RULES`, Settings → Billing policy). The vendor's fixed
  thresholds flagged too much. A run of "could not read" codes (gate locked, covered, box locked, not seen, no water, access
  denied, not in use) is one group: `readings.exception_history` looks back 12 months, `exception_policy` decides per account
  whether this month is the 1st (flag EXC_FIRST + investigation ticket), 2nd–3rd (estimate quietly) or 4th+ (flag EXC_PERSIST +
  verify/disconnect ticket, then quiet with the ticket kept open). No meter, use while cut off (CONP) and use while dormant
  have their own flags. Policy-only flags go to level 1, never block billing, and suppress the old ESTIMATE_STREAK flag.
* **Tickets to people, not queues** (`cis/reading_tickets.py`). Field work becomes an internal CRM ticket (`tickets.create(...,
  internal=True)`: channel SYSTEM, no customer SMS, no duplicate check) assigned to the route's plumber from Settings →
  Route plumbers (route, else zone, else default). One open ticket per account and kind.
* **Vendor reports in, coordinates kept apart** (`readings.import_xlsx`, `cis_reading_geo`). Uploaded coordinates are the
  vendor's, not our phones': they live in `cis_reading_geo` per period (with a meter-number mismatch flag) and fill an
  account's position only when it has none and the meter matches; they are never written onto a reading as if GPS-captured.
* **Only active users get work** (`auth/workload.py`). "Active" means `active AND (expires_at IS NULL OR expires_at > now())`,
  used by every staff list. `require_active` guards every assignment point (CRM tickets and tasks, field jobs, servicing,
  meter jobs, disconnections, requests, surveys, sewer jobs, leads, collection cases, route readers and plumbers).
  `workload` lists a user's open work from one table of sources; `guard_disable` refuses (409, with the workload) to disable
  or delete a user who still has any; `transfer` hands it over (all to one person or per kind), keeps CRM ticket history,
  notifies the new officer, never gives a re-read back to the original reader, and is audited (WORK_TRANSFER). The
  "hand over and disable" endpoint checks self-disable and the last administrator before anything moves.
* **Best known position** (`accounts.search`, `account360.location`). Account position (0,0 means not captured), else the
  latest field reading with GPS, else the latest posted billing listing, else the latest uploaded coordinates. Lateral
  look-ups keep the lookup fast; the has/no-GPS filter computes the position once and filters on it (~1.4 s on 14k accounts);
  index `ix_cis_reading_geo_acc`.
* **Maps** (`cis/geo.tsx`). Probed the providers around Naivasha: Esri imagery is real to zoom 18 and answers deeper requests
  with a grey placeholder (HTTP 200, so no fallback fires); OSM stops at 19. Each layer now has its real `maxNativeZoom` and
  the map zooms to 21 by enlarging the last real tiles. For house-and-gate detail every map has Google Maps (satellite) and
  Street View links (URLs only; no Google tiles are loaded, which their terms would not allow).

## Not built yet

* Bulk re-assignment of the reading tickets raised before route plumbers were configured.
* Playwright screenshot run (no Playwright set-up in the repository yet).
* Reader productivity board (reads per hour, distance walked) and OCR of meter photos (roadmap: Meter reading, Extend).


# v4.13 — Baseline quick wins: default-deny, rate limit, foreign-key indexes, boundaries for every package

## The question

The v4.12 baseline health check (`docs/BASELINE_v4.12.md`) ranked 15 fixes. Which cheap ones remove real risk before the
Phase 0 work (posting engine, approvals service) starts moving code between modules?

## The decision

* **Default-deny access rule** (fix 4, `auth/core.py`, `auth/middleware.py`). A path that matches no rule in `ROUTES` used to
  fall to `dashboard`, which every signed-in user may view. It now classifies as `unmapped` and the middleware refuses it with
  403 for everyone, administrators included, and writes a DENIED audit row ("no access rule"). `test_v413` walks every route of
  the back office and the staff app and fails if any lacks an explicit rule. `/api/cis/staff` (the assign-dialog staff list) now
  has its own rule instead of relying on the `^/api/cis/` catch-all; its module is unchanged (`cis_accounts`).
* **Pay-tag rate limit** (fix 6, `cis/api_mkt.py`). `/api/public/pay-tag/{tag}` shares the site look-up budget: 30 per 10
  minutes per client address (`site-lookup:<ip>`), so application numbers cannot be walked for names, amounts and accounts.
  The CRM API route (`/api/integration/v1/applications/{tag}`) keeps its API key and no limit.
* **Every foreign key has an index** (fix 5, end of `schema.sql`). 21 indexes, including `upload_id` on sales, collections,
  billing_listing, adjustments, sewer_billing_method and monthly_loads, so deleting or re-loading an upload no longer scans up
  to 1.3 M rows. `CREATE INDEX IF NOT EXISTS` runs once at start-up (about 20 s on the live data, holding a write lock on each
  table while it builds); `test_v413` fails if a future foreign key has no index.
* **Boundaries for every package** (fix 7, `tests/test_boundaries_all.py`, `tests/boundaries_allow.json`). Each table has one
  owning package (seeded from the baseline scan: the package that writes it most; correct it by hand when wrong). Today's 101
  table crossings and 34 package-import edges are listed. The test fails on a new crossing, on a listed crossing that has
  gone (so the list only shrinks), and on a written table without an owner. `python tests/test_boundaries_all.py --write`
  regenerates the list after a deliberate change, to be reviewed in the diff. The stricter CRM test is unchanged.

## Query statistics (switched on 7 Dec 2026)

* **`pg_stat_statements`** (fix 3). `docker-compose.yml` starts PostgreSQL with
  `shared_preload_libraries=pg_stat_statements` (`track=top`, `max=5000`) and `schema.sql` creates the extension when the server
  preloads it (skipped quietly otherwise). Switched on in production on 7 Dec 2026 after a backup
  (`backups/billing_2026-12-07_1831_pre-pgss.dump`); about 20 s of database downtime. After one billing cycle, take the top 20:

  ```sql
  SELECT round(total_exec_time) ms_total, calls, round(mean_exec_time) ms_mean, rows, left(regexp_replace(query, '\s+', ' ', 'g'), 160) q
  FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20;
  ```

  `SELECT pg_stat_statements_reset();` starts a fresh window (for example after a fix).

## Not yet

* **Dropping the unused collections indexes** (fix 14) waits for one more full cycle of zero scans.

# v4.14 — The posting engine, stage 1: billing posts to the ledger

## The question

Roadmap Phase 0 is gated on "billing posts to the GL", and baseline fix 1 found no posting engine at all: billing, payments
and adjustments never reached a ledger, and `gl/` only held Business Central trial-balance uploads. What is the smallest engine
that follows the non-negotiables (one ledger, `posting_rules`, `post_event` idempotent on source / id / version, closed periods
locked, full audit) and can prove itself against Business Central?

## The decision

* **One engine, data-driven** (`gl/posting.py`). `post_event(source, source_id, version, event_type, period, lines)`:
  * the same (source, source_id, version) posts once; asking again returns the posting already made;
  * a higher version first posts a REVERSAL of the standing version (every line swapped) and marks it REVERSED, then posts the
    new one, so history is kept and nothing is overwritten; an older version is refused;
  * refuses closed periods, unknown or heading accounts and unbalanced events; a negative amount goes to the other side.
  * The database enforces the same at commit: a deferred constraint trigger checks each posting balances, and triggers refuse
    any UPDATE or DELETE of a posted line or posting, except marking an original REVERSED.
  * A transaction-level advisory lock on (source, source_id) serialises concurrent posts of the same event.
* **Tables (owned by `gl`)**: `gl_postings` (header: source, source_id, version, kind ORIGINAL / REVERSAL, status, fingerprint,
  total, reverses_id), `gl_posting_lines` (account, debit / credit, dimensions scheme, zone, department, fund, project, plus
  bill type and the rule used), `posting_rules`, `gl_periods` (a month with no row is open).
* **Rules are data** (`posting_rules`). They match on event type, bill type, customer category pattern and customer account; the
  lowest priority number wins; a final catch-all rule sends anything unmapped to suspense, so a month always posts and the
  suspense balance shows what is missing. Seeded from FY 2025/26: each bill type was matched to the Business Central income
  account whose monthly movement it equals (Keroche's three accounts by account number, kiosks and bulk by category). The seed
  (`posting.SEED_BILLING`, `seed_rules`) adds only missing rules whose accounts exist, so a fresh install (no Business Central
  chart yet) starts with the deposit and suspense rules and gains the rest after the first trial-balance upload; a rule finance
  has edited or switched off is never added again. (A first version seeded in `schema.sql` failed on an empty database because
  the accounts were missing; the release start-up check caught it.)
* **Billing is the first source** (`billing_posting.py`, in core, next to the `sales` table it reads). A month's bill lines (both
  uploaded and system-made) are summarised by bill type, category, scheme and zone, matched to rules and posted as one event
  (`billing`, `YYYY-MM`). The version is bumped only when the summarised lines' fingerprint changes, so re-posting an unchanged
  month does nothing and a re-loaded month replaces its posting by reversal. Bill types are read through `cis.billing.bill_types`
  (department dimension = the bill type's cost centre), keeping the boundary test clean (no new crossings).
* **Control accounts are provisional.** The chart loaded from Business Central holds only P&L accounts, so the receivable
  (`P-1200`), customer deposits (`P-2300`) and suspense (`P-9999`) are created as provisional accounts (`gl_accounts.provisional`).
  Finance points the rules at Business Central's balance-sheet numbers when they are added; past postings stay as posted.
* **Proof against Business Central** (`compare_bc`). Posted movement per account and month against `gl_net` for the same year.
  On the FY 2025/26 data, 14 of 23 income accounts tie to the shilling. The others are listed for finance:
  * water other customers vs kiosks (KES 341,882 between them, same total): BC's kiosk split is not the billing category;
  * Keroche water and sewer (KES 780 and 1,830) and Closure of Account (KES 4);
  * Surcharges (Mainline interference, KES 4.7 M) and Miscellaneous (KES 2.4 M) are debits in BC but credits in billing;
  * Tender application fee (KES 200,000) is not in BC's income for the year;
  * Meter Rent, Lab-testing and a few small bill types have no rule yet and sit in suspense (KES 16,300 since Jul 2025).
* **Screen**: Budget → Posting to the ledger (`/budget/posting`): billing months (state, version, suspense, post / re-post),
  posted vs Business Central, posting rules, journal (lines with dimensions, reverse with a reason), trial balance (split by a
  dimension) and periods (close / reopen). Rights: view = gl view, post = gl add, rules = gl edit, reverse and close = gl approve.

## Not built yet (next stages of fix 1)

* Receipts (Dr bank / M-Pesa clearing, Cr receivable) and adjustments as sources; then per-document posting of system
  invoices once the CIS issues them (today every bill line arrives by file).
* Business Central balance-sheet numbers for the control accounts, and the opening balances.
* Posting automatically after a billing upload or bill run (today finance presses Post; the screen shows months that changed).
* Dimension rules per account (required / optional / blocked) from the roadmap.

# v4.15 — Posting engine, stage 2: receipts and adjustments

## The decision

* **One module for every source** (`posting_sources.py`, replaces `billing_posting.py`). A source is a table query that
  summarises a month into groups (bill type, category, scheme, zone, account, channel); the rule match, line building,
  fingerprint / version logic, status and "post pending" are shared. Billing's lines and fingerprints are unchanged (checked
  on a copy of live: every posted month stayed up to date).
* **Receipts** (`collections`, source `receipts`, event `RECEIPT`): Dr M-Pesa paybill collections (`P-1110`) when the reference
  is a Safaricom transaction code, else Dr bank collections (`P-1120`); Cr the receivable. Zone comes from the account
  (`account_dim`) and scheme from `zone_map`; department from the bill type paid. Receipts touch only balance-sheet accounts,
  which Business Central's chart in the system does not hold yet, so they cannot be compared with it until those numbers are
  added; the check today is that every shilling received lands on cash and off the receivable (test_v415).
* **Adjustments** (`adjustments`, source `adjustments`, event `ADJUSTMENT`): Dr receivable, Cr Billing Adjustments (1001282),
  signed, so a credit note (negative) debits 1001282. Payment transfers stay in, as Business Central records them. FY 2025/26
  ties to Business Central every month (KES 688,101 net debit for the year).
* **Rules gain a channel** (`posting_rules.channel`: MPESA / BANK for receipts, CR / DR for adjustments). Seed rules for the two
  events are added by `seed_rules` like the billing ones.
* **Screen**: "Months to post" with a source picker (billing / receipts / adjustments); "Posted vs Business Central" compares
  billing or adjustments; rules show their kind and channel.

## Not built yet

* Business Central balance-sheet numbers for P-1110, P-1120, P-1200, P-2300, P-9999 and the opening balances (finance).
* Split of bank receipts by bank account (needs the bank on the receipt; the reconciliation module knows the statement).
* Automatic posting after uploads and bill runs.

# v4.16 — Posting engine, stage 3: post automatically after each upload

## The decision

* **An upload posts the months it loaded.** After a billing (`sales`), receipts (`collections`) or adjustments file loads,
  `pipeline.process_upload` calls `posting_sources.after_upload(ftype, months, upload_id)`, which runs `post_month` for each
  month the file covered. Unchanged months stay as they are; a re-loaded month that changed is posted as a new version that
  reverses the old one (the same engine rules as pressing Post). Postings are recorded as by `auto: upload #<id>`.
* **The upload message says what happened**: "ledger (receipts): posted Dec 2026", "… (version 2, previous reversed)",
  "N month(s) already up to date", "N month(s) before Jul 2025 not posted", "closed, not posted: …", "NOT posted: <reason>".
* **It never fails an upload.** The data has already loaded when posting runs; a missing rule or any error becomes a note on
  the upload, and the month shows as not posted / changed on the posting screen for finance to post by hand.
* **Settings** (`gl_settings`, key/value JSON, edited on Months to post by gl edit rights): `auto_post` (on by default) and
  `auto_post_from` (a start month; empty means the first month ever posted, so loading old history does not post years
  nobody has reviewed). Closed months are never touched.
* Only file uploads trigger posting. Receipts the system mirrors itself (M-Pesa callbacks, counter receipts) and other file
  types (listings, sewer method, workbooks) do not; they post when the month's file loads or when finance presses Post.

## Not built yet

* Posting after a system bill run (once the CIS issues bills itself rather than by file).
* Business Central balance-sheet numbers for the provisional accounts and the opening balances (finance).

# v4.17 — One approvals service, stage 1: the register, the two-person rule and levels (baseline fix 2)

## The question

Approvals were written about 15 different ways (baseline v4.12). Each flow checked "the approver is not the person who asked"
itself, levels lived in a cis setting, and nothing stopped a new approve route being added with no such check.

## The decision

* **A platform package `app/approvals`** (owns `approval_levels`, `approval_steps`, `approval_log`; imports only `db`):
  * `service.not_same(maker, by, what, kind, ref)` — the one two-person rule. A refused self-approval is logged when the
    caller names the approval (`kind`). `cis.common.not_same` now calls it.
  * `service.levels / all_levels / set_levels` — the number of approvers per approval (1–5), for gated approvals, customer
    requests and new connections alike. `cis.requests.settings()` and `approvals_needed()` read it.
  * `service.gated(kind, ref, by, fn, …)` — multi-level approval. `cis.levels.gated` is now a thin layer over it.
* **The register** (`approvals/registry.py`): every approval route in the system (30 approvals, 49 routes) with the right its
  route needs, who may not approve it, and, where no one asks first, why one person may. `tests/test_v417.py` walks the app's
  routes: an approve / reject / decide / verify / release / reverse route that is not in the register fails the build, and
  each entry's right must equal the access rule (`auth.core.ROUTES`). Portal one-time-code checks are listed as not approvals.
* **Bug fixed: the maker is checked at every level.** The requester's check sat inside the final action, so with 2 or more
  levels the person who asked could give level 1. `cis.levels.MAKERS` looks up who asked (billing run, invoice
  cancellation, refund, payment exception, termination, meter job, repair) and the service refuses them at every level.
* **Gaps closed:**
  * Tariffs could be drafted and approved by one person. A tariff now records `drafted_by` (whoever created it or last
    changed it) and `approved_by`, and the drafter cannot approve it.
  * Budget versions: the person who prepared the draft cannot approve it.
* **Retired level settings:**
  * `receipt_transfer` and `receipt_reversal` are no longer offered. These became integrity cases in v4.3.
  * `payment_plan` is no longer offered. Plans have followed the collections policy since v4.2.
  * No approval read these three settings any more.
* **Still one person alone, now visible:**
  * The screen flags exception closure, meter-serial correction, hold release, the CRM key and ledger reversal as
    "one person alone", each with its reason.
  * Exception closure and serial correction become two-person decisions by setting their approvers to 2. This is left to
    finance and ICT to decide, not changed silently.
* **Migration:**
  * Levels set in `cis_settings 'approvals'` and pending `gate:*` levels in `cis_approvals` are copied into the new tables
    once. Live had neither.
* **Screen:** Settings → Approvals (was "Approval levels") lists:
  * every approval by area, who may not approve it, the right needed and the number of approvers
  * the per-request levels
  * the approvals log (changes to approvers and refused self-approvals)
  * a count of approvals waiting for another approver

## Not built yet (next stages)

* Requests, new connections and adjustments still count their own levels in `cis_approvals`. Readings, integrity cases and
  collections have their own level-by-amount matrices. These move onto the service: one store of who approved what, and
  one amount-to-level rule set.
* One segregation-of-duties rule set: the role conflicts in `cis/assurance.py` and the transaction checks together.
* A single "waiting for me" inbox across all approvals, from the register.

# v4.18 — General ledger, module 1 of the Business Central replacement

## The question

Up to v4.17 the ledger only received automatic postings (billing, receipts, adjustments). Finance still needed Business
Central for everything else: manual journals, accruals, the chart of accounts, dimensions, period close, opening balances,
the year-end and the statements. Module 1 of the roadmap brings all of it into the ERP so the parallel run can start this
financial year, ahead of the July 2028 cut-over.

## The decision

* **One posting path.** Manual journals post through `gl.posting.post_event` like every source (source `journal`, id = the
  journal number, `manual=True`). The database's balance and immutability triggers apply unchanged. A posted journal is
  reversed, never edited.
* **Chart and dimensions (`gl/coa.py`).** New account columns: `blocked`, `direct_posting` (FALSE = control account),
  `origin` (BC/ERP), `replaced_by`, `note`. Seven dimensions (`gl_dimensions`): scheme, zone, department, fund, project and
  two spare ones (off by default), with value lists and per-account REQUIRED/BLOCKED rules (`gl_account_dims`).
  `coa.check_lines` is the one validator, called by the engine for every event that has lines. Control accounts refuse
  manual journals except opening balances and year-end. Class and kind lock once an account has postings.
  * Fingerprints skip the two new dimensions when empty, so months posted before v4.18 do not show as changed.
  * Replacing a provisional account (P-…) re-points the posting rules from now on; posted lines stay.
* **Journals (`gl/journals.py`).** DRAFT → SUBMITTED → POSTED, or REJECTED (with a reason) or CANCELLED. Approval goes through
  the approvals service (`gl_journal` in the register, levels configurable, the preparer or submitter refused at every level;
  editing resets earlier approvals). Accruals post a reversal on the 1st of the next month and are refused if that month
  is closed. Recurring templates make drafts, one per template per month (unique index). Attachments are stored by SHA-256
  under `DATA_DIR/gl_attachments` and can be removed only while the journal is a draft or sent back.
* **Opening balances and year-end.** The opening journal is prepared from Business Central's opening TB (`gl_opening`): balance
  sheet accounts open at their balance, income and expense go to retained earnings, any gap goes to the opening-difference
  account. The year-end journal closes income and expense by dimension into retained earnings. Both are ordinary journals
  and need a second person to post. Both accounts are settings (default P-3000, P-9998).
* **Period close (`ledger_close.py`, core).** A checklist decides whether a month can close. Blockers include submitted
  journals, earlier months still open and an unbalanced ledger. Forcing a close needs the approve right and a note; reopening
  always needs a note. The old `PUT /api/gl/posting/periods/{month}` now returns 409 so there is one way to close.
* **Reports (`gl/reports.py`, `gl/erp_ledger.py`).** Account ledger with running balance and a link for every line. Trial
  balance by any dimension. Drill from a posting line to the bills, receipts or adjustments behind it
  (`posting_sources.detail`). ERP vs Business Central for every account. `ifrs.compute(source='erp')` draws the PSASB
  statements from the ERP ledger with the same mapping; a replaced provisional account reports where its real account maps.
* **API.** All under `/api/gl/erp` (`gl_erp_api.py`, a core router, because it joins gl, posting sources and the close).
  Approve, reject, reverse and period close need `gl:approve`; chart changes need `gl:edit`.
* **Boundaries.** The new tables are owned by `gl`. `gl` may import `approvals`. Core reads ledger facts only through `gl.reports`.
* **Screen.** Finance → General ledger (`/finance/ledger`) has ten tabs: overview, journals, recurring, account ledger,
  trial balance, period close and year-end, chart and dimensions, vs Business Central, event catalogue, change log. The
  Finance group in the sidebar also holds posting, statements and the Business Central TB.
* **Tests.** `tests/test_v418.py` (25 tests). Each test uses its own far-future financial year, so tests never meet each
  other or live months.

## Not built yet

* Budget control on journals (commitment and available-budget check): module 6.
* Bank, payables, receivables, assets and tax posting events are in the catalogue as "planned" and arrive with their modules.
* Consolidation of more than one company and foreign-currency revaluation: not needed by the utility today.

# v4.19 — Approvals and workflow, stage 2 (roadmap module 2)

## The question

v4.17 put every approval in one register with one two-person rule. Still missing (roadmap, platform: "approval workflow
engine shared by all modules, delegation, segregation-of-duties checks"): chains defined as data by amount, delegation with
dates, segregation-of-duties checked when access is given, confirmation for high-value approvals, one inbox, and a security
dashboard.

## The decision

* **Chains as data (`approvals/chains.py`).** For each approval kind: the base number of approvers (v4.17), **amount bands**
  (`approval_bands`: from an amount up, at least N approvers; bands never lower the base), **roles per level**
  (`approval_chains.roles`: profiles that may give level 1, 2 …), an **SLA** in hours and a **step-up amount**.
  `chain(kind, amount)` is what everything reads. Changes are logged (`CHAIN`).
* **One check for a level (`service.authorise`).** Two-person rule (the maker, and a delegate of the maker), the level's
  roles (a delegate may give it for a delegator holding the role: recorded as `on_behalf_of`), and step-up. `gated()` calls it
  and now takes the amount; `cis.levels.AMOUNTS` gives the amount for billing, invoice cancellations, refunds, payment
  exceptions, terminations and repairs. Adjustments (levels by amount at raise), customer requests and new connections keep
  their own records but call `authorise` too. Every level given is recorded in `approval_steps` with amount and on-behalf.
* **Step-up.** Above the chain's amount the service answers 428 `STEP_UP`. The browser's API layer (`AskHost`) asks for the
  password, calls `POST /api/auth/step-up` (checked by auth, granted 5 minutes in `approval_stepups`) and resends. SMS one-time
  codes can replace the password when the SMS gateway is live.
* **Delegation (`approvals/delegation.py`).** Dates are Nairobi dates, both included, so it stops at midnight. The delegate
  gets the delegator's **approve** (and view) rights for the delegated approvals, never add / edit / delete, never admin or
  audit, and never what the delegator holds by delegation (no chains). The rights are merged into the session in
  `auth.core.session_user`, so the access rules and the screens see them. `rights_of()` gives the same to flows that check
  rights in code (`screening._has`, reading levels, `connections.user_rights`, `m2c._rights`). Approvals that need a non-approve
  right (access review, hold release, ledger reversal) or only ask cannot be delegated. SoD is checked when it is made.
* **Segregation of duties as data (`approvals/sod.py`, `sod_rules`).** The five v4.3 rules plus "prepares and approves
  ledger journals" and "audit trail and user administration", each JUSTIFY (allowed with a recorded justification) or BLOCK.
  `sod.gate()` is called when a profile is given to a user (as before), **when a profile's rights change** (new: conflicts
  that the change creates, for everyone holding it) and when a delegation is made. A 409 `SOD_JUSTIFY` makes the browser ask
  for the justification. `cis.assurance.sod_conflicts` now reads the rules.
* **One inbox (`approvals/inbox.py`).** Owning packages register a provider per register key (`cis/approval_feed.py`,
  `gl/journals.py`, `tariff_store.py`, `perf/budget.py`). The engine applies the same rules to every item (right, own or
  delegated; maker and the maker's delegate; levels given; roles at the next level; SLA overdue; step-up) and returns
  "waiting for me", "sent by me", counts by area and the approvals with nothing that waits (seven, declared and tested).
  A provider that fails is reported, never hides the rest.
* **Directory.** The approvals package reads users, profiles and the rights catalogue through functions the auth package
  registers (`approvals/directory.py`), so it never reads the user tables (boundaries). `auth` may now import `approvals`.
* **Security dashboard (`auth/security.py`, `GET /api/admin/security`).** Failed sign-ins (by user, by address, per day),
  lockouts, changes to users and profiles, SoD overrides, refused screens, approvals-log refusals and delegations, sessions,
  administrators, dormant and expiring accounts, profiles in conflict.
* **Screens.** Approvals (`/approvals`: waiting for me, sent by me, delegations) with a count in the menu; chain editor on
  Settings → Approvals; Admin → Security & SoD rules. The phone app approves ledger journals and shows what waits at the desk.
* **Tests.** `tests/test_v419.py` (15 tests). `test_v418._fy()` now picks a year nothing has posted to.

## Not built yet

* Readings, integrity cases and arrangements keep their own amount / risk matrices (configurable in their settings); the inbox
  and delegation honour them. Moving them onto the bands is left for when those modules are next changed.
* Single sign-on with Microsoft or Google: needs the organisation's tenant registration; planned with hosting.
* Reminders by SMS / e-mail for overdue approvals: with the messaging integrations (module 4).

# v4.20 — Documents and records management (roadmap module 3)

## The question

Files lived in two places (customer documents in `cis_documents` + `DATA_DIR/docs`, ledger support in `gl_attachments`), with no
versions, no search inside them, no retention and access rules written per screen. The roadmap asks for attachments on every
record, document types with retention, OCR, version history, access that follows the record's permissions, bulk scanning with
cover sheets, and a disposal list when retention ends (approved, never automatic).

## The decision

* **A platform package `app/dms`** owning ten tables (`dms_types`, `dms_documents`, `dms_versions`, `dms_links`, `dms_access_log`,
  `dms_holds`, `dms_disposals`, `dms_disposal_items`, `dms_cover_sheets`, `dms_scan_batches`).
* **Store (`dms/store.py`).** Content-addressed: one file per SHA-256 under `DATA_DIR/dms/ab/…`, written atomically, hash checked on
  every read (an altered file answers 409 and is reported by the integrity check). The type is read from the bytes (PDF, JPEG, PNG,
  TIFF, WebP, GIF, DOCX, XLSX, DOC, XLS, CSV, text); programs, scripts, HTML/SVG/XML and archives are refused. First-page thumbnails
  (PyMuPDF / Pillow). Text for search at once from PDF text layers, Word, Excel, CSV and text; scans and images are OCR'd by a
  background worker (Tesseract; marked NO_OCR when it is not installed). Optional ClamAV scan when `DMS_CLAMD` is set.
* **Documents (`dms/core.py`).** A document has a number (DOC-2026-000123), a type, versions (never overwritten), tags, a document
  date and links to any number of records (ATTACHED or RELATED), each with who and when; removal from a record is a soft unlink
  with a reason. Owning packages register their **record kinds** with the right that lets someone view the record (and an extra
  check where needed, e.g. restricted CRM tickets): ACCOUNT, APPLICATION, REQUEST, ADJUSTMENT, MONEY_CASE, CRM, ARCHIVE (cis),
  GL_JOURNAL, GL_RECURRING, GL_ACCOUNT (gl). Later modules add theirs (LPO, GRN, SUPPLIER_INVOICE, PAYMENT_VOUCHER …).
* **Access.** A user may open a document when they may view at least one of its records; records staff (`documents` right) see
  the library; confidential types also need edit/approve on the record's area (or documents:approve) and are never opened from
  the library alone; unfiled scans only by records staff. Every VIEW, DOWNLOAD, PREVIEW and REFUSED is logged with the record it
  went through. Downloads of confidential / watermarked PDF types carry "downloaded by … on …". Search applies the same rule
  (records staff see all; others only documents attached to records they can view). Routes `/api/dms/(search|documents|records|
  types|kinds)` are checked in code (`dms_record` in SELF_CHECKED); the rest need the new `documents` right.
* **Search.** A weighted tsvector (title, number and references A; type, tags, file names B; text C) with `english` and `simple`
  configurations, plus reference matching that ignores spaces, dashes and slashes ("LPO 1234" = "LPO-1234" = "lpo1234"), facets by
  type, record kind and year, and `ts_headline` snippets.
* **Retention (`dms/retention.py`).** Per type: years from CREATED, FY_END (30 June), RECORD_CLOSED (set by `close_record`, called
  when an account closes) or PERMANENT. 38 types seeded with Kenyan defaults (financial records 7 years after the FY; personal data
  2 years after the account closes; governance papers permanent). Changing a type's rule recomputes its documents' dates.
  **Legal holds** on a document, a record or a type block unlinking and disposal; lifting needs another person. **Disposal**: a list
  of due documents is proposed (documents:delete), approved through the approvals service (`doc_disposal`, 2 approvers by default,
  maker refused); at the last approval each document is re-checked (a hold placed meanwhile wins), every version's file is deleted
  unless the same bytes are kept for another document, the register keeps number, type, title, dates and fingerprints, and a
  destruction certificate PDF is stored. The data-protection purge of a previous owner (cis.archive) destroys through `destroy_now`.
* **Scanning (`dms/scan.py`).** Cover sheets (A4, QR `DMS1:<code>` + the code in large letters, record and type). A scanned pile
  (one PDF) is split at every sheet, found by decoding the QR code from the rendered page (zxing-cpp) or, for digital sheets, the
  text; each part becomes a document of the sheet's type on its record; pages before the first sheet or after an unknown one go
  to the "To file" tray.
* **Earlier attachments.** `cis/docs.py` keeps its functions and listing table (now with `dms_id`) and stores through the library;
  customer uploads stay limited to PDF/JPEG/PNG. Ledger attachments (`gl_attachments.dms_id`) likewise; a posted journal locks its
  documents. Existing files are moved into the store once, in the background at start-up (their original dates kept).
* **Screens.** Admin → Document library (search, to file, scan & cover sheets, retention & disposal, legal holds, document types,
  integrity); a reusable documents panel (`components/Documents.tsx`) with drag and drop, thumbnails and a viewer (preview, versions,
  records, holds, who opened it), used on the ledger journal and the customer account.
* **Deployment.** `pymupdf`, `zxing-cpp`, `pytesseract` added to requirements; the Docker image installs `tesseract-ocr`. New
  built-in profile "Records officer".
* **Tests.** `tests/test_v420.py` (14 tests), including the roadmap's three acceptance tests and the LPO / GRN / invoice search.

## Not built yet

* Record kinds for suppliers, LPOs, GRNs, supplier invoices and payment vouchers arrive with their modules (5, 7, 11).
* Email-in (documents sent to a mailbox filed by reference) and e-signatures: with the integration hub (module 4) and later.

# v4.21 — Integration hub and KRA eTIMS (roadmap module 4)

## The question

Outside systems were reached from wherever they were needed (Africa's Talking from cis.messaging, Daraja from cis.revenue, M-Pesa
callbacks in cis.api_ops), with secrets only in .env and no common way to survive an outage, de-duplicate a callback or see
health. KRA eTIMS — every invoice signed, from the go-live — did not exist. The roadmap: "outages delay work but never lose it",
and "never send an unsigned invoice".

## The decision

* **A platform package `app/hub`** (tables `hub_connectors`, `hub_secrets`, `hub_outbox`, `hub_inbound`, `hub_calls`,
  `hub_breakers`, `hub_alerts`, `hub_jobs`, `hub_log`).
  * **Connectors** are registered in code (job, direction, secret names, settings, a send function, a test) and configured as data
    (mode OFF / SIMULATOR / SANDBOX / LIVE, priority, settings). Connectors with the same job are fallbacks for each other.
  * **Vault**: secrets encrypted with AES-256-GCM (the name as associated data) under `HUB_MASTER_KEY` from the environment; the
    environment stays a fallback; values are never returned, only "set / where / hint / who".
  * **Redaction**: every known secret value and credential-shaped text is masked in call logs, errors, stored callbacks and — through
    a filter on the root logger — every Python log line.
  * **Calls and breakers**: every provider call is timed and logged; three failures open a breaker (1, 2, 4 … 15 minutes), a half-open
    probe closes it; alerts are raised and resolved automatically. `Rejected` (the work is refused) never counts against a provider.
  * **Outbox**: idempotent on a key, processed oldest first per job; an outage (`Unavailable`) stops the job without spending
    attempts, a failure retries with back-off and stops the job for the round (order kept), a refusal dead-letters. Retry and cancel
    are authorised actions.
  * **Inbound**: every callback is stored (redacted) before processing; the same external reference again is stored as DUPLICATE and
    answered with the first result; IP allow-lists (CIDR) and HMAC signatures are checked and refusals kept; replay re-runs a stored
    message. Partners post to `/api/public/hub/{connector}` (X-Signature, X-Event-Id).
  * **Jobs**: registered with an interval and run by the hub worker; results kept.
* **SMS** (`hub/sms.py`): Africa's Talking, any HTTP JSON gateway as the second provider, and a simulator. `cis.messaging.send_queued`
  sends through `hub.sms.send` and stops (in order, no attempt spent) when no provider is up. An installation configured in .env
  before v4.21 has its connectors switched on once at start-up (`hub/bootstrap.py`).
* **M-Pesa** (`hub/mpesa.py`): the C2B and STK callbacks go through `hub.receive` (TransID / CheckoutRequestID), then the Payments
  Hub as before; Safaricom's addresses can be enforced; Daraja secrets come from the vault.
* **A package `app/etims`** (tables `etims_items`, `etims_codes`, `etims_docs`, `etims_purchases`, `etims_recons`, `etims_cert_runs`,
  `etims_tax_rates`, `etims_cursors`, `kra_checks`):
  * **Client** (`etims/client.py`): KRA's OSCU/VSCU calls with the tin / bhfId / cmcKey headers and result codes (8xx/9xx refusals),
    and a simulator that answers in KRA's shapes (never a real signature).
  * **Item map**: each bill type → KRA item code, class and tax type (A–E), or EXCLUDED (a deposit is not a supply); proposed by one
    person, approved by another (approval `etims_item`); approval registers the item with KRA.
  * **Sources**: selling modules register feeds; `cis/etims_feed.py` gives invoices (VSCU for bill runs, OSCU for counter invoices),
    credit / debit notes (a credit note against the line's invoice or the account's latest), and cancellations (a credit note for
    the whole invoice). Read from a cursor, only from the go-live date; nothing earlier is ever sent.
  * **Documents** are QUEUED, HELD (item not approved, original not signed), EXCLUDED or SIGNED / FAILED; signing goes through the
    hub outbox (VSCU preferred for bill runs, OSCU for counter invoices, each the other's fallback); our KRA invoice number is given
    once and kept on retries; tax is computed from dated rates; a credit note carries `orgInvcNo`; when an original is signed its
    held credit notes are released.
  * **Never unsigned**: `billing.dispatch` holds bills not yet signed (setting on by default); the bill PDF prints the control unit,
    KRA invoice number, internal data, signature and a QR to KRA's verification page; a job alerts on anything unsigned after an hour.
  * **Purchases** signed to us are fetched daily for payables (module 7) to check supplier invoices against.
  * **iTax reconciliation**: an uploaded eTIMS sales schedule (CSV / Excel) against our signed documents — matched, missing either
    side, amounts that differ.
  * **GavaConnect** (`etims/gava.py`): PIN and TCC checks (OAuth client credentials; simulator), each kept in `kra_checks`.
  * **Certification**: KRA's test steps (initialisation, code lists, item, sale, credit note, purchases, notices) against the switched-on
    connector, with the evidence filed in the document library.
* **Access**: new rights `integrations` (the hub; approve = secrets, replay, retries) and `tax` (eTIMS; approve = the item map); a new
  built-in profile "Tax adviser".
* **Screens**: Admin → Integrations (connectors, outgoing queue, callbacks with replay, changes) and Finance → KRA eTIMS (signing,
  item map, iTax reconciliation, purchases at KRA, PIN & TCC checks, certification).
* **Tests**: `tests/test_v421.py` (15 tests) — the roadmap's acceptance tests (three identical M-Pesa callbacks post once; 500 messages
  through an outage drain in order; secrets never in logs), provider fallback and breakers, signed partner callbacks and replay, the
  item map's two people, credit notes and their originals, eTIMS outage and OSCU fallback, the one-hour alert, signing rate, the
  customer-system feed, the bill's KRA block, iTax reconciliation, KRA checks and the certification script.

## Before go-live with KRA

* Register on eTIMS, request a VSCU (and OSCU) for the head-office branch, set our PIN, branch and device serial on the connectors,
  initialise in the sandbox, run the certification script there and submit the evidence with the bio-data form.
* The tax adviser reviews and approves every item in the item map (water and sewerage proposed as exempt, A).
* Set the go-live date; from then every bill is signed before it is sent.

## Not built yet

* Bank connectors (statement and payment APIs) arrive with cash and bank (module 5); meter head-ends with operations (module 13).
* eTIMS stock movements (saveStockItems / saveStockMaster) with inventory (module 11); purchase acceptance (insertTrnsPurchase)
  with payables (module 7).

# v4.22 — Cash and bank (roadmap module 5)

## The question

Money was reconciled only from the revenue side (cis.recon: our receipts against a bank or M-Pesa statement). There was no cash
book for the treasury — payments, charges, interest, transfers, petty cash and imprests — no reconciliation of the bank account as a
whole, and no view of the cash ahead. The roadmap: "the same statement imported twice creates no duplicates; a matched receipt cannot
be matched again; the reconciliation shows zero difference or lists every item".

## The decision

* **A package `app/cash`** (tables `cash_accounts`, `cash_statements`, `cash_lines`, `cash_book`, `cash_matches`, `cash_recons`,
  `cash_counts`, `cash_transfers`, `cash_petty_vouchers`, `cash_imprests`, `cash_forecast_items`, `cash_settings`).
  * **Accounts**: kind (bank, M-Pesa paybill / till / B2C, petty cash), each with its own asset ledger account; at most one account
    takes each channel's customer receipts. Two balances always: the cash book and the statement (with the bank's own running balance
    beside it, so a gap shows a missing statement). The cash book is checked against the ledger by movement since the account started.
  * **Statements** (`statements.py`): one reader for MT940 / MT942, camt.053 / .052 (namespaces dropped, read with defusedxml) and the
    tabular reader moved here from `cis.recon` (which now imports it). A file's SHA-256 is refused the second time; each line has a
    fingerprint (account, date, amount, reference, narrative, occurrence) unique per account, so overlapping statements add only new
    lines. Continuity: the opening against the lines held, the running balance, opening + lines = closing. The file is filed in the
    document library.
  * **Cash book** (`book.py`): customer receipts are mirrored from the customer system through a registered source (never posted twice;
    a receipt reversed there leaves the cash book); everything else is posted through the posting engine (source `cash`, one event per
    entry). Suspense cleared to a customer makes a receipt there and a contra entry here (CONTRA match), so the bank's money counts once.
  * **Matching** (`matching.py`): a 0–100 score (reference 55, exact amount 25, date 15 / 10 / 5, name 5); automatic only at the
    auto-accept score with an exact amount and no other candidate within 10 points; one line to many entries or many lines to one
    entry for exactly the same total; a partial unique index on live pairs plus row locks so nothing is matched twice. Exceptions offer
    candidates, a day's group of receipts, and actions (charge, interest, customer, suspense, other account, not a movement).
  * **Reconciliations** (`recon.py`): an item is open at a date when it is dated on or before it and is not matched by something dated
    on or before it; statement + book items − statement items = book, the difference zero or explained in a note. Sign-off (approval
    `cash_recon`) refuses a stale reconciliation, files a PDF (`BANK_RECON`) and locks every match up to its date. Petty cash is
    reconciled against a witnessed count.
  * **Transfers, petty cash, imprests** (approvals `cash_transfer`, `petty_cash`, `imprest`, `imprest_surrender`): maker never approves;
    the custodian never approves a voucher from their box; the holder never approves, pays out or accepts their own imprest; receipts
    attached first (`EXPENSE_RECEIPT`, record kinds `CASH_PETTY`, `CASH_IMPREST`); no second imprest while one is outstanding.
  * **Forecast** (`forecast.py`): weeks from Monday; sources registered by other modules (the customer system's collections, shaped
    halfway by the week of the month), known items (once, weekly, monthly), approved imprests not yet paid; collections scenario.
  * **Banks** (`banks.py`): hub connectors (Equity Jenga, KCB Buni, Co-op Connect, NCBA — address, paths and field names are settings
    from the bank's documentation — and a simulator); jobs `cash_bank_pull` (6 h), `cash_receipts_sync` (1 h), `cash_imprests_overdue`.
* **Ledger**: provisional accounts P-1130 petty cash, P-1250 staff imprests (control), P-2390 bank suspense (control), P-6910 bank
  charges, P-4910 interest income; `gl.posting.account_balance`.
* **Access**: rights `cash` (add = statements, matching, vouchers; edit = accounts and rules; approve = sign-offs, transfers, vouchers,
  imprests, reversing an entry) and `imprest` (my imprests, given to every working profile); new built-in profile "Treasury / cash
  office". `/api/cash/my/` is open in the employee mobile app.
* **Screens**: Finance → Cash & bank (accounts, an account's matching workbench / exceptions / lines / cash book / statements,
  reconciliations, transfers, petty cash, imprests, suspense, 13-week forecast, set-up) and Finance → My imprests.
* **Tests**: `tests/test_v422.py` (16 tests) — the three acceptance tests, the three statement formats, automatic matching's clear-best
  rule, group deposits, exceptions and suspense clearing, customer receipts end to end, stale and unexplained reconciliations,
  transfers, petty cash, imprests, bank API pulls, the forecast and access.

## Before go-live

* Set up each account with its opening date, the cash book balance and the bank's balance that day; enter the items outstanding at
  go-live (unpresented cheques, deposits in transit) as cash book entries dated before the first statement.
* Point the M-Pesa paybill and the main collections account at P-1110 / P-1120 (where customer receipts are posted) or move those
  postings with the posting rules first.
* Ask each bank for its statement API documentation and credentials; until then import MT940 / camt.053 files.

## Not built yet

* Payment files to the bank (pain.001 / bank CSV) and supplier payments arrive with payables (module 7), which will also register its
  due payments as a forecast source.

# v4.23 — Budget control (roadmap module 6)

## The question

The budget existed (versions, revisions, monthly phasing, monitoring) but nothing stopped spending beyond it, and nothing reserved
budget before money was spent. The roadmap: "nobody can spend money that is not in the approved budget"; "two requisitions racing for
the last KES 50,000 cannot both pass; a cancelled PO releases its commitment; revised budgets keep the original for comparison".

## The decision

* **A package `app/budgetctl`** (tables `bc_settings`, `bc_commitments`, `bc_events`, `bc_overrides`, `bc_requisitions`).
  * **Votes**: a budget line of the version in force (`perf.budget.current`) of type EXPENSE or CAPEX. Budget: the year (ANNUAL) or
    the phased months to the one spent in (YTD). Actual per month: the budget monitoring's own figure (trial balance, typed) where it
    holds one, else the posting engine's through the accounts mapped to the line (`gl.posting.budget_line_actuals`). Available =
    budget − actual − open commitments.
  * **Commitments**: `reserve` (all votes or none), `release`, `transfer` (an order takes over its requisition; only an increase is
    checked), `consume`. Every evaluation and write happens under `pg_advisory_xact_lock` per vote (sorted, so no deadlocks), in one
    transaction: the second of two racing documents sees the first. A commitment names the posting that will spend it
    (`consume_source` / `consume_ref`) so that posting is not counted against it twice.
  * **The posting guard**: `gl.posting.GUARDS` — checks run inside `post_event` after its lock and before its lines are written.
    Budget control registers one: watched sources (journal, cash, cash_imprest, payables, procurement) are evaluated; blocking sources
    (journals, petty cash vouchers, other payments, payables) are refused over 100 % when posting control is ENFORCE (default WARN, so
    nothing stops until finance switches it on); notes come back on the posting result; every warning and stop is logged.
  * **Overrides** (approval `budget_override`): one document, one vote, up to an amount, used once; the requester never approves.
  * **Requisitions** (approval `requisition`, record kind `REQUISITION`): draft → submitted (refused over budget without an approved
    override) → approved (reserves, stage PRE) → ordered / closed by procurement (module 11); cancelling an approved one releases.
  * **Statement** (`statement.py`): the IPSAS 24 / PSASB columns (a) original, (b) adjustments, (c) final, (d) actual, (e) c − d,
    (f) d / c, receipts, payments and capital, group totals and surplus; for the year or to a month; Excel export.
* **Access**: right `requisitions` (add = raise; approve = approve and cancel approved ones; given to every working profile as view
  and add) and `budget` (control screens; approve = overrides; edit = the rules). New built-in profile "Head of department".
  `/api/budget/requisitions` is open in the employee mobile app.
* **Screens**: Budget → Budget control (votes, commitments, overrides, budget vs actual, activity, rules) and Budget → Requisitions
  (live remaining budget per line while typing).
* **Tests**: `tests/test_v423.py` (7 tests) — the three acceptance tests (two threads racing for the last 50,000; release on a
  cancelled order and requisition; a revision keeping the original, in the statement and the Excel), warnings, stops and a single-use
  override, the journal guard (warn, stop, a commitment not counted twice, billing never stopped), petty cash through the guard, and
  access for staff and heads of department.

## Before switching posting control on

* Map every expense account to its budget line (General ledger → Chart of accounts; unmapped accounts are listed with a warning).
* Approve the year's budget; then set postings to "stop" in Budget control → Rules.

## Not built yet

* Purchase orders and contracts (procurement, module 11) will call `transfer` / `reserve`; supplier invoices (payables, module 7) will
  post with `consume_source` set and call `consume`.

# v4.24 — Payables (roadmap module 7)

## The question

Suppliers were paid from Business Central with no link to eTIMS, withholding computed by hand, and no control on who changes a
supplier's bank account. The roadmap: "an invoice without a valid eTIMS number cannot be paid; withholding VAT is correct at the
gazetted rate; a voucher approved by its preparer is rejected", and the demo: "Friday's payment run: 40 suppliers, one approval,
one bank file, 40 remittance emails".

## The decision

* **A package `app/payables`** (tables `ap_settings`, `ap_suppliers`, `ap_wht_rates`, `ap_orders`, `ap_grns`, `ap_invoices`,
  `ap_vouchers`, `ap_runs`, `ap_wht_certs`).
  * **Suppliers**: PIN format and uniqueness; payment details proposed into `pending_bank` and applied only by a second person
    (approval `supplier_bank`); `payable()` says why a supplier cannot be paid; PIN and TCC checks through `etims.gava`.
  * **Orders and deliveries** (`orders.py`, approval `purchase_order`): an order from a requisition calls `budgetctl.transfer`, a
    typed one `budgetctl.reserve`, both naming `("payables", po_no)` as the spender. A GRN posts `payables / {po_no}/{grn_no}`
    (Dr each line's account at cost — price plus VAT when input VAT is not recoverable — Cr P-2120 goods received not invoiced) and
    calls `budgetctl.consume`; the budget guard counts only what the posting does not spend of its own commitment (commitments
    match their spender by id or by prefix before "/"). A reversed GRN (approval `grn_reverse`) gives the commitment back.
  * **Invoices** (`invoices.py`, approval `ap_invoice`): unique per supplier and reference; one eTIMS number per invoice
    (unique index); the three-way match per order line; the eTIMS check against `etims_purchases` (`etims.core.purchase`,
    `claim_purchase`); taxes from `ap_wht_rates` (dated, with monthly thresholds) and the gazetted WHVAT rate setting; approval
    refused while `blocker()` names a reason; posting Dr GRNI at the accrued cost plus any price difference to the line's account
    (or Dr the expense lines), Cr P-2110 trade payables, under the budget guard.
  * **Vouchers and runs** (`payments.py`, approvals `payment_voucher`, `payment_run`): a voucher holds invoice amounts (never more
    than is left after other live vouchers) with their share of withholding; a run checks every supplier at KRA (reusing checks
    younger than `check_days`), refuses approval while any fails, then writes the bank file (PesaLink CSV, pain.001.001.03, bank
    CSV) into the document library (ISO 20022 XML is now accepted there and served as plain text), posts bank and cheque payments
    (Dr P-2110, Cr the cash account's ledger account, Cr P-2210 / P-2220) with a cash book PAYMENT entry, and sends M-Pesa vouchers
    through the hub's `payouts` job, posting on the result callback (`/api/public/hub/mpesa_payout_result`).
  * **After payment**: withholding certificates (internal advice, PDF, filed; the iTax certificate number is recorded later) and a
    remittance advice queued on the hub's new `email` job with the certificates attached (attachments travel as document ids).
  * **Reports**: supplier statement, ageing by due date, due list (also a 13-week forecast source), withholding returns with the CSV.
* **Hub**: `hub/email.py` (SMTP and a simulator) and `hub/payouts.py` (Daraja B2C v3 / B2B and a simulator); the generic callback
  takes Daraja's ConversationID as the event id.
* **Ledger**: provisional P-2110 trade payables and P-2120 GRNI (control), P-2210 WHT payable, P-2220 WHVAT payable, P-1410 input VAT.
* **Access**: right `payables`; new built-in profile "Accounts payable"; Finance manager approves.
* **Screens**: Finance → Payables (overview, suppliers, orders & deliveries, invoices, vouchers, payment runs, withholding, ageing, rules).
* **Tests**: `tests/test_v424.py` (10 tests) — the three acceptance tests, payment details under two people, the three-way match and
  the GRNI accrual, an order spending its requisition's budget, Friday's run end to end (KRA checks, a supplier KRA refuses, one
  approval, one bank file, M-Pesa, certificates, three remittance emails with attachments, cash book entries), pain.001, a failed
  M-Pesa payout, statement, ageing and access.

## Before go-live

* Register the suppliers with their PINs and TCC numbers; have the payment details approved; attach the bank letters.
* Agree the bank file format with the bank (PesaLink bulk or host-to-host pain.001) and the M-Pesa B2C / B2B shortcode with Safaricom.
* Confirm the appointment as a withholding VAT agent and the current gazetted rate; set SMTP for remittance emails.

## Not built yet

* Tenders, quotations and contracts (procurement, module 11) build on these orders; stores and inventory receipts (module 11).
* Bank confirmation files (pain.002) and automatic rejection handling arrive when a bank's host-to-host channel is connected.


# v4.25 — Receivables (roadmap module 8)

## The question

Everything owed to the utility that is not a water bill — the county's bulk water and exhauster bills, damage claims against
contractors, insurance claims, salary advances and staff loans — lived in spreadsheets and Business Central, aged by hand, with
staff recoveries agreed by memo. The roadmap: "a staff advance is recovered across the agreed months and stops at zero; county
invoices age correctly across financial years", and the demo: "the finance manager sees what the county owes, by invoice and
age, in one click".

## The decision

* **A package `app/receivables`** (tables `ar_settings`, `ar_debtors`, `ar_items`, `ar_invoices`, `ar_receipts`, `ar_allocations`,
  `ar_advances`, `ar_recoveries`, `ar_interest_runs`).
  * **Debtors** (`debtors.py`): kinds COUNTY, GOVERNMENT, INSTITUTION, CONTRACTOR, INSURER, STAFF, OTHER; a staff debtor is tied
    to one username (unique) and created on first need; an interest rate needs the contract clause that allows it. Staff debts
    post to P-1230, everything else to P-1220 (both control accounts).
  * **Invoices** (`invoices.py`, approval `ar_invoice`): kinds INVOICE (SI-), CREDIT_NOTE (SC-, against one invoice, never more
    than is outstanding on it) and INTEREST (INT-, raised by the system). Lines take their income account and VAT rate from
    `ar_items`; approval posts `receivables / {inv_no}` (Dr control, Cr income, Cr P-2230 output VAT). Signed through the eTIMS
    sources AR_INVOICE and AR_NOTE (items `AR:<code>` in the item map; a credit note carries its original's eTIMS number).
  * **Receipts** (`receipts.py`): Dr the cash account's ledger account, Cr control; a cash book RECEIPT entry; allocation oldest
    first into `ar_allocations` (each row a receipt *or* a credit, with `alloc_date`); unallocated money stays on account and is
    used later. Reversal (approval `ar_receipt_reverse`, never by the person who receipted it) posts the reversal, writes a negative
    cash book entry `{no}/R` and deletes the allocations.
  * **Ageing** (`reports.py`): `open_items(as_at)` takes invoices dated on or before the day less allocations dated on or before
    it, so any past date is exact. Buckets by days past due (current, 1–30, 31–60, 61–90, 91–180, 181–365, over a year) and by
    financial year (July–June) of the invoice; staff debts and money on account beside them. `position()` is the one-click view:
    every open item with its age and year, staff debts, a running statement; `statement_pdf()` for sending.
  * **Staff advances and loans** (`advances.py`, approval `staff_advance`, never by the borrower): `schedule()` splits the
    principal equally over the months (the last takes the rounding) with interest on the reducing balance for loans, at most
    `max_months`. Approval pays out from a chosen cash account (Dr P-1230, Cr bank, cash book PAYMENT). `deductions(month)` is what
    payroll asks for: the instalments due up to that month not yet recovered (so a missed month catches up), capped at the balance
    and at `max_deduction_pct`; `payroll(month)` records them once per debt and month (unique index) by Dr P-2240 net salaries
    payable, Cr P-1230 and loan interest to P-4930. A debt at zero is CLEARED and never deducted again. `cash.imprest.close_as_debt`
    turns an unsurrendered imprest into a staff debt (`from_imprest`).
  * **Interest** (`interest.py`): for debtors with a rate and a clause only, simple interest per day overdue after the grace days,
    on what was outstanding each day of a month that has ended, never on interest invoices; one INTEREST invoice per debtor and
    month (`ar_interest_runs`), posted to P-4920; the hub job `ar_interest` runs it early each month.
* **Ledger**: provisional P-1220 sundry debtors and P-1230 staff debtors (control), P-2230 output VAT, P-2240 net salaries payable,
  P-4920 interest on overdue debts, P-4930 loan interest, P-4940 sundry income.
* **Access**: right `receivables`; `/api/receivables/my` falls under imprest so every member of staff can ask for an advance; new
  built-in profile "Accounts receivable"; Finance manager views and approves.
* **Screens**: Finance → Receivables (overview by age or by financial year with the county's one click, debtors with the position
  view, invoices and credit notes, receipts, staff debts with payroll deductions, interest, what we invoice); My advances.
* **Tests**: `tests/test_v425.py` (8 tests) — both acceptance tests (an advance recovered over its months that stops at zero; county
  invoices aged across three financial years at several dates), catch-up, loan interest and no overpayment, imprest to debt,
  invoices and credit notes under two people with eTIMS, receipts oldest first and reversed by another person, interest only where
  allowed and once a month, access.


# v4.26 — Fixed assets (roadmap module 9)

## The question

The asset register lived in a spreadsheet beside Business Central: depreciation was a year-end journal, nobody could say which
pump a line of the register was, and the auditors could not trace an asset from the floor to the books. The roadmap: "depreciation
for a mid-month acquisition follows the policy; disposal clears cost and accumulated depreciation; the register total equals the
GL", and the demo: "scan a pump's QR code in the field and see its cost, age and book value".

## The decision

* **A package `app/fixedassets`** (tables `fa_settings`, `fa_classes`, `fa_locations`, `fa_assets`, `fa_events`, `fa_dep_runs`,
  `fa_capitalised`, `fa_requests`, `fa_maintenance`, `fa_gis_features`, `fa_counts`, `fa_count_lines`).
  * **Values are events.** An asset holds no balance: `fa_events` (OPENING, ACQUIRE, DEPRECIATE, REVALUE, IMPAIR, IMPAIR_REVERSE,
    DISPOSE, TRANSFER) carry the change in cost, accumulated depreciation, impairment and reserve, the fraction of life used, and the
    ledger posting that made it. `register.values(ids, as_at)` sums them at any date; the register, the movement note and the
    tie-out all read it.
  * **Classes** hold the policy: method SL / RB / NONE, life in months, rate, residual %, threshold, the first-month convention
    (DAILY, FULL_MONTH, NEXT_MONTH, HALF_MONTH) and the cost, accumulated-depreciation and expense accounts. A class in use keeps
    its accounts. An asset takes its policy from its class when created (residual = cost × residual %); a change of estimate
    later needs a reason and is spread prospectively.
  * **Depreciation** (`depreciation.py`, approval `fa_dep_run`). Straight line: (carrying − residual) ÷ months of life left, for
    the fraction of the month in use — equal instalments that end exactly at the residual, and after a revaluation or impairment
    the rest spread over what is left. Reducing balance: carrying × rate ÷ 12. `schedule()` walks month by month from the first
    month not yet charged, so a late capitalisation is caught up. Runs go one month after another; a run is prepared, then
    recomputed at approval and refused if the register changed; the posting is Dr expense by (department, scheme, zone, project,
    fund), Cr accumulated depreciation by class. Only the latest run reverses.
  * **Capitalisation** (`capitalise.py`). `gl.posting.debit_lines()` lists standing debits other sources put on class cost
    accounts; one or more lines become one asset, N identical assets (equal split, rounding on the last) or the components of a
    group (the parent `is_group` holds no value). A line on the class's own account needs no posting; otherwise Dr class cost,
    Cr where it was. `fa_capitalised` makes a line capitalisable once. Work in progress (P-1590) is read by project with
    `gl.posting.account_balances(..., by_dim="project")` and capitalised the same way, crediting it with the project dimension.
    **Take-on** reads a spreadsheet (check, then commit): Dr cost, Cr accumulated depreciation, Cr P-3590, with the months used.
  * **Changes** (`changes.py`, approvals `fa_revaluation`, `fa_impairment`, `fa_disposal`): a request with its preview, one open
    per asset, approved by someone else. Revaluation eliminates accumulated depreciation against cost; increases reverse earlier
    losses to surplus/deficit first, then go to the reserve; decreases use the asset's reserve first. Impairment uses the reserve
    first. Disposal charges depreciation not yet run plus the disposal month by the convention, clears cost and accumulated
    depreciation, banks the proceeds (cash book OTHER_IN), posts the gain (P-4950) or loss (P-6530) and moves the reserve to
    accumulated surplus. Revaluation and impairment need depreciation posted to the month before; a disposal cannot be dated before
    depreciation already charged.
  * **Tags and counts** (`counts.py`): labels are A4 sheets of 3 × 8 QR codes holding `{staff app}/?asset=FA-000123`; `scan(tag)`
    is the card the phone shows. A count lists the assets in its scope; a scan needs GPS and a photo (kept in the document library
    as FA_PHOTO on the asset's record), measures the distance from the recorded position (flagged past `gps_tolerance_m`), and the
    first fix better than `gps_fix_accuracy_m` becomes the asset's position. Closing marks what was not found MISSING.
  * **GIS and maintenance** (`register.py`): GeoJSON layers are imported into `fa_gis_features` (id attribute named at import;
    representative point and line length computed); an asset links to one feature (unique among live assets) and takes its
    position; `gis_status()` compares the two registers. `record_maintenance()` is the service the operations module will call
    (idempotent per asset, source and work order).
  * **Reports** (`reports.py`): summary by category, the PPE movement note between two dates, `tie_out()` per account (register,
    waiting to be capitalised, ledger, difference) and the register workbook.
* **Ledger**: provisional P-1510 … P-1560 cost by category, P-1590 work in progress, P-1610 … P-1660 accumulated depreciation and
  impairment (control accounts), P-3510 revaluation reserve (control), P-3520 accumulated surplus, P-3590 take-on, P-4950 gain,
  P-6510 depreciation, P-6520 impairment and revaluation losses, P-6530 loss on disposal. New services in `gl.posting`:
  `account_balances()` and `debit_lines()`.
* **Access**: right `fixed_assets`; new built-in profile "Fixed assets officer"; Finance manager approves; staff app feature
  "Assets" (scan, verify) on `/api/fixed-assets/scan/`, `/counts`, `/assets/`.
* **Screens**: Finance → Fixed assets (overview, register with the asset card, capitalise, depreciation, revalue · impair ·
  dispose, verification, map & GIS, reports, classes & policies); staff app → Assets.
* **Tests**: `tests/test_v426.py` (8 tests) — the three acceptance tests, the run under two people with catch-up and reversal,
  capitalisation from goods received and a project into components (never twice), revaluation and impairment against the reserve,
  take-on, scan, counts and GIS, access. The tests reverse the runs they post, so the shared database's months stay as found.


# v4.27 — Tax (roadmap module 10)

## The question

eTIMS signing (v4.21) and withholding at payment (v4.24) existed, but the returns were still built by hand in spreadsheets from
Business Central exports, nobody could show that every bill of a run reached KRA, and due dates lived in people's diaries. The
roadmap: "every bill in a run has an eTIMS number or sits in the retry queue; the VAT return equals the registers; a credit note
always references its original invoice", and the demo: "on the 5th, the accountant downloads last month's VAT and withholding
files in two clicks".

## The decision

* **A package `app/tax`** (tables `tax_settings`, `tax_obligations`, `tax_returns`, `tax_reminders`, `tax_whvat_received`,
  `tax_recons`), built on services of the packages that own the data:
  * `etims.core.sales_register(d0, d1)` — signed documents with KRA's own figures (the signed request: taxable and tax by type
    A–E), credit notes negative with their original's KRA number and date; `etims.core.coverage(source, refs)` — signed, in the
    retry queue (a QUEUED document whose outbox work is still live, `hub.core.waiting()`), excluded, or needing someone;
    `etims.core.reconciliations()`.
  * `cis.etims_feed.bill_run(period)` and `latest_bill_run()` — the run's bills and their coverage.
  * `payables.reports.purchase_register(d0, d1)` (taxable and VAT by rate; claimable only when the eTIMS check is VALID),
    `wht_certificates()`, `record_filed()`.
  * `receivables.receipts.withholding_credit()` — a customer's withholding VAT certificate settles that much of our invoice:
    an OFFSET receipt, Dr P-1420 VAT withheld by customers, Cr the debtors control.
  * `etims.gava.prn()` — the payment registration number through GavaConnect (simulator in tests; `kra_checks.kind` now allows PRN).
* **VAT** (`vat.py`): `compute(period)` = output VAT (types B and E) − input VAT (claimable) − withholding credits − the credit
  last month's return carried (`brought_forward`: last month only; when last month's return was never prepared the computation
  says so). `files(period)` zips the VAT3 sections B, C, D, E, F, G, K and M as CSV in the column order of KRA's workbook, with
  the two registers and a README. Taxable values in the return exclude VAT (eTIMS amounts are VAT-inclusive).
  `reconcile_purchases()` matches the iTax purchases schedule on supplier PIN and eTIMS number.
* **Returns** (`returns.py`): one row per obligation and month from `first_period` (set the first time the module is used, so no
  historical backlog of "overdue" returns) — `ensure()`. Due date = the obligation's day of the next month, moved back to a working
  day (Kenya's fixed holidays, Good Friday and Easter Monday; a Sunday holiday observed on Monday). Lifecycle OPEN → PREPARED →
  APPROVED (approval `tax_return`, never by the preparer; the files kept in the document library as a workbook) → FILED (iTax
  acknowledgement; VAT settlement posting Dr output VAT, Cr input VAT, Cr P-1420, net to P-2250; a nil or credit return becomes
  NIL) → slip (PRN, slip PDF in the library) → PAID (Dr the obligation's liability, Cr the bank, cash book PAYMENT).
  Withholding returns take payables' certificates; payroll obligations take the amount payroll gives (typed until module 12).
* **Reminders**: hub job `tax_reminders` (hourly): at each obligation's reminder days (5 and 1 by default) one email to the
  addresses set (the nearest reminder only, once); an overdue return raises `TAX_OVERDUE_<code>` until it is filed.
* **Ledger**: provisional P-1420 VAT withheld by customers, P-2250 VAT payable to KRA, P-2260 PAYE payable, P-2270 statutory
  deductions payable.
* **Access**: routes `/api/tax` under the `tax` right; new built-in profile "Tax accountant"; Finance manager approves.
* **Screens**: Finance → Tax returns (this month with the two downloads, returns, registers, bill run at KRA, reconcile to iTax,
  VAT withheld from us, calendar & settings).
* **Tests**: `tests/test_v427.py` (7 tests) — the three acceptance tests (the latest bill run with KRA down, then up; the VAT
  return against its registers with a credit note, an orphan credit note held, claimable and unclaimable purchases, a withholding
  credit), the return from preparation to payment with the slip and credit carried forward, withholding files and payroll
  obligations, due dates and reminders, the purchases reconciliation, access.


# v4.28 — Procurement (roadmap module 11, part 1)

## The question

Requisitions (v4.23) committed budget and payables (v4.24) raised orders, but everything between — the plan, prequalification,
RFQs and tenders, committees, evaluation, the professional opinion, award and standstill, contracts — lived on paper and in the
e-GP portal, whose compulsory use the High Court halted in September 2025. The roadmap makes the ERP the system of record,
"fully aligned to the Public Procurement and Asset Disposal Act", with the tests "a requisition over budget cannot be approved; an
evaluator who declared a conflict cannot score that tender; AGPO reservation totals are reported against the legal minimum" and
the demo "from approved requisition to signed LPO in one screen trail, every step dated and signed".

## The decision

* **A package `app/procurement`** (tables `proc_settings`, `proc_methods`, `proc_plans`, `proc_plan_lines`, `proc_prequal`,
  `proc_tenders`, `proc_invites`, `proc_notes`, `proc_bids`, `proc_committee`, `proc_declarations`, `proc_criteria`,
  `proc_scores`, `proc_contracts`, `proc_milestones`, `proc_variations`, `proc_trail`; `ap_orders` gains `order_kind` (LPO/LSO)
  and `tender_no`).
  * **The trail** (`common.sign`, `verify`): every step of a plan, tender, contract or prequalification year is one row with the
    person, the time and a SHA-256 hash over the previous row's hash, the subject, the step, the person, the time and the detail.
    `verify` recomputes the chain; the tender screen and the signed LPO show whether it is intact. `tenders.journey()` merges the
    requisition's dates (raised, submitted, approved), the tender trail and the order's drafting, approval levels and approval.
  * **Plan** (`plan.py`, approval `proc_plan`): lines on controlled budget votes (`budgetctl.core.votes`); submitting refuses
    a vote whose plan lines exceed its annual budget; approval moves PROPOSED lines to APPROVED and raises the version (an
    amendment after the first). Methods are rows with min/max value, minimum bidders, advert and standstill days and flags
    (committee, opinion, open call, justification) — the thresholds are parameters, edited with a trail entry.
  * **Prequalification** (`suppliers.py`): one application per supplier and year, KRA PIN/TCC through
    `payables.suppliers.kra_check`, BRS through hub connectors `brs` (live, eCitizen) and `brs_sim`; approved by someone other than
    the person who entered it (a failed check needs a reason). `qualified()` and `agpo_of()` feed invitations and AGPO.
  * **Tenders** (`tenders.py`): DRAFT → PUBLISHED → CLOSED → EVALUATED → OPINION → AWARDED → CONTRACTED (or CANCELLED with the
    s.63 reason). Started only from APPROVED requisitions not in another live procurement, on an APPROVED plan line with room
    (low-value procurement may go without); the method must allow the value; a different method from the plan needs a reason.
    Committees (three members, one chair) are appointed by the accounting officer (approve right); the person who started the
    procurement cannot evaluate it. Opening needs three opening-committee members present. Scoring needs membership of the
    evaluation committee and a declaration without conflict; `results()` counts only non-conflicted members (preliminary: a
    majority passes each criterion; technical: mean of members as a % of the maximum against `tech_pass`) and ranks responsive
    bids by price. The chair or secretary signs the report; the professional opinion comes from outside the committee; the award
    (approval `proc_award`) takes the recommended bid, notifies every bidder (letters to the library and email), and sets the
    standstill. `order()` raises the LPO/LSO in payables with the requisition's lines at the awarded prices (by line where the bid
    priced lines, otherwise in proportion), the order taking over the requisition's commitment; several requisitions release
    theirs to the order. `payables.orders` gained a gate registry: procurement refuses an order for a requisition under a
    procurement except from its award, and any order above `direct_po_limit` (KES 50,000 by default) that was not procured.
  * **Contracts** (`contracts.py`): signed at the awarded price after the standstill; milestones; performance security;
    variations (approval `proc_variation`) capped cumulatively at `variation_cap_pct` of the contract value (25 %), time
    extensions moving the end date; daily hub job `proc_alerts` (security expiring within 30 days, milestones late).
  * **Reports** (`reports.py`): AGPO for a year — plan total and reserved share against `agpo_min_pct` (30 %), awards under
    reserved procurements and to AGPO-certified suppliers by group, and the shortfall; CSV exports of the plan, the awards
    (PPRA quarterly / e-GP) and the contract register.
* **Access**: right `procurement`; committee work (`/my-committees`, declare, scores, evaluate) runs under the `requisitions`
  right every member of staff has, with membership checked in code. New built-in profiles "Procurement officer" and "Accounting
  officer"; Finance manager views and approves.
* **Screens**: Budget → Procurement (overview, plan, prequalification, tenders and RFQs with the step bar, bids, evaluation and
  trail, contracts, AGPO, methods and thresholds) and Budget → My committees.
* **Tests**: `tests/test_v428.py` (5 tests) — the three acceptance tests, the full journey from requisition to signed LPO with a
  tampered trail detected and repaired, the variation cap and alerts, access. `test_v424` now shows an order above the direct-order
  limit refused unless the limit is lifted.

# v4.29 — Inventory (roadmap module 11, part 2)

## The question

The store had a catalogue (`cis_materials`) with one quantity per item, requisitions raised for connection jobs and a meter
register by serial — but no cost, no stores other than "the store", no link to orders or the ledger, and nothing stopping a
quantity from being changed without a trace. The roadmap's goal: "the stores ledger and the GL agree every day, and nothing walks
out unrecorded", with GRNs against POs under an inspection and acceptance committee, FIFO by default and weighted average
selectable (changed only at a financial-year start, with a revaluation journal and a policy-change note), reorder suggestions,
transfers, issues to jobs, projects and assets at cost, returns, stock takes with variance approval, meters by serial and
scanning on the phone. Tests: "FIFO and weighted average both reproduce hand-worked examples; a method switch mid-year is
blocked; stock value equals the GL inventory account after every transaction". Demo: "a plumber requests fittings on the phone,
the storekeeper issues by scanning, the job cost updates instantly".

## The decision

* **A package `app/inventory`** (tables `inv_settings`, `inv_stores`, `inv_balances`, `inv_layers`, `inv_moves`,
  `inv_inspections`, `inv_signoffs`, `inv_requests`, `inv_transfers`, `inv_counts`, `inv_policy`). The catalogue stays in
  `cis_materials` (the connection BOMs use it) and gains category, barcode, reorder quantity, maximum, `serialised`,
  `issue_account`, `last_cost` and `legacy_qty`; that one table is the package's only listed crossing. `cis_meter_stock` gains
  `item`, `store` and `ref`; inventory moves meters only through new `cis.ops` services (`register_serials`, `move_serials`,
  `drop_serials`, `serial`, `job_by_no`, `my_jobs`).
* **The ledger** (`ledger.py`). Every change runs in one transaction that locks the balance rows it touches (`FOR UPDATE`),
  writes the movements and layers and posts the GL event (source `inventory`) *before* it commits, so a refused posting rolls the
  stock back. Each movement carries its signed quantity and value; for every store and item, balance = Σ movements = Σ open
  layers in both quantity and value, and Σ balances + transfers in transit = the GL inventory account (`P-1450`, a control
  account). `tie_out()` checks all three; the overview and the valuation page show it.
* **The cost formulas** (`valuation.py`, no database). FIFO consumes receipt layers oldest first; weighted average takes
  value × q / qty and re-spreads the remaining value over the layers (which then only age the stock). Values are in cents and
  nothing is lost to rounding: taking a layer, or the whole balance, to its last unit gives exactly what is left. `replay()`
  runs a whole history under either method.
* **Changing the method** (`policy.py`, approval `inv_method`). Admin settings choose the method only until the first movement.
  After that a change is proposed for a financial year (`fy`, effective its 1 July); it is refused if any movement is dated in
  that year (mid-year) or if the date is not a year start, and re-checked at approval. Approval replays every store-item's
  history under the new method (IPSAS 3: retrospective), rebuilds the layers, writes REVALUE movements and one journal on the
  year's first day against accumulated surplus (`P-3520`), and keeps the policy note (reason, effect by store) as a PDF in the
  library. `method_for(date)` = the latest approved change on or before the date's year, else the setting.
* **Receiving** (`grn.py`). A delivery is recorded against an approved order's lines charged to the inventory account, each with
  its item (order and requisition lines now carry `item`), meters with their serials; it names a committee of at least
  `committee_min` (3) members, never the storekeeper. Each member accepts, accepts part (per line) or rejects with a remark; after
  the last signature the least accepted per line is received through `payables.orders.receive` (the GRN posts Dr inventory, Cr
  GRNI at the order cost) and enters the store as layers; serials enter the register; the certificate goes to the library.
  Payables gained `RECEIVE_GATES` (inventory refuses stores lines received there unless `FOR_STORES` is set by inventory) and
  `REVERSE_HOOKS` (a reversed GRN takes its stock back out, refused once any of it has moved).
* **Requests, issues, returns** (`issues.py`). Anyone asks (`/api/inventory/my/…`, the requisitions right); the issuer must be
  another person. An issue takes each line at cost and posts Dr the target — meter/connection job `P-6610`, repair or asset
  maintenance `P-6620` (or the item's own account), department `P-6630` with the department, project → capital work in progress
  `P-1590` with the project (so the fixed asset register capitalises it) — Cr inventory. An issue to an asset is also written
  into its maintenance history. `job_cost()` is the job's materials at cost, live. A return goes back at the cost it left at,
  never more than was issued. The connection requisitions in `cis/store.py` now issue through `book_issue` from the default
  store (and a meter bought under an item leaves at its cost).
* **Transfers** take out at cost (FIFO slices kept), are in transit (counted in the tie-out) until another person receives them,
  and recreate the same layers at the destination. No posting: one inventory account.
* **Stock takes** (`counts.py`, approval `inv_count`, amount bands on the variance) close the store (`counting_id`): nothing
  moves in or out until the count is approved, sent back for a recount or cancelled. Blind by default. A shortage is valued at
  what it would leave at under the method, a surplus at the last cost; Dr/Cr `P-6640`.
* **Reorder** (`reports.py`): level ≤ on hand (+ legacy) + on order (open stores lines in payables) → the larger of the reorder
  quantity, up to the maximum, or just above the level; chosen lines become a draft purchase requisition on the stores vote.
* **Take-on**: quantities counted before v4.29 moved to `legacy_qty` (once); "take on" posts them at catalogue price (Dr
  inventory, Cr `P-3595`). Until then they show but cannot be issued.
* **Phone**: features "Materials" (everyone: ask the store, see the job's cost) and "Stores" (storekeepers: scan bin labels — QR
  `INV:<code>` or a barcode — and meter serials, then issue). Bin labels print as A4 QR sheets.
* **Access**: right `inventory`; built-in profiles "Storekeeper" and "Inventory accountant"; Finance manager views and approves.
* **Tests**: `tests/test_v429.py` (7 tests) — the hand-worked FIFO and weighted-average examples (pure and through the ledger, the
  latter in a year changed to the average by approval with its journal), the mid-year switch blocked three ways, the GL tie-out
  after every one of: inspection with a partial acceptance, issue by serial, a refused GRN reversal, return, transfer, blind
  count with approval; a GRN reversal taking stock out, a rejected delivery, the phone request with the job cost, legacy take-on.

# v4.30 — Fleet (roadmap module 11, part 3)

## The question

Vehicles were in the fixed asset register (v4.26) and fuel was paid through payables, but nobody could say what a kilometre costs,
whether the litres bought match the kilometres driven, or which job a trip was for. The roadmap: "every vehicle's cost per kilometre,
and every litre of fuel accounted for", with tests "a fuel purchase with no trip within 24 hours is flagged; service is due at the
right odometer; costs posted to GL by vehicle and dimension" and the demo "the transport officer sees the five worst fuel-efficiency
vehicles this month, with trips on a map".

## The decision

* **A package `app/fleet`** (tables `fleet_settings`, `fleet_vehicles`, `fleet_drivers`, `fleet_documents`, `fleet_schedules`,
  `fleet_services`, `fleet_incidents`, `fleet_tickets`, `fleet_trips`, `fleet_fuel`, `fleet_tank`, `fleet_alloc_runs`).
* **The vehicle on the ledger**: dimension 6 is renamed *Vehicle* and switched on once (only if finance had not used it); the
  dimension a vehicle goes on is a setting. Registering a vehicle adds its registration to the dimension's values. Payables order and
  invoice lines now carry `dim6`, so a garage invoice posts to repairs under the vehicle.
* **Odometer** (`register.odometers`): the last reading a person took (ticket out / in, service, the vehicle card) plus the GPS
  kilometres of trips started after it — so trackers and readings never double count. A reading lower than what the vehicle shows is
  refused.
* **Services** by km and / or days: due when the odometer reaches last + interval, "soon" within `service_warning_km` (500); a
  service recorded against its schedule resets it. **Documents** and **licences** expiring within `expiry_warning_days` (30), and
  services due, raise hub alerts (job `fleet_alerts`).
* **Work tickets** (`tickets.py`, approval `fleet_ticket`): requested by anyone with what the trip is for (the inventory's target
  check: meter job, work order, project, department; plus EXHAUSTER with the customer account), approved by someone else with a
  vehicle that is ACTIVE and not out and a driver whose licence is valid on the day; started and finished by the driver with the
  odometer; finishing matches the vehicle's GPS trips between leaving and returning (`gps_km`). Trips imported later are matched to
  the ticket that was out at the time.
* **Telemetry** (`telemetry.py`): trips from the hub job `fleet_gps` (connectors `wialon` — Remote API with a token — and `gps_sim`),
  or a CSV / Excel export; fuel from card statements, Pesapal Drive exports or typed; tank-sensor levels. Every row keeps its
  provider's id (`UNIQUE (source, ext_id)`): nothing is doubled. Each purchase is flagged NO_TRIP (no GPS trip or ticket of the vehicle
  within `no_trip_hours`, 24, either side), OVER_TANK (above the tank + 5 %) or SENSOR_SHORT (above the sensor's rise around it by more
  than `tank_tolerance_pct`); trips arriving later re-check NO_TRIP. A flag is explained by someone other than the driver. Fuel posts
  per batch and month: Dr fuel and oil (vehicle, department), Cr fuel cards payable / Pesapal wallet / manual.
* **Costs** (`costs.py`): efficiency = litres bought ÷ km driven against `expected_l100`; over `over_consumption_pct` (10 %) raises
  an alert (job `fleet_consumption`); the five worst with their trips feed the overview map. Cost per km = ledger movement on the
  fuel, repairs and insurance accounts under the vehicle (`gl.posting.movements`, new, splits by dim6 / dim7) plus the linked asset's
  depreciation (`fixedassets.register.depreciation_between`, new) ÷ km (GPS, else tickets). The monthly allocation (approval
  `fleet_allocation`, one per month) charges each closed ticket's km × rate: Dr jobs and repairs `P-6750`, departments `P-6760`,
  exhauster trips `P-6770` or the project's work in progress `P-1590`, Cr fleet costs recovered `P-6790`, all by vehicle; reversed by
  someone other than the approver.
* **Access**: right `fleet`; `/api/fleet/my/` under the requisitions right (asking for a trip; the driver's own start and finish,
  driver checked in code). Built-in profiles "Transport officer" and "Driver"; Finance manager views and approves. Staff app feature
  "Trips".
* **Tests**: `tests/test_v430.py` (5 tests) — the three acceptance tests, the five worst with their trips and the consumption alert,
  documents, incidents, tickets on the phone and access. `test_v423`'s free-year search now walks 2400–3999 (the shared test
  database had filled 2400–2899).

# v4.31 — People and operations (roadmap modules 12 and 13)

## The question

HR, payroll and leave were in Business Central and on paper; production, quality, sewer jobs, exhausters and maintenance were in
spreadsheets and WhatsApp groups. Module 12 asks for "one true staff record from offer letter to exit; payroll that matches BC to the
shilling; leave everyone trusts", module 13 for "production every morning; the sewer and the ponds; exhauster service like ordering a
ride; every pipe, valve and pump with a history". Both were built together because they share people (operators, technicians,
drivers) and the staff app.

## The decision — people (`app/people`)

* **Tables**: `hr_settings`, `stat_rates`, `hr_positions`, `hr_employees`, `hr_changes`, `hr_vacancies`, `hr_candidates`,
  `hr_exits`, `hr_records`, `pay_elements`, `pay_recurring`, `pay_inputs`, `pay_runs`, `pay_slips`, `pay_bc_results`, `leave_types`,
  `hr_holidays`, `leave_requests`, `leave_ledger`. GL accounts `P-6110` salaries, `P-6120` employer NSSF, `P-6130` employer levy and
  NITA, `P-2280` third-party deductions (with the existing `P-2240` net pay, `P-2260` PAYE, `P-2270` statutory).
* **The establishment** (`hr.py`): a hire, a change of position or a vacancy needs a free place among the position's approved posts
  (row-locked), so a position is never filled twice. Hiring runs the IPRS check through the hub (job `iprs`; connector `iprs_sim`;
  `iprs_required` refuses to hire unchecked), creates the login with the position's profile (`must_change`; the temporary password by
  SMS) and opens the leave ledger. Bank details are never edited directly: a change request (`hr_changes`, approval `hr_change`)
  is approved by another person with HR edit rights; the SMS goes to the phone on record before the change. **Exit**: the exit date
  sets `sys_users.expires_at` to midnight (Nairobi) after it and shortens open sessions; clearance by stores, ICT, finance and HR (never
  by the leaver); completing it puts leave not taken (basic ÷ working days a month × days) into the exit month's payroll as TERMINAL;
  the daily job `people_daily` marks leavers and switches the login off, warns of contracts ending, and accrues last month's leave.
* **Statutory rates** (`rates.py`): `stat_rates` rows (code, effective_from, value JSON, source, reference, proposer, approver;
  approval `stat_rate`). Seeded with the law as enacted (PAYE bands from July 2023; SHIF and the levy deductible from December 2024;
  NSSF years 2–4; SHIF 2.75 % minimum 300; levy 1.5 % + 1.5 %; NITA 50; relief 2,400). `segments(month)` splits a month wherever an
  approved rate starts inside it; payroll computes each part with its own rates and weights it by days — so a mid-month change applies
  from its day and a month always uses its own rates whenever it is run. A new rate that would change a month already approved is refused
  (compared with the rates the run recorded).
* **Payroll** (`payroll.py`): per slip, earnings (basic and standing items pro-rata to days employed; one-month inputs; unpaid leave
  as a negative earning) = gross; benefits add to taxable pay; NSSF tiers, SHIF, levy; taxable = gross + benefits − the rate's
  deductibles; PAYE bands − relief. Then staff loans (`receivables.advances.deductions`, all or nothing), then third parties in element
  order, each only as far as net stays ≥ `net_floor_fraction` × gross (Employment Act s.19(3)); a slip whose statutory deductions alone
  break the floor blocks approval. Approval (`payroll`, two-person) posts one journal (Dr salaries / employer NSSF / employer levies by
  department; Cr PAYE, statutory, third parties, net pay + loans), recovers the loans in receivables, locks the month. Files: bank, P10,
  SHA (refused with the names of staff without an SHA number), NSSF SF24 (tier I kept on the slip), P9; payslip PDFs to the document
  library (PAYSLIP), the staff app and email. `statutory_totals` feeds `tax.returns.prepare` for PAYE, SHIF, AHL, NSSF and NITA.
  Parallel run: BC's results (long or wide CSV) into `pay_bc_results`; `compare` lists every employee × element that differs.
* **Leave** (`leave.py`): a ledger of ACCRUAL (days a year ÷ 12 × days employed ÷ days in month, to 0.01, once per person and month),
  OPENING, ADJUST, TAKEN, LAPSE (above `carry_cap` on 31 December). Working days skip weekends and holidays (`common.holidays`: the
  tax calendar's fixed and Easter holidays, Sunday holidays observed on Monday, plus `hr_holidays` for Idd ul-Fitr and special days);
  maternity and paternity count calendar days. A request is refused when the person or the relief officer is away (asked or approved)
  on any of the days, or the requester is relieving someone then; a department below `min_staffing_pct` is warned. Approval `leave`
  (heads of department get `hr` approve); unpaid leave writes pay inputs per month.

## The decision — operations (`app/operations`)

* **Tables**: `ops_settings`, `ops_works`, `ops_daily_logs`, `ops_params`, `ops_tests`, `ops_compliance`, `ops_dma_inputs`,
  `ops_sludge`, `ops_assets`, `ops_pm_plans`, `ops_work_orders`, `ops_septic`, `ops_exhauster_jobs`; document types OPS_PHOTO, OPS_LAB.
* **Production** (`production.py`): one log per works and day (corrections replace it; pump-hour deltas update the pumps' run hours and
  check their PM plans). `check_logs` (hub job `ops_logs`, every 15 minutes) raises OPS_LOG_MISSING from `log_deadline_hour` (10:00
  Nairobi) and resolves it when every active works has logged. A test outside its parameter's limits creates an `ops_compliance` row and
  the hub alert `OPS_QUALITY_<id>` (CRITICAL for effluent and critical parameters) that only `close_compliance` with a written action
  resolves; a critical parameter (E. coli) opens a CRM ticket TEC-QUALITY (P1, internal). Water balance per zone and month: system
  input = the zone's inlet meter if entered, else its works' logs; billed metered / unmetered = the month's readings
  (OK/ACCEPTED/CORRECTED vs ESTIMATE) for accounts in the zone; unbilled authorised = entered; apparent losses = `unauthorised_pct` of
  input + `meter_error_pct` of billed metered, capped at the losses; real losses = the rest. The shares are rounded and the last one is
  100 − the others, so they always add to 100.
* **Assets and maintenance** (`network.py`): `ops_assets` points and lines (geometry as [lat, lon] lists; length from the line);
  `nearest()` measures to points and to line segments. PM plans by run hours and / or days; `check_pm` opens one PREVENTIVE job per due
  plan. Work orders: from CRM (`sync_tickets`, in the `ops_logs` job: bursts, leaks, blockages, overflows, manholes; the nearest asset
  within `link_radius_m`; assigned to the ticket's officer; one per ticket by a unique index), SCADA (one open job per asset), PM or by
  hand. Spares are issued by the storekeeper through `inventory.issues.issue_now` to WORK = the job (or PROJECT = its project for
  capital work) and the issue documents are kept on the job; cost = issues − returns + labour hours × `labour_rate` + contractor.
  Sewer jobs need BEFORE and AFTER photos to complete. Closing (not by the technician; approval-registry `wo_close`) stores the cost,
  restarts the PM plan from the asset's run hours, writes the fixed asset's maintenance history and an internal note on the CRM ticket.
  Analytics: bursts per 100 km by zone, backlog by age, MTBF, the most costly assets, preventive share.
* **On-site sanitation** (`onsite.py`): quote = ceil(tank ÷ `truck_m3`) loads × (the tariff charge EXH_COMPANY or EXH_COMPANY_INF
  from `cis.charges` + the distance band's addition). Payment: STK (when M-Pesa is set up) or a receipt; the receipt raises a manual
  invoice with the tariff charge (eTIMS-signed like every invoice). Scheduling checks the truck (fleet, EXHAUSTER, active), the driver's
  licence (`fleet.register.can_drive`) and clashes within `slot_hours`. Pickup and discharge need GPS and a photo; discharge only at an
  STP works and within 500 m of it. `close` is refused without a discharge record; it sets the tank's `last_emptied`. `reminders`
  (in the `ops_logs` job) texts owners `reminder_months` (11) after emptying, once per emptying. Public booking:
  `/api/public/ops/exhauster` (web, USSD and WhatsApp gateways), rate-limited by phone; an account number from the web is not trusted.

## Wiring

* **Access**: rights `hr`, `payroll`, `operations`; `/api/people/my/` and `/api/ops/my/` under the requisitions right (my payslips,
  P9, leave, changes; a driver's or technician's own jobs, checked in code). Profiles "HR officer", "HR manager", "Payroll officer",
  "Plant operator", "Operations engineer", "Maintenance technician", "Sanitation officer"; heads of department approve leave; the
  finance manager approves payroll. Staff app features "My HR", "Plant log", "Work".
* **Approvals register**: `stat_rate`, `hr_change`, `leave`, `payroll`, `wo_close` with the two-person rule; one-step `leave_cancel`,
  `payroll_cancel`, `payslip_release`, `wo_cancel`, `ops_compliance_close`, `exh_close`, `exh_cancel` with their reasons.
* **Tests**: `tests/test_v431.py` (20 tests) — every acceptance test of both modules, plus the payroll order, floor, pro-rata, journal
  and loans, the statutory files, unpaid leave to payroll, effluent and sludge, the jetting card, SCADA, access, the phone and the tax
  returns. Payroll tests use months of their own; rate-change tests years 9000–9999, restoring the rate a month later.

# v4.32 — Reporting, phase gates and backups

## The question

The roadmap's platform items: "management sees the utility's health on one screen; the board and WASREB get their packs without
rework" (report builder, scheduled reports, role dashboards, board and WASREB packs, drill-down), the phase gate checker ("no phase
is declared done on opinion"), and — asked for with this release — daily automated and manual backups by the administrator's
settings, plus a written guide to every integration API.

## The decision

* **`app/reporting`** is a read-only layer over the modules' tables (`boundaries_allow.json` lists its reads; it writes only its
  own `rpt_*` and `gate_*` tables). `datasets.py` names 18 fixed queries with typed fields and the module right each needs.
  `builder.py` turns a spec (dataset, fields, filters, group_by with date buckets day / month / financial quarter / financial
  year / year, measures, sort) into SQL using only those names — identifiers are whitelisted, values are parameters — and checks
  the caller's rights (`approvals.delegation.rights_of`, so delegated rights count). `drill` turns a grouped row back into
  filters. Relative periods (`last_month`, `this_fy` …) are resolved on the day a report runs. Excel by openpyxl, PDF by reportlab.
* **Schedules** (`rpt_schedules`, hub job `reports_scheduled` every 5 minutes): each recipient's file is made with that
  recipient's rights; a recipient without the dataset's right is recorded SKIPPED and gets nothing. Files go to the document
  library (type REPORT) and by email (attachments by DMS id); deliveries are logged.
* **Dashboards** (`dashboards.py`): each number is computed by its own module's query and carries a builder spec for the same
  figure; `reconcile` runs both and lists differences (the roadmap's reconciliation test runs it for every role). A number is
  shown only to people with its module's right. The staff app shows the same tiles (feature `dashboard`).
* **Packs** (`packs.py`): the WASREB indicators from bills, payments, readings, plant logs, quality tests, the ledger and payroll
  (service-area population and persons per connection are settings); "complete" when every indicator can be worked out. The
  board pack assembles highlights, finance, billing and collections, operations, people, the WASREB table and the gates.
* **Phase gates** (`gates.py`): five live tests; Business Central's trial balance is imported per month (`gate_bc_tb`, accounts
  already mapped) and compared with `posting.account_balances` at month end; sign-off (`gate_signoffs`) only by the phase's owner
  (setting `gate_owner_<n>`) and only while the test passes, with the evidence stored; withdrawal is in the approvals register.
* **`app/backups`**: `pg_dump -Fc` of the configured database plus a tar.gz of `DATA_DIR` (uploads, documents; not the backups,
  inbox or tmp), checked with `pg_restore --list` (every table's data present) and SHA-256 per file, encrypted with AES-256-GCM in
  4 MiB chunks (key by scrypt from `BACKUP_PASSPHRASE`; `python -m app.backups decrypt`), copied to `BACKUP_COPY_DIR` and re-hashed
  there, recorded in `bk_backups` with a manifest. Retention is grandfather-father-son over good scheduled backups plus the newest N
  manual ones; pruning deletes the files here and in the copy. Hub job `backups` (5 minutes) starts the day's backup once its time
  has passed (once a day), raises BACKUP_STALE when the last good one is older than the setting and BACKUP_FAILED at once on
  failure (with email to the named users). A test restore creates `<db>_restoretest`, restores, compares the table count and key
  row counts recorded at backup time, and drops it. Downloads need the separate right `backup_download` (not in "see everything"
  profiles) and are logged in `bk_events`. Real restores are a server procedure (manual chapter 28), never a browser action. The
  Docker image installs postgresql-client-16 from the PostgreSQL apt repository so pg_dump matches the server.
* **`app/integration_docs.py`** writes `docs/INTEGRATIONS.md` and `docs/integrations.json` from the running application (every
  route under `/api/public/` and `/api/integration/`, every hub connector with secret and setting names); the manual's integration
  chapter is built from the JSON; `/api/hub/integration-guide` serves it; a test fails when the committed guide misses an endpoint.

## Tests

`tests/test_v432.py` (11): builder grouping, drill and injection refusals; datasets by rights; every dashboard number reconciles
for every role; a scheduled report skips a recipient without the right; the WASREB pack's arithmetic; a gate signed only by its
owner while it passes; a manual backup checked, encrypted, copied, restored and decrypted (a damaged copy caught); a failed backup
alerts and the daily one starts once at its time; retention; access; the integration guide complete.
