# Baseline health check — v4.12.0 (7 Dec 2026)

Read-only review before Phase 0 of the ERP roadmap. No code was changed to produce it. **Internal: contains security findings; do not post outside the ICT team.**

## 1. Shape of the system

| Package | Files | Lines | Tables it owns | Tests (functions) | Line coverage |
|---|---:|---:|---:|---:|---:|
| cis (customers, meter-to-cash, collections, integrity) | 48 | 17,432 | 77 | ~110 | 28% |
| perf (budget, KPIs) | 14 | 4,520 | 18 | 15 | 19% |
| core (top-level: main, monthly, mobile, reports…) | 21 | 4,251 | 11 | ~12 | 40% |
| analysis (validation, billing analysis) | 13 | 3,744 | 1 | ~26 | 29% |
| gl (Business Central TB, IFRS statements) | 9 | 3,194 | 13 | 10 | 32% |
| crm (tickets) | 10 | 2,559 | 18 | ~13 | 35% |
| portal (customer web/app) | 5 | 1,348 | 10 | ~13 | 33% |
| auth (users, rights, sessions, workload) | 5 | 1,068 | 4 | ~33 | 49% |
| ingest (uploads) | 3 | 691 | 1 | 7 | 18% |
| engine (billing rules) | 3 | 426 | 0 | 16 | 83% |
| **Total** | **131** | **39,233** | **155** | **169 (all pass, 9 min 48 s)** | **30% (7,661 of 25,321 statements)** |

Database: PostgreSQL 16.16, 1.2 GB, 155 user tables. Largest: sales 1.30 M rows (361 MB), collections 0.96 M (273 MB), billing_listing 0.81 M (389 MB), cis_history 0.80 M (83 MB).
Tests are counted per file and assigned to the packages each file imports, so a test touching two packages counts in both.

### API routes per app

| App (port) | Routes | Signed-in staff | Public (own check) | Notes |
|---|---:|---:|---:|---|
| Back office `main` (8000) | 740 | 650 | 90 | every staff route matches an access rule |
| Staff app `staff_main` (8002) | 382 | 376 | 6 | same routers, gated by an allow-list |
| Customer web / app `customer_main` (8001, 8003) | 74 each | 0 | 74 | only `/api/public`, `/api/portal`, health |

Public routes check access themselves: a portal session (`Depends(me)` / `_portal_user`), a webhook token (M-Pesa, SMS, USSD), an API key (`/api/integration`, `X-CRM-Key`), a signed link, or a rate limit. One exception is noted under security.

### Module dependency graph (Python imports; arrows = "imports from")

```mermaid
graph LR
  core -->|33| cis
  core --> analysis & auth & portal & crm & engine & ingest & perf & gl
  portal -->|26| cis
  portal --> crm & auth & core
  crm -->|15| cis
  crm --> auth & core & portal
  cis -->|16| auth
  cis -->|8| crm
  cis -->|7| portal
  cis --> engine
  auth -->|4| cis
  auth --> crm & core
  engine --> cis
  analysis --> engine & cis
  perf --> analysis & core
  gl -->|7| perf
  classDef cyc fill:#fde2e1,stroke:#b42318;
  class cis,crm,portal,auth,engine cyc;
```

Red packages sit on import cycles: cis↔crm, cis↔portal, cis↔auth, cis↔engine. `core` depends on every package.

## 2. Findings

### Boundaries (tables read or written by a package that does not own them)
`test_boundaries.py` only guards crm. Elsewhere:
- **portal** reads 19 cis tables directly (accounts, invoices, payments, readings…) instead of calling cis services.
- **core** (`main.py`, `mobile.py`) reads 17 cis tables.
- **cis** writes portal_*, sys_*, crm.ticket/comment/category and integration.events.
- **analysis / perf** read billing_listing, collections, adjustments, zone_map and account_dim (core/ingest tables).
- **gl** reads perf's budget_versions and line_actuals.
- **auth/workload.py** (v4.12) reads and updates cis_field_jobs, cis_cycles, cis_settings, crm.ticket and crm.notification.
- **crm** reads integration.offsets, portal_accounts, sys_users and sys_profiles (cis_documents is allowed).

### Duplicated logic that should become shared services (roadmap Phase 0)
- **Posting:** there is no posting engine. Billing, payments and adjustments never post to a ledger. `gl/ledger.py` only holds Business Central TB uploads and adjusting journals. This is the Phase 0 gate.
- **Approvals:** about 15 separate approve/reject implementations (readings `screening.check_decider`, collections, integrity cases, connections, account changes, closures, refunds, plans, terms, jobs, assurance imports, billing…). The shared `cis/levels.py` (`levels`/`gated`/`pending`) is used by only 5 modules. Segregation-of-duties rules are coded separately in screening and assurance.
- **Documents:** two stores, `cis_documents` (cis/docs.py) and `crm.attachment`.
- **Messaging:** `crm.notification` is written from `crm/notify.py` and `auth/workload.py`, and `cis_sms_outbox` from `cis/messaging.py` and `cis/outbound.py`.

### Database
- **No slow-query log:** `pg_stat_statements` is not loaded (`shared_preload_libraries` is empty), so the "top 20 slow queries" cannot be produced yet. The proxy used here is table scan statistics since 29 Nov 2026:
  - billing_listing: 1,652 full scans reading 478 M rows
  - collections: 202 full scans, 78.7 M rows
  - sales: 169 full scans, 77 M rows
  - account_dim and cis_accounts: ~1,000 full scans each
  - cis_history: 29 full scans of 0.8 M rows
- **Slow screen found while testing:** customer lookup "Has GPS position" takes 1.4 s idle and **12.5 s under load**, because the best position is computed per row through three lateral joins.
- **Foreign keys without an index:**
  - `upload_id` on billing_listing, sales, collections, adjustments, sewer_billing_method and monthly_loads. Deleting or replacing an upload scans up to 1.3 M rows.
  - `validation_runs.tariff_id`; budget `version_id`/`parent_id`; `kpi_targets.version_id`; prep_cycles; prep_actions; gl_net/gl_opening `upload_id`
  - `sys_users.profile_id`, `sys_sessions.user_id`, `cis_request_notes.request_id`
  - portal_sessions/portal_trusted_devices `user_id`; `crm.category.parent_id`
- **Unused indexes:** collections `ix_coll_ref` (23 MB) and `ix_coll_code` (23 MB), validation_results `ix_vr_flags`: zero scans since the stats reset.

### Tests
- 169 tests, all passing, in 9 min 48 s against a clone of the live database. Line coverage is 30% overall. `engine` is well covered (83%); `ingest` (18%) and `perf` (19%) are the least covered.
- Largest files below 30%: cis/collections.py 18% (1,372 statements), cis/readings.py 30%, cis/connections.py 22%, cis/integrity.py 13%, perf/io.py 11%, gl/ifrs.py 7.5%, cis/billing.py 15%, perf/prep.py 12%, cis/assurance.py 15%, cis/customers.py 11%.

### Security
- **No hard-coded secrets** in backend or frontend source. Secrets live in `.env` (repo root), which is kept out of the image and the release zip.
- **Default access rule is permissive:** a path matching no rule in `auth/core.py ROUTES` falls to `dashboard`, which every signed-in user may view. Today every staff route matches a rule, but a new router added without one is readable by every user.
- **`/api/cis/staff`** (the list of staff for assignment) only matches the catch-all `^/api/cis/` (customer accounts). This is probably intended, but it is implicit.
- **`/api/public/pay-tag/{tag}` has no rate limit.** For a sequential application number it returns the masked applicant name, the amount due and the account number, so it can be walked. The comparable site lookup is limited to 30 per 10 minutes.
- **Checked and fine:**
  - cookies are HttpOnly + SameSite, and Secure behind TLS
  - portal login locks after 5 failures
  - the middleware overwrites `X-User` and any `*_by` body field with the signed-in user
  - dynamic `ORDER BY` columns are whitelisted
  - both `eval` uses are restricted to digits and operators

## 3. Ranked fixes

Ranked by value against effort; S ≈ ≤ 2 days, M ≈ 1–2 weeks, L ≈ a month or more.

| # | Fix | Effort | Risk of not doing it |
|---:|---|:-:|---|
| 1 | **Build the posting engine** (`posting_rules`, idempotent `post_event`) and post billing first | L | Phase 0 gate missed; Business Central cannot be retired by 1 Jul 2028 |
| 2 | **One approvals service:** move all ~15 approve/reject flows onto `levels.gated`, with one SoD rule set | L | Inconsistent maker-checker; an approval path without SoD or audit goes unnoticed |
| 3 | **Enable `pg_stat_statements`** (one DB restart) and take the real top-20 after a billing cycle | S | Performance work stays guesswork; slow screens are found by users |
| 4 | **Default-deny access rule** plus a test that every route matches an explicit rule | S | A future route is silently open to every signed-in user |
| 5 | **Index `upload_id`** on the six upload tables and the other unindexed foreign keys | S | Re-loading or deleting a month scans 1.3 M rows and holds locks; worse as data grows |
| 6 | **Rate-limit `/api/public/pay-tag`** like the site lookup | S | Applicant list (masked names, amounts, account numbers) can be harvested |
| 7 | **Extend boundary tests** to every package (allow-list today's crossings, then shrink it) | S → M | Each new crossing makes the module split for the ERP harder; schema changes break other modules silently |
| 8 | **Portal through cis services** (19 tables), then core/mobile (17) | M | Customer apps break on cis schema changes; no single place for customer-data rules |
| 9 | **Store the best-known position** on the account (updated on reading/import) instead of computing it per query | M | Lookup by location stays 1–12 s and gets slower as readings accumulate |
| 10 | **Find and fix the billing_listing / sales / collections full scans** (after #3) | M | Reports and dashboards slow down month on month |
| 11 | One document store (merge `crm.attachment` into the documents service) | M | Two retention, permission and backup paths for customer documents |
| 12 | One messaging service (notification + SMS outbox behind one call) | M | Opt-outs, quiet hours and templates enforced in some paths only |
| 13 | Break the cis↔crm/portal/auth cycles (auth/workload asks each module for its "open work") | M | Modules cannot be released or tested separately |
| 14 | Drop the two unused 23 MB collections indexes after one more full cycle confirms no use | S | Slower imports and bigger backups (minor) |
| 15 | Raise coverage on the money paths first: cis/billing.py 15%, cis/integrity.py 13%, cis/collections.py 18%, gl/ifrs.py 7.5%, perf/io.py 11% | M | Refactors for #1, #2 and #8 break behaviour without a failing test |

## 4. Top 10 for the ICT team (demo)

1. There is **no posting engine yet**. Phase 0 starts here, and nothing else retires Business Central.
2. Approvals are written **about 15 different ways**. One service is needed for maker-checker and an audit we can prove.
3. We **cannot see slow queries**. Turning on `pg_stat_statements` is a one-line config change and a restart.
4. The access check **defaults to "allow view"** for unknown routes. Flip it to deny and add a test.
5. Six big tables have **no index on `upload_id`**. A cheap fix with an immediate pay-off.
6. The **payment-tag lookup** can be enumerated. Add the same rate limit the website uses.
7. **portal reads 19 cis tables directly**. The boundary test guards only crm.
8. The **location filter in customer lookup** is 12 s under load. Store the best position.
9. Coverage is **30%**, and **lowest where the money is**: billing.py 15%, integrity.py 13%, collections.py 18%, ifrs.py 7.5%. Add tests there before Phase 0 refactors.
10. There are **two document stores** and **two messaging paths**, to merge in Phase 0.

## How this was measured
- Packages, tables and crossings: a static scan of SQL table names per file (scratch tool `bmap.py`).
- Routes: walked each FastAPI app's routers and ran `auth.core.classify` on every path.
- Tests: `pytest` + `coverage run --source=app` on a clone of the live database.
- Database: `pg_stat_user_tables` and `pg_stat_user_indexes`, plus foreign keys without a leading-column index.
- Security: grep for secrets, eval/exec, dynamic SQL, cookie flags and rate limits, plus a read of every public route.
