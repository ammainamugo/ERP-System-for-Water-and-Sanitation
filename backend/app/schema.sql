-- ============================================================
-- Billing Analysis System - PostgreSQL schema
-- Idempotent: safe to run on every start-up.
-- ============================================================

-- Zone -> scheme mapping used by all reports.
-- report_group is the row used in the SALES SUMMARY "GLOBAL" block
-- (CENTRAL excludes HOPEWELL and LAKEVIEW there, which report on their own).
CREATE TABLE IF NOT EXISTS zone_map (
    zone          TEXT PRIMARY KEY,
    scheme        TEXT NOT NULL,
    report_group  TEXT NOT NULL
);

-- Every file that enters the system, and what happened to it.
CREATE TABLE IF NOT EXISTS uploads (
    id            SERIAL PRIMARY KEY,
    filename      TEXT NOT NULL,
    stored_path   TEXT NOT NULL,
    sha256        TEXT,
    source        TEXT NOT NULL DEFAULT 'web',      -- web | inbox
    file_type     TEXT,                             -- listing | sewer_method | sales | collections | adjustments
    stage         TEXT,                             -- PRE | POSTED (listing only)
    period        DATE,                             -- PRE listing period (first day of month)
    status        TEXT NOT NULL DEFAULT 'queued',   -- queued | processing | done | failed
    rows_loaded   INTEGER,
    periods       TEXT,                             -- periods covered, for display
    message       TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ
);

-- Monthly billing listings.
--   stage = 'POSTED' -> final listing from history / merged listing files
--   stage = 'PRE'    -> pre-billing listing (billing.csv) awaiting validation
CREATE TABLE IF NOT EXISTS billing_listing (
    period          DATE NOT NULL,
    stage           TEXT NOT NULL CHECK (stage IN ('PRE', 'POSTED')),
    acc_no          TEXT NOT NULL,
    row_no          INTEGER,
    customer_name   TEXT,
    zone            TEXT,
    route           TEXT,
    category        TEXT,
    sub_category    TEXT,
    acc_status      TEXT,
    service         TEXT,
    meter_no        TEXT,
    mobile          TEXT,
    cur_rdg         NUMERIC,
    prev_rdg        NUMERIC,
    consp           NUMERIC,
    opening_bal     NUMERIC,
    water           NUMERIC,
    meter_rent      NUMERIC,
    sewer           NUMERIC,
    sanitation_levy NUMERIC,
    fittings        NUMERIC,
    connection      NUMERIC,
    others          NUMERIC,
    total_bill      NUMERIC,
    closing_bal     NUMERIC,
    latitude        NUMERIC,
    longitude       NUMERIC,
    households      NUMERIC,
    closing_rdg     NUMERIC,
    reading         TEXT,
    exempt_type     TEXT,
    exempt_reason   TEXT,
    disc_type       TEXT,
    rdg_date        TEXT,
    water_billed    NUMERIC,
    sewer_billed    NUMERIC,
    upload_id       INTEGER REFERENCES uploads(id) ON DELETE SET NULL,
    PRIMARY KEY (period, stage, acc_no)
);
CREATE INDEX IF NOT EXISTS ix_listing_acc ON billing_listing (acc_no, stage, period);
CREATE INDEX IF NOT EXISTS ix_listing_stage_period ON billing_listing (stage, period);

-- Sewer-only billing method register (sewer_billing_method.csv).
CREATE TABLE IF NOT EXISTS sewer_billing_method (
    acc_no          TEXT PRIMARY KEY,
    category        TEXT,
    acc_status      TEXT,
    service         TEXT,
    cur_rdg         NUMERIC,
    prev_rdg        NUMERIC,
    consumption     NUMERIC,
    billing_method  TEXT,
    houses          NUMERIC,
    reading         TEXT,
    volume          NUMERIC,
    upload_id       INTEGER REFERENCES uploads(id) ON DELETE SET NULL
);

-- Invoices (Sales_Merged).
CREATE TABLE IF NOT EXISTS sales (
    invoice_code    TEXT NOT NULL,
    invo_date       DATE,
    period          DATE,
    acc_no          TEXT,
    old_acc         TEXT,
    account_name    TEXT,
    status          TEXT,
    category        TEXT,
    username        TEXT,
    amount          NUMERIC,
    balance         NUMERIC,
    bill_type       TEXT NOT NULL,
    scheme          TEXT,
    zone            TEXT,
    service         TEXT,
    route           TEXT,
    upload_id       INTEGER REFERENCES uploads(id) ON DELETE SET NULL,
    PRIMARY KEY (invoice_code, bill_type)
);
CREATE INDEX IF NOT EXISTS ix_sales_period ON sales (period, bill_type);
CREATE INDEX IF NOT EXISTS ix_sales_acc ON sales (acc_no);

-- Receipts (Collection_merged).
CREATE TABLE IF NOT EXISTS collections (
    id              BIGSERIAL PRIMARY KEY,
    rcpt_code       TEXT,
    reference       TEXT,
    acc_no          TEXT,
    account_name    TEXT,
    bill_type       TEXT,
    amount          NUMERIC,
    rcpt_date       DATE,
    period          DATE,
    category        TEXT,
    upload_id       INTEGER REFERENCES uploads(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS ix_coll_period ON collections (period, bill_type);
CREATE INDEX IF NOT EXISTS ix_coll_acc ON collections (acc_no);

-- Debit / credit adjustments (Adjustment_merged).
CREATE TABLE IF NOT EXISTS adjustments (
    id              BIGSERIAL PRIMARY KEY,
    old_acc         TEXT,
    acc_no          TEXT,
    name            TEXT,
    adj_date        DATE,
    requested_by    TEXT,
    adj_type        TEXT,
    amount          NUMERIC,
    approver_1      TEXT,
    approver_2      TEXT,
    approved_date   DATE,
    particulars     TEXT,
    scheme          TEXT,
    zone            TEXT,
    route           TEXT,
    category        TEXT,
    service         TEXT,
    period          DATE,
    upload_id       INTEGER REFERENCES uploads(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS ix_adj_period ON adjustments (period);
CREATE INDEX IF NOT EXISTS ix_adj_acc ON adjustments (acc_no);

-- One row per validation of a PRE listing.
CREATE TABLE IF NOT EXISTS validation_runs (
    id              SERIAL PRIMARY KEY,
    period          DATE NOT NULL,
    prev_period     DATE,
    trigger         TEXT,
    params          JSONB,
    summary         JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Account-level results of a validation run.
CREATE TABLE IF NOT EXISTS validation_results (
    run_id                  INTEGER NOT NULL REFERENCES validation_runs(id) ON DELETE CASCADE,
    acc_no                  TEXT NOT NULL,
    computed_consumption    NUMERIC,
    computed_water          NUMERIC,
    computed_sewer          NUMERIC,
    computed_levy           NUMERIC,
    computed_exhauster      NUMERIC,
    billing_note            TEXT,
    consumption_match       BOOLEAN,
    water_match             BOOLEAN,
    sewer_match             BOOLEAN,
    levy_match              BOOLEAN,
    exhauster_match         BOOLEAN,
    -- month-on-month comparison with previous POSTED listing
    prev_status             TEXT,
    prev_cur_rdg            NUMERIC,
    prev_consp              NUMERIC,
    prev_water_billed       NUMERIC,
    prev_water              NUMERIC,
    prev_sewer              NUMERIC,
    prev_total              NUMERIC,
    prev_reading            TEXT,
    water_billed_var        NUMERIC,
    water_var               NUMERIC,
    sewer_var               NUMERIC,
    total_var               NUMERIC,
    flags                   TEXT[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (run_id, acc_no)
);
CREATE INDEX IF NOT EXISTS ix_vr_flags ON validation_results USING GIN (flags);

-- ============================================================
-- v2 additions (idempotent migrations)
-- ============================================================

-- Row ids for editing individual records in the Monthly data module.
ALTER TABLE billing_listing ADD COLUMN IF NOT EXISTS id BIGSERIAL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_listing_id ON billing_listing (id);

-- Invoices: a surrogate key, so repeated (invoice code, bill type) lines are kept
-- exactly as the source reports have them.
ALTER TABLE sales ADD COLUMN IF NOT EXISTS id BIGSERIAL;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sales_pkey'
             AND pg_get_constraintdef(oid) LIKE '%invoice_code%') THEN
    ALTER TABLE sales DROP CONSTRAINT sales_pkey;
    ALTER TABLE sales ADD PRIMARY KEY (id);
  END IF;
END $$;
ALTER TABLE sales ALTER COLUMN bill_type DROP NOT NULL;
CREATE INDEX IF NOT EXISTS ix_sales_code ON sales (invoice_code);

ALTER TABLE collections ADD COLUMN IF NOT EXISTS connection_type TEXT;
ALTER TABLE collections ADD COLUMN IF NOT EXISTS service_type TEXT;

-- Latest known details per account (category, zone, ...), rebuilt after
-- every listing load. Used to classify collections and adjustments.
CREATE TABLE IF NOT EXISTS account_dim (
    acc_no         TEXT PRIMARY KEY,
    customer_name  TEXT,
    zone           TEXT,
    route          TEXT,
    category       TEXT,
    sub_category   TEXT,
    service        TEXT,
    acc_status     TEXT,
    meter_no       TEXT,
    mobile         TEXT,
    first_period   DATE,
    last_period    DATE
);

-- One row per (dataset, month): what was loaded and how it reconciled.
CREATE TABLE IF NOT EXISTS monthly_loads (
    dataset        TEXT NOT NULL,           -- listing | sales | collections | adjustments
    period         DATE NOT NULL,
    upload_id      INTEGER REFERENCES uploads(id) ON DELETE SET NULL,
    rows_loaded    INTEGER,
    amount_total   NUMERIC,                 -- sum of the main amount column loaded
    report_total   NUMERIC,                 -- the file's own GRAND / totals row
    status         TEXT,                    -- OK | MISMATCH | NO TOTAL | EDITED
    notes          TEXT,
    loaded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset, period)
);

-- Every create / edit / delete made in the Monthly data module.
CREATE TABLE IF NOT EXISTS audit_log (
    id         BIGSERIAL PRIMARY KEY,
    at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor      TEXT,
    action     TEXT NOT NULL,               -- create | update | delete | delete_month | load_month
    dataset    TEXT NOT NULL,
    period     DATE,
    record_id  BIGINT,
    before     JSONB,
    after      JSONB
);
CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_log (at DESC);

-- Bill type -> WASREB revenue / collection line. Editable in Settings.
CREATE TABLE IF NOT EXISTS bill_type_map (
    bill_type    TEXT PRIMARY KEY,          -- normalised: lower case, single spaces
    wasreb_line  TEXT NOT NULL
);

-- uploads made from the Monthly data screen carry the dataset the user chose
ALTER TABLE uploads ADD COLUMN IF NOT EXISTS forced_type TEXT;
ALTER TABLE uploads ADD COLUMN IF NOT EXISTS sheet TEXT;

-- v2.1: processing progress shown on screen while a file is loaded
ALTER TABLE uploads ADD COLUMN IF NOT EXISTS progress INTEGER;
ALTER TABLE uploads ADD COLUMN IF NOT EXISTS phase TEXT;

-- v2.4: tariff versions (rates as JSON) with the date each takes effect
CREATE TABLE IF NOT EXISTS tariffs (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    effective_from  DATE NOT NULL,
    status          TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED')),
    rates           JSONB NOT NULL,
    reference       TEXT,           -- e.g. gazette notice / board approval
    notes           TEXT,
    approved_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_tariff_effective_approved ON tariffs (effective_from) WHERE status = 'APPROVED';
ALTER TABLE validation_runs ADD COLUMN IF NOT EXISTS tariff_id INTEGER REFERENCES tariffs(id) ON DELETE SET NULL;
ALTER TABLE sewer_billing_method ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;

-- v2.6: reviewing flagged accounts. One review per account per billing month: the flags it
-- covered, the outcome, and an optional corrected volume (applied to the listing, original kept).
CREATE TABLE IF NOT EXISTS validation_reviews (
    id              SERIAL PRIMARY KEY,
    period          DATE NOT NULL,
    acc_no          TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('RECONCILED', 'TO_FIX')),
    reason          TEXT,
    comment         TEXT,
    flags           TEXT[] NOT NULL DEFAULT '{}',
    corrected_volume NUMERIC,
    original_volume  NUMERIC,
    snapshot        JSONB,
    reviewed_by     TEXT,
    reviewed_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (period, acc_no)
);

-- ============================================================
-- v3.0 Budget & performance
-- ============================================================
-- Departments that own budget lines and dashboards.
CREATE TABLE IF NOT EXISTS perf_departments (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    sort        INTEGER NOT NULL DEFAULT 0
);

-- A budget for one financial year (fy = starting year, 2026 = FY 2026/27).
-- ORIGINAL is the approved budget; each mid-year review is a REVISED version that takes effect
-- from effective_month (earlier months keep the figures of the version it replaces).
CREATE TABLE IF NOT EXISTS budget_versions (
    id              SERIAL PRIMARY KEY,
    fy              INTEGER NOT NULL,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'ORIGINAL' CHECK (kind IN ('ORIGINAL', 'REVISED')),
    status          TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED', 'SUPERSEDED')),
    effective_month DATE,
    parent_id       INTEGER REFERENCES budget_versions(id) ON DELETE SET NULL,
    reference       TEXT,
    notes           TEXT,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by     TEXT,
    approved_at     TIMESTAMPTZ
);

-- Budget lines (chart of accounts of the Budget Monitoring report) with 12 monthly amounts, Jul..Jun.
CREATE TABLE IF NOT EXISTS budget_lines (
    id          SERIAL PRIMARY KEY,
    version_id  INTEGER NOT NULL REFERENCES budget_versions(id) ON DELETE CASCADE,
    code        TEXT NOT NULL,
    name        TEXT NOT NULL,
    section     TEXT NOT NULL,
    grp         TEXT NOT NULL,
    line_type   TEXT NOT NULL CHECK (line_type IN ('INCOME', 'EXPENSE', 'CAPEX')),
    dept        TEXT,
    sort        INTEGER NOT NULL DEFAULT 0,
    months      NUMERIC[] NOT NULL,
    phasing     TEXT NOT NULL DEFAULT 'calendar',
    auto_source TEXT,
    is_cash     BOOLEAN NOT NULL DEFAULT TRUE,
    is_billing  BOOLEAN NOT NULL DEFAULT FALSE,
    source      TEXT,
    UNIQUE (version_id, code)
);

-- Every manual change to a budget line (who, which month, old and new value, why).
CREATE TABLE IF NOT EXISTS budget_line_changes (
    id          BIGSERIAL PRIMARY KEY,
    version_id  INTEGER NOT NULL REFERENCES budget_versions(id) ON DELETE CASCADE,
    code        TEXT NOT NULL,
    month       DATE,
    old_value   NUMERIC,
    new_value   NUMERIC,
    reason      TEXT,
    changed_by  TEXT,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Actuals for budget lines without an automatic source (expenses from the ERP, rent, grants...).
-- granularity M = monthly figure (dated the 1st), D = a day's figure.
CREATE TABLE IF NOT EXISTS line_actuals (
    id          BIGSERIAL PRIMARY KEY,
    code        TEXT NOT NULL,
    day         DATE NOT NULL,
    granularity CHAR(1) NOT NULL DEFAULT 'M' CHECK (granularity IN ('M', 'D')),
    amount      NUMERIC NOT NULL,
    source      TEXT NOT NULL DEFAULT 'MANUAL',
    note        TEXT,
    entered_by  TEXT,
    entered_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (code, day, granularity)
);

-- Month comments on the budget monitoring report.
CREATE TABLE IF NOT EXISTS line_comments (
    code        TEXT NOT NULL,
    month       DATE NOT NULL,
    comment     TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (code, month)
);

-- KPI register: one row per indicator on a departmental dashboard.
--   polarity  H = higher is better, L = lower is better
--   tolerance amber band: H -> actual >= tolerance x target, L -> actual <= target / tolerance
--   agg       how months / days add up: SUM (flows), AVG (rates, days), LAST (stocks, counts)
--   actual_source  AUTO:<key> (from billing data), BUDGET:<line codes> (budget line actuals),
--                  FORMULA:<expression>, or NULL (entered / imported)
--   target_source  BUDGET:<line codes>, FORMULA:<expression>, MODEL:<key>, or NULL (entered)
CREATE TABLE IF NOT EXISTS kpi_defs (
    code            TEXT PRIMARY KEY,
    dept            TEXT NOT NULL,
    section         TEXT,
    sort            INTEGER NOT NULL DEFAULT 0,
    ref             TEXT,
    name            TEXT NOT NULL,
    unit            TEXT,
    polarity        CHAR(1) NOT NULL DEFAULT 'H' CHECK (polarity IN ('H', 'L')),
    tolerance       NUMERIC NOT NULL DEFAULT 0.9,
    agg             TEXT NOT NULL DEFAULT 'SUM' CHECK (agg IN ('SUM', 'AVG', 'LAST')),
    phasing         TEXT NOT NULL DEFAULT 'calendar',
    actual_source   TEXT,
    target_source   TEXT,
    decimals        INTEGER,
    owner           TEXT,
    notes           TEXT,
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    headline        BOOLEAN NOT NULL DEFAULT FALSE
);

-- Monthly KPI targets. version_id ties a target to the budget version it belongs to, so a
-- mid-year revision can change targets from its effective month without losing the original.
CREATE TABLE IF NOT EXISTS kpi_targets (
    kpi_code    TEXT NOT NULL REFERENCES kpi_defs(code) ON DELETE CASCADE,
    month       DATE NOT NULL,
    version_id  INTEGER NOT NULL REFERENCES budget_versions(id) ON DELETE CASCADE,
    value       NUMERIC,
    PRIMARY KEY (kpi_code, month, version_id)
);

-- Entered / imported KPI actuals (monthly or daily). Automatic KPIs are computed on the fly;
-- an entered figure for a month replaces the automatic one.
CREATE TABLE IF NOT EXISTS kpi_actuals (
    kpi_code    TEXT NOT NULL REFERENCES kpi_defs(code) ON DELETE CASCADE,
    day         DATE NOT NULL,
    granularity CHAR(1) NOT NULL DEFAULT 'M' CHECK (granularity IN ('M', 'D')),
    value       NUMERIC,
    source      TEXT NOT NULL DEFAULT 'MANUAL',
    note        TEXT,
    entered_by  TEXT,
    entered_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (kpi_code, day, granularity)
);

-- Comments and actions per KPI and month (the "Comments" / "Actions" boxes of the KPI sheets).
CREATE TABLE IF NOT EXISTS kpi_notes (
    kpi_code    TEXT NOT NULL REFERENCES kpi_defs(code) ON DELETE CASCADE,
    month       DATE NOT NULL,
    comment     TEXT,
    action      TEXT,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (kpi_code, month)
);

-- Assumptions per financial year (collection model, adjustment target, tolerance, reporting month...).
CREATE TABLE IF NOT EXISTS perf_settings (
    fy      INTEGER PRIMARY KEY,
    data    JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- Opening balance sheet of a financial year.
CREATE TABLE IF NOT EXISTS bs_opening (
    fy      INTEGER NOT NULL,
    sort    INTEGER NOT NULL,
    grp     TEXT NOT NULL,
    name    TEXT NOT NULL,
    amount  NUMERIC NOT NULL DEFAULT 0,
    PRIMARY KEY (fy, name)
);

-- Loan repayments (interest and principal by month).
CREATE TABLE IF NOT EXISTS loan_schedule (
    month       DATE PRIMARY KEY,
    interest    NUMERIC NOT NULL DEFAULT 0,
    principal   NUMERIC NOT NULL DEFAULT 0
);

-- v3.1: sewer-only checks against last month and the sewer billing method register
ALTER TABLE validation_results ADD COLUMN IF NOT EXISTS register_method TEXT;
ALTER TABLE validation_results ADD COLUMN IF NOT EXISTS register_volume NUMERIC;
ALTER TABLE validation_results ADD COLUMN IF NOT EXISTS register_sewer NUMERIC;

-- v3.2: budget preparation - departments build their budgets item by item, Finance reviews,
-- management approves, and the approved submissions are consolidated into the company budget.
CREATE TABLE IF NOT EXISTS prep_cycles (
    id          SERIAL PRIMARY KEY,
    fy          INTEGER NOT NULL,                 -- the year being budgeted (2027 = FY 2027/28)
    name        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    deadline    DATE,
    guidelines  TEXT,
    assumptions JSONB NOT NULL DEFAULT '{}'::jsonb,
    version_id  INTEGER REFERENCES budget_versions(id) ON DELETE SET NULL,   -- the consolidated draft budget
    created_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Spending ceilings given to each department (OPEX = expense lines, CAPEX = capital lines).
CREATE TABLE IF NOT EXISTS prep_ceilings (
    cycle_id    INTEGER NOT NULL REFERENCES prep_cycles(id) ON DELETE CASCADE,
    dept        TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('OPEX', 'CAPEX')),
    amount      NUMERIC NOT NULL,
    PRIMARY KEY (cycle_id, dept, kind)
);

CREATE TABLE IF NOT EXISTS prep_submissions (
    id          SERIAL PRIMARY KEY,
    cycle_id    INTEGER NOT NULL REFERENCES prep_cycles(id) ON DELETE CASCADE,
    dept        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'DRAFT'
                CHECK (status IN ('DRAFT', 'SUBMITTED', 'RETURNED', 'REVIEWED', 'APPROVED')),
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (cycle_id, dept)
);

-- One costed item of a departmental budget: quantity x unit cost x times a year, spread over the months.
CREATE TABLE IF NOT EXISTS prep_items (
    id              SERIAL PRIMARY KEY,
    submission_id   INTEGER NOT NULL REFERENCES prep_submissions(id) ON DELETE CASCADE,
    line_code       TEXT NOT NULL,                -- budget line it rolls up to
    description     TEXT NOT NULL,
    site            TEXT,
    unit            TEXT,
    qty             NUMERIC NOT NULL DEFAULT 1,
    unit_cost       NUMERIC NOT NULL DEFAULT 0,
    times           NUMERIC NOT NULL DEFAULT 1,   -- times a year (12 = monthly)
    amount          NUMERIC NOT NULL DEFAULT 0,   -- qty x unit cost x times (or the custom months' total)
    phasing         TEXT NOT NULL DEFAULT 'even', -- even | calendar | quarterly | once | pattern | custom
    phase_month     INTEGER,                      -- 0..11 (Jul..Jun) for 'once'
    months          NUMERIC[] NOT NULL,
    finance_amount  NUMERIC,                      -- Finance's recommended amount (NULL = as proposed)
    finance_note    TEXT,
    priority        TEXT,
    funding         TEXT,
    impact          TEXT,
    justification   TEXT,
    procurement     BOOLEAN NOT NULL DEFAULT FALSE,
    sort            INTEGER NOT NULL DEFAULT 0,
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS prep_items_sub ON prep_items (submission_id);

CREATE TABLE IF NOT EXISTS prep_actions (
    id              BIGSERIAL PRIMARY KEY,
    submission_id   INTEGER NOT NULL REFERENCES prep_submissions(id) ON DELETE CASCADE,
    action          TEXT NOT NULL,
    from_status     TEXT,
    to_status       TEXT,
    comment         TEXT,
    acted_by        TEXT,
    acted_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_sales_period ON sales (period);

-- v3.4: general ledger (trial balance uploads from Dynamics 365 Business Central) and PSASB reporting
CREATE TABLE IF NOT EXISTS gl_accounts (
    account_no   TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    indent       INTEGER NOT NULL DEFAULT 0,
    kind         TEXT NOT NULL DEFAULT 'POSTING' CHECK (kind IN ('POSTING', 'TOTAL', 'HEADING')),
    class        TEXT NOT NULL CHECK (class IN ('INCOME', 'EXPENSE', 'ASSET', 'LIABILITY', 'EQUITY')),
    class_set    BOOLEAN NOT NULL DEFAULT FALSE,      -- set by hand (not from the code range rule)
    budget_line  TEXT,                                 -- budget line the account's actuals go to
    sort         INTEGER NOT NULL DEFAULT 0,
    first_seen   INTEGER,                              -- gl_uploads.id it first appeared in
    updated_by   TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gl_uploads (
    id           SERIAL PRIMARY KEY,
    filename     TEXT NOT NULL,
    format       TEXT NOT NULL,                       -- BC_TB | BC_TB_PERIOD | TEMPLATE
    fy           INTEGER NOT NULL,
    period_from  DATE NOT NULL,
    period_to    DATE NOT NULL,
    months       INTEGER[] NOT NULL,                  -- month indexes (0 = July) this upload sets
    basis        TEXT NOT NULL,                       -- MONTHLY | YTD_DIFF | YTD_SPLIT
    accounts     INTEGER NOT NULL DEFAULT 0,
    checks       JSONB NOT NULL DEFAULT '[]'::jsonb,
    uploaded_by  TEXT,
    uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    active       BOOLEAN NOT NULL DEFAULT TRUE
);

-- Net movement of each posting account per month (debit +, credit -), and the balance at the start of the year.
CREATE TABLE IF NOT EXISTS gl_net (
    fy          INTEGER NOT NULL,
    month       INTEGER NOT NULL CHECK (month BETWEEN 0 AND 11),
    account_no  TEXT NOT NULL,
    amount      NUMERIC NOT NULL,
    estimated   BOOLEAN NOT NULL DEFAULT FALSE,     -- split evenly from a multi-month upload
    upload_id   INTEGER REFERENCES gl_uploads(id) ON DELETE CASCADE,
    PRIMARY KEY (fy, month, account_no)
);
CREATE TABLE IF NOT EXISTS gl_opening (
    fy          INTEGER NOT NULL,
    account_no  TEXT NOT NULL,
    amount      NUMERIC NOT NULL,
    source      TEXT NOT NULL,                       -- UPLOAD | CARRIED (closing of the year before)
    upload_id   INTEGER REFERENCES gl_uploads(id) ON DELETE CASCADE,
    PRIMARY KEY (fy, account_no)
);

-- Adjusting journals (year-end / audit / reclassification) applied on top of the trial balance.
CREATE TABLE IF NOT EXISTS gl_journals (
    id          SERIAL PRIMARY KEY,
    fy          INTEGER NOT NULL,
    month       INTEGER NOT NULL CHECK (month BETWEEN 0 AND 11),
    reference   TEXT,
    description TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'ADJUSTMENT',  -- ADJUSTMENT | AUDIT | RECLASS
    status      TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'POSTED')),
    created_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS gl_journal_lines (
    journal_id  INTEGER NOT NULL REFERENCES gl_journals(id) ON DELETE CASCADE,
    line        INTEGER NOT NULL,
    account_no  TEXT NOT NULL,
    debit       NUMERIC NOT NULL DEFAULT 0,
    credit      NUMERIC NOT NULL DEFAULT 0,
    memo        TEXT,
    PRIMARY KEY (journal_id, line)
);

-- PSASB reporting templates, versioned: each issue of a template is a framework; its lines carry
-- stable keys so account mappings survive renumbered notes and reworded labels.
CREATE TABLE IF NOT EXISTS rf_frameworks (
    id           SERIAL PRIMARY KEY,
    code         TEXT UNIQUE NOT NULL,
    name         TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('ANNUAL', 'QUARTERLY')),
    from_fy      INTEGER NOT NULL,                    -- first financial year it applies to
    status       TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'RETIRED')),
    source_file  TEXT,
    based_on     INTEGER REFERENCES rf_frameworks(id) ON DELETE SET NULL,
    notes        TEXT,
    created_by   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rf_lines (
    framework_id INTEGER NOT NULL REFERENCES rf_frameworks(id) ON DELETE CASCADE,
    key          TEXT NOT NULL,                       -- stable, e.g. SOPL.OPERATING_REVENUE, N.OPERATING_REVENUE.WATER_SALES
    statement    TEXT NOT NULL,                       -- SOPL | SOFP | SOCF | BUDGET | NOTE
    label        TEXT NOT NULL,
    note_ref     TEXT,
    parent_key   TEXT,                                -- a note line's statement line
    kind         TEXT NOT NULL DEFAULT 'LINE' CHECK (kind IN ('HEADING', 'LINE', 'TOTAL')),
    nature       TEXT,                                -- INCOME | EXPENSE | ASSET | LIABILITY | EQUITY | CASH
    sort         INTEGER NOT NULL,
    change       TEXT,                                -- vs the framework it was based on: NEW | RENAMED | RENUMBERED
    PRIMARY KEY (framework_id, key)
);
-- Accounts to reporting lines. Mapped to keys, not to a framework, so a new template version keeps them.
CREATE TABLE IF NOT EXISTS rf_map (
    account_no  TEXT NOT NULL,
    line_key    TEXT NOT NULL,
    share       NUMERIC NOT NULL DEFAULT 1,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (account_no, line_key)
);

CREATE TABLE IF NOT EXISTS rf_formulas (framework_id INTEGER, key TEXT, formula TEXT, PRIMARY KEY (framework_id, key));
-- audited statement figures: balance-sheet lines at the end of the year, profit-or-loss lines for the year
CREATE TABLE IF NOT EXISTS rf_audited (
    fy          INTEGER NOT NULL,
    line_key    TEXT NOT NULL,
    amount      NUMERIC(16, 2) NOT NULL,
    source      TEXT,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fy, line_key)
);

-- v3.4.2: the parsed rows of each upload (reconciliation, re-apply after corrections)
ALTER TABLE gl_uploads ADD COLUMN IF NOT EXISTS parse_info JSONB;

-- v3.4.3: revenue reconciliation (billing system vs general ledger)
CREATE TABLE IF NOT EXISTS rev_source (
    fy          INTEGER NOT NULL,
    grp         TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'GL' CHECK (source IN ('GL', 'BILLING')),
    note        TEXT,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fy, grp)
);
CREATE TABLE IF NOT EXISTS rev_notes (
    fy          INTEGER NOT NULL,
    grp         TEXT NOT NULL,
    month       INTEGER NOT NULL,
    note        TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fy, grp, month)
);

-- ======================================================================================
-- v3.5 Customer information & billing (system of record)
-- ======================================================================================
CREATE TABLE IF NOT EXISTS cis_accounts (
    acc_no          TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    parent_acc      TEXT,
    legacy_acc      TEXT,
    status          TEXT NOT NULL DEFAULT 'ON',          -- ON, CONP, CA, DORMANT, NAWC, PENDING_PAYMENT, CANCELLED, TERMINATED, CHECK METER
    meter_role      TEXT NOT NULL DEFAULT 'NORMAL' CHECK (meter_role IN ('NORMAL', 'CHECK', 'MASTER')),
    meter_status    TEXT NOT NULL DEFAULT 'METERED',     -- METERED, UNMETERED
    meter_no        TEXT,
    meter_size      TEXT,
    meter_dials     INTEGER,
    service         TEXT,                                -- WATER_ONLY, SEWER_ONLY, WATER_AND_SEWER, EXHAUSTER
    category        TEXT,
    sub_category    TEXT,
    zone            TEXT,
    route           TEXT,
    households      NUMERIC,
    persons_per_hh  NUMERIC,
    meter_rent      NUMERIC NOT NULL DEFAULT 0,
    mobile          TEXT,
    mobile2         TEXT,
    email           TEXT,
    plot_no         TEXT,
    landmark        TEXT,
    latitude        NUMERIC,
    longitude       NUMERIC,
    sewer_disconnected BOOLEAN NOT NULL DEFAULT FALSE,
    water_disconnected BOOLEAN NOT NULL DEFAULT FALSE,
    created_on      DATE,                                -- account creation (first month seen when migrated)
    opening_balance NUMERIC NOT NULL DEFAULT 0,          -- balance brought forward at migration
    opening_date    DATE,
    last_reading    NUMERIC,                             -- latest accepted meter reading
    last_reading_date DATE,
    source          TEXT NOT NULL DEFAULT 'MIGRATED',
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_cis_acc_route ON cis_accounts (zone, route);
CREATE INDEX IF NOT EXISTS ix_cis_acc_meter ON cis_accounts (meter_no);

CREATE TABLE IF NOT EXISTS cis_account_changes (
    id      BIGSERIAL PRIMARY KEY,
    acc_no  TEXT NOT NULL,
    field   TEXT NOT NULL,
    old     TEXT,
    new     TEXT,
    reason  TEXT,
    by_user TEXT,
    at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_cis_changes ON cis_account_changes (acc_no, at DESC);

-- consumption history per account and month (migrated listings + bills issued here)
CREATE TABLE IF NOT EXISTS cis_history (
    acc_no      TEXT NOT NULL,
    period      DATE NOT NULL,
    prev_rdg    NUMERIC,
    cur_rdg     NUMERIC,
    consumption NUMERIC,
    kind        TEXT NOT NULL,                           -- ACTUAL, ESTIMATE, HOUSES, NONE
    source      TEXT NOT NULL DEFAULT 'LISTING',
    PRIMARY KEY (acc_no, period)
);

CREATE TABLE IF NOT EXISTS cis_settings (
    key        TEXT PRIMARY KEY,
    value      JSONB NOT NULL,
    updated_by TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cis_cycles (
    period      DATE PRIMARY KEY,
    status      TEXT NOT NULL DEFAULT 'READING',         -- READING, DRAFT, BILLED
    opened_by   TEXT,
    opened_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    drafted_by  TEXT,
    drafted_at  TIMESTAMPTZ,
    approved_by TEXT,
    approved_at TIMESTAMPTZ,
    tariff_id   INTEGER,
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS cis_readings (
    id            BIGSERIAL PRIMARY KEY,
    period        DATE NOT NULL,
    acc_no        TEXT NOT NULL,
    meter_no      TEXT,
    prev_rdg      NUMERIC,
    cur_rdg       NUMERIC,
    consumption   NUMERIC,
    rdg_date      DATE,
    reader        TEXT,
    source        TEXT NOT NULL DEFAULT 'FIELD',          -- FIELD, UPLOAD, OFFICE
    exception_code TEXT,                                   -- reader could not read: GATE_LOCKED, METER_COVERED ...
    note          TEXT,
    photo         TEXT,
    latitude      NUMERIC,
    longitude     NUMERIC,
    gps_accuracy  NUMERIC,
    captured_at   TIMESTAMPTZ,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    reader_confirmed BOOLEAN NOT NULL DEFAULT FALSE,       -- re-checked by the reader after a prompt
    expected      NUMERIC,
    low_limit     NUMERIC,
    high_limit    NUMERIC,
    basis_n       INTEGER,
    flags         TEXT[] NOT NULL DEFAULT '{}',
    severity      TEXT,                                    -- info, warn, error
    status        TEXT NOT NULL DEFAULT 'OK',              -- OK, FLAGGED, ACCEPTED, ESTIMATE, REREAD, SERVICE, CORRECTED, SUPERSEDED
    billed_m3     NUMERIC,
    decision_note TEXT,
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_cis_rdg ON cis_readings (period, acc_no);
CREATE INDEX IF NOT EXISTS ix_cis_rdg_status ON cis_readings (period, status);

CREATE TABLE IF NOT EXISTS cis_service_requests (
    id          BIGSERIAL PRIMARY KEY,
    acc_no      TEXT NOT NULL,
    meter_no    TEXT,
    reason      TEXT NOT NULL,                             -- METER_NOT_VISIBLE, STUCK, MISTY, BURIED, LEAKING, ...
    source      TEXT,                                      -- READING, OFFICE, CUSTOMER
    reading_id  BIGINT,
    status      TEXT NOT NULL DEFAULT 'QUEUED',            -- QUEUED, ASSIGNED, DONE, REPLACE, CANCELLED
    note        TEXT,
    created_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_by   TEXT,
    closed_at   TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS cis_bill_types (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    series      TEXT NOT NULL DEFAULT 'INV',
    default_amount NUMERIC,
    periodic    BOOLEAN NOT NULL DEFAULT FALSE,             -- part of the monthly bill (water, sewer, levy, meter rent)
    active      BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS cis_bill_drafts (
    period      DATE NOT NULL,
    acc_no      TEXT NOT NULL,
    basis       TEXT NOT NULL,                              -- ACTUAL, ESTIMATE, HOUSES, NONE
    reading_id  BIGINT,
    m3          NUMERIC,
    water       NUMERIC NOT NULL DEFAULT 0,
    sewer       NUMERIC NOT NULL DEFAULT 0,
    levy        NUMERIC NOT NULL DEFAULT 0,
    meter_rent  NUMERIC NOT NULL DEFAULT 0,
    total       NUMERIC NOT NULL DEFAULT 0,
    note        TEXT,
    PRIMARY KEY (period, acc_no)
);

CREATE TABLE IF NOT EXISTS cis_invoices (
    id          BIGSERIAL PRIMARY KEY,
    invoice_no  TEXT UNIQUE NOT NULL,
    acc_no      TEXT,
    customer    TEXT,                                       -- non-customer invoices (exhauster, tanker ...)
    period      DATE,
    inv_date    DATE NOT NULL DEFAULT current_date,
    kind        TEXT NOT NULL,                              -- PERIODIC, MANUAL
    amount      NUMERIC NOT NULL,
    status      TEXT NOT NULL DEFAULT 'ISSUED',             -- ISSUED, CANCEL_PENDING, CANCELLED
    basis       TEXT,
    m3          NUMERIC,
    reading_id  BIGINT,
    note        TEXT,
    created_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    cancel_reason TEXT,
    cancel_requested_by TEXT,
    cancel_requested_at TIMESTAMPTZ,
    cancelled_by TEXT,
    cancelled_at TIMESTAMPTZ,
    credit_note_no TEXT
);
CREATE INDEX IF NOT EXISTS ix_cis_inv_acc ON cis_invoices (acc_no, inv_date DESC);
CREATE INDEX IF NOT EXISTS ix_cis_inv_period ON cis_invoices (period, kind);

CREATE TABLE IF NOT EXISTS cis_invoice_lines (
    invoice_id  BIGINT NOT NULL REFERENCES cis_invoices(id) ON DELETE CASCADE,
    line        INTEGER NOT NULL,
    bill_type   TEXT NOT NULL,
    description TEXT,
    qty         NUMERIC NOT NULL DEFAULT 1,
    rate        NUMERIC,
    amount      NUMERIC NOT NULL,
    PRIMARY KEY (invoice_id, line)
);

CREATE TABLE IF NOT EXISTS cis_audit (
    id      BIGSERIAL PRIMARY KEY,
    entity  TEXT NOT NULL,                                  -- invoice, reading, cycle, account, settings
    ref     TEXT NOT NULL,
    action  TEXT NOT NULL,
    detail  JSONB,
    by_user TEXT,
    at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_cis_audit ON cis_audit (entity, ref, at DESC);

ALTER TABLE cis_service_requests ADD COLUMN IF NOT EXISTS assigned_to TEXT;
ALTER TABLE cis_service_requests ADD COLUMN IF NOT EXISTS outcome TEXT;
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS assessed_m3 NUMERIC;   -- sewer-only connections: volume billed each month

-- ---------------------------------------------------------------- v3.6 sign-in, profiles (roles), rights, audit trail
CREATE TABLE IF NOT EXISTS sys_profiles (
    id          SERIAL PRIMARY KEY,
    name        TEXT UNIQUE NOT NULL,
    description TEXT,
    rights      JSONB NOT NULL DEFAULT '{}'::jsonb,      -- {module: ["view","add","edit","delete","approve"]}
    builtin     BOOLEAN NOT NULL DEFAULT FALSE,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sys_users (
    id           SERIAL PRIMARY KEY,
    username     TEXT UNIQUE NOT NULL,
    full_name    TEXT NOT NULL,
    email        TEXT,
    phone        TEXT,
    staff_no     TEXT,
    profile_id   INTEGER REFERENCES sys_profiles(id),
    zones        TEXT[],                                  -- optional: zones the user works in (field staff)
    active       BOOLEAN NOT NULL DEFAULT TRUE,
    must_change  BOOLEAN NOT NULL DEFAULT TRUE,
    pw_hash      TEXT NOT NULL,
    pw_changed   TIMESTAMPTZ,
    failed       INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    last_login   TIMESTAMPTZ,
    created_by   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sys_sessions (
    id         BIGSERIAL PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    user_id    INTEGER NOT NULL REFERENCES sys_users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    idle_hours INTEGER NOT NULL DEFAULT 12,
    ip         TEXT,
    user_agent TEXT,
    revoked    BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS sys_audit (
    id        BIGSERIAL PRIMARY KEY,
    at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id   INTEGER,
    username  TEXT,
    action    TEXT NOT NULL,              -- LOGIN, LOGIN_FAILED, LOGOUT, VIEW, ADD, EDIT, DELETE, APPROVE, EXPORT, PAGE, DENIED
    module    TEXT,
    method    TEXT,
    path      TEXT,
    query     TEXT,
    status    INTEGER,
    ms        INTEGER,
    ip        TEXT,
    user_agent TEXT,
    detail    TEXT
);
CREATE INDEX IF NOT EXISTS ix_sys_audit_at ON sys_audit (at DESC);
CREATE INDEX IF NOT EXISTS ix_sys_audit_user ON sys_audit (username, at DESC);
CREATE INDEX IF NOT EXISTS ix_sys_audit_module ON sys_audit (module, at DESC);

-- ---------------------------------------------------------------- v3.6 field operations, customer service, revenue protection
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS meter_installed_on DATE;     -- after a meter change the next reading starts from the new meter
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS carry_m3 NUMERIC;            -- unbilled m3 on a removed meter, added to the next bill
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS id_no TEXT;
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS application_id BIGINT;
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS closed_on DATE;

CREATE TABLE IF NOT EXISTS cis_meter_stock (
    serial      TEXT PRIMARY KEY,
    make        TEXT,
    model       TEXT,
    size        TEXT,
    dials       INTEGER,
    status      TEXT NOT NULL DEFAULT 'IN_STORE',        -- IN_STORE, ISSUED, INSTALLED, FAULTY, RETIRED
    batch       TEXT,
    received_on DATE,
    received_by TEXT,
    job_id      BIGINT,
    acc_no      TEXT,
    note        TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cis_meter_jobs (
    id              BIGSERIAL PRIMARY KEY,
    job_no          TEXT UNIQUE NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'REPLACEMENT',  -- REPLACEMENT, NEW_CONNECTION, RELOCATION
    acc_no          TEXT,
    application_id  BIGINT,
    service_request_id BIGINT,
    reason          TEXT,
    priority        TEXT NOT NULL DEFAULT 'NORMAL',
    status          TEXT NOT NULL DEFAULT 'REQUESTED',    -- REQUESTED, APPROVED, ISSUED, ASSIGNED, INSTALLED, REJECTED, CANCELLED
    old_meter_no    TEXT,
    old_last_reading NUMERIC,
    requested_by    TEXT, requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by     TEXT, approved_at TIMESTAMPTZ, decision_note TEXT,
    new_meter_no    TEXT, issued_by TEXT, issued_at TIMESTAMPTZ,
    technician      TEXT, scheduled_for DATE, assigned_by TEXT, assigned_at TIMESTAMPTZ,
    old_final_reading NUMERIC, initial_reading NUMERIC,
    latitude NUMERIC, longitude NUMERIC, gps_accuracy NUMERIC,
    photo_install   TEXT, photo_marking TEXT, photo_old TEXT,
    installed_by    TEXT, installed_at TIMESTAMPTZ, install_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_meter_jobs_status ON cis_meter_jobs (status);

CREATE TABLE IF NOT EXISTS cis_leads (
    id BIGSERIAL PRIMARY KEY, lead_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL, phone TEXT, email TEXT, location TEXT, zone TEXT, plot_no TEXT,
    latitude NUMERIC, longitude NUMERIC,
    source TEXT, campaign TEXT, interest TEXT, status TEXT NOT NULL DEFAULT 'NEW',   -- NEW, CONTACTED, APPLIED, LOST
    assigned_to TEXT, follow_up DATE, note TEXT, application_id BIGINT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cis_applications (
    id BIGSERIAL PRIMARY KEY, app_no TEXT UNIQUE NOT NULL, lead_id BIGINT,
    name TEXT NOT NULL, id_no TEXT, kra_pin TEXT, phone TEXT, email TEXT,
    plot_no TEXT, landmark TEXT, zone TEXT, route TEXT, category TEXT, service TEXT, households INTEGER,
    latitude NUMERIC, longitude NUMERIC,
    status TEXT NOT NULL DEFAULT 'SUBMITTED',  -- SUBMITTED, SURVEYED, QUOTED, PAID, APPROVED, INSTALLING, ACTIVE, REJECTED, CANCELLED
    feasible BOOLEAN, distance_m NUMERIC, pipe_size TEXT, survey_note TEXT, survey_by TEXT, survey_at TIMESTAMPTZ,
    quote JSONB, quote_amount NUMERIC, quote_invoice_no TEXT, quoted_by TEXT, quoted_at TIMESTAMPTZ,
    acc_no TEXT, approved_by TEXT, approved_at TIMESTAMPTZ, decision_note TEXT, job_id BIGINT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cis_payments (
    id BIGSERIAL PRIMARY KEY, receipt_no TEXT UNIQUE NOT NULL,
    acc_no TEXT, application_id BIGINT, payer TEXT, phone TEXT,
    amount NUMERIC NOT NULL, method TEXT NOT NULL, reference TEXT, paid_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    status TEXT NOT NULL DEFAULT 'POSTED',     -- POSTED, REVERSED
    note TEXT, received_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reversed_by TEXT, reversed_at TIMESTAMPTZ, reversal_reason TEXT, request_id BIGINT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cis_payments_ref ON cis_payments (method, reference) WHERE reference IS NOT NULL AND status='POSTED';
CREATE INDEX IF NOT EXISTS ix_cis_payments_acc ON cis_payments (acc_no);
CREATE TABLE IF NOT EXISTS cis_terminations (
    id BIGSERIAL PRIMARY KEY, term_no TEXT UNIQUE NOT NULL, acc_no TEXT NOT NULL, reason TEXT,
    final_reading NUMERIC, final_invoice_no TEXT, deposit_held NUMERIC, balance_at_close NUMERIC, refund_due NUMERIC,
    status TEXT NOT NULL DEFAULT 'REQUESTED',  -- REQUESTED, APPROVED, CLOSED, REJECTED
    requested_by TEXT, requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by TEXT, approved_at TIMESTAMPTZ, decision_note TEXT, refund_id BIGINT, closed_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS cis_refunds (
    id BIGSERIAL PRIMARY KEY, refund_no TEXT UNIQUE NOT NULL, acc_no TEXT, termination_id BIGINT,
    reason TEXT NOT NULL, amount NUMERIC NOT NULL, payee TEXT, method TEXT, pay_to TEXT,
    status TEXT NOT NULL DEFAULT 'REQUESTED',  -- REQUESTED, APPROVED, PAID, REJECTED
    requested_by TEXT, requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by TEXT, approved_at TIMESTAMPTZ, decision_note TEXT,
    paid_by TEXT, paid_at TIMESTAMPTZ, paid_ref TEXT
);
CREATE TABLE IF NOT EXISTS cis_disconnections (
    id BIGSERIAL PRIMARY KEY, order_no TEXT UNIQUE NOT NULL, acc_no TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT 'ARREARS', balance NUMERIC, months_arrears NUMERIC,
    status TEXT NOT NULL DEFAULT 'NOTICE',   -- NOTICE, ORDERED, DISCONNECTED, RECONNECT, RECONNECTED, CANCELLED
    notice_at TIMESTAMPTZ, notice_due DATE,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by TEXT, approved_at TIMESTAMPTZ, assigned_to TEXT,
    disconnected_by TEXT, disconnected_at TIMESTAMPTZ, method TEXT, reading NUMERIC,
    latitude NUMERIC, longitude NUMERIC, photo TEXT, field_note TEXT,
    reconnect_requested_by TEXT, reconnect_requested_at TIMESTAMPTZ, reconnection_invoice_no TEXT,
    reconnected_by TEXT, reconnected_at TIMESTAMPTZ, reconnect_photo TEXT,
    cancelled_by TEXT, cancel_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_disc_status ON cis_disconnections (status);
CREATE TABLE IF NOT EXISTS cis_debt_actions (
    id BIGSERIAL PRIMARY KEY, acc_no TEXT NOT NULL, kind TEXT NOT NULL, message TEXT, amount NUMERIC,
    outcome TEXT, note TEXT, by_user TEXT, at TIMESTAMPTZ NOT NULL DEFAULT now(), campaign TEXT
);
CREATE INDEX IF NOT EXISTS ix_debt_actions_acc ON cis_debt_actions (acc_no, at DESC);
CREATE TABLE IF NOT EXISTS cis_promises (
    id BIGSERIAL PRIMARY KEY, acc_no TEXT NOT NULL, amount NUMERIC NOT NULL, due_date DATE NOT NULL, made_via TEXT,
    status TEXT NOT NULL DEFAULT 'OPEN', paid_amount NUMERIC, created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    checked_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS cis_payment_plans (
    id BIGSERIAL PRIMARY KEY, plan_no TEXT UNIQUE NOT NULL, acc_no TEXT NOT NULL, arrears NUMERIC NOT NULL,
    down_payment NUMERIC NOT NULL DEFAULT 0, installments INTEGER NOT NULL, installment NUMERIC NOT NULL, start_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',  -- PENDING, ACTIVE, COMPLETED, DEFAULTED, CANCELLED
    note TEXT, created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), approved_by TEXT, approved_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS cis_plan_installments (
    plan_id BIGINT NOT NULL REFERENCES cis_payment_plans(id) ON DELETE CASCADE, n INTEGER NOT NULL, due_date DATE NOT NULL,
    amount NUMERIC NOT NULL, paid NUMERIC NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'DUE', PRIMARY KEY (plan_id, n)
);
CREATE TABLE IF NOT EXISTS cis_payment_requests (
    id BIGSERIAL PRIMARY KEY, acc_no TEXT NOT NULL, phone TEXT NOT NULL, amount NUMERIC NOT NULL, kind TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',   -- PENDING, SENT, PAID, FAILED, CANCELLED, SIMULATED
    checkout_id TEXT, result TEXT, created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS cis_sms_outbox (
    id BIGSERIAL PRIMARY KEY, to_phone TEXT NOT NULL, message TEXT NOT NULL, acc_no TEXT, kind TEXT,
    status TEXT NOT NULL DEFAULT 'QUEUED',   -- QUEUED, SENT, FAILED, NOT_CONFIGURED
    provider_ref TEXT, error TEXT, created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ
);

-- ---------------------------------------------------------------- v3.7 customer management: schemes, requests, documents, connections v2, store, portal
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS scheme TEXT;
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS kra_pin TEXT;
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS id_type TEXT;

CREATE TABLE IF NOT EXISTS cis_schemes (
    id          SERIAL PRIMARY KEY,
    scheme      TEXT NOT NULL,
    zone        TEXT NOT NULL,
    route       TEXT NOT NULL,
    description TEXT,
    reader      TEXT,                      -- default meter reader for the route
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (scheme, zone, route)
);

CREATE TABLE IF NOT EXISTS cis_documents (
    id           BIGSERIAL PRIMARY KEY,
    owner_type   TEXT NOT NULL,            -- APPLICATION, REQUEST, ACCOUNT
    owner_ref    TEXT NOT NULL,
    kind         TEXT NOT NULL,            -- ID, KRA_PIN, TITLE_DEED, ALLOTMENT_LETTER, SALE_AGREEMENT, LEASE, POLICE_ABSTRACT, PHOTO, OTHER
    filename     TEXT,
    stored       TEXT NOT NULL,
    mime         TEXT,
    size         INTEGER,
    uploaded_by  TEXT,
    at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_docs_owner ON cis_documents (owner_type, owner_ref);

CREATE TABLE IF NOT EXISTS cis_requests (
    id             BIGSERIAL PRIMARY KEY,
    ref            TEXT UNIQUE NOT NULL,
    kind           TEXT NOT NULL,          -- COMPLAINT, DETAILS_UPDATE, CLOSURE, INCIDENT, ADD_SERVICE, TARIFF_REVIEW
    category       TEXT,
    acc_no         TEXT,
    portal_user_id INTEGER,
    channel        TEXT NOT NULL DEFAULT 'WALK_IN',
    subject        TEXT,
    description    TEXT,
    details        JSONB NOT NULL DEFAULT '{}'::jsonb,
    status         TEXT NOT NULL DEFAULT 'OPEN',   -- OPEN, IN_PROGRESS, AWAITING_APPROVAL, DONE, REJECTED, CANCELLED
    priority       TEXT NOT NULL DEFAULT 'NORMAL',
    assigned_to    TEXT,
    due_at         TIMESTAMPTZ,
    resolution     TEXT,
    outcome        JSONB,
    created_by     TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_requests_status ON cis_requests (status, kind);
CREATE INDEX IF NOT EXISTS ix_requests_acc ON cis_requests (acc_no);
CREATE TABLE IF NOT EXISTS cis_request_notes (
    id          BIGSERIAL PRIMARY KEY,
    request_id  BIGINT NOT NULL REFERENCES cis_requests(id) ON DELETE CASCADE,
    by_user     TEXT,
    from_customer BOOLEAN NOT NULL DEFAULT FALSE,
    internal    BOOLEAN NOT NULL DEFAULT FALSE,
    note        TEXT NOT NULL,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cis_approvals (
    id        BIGSERIAL PRIMARY KEY,
    entity    TEXT NOT NULL,
    ref       TEXT NOT NULL,
    level     INTEGER NOT NULL,
    decision  TEXT NOT NULL,              -- APPROVED, REJECTED
    by_user   TEXT NOT NULL,
    note      TEXT,
    at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_approvals_ref ON cis_approvals (entity, ref);

ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS source TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS portal_user_id INTEGER;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS scheme TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS ownership TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS surveyor TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS survey_assigned_by TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS survey_assigned_at TIMESTAMPTZ;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS survey JSONB;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS bom JSONB;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS finance_materials BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS finance_months INTEGER;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS upfront_amount NUMERIC;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS approvals_needed INTEGER;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS invoice_no TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS requisition_id BIGINT;

ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS plan_type TEXT NOT NULL DEFAULT 'ARREARS';
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS application_id BIGINT;
ALTER TABLE cis_plan_installments ADD COLUMN IF NOT EXISTS invoice_no TEXT;

CREATE TABLE IF NOT EXISTS cis_materials (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    unit          TEXT NOT NULL DEFAULT 'pc',
    unit_price    NUMERIC NOT NULL DEFAULT 0,
    stock_qty     NUMERIC NOT NULL DEFAULT 0,
    reorder_level NUMERIC NOT NULL DEFAULT 0,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS cis_store_requisitions (
    id             BIGSERIAL PRIMARY KEY,
    req_no         TEXT UNIQUE NOT NULL,
    job_id         BIGINT,
    application_id BIGINT,
    acc_no         TEXT,
    status         TEXT NOT NULL DEFAULT 'RAISED',   -- RAISED, ISSUED, CANCELLED
    raised_by      TEXT, raised_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_by      TEXT, issued_at TIMESTAMPTZ, issued_to TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS cis_store_lines (
    req_id      BIGINT NOT NULL REFERENCES cis_store_requisitions(id) ON DELETE CASCADE,
    line        INTEGER NOT NULL,
    item        TEXT NOT NULL,        -- material code, or METER
    description TEXT,
    unit        TEXT,
    qty         NUMERIC NOT NULL,
    issued_qty  NUMERIC NOT NULL DEFAULT 0,
    serial      TEXT,
    PRIMARY KEY (req_id, line)
);
CREATE TABLE IF NOT EXISTS cis_store_moves (
    id BIGSERIAL PRIMARY KEY, code TEXT NOT NULL, qty NUMERIC NOT NULL, kind TEXT NOT NULL, ref TEXT, by_user TEXT,
    at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS portal_users (
    id           SERIAL PRIMARY KEY,
    phone        TEXT UNIQUE NOT NULL,
    name         TEXT NOT NULL,
    email        TEXT,
    id_no        TEXT,
    pw_hash      TEXT NOT NULL,
    verified     BOOLEAN NOT NULL DEFAULT FALSE,
    active       BOOLEAN NOT NULL DEFAULT TRUE,
    failed       INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    last_login   TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS portal_otps (
    id BIGSERIAL PRIMARY KEY, phone TEXT NOT NULL, purpose TEXT NOT NULL, code_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL, used BOOLEAN NOT NULL DEFAULT FALSE, attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS portal_sessions (
    id BIGSERIAL PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, user_id INTEGER NOT NULL REFERENCES portal_users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), last_seen TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL,
    revoked BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS portal_accounts (
    user_id   INTEGER NOT NULL REFERENCES portal_users(id) ON DELETE CASCADE,
    acc_no    TEXT NOT NULL,
    status    TEXT NOT NULL DEFAULT 'PENDING',   -- LINKED, PENDING, REJECTED
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by TEXT, decided_at TIMESTAMPTZ,
    PRIMARY KEY (user_id, acc_no)
);

-- ---------------------------------------------------------------- v3.7.1 reference data under Settings: account statuses and service types
CREATE TABLE IF NOT EXISTS cfg_statuses (
    code              TEXT PRIMARY KEY,
    label             TEXT NOT NULL,
    grp               TEXT NOT NULL,                 -- ACTIVE, PENDING, CHECK, DISCONNECTED, DORMANT, CLOSED, OTHER
    aliases           TEXT[] NOT NULL DEFAULT '{}',  -- other spellings found in uploaded files
    active_connection BOOLEAN NOT NULL DEFAULT FALSE, -- counted as an active connection (reports, WASREB, dashboard)
    billed            BOOLEAN NOT NULL DEFAULT FALSE, -- billed every month (billing run, pre-billing checks)
    read_meter        BOOLEAN NOT NULL DEFAULT FALSE, -- meter read every month
    pursue_debt       BOOLEAN NOT NULL DEFAULT FALSE, -- arrears chased (otherwise recovery / write-off review)
    sort              INTEGER NOT NULL DEFAULT 100,
    note              TEXT
);
CREATE TABLE IF NOT EXISTS cfg_services (
    code        TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    aliases     TEXT[] NOT NULL DEFAULT '{}',
    water       BOOLEAN NOT NULL DEFAULT FALSE,
    sewer       BOOLEAN NOT NULL DEFAULT FALSE,
    metered     BOOLEAN NOT NULL DEFAULT TRUE,     -- read every month (otherwise billed on an assessed volume / houses)
    billing_run BOOLEAN NOT NULL DEFAULT TRUE,     -- billed by the monthly billing run
    sort        INTEGER NOT NULL DEFAULT 100,
    note        TEXT
);

-- v3.8: registration and approval fields matching the survey forms
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS opening_reason TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS accounts_requested INTEGER;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS gender TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS postal_address TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS landlord_name TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS landlord_phone TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS survey_type TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS survey_fee NUMERIC;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS reason TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS fee_overrides JSONB;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS returned_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cis_approvals ADD COLUMN IF NOT EXISTS changes JSONB;

-- v3.9: payment exceptions (unmatched / failed payments needing manual reconciliation) and receipt transfers
CREATE TABLE IF NOT EXISTS cis_payment_exceptions (
    id BIGSERIAL PRIMARY KEY, exc_no TEXT UNIQUE NOT NULL,
    source TEXT NOT NULL,                 -- MPESA_PAYBILL, MPESA_PROMPT, BANK, CHEQUE, OTHER
    method TEXT NOT NULL,                 -- MPESA, BANK, CHEQUE, EFT, CASH
    trans_ref TEXT, amount NUMERIC NOT NULL, paid_at TIMESTAMPTZ, payer TEXT, phone TEXT, bill_ref TEXT,
    reason TEXT NOT NULL,                 -- UNKNOWN_ACCOUNT, CLOSED_ACCOUNT, RECEIPT_FAILED, UNIDENTIFIED, OTHER
    detail TEXT, raw JSONB,
    status TEXT NOT NULL DEFAULT 'OPEN',  -- OPEN, PROPOSED, RESOLVED, REFUND, CLOSED
    proposed_acc TEXT, proposed_app_id BIGINT, proposed_by TEXT, proposed_at TIMESTAMPTZ, proposal_note TEXT,
    resolved_by TEXT, resolved_at TIMESTAMPTZ, receipt_no TEXT, refund_no TEXT, close_note TEXT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cis_payexc_ref ON cis_payment_exceptions (method, trans_ref) WHERE trans_ref IS NOT NULL;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS transferred_to TEXT;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS exception_id BIGINT;

-- v3.10: manual readings (method, bill type) and cancelled readings
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS method TEXT;          -- ACTUAL, ESTIMATE (not read, reason given), AVERAGE (billed on average by the office)
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS bill_type TEXT NOT NULL DEFAULT 'MONTHLY';   -- MONTHLY, FINAL
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS cancelled_by TEXT;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMPTZ;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS cancel_reason TEXT;

-- ---------------------------------------------------------------- v3.11 customer account view (360), recurring bills, messaging
-- indexes for the account view (every tab reads by account number)
CREATE INDEX IF NOT EXISTS ix_cis_rdg_acc ON cis_readings (acc_no, period DESC);
CREATE INDEX IF NOT EXISTS ix_disc_acc ON cis_disconnections (acc_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_sms_acc ON cis_sms_outbox (acc_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_promises_acc ON cis_promises (acc_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_plans_acc ON cis_payment_plans (acc_no);
CREATE INDEX IF NOT EXISTS ix_meter_jobs_acc ON cis_meter_jobs (acc_no);
CREATE INDEX IF NOT EXISTS ix_terminations_acc ON cis_terminations (acc_no);
CREATE INDEX IF NOT EXISTS ix_cis_audit_acc ON cis_audit ((detail->>'acc_no'), at DESC);
CREATE INDEX IF NOT EXISTS ix_sys_audit_path ON sys_audit (path text_pattern_ops, at DESC);
CREATE INDEX IF NOT EXISTS ix_cis_acc_mobile ON cis_accounts (mobile);
CREATE INDEX IF NOT EXISTS ix_cis_acc_meter ON cis_accounts (meter_no);

-- charges billed every month on top of water, and where they came from
CREATE TABLE IF NOT EXISTS cis_recurring_bills (
    id BIGSERIAL PRIMARY KEY,
    acc_no TEXT NOT NULL,
    code TEXT NOT NULL,                    -- SEWER, METER_RENT, or a bill type code for a fixed monthly charge
    description TEXT NOT NULL,
    basis TEXT NOT NULL,                   -- SERVICE (sewer: % of water from the tariff), ACCOUNT (meter rent), FIXED
    amount NUMERIC,                        -- FIXED / ACCOUNT: KES per month
    percent NUMERIC,                       -- SERVICE: % of the water volume (for display; the tariff decides)
    active BOOLEAN NOT NULL DEFAULT TRUE,
    start_period DATE, end_period DATE,
    source_type TEXT NOT NULL,             -- MIGRATION, ADD_SERVICE, APPLICATION, ACCOUNT_CHANGE, MANUAL
    source_ref TEXT,
    note TEXT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    changed_by TEXT, changed_at TIMESTAMPTZ, change_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_recurring_acc_code ON cis_recurring_bills (acc_no, code);
ALTER TABLE cis_bill_drafts ADD COLUMN IF NOT EXISTS others NUMERIC NOT NULL DEFAULT 0;
ALTER TABLE cis_bill_drafts ADD COLUMN IF NOT EXISTS extras JSONB;

-- every message sent to a customer (SMS also stays in cis_sms_outbox for the SMS sender)
CREATE TABLE IF NOT EXISTS cis_messages (
    id BIGSERIAL PRIMARY KEY, acc_no TEXT, channel TEXT NOT NULL,     -- SMS, WHATSAPP, EMAIL, APP
    to_addr TEXT, subject TEXT, body TEXT NOT NULL, doc_kind TEXT, doc_ref TEXT, link TEXT,
    status TEXT NOT NULL DEFAULT 'QUEUED',   -- QUEUED, SENT, FAILED, NOT_CONFIGURED, MANUAL
    provider_ref TEXT, error TEXT, created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_messages_acc ON cis_messages (acc_no, created_at DESC);

-- customer mobile app (iPhone / Android): devices for push and the in-app inbox
CREATE TABLE IF NOT EXISTS portal_devices (
    id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, token TEXT NOT NULL UNIQUE, platform TEXT, app_version TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), last_seen TIMESTAMPTZ, active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS portal_notifications (
    id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, acc_no TEXT, title TEXT NOT NULL, body TEXT, link TEXT,
    message_id BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), read_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_portal_notif_user ON portal_notifications (user_id, created_at DESC);

-- v3.12: repairs at customer premises with the materials used (recorded by plumbers on the phone app)
CREATE TABLE IF NOT EXISTS cis_repairs (
    id BIGSERIAL PRIMARY KEY, repair_no TEXT UNIQUE NOT NULL,
    acc_no TEXT NOT NULL, request_ref TEXT,
    plumber TEXT NOT NULL, work_done TEXT NOT NULL,
    chargeable BOOLEAN NOT NULL DEFAULT TRUE,       -- the plumber's view: customer side (charge) or utility side
    lines JSONB NOT NULL DEFAULT '[]'::jsonb,       -- [{code, name, unit, qty, unit_price, amount}]
    total NUMERIC NOT NULL DEFAULT 0,
    photos JSONB NOT NULL DEFAULT '[]'::jsonb,
    latitude NUMERIC, longitude NUMERIC, gps_accuracy NUMERIC,
    status TEXT NOT NULL DEFAULT 'SUBMITTED',       -- SUBMITTED, CHARGED, NOT_CHARGED, REJECTED
    decided_by TEXT, decided_at TIMESTAMPTZ, decision_note TEXT, invoice_no TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_repairs_acc ON cis_repairs (acc_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_repairs_status ON cis_repairs (status);

-- v3.13: marketing & CRM link, new connection documents (owner / tenant), stages, water & sewer approvals, sewer works, sewer billing basis
CREATE TABLE IF NOT EXISTS cis_campaigns (
    id BIGSERIAL PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    channel TEXT,                 -- DOOR_TO_DOOR, SMS, RADIO, SOCIAL, ROADSHOW, BAROZA, REFERRAL, DEVELOPER, OTHER
    target_service TEXT, zones TEXT[], start_date DATE, end_date DATE,
    budget NUMERIC, target_leads INTEGER, target_connections INTEGER, offer TEXT,
    status TEXT NOT NULL DEFAULT 'PLANNED',        -- PLANNED, RUNNING, PAUSED, CLOSED
    crm_id TEXT, note TEXT, created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS campaign_id BIGINT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS crm_id TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS service TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS category TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS segment TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS households INTEGER;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS lost_reason TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS last_contact TIMESTAMPTZ;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
CREATE UNIQUE INDEX IF NOT EXISTS ux_leads_crm ON cis_leads (crm_id) WHERE crm_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_leads_status ON cis_leads (status);
CREATE TABLE IF NOT EXISTS cis_lead_activities (
    id BIGSERIAL PRIMARY KEY, lead_id BIGINT NOT NULL, kind TEXT NOT NULL,   -- CALL, SMS, VISIT, MEETING, NOTE, STATUS
    outcome TEXT, note TEXT, next_date DATE, by_user TEXT, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_lead_act ON cis_lead_activities (lead_id, at DESC);
-- events for the CRM (outbox): sent to the CRM webhook when configured, kept for the CRM to pull otherwise
CREATE TABLE IF NOT EXISTS cis_crm_events (
    id BIGSERIAL PRIMARY KEY, event TEXT NOT NULL, entity TEXT NOT NULL, ref TEXT NOT NULL, payload JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',      -- PENDING, SENT, FAILED
    attempts INTEGER NOT NULL DEFAULT 0, error TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_crm_events ON cis_crm_events (status, id);

ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS pay_tag TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_app_pay_tag ON cis_applications (pay_tag) WHERE pay_tag IS NOT NULL;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS campaign_id BIGINT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS crm_id TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS applicant_type TEXT;        -- OWNER, TENANT, COMPANY
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS ownership_doc TEXT;         -- TITLE_DEED, SALE_AGREEMENT, ALLOTMENT_LETTER
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS landlord_id_no TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS landlord_kra_pin TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS landlord_email TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS same_as_landlord BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS tenant_kra_pin TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS sewer_basis TEXT;           -- WATER_METER, HOUSES, AVERAGE, OWN_METER, BOREHOLE
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS sewer_houses INTEGER;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS sewer_avg_m3 NUMERIC;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS sewer_source_acc TEXT;      -- borehole / own meter account or permit number
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS sewer_job_id BIGINT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS sewer_survey JSONB;
ALTER TABLE cis_approvals ADD COLUMN IF NOT EXISTS component TEXT;                 -- WATER, SEWER (new connections)
UPDATE cis_applications SET pay_tag = app_no WHERE pay_tag IS NULL;

CREATE TABLE IF NOT EXISTS cis_sewer_jobs (
    id BIGSERIAL PRIMARY KEY, job_no TEXT UNIQUE NOT NULL, application_id BIGINT, acc_no TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',      -- PENDING, ASSIGNED, INSTALLED, CANCELLED
    crew TEXT, assigned_by TEXT, assigned_at TIMESTAMPTZ, due_date DATE,
    installed_by TEXT, installed_at TIMESTAMPTZ, connection_point TEXT, manhole_no TEXT, pipe_size TEXT, pipe_length_m NUMERIC,
    inspection_chamber BOOLEAN, invert_depth_m NUMERIC, tested BOOLEAN, notes TEXT,
    photos JSONB NOT NULL DEFAULT '[]'::jsonb, latitude NUMERIC, longitude NUMERIC,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_sewer_jobs_status ON cis_sewer_jobs (status);

ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS sewer_basis TEXT;
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS sewer_source_acc TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS acc_no TEXT;

-- v3.14: tariff charges (gazetted schedule kept in each tariff version), bill type cost centres, charge on each invoice line
ALTER TABLE cis_bill_types ADD COLUMN IF NOT EXISTS cost_centre TEXT;     -- WATER, SEWER, LEVY, OTHER (gazette condition vi / vii)
ALTER TABLE cis_bill_types ADD COLUMN IF NOT EXISTS gl_code TEXT;
ALTER TABLE cis_bill_types ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE cis_bill_types ADD COLUMN IF NOT EXISTS needs_reason BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_invoice_lines ADD COLUMN IF NOT EXISTS charge_code TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS deposit_class TEXT;     -- tariff deposit charge code (customer class + volume)

-- v3.15: applications linked to an existing account (additional connection on the plot, change of ownership, re-opening),
-- and the data-protection archive of a previous owner's personal data (kept 90 days, then deleted)
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS purpose TEXT;            -- NEW, ADDITIONAL, OWNERSHIP, REOPEN
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS existing_acc_no TEXT;
ALTER TABLE cis_applications ADD COLUMN IF NOT EXISTS existing_service TEXT;
CREATE TABLE IF NOT EXISTS cis_data_archive (
    id BIGSERIAL PRIMARY KEY, arc_no TEXT UNIQUE NOT NULL,
    acc_no TEXT NOT NULL, reason TEXT NOT NULL,              -- OWNERSHIP_CHANGE
    source_ref TEXT,                                          -- the request / application that replaced the data
    data JSONB, documents INTEGER NOT NULL DEFAULT 0,
    archived_by TEXT, archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    purge_after DATE NOT NULL, purged_at TIMESTAMPTZ, purged_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_archive_due ON cis_data_archive (purge_after) WHERE purged_at IS NULL;

-- v3.16: account adjustments (credit / debit notes) with line items by bill type
CREATE TABLE IF NOT EXISTS cis_adjustments (
    id BIGSERIAL PRIMARY KEY, adj_no TEXT UNIQUE NOT NULL,       -- ADJ2026-00001 while pending
    doc_no TEXT,                                                -- CN00000001 / DN00000001 once approved
    acc_no TEXT NOT NULL, kind TEXT NOT NULL,                   -- CREDIT (reduces what is owed), DEBIT (adds to it)
    category TEXT NOT NULL, period_from DATE, period_to DATE,
    related_ref TEXT, ticket_ref TEXT, remarks TEXT, particulars TEXT NOT NULL,
    total NUMERIC NOT NULL,                                     -- positive; the sign comes from the kind
    status TEXT NOT NULL DEFAULT 'PENDING',                     -- PENDING, APPROVED, REJECTED, CANCELLED, REVERSED
    levels_needed INTEGER NOT NULL DEFAULT 1, levels_done INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by TEXT, decided_at TIMESTAMPTZ, decision_note TEXT,
    balance_before NUMERIC, balance_after NUMERIC, posted_id BIGINT,
    reversal_of BIGINT, reversed_by BIGINT
);
CREATE INDEX IF NOT EXISTS ix_cis_adj_acc ON cis_adjustments (acc_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_cis_adj_status ON cis_adjustments (status);
CREATE TABLE IF NOT EXISTS cis_adjustment_lines (
    adj_id BIGINT NOT NULL, line INTEGER NOT NULL, bill_type TEXT NOT NULL, period DATE, mode TEXT NOT NULL,   -- VOLUME, HOUSES, MONTHS, AMOUNT
    invoice_no TEXT, billed_m3 NUMERIC, correct_m3 NUMERIC, qty NUMERIC, rate NUMERIC, amount NUMERIC NOT NULL,
    description TEXT, auto BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (adj_id, line)
);
ALTER TABLE adjustments ADD COLUMN IF NOT EXISTS adj_no TEXT;      -- the CN / DN number of an adjustment raised here
ALTER TABLE adjustments ADD COLUMN IF NOT EXISTS source TEXT;      -- NULL = uploaded from the previous system, CIS = raised here

-- =====================================================================================================================
-- v4.0: CRM module in the same database, with enforced module boundaries (modular monolith)
--   schema crm          tables owned by the CRM module (only CRM code writes them)
--   schema billing_api  the read model Billing publishes for other modules (views only; CRM reads Billing nowhere else)
--   schema integration  the event bus: a transactional outbox filled by triggers on Billing tables, read by consumers
-- =====================================================================================================================
CREATE SCHEMA IF NOT EXISTS crm;
CREATE SCHEMA IF NOT EXISTS billing_api;
CREATE SCHEMA IF NOT EXISTS integration;

CREATE TABLE IF NOT EXISTS integration.events (
    id BIGSERIAL PRIMARY KEY, topic TEXT NOT NULL, key TEXT, payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    producer TEXT NOT NULL DEFAULT 'billing', at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_int_events_topic ON integration.events (topic, id);
CREATE TABLE IF NOT EXISTS integration.offsets (consumer TEXT PRIMARY KEY, last_id BIGINT NOT NULL DEFAULT 0, at TIMESTAMPTZ NOT NULL DEFAULT now());

-- Billing publishes its business events from the database itself, in the same transaction as the change (no lost events)
CREATE OR REPLACE FUNCTION integration.on_account_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('AccountStatusChanged', NEW.acc_no,
            jsonb_build_object('acc_no', NEW.acc_no, 'from', OLD.status, 'to', NEW.status));
    END IF;
    IF (NEW.name, NEW.mobile, NEW.email, NEW.service, NEW.category, NEW.zone, NEW.route, NEW.meter_no)
       IS DISTINCT FROM (OLD.name, OLD.mobile, OLD.email, OLD.service, OLD.category, OLD.zone, OLD.route, OLD.meter_no) THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('AccountUpdated', NEW.acc_no, jsonb_build_object('acc_no', NEW.acc_no));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_account ON cis_accounts;
CREATE TRIGGER tg_int_account AFTER UPDATE ON cis_accounts FOR EACH ROW EXECUTE FUNCTION integration.on_account_change();

CREATE OR REPLACE FUNCTION integration.on_payment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.status = 'POSTED' THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('PaymentReceived', coalesce(NEW.acc_no, ''),
            jsonb_build_object('receipt_no', NEW.receipt_no, 'acc_no', NEW.acc_no, 'amount', NEW.amount, 'method', NEW.method,
                               'reference', NEW.reference, 'paid_at', NEW.paid_at, 'application_id', NEW.application_id));
    ELSIF TG_OP = 'UPDATE' AND NEW.status = 'REVERSED' AND OLD.status <> 'REVERSED' THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('PaymentReversed', coalesce(NEW.acc_no, ''),
            jsonb_build_object('receipt_no', NEW.receipt_no, 'acc_no', NEW.acc_no, 'amount', NEW.amount));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_payment ON cis_payments;
CREATE TRIGGER tg_int_payment AFTER INSERT OR UPDATE ON cis_payments FOR EACH ROW EXECUTE FUNCTION integration.on_payment();

CREATE OR REPLACE FUNCTION integration.on_invoice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind = 'PERIODIC' THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('BillIssued', coalesce(NEW.acc_no, ''),
            jsonb_build_object('invoice_no', NEW.invoice_no, 'acc_no', NEW.acc_no, 'period', NEW.period, 'amount', NEW.amount));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_invoice ON cis_invoices;
CREATE TRIGGER tg_int_invoice AFTER INSERT ON cis_invoices FOR EACH ROW EXECUTE FUNCTION integration.on_invoice();

CREATE OR REPLACE FUNCTION integration.on_adjustment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status AND NEW.status IN ('APPROVED','REJECTED','CANCELLED','REVERSED') THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('AdjustmentDecided', NEW.acc_no,
            jsonb_build_object('adj_no', NEW.adj_no, 'doc_no', NEW.doc_no, 'acc_no', NEW.acc_no, 'status', NEW.status,
                               'kind', NEW.kind, 'total', NEW.total, 'ticket_ref', NEW.ticket_ref, 'note', NEW.decision_note));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_adjustment ON cis_adjustments;
CREATE TRIGGER tg_int_adjustment AFTER UPDATE ON cis_adjustments FOR EACH ROW EXECUTE FUNCTION integration.on_adjustment();

-- Billing's published read model (what other modules may read)
CREATE OR REPLACE VIEW billing_api.accounts AS
    SELECT a.acc_no, a.legacy_acc, a.name, a.mobile, a.mobile2, a.email, a.id_no, a.status, s.grp status_group, s.label status_label,
           a.service, a.category, a.scheme, a.zone, a.route, a.plot_no, a.landmark, a.latitude, a.longitude, a.meter_no, a.meter_size,
           a.households, a.sewer_basis, a.opening_date
    FROM cis_accounts a LEFT JOIN cfg_statuses s ON s.code = a.status;
CREATE OR REPLACE VIEW billing_api.readings AS
    SELECT acc_no, period, cur_rdg reading, consumption, method, status, rdg_date FROM cis_readings WHERE status NOT IN ('SUPERSEDED','CANCELLED');
CREATE OR REPLACE VIEW billing_api.bills AS
    SELECT acc_no, period, NULL::text invoice_no, consp consumption, total_bill amount, 'LISTING' source FROM billing_listing WHERE stage = 'POSTED'
    UNION ALL
    SELECT acc_no, period, invoice_no, NULL, amount, 'BILLING' FROM cis_invoices WHERE kind = 'PERIODIC' AND status <> 'CANCELLED';
CREATE OR REPLACE VIEW billing_api.payments AS
    SELECT acc_no, receipt_no, amount, method, reference, paid_at, status FROM cis_payments;
CREATE OR REPLACE VIEW billing_api.adjustments AS
    SELECT id, adj_no, doc_no, acc_no, kind, category, total, status, ticket_ref, created_at, decided_at FROM cis_adjustments;
CREATE OR REPLACE VIEW billing_api.disconnections AS
    SELECT acc_no, field, old, new, reason, by_user, at FROM cis_account_changes WHERE field = 'status';

-- ------------------------------------------------------------------------------------------------- CRM tables
CREATE TABLE IF NOT EXISTS crm.department (code TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT, active BOOLEAN NOT NULL DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS crm.member (username TEXT NOT NULL, dept TEXT NOT NULL, zones TEXT[], is_supervisor BOOLEAN NOT NULL DEFAULT FALSE,
                                      PRIMARY KEY (username, dept));
CREATE TABLE IF NOT EXISTS crm.sla_policy (
    id BIGSERIAL PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    resolution_mins INTEGER, clock TEXT NOT NULL DEFAULT 'CALENDAR',   -- H24 (round the clock), CALENDAR (days), BUSINESS (office hours)
    no_breach BOOLEAN NOT NULL DEFAULT FALSE, source TEXT, version INTEGER NOT NULL DEFAULT 1, active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS crm.category (
    id BIGSERIAL PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, parent_id BIGINT REFERENCES crm.category(id),
    public_name TEXT, default_priority TEXT, default_dept TEXT, sla_code TEXT,      -- sla_code CHANNEL = 12 h call / walk-in, 3 days written
    requires_dispatch BOOLEAN NOT NULL DEFAULT FALSE, restricted BOOLEAN NOT NULL DEFAULT FALSE,
    required_docs TEXT[] NOT NULL DEFAULT '{}', fields JSONB NOT NULL DEFAULT '[]'::jsonb, phrases TEXT[] NOT NULL DEFAULT '{}',
    stages JSONB NOT NULL DEFAULT '[]'::jsonb, auto_events TEXT[] NOT NULL DEFAULT '{}', service_kind TEXT,
    icon TEXT, sort INTEGER NOT NULL DEFAULT 100, active BOOLEAN NOT NULL DEFAULT TRUE, version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS crm.routing_rule (
    id BIGSERIAL PRIMARY KEY, sort INTEGER NOT NULL DEFAULT 100, category_code TEXT, zone TEXT, customer_type TEXT,
    target_type TEXT NOT NULL, target TEXT NOT NULL, method TEXT NOT NULL DEFAULT 'LEAST_LOADED', active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS crm.escalation_rule (
    id BIGSERIAL PRIMARY KEY, category_code TEXT, level INTEGER NOT NULL, trigger_type TEXT NOT NULL,   -- PCT, UNASSIGNED_MINS, P1_BREACH, AGE_BUSINESS_DAYS
    trigger_value NUMERIC, recipient TEXT NOT NULL,    -- ASSIGNEE, SUPERVISOR, DEPT_MANAGER, CRM_MANAGER, MD / a username
    actions TEXT[] NOT NULL DEFAULT '{NOTIFY}', active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS crm.template (
    id BIGSERIAL PRIMARY KEY, event TEXT NOT NULL, channel TEXT NOT NULL DEFAULT 'SMS', language TEXT NOT NULL DEFAULT 'en', body TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE, UNIQUE (event, channel, language)
);
CREATE TABLE IF NOT EXISTS crm.outage (
    id BIGSERIAL PRIMARY KEY, ref TEXT UNIQUE NOT NULL, kind TEXT NOT NULL DEFAULT 'UNPLANNED', zones TEXT[] NOT NULL, cause TEXT, public_text TEXT,
    starts_at TIMESTAMPTZ NOT NULL DEFAULT now(), eta TIMESTAMPTZ, status TEXT NOT NULL DEFAULT 'ACTIVE', ticket_id BIGINT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), restored_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS crm.ticket (
    id BIGSERIAL PRIMARY KEY, ref TEXT UNIQUE NOT NULL, kind TEXT NOT NULL DEFAULT 'COMPLAINT',     -- COMPLAINT, ENQUIRY, SERVICE, OUTAGE, REVIEW
    acc_no TEXT, contact_name TEXT, contact_phone TEXT, contact_email TEXT, preferred_channel TEXT, language TEXT NOT NULL DEFAULT 'en',
    channel TEXT NOT NULL, category_id BIGINT NOT NULL, subcategory_id BIGINT NOT NULL, priority TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'NEW', pending_reason TEXT,
    short_message TEXT NOT NULL, detailed_message TEXT, fields JSONB NOT NULL DEFAULT '{}'::jsonb,
    latitude NUMERIC, longitude NUMERIC, landmark TEXT, zone TEXT, route TEXT, scheme TEXT,
    snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,           -- account facts at creation (name, status, meter, balance …)
    dept TEXT, assigned_to TEXT, parent_id BIGINT, outage_id BIGINT, related_ticket_id BIGINT,
    sla_code TEXT, sla_version INTEGER, clock TEXT, resolution_mins INTEGER, first_response_mins INTEGER,
    first_response_due TIMESTAMPTZ, resolution_due TIMESTAMPTZ, next_update_due TIMESTAMPTZ,
    paused_mins NUMERIC NOT NULL DEFAULT 0, paused_at TIMESTAMPTZ, first_response_at TIMESTAMPTZ, last_public_at TIMESTAMPTZ,
    breached BOOLEAN NOT NULL DEFAULT FALSE, escalation_level INTEGER NOT NULL DEFAULT 0, warned BOOLEAN NOT NULL DEFAULT FALSE,
    stage TEXT, stage_entered_at TIMESTAMPTZ, extended_count INTEGER NOT NULL DEFAULT 0,
    resolution_code TEXT, resolution_public TEXT, csat_score INTEGER, csat_comment TEXT, reopened_count INTEGER NOT NULL DEFAULT 0,
    billing_refs TEXT[] NOT NULL DEFAULT '{}', portal_user_id BIGINT, legal_hold BOOLEAN NOT NULL DEFAULT FALSE,
    created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ, closed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_crm_ticket_open ON crm.ticket (status, assigned_to);
CREATE INDEX IF NOT EXISTS ix_crm_ticket_zone ON crm.ticket (zone, status);
CREATE INDEX IF NOT EXISTS ix_crm_ticket_due ON crm.ticket (resolution_due) WHERE status NOT IN ('CLOSED','CANCELLED','RESOLVED');
CREATE INDEX IF NOT EXISTS ix_crm_ticket_dup ON crm.ticket (acc_no, subcategory_id, status);
CREATE INDEX IF NOT EXISTS ix_crm_ticket_phone ON crm.ticket (contact_phone);
CREATE TABLE IF NOT EXISTS crm.attachment (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT NOT NULL, task_id BIGINT, slot INTEGER, doc_type TEXT NOT NULL, caption TEXT,
    document_id BIGINT NOT NULL, latitude NUMERIC, longitude NUMERIC, uploaded_by TEXT, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS crm.task (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT NOT NULL, kind TEXT NOT NULL, seq INTEGER NOT NULL DEFAULT 1, mandatory BOOLEAN NOT NULL DEFAULT TRUE,
    dept TEXT, assigned_to TEXT, status TEXT NOT NULL DEFAULT 'OPEN',      -- OPEN, ACCEPTED, ON_THE_WAY, ON_SITE, DONE, CANCELLED
    due_at TIMESTAMPTZ, started_at TIMESTAMPTZ, done_at TIMESTAMPTZ, findings TEXT, materials JSONB NOT NULL DEFAULT '[]'::jsonb,
    photos JSONB NOT NULL DEFAULT '[]'::jsonb, latitude NUMERIC, longitude NUMERIC, signoff TEXT, billing_ref TEXT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_crm_task_user ON crm.task (assigned_to, status);
CREATE TABLE IF NOT EXISTS crm.comment (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT NOT NULL, author_type TEXT NOT NULL, author TEXT, body TEXT NOT NULL,
    visibility TEXT NOT NULL DEFAULT 'INTERNAL', channel TEXT, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_crm_comment ON crm.comment (ticket_id, at);
CREATE TABLE IF NOT EXISTS crm.status_history (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT NOT NULL, from_status TEXT, to_status TEXT NOT NULL, reason TEXT, by_user TEXT, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS crm.stage_log (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT NOT NULL, stage TEXT NOT NULL, entered_at TIMESTAMPTZ NOT NULL DEFAULT now(), left_at TIMESTAMPTZ,
    limit_mins INTEGER, breached BOOLEAN NOT NULL DEFAULT FALSE, by_user TEXT
);
CREATE TABLE IF NOT EXISTS crm.escalation (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT NOT NULL, level INTEGER NOT NULL, trigger TEXT NOT NULL, notified_to TEXT,
    at TIMESTAMPTZ NOT NULL DEFAULT now(), acknowledged_by TEXT, acknowledged_at TIMESTAMPTZ, action_taken TEXT,
    UNIQUE (ticket_id, level, trigger)
);
CREATE TABLE IF NOT EXISTS crm.notification (
    id BIGSERIAL PRIMARY KEY, ticket_id BIGINT, event TEXT NOT NULL, channel TEXT NOT NULL, to_addr TEXT, to_user TEXT, body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'QUEUED', send_after TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ, error TEXT, read_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_crm_notif_queue ON crm.notification (status, send_after);
CREATE INDEX IF NOT EXISTS ix_crm_notif_user ON crm.notification (to_user, read_at);
CREATE TABLE IF NOT EXISTS crm.otp (ref TEXT NOT NULL, code TEXT NOT NULL, expires_at TIMESTAMPTZ NOT NULL, tries INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (ref, code));
CREATE OR REPLACE VIEW billing_api.payment_plans AS
    SELECT acc_no, plan_no, installments, installment, start_date, status, plan_type FROM cis_payment_plans;

-- ---------------------------------------------------------------- v4.1 meter-to-cash: screening, approvals, field jobs, series
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS risk_score INTEGER;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS level INTEGER;                 -- approval level needed: 0 auto, 1-3, 4 blocked
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS impact_kes NUMERIC;            -- bill at the reading vs bill at the expected volume
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS rule_hits JSONB;               -- [{rule, points, detail}]
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS sla_due TIMESTAMPTZ;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS client_uuid TEXT;              -- the app's id: a retried sync never duplicates
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS scanned_serial TEXT;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS ocr_value NUMERIC;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS observations TEXT[];
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS device TEXT;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS gps_distance NUMERIC;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS gps_reason TEXT;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS hold_until DATE;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS months_spanned INTEGER;
-- v4.12: the old system's own outcome for an imported reading (OVER-CONSUMPTION, LAST-BILL-ESTIMATE ...), and the CRM ticket raised
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS ext_flag TEXT;
ALTER TABLE cis_readings ADD COLUMN IF NOT EXISTS ticket_ref TEXT;
-- v4.12: where each meter was read (uploaded coordinates report or the field app), month by month
CREATE TABLE IF NOT EXISTS cis_reading_geo (
    id          BIGSERIAL PRIMARY KEY,
    period      DATE NOT NULL,
    acc_no      TEXT NOT NULL,
    meter_no    TEXT,
    latitude    NUMERIC NOT NULL,
    longitude   NUMERIC NOT NULL,
    taken_on    DATE,
    source      TEXT NOT NULL DEFAULT 'UPLOAD',
    meter_mismatch BOOLEAN NOT NULL DEFAULT FALSE,
    uploaded_by TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (period, acc_no)
);
CREATE INDEX IF NOT EXISTS ix_cis_reading_geo_acc ON cis_reading_geo (acc_no, period DESC);   -- customer lookup: latest position
CREATE UNIQUE INDEX IF NOT EXISTS ux_cis_rdg_uuid ON cis_readings (client_uuid) WHERE client_uuid IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_cis_rdg_level ON cis_readings (period, status, level);

CREATE TABLE IF NOT EXISTS cis_reading_versions (          -- a reading is never overwritten: every correction is kept
    id BIGSERIAL PRIMARY KEY, reading_id BIGINT NOT NULL, old_rdg NUMERIC, new_rdg NUMERIC, old_m3 NUMERIC, new_m3 NUMERIC,
    reason TEXT NOT NULL, evidence_doc BIGINT, by_user TEXT NOT NULL, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_rdg_versions ON cis_reading_versions (reading_id);

CREATE TABLE IF NOT EXISTS cis_field_jobs (                -- re-reads and ground verifications
    id BIGSERIAL PRIMARY KEY, kind TEXT NOT NULL,          -- REREAD, VERIFY
    reading_id BIGINT, acc_no TEXT NOT NULL, period DATE, reason TEXT, source TEXT NOT NULL DEFAULT 'APPROVER',   -- APPROVER, SCORE, DISPUTE, ESTIMATE_CAP, READ_FAILURE, CUSTOMER
    original_reader TEXT, assigned_to TEXT, status TEXT NOT NULL DEFAULT 'OPEN',   -- OPEN, DONE, CANCELLED
    due_at TIMESTAMPTZ, outcome TEXT, checklist JSONB, result_reading_id BIGINT, notes TEXT, ticket_ref TEXT, charge_invoice TEXT,
    created_by TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), done_by TEXT, done_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_field_jobs ON cis_field_jobs (status, assigned_to);
CREATE INDEX IF NOT EXISTS ix_field_jobs_acc ON cis_field_jobs (acc_no);

ALTER TABLE cis_cycles ADD COLUMN IF NOT EXISTS controls JSONB;
ALTER TABLE cis_cycles ADD COLUMN IF NOT EXISTS controls_signed_by TEXT;
ALTER TABLE cis_cycles ADD COLUMN IF NOT EXISTS controls_signed_at TIMESTAMPTZ;
ALTER TABLE cis_cycles ADD COLUMN IF NOT EXISTS controls_note TEXT;
ALTER TABLE cis_cycles ADD COLUMN IF NOT EXISTS dispatched_at TIMESTAMPTZ;
ALTER TABLE cis_cycles ADD COLUMN IF NOT EXISTS dispatched_by TEXT;
ALTER TABLE cis_bill_drafts ADD COLUMN IF NOT EXISTS trueup_m3 NUMERIC;           -- estimated volume taken back on an actual reading
ALTER TABLE cis_bill_drafts ADD COLUMN IF NOT EXISTS policy TEXT;                 -- estimate policy used
ALTER TABLE cis_invoices ADD COLUMN IF NOT EXISTS series TEXT;
ALTER TABLE cis_invoices ADD COLUMN IF NOT EXISTS seq BIGINT;
CREATE INDEX IF NOT EXISTS ix_cis_inv_series ON cis_invoices (series, seq);
ALTER TABLE cis_accounts ADD COLUMN IF NOT EXISTS read_source TEXT NOT NULL DEFAULT 'MANUAL';   -- MANUAL, AMR (walk-by), AMI (smart)

CREATE TABLE IF NOT EXISTS cis_meter_reads (               -- smart / radio meter data from the Meter Data Gateway
    id BIGSERIAL PRIMARY KEY, meter_no TEXT NOT NULL, acc_no TEXT, read_at TIMESTAMPTZ NOT NULL, value NUMERIC NOT NULL, unit TEXT NOT NULL DEFAULT 'm3',
    flags TEXT[] NOT NULL DEFAULT '{}', source TEXT NOT NULL, vendor TEXT, received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (meter_no, read_at)
);
CREATE INDEX IF NOT EXISTS ix_meter_reads_acc ON cis_meter_reads (acc_no, read_at DESC);

CREATE OR REPLACE VIEW billing_api.field_jobs AS
    SELECT id, kind, acc_no, period, reason, source, status, outcome, ticket_ref, due_at, done_at FROM cis_field_jobs;
CREATE OR REPLACE VIEW billing_api.readings_full AS
    SELECT id, acc_no, period, cur_rdg reading, consumption, billed_m3, method, status, source, risk_score, photo, rdg_date, reader
    FROM cis_readings WHERE status NOT IN ('SUPERSEDED');

CREATE OR REPLACE FUNCTION integration.on_field_job() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'DONE' AND OLD.status IS DISTINCT FROM 'DONE' THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('FieldJobDone', NEW.acc_no,
            jsonb_build_object('job_id', NEW.id, 'kind', NEW.kind, 'acc_no', NEW.acc_no, 'outcome', NEW.outcome, 'ticket_ref', NEW.ticket_ref,
                               'notes', NEW.notes, 'result_reading_id', NEW.result_reading_id));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_field_job ON cis_field_jobs;
CREATE TRIGGER tg_int_field_job AFTER UPDATE ON cis_field_jobs FOR EACH ROW EXECUTE FUNCTION integration.on_field_job();
CREATE TABLE IF NOT EXISTS cis_setting_changes (           -- maker-checker on billing policy settings
    id BIGSERIAL PRIMARY KEY, key TEXT NOT NULL, value JSONB NOT NULL, before JSONB, note TEXT, status TEXT NOT NULL DEFAULT 'PENDING',
    proposed_by TEXT NOT NULL, proposed_at TIMESTAMPTZ NOT NULL DEFAULT now(), decided_by TEXT, decided_at TIMESTAMPTZ, decision_note TEXT
);
CREATE OR REPLACE VIEW billing_api.cycles AS SELECT period, status, approved_at FROM cis_cycles;

-- ================================================================================================ v4.2 Collections & Disconnection Management
-- One case per account in arrears, one order life cycle (notice -> order -> field -> disconnected -> reconnection), one policy.
CREATE TABLE IF NOT EXISTS cis_collection_cases (
    acc_no TEXT PRIMARY KEY, balance NUMERIC NOT NULL DEFAULT 0, overdue NUMERIC NOT NULL DEFAULT 0, dpd INTEGER NOT NULL DEFAULT 0,
    ageing JSONB NOT NULL DEFAULT '{}'::jsonb, stage TEXT NOT NULL, segment TEXT, score INTEGER NOT NULL DEFAULT 0, band TEXT, tier TEXT,
    strategy TEXT, factors JSONB NOT NULL DEFAULT '[]'::jsonb, next_action TEXT, next_action_at DATE, priority NUMERIC NOT NULL DEFAULT 0,
    owner TEXT, control_group BOOLEAN NOT NULL DEFAULT FALSE, holds JSONB NOT NULL DEFAULT '[]'::jsonb, avg_bill NUMERIC, last_paid DATE,
    reason_code TEXT, status TEXT NOT NULL DEFAULT 'OPEN', opened_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    queued BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS ix_coll_case_stage ON cis_collection_cases (stage, priority DESC);
CREATE INDEX IF NOT EXISTS ix_coll_case_owner ON cis_collection_cases (owner, stage);
CREATE TABLE IF NOT EXISTS cis_collection_holds (            -- manual holds (disputes and outages come from CRM, protection from the register)
    id BIGSERIAL PRIMARY KEY, acc_no TEXT NOT NULL, kind TEXT NOT NULL, scope TEXT NOT NULL DEFAULT 'ENFORCEMENT', reason TEXT NOT NULL,
    until DATE, status TEXT NOT NULL DEFAULT 'ACTIVE', created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_by TEXT, released_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_coll_holds ON cis_collection_holds (acc_no) WHERE status='ACTIVE';
CREATE TABLE IF NOT EXISTS cis_vulnerable (                  -- vulnerability / protected-customer register
    id BIGSERIAL PRIMARY KEY, acc_no TEXT NOT NULL, kind TEXT NOT NULL, note TEXT, evidence TEXT, review_on DATE,
    status TEXT NOT NULL DEFAULT 'ACTIVE', created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), verified_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_vulnerable ON cis_vulnerable (acc_no) WHERE status='ACTIVE';
CREATE TABLE IF NOT EXISTS cis_collection_snapshots (        -- month-end ageing, for roll and cure rates
    month DATE NOT NULL, acc_no TEXT NOT NULL, balance NUMERIC NOT NULL, bucket TEXT NOT NULL, dpd INTEGER NOT NULL, segment TEXT,
    PRIMARY KEY (month, acc_no)
);
CREATE TABLE IF NOT EXISTS cis_provision_runs (              -- IFRS 9 simplified approach: provision matrix
    id BIGSERIAL PRIMARY KEY, as_at DATE NOT NULL, matrix JSONB NOT NULL, lines JSONB NOT NULL, gross NUMERIC NOT NULL, provision NUMERIC NOT NULL,
    status TEXT NOT NULL DEFAULT 'DRAFT', created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by TEXT, approved_at TIMESTAMPTZ, note TEXT
);
CREATE TABLE IF NOT EXISTS cis_collection_runs (
    id BIGSERIAL PRIMARY KEY, kind TEXT NOT NULL, started_at TIMESTAMPTZ NOT NULL DEFAULT now(), finished_at TIMESTAMPTZ, stats JSONB, by_user TEXT
);
CREATE TABLE IF NOT EXISTS cis_collection_alerts (
    id BIGSERIAL PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL, acc_no TEXT, message TEXT NOT NULL, to_user TEXT,
    at TIMESTAMPTZ NOT NULL DEFAULT now(), seen BOOLEAN NOT NULL DEFAULT FALSE, UNIQUE (kind, ref)
);
ALTER TABLE cis_debt_actions ADD COLUMN IF NOT EXISTS disposition TEXT;
ALTER TABLE cis_debt_actions ADD COLUMN IF NOT EXISTS rpc BOOLEAN;
ALTER TABLE cis_debt_actions ADD COLUMN IF NOT EXISTS reason_code TEXT;
ALTER TABLE cis_debt_actions ADD COLUMN IF NOT EXISTS rule_id TEXT;
ALTER TABLE cis_debt_actions ADD COLUMN IF NOT EXISTS stage TEXT;
CREATE INDEX IF NOT EXISTS ix_debt_actions_acc ON cis_debt_actions (acc_no, at DESC);
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'DISCONNECT';   -- DISCONNECT, METER_REMOVAL
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS notice_channel TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS notice_proof TEXT;            -- SMS_DELIVERED, HAND_DELIVERED, POSTED, EMAIL
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS notice_proof_at TIMESTAMPTZ;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS notice_sms_id BIGINT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS eligibility JSONB;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS field_eligibility JSONB;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS seal_no TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS photo_before TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS distance_m NUMERIC;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS gps_reason TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS outcome_code TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS planned_on DATE;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS dispatched_at TIMESTAMPTZ;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS reconnect_due TIMESTAMPTZ;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS reconnect_seal TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS reconnect_reading NUMERIC;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS reconnect_fee_code TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS cancel_code TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS protected_kind TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS protected_approved_by TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS wrongful BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS wrongful_note TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS self_reconnected BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS penalty_invoice_no TEXT;
ALTER TABLE cis_disconnections ADD COLUMN IF NOT EXISTS on_hold TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS segment TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS reason_code TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS accepted_at TIMESTAMPTZ;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS accepted_via TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS otp_hash TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS otp_expires TIMESTAMPTZ;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS approval_level TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS misses INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS warned_at TIMESTAMPTZ;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS waiver_adj_no TEXT;
ALTER TABLE cis_payment_plans ADD COLUMN IF NOT EXISTS channel TEXT;

-- Billing reads CRM only through CRM's published views (the mirror of billing_api)
CREATE SCHEMA IF NOT EXISTS crm_api;
CREATE OR REPLACE VIEW crm_api.open_disputes AS
    SELECT t.ref, t.acc_no, s.code category, s.name category_name, t.status, t.created_at opened_at, t.assigned_to
    FROM crm.ticket t JOIN crm.category s ON s.id = t.subcategory_id
    WHERE t.acc_no IS NOT NULL AND t.status NOT IN ('RESOLVED','CLOSED','CANCELLED')
      AND s.code IN ('BIL-HIGH','BIL-EST','BIL-READ','BIL-TARIFF','BIL-NOTREFL','BIL-WRONGACC','BIL-RECEIPT','BIL-ARREARS');
CREATE OR REPLACE VIEW crm_api.active_outages AS
    SELECT ref, kind, zones, cause, starts_at, eta FROM crm.outage WHERE status = 'ACTIVE';
CREATE OR REPLACE VIEW crm_api.tickets AS
    SELECT t.ref, t.acc_no, s.code category, s.name category_name, t.status, t.created_at, t.short_message
    FROM crm.ticket t JOIN crm.category s ON s.id = t.subcategory_id WHERE t.acc_no IS NOT NULL;

-- and CRM reads the collection position through Billing's
CREATE OR REPLACE VIEW billing_api.collection_cases AS
    SELECT acc_no, balance, overdue, dpd, stage, band, tier, strategy, next_action, next_action_at, owner, holds, status, updated_at
    FROM cis_collection_cases;
CREATE OR REPLACE VIEW billing_api.collection_orders AS
    SELECT order_no, acc_no, kind, status, notice_due, planned_on, disconnected_at, reconnect_due, reconnected_at, on_hold FROM cis_disconnections;
CREATE OR REPLACE VIEW billing_api.arrangements AS
    SELECT plan_no, acc_no, arrears, down_payment, installments, installment, start_date, status, segment, misses FROM cis_payment_plans;

CREATE OR REPLACE FUNCTION integration.on_disconnection() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('CollectionOrderChanged', NEW.acc_no,
            jsonb_build_object('order_no', NEW.order_no, 'acc_no', NEW.acc_no, 'kind', NEW.kind, 'status', NEW.status,
                               'from', CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END, 'notice_due', NEW.notice_due,
                               'reconnect_due', NEW.reconnect_due));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_disconnection ON cis_disconnections;
CREATE TRIGGER tg_int_disconnection AFTER INSERT OR UPDATE ON cis_disconnections FOR EACH ROW EXECUTE FUNCTION integration.on_disconnection();
CREATE OR REPLACE FUNCTION integration.on_plan() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO integration.events (topic, key, payload) VALUES ('ArrangementChanged', NEW.acc_no,
            jsonb_build_object('plan_no', NEW.plan_no, 'acc_no', NEW.acc_no, 'status', NEW.status, 'from', OLD.status));
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_int_plan ON cis_payment_plans;
CREATE TRIGGER tg_int_plan AFTER UPDATE ON cis_payment_plans FOR EACH ROW EXECUTE FUNCTION integration.on_plan();

-- ================================================================================================ v4.3 Revenue Integrity Suite
-- Payments Hub inbox: every channel payment is stored raw with a Universal Payment ID before anything is posted
CREATE TABLE IF NOT EXISTS cis_payment_inbox (
    upid TEXT PRIMARY KEY, channel TEXT NOT NULL, channel_txn TEXT, amount NUMERIC NOT NULL, payer_phone TEXT, payer_name TEXT, bill_ref TEXT,
    paid_at TIMESTAMPTZ, received_at TIMESTAMPTZ NOT NULL DEFAULT now(), raw JSONB, raw_hash TEXT, source TEXT NOT NULL DEFAULT 'CALLBACK',
    status TEXT NOT NULL DEFAULT 'RECEIVED', resolution TEXT, receipt_no TEXT, exception_no TEXT, note TEXT,
    UNIQUE (channel, channel_txn)
);
CREATE INDEX IF NOT EXISTS ix_inbox_status ON cis_payment_inbox (status, received_at);
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS upid TEXT;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS channel TEXT;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS resolution TEXT;           -- how the reference was resolved to the account
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS prev_hash TEXT;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS hash TEXT;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS verify_code TEXT;
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS case_no TEXT;              -- the re-allocation / reversal case that changed it
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS session_id BIGINT;         -- cash-office till session
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS cleared BOOLEAN NOT NULL DEFAULT TRUE;   -- cheques: FALSE until the bank clears them
ALTER TABLE cis_payments ADD COLUMN IF NOT EXISTS recovered BOOLEAN NOT NULL DEFAULT FALSE; -- posted by reconciliation (callback missed)
CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_verify ON cis_payments (verify_code) WHERE verify_code IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_pay_upid ON cis_payments (upid);
CREATE INDEX IF NOT EXISTS ix_pay_phone ON cis_payments (phone);

-- hash chain: each receipt carries SHA-256(previous hash | its own fixed facts); altering any receipt breaks the chain
CREATE OR REPLACE FUNCTION cis_receipt_payload(r cis_payments) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT concat_ws('|', r.receipt_no, trim(to_char(r.amount, 'FM999999999990.00')), r.method, coalesce(r.reference, ''),
                     to_char(r.paid_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS'),
                     coalesce('APP' || r.application_id::text, r.acc_no, ''))
$$;
CREATE OR REPLACE FUNCTION cis_receipt_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prev text;
BEGIN
    PERFORM pg_advisory_xact_lock(4243001);
    SELECT hash INTO prev FROM cis_payments WHERE hash IS NOT NULL ORDER BY id DESC LIMIT 1;
    NEW.prev_hash := coalesce(prev, 'GENESIS');
    NEW.hash := encode(sha256(convert_to(NEW.prev_hash || '|' || cis_receipt_payload(NEW), 'UTF8')), 'hex');
    NEW.verify_code := upper(substr(NEW.hash, 1, 10));
    RETURN NEW;
END $$;
DO $$ DECLARE r cis_payments; prev text := 'GENESIS'; h text;
BEGIN
    IF EXISTS (SELECT 1 FROM cis_payments WHERE hash IS NULL) AND NOT EXISTS (SELECT 1 FROM cis_payments WHERE hash IS NOT NULL) THEN
        FOR r IN SELECT * FROM cis_payments ORDER BY id LOOP
            h := encode(sha256(convert_to(prev || '|' || cis_receipt_payload(r), 'UTF8')), 'hex');
            UPDATE cis_payments SET prev_hash = prev, hash = h, verify_code = upper(substr(h, 1, 10)) WHERE id = r.id;
            prev := h;
        END LOOP;
    END IF;
END $$;
DROP TRIGGER IF EXISTS tg_receipt_chain ON cis_payments;
CREATE TRIGGER tg_receipt_chain BEFORE INSERT ON cis_payments FOR EACH ROW EXECUTE FUNCTION cis_receipt_chain();

-- money is immutable: no deletes; the amount, owner and facts of a receipt never change; status only POSTED -> REVERSED
CREATE OR REPLACE FUNCTION cis_payment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Financial records cannot be deleted (receipt %): reverse it through a case', OLD.receipt_no;
    END IF;
    IF (NEW.receipt_no, NEW.amount, NEW.method, NEW.reference, NEW.paid_at, NEW.received_by, NEW.prev_hash, NEW.hash, NEW.verify_code)
       IS DISTINCT FROM (OLD.receipt_no, OLD.amount, OLD.method, OLD.reference, OLD.paid_at, OLD.received_by, OLD.prev_hash, OLD.hash, OLD.verify_code)
       AND OLD.hash IS NOT NULL THEN
        RAISE EXCEPTION 'Receipt % is immutable: amount, reference, date and hash cannot change', OLD.receipt_no;
    END IF;
    IF NEW.acc_no IS DISTINCT FROM OLD.acc_no AND NOT (OLD.acc_no IS NULL AND OLD.application_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Receipt % cannot be moved to another account: open a re-allocation case', OLD.receipt_no;
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (OLD.status = 'POSTED' AND NEW.status = 'REVERSED') THEN
        RAISE EXCEPTION 'Receipt %: status can only go from POSTED to REVERSED', OLD.receipt_no;
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_payment_guard ON cis_payments;
CREATE TRIGGER tg_payment_guard BEFORE UPDATE OR DELETE ON cis_payments FOR EACH ROW EXECUTE FUNCTION cis_payment_guard();
CREATE OR REPLACE FUNCTION cis_no_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Financial records cannot be deleted (%)', TG_TABLE_NAME; END $$;
DROP TRIGGER IF EXISTS tg_no_delete_refunds ON cis_refunds;
CREATE TRIGGER tg_no_delete_refunds BEFORE DELETE ON cis_refunds FOR EACH ROW EXECUTE FUNCTION cis_no_delete();
DROP TRIGGER IF EXISTS tg_no_delete_invoices ON cis_invoices;
CREATE TRIGGER tg_no_delete_invoices BEFORE DELETE ON cis_invoices FOR EACH ROW EXECUTE FUNCTION cis_no_delete();
DROP TRIGGER IF EXISTS tg_no_delete_pexc ON cis_payment_exceptions;
CREATE TRIGGER tg_no_delete_pexc BEFORE DELETE ON cis_payment_exceptions FOR EACH ROW EXECUTE FUNCTION cis_no_delete();

CREATE TABLE IF NOT EXISTS cis_receipt_anchors (               -- the daily anchor: last hash of the day, sent to internal audit
    day DATE PRIMARY KEY, last_receipt TEXT, last_hash TEXT, receipts INTEGER, total NUMERIC, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- money cases: re-allocation and reversal (refunds keep their own table, with the same controls)
CREATE TABLE IF NOT EXISTS cis_money_cases (
    id BIGSERIAL PRIMARY KEY, case_no TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, reason_code TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
    receipt_no TEXT, upid TEXT, from_acc TEXT, to_acc TEXT, amount NUMERIC NOT NULL, payer_phone TEXT, claimant TEXT, evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    note TEXT, consent TEXT NOT NULL DEFAULT 'NOT_REQUIRED', consent_hash TEXT, consent_token TEXT, consent_expires TIMESTAMPTZ, consent_at TIMESTAMPTZ,
    consent_via TEXT, risk_score INTEGER NOT NULL DEFAULT 0, rule_hits JSONB NOT NULL DEFAULT '[]'::jsonb, level TEXT, approvals JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), decided_by TEXT, decided_at TIMESTAMPTZ, decision_note TEXT,
    posted_at TIMESTAMPTZ, result JSONB, sampled BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS ix_money_cases ON cis_money_cases (status, kind);
CREATE UNIQUE INDEX IF NOT EXISTS ux_money_token ON cis_money_cases (consent_token) WHERE consent_token IS NOT NULL;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS source_phone TEXT;          -- the phone that paid (refund-to-source)
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS third_party BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS kyc_note TEXT;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS risk_score INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS rule_hits JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS level TEXT;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS hold_until TIMESTAMPTZ;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS offsets JSONB;
ALTER TABLE cis_refunds ADD COLUMN IF NOT EXISTS reason_code TEXT;

-- integrity risk engine: every red flag raised, with its evidence and the reviewer's decision
CREATE TABLE IF NOT EXISTS cis_risk_events (
    id BIGSERIAL PRIMARY KEY, rule TEXT NOT NULL, object_kind TEXT NOT NULL, object_ref TEXT NOT NULL, acc_no TEXT, actor TEXT, score INTEGER NOT NULL,
    detail TEXT, status TEXT NOT NULL DEFAULT 'OPEN', created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_by TEXT, reviewed_at TIMESTAMPTZ, review_note TEXT, UNIQUE (rule, object_ref)
);
CREATE INDEX IF NOT EXISTS ix_risk_open ON cis_risk_events (status, score DESC);
-- conflict-of-interest register: accounts staff own, occupy, manage or are related to (declared or detected)
CREATE TABLE IF NOT EXISTS cis_staff_links (
    id BIGSERIAL PRIMARY KEY, username TEXT NOT NULL, acc_no TEXT NOT NULL, relation TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'DECLARED',
    status TEXT NOT NULL DEFAULT 'ACTIVE', note TEXT, created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE (username, acc_no)
);
-- continuous reconciliation: channel / bank statements and breaks
CREATE TABLE IF NOT EXISTS cis_statement_imports (
    id BIGSERIAL PRIMARY KEY, import_no TEXT UNIQUE NOT NULL, channel TEXT NOT NULL, file_name TEXT, file_hash TEXT UNIQUE NOT NULL,
    lines INTEGER NOT NULL, total NUMERIC NOT NULL, declared_lines INTEGER, declared_total NUMERIC, period_from TIMESTAMPTZ, period_to TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'PENDING', uploaded_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), approved_by TEXT, approved_at TIMESTAMPTZ,
    stats JSONB
);
CREATE TABLE IF NOT EXISTS cis_statement_lines (
    id BIGSERIAL PRIMARY KEY, import_id BIGINT NOT NULL, channel TEXT NOT NULL, txn_id TEXT NOT NULL, txn_time TIMESTAMPTZ, amount NUMERIC NOT NULL,
    payer TEXT, phone TEXT, bill_ref TEXT, match_status TEXT NOT NULL DEFAULT 'STAGED', receipt_no TEXT, exception_no TEXT, UNIQUE (channel, txn_id)
);
CREATE TABLE IF NOT EXISTS cis_recon_breaks (
    id BIGSERIAL PRIMARY KEY, kind TEXT NOT NULL, channel TEXT, ref TEXT NOT NULL, amount NUMERIC, detail TEXT, status TEXT NOT NULL DEFAULT 'OPEN',
    owner TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), resolved_by TEXT, resolved_at TIMESTAMPTZ, note TEXT, UNIQUE (kind, ref)
);
-- cash office: till sessions with a blind cash-up
CREATE TABLE IF NOT EXISTS cis_till_sessions (
    id BIGSERIAL PRIMARY KEY, session_no TEXT UNIQUE NOT NULL, cashier TEXT NOT NULL, branch TEXT, device TEXT, opening_float NUMERIC NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'OPEN', opened_at TIMESTAMPTZ NOT NULL DEFAULT now(), declared NUMERIC, denominations JSONB, declared_at TIMESTAMPTZ,
    expected NUMERIC, variance NUMERIC, variance_reason TEXT, verified_by TEXT, verified_at TIMESTAMPTZ, deposit_slip TEXT, banked_amount NUMERIC,
    banked_by TEXT, banked_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_till_open ON cis_till_sessions (cashier) WHERE status = 'OPEN';
-- communications hub: idempotent, retrying outbox with a dead-letter state
ALTER TABLE cis_sms_outbox ADD COLUMN IF NOT EXISTS idem_key TEXT;
ALTER TABLE cis_sms_outbox ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cis_sms_outbox ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ;
ALTER TABLE cis_sms_outbox ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;
ALTER TABLE cis_sms_outbox ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'SMS';
CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_idem ON cis_sms_outbox (idem_key) WHERE idem_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_outbox_status ON cis_sms_outbox (status, next_attempt_at);
-- service guarantee credits
CREATE TABLE IF NOT EXISTS cis_guarantee_runs (
    id BIGSERIAL PRIMARY KEY, run_no TEXT UNIQUE NOT NULL, rule TEXT NOT NULL, event_ref TEXT NOT NULL, description TEXT, accounts INTEGER NOT NULL,
    amount_each NUMERIC NOT NULL, total NUMERIC NOT NULL, detail JSONB NOT NULL DEFAULT '[]'::jsonb, status TEXT NOT NULL DEFAULT 'PROPOSED',
    created_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), approved_by TEXT, approved_at TIMESTAMPTZ, posted INTEGER, note TEXT,
    UNIQUE (rule, event_ref)
);
-- identity & access: temporary (vendor) accounts expire; access is recertified
ALTER TABLE sys_users ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
ALTER TABLE sys_users ADD COLUMN IF NOT EXISTS vendor BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS sys_access_reviews (
    id BIGSERIAL PRIMARY KEY, cycle TEXT NOT NULL, username TEXT NOT NULL, profile TEXT, rights JSONB, sod_conflicts JSONB, last_login TIMESTAMPTZ,
    decision TEXT, reviewer TEXT, decided_at TIMESTAMPTZ, note TEXT, UNIQUE (cycle, username)
);

-- CRM facts Billing needs for guarantee credits (published by CRM, read by Billing)
CREATE OR REPLACE VIEW crm_api.outages_history AS
    SELECT ref, kind, zones, cause, starts_at, restored_at, status FROM crm.outage;
CREATE OR REPLACE VIEW crm_api.sla_breaches AS
    SELECT t.ref, t.acc_no, s.code category, s.name category_name, t.status, t.created_at, t.resolved_at, t.resolution_due
    FROM crm.ticket t JOIN crm.category s ON s.id = t.subcategory_id WHERE t.breached AND t.acc_no IS NOT NULL;
CREATE OR REPLACE VIEW billing_api.receipts AS
    SELECT receipt_no, acc_no, amount, method, reference, paid_at, status, channel, verify_code, case_no FROM cis_payments;

-- ================================================================================================ v4.4 route books, mobile app, customer site
CREATE TABLE IF NOT EXISTS cis_route_books (                -- which reader reads which route in which month
    id BIGSERIAL PRIMARY KEY, period DATE NOT NULL, zone TEXT, route TEXT NOT NULL, reader TEXT NOT NULL, accounts INTEGER NOT NULL DEFAULT 0,
    assigned_by TEXT NOT NULL, assigned_at TIMESTAMPTZ NOT NULL DEFAULT now(), override_reason TEXT, note TEXT, UNIQUE (period, route)
);
CREATE INDEX IF NOT EXISTS ix_route_books_reader ON cis_route_books (period, lower(reader));
CREATE TABLE IF NOT EXISTS cis_order_assignments (          -- every (re)assignment of a disconnection / reconnection order
    id BIGSERIAL PRIMARY KEY, order_id BIGINT NOT NULL, order_no TEXT NOT NULL, from_user TEXT, to_user TEXT NOT NULL, planned_on DATE,
    reason TEXT, by_user TEXT NOT NULL, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sys_devices (                    -- phones signed in to the employee app (the administrator can block one)
    id BIGSERIAL PRIMARY KEY, username TEXT NOT NULL, device_id TEXT NOT NULL, label TEXT, platform TEXT, first_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen TIMESTAMPTZ NOT NULL DEFAULT now(), blocked BOOLEAN NOT NULL DEFAULT FALSE, blocked_by TEXT, UNIQUE (username, device_id)
);

-- ================================================================================================ v4.5 one ledger
-- Uploaded history (FILE) and transactions made in the system (SYSTEM) live side by side in the analytical tables, so every
-- report, analysis and account screen sees both. System rows are mirrored by triggers in the same transaction as the source;
-- a file never overwrites a system row and a system row is not mirrored when the same receipt / invoice came by file.
ALTER TABLE collections ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'FILE';      -- FILE | SYSTEM
ALTER TABLE collections ADD COLUMN IF NOT EXISTS src_id BIGINT;                            -- cis_payments.id
ALTER TABLE sales ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'FILE';
ALTER TABLE sales ADD COLUMN IF NOT EXISTS src_id BIGINT;                                  -- cis_invoices.id
ALTER TABLE billing_listing ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'FILE';
CREATE INDEX IF NOT EXISTS ix_coll_ref ON collections (reference);
CREATE INDEX IF NOT EXISTS ix_coll_code ON collections (rcpt_code);
CREATE INDEX IF NOT EXISTS ix_coll_date ON collections (rcpt_date);
CREATE INDEX IF NOT EXISTS ix_coll_src ON collections (src_id) WHERE origin = 'SYSTEM';
CREATE INDEX IF NOT EXISTS ix_sales_src ON sales (src_id) WHERE origin = 'SYSTEM';
CREATE INDEX IF NOT EXISTS ix_listing_origin ON billing_listing (period, origin);

-- a receipt taken in the system: one collections row per bill type (split like the account's latest bill), a reversal books
-- a negative row on the day it is reversed
CREATE OR REPLACE FUNCTION ledger_mirror_payment() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE nm TEXT; cat TEXT; tot NUMERIC; inv BIGINT; r RECORD; left_ NUMERIC; n INT; i INT := 0; part NUMERIC; lbl TEXT;
BEGIN
  IF NEW.acc_no IS NULL OR NEW.amount = 0 THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND NEW.status = 'REVERSED' AND OLD.status = 'POSTED' THEN
    INSERT INTO collections (rcpt_code, reference, acc_no, account_name, bill_type, amount, rcpt_date, period, category, origin, src_id)
      SELECT rcpt_code || '/REV', reference, acc_no, account_name, bill_type, -amount, current_date, date_trunc('month', current_date)::date,
             category, 'SYSTEM', src_id FROM collections WHERE origin = 'SYSTEM' AND src_id = NEW.id AND amount > 0;
    RETURN NEW;
  END IF;
  IF NEW.status <> 'POSTED' THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND OLD.acc_no IS NOT NULL THEN RETURN NEW; END IF;          -- already mirrored
  IF EXISTS (SELECT 1 FROM collections WHERE origin = 'SYSTEM' AND src_id = NEW.id) THEN RETURN NEW; END IF;
  -- the same money already came in an uploaded collections file: the file row stands for it
  IF NEW.reference IS NOT NULL AND EXISTS (SELECT 1 FROM collections WHERE origin = 'FILE' AND reference = NEW.reference AND acc_no = NEW.acc_no) THEN
    RETURN NEW;
  END IF;
  SELECT name, category INTO nm, cat FROM cis_accounts WHERE acc_no = NEW.acc_no;
  lbl := CASE NEW.method WHEN 'DEPOSIT' THEN 'Deposit applied' WHEN 'REFUND' THEN 'Refund' ELSE NULL END;
  IF lbl IS NULL THEN
    SELECT id INTO inv FROM cis_invoices WHERE acc_no = NEW.acc_no AND status = 'ISSUED' AND amount > 0 ORDER BY inv_date DESC, id DESC LIMIT 1;
    SELECT sum(amount), count(DISTINCT bill_type) INTO tot, n FROM cis_invoice_lines WHERE invoice_id = inv AND amount > 0;
  END IF;
  IF lbl IS NOT NULL OR inv IS NULL OR coalesce(tot, 0) <= 0 THEN
    INSERT INTO collections (rcpt_code, reference, acc_no, account_name, bill_type, amount, rcpt_date, period, category, origin, src_id)
    VALUES (NEW.receipt_no, NEW.reference, NEW.acc_no, nm, coalesce(lbl, 'Water Bill'), NEW.amount, NEW.paid_at::date,
            date_trunc('month', NEW.paid_at)::date, cat, 'SYSTEM', NEW.id);
    RETURN NEW;
  END IF;
  left_ := NEW.amount;
  FOR r IN SELECT coalesce(bt.name, l.bill_type) btn, sum(l.amount) amt FROM cis_invoice_lines l LEFT JOIN cis_bill_types bt ON bt.code = l.bill_type
           WHERE l.invoice_id = inv AND l.amount > 0 GROUP BY 1 ORDER BY 2 DESC LOOP
    i := i + 1;
    part := CASE WHEN i = n THEN left_ ELSE round(NEW.amount * r.amt / tot, 2) END;
    left_ := left_ - part;
    INSERT INTO collections (rcpt_code, reference, acc_no, account_name, bill_type, amount, rcpt_date, period, category, origin, src_id)
    VALUES (NEW.receipt_no, NEW.reference, NEW.acc_no, nm, r.btn, part, NEW.paid_at::date, date_trunc('month', NEW.paid_at)::date, cat, 'SYSTEM', NEW.id);
  END LOOP;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_ledger_payment ON cis_payments;
CREATE TRIGGER tg_ledger_payment AFTER INSERT OR UPDATE OF status, acc_no ON cis_payments FOR EACH ROW EXECUTE FUNCTION ledger_mirror_payment();

-- an invoice issued in the system: one sales row per bill type (the sales report's grain); cancelled → the rows go
CREATE OR REPLACE FUNCTION ledger_mirror_invoice(iid BIGINT) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  DELETE FROM sales WHERE origin = 'SYSTEM' AND src_id = iid;
  INSERT INTO sales (invoice_code, invo_date, period, acc_no, account_name, status, category, username, amount, balance, bill_type,
                     scheme, zone, service, route, origin, src_id)
  SELECT i.invoice_no, i.inv_date, coalesce(i.period, date_trunc('month', i.inv_date)::date), i.acc_no, coalesce(a.name, i.customer), a.status,
         a.category, i.created_by, sum(l.amount), NULL, coalesce(bt.name, l.bill_type), a.scheme, a.zone, a.service, a.route, 'SYSTEM', i.id
  FROM cis_invoices i JOIN cis_invoice_lines l ON l.invoice_id = i.id LEFT JOIN cis_bill_types bt ON bt.code = l.bill_type
  LEFT JOIN cis_accounts a ON a.acc_no = i.acc_no
  WHERE i.id = iid AND i.status IN ('ISSUED', 'CANCEL_PENDING')
    AND NOT EXISTS (SELECT 1 FROM sales f WHERE f.origin = 'FILE' AND f.invoice_code = i.invoice_no)   -- came by file: the file rows stand
  GROUP BY i.invoice_no, i.inv_date, i.period, i.acc_no, a.name, i.customer, a.status, a.category, i.created_by, coalesce(bt.name, l.bill_type),
           a.scheme, a.zone, a.service, a.route, i.id;
END $$;
CREATE OR REPLACE FUNCTION tg_ledger_invoice_line() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM ledger_mirror_invoice(NEW.invoice_id); RETURN NEW; END $$;
CREATE OR REPLACE FUNCTION tg_ledger_invoice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM ledger_mirror_invoice(NEW.id); RETURN NEW; END $$;
DROP TRIGGER IF EXISTS tg_ledger_invoice_line ON cis_invoice_lines;
CREATE TRIGGER tg_ledger_invoice_line AFTER INSERT OR UPDATE ON cis_invoice_lines FOR EACH ROW EXECUTE FUNCTION tg_ledger_invoice_line();
DROP TRIGGER IF EXISTS tg_ledger_invoice ON cis_invoices;
CREATE TRIGGER tg_ledger_invoice AFTER UPDATE OF status, amount ON cis_invoices FOR EACH ROW EXECUTE FUNCTION tg_ledger_invoice();

-- bank and M-Pesa statement reconciliation by period (v4.5)
CREATE TABLE IF NOT EXISTS cis_recon_runs (
    id BIGSERIAL PRIMARY KEY, run_no TEXT UNIQUE NOT NULL, channel TEXT NOT NULL, bank_account TEXT, period_from DATE NOT NULL, period_to DATE NOT NULL,
    file_name TEXT, file_hash TEXT, format TEXT, status TEXT NOT NULL DEFAULT 'DRAFT', stats JSONB, opening_balance NUMERIC, closing_balance NUMERIC,
    uploaded_by TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), approved_by TEXT, approved_at TIMESTAMPTZ, note TEXT
);
CREATE TABLE IF NOT EXISTS cis_recon_items (
    id BIGSERIAL PRIMARY KEY, run_id BIGINT NOT NULL REFERENCES cis_recon_runs(id) ON DELETE CASCADE,
    side TEXT NOT NULL,                       -- STATEMENT | SYSTEM
    line_no INTEGER, txn_date DATE, txn_ref TEXT, details TEXT, payer TEXT, acc_hint TEXT, amount NUMERIC NOT NULL, line_key TEXT,
    status TEXT NOT NULL,                     -- MATCHED, PROBABLE, AMOUNT_DIFF, STATEMENT_ONLY, SYSTEM_ONLY, EXCLUDED, DUPLICATE
    how TEXT, receipt_refs TEXT[], receipt_amount NUMERIC, origin TEXT, acc_no TEXT, note TEXT, resolved_by TEXT, resolved_at TIMESTAMPTZ,
    action TEXT
);
CREATE INDEX IF NOT EXISTS ix_recon_items_run ON cis_recon_items (run_id, status);
CREATE INDEX IF NOT EXISTS ix_recon_items_key ON cis_recon_items (line_key);

-- ================================================================================================ v4.6 customer self-service
CREATE TABLE IF NOT EXISTS portal_preferences (
    user_id BIGINT NOT NULL, acc_no TEXT NOT NULL, prefs JSONB NOT NULL DEFAULT '{}'::jsonb, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, acc_no)
);
-- a payment reaching an account tells every customer who has it linked, in the same transaction as the receipt
CREATE OR REPLACE FUNCTION portal_notify_payment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = 'POSTED' AND NEW.acc_no IS NOT NULL AND NEW.amount > 0 AND (TG_OP = 'INSERT' OR OLD.acc_no IS NULL) THEN
    INSERT INTO portal_notifications (user_id, acc_no, title, body, link)
    SELECT pa.user_id, NEW.acc_no, 'Payment received: KES ' || to_char(NEW.amount, 'FM999,999,990'),
           'Receipt ' || NEW.receipt_no || ' on account ' || NEW.acc_no || coalesce(' (' || NEW.reference || ')', '') || '. Thank you.',
           '/portal/account/' || NEW.acc_no || '?tab=payments'
    FROM portal_accounts pa WHERE pa.acc_no = NEW.acc_no AND pa.status = 'LINKED';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_portal_payment ON cis_payments;
CREATE TRIGGER tg_portal_payment AFTER INSERT OR UPDATE OF acc_no ON cis_payments FOR EACH ROW EXECUTE FUNCTION portal_notify_payment();
CREATE INDEX IF NOT EXISTS ix_readings_self ON cis_readings (acc_no, period) WHERE source = 'SELF';

-- ================================================================================================ v4.9 verified sign-up and sign-in
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS vid TEXT;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS superseded BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS locked BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS outbox_id BIGINT;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS ip TEXT;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS acc_no TEXT;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS user_id INTEGER;
ALTER TABLE portal_otps ADD COLUMN IF NOT EXISTS verified_at TIMESTAMPTZ;
CREATE UNIQUE INDEX IF NOT EXISTS ux_portal_otps_vid ON portal_otps (vid) WHERE vid IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_portal_otps_phone ON portal_otps (phone, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_portal_otps_ip ON portal_otps (ip, created_at DESC);
CREATE TABLE IF NOT EXISTS portal_otp_failures (id BIGSERIAL PRIMARY KEY, phone TEXT NOT NULL, at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ix_portal_otp_fail ON portal_otp_failures (phone, at DESC);
CREATE TABLE IF NOT EXISTS portal_pow_used (sig TEXT PRIMARY KEY, expires_at TIMESTAMPTZ NOT NULL);
CREATE TABLE IF NOT EXISTS portal_trusted_devices (
    id BIGSERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES portal_users(id) ON DELETE CASCADE, token_hash TEXT UNIQUE NOT NULL, label TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(), last_seen TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL,
    revoked BOOLEAN NOT NULL DEFAULT FALSE
);
ALTER TABLE portal_accounts ADD COLUMN IF NOT EXISTS method TEXT;          -- PHONE (registered number), OWNER_CODE (code to the account's phone), STAFF
ALTER TABLE portal_accounts ADD COLUMN IF NOT EXISTS revoked_reason TEXT;
CREATE INDEX IF NOT EXISTS ix_accounts_mobile9 ON cis_accounts (right(regexp_replace(coalesce(mobile,''),'\D','','g'),9));
CREATE INDEX IF NOT EXISTS ix_accounts_mobile2_9 ON cis_accounts (right(regexp_replace(coalesce(mobile2,''),'\D','','g'),9));

-- v4.10 ----------------------------------------------------------------------------------------------------------
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS request_from TEXT;          -- OWNER, TENANT, INSTITUTION, GOVERNMENT
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS scheme TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS route TEXT;
ALTER TABLE cis_leads ADD COLUMN IF NOT EXISTS crm_ticket TEXT;            -- the linked Customer care ticket
CREATE INDEX IF NOT EXISTS ix_leads_ticket ON cis_leads (crm_ticket);
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS stage TEXT;          -- v4.10 closure workflow (NULL = older one-step terminations)
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS stage_at TIMESTAMPTZ;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS stage_log JSONB;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS crm_ticket TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS request_ref TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS meter_removed_no TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS meter_condition TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS meter_removed_by TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS meter_removed_at TIMESTAMPTZ;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS removal_reading NUMERIC;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS refund_mode TEXT;     -- CASH, TRANSFER, NONE
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS transfer_acc TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS otp_vid TEXT;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS otp_verified_at TIMESTAMPTZ;
ALTER TABLE cis_terminations ADD COLUMN IF NOT EXISTS transfer_receipt TEXT;
CREATE INDEX IF NOT EXISTS ix_terminations_stage ON cis_terminations (stage);
ALTER TABLE cis_meter_stock ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
-- v4.10: one way to write units (app/units.py): KES, m³, kWh, No.
UPDATE kpi_defs SET unit = regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(unit,
         '(^|/)(kshs?\.?|kes)($|/)', '\1KES\3', 'gi'), '(^|/)m3($|/)', '\1m³\2', 'gi'), '(^|/)kwh($|/)', '\1kWh\2', 'gi'),
         '(^|/)(no\.?|#)$', '\1No.', 'gi'), '^days?$', 'days', 'i'), '^hours?$', 'hours', 'i')
 WHERE unit ~* '(ksh|kes|m3|kwh|^no\.?$|/no$|^#$|^days?$|^hours?$)' AND unit IS DISTINCT FROM
       regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(unit,
         '(^|/)(kshs?\.?|kes)($|/)', '\1KES\3', 'gi'), '(^|/)m3($|/)', '\1m³\2', 'gi'), '(^|/)kwh($|/)', '\1kWh\2', 'gi'),
         '(^|/)(no\.?|#)$', '\1No.', 'gi'), '^days?$', 'days', 'i'), '^hours?$', 'hours', 'i');
-- v4.11: debt ageing by bill type reads a month's invoices per account
CREATE INDEX IF NOT EXISTS ix_sales_acc_period ON sales (acc_no, period);

-- v4.11.1 security fixes: payer-consent codes are limited (wrong tries, codes sent per case)
ALTER TABLE cis_money_cases ADD COLUMN IF NOT EXISTS consent_tries INTEGER NOT NULL DEFAULT 0;
ALTER TABLE cis_money_cases ADD COLUMN IF NOT EXISTS consent_sends INTEGER NOT NULL DEFAULT 1;
-- v4.11.1: complaint-tracking codes keep their wrong-try count across re-sends and are throttled
ALTER TABLE crm.otp ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE crm.otp ADD COLUMN IF NOT EXISTS sends INTEGER NOT NULL DEFAULT 1;
-- v4.11.1: debt ageing / billed-not-paying read every posted month of each account: a narrow covering index lets them scan
-- the index alone instead of the whole (wide) listing table
CREATE INDEX IF NOT EXISTS ix_listing_age ON billing_listing (stage, acc_no, period) INCLUDE (total_bill, closing_bal);
-- v4.11.1: billed-not-paying finds each account's last payment month: read in order from the index, not the whole table
CREATE INDEX IF NOT EXISTS ix_coll_acc_period ON collections (acc_no, period) INCLUDE (rcpt_date, amount);

-- v4.13: every foreign key gets an index on its column, so deleting or re-loading an upload (or a user, version, request)
-- finds the dependent rows through the index instead of scanning the table (baseline v4.12, fix 5)
CREATE INDEX IF NOT EXISTS ix_sales_upload ON sales (upload_id);
CREATE INDEX IF NOT EXISTS ix_coll_upload ON collections (upload_id);
CREATE INDEX IF NOT EXISTS ix_listing_upload ON billing_listing (upload_id);
CREATE INDEX IF NOT EXISTS ix_adj_upload ON adjustments (upload_id);
CREATE INDEX IF NOT EXISTS ix_sbm_upload ON sewer_billing_method (upload_id);
CREATE INDEX IF NOT EXISTS ix_mloads_upload ON monthly_loads (upload_id);
CREATE INDEX IF NOT EXISTS ix_gl_net_upload ON gl_net (upload_id);
CREATE INDEX IF NOT EXISTS ix_gl_opening_upload ON gl_opening (upload_id);
CREATE INDEX IF NOT EXISTS ix_kpi_targets_version ON kpi_targets (version_id);
CREATE INDEX IF NOT EXISTS ix_budget_versions_parent ON budget_versions (parent_id);
CREATE INDEX IF NOT EXISTS ix_budget_line_changes_version ON budget_line_changes (version_id);
CREATE INDEX IF NOT EXISTS ix_prep_cycles_version ON prep_cycles (version_id);
CREATE INDEX IF NOT EXISTS ix_prep_actions_submission ON prep_actions (submission_id);
CREATE INDEX IF NOT EXISTS ix_validation_runs_tariff ON validation_runs (tariff_id);
CREATE INDEX IF NOT EXISTS ix_rf_frameworks_based_on ON rf_frameworks (based_on);
CREATE INDEX IF NOT EXISTS ix_sys_users_profile ON sys_users (profile_id);
CREATE INDEX IF NOT EXISTS ix_sys_sessions_user ON sys_sessions (user_id);
CREATE INDEX IF NOT EXISTS ix_portal_sessions_user ON portal_sessions (user_id);
CREATE INDEX IF NOT EXISTS ix_portal_trusted_devices_user ON portal_trusted_devices (user_id);
CREATE INDEX IF NOT EXISTS ix_cis_request_notes_request ON cis_request_notes (request_id);
CREATE INDEX IF NOT EXISTS ix_crm_category_parent ON crm.category (parent_id);

-- v4.13: query statistics (needs shared_preload_libraries=pg_stat_statements, set in docker-compose.yml). Skipped quietly when
-- the server does not preload it or the database user may not create extensions.
DO $$ BEGIN
    IF current_setting('shared_preload_libraries') LIKE '%pg_stat_statements%' THEN
        CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN NULL;
END $$;

-- =====================================================================================================================
-- v4.14: the posting engine (ERP roadmap Phase 0, baseline fix 1). One ledger: every module posts through gl.posting.post_event,
-- idempotent on (source, source_id, version). Posted lines are never changed or deleted; a new version reverses the old one.
-- =====================================================================================================================
ALTER TABLE gl_accounts ADD COLUMN IF NOT EXISTS provisional BOOLEAN NOT NULL DEFAULT FALSE;   -- created by the ERP, BC number not yet known
-- control accounts the billing rules need; Business Central's balance-sheet numbers replace them (Posting rules screen)
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional) VALUES
    ('P-1200', 'Trade receivables - customers (provisional)', 'POSTING', 'ASSET', TRUE, 9000, TRUE),
    ('P-2300', 'Customer deposits (provisional)', 'POSTING', 'LIABILITY', TRUE, 9001, TRUE),
    ('P-9999', 'Posting suspense - unmapped (provisional)', 'POSTING', 'ASSET', TRUE, 9002, TRUE)
ON CONFLICT (account_no) DO NOTHING;

CREATE TABLE IF NOT EXISTS gl_periods (
    period      DATE PRIMARY KEY,                      -- first day of the month; a month with no row is open
    status      TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    changed_by  TEXT,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    note        TEXT
);

CREATE TABLE IF NOT EXISTS posting_rules (
    id              SERIAL PRIMARY KEY,
    event_type      TEXT NOT NULL,                     -- BILLING (later RECEIPT, ADJUSTMENT, ...)
    bill_type       TEXT,                              -- matches the bill type name, case-insensitive; NULL = any
    category_like   TEXT,                              -- ILIKE pattern on the customer category; NULL = any
    acc_no          TEXT,                              -- one customer account; NULL = any
    priority        INTEGER NOT NULL DEFAULT 100,      -- the lowest number that matches wins
    debit_account   TEXT NOT NULL REFERENCES gl_accounts(account_no),
    credit_account  TEXT NOT NULL REFERENCES gl_accounts(account_no),
    note            TEXT,
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_posting_rules_debit ON posting_rules (debit_account);
CREATE INDEX IF NOT EXISTS ix_posting_rules_credit ON posting_rules (credit_account);

CREATE TABLE IF NOT EXISTS gl_postings (
    id              BIGSERIAL PRIMARY KEY,
    source          TEXT NOT NULL,                     -- e.g. billing
    source_id       TEXT NOT NULL,                     -- e.g. 2026-11 (the billing month)
    version         INTEGER NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'ORIGINAL' CHECK (kind IN ('ORIGINAL', 'REVERSAL')),
    status          TEXT NOT NULL DEFAULT 'POSTED' CHECK (status IN ('POSTED', 'REVERSED')),
    event_type      TEXT NOT NULL,
    period          DATE NOT NULL,
    posting_date    DATE NOT NULL,
    description     TEXT,
    fingerprint     TEXT,                              -- hash of the lines: the same content is never posted twice
    total           NUMERIC NOT NULL,                  -- sum of debits
    reverses_id     BIGINT REFERENCES gl_postings(id),
    reason          TEXT,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, source_id, version, kind)
);
CREATE INDEX IF NOT EXISTS ix_gl_postings_period ON gl_postings (period);
CREATE INDEX IF NOT EXISTS ix_gl_postings_reverses ON gl_postings (reverses_id);

CREATE TABLE IF NOT EXISTS gl_posting_lines (
    posting_id   BIGINT NOT NULL REFERENCES gl_postings(id),
    line         INTEGER NOT NULL,
    account_no   TEXT NOT NULL REFERENCES gl_accounts(account_no),
    debit        NUMERIC NOT NULL DEFAULT 0 CHECK (debit >= 0),
    credit       NUMERIC NOT NULL DEFAULT 0 CHECK (credit >= 0),
    -- dimensions (roadmap: scheme / department / fund / project / zone)
    scheme       TEXT,
    zone         TEXT,
    department   TEXT,                                 -- cost centre: WATER, SEWER, LEVY ...
    fund         TEXT,
    project      TEXT,
    bill_type    TEXT,                                 -- analysis only
    rule_id      INTEGER,
    memo         TEXT,
    PRIMARY KEY (posting_id, line),
    CHECK (debit = 0 OR credit = 0)
);
CREATE INDEX IF NOT EXISTS ix_gl_posting_lines_account ON gl_posting_lines (account_no);

-- every posting balances (checked at commit, after all its lines are in)
CREATE OR REPLACE FUNCTION gl_posting_balanced() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d NUMERIC; c NUMERIC;
BEGIN
    SELECT coalesce(sum(debit), 0), coalesce(sum(credit), 0) INTO d, c FROM gl_posting_lines WHERE posting_id = NEW.posting_id;
    IF round(d, 2) <> round(c, 2) THEN
        RAISE EXCEPTION 'posting % does not balance: debits % credits %', NEW.posting_id, d, c;
    END IF;
    RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS tg_gl_posting_balanced ON gl_posting_lines;
CREATE CONSTRAINT TRIGGER tg_gl_posting_balanced AFTER INSERT ON gl_posting_lines
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION gl_posting_balanced();

-- posted lines are permanent; a posting may only change from POSTED to REVERSED
CREATE OR REPLACE FUNCTION gl_posting_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'gl_posting_lines' THEN
        RAISE EXCEPTION 'posted ledger lines cannot be changed or deleted; post a reversal';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'postings cannot be deleted; post a reversal';
    END IF;
    IF NOT (OLD.status = 'POSTED' AND NEW.status = 'REVERSED' AND OLD.kind = 'ORIGINAL')
       OR (to_jsonb(NEW) - 'status') <> (to_jsonb(OLD) - 'status') THEN
        RAISE EXCEPTION 'a posting can only be marked reversed';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS tg_gl_posting_lines_immutable ON gl_posting_lines;
CREATE TRIGGER tg_gl_posting_lines_immutable BEFORE UPDATE OR DELETE ON gl_posting_lines
    FOR EACH ROW EXECUTE FUNCTION gl_posting_immutable();
DROP TRIGGER IF EXISTS tg_gl_postings_immutable ON gl_postings;
CREATE TRIGGER tg_gl_postings_immutable BEFORE UPDATE OR DELETE ON gl_postings
    FOR EACH ROW EXECUTE FUNCTION gl_posting_immutable();

-- the billing rules are seeded by gl.posting.seed_rules (only rules whose accounts exist, never over finance's changes)

-- v4.15: receipts and adjustments post too. Receipts land in M-Pesa or bank clearing (provisional until Business Central's
-- numbers are added); a rule can match the receipt channel (MPESA / BANK) or the adjustment type (CR / DR).
ALTER TABLE posting_rules ADD COLUMN IF NOT EXISTS channel TEXT;
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional) VALUES
    ('P-1110', 'M-Pesa paybill collections (provisional)', 'POSTING', 'ASSET', TRUE, 8990, TRUE),
    ('P-1120', 'Bank collections (provisional)', 'POSTING', 'ASSET', TRUE, 8991, TRUE)
ON CONFLICT (account_no) DO NOTHING;

-- v4.16: posting engine settings (automatic posting after uploads)
CREATE TABLE IF NOT EXISTS gl_settings (
    key         TEXT PRIMARY KEY,
    value       JSONB NOT NULL,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- v4.17: the approvals service (baseline fix 2, stage 1): approval levels, levels given, and the approvals log
CREATE TABLE IF NOT EXISTS approval_levels (
    kind        TEXT PRIMARY KEY,
    levels      INTEGER NOT NULL CHECK (levels BETWEEN 1 AND 5),
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS approval_steps (
    id          BIGSERIAL PRIMARY KEY,
    kind        TEXT NOT NULL,
    ref         TEXT NOT NULL,
    level       INTEGER NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('LEVEL', 'USED')),
    by_user     TEXT NOT NULL,
    note        TEXT,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_approval_steps_ref ON approval_steps (kind, ref) WHERE status = 'LEVEL';
CREATE TABLE IF NOT EXISTS approval_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind        TEXT NOT NULL,
    ref         TEXT,
    action      TEXT NOT NULL,      -- LEVELS, SELF_APPROVAL_REFUSED, SECOND_LEVEL_REFUSED
    by_user     TEXT,
    detail      JSONB
);
CREATE INDEX IF NOT EXISTS ix_approval_log_at ON approval_log (at DESC);
-- move the levels set before v4.17 (cis_settings 'approvals') and any level waiting for the next approver (cis_approvals 'gate:…')
DO $$
BEGIN
    INSERT INTO approval_levels (kind, levels, updated_by)
    SELECT j.key, greatest(1, least(5, (j.value #>> '{}')::int)), 'moved from settings (v4.17)'
    FROM cis_settings s, jsonb_each(CASE WHEN jsonb_typeof(s.value) = 'object' THEN s.value ELSE '{}'::jsonb END) j
    WHERE s.key = 'approvals' AND j.key NOT IN ('receipt_transfer', 'receipt_reversal', 'payment_plan')
      AND (j.value #>> '{}') ~ '^[0-9]+$'
    ON CONFLICT (kind) DO NOTHING;
    IF NOT EXISTS (SELECT 1 FROM approval_steps) THEN
        INSERT INTO approval_steps (kind, ref, level, status, by_user, note, at)
        SELECT substr(entity, 6), ref, level, CASE WHEN decision = 'LEVEL' THEN 'LEVEL' ELSE 'USED' END, by_user, note, at
        FROM cis_approvals WHERE entity LIKE 'gate:%' AND decision IN ('LEVEL', 'USED');
    END IF;
END $$;

-- v4.17: tariffs record who drafted (last changed) and who approved them (two-person rule)
ALTER TABLE tariffs ADD COLUMN IF NOT EXISTS drafted_by TEXT;
ALTER TABLE tariffs ADD COLUMN IF NOT EXISTS approved_by TEXT;

-- ================================================================================================ v4.18: the general ledger module
-- Chart of accounts kept in the ERP: an account can be blocked, and a control account (direct_posting = FALSE) takes postings
-- only from the posting engine's sources (billing, receipts, adjustments, ...), never from a manual journal.
ALTER TABLE gl_accounts ADD COLUMN IF NOT EXISTS blocked BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE gl_accounts ADD COLUMN IF NOT EXISTS direct_posting BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE gl_accounts ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'BC';          -- BC (from a trial balance) | ERP (made here)
ALTER TABLE gl_accounts ADD COLUMN IF NOT EXISTS replaced_by TEXT;                           -- a provisional account's real number
ALTER TABLE gl_accounts ADD COLUMN IF NOT EXISTS note TEXT;
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-3000', 'Retained earnings (provisional)', 'POSTING', 'EQUITY', TRUE, 9003, TRUE, 'ERP'),
    ('P-9998', 'Opening balance difference (provisional)', 'POSTING', 'EQUITY', TRUE, 9004, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
UPDATE gl_accounts SET origin = 'ERP' WHERE account_no LIKE 'P-%' AND origin <> 'ERP';
-- the control accounts the engine posts to: no manual journal may touch them (set once; finance can change it afterwards)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v418_controls') THEN
        UPDATE gl_accounts SET direct_posting = FALSE WHERE account_no IN ('P-1200', 'P-1110', 'P-1120', 'P-2300', 'P-9999');
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v418_controls', 'true', 'v4.18');
    END IF;
END $$;

-- Dimensions: five named ones and two that finance names (dim6, dim7). A closed list only takes values in gl_dimension_values.
CREATE TABLE IF NOT EXISTS gl_dimensions (
    code         TEXT PRIMARY KEY CHECK (code IN ('scheme', 'zone', 'department', 'fund', 'project', 'dim6', 'dim7')),
    label        TEXT NOT NULL,
    active       BOOLEAN NOT NULL DEFAULT TRUE,
    closed_list  BOOLEAN NOT NULL DEFAULT FALSE,
    sort         INTEGER NOT NULL DEFAULT 0,
    updated_by   TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO gl_dimensions (code, label, active, sort) VALUES
    ('scheme', 'Scheme', TRUE, 1), ('zone', 'Zone', TRUE, 2), ('department', 'Department', TRUE, 3),
    ('fund', 'Fund', TRUE, 4), ('project', 'Project', TRUE, 5), ('dim6', 'Dimension 6', FALSE, 6), ('dim7', 'Dimension 7', FALSE, 7)
ON CONFLICT (code) DO NOTHING;
CREATE TABLE IF NOT EXISTS gl_dimension_values (
    dimension    TEXT NOT NULL REFERENCES gl_dimensions(code),
    code         TEXT NOT NULL,
    name         TEXT,
    active       BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by   TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (dimension, code)
);
-- per account: a dimension REQUIRED or BLOCKED (no row = optional)
CREATE TABLE IF NOT EXISTS gl_account_dims (
    account_no   TEXT NOT NULL REFERENCES gl_accounts(account_no),
    dimension    TEXT NOT NULL REFERENCES gl_dimensions(code),
    rule         TEXT NOT NULL CHECK (rule IN ('REQUIRED', 'BLOCKED')),
    updated_by   TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (account_no, dimension)
);
CREATE INDEX IF NOT EXISTS ix_gl_account_dims_dim ON gl_account_dims (dimension);
ALTER TABLE gl_posting_lines ADD COLUMN IF NOT EXISTS dim6 TEXT;
ALTER TABLE gl_posting_lines ADD COLUMN IF NOT EXISTS dim7 TEXT;
CREATE INDEX IF NOT EXISTS ix_gl_postings_source ON gl_postings (source, source_id);

-- Manual journals (ERP): prepared, submitted, approved by another person, then posted through the engine (source 'journal').
CREATE TABLE IF NOT EXISTS gl_manual_journals (
    id              SERIAL PRIMARY KEY,
    no              TEXT UNIQUE,                         -- JV-000001 (set when first saved)
    kind            TEXT NOT NULL DEFAULT 'GENERAL' CHECK (kind IN ('GENERAL', 'ACCRUAL', 'RECURRING', 'OPENING', 'YEAR_END')),
    period          DATE NOT NULL,                       -- first day of the month posted to
    posting_date    DATE NOT NULL,
    description     TEXT NOT NULL,
    reference       TEXT,
    status          TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'POSTED', 'REJECTED', 'CANCELLED')),
    auto_reverse    BOOLEAN NOT NULL DEFAULT FALSE,      -- accruals: reversed on the first day of the next month
    template_id     INTEGER,
    total           NUMERIC NOT NULL DEFAULT 0,
    posting_id      BIGINT REFERENCES gl_postings(id),
    reversal_posting_id BIGINT REFERENCES gl_postings(id),
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    submitted_by    TEXT,
    submitted_at    TIMESTAMPTZ,
    approved_by     TEXT,
    approved_at     TIMESTAMPTZ,
    rejected_by     TEXT,
    rejected_at     TIMESTAMPTZ,
    reject_reason   TEXT,
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_gl_manual_journals_period ON gl_manual_journals (period, status);
CREATE INDEX IF NOT EXISTS ix_gl_manual_journals_posting ON gl_manual_journals (posting_id);
CREATE INDEX IF NOT EXISTS ix_gl_manual_journals_rposting ON gl_manual_journals (reversal_posting_id);
CREATE TABLE IF NOT EXISTS gl_manual_lines (
    journal_id   INTEGER NOT NULL REFERENCES gl_manual_journals(id) ON DELETE CASCADE,
    line         INTEGER NOT NULL,
    account_no   TEXT NOT NULL REFERENCES gl_accounts(account_no),
    debit        NUMERIC NOT NULL DEFAULT 0 CHECK (debit >= 0),
    credit       NUMERIC NOT NULL DEFAULT 0 CHECK (credit >= 0),
    memo         TEXT,
    scheme TEXT, zone TEXT, department TEXT, fund TEXT, project TEXT, dim6 TEXT, dim7 TEXT,
    PRIMARY KEY (journal_id, line),
    CHECK (debit = 0 OR credit = 0)
);
CREATE INDEX IF NOT EXISTS ix_gl_manual_lines_account ON gl_manual_lines (account_no);

-- Recurring journals: a template that makes a draft journal each month from start to end (each still needs approval).
CREATE TABLE IF NOT EXISTS gl_recurring (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT NOT NULL,
    start_period    DATE NOT NULL,
    end_period      DATE,
    lines           JSONB NOT NULL,
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    last_period     DATE,                                -- the last month a draft was made for
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_gl_manual_template_period ON gl_manual_journals (template_id, period)
    WHERE template_id IS NOT NULL AND status <> 'CANCELLED';

-- Files attached to ledger records (journal support: invoices, schedules, board minutes)
CREATE TABLE IF NOT EXISTS gl_attachments (
    id           SERIAL PRIMARY KEY,
    owner_kind   TEXT NOT NULL,                          -- journal | recurring | account
    owner_id     TEXT NOT NULL,
    filename     TEXT NOT NULL,
    mime         TEXT,
    size         INTEGER NOT NULL,
    sha256       TEXT NOT NULL,
    path         TEXT NOT NULL,
    uploaded_by  TEXT NOT NULL,
    uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_gl_attachments_owner ON gl_attachments (owner_kind, owner_id);

-- what changed in the chart, dimensions, journals and periods: who, when, old and new values, reason
CREATE TABLE IF NOT EXISTS gl_change_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    by_user     TEXT NOT NULL,
    action      TEXT NOT NULL,
    entity      TEXT,
    detail      JSONB
);
CREATE INDEX IF NOT EXISTS ix_gl_change_log_at ON gl_change_log (at DESC);
CREATE INDEX IF NOT EXISTS ix_gl_change_log_entity ON gl_change_log (entity);

-- ============================================================================================ v4.19: approvals and workflow, stage 2
-- approval chains as data: per approval kind, who may give each level, how long it may wait, and from what amount the approver
-- confirms with their password; amount bands raise the number of approvers for larger amounts (never lower than the base)
CREATE TABLE IF NOT EXISTS approval_chains (
    kind          TEXT PRIMARY KEY,
    roles         JSONB NOT NULL DEFAULT '[]'::jsonb,      -- [[profile, …] for level 1, [..] level 2, …]; an empty list = anyone with the right
    sla_hours     INTEGER CHECK (sla_hours IS NULL OR sla_hours BETWEEN 1 AND 2160),
    step_up_from  NUMERIC CHECK (step_up_from IS NULL OR step_up_from >= 0),
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS approval_bands (
    kind        TEXT NOT NULL,
    min_amount  NUMERIC NOT NULL CHECK (min_amount > 0),
    levels      INTEGER NOT NULL CHECK (levels BETWEEN 1 AND 5),
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, min_amount)
);
ALTER TABLE approval_steps ADD COLUMN IF NOT EXISTS on_behalf_of TEXT;
ALTER TABLE approval_steps ADD COLUMN IF NOT EXISTS amount NUMERIC;

-- delegation with dates: the delegate may give the delegator's approvals (approve rights only) from starts to ends inclusive
-- (Nairobi dates: it stops working at midnight); revoking ends it at once
CREATE TABLE IF NOT EXISTS approval_delegations (
    id          BIGSERIAL PRIMARY KEY,
    from_user   TEXT NOT NULL,
    to_user     TEXT NOT NULL,
    kinds       TEXT[],                                   -- NULL = every approval the delegator may give
    starts      DATE NOT NULL,
    ends        DATE NOT NULL,
    reason      TEXT NOT NULL,
    created_by  TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_by  TEXT,
    revoked_at  TIMESTAMPTZ,
    CHECK (ends >= starts),
    CHECK (lower(from_user) <> lower(to_user))
);
CREATE INDEX IF NOT EXISTS ix_approval_delegations_to ON approval_delegations (lower(to_user)) WHERE revoked_at IS NULL;

-- step-up: an approver who confirmed their password may approve high-value items for a few minutes
CREATE TABLE IF NOT EXISTS approval_stepups (
    username    TEXT PRIMARY KEY,
    until       TIMESTAMPTZ NOT NULL,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- segregation of duties as data: holding a right from side A and a right from side B in one profile (or through a delegation) is
-- a toxic combination. JUSTIFY: allowed with a recorded justification; BLOCK: refused
CREATE TABLE IF NOT EXISTS sod_rules (
    id          SERIAL PRIMARY KEY,
    code        TEXT UNIQUE NOT NULL,
    name        TEXT NOT NULL,
    side_a      JSONB NOT NULL,                           -- [[module, action], …]
    side_b      JSONB NOT NULL,
    severity    TEXT NOT NULL DEFAULT 'JUSTIFY' CHECK (severity IN ('JUSTIFY', 'BLOCK')),
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    builtin     BOOLEAN NOT NULL DEFAULT FALSE,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO sod_rules (code, name, side_a, side_b, severity, builtin, updated_by) VALUES
 ('admin_money', 'Manages users and rights and also approves money: could grant themselves what they approve',
  '[["admin","edit"],["admin","add"]]', '[["payments","approve"],["refunds","approve"],["adjustments","approve"],["revenue_l2","approve"],["gl","approve"]]', 'JUSTIFY', TRUE, 'v4.19'),
 ('receipt_reallocate', 'Receipts money and approves re-allocations / reversals above the supervisor limit',
  '[["payments","add"]]', '[["revenue_l2","approve"],["revenue_l3","approve"]]', 'JUSTIFY', TRUE, 'v4.19'),
 ('refund_both', 'Requests and approves refunds (the transaction check still stops the same person, but the role should not hold both)',
  '[["refunds","add"]]', '[["refunds","approve"]]', 'JUSTIFY', TRUE, 'v4.19'),
 ('audit_originates', 'Internal audit also originates money transactions it reviews',
  '[["integrity","approve"]]', '[["payments","add"],["refunds","add"],["adjustments","add"]]', 'JUSTIFY', TRUE, 'v4.19'),
 ('limits_and_payments', 'Approves policy limits and also the transactions those limits govern',
  '[["config","approve"]]', '[["payments","approve"]]', 'JUSTIFY', TRUE, 'v4.19'),
 ('gl_prepare_approve', 'Prepares and approves ledger journals (the journal check still stops the same person on one journal)',
  '[["gl","add"]]', '[["gl","approve"]]', 'JUSTIFY', TRUE, 'v4.19'),
 ('audit_trail_admin', 'Reviews the audit trail and manages the users whose actions it records',
  '[["audit","view"]]', '[["admin","edit"]]', 'JUSTIFY', TRUE, 'v4.19')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.20: documents (records management)
-- one store for every file in the system: content-addressed versions, text for search (extracted or OCR), links to the records
-- they belong to, retention by document type, legal holds, approved disposal with a destruction certificate, scan cover sheets
CREATE TABLE IF NOT EXISTS dms_types (
    code            TEXT PRIMARY KEY,
    label           TEXT NOT NULL,
    category        TEXT NOT NULL DEFAULT 'GENERAL',     -- CUSTOMER, FINANCE, PROCUREMENT, HR, TECHNICAL, LEGAL, GENERAL
    retention_years INTEGER NOT NULL DEFAULT 7 CHECK (retention_years BETWEEN 0 AND 100),
    retention_from  TEXT NOT NULL DEFAULT 'FY_END' CHECK (retention_from IN ('CREATED', 'FY_END', 'RECORD_CLOSED', 'PERMANENT')),
    confidential    BOOLEAN NOT NULL DEFAULT FALSE,
    watermark       BOOLEAN NOT NULL DEFAULT FALSE,
    max_mb          INTEGER NOT NULL DEFAULT 20 CHECK (max_mb BETWEEN 1 AND 200),
    formats         TEXT[] NOT NULL DEFAULT ARRAY['pdf','jpg','png','tif','webp','docx','xlsx','doc','xls','csv','txt'],
    note            TEXT,
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    builtin         BOOLEAN NOT NULL DEFAULT FALSE,
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dms_documents (
    id              BIGSERIAL PRIMARY KEY,
    doc_no          TEXT UNIQUE NOT NULL,                -- DOC-2026-000123
    type            TEXT NOT NULL REFERENCES dms_types(code),
    title           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'UNFILED', 'DISPOSED')),
    version         INTEGER NOT NULL DEFAULT 1,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    doc_date        DATE,                                -- the date on the document (invoice date …), when known
    record_closed   DATE,                                -- for retention from the record's closure
    retention_until DATE,                                -- NULL = permanent
    locked          BOOLEAN NOT NULL DEFAULT FALSE,      -- the record it supports is final: no new versions, no removal
    search          TSVECTOR,
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    disposed_at     TIMESTAMPTZ,
    disposal_id     BIGINT
);
CREATE INDEX IF NOT EXISTS ix_dms_documents_search ON dms_documents USING GIN (search);
CREATE INDEX IF NOT EXISTS ix_dms_documents_type ON dms_documents (type, status);
CREATE INDEX IF NOT EXISTS ix_dms_documents_retention ON dms_documents (retention_until) WHERE status = 'ACTIVE';
CREATE TABLE IF NOT EXISTS dms_versions (
    id            BIGSERIAL PRIMARY KEY,
    document_id   BIGINT NOT NULL REFERENCES dms_documents(id),
    version       INTEGER NOT NULL,
    filename      TEXT NOT NULL,
    ext           TEXT NOT NULL,
    mime          TEXT NOT NULL,
    size          BIGINT NOT NULL,
    sha256        TEXT NOT NULL,
    path          TEXT,                                  -- relative to DATA_DIR; NULL once destroyed
    pages         INTEGER,
    thumb         TEXT,                                  -- relative to DATA_DIR
    text          TEXT,
    text_status   TEXT NOT NULL DEFAULT 'PENDING' CHECK (text_status IN ('PENDING', 'DONE', 'OCR', 'NONE', 'FAILED', 'NO_OCR')),
    text_source   TEXT,                                  -- TEXT_LAYER, OCR, DOCX, XLSX, PLAIN
    scan_status   TEXT NOT NULL DEFAULT 'NOT_SCANNED' CHECK (scan_status IN ('NOT_SCANNED', 'CLEAN', 'INFECTED')),
    note          TEXT,
    uploaded_by   TEXT NOT NULL,
    uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    destroyed_at  TIMESTAMPTZ,
    UNIQUE (document_id, version)
);
CREATE INDEX IF NOT EXISTS ix_dms_versions_sha ON dms_versions (sha256);
CREATE INDEX IF NOT EXISTS ix_dms_versions_text ON dms_versions (text_status) WHERE text_status IN ('PENDING', 'OCR');
CREATE TABLE IF NOT EXISTS dms_links (
    id            BIGSERIAL PRIMARY KEY,
    document_id   BIGINT NOT NULL REFERENCES dms_documents(id),
    record_kind   TEXT NOT NULL,                         -- ACCOUNT, APPLICATION, GL_JOURNAL, LPO, GRN, SUPPLIER_INVOICE …
    record_ref    TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'ATTACHED' CHECK (role IN ('ATTACHED', 'RELATED')),
    linked_by     TEXT NOT NULL,
    linked_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    removed_by    TEXT,
    removed_at    TIMESTAMPTZ,
    removed_why   TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_dms_links_live ON dms_links (document_id, record_kind, record_ref) WHERE removed_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_dms_links_record ON dms_links (record_kind, upper(record_ref)) WHERE removed_at IS NULL;
CREATE TABLE IF NOT EXISTS dms_access_log (
    id            BIGSERIAL PRIMARY KEY,
    document_id   BIGINT NOT NULL,
    version       INTEGER,
    action        TEXT NOT NULL,                         -- VIEW, DOWNLOAD, PREVIEW, REFUSED, UPLOAD, NEW_VERSION, LINK, UNLINK, HOLD, LIFT, EDIT, DISPOSE
    by_user       TEXT NOT NULL,
    via           TEXT,                                  -- the record the access went through
    detail        JSONB,
    at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_dms_access_doc ON dms_access_log (document_id, at DESC);
CREATE TABLE IF NOT EXISTS dms_holds (
    id            BIGSERIAL PRIMARY KEY,
    scope         TEXT NOT NULL CHECK (scope IN ('DOCUMENT', 'RECORD', 'TYPE')),
    document_id   BIGINT,
    record_kind   TEXT,
    record_ref    TEXT,
    type          TEXT,
    reason        TEXT NOT NULL,
    matter        TEXT,                                  -- case / audit / request reference
    placed_by     TEXT NOT NULL,
    placed_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    lifted_by     TEXT,
    lifted_at     TIMESTAMPTZ,
    lift_note     TEXT
);
CREATE TABLE IF NOT EXISTS dms_disposals (
    id            BIGSERIAL PRIMARY KEY,
    batch_no      TEXT UNIQUE NOT NULL,                  -- DSP-2026-0001
    status        TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED', 'DONE', 'CANCELLED')),
    note          TEXT,
    documents     INTEGER NOT NULL DEFAULT 0,
    bytes         BIGINT NOT NULL DEFAULT 0,
    proposed_by   TEXT NOT NULL,
    proposed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    certificate   TEXT                                   -- relative to DATA_DIR
);
CREATE TABLE IF NOT EXISTS dms_disposal_items (
    disposal_id   BIGINT NOT NULL REFERENCES dms_disposals(id),
    document_id   BIGINT NOT NULL REFERENCES dms_documents(id),
    retention_until DATE,
    excluded      BOOLEAN NOT NULL DEFAULT FALSE,
    excluded_why  TEXT,
    PRIMARY KEY (disposal_id, document_id)
);
CREATE TABLE IF NOT EXISTS dms_cover_sheets (
    code          TEXT PRIMARY KEY,                      -- printed as a QR code and in large letters
    record_kind   TEXT NOT NULL,
    record_ref    TEXT NOT NULL,
    type          TEXT NOT NULL,
    title         TEXT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    used          INTEGER NOT NULL DEFAULT 0,
    last_used_at  TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS dms_scan_batches (
    id            BIGSERIAL PRIMARY KEY,
    batch_no      TEXT UNIQUE NOT NULL,                  -- SCN-2026-0001
    filename      TEXT,
    pages         INTEGER NOT NULL DEFAULT 0,
    filed         INTEGER NOT NULL DEFAULT 0,
    unfiled       INTEGER NOT NULL DEFAULT 0,
    detail        JSONB NOT NULL DEFAULT '[]'::jsonb,
    uploaded_by   TEXT NOT NULL,
    uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_dms_disposal_items_doc ON dms_disposal_items (document_id);
CREATE SEQUENCE IF NOT EXISTS dms_doc_seq;
ALTER TABLE cis_documents ADD COLUMN IF NOT EXISTS dms_id BIGINT;
ALTER TABLE gl_attachments ADD COLUMN IF NOT EXISTS dms_id BIGINT;

INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 -- customers (Data Protection Act 2019: kept while the account is open, then for the period needed; see Settings)
 ('APPLICATION_FORM','Signed application form','CUSTOMER',7,'RECORD_CLOSED',FALSE,FALSE,'kept 7 years after the account closes',TRUE,'v4.20'),
 ('ID','National ID / passport','CUSTOMER',2,'RECORD_CLOSED',TRUE,TRUE,'personal data: 2 years after the account closes',TRUE,'v4.20'),
 ('KRA_PIN','KRA PIN certificate','CUSTOMER',7,'RECORD_CLOSED',TRUE,FALSE,NULL,TRUE,'v4.20'),
 ('TITLE_DEED','Title deed','CUSTOMER',7,'RECORD_CLOSED',TRUE,TRUE,NULL,TRUE,'v4.20'),
 ('ALLOTMENT_LETTER','Allotment letter','CUSTOMER',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('SALE_AGREEMENT','Sale agreement','CUSTOMER',7,'RECORD_CLOSED',TRUE,FALSE,NULL,TRUE,'v4.20'),
 ('LEASE','Lease / tenancy agreement','CUSTOMER',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('CONSENT',$$Landlord's consent$$,'CUSTOMER',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('POLICE_ABSTRACT','Police abstract','CUSTOMER',3,'CREATED',TRUE,FALSE,NULL,TRUE,'v4.20'),
 ('PHOTO','Photo','GENERAL',3,'CREATED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('CERTIFICATE','Company certificate','CUSTOMER',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('LANDLORD_ID',$$Landlord's ID / passport$$,'CUSTOMER',2,'RECORD_CLOSED',TRUE,TRUE,'personal data',TRUE,'v4.20'),
 ('DRAWING','Technical drawing (sewer plan, levels, inverts)','TECHNICAL',0,'PERMANENT',FALSE,FALSE,'as-built records are kept',TRUE,'v4.20'),
 ('BOREHOLE_PERMIT','Borehole permit / WRA approval','TECHNICAL',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('SUPPORT','Supporting document (meter test, photo, letter …)','GENERAL',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('RECEIPT','Payment receipt / M-Pesa message','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('APPROVAL_LETTER','Approval / authority letter','GENERAL',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('OTHER','Other document','GENERAL',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 -- finance (Tax Procedures Act: 5 years; PFM / audit practice: 7 years after the financial year)
 ('JOURNAL_SUPPORT','Journal support','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('SUPPLIER_INVOICE','Supplier invoice','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('PAYMENT_VOUCHER','Payment voucher','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('BANK_STATEMENT','Bank statement','FINANCE',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.20'),
 ('REMITTANCE','Remittance advice','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('TAX_CERTIFICATE','Tax / withholding certificate','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('ETIMS_INVOICE','eTIMS invoice / credit note','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('AUDIT_REPORT','Audit report / management letter','FINANCE',0,'PERMANENT',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('BUDGET','Budget / board approval','FINANCE',0,'PERMANENT',FALSE,FALSE,NULL,TRUE,'v4.20'),
 -- procurement
 ('REQUISITION','Purchase requisition','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('LPO','Local purchase order','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('GRN','Goods received note','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('TENDER','Tender document / bid','PROCUREMENT',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.20'),
 ('CONTRACT','Contract / agreement','LEGAL',7,'RECORD_CLOSED',TRUE,FALSE,'7 years after the contract ends',TRUE,'v4.20'),
 ('SUPPLIER_KYC','Supplier registration (KRA PIN, certificate, tax compliance)','PROCUREMENT',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.20'),
 -- HR
 ('HR_FILE','Staff file document','HR',7,'RECORD_CLOSED',TRUE,TRUE,'7 years after the person leaves',TRUE,'v4.20'),
 ('PAYSLIP','Payslip / payroll report','HR',7,'FY_END',TRUE,TRUE,NULL,TRUE,'v4.20'),
 -- governance
 ('BOARD_PAPER','Board paper / minutes','LEGAL',0,'PERMANENT',TRUE,FALSE,NULL,TRUE,'v4.20'),
 ('POLICY','Policy / procedure','GENERAL',0,'PERMANENT',FALSE,FALSE,NULL,TRUE,'v4.20'),
 ('CORRESPONDENCE','Letter / correspondence','GENERAL',7,'CREATED',FALSE,FALSE,NULL,TRUE,'v4.20')
ON CONFLICT (code) DO NOTHING;
-- identity papers, deeds, certificates, permits, photos and scans of signed papers are images or PDFs only (built-in types not yet changed)
UPDATE dms_types SET formats=ARRAY['pdf','jpg','png','tif','webp'] WHERE updated_by='v4.20' AND code IN ('APPLICATION_FORM','ID','KRA_PIN','TITLE_DEED',
  'ALLOTMENT_LETTER','SALE_AGREEMENT','CONSENT','POLICE_ABSTRACT','PHOTO','CERTIFICATE','LANDLORD_ID','BOREHOLE_PERMIT','RECEIPT','APPROVAL_LETTER',
  'PAYMENT_VOUCHER','REMITTANCE','TAX_CERTIFICATE','LPO','GRN','SUPPLIER_KYC','HR_FILE') AND formats <> ARRAY['pdf','jpg','png','tif','webp'];

-- ============================================================================================ v4.21: integration hub and KRA eTIMS
-- every outside system enters and leaves through the hub: connectors (with modes and non-secret settings), an encrypted secrets
-- vault, every inbound callback stored raw before it is processed, an ordered outbox with back-off, circuit breakers, a call log,
-- alerts and jobs
CREATE TABLE IF NOT EXISTS hub_connectors (
    key         TEXT PRIMARY KEY,
    enabled     BOOLEAN NOT NULL DEFAULT FALSE,
    mode        TEXT NOT NULL DEFAULT 'OFF' CHECK (mode IN ('OFF', 'SIMULATOR', 'SANDBOX', 'LIVE')),
    priority    INTEGER NOT NULL DEFAULT 100,               -- lower first, among connectors doing the same job (fallback)
    settings    JSONB NOT NULL DEFAULT '{}'::jsonb,         -- never secrets: those are in hub_secrets
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS hub_secrets (
    name        TEXT PRIMARY KEY,
    connector   TEXT,
    value_enc   BYTEA NOT NULL,
    nonce       BYTEA NOT NULL,
    hint        TEXT,                                       -- last characters only
    updated_by  TEXT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS hub_outbox (
    id              BIGSERIAL PRIMARY KEY,
    connector       TEXT NOT NULL,                          -- the job (e.g. etims); the worker picks the provider
    operation       TEXT NOT NULL,
    idem_key        TEXT UNIQUE,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    status          TEXT NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED', 'RETRYING', 'SENT', 'DEAD', 'CANCELLED', 'HELD')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_error      TEXT,
    response        JSONB,
    provider        TEXT,
    ref_kind        TEXT,
    ref             TEXT,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at         TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_hub_outbox_due ON hub_outbox (connector, id) WHERE status IN ('QUEUED', 'RETRYING');
CREATE INDEX IF NOT EXISTS ix_hub_outbox_ref ON hub_outbox (ref_kind, ref);
CREATE TABLE IF NOT EXISTS hub_inbound (
    id            BIGSERIAL PRIMARY KEY,
    connector     TEXT NOT NULL,
    external_ref  TEXT,
    status        TEXT NOT NULL DEFAULT 'RECEIVED' CHECK (status IN ('RECEIVED', 'PROCESSED', 'DUPLICATE', 'FAILED', 'REJECTED')),
    ip            TEXT,
    headers       JSONB,
    body          JSONB,
    raw           TEXT,
    signature_ok  BOOLEAN,
    attempts      INTEGER NOT NULL DEFAULT 0,
    result        JSONB,
    error         TEXT,
    duplicate_of  BIGINT,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at  TIMESTAMPTZ,
    replayed_by   TEXT,
    replayed_at   TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_hub_inbound_ref ON hub_inbound (connector, external_ref) WHERE status <> 'DUPLICATE' AND status <> 'REJECTED' AND external_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_hub_inbound_at ON hub_inbound (connector, received_at DESC);
CREATE TABLE IF NOT EXISTS hub_calls (
    id          BIGSERIAL PRIMARY KEY,
    connector   TEXT NOT NULL,
    operation   TEXT,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    ms          INTEGER,
    ok          BOOLEAN NOT NULL,
    http_status INTEGER,
    error       TEXT,
    outbox_id   BIGINT,
    inbound_id  BIGINT
);
CREATE INDEX IF NOT EXISTS ix_hub_calls ON hub_calls (connector, at DESC);
CREATE TABLE IF NOT EXISTS hub_breakers (
    connector   TEXT PRIMARY KEY,
    state       TEXT NOT NULL DEFAULT 'CLOSED' CHECK (state IN ('CLOSED', 'OPEN', 'HALF_OPEN')),
    failures    INTEGER NOT NULL DEFAULT 0,
    opened_at   TIMESTAMPTZ,
    retry_at    TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS hub_alerts (
    id          BIGSERIAL PRIMARY KEY,
    code        TEXT NOT NULL,
    connector   TEXT,
    severity    TEXT NOT NULL DEFAULT 'WARN' CHECK (severity IN ('INFO', 'WARN', 'CRITICAL')),
    message     TEXT NOT NULL,
    count       INTEGER NOT NULL DEFAULT 1,
    first_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    resolved_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_hub_alerts_open ON hub_alerts (code, coalesce(connector, '')) WHERE resolved_at IS NULL;
CREATE TABLE IF NOT EXISTS hub_jobs (
    key         TEXT PRIMARY KEY,
    last_run    TIMESTAMPTZ,
    last_ok     BOOLEAN,
    last_result JSONB,
    runs        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS hub_log (
    id          BIGSERIAL PRIMARY KEY,
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    by_user     TEXT NOT NULL,
    action      TEXT NOT NULL,                              -- SETTINGS, SECRET_SET, SECRET_CLEARED, REPLAY, RETRY, CANCEL, RESOLVE, TEST
    connector   TEXT,
    detail      JSONB
);

-- KRA eTIMS: the item map the tax adviser approves, the documents signed (sales, credit notes), purchases from KRA, checks
CREATE TABLE IF NOT EXISTS etims_items (
    item_key      TEXT PRIMARY KEY,                         -- BILL:WATER, BILL:SEWER … (what the billing system sells)
    description   TEXT NOT NULL,
    treatment     TEXT NOT NULL DEFAULT 'SUPPLY' CHECK (treatment IN ('SUPPLY', 'EXCLUDED')),   -- EXCLUDED: not a supply (refundable deposit)
    item_cd       TEXT,                                     -- KRA item code (e.g. KE2NTU0000001)
    item_cls_cd   TEXT,                                     -- KRA item classification (UNSPSC based)
    tax_ty_cd     TEXT CHECK (tax_ty_cd IS NULL OR tax_ty_cd IN ('A', 'B', 'C', 'D', 'E')),   -- A exempt · B 16% · C 0% · D non-VAT · E 8%
    pkg_unit_cd   TEXT NOT NULL DEFAULT 'NT',
    qty_unit_cd   TEXT NOT NULL DEFAULT 'U',
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED')),
    registered    BOOLEAN NOT NULL DEFAULT FALSE,           -- sent to KRA (saveItem)
    note          TEXT,
    proposed_by   TEXT,
    proposed_at   TIMESTAMPTZ,
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS etims_codes (
    cd_cls      TEXT NOT NULL,
    cd          TEXT NOT NULL,
    name        TEXT,
    detail      JSONB,
    synced_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (cd_cls, cd)
);
CREATE SEQUENCE IF NOT EXISTS etims_inv_seq;
CREATE TABLE IF NOT EXISTS etims_docs (
    id            BIGSERIAL PRIMARY KEY,
    source        TEXT NOT NULL,                            -- CIS_INVOICE, CIS_NOTE, CIS_CANCEL, SUNDRY …
    source_ref    TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('SALE', 'CREDIT_NOTE')),
    channel       TEXT NOT NULL DEFAULT 'VSCU' CHECK (channel IN ('VSCU', 'OSCU')),
    inv_no        BIGINT UNIQUE,                            -- our invoice number at KRA (invcNo), per branch
    original_id   BIGINT REFERENCES etims_docs(id),         -- a credit note's invoice
    doc_date      DATE NOT NULL,
    acc_no        TEXT,
    cust_pin      TEXT,
    cust_name     TEXT,
    lines         JSONB NOT NULL DEFAULT '[]'::jsonb,
    totals        JSONB,
    total         NUMERIC NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED', 'HELD', 'SIGNED', 'FAILED', 'EXCLUDED')),
    hold_reason   TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    rcpt_no       BIGINT,
    tot_rcpt_no   BIGINT,
    intrl_data    TEXT,
    rcpt_sign     TEXT,
    sdc_id        TEXT,
    mrc_no        TEXT,
    signed_at     TIMESTAMPTZ,
    signed_via    TEXT,
    request       JSONB,
    response      JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, source_ref)
);
CREATE INDEX IF NOT EXISTS ix_etims_docs_status ON etims_docs (status, created_at);
CREATE INDEX IF NOT EXISTS ix_etims_docs_acc ON etims_docs (acc_no, doc_date DESC);
CREATE INDEX IF NOT EXISTS ix_etims_docs_original ON etims_docs (original_id);
CREATE TABLE IF NOT EXISTS etims_purchases (
    id            BIGSERIAL PRIMARY KEY,
    supplier_pin  TEXT NOT NULL,
    supplier_name TEXT,
    inv_no        TEXT NOT NULL,
    sdc_id        TEXT,
    doc_date      DATE,
    taxable       NUMERIC,
    tax           NUMERIC,
    total         NUMERIC,
    raw           JSONB,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    used_by       TEXT,                                     -- the supplier invoice in payables that claimed it
    UNIQUE (supplier_pin, inv_no)
);
CREATE TABLE IF NOT EXISTS etims_recons (
    id            BIGSERIAL PRIMARY KEY,
    period        DATE NOT NULL,
    filename      TEXT,
    rows          INTEGER,
    result        JSONB NOT NULL,
    uploaded_by   TEXT NOT NULL,
    uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS etims_cert_runs (
    id            BIGSERIAL PRIMARY KEY,
    mode          TEXT NOT NULL,
    results       JSONB NOT NULL,
    passed        INTEGER NOT NULL,
    failed        INTEGER NOT NULL,
    run_by        TEXT NOT NULL,
    run_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    dms_id        BIGINT
);
CREATE TABLE IF NOT EXISTS kra_checks (
    id          BIGSERIAL PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('PIN', 'TCC')),
    subject     TEXT NOT NULL,                              -- the PIN
    ok          BOOLEAN,
    result      JSONB,
    checked_by  TEXT NOT NULL,
    checked_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_kra_checks ON kra_checks (kind, subject, checked_at DESC);

-- what the billing system sells, mapped for the tax adviser to confirm (codes are proposals: confirm with KRA's code lists)
INSERT INTO etims_items (item_key, description, treatment, item_cls_cd, tax_ty_cd, note, proposed_by, proposed_at)
SELECT 'BILL:' || code, name, CASE WHEN code = 'DEPOSIT' THEN 'EXCLUDED' ELSE 'SUPPLY' END,
       CASE WHEN code IN ('WATER','WATER_TANKER','WATER_SALE_BOWSER','WATER_KIOSK_RENEWAL_FEE') THEN '83101500'
            WHEN code LIKE 'SEWER%' OR code LIKE '%EXHAUSTER%' OR code = 'LEVY' THEN '76121500' ELSE '83101500' END,
       CASE WHEN code = 'DEPOSIT' THEN NULL ELSE 'A' END,
       CASE WHEN code = 'DEPOSIT' THEN 'a refundable deposit is not a supply' ELSE 'proposed: water and sewerage services are exempt (VAT Act, First Schedule); tax adviser to confirm' END,
       'v4.21', now()
FROM cis_bill_types ON CONFLICT (item_key) DO NOTHING;

-- tax rates are dated parameters, never hard-coded (VAT Act; the tax module adds more)
CREATE TABLE IF NOT EXISTS etims_tax_rates (
    tax_ty_cd   TEXT NOT NULL,
    rate        NUMERIC NOT NULL,
    valid_from  DATE NOT NULL,
    label       TEXT,
    PRIMARY KEY (tax_ty_cd, valid_from)
);
INSERT INTO etims_tax_rates (tax_ty_cd, rate, valid_from, label) VALUES
 ('A', 0, '2023-07-01', 'Exempt'), ('B', 16, '2023-07-01', 'Standard 16%'), ('C', 0, '2023-07-01', 'Zero-rated'),
 ('D', 0, '2023-07-01', 'Non-VAT'), ('E', 8, '2023-07-01', 'Reduced 8%')
ON CONFLICT DO NOTHING;
-- how far each source of documents to sign has been read
CREATE TABLE IF NOT EXISTS etims_cursors (
    source      TEXT PRIMARY KEY,
    cursor      TEXT,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================================================ v4.22: cash and bank (treasury)
CREATE TABLE IF NOT EXISTS cash_accounts (
    id               SERIAL PRIMARY KEY,
    code             TEXT UNIQUE NOT NULL,                  -- EQUITY-MAIN, KCB-COLL, MPESA-522522, PETTY-HQ
    name             TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('BANK', 'MPESA_PAYBILL', 'MPESA_TILL', 'MPESA_B2C', 'PETTY_CASH')),
    bank             TEXT,
    branch           TEXT,
    account_no       TEXT,
    currency         TEXT NOT NULL DEFAULT 'KES',
    gl_account_no    TEXT NOT NULL,                         -- the ledger account this cash account is
    receipts_channel TEXT CHECK (receipts_channel IS NULL OR receipts_channel IN ('MPESA', 'BANK')),   -- customer receipts land here
    connector        TEXT,                                  -- a bank API connector in the integration hub
    custodian        TEXT,                                  -- petty cash
    float_limit      NUMERIC,                               -- petty cash: the float it is topped up to
    expense_limit    NUMERIC,                               -- petty cash: the most one voucher may spend
    low_balance      NUMERIC,                               -- alert below this
    opening_balance  NUMERIC NOT NULL DEFAULT 0,             -- the cash book's balance when the account starts here
    statement_opening NUMERIC,                               -- the bank's balance that day (NULL: the same); the gap is items outstanding at go-live
    opening_date     DATE NOT NULL DEFAULT current_date,
    active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_by       TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE cash_accounts ADD COLUMN IF NOT EXISTS statement_opening NUMERIC;
CREATE UNIQUE INDEX IF NOT EXISTS ux_cash_receipts_channel ON cash_accounts (receipts_channel) WHERE receipts_channel IS NOT NULL AND active;
CREATE TABLE IF NOT EXISTS cash_statements (
    id            BIGSERIAL PRIMARY KEY,
    account_id    INTEGER NOT NULL REFERENCES cash_accounts(id),
    file_name     TEXT,
    file_sha      TEXT,
    format        TEXT,
    source        TEXT NOT NULL DEFAULT 'FILE' CHECK (source IN ('FILE', 'API')),
    period_from   DATE,
    period_to     DATE,
    opening       NUMERIC,
    closing       NUMERIC,
    lines         INTEGER NOT NULL DEFAULT 0,
    new_lines     INTEGER NOT NULL DEFAULT 0,
    duplicates    INTEGER NOT NULL DEFAULT 0,
    warnings      JSONB NOT NULL DEFAULT '[]'::jsonb,
    dms_id        BIGINT,
    imported_by   TEXT NOT NULL,
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (account_id, file_sha)
);
CREATE TABLE IF NOT EXISTS cash_lines (
    id            BIGSERIAL PRIMARY KEY,
    account_id    INTEGER NOT NULL REFERENCES cash_accounts(id),
    statement_id  BIGINT REFERENCES cash_statements(id),
    book_date     DATE NOT NULL,
    value_date    DATE,
    amount        NUMERIC NOT NULL,                         -- + money in, − money out
    ref           TEXT,
    details       TEXT,
    payer         TEXT,
    balance       NUMERIC,
    fingerprint   TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'UNMATCHED' CHECK (status IN ('UNMATCHED', 'MATCHED', 'IGNORED')),
    note          TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (account_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS ix_cash_lines_open ON cash_lines (account_id, book_date) WHERE status = 'UNMATCHED';
CREATE INDEX IF NOT EXISTS ix_cash_lines_stmt ON cash_lines (statement_id);
CREATE SEQUENCE IF NOT EXISTS cash_book_seq;
CREATE SEQUENCE IF NOT EXISTS cash_transfer_seq;
CREATE SEQUENCE IF NOT EXISTS cash_petty_seq;
CREATE SEQUENCE IF NOT EXISTS cash_imprest_seq;
CREATE TABLE IF NOT EXISTS cash_book (
    id            BIGSERIAL PRIMARY KEY,
    entry_no      TEXT UNIQUE NOT NULL,                     -- CB-2026-000001
    account_id    INTEGER NOT NULL REFERENCES cash_accounts(id),
    entry_date    DATE NOT NULL,
    amount        NUMERIC NOT NULL,                         -- + into the account, − out
    kind          TEXT NOT NULL,                            -- RECEIPT, PAYMENT, TRANSFER_IN, TRANSFER_OUT, CHARGE, INTEREST, SUSPENSE, PETTY_EXPENSE, IMPREST_ISSUE, IMPREST_RETURN, OTHER_IN, OTHER_OUT
    ref           TEXT,
    description   TEXT,
    counterparty  TEXT,
    source        TEXT NOT NULL,                            -- CIS_RECEIPT, TRANSFER, PETTY, IMPREST, STATEMENT, MANUAL
    source_ref    TEXT NOT NULL,
    posting_id    BIGINT,                                   -- the ledger posting (NULL when the source module posts it, e.g. customer receipts)
    status        TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'REVERSED')),
    matched       BOOLEAN NOT NULL DEFAULT FALSE,
    gl_account_no TEXT,                                     -- the other side of the posting (charges, interest, suspense …)
    cleared_at    TIMESTAMPTZ,                              -- suspense: when it was cleared, by whom, to what
    cleared_by    TEXT,
    cleared_to    TEXT,
    clear_posting_id BIGINT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (account_id, source, source_ref)
);
CREATE INDEX IF NOT EXISTS ix_cash_book_open ON cash_book (account_id, entry_date) WHERE NOT matched AND status = 'ACTIVE';
CREATE TABLE IF NOT EXISTS cash_matches (
    id            BIGSERIAL PRIMARY KEY,
    account_id    INTEGER NOT NULL REFERENCES cash_accounts(id),
    grp           BIGINT NOT NULL,                          -- one statement line with one or more entries (or one entry, several lines)
    line_id       BIGINT REFERENCES cash_lines(id),             -- NULL: two cash book entries that cancel out (CONTRA)
    entry_id      BIGINT NOT NULL REFERENCES cash_book(id),
    score         INTEGER,
    method        TEXT NOT NULL CHECK (method IN ('AUTO', 'MANUAL', 'CONTRA')),
    note          TEXT,
    matched_by    TEXT NOT NULL,
    matched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    undone_by     TEXT,
    undone_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cash_match_pair ON cash_matches (line_id, entry_id) WHERE undone_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_cash_match_line ON cash_matches (line_id) WHERE undone_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_cash_match_entry ON cash_matches (entry_id) WHERE undone_at IS NULL;
CREATE SEQUENCE IF NOT EXISTS cash_match_grp;
CREATE TABLE IF NOT EXISTS cash_recons (
    id                BIGSERIAL PRIMARY KEY,
    account_id        INTEGER NOT NULL REFERENCES cash_accounts(id),
    as_at             DATE NOT NULL,
    statement_balance NUMERIC,
    book_balance      NUMERIC NOT NULL,
    unmatched_lines   NUMERIC NOT NULL,
    unmatched_entries NUMERIC NOT NULL,
    difference        NUMERIC NOT NULL,
    detail            JSONB NOT NULL,
    status            TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED', 'APPROVED', 'REJECTED')),
    note              TEXT,
    prepared_by       TEXT NOT NULL,
    prepared_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by        TEXT,
    decided_at        TIMESTAMPTZ,
    decision_note     TEXT
);
CREATE INDEX IF NOT EXISTS ix_cash_recons_acc ON cash_recons (account_id, as_at DESC);
CREATE TABLE IF NOT EXISTS cash_transfers (
    id            BIGSERIAL PRIMARY KEY,
    transfer_no   TEXT UNIQUE NOT NULL,
    from_account  INTEGER NOT NULL REFERENCES cash_accounts(id),
    to_account    INTEGER NOT NULL REFERENCES cash_accounts(id),
    amount        NUMERIC NOT NULL CHECK (amount > 0),
    transfer_date DATE NOT NULL,
    reason        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'DONE', 'REJECTED', 'CANCELLED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    posting_id    BIGINT,
    CHECK (from_account <> to_account)
);
CREATE TABLE IF NOT EXISTS cash_petty_vouchers (
    id            BIGSERIAL PRIMARY KEY,
    voucher_no    TEXT UNIQUE NOT NULL,
    account_id    INTEGER NOT NULL REFERENCES cash_accounts(id),
    voucher_date  DATE NOT NULL,
    payee         TEXT NOT NULL,
    lines         JSONB NOT NULL,                           -- [{account_no, amount, memo, department, project …}]
    total         NUMERIC NOT NULL,
    status        TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED', 'PAID', 'REJECTED', 'CANCELLED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    entry_id      BIGINT
);
CREATE TABLE IF NOT EXISTS cash_imprests (
    id              BIGSERIAL PRIMARY KEY,
    imprest_no      TEXT UNIQUE NOT NULL,
    holder          TEXT NOT NULL,                          -- the member of staff (username)
    purpose         TEXT NOT NULL,
    amount          NUMERIC NOT NULL CHECK (amount > 0),
    due_on          DATE NOT NULL,                          -- surrender by
    status          TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'APPROVED', 'ISSUED', 'SURRENDER_SUBMITTED', 'CLOSED', 'REJECTED', 'CANCELLED')),
    requested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by     TEXT,
    approved_at     TIMESTAMPTZ,
    paid_from       INTEGER REFERENCES cash_accounts(id),
    issued_by       TEXT,
    issued_at       TIMESTAMPTZ,
    issue_entry_id  BIGINT,
    surrender_lines JSONB,
    cash_returned   NUMERIC,
    returned_to     INTEGER REFERENCES cash_accounts(id),
    surrendered_at  TIMESTAMPTZ,
    closed_by       TEXT,
    closed_at       TIMESTAMPTZ,
    decision_note   TEXT
);
CREATE INDEX IF NOT EXISTS ix_cash_imprests_holder ON cash_imprests (lower(holder), status);
CREATE TABLE IF NOT EXISTS cash_forecast_items (
    id            SERIAL PRIMARY KEY,
    label         TEXT NOT NULL,
    direction     TEXT NOT NULL CHECK (direction IN ('IN', 'OUT')),
    amount        NUMERIC NOT NULL CHECK (amount > 0),
    schedule      TEXT NOT NULL CHECK (schedule IN ('ONCE', 'WEEKLY', 'MONTHLY')),
    on_date       DATE,                                     -- ONCE: the date; MONTHLY: the day of the month from this date; WEEKLY: from this date
    until         DATE,
    category      TEXT NOT NULL DEFAULT 'OTHER',            -- PAYROLL, POWER, LOANS, TAXES, SUPPLIERS, OTHER
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cash_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cash_counts (                                   -- petty cash counts (the "statement" of a cash box)
    id            BIGSERIAL PRIMARY KEY,
    account_id    INTEGER NOT NULL REFERENCES cash_accounts(id),
    counted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    notes         JSONB NOT NULL,                            -- {"1000": 3, "500": 2, "coins": 40}
    total         NUMERIC NOT NULL,
    book_balance  NUMERIC NOT NULL,
    counted_by    TEXT NOT NULL,
    witness       TEXT
);
CREATE INDEX IF NOT EXISTS ix_cash_petty_acc ON cash_petty_vouchers (account_id, status);
CREATE INDEX IF NOT EXISTS ix_cash_matches_acc ON cash_matches (account_id);
CREATE INDEX IF NOT EXISTS ix_cash_transfers_from ON cash_transfers (from_account);
CREATE INDEX IF NOT EXISTS ix_cash_transfers_to ON cash_transfers (to_account, status);
CREATE INDEX IF NOT EXISTS ix_cash_imprests_paid ON cash_imprests (paid_from);
CREATE INDEX IF NOT EXISTS ix_cash_imprests_ret ON cash_imprests (returned_to);
CREATE INDEX IF NOT EXISTS ix_cash_counts_acc ON cash_counts (account_id, counted_at DESC);
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-1130', 'Petty cash (provisional)', 'POSTING', 'ASSET', TRUE, 8992, TRUE, 'ERP'),
    ('P-1250', 'Staff imprests (provisional)', 'POSTING', 'ASSET', TRUE, 8993, TRUE, 'ERP'),
    ('P-2390', 'Unidentified receipts - bank suspense (provisional)', 'POSTING', 'LIABILITY', TRUE, 9005, TRUE, 'ERP'),
    ('P-6910', 'Bank charges (provisional)', 'POSTING', 'EXPENSE', TRUE, 9006, TRUE, 'ERP'),
    ('P-4910', 'Interest income (provisional)', 'POSTING', 'INCOME', TRUE, 9007, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v422_controls') THEN
        UPDATE gl_accounts SET direct_posting = FALSE WHERE account_no IN ('P-1250', 'P-2390');
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v422_controls', 'true', 'v4.22');
    END IF;
END $$;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('EXPENSE_RECEIPT','Expense receipt (petty cash / imprest)','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.22'),
 ('BANK_RECON','Bank / cash reconciliation (signed off)','FINANCE',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.22')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.23: budget control
CREATE TABLE IF NOT EXISTS bc_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Reservations of budget: requisitions (PRE), purchase orders and contracts (COMMIT). Consumed as the spending posts; released on
-- cancellation. A vote is (fy, budget line).
CREATE TABLE IF NOT EXISTS bc_commitments (
    id              BIGSERIAL PRIMARY KEY,
    fy              INTEGER NOT NULL,
    code            TEXT NOT NULL,
    source          TEXT NOT NULL,                     -- REQ, PO, CONTRACT …
    source_ref      TEXT NOT NULL,
    stage           TEXT NOT NULL DEFAULT 'COMMIT' CHECK (stage IN ('PRE', 'COMMIT')),
    amount          NUMERIC NOT NULL CHECK (amount >= 0),
    consumed        NUMERIC NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED', 'RELEASED')),
    consume_source  TEXT,                              -- the posting that will spend it (its source and id), so it is not counted twice
    consume_ref     TEXT,
    parent_id       BIGINT REFERENCES bc_commitments(id),  -- a PO's commitment taken over from its requisition
    dept            TEXT,
    note            TEXT,
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_by       TEXT,
    closed_at       TIMESTAMPTZ,
    UNIQUE (source, source_ref, code)
);
CREATE INDEX IF NOT EXISTS ix_bc_commit_vote ON bc_commitments (fy, code) WHERE status = 'OPEN';
CREATE INDEX IF NOT EXISTS ix_bc_commit_parent ON bc_commitments (parent_id);
CREATE TABLE IF NOT EXISTS bc_events (
    id            BIGSERIAL PRIMARY KEY,
    fy            INTEGER,
    code          TEXT,
    action        TEXT NOT NULL,                       -- RESERVE, RELEASE, CONSUME, TRANSFER, WARN, BLOCK, OVERRIDE_USED
    source        TEXT,
    source_ref    TEXT,
    amount        NUMERIC,
    detail        JSONB,
    by_user       TEXT,
    at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_bc_events_vote ON bc_events (fy, code, at DESC);
CREATE INDEX IF NOT EXISTS ix_bc_events_src ON bc_events (source, source_ref);
CREATE SEQUENCE IF NOT EXISTS bc_override_seq;
CREATE TABLE IF NOT EXISTS bc_overrides (
    id            BIGSERIAL PRIMARY KEY,
    override_no   TEXT UNIQUE NOT NULL,
    fy            INTEGER NOT NULL,
    code          TEXT NOT NULL,
    source        TEXT NOT NULL,
    source_ref    TEXT NOT NULL,
    amount        NUMERIC NOT NULL CHECK (amount > 0),   -- how far over the budget it may go
    reason        TEXT NOT NULL,
    funding       TEXT,                                  -- where the money will come from (a reallocation, the next revision)
    status        TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'USED', 'CANCELLED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    used_at       TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_bc_overrides_src ON bc_overrides (source, source_ref, code);
CREATE SEQUENCE IF NOT EXISTS bc_requisition_seq;
CREATE TABLE IF NOT EXISTS bc_requisitions (
    id            BIGSERIAL PRIMARY KEY,
    req_no        TEXT UNIQUE NOT NULL,
    fy            INTEGER NOT NULL,
    dept          TEXT,
    title         TEXT NOT NULL,
    justification TEXT,
    needed_by     DATE,
    lines         JSONB NOT NULL,                      -- [{description, qty, unit, unit_cost, amount, code, account_no}]
    total         NUMERIC NOT NULL,
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED', 'CANCELLED', 'ORDERED', 'CLOSED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    submitted_at  TIMESTAMPTZ,
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    cancelled_by  TEXT,
    cancelled_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_bc_req_status ON bc_requisitions (status, dept);
CREATE INDEX IF NOT EXISTS ix_bc_req_by ON bc_requisitions (lower(requested_by));

-- ============================================================================================ v4.24: payables
CREATE TABLE IF NOT EXISTS ap_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE SEQUENCE IF NOT EXISTS ap_seq;
CREATE TABLE IF NOT EXISTS ap_suppliers (
    id              SERIAL PRIMARY KEY,
    code            TEXT UNIQUE NOT NULL,                     -- SUP-00001
    name            TEXT NOT NULL,
    pin             TEXT,                                     -- KRA PIN
    supplier_type   TEXT NOT NULL DEFAULT 'COMPANY' CHECK (supplier_type IN ('COMPANY', 'INDIVIDUAL', 'PARTNERSHIP', 'GOVERNMENT', 'NON_RESIDENT')),
    vat_registered  BOOLEAN NOT NULL DEFAULT TRUE,
    wht_class       TEXT,                                     -- the default withholding class of what it sells (rates in ap_wht_rates)
    whvat_exempt    BOOLEAN NOT NULL DEFAULT FALSE,
    etims_exempt    TEXT,                                     -- why its invoices are not on eTIMS (non-resident, government …), or NULL
    terms_days      INTEGER NOT NULL DEFAULT 30,
    method          TEXT NOT NULL DEFAULT 'BANK' CHECK (method IN ('BANK', 'MPESA_B2C', 'MPESA_PAYBILL', 'MPESA_TILL', 'CHEQUE')),
    bank            JSONB,                                    -- {bank, bank_code, branch, branch_code, account_no, account_name, swift}
    mpesa           JSONB,                                    -- {phone} | {paybill, account} | {till}
    pending_bank    JSONB,                                    -- a change of payment details waiting for a second person
    pending_by      TEXT,
    pending_at      TIMESTAMPTZ,
    email           TEXT,
    phone           TEXT,
    address         TEXT,
    contact         TEXT,
    category        TEXT,
    status          TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'BLOCKED', 'INACTIVE')),
    block_reason    TEXT,
    tcc_no          TEXT,
    tcc_expiry      DATE,
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ap_supplier_pin ON ap_suppliers (upper(pin)) WHERE pin IS NOT NULL AND status <> 'INACTIVE';
CREATE TABLE IF NOT EXISTS ap_wht_rates (
    id            SERIAL PRIMARY KEY,
    wht_class     TEXT NOT NULL,
    label         TEXT NOT NULL,
    resident      BOOLEAN NOT NULL DEFAULT TRUE,
    rate          NUMERIC NOT NULL,                           -- percent of the amount before VAT
    threshold     NUMERIC NOT NULL DEFAULT 0,                 -- withheld once payments in the month reach this
    effective     DATE NOT NULL,
    note          TEXT,
    UNIQUE (wht_class, resident, effective)
);
INSERT INTO ap_wht_rates (wht_class, label, resident, rate, threshold, effective, note) VALUES
 ('NONE', 'Goods and other supplies (no withholding)', TRUE, 0, 0, '2000-01-01', NULL),
 ('PROFESSIONAL', 'Management, professional, consultancy and training fees', TRUE, 5, 24000, '2000-01-01', 'Income Tax Act, 3rd Schedule'),
 ('CONTRACTUAL', 'Contractual fees (works, building, repairs)', TRUE, 3, 24000, '2000-01-01', 'Income Tax Act, 3rd Schedule'),
 ('RENT', 'Rent of immovable property (non-residential)', TRUE, 10, 0, '2000-01-01', 'Income Tax Act, 3rd Schedule'),
 ('COMMISSION', 'Commissions (insurance and other)', TRUE, 5, 0, '2000-01-01', NULL),
 ('PROFESSIONAL', 'Management, professional, consultancy and training fees (non-resident)', FALSE, 20, 0, '2000-01-01', NULL),
 ('CONTRACTUAL', 'Contractual fees (non-resident)', FALSE, 20, 0, '2000-01-01', NULL),
 ('RENT', 'Rent (non-resident)', FALSE, 30, 0, '2000-01-01', NULL)
ON CONFLICT (wht_class, resident, effective) DO NOTHING;
CREATE TABLE IF NOT EXISTS ap_orders (
    id            BIGSERIAL PRIMARY KEY,
    po_no         TEXT UNIQUE NOT NULL,
    supplier_id   INTEGER NOT NULL REFERENCES ap_suppliers(id),
    req_no        TEXT,                                       -- the requisition it came from
    fy            INTEGER NOT NULL,
    order_date    DATE NOT NULL,
    deliver_by    DATE,
    lines         JSONB NOT NULL,                             -- [{n, description, qty, unit, unit_price, vat_rate, code, account_no, received, invoiced}]
    subtotal      NUMERIC NOT NULL,
    vat           NUMERIC NOT NULL,
    total         NUMERIC NOT NULL,
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'PARTLY_RECEIVED', 'RECEIVED', 'CLOSED', 'CANCELLED', 'REJECTED')),
    notes         TEXT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_ap_orders_supplier ON ap_orders (supplier_id, status);
CREATE TABLE IF NOT EXISTS ap_grns (
    id            BIGSERIAL PRIMARY KEY,
    grn_no        TEXT UNIQUE NOT NULL,
    po_id         BIGINT NOT NULL REFERENCES ap_orders(id),
    received_on   DATE NOT NULL,
    lines         JSONB NOT NULL,                             -- [{n, qty, value, note}]
    value         NUMERIC NOT NULL,                           -- at order prices, what the ledger accrues
    delivery_note TEXT,
    status        TEXT NOT NULL DEFAULT 'POSTED' CHECK (status IN ('POSTED', 'REVERSED')),
    posting_id    BIGINT,
    received_by   TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    reversed_by   TEXT,
    reversed_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_ap_grns_po ON ap_grns (po_id);
CREATE TABLE IF NOT EXISTS ap_invoices (
    id              BIGSERIAL PRIMARY KEY,
    inv_no          TEXT UNIQUE NOT NULL,                     -- ours: AP-2026-00001
    supplier_id     INTEGER NOT NULL REFERENCES ap_suppliers(id),
    kind            TEXT NOT NULL DEFAULT 'INVOICE' CHECK (kind IN ('INVOICE', 'CREDIT_NOTE')),
    supplier_ref    TEXT NOT NULL,                            -- the supplier's invoice number
    inv_date        DATE NOT NULL,
    due_date        DATE NOT NULL,
    po_id           BIGINT REFERENCES ap_orders(id),
    etims_no        TEXT,                                     -- the KRA control unit invoice number on the supplier's invoice
    etims_status    TEXT NOT NULL DEFAULT 'UNCHECKED' CHECK (etims_status IN ('UNCHECKED', 'VALID', 'NOT_FOUND', 'MISMATCH', 'EXEMPT', 'USED')),
    etims_note      TEXT,
    lines           JSONB NOT NULL,                           -- [{description, qty, unit_price, vat_rate, code, account_no, po_line, wht_class}]
    subtotal        NUMERIC NOT NULL,
    vat             NUMERIC NOT NULL,
    total           NUMERIC NOT NULL,
    wht             NUMERIC NOT NULL DEFAULT 0,
    whvat           NUMERIC NOT NULL DEFAULT 0,
    match           JSONB,                                    -- the three-way match, line by line
    match_status    TEXT NOT NULL DEFAULT 'NA' CHECK (match_status IN ('NA', 'MATCHED', 'VARIANCE', 'ACCEPTED')),
    variance_note   TEXT,
    variance_by     TEXT,
    paid            NUMERIC NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'PARTLY_PAID', 'PAID', 'CANCELLED', 'REJECTED')),
    posting_id      BIGINT,
    hold            BOOLEAN NOT NULL DEFAULT FALSE,
    hold_reason     TEXT,
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by      TEXT,
    decided_at      TIMESTAMPTZ,
    decision_note   TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ap_inv_supplier_ref ON ap_invoices (supplier_id, kind, upper(supplier_ref)) WHERE status <> 'CANCELLED';
CREATE UNIQUE INDEX IF NOT EXISTS ux_ap_inv_etims ON ap_invoices (upper(etims_no)) WHERE etims_no IS NOT NULL AND status NOT IN ('CANCELLED', 'REJECTED');
CREATE INDEX IF NOT EXISTS ix_ap_invoices_supplier ON ap_invoices (supplier_id, status);
CREATE INDEX IF NOT EXISTS ix_ap_invoices_po ON ap_invoices (po_id);
CREATE TABLE IF NOT EXISTS ap_vouchers (
    id            BIGSERIAL PRIMARY KEY,
    voucher_no    TEXT UNIQUE NOT NULL,
    supplier_id   INTEGER NOT NULL REFERENCES ap_suppliers(id),
    items         JSONB NOT NULL,                             -- [{invoice_id, inv_no, amount (gross paid), wht, whvat}]
    gross         NUMERIC NOT NULL,
    wht           NUMERIC NOT NULL,
    whvat         NUMERIC NOT NULL,
    net           NUMERIC NOT NULL,
    method        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED', 'APPROVED', 'IN_RUN', 'PAID', 'FAILED', 'CANCELLED', 'REJECTED')),
    run_id        BIGINT,
    prepared_by   TEXT NOT NULL,
    prepared_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    paid_at       TIMESTAMPTZ,
    pay_ref       TEXT,                                       -- bank reference or M-Pesa receipt
    conversation  TEXT,                                       -- M-Pesa ConversationID
    posting_id    BIGINT,
    cash_entry_id BIGINT,
    fail_reason   TEXT
);
CREATE INDEX IF NOT EXISTS ix_ap_vouchers_supplier ON ap_vouchers (supplier_id, status);
CREATE INDEX IF NOT EXISTS ix_ap_vouchers_run ON ap_vouchers (run_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ap_vouchers_conv ON ap_vouchers (conversation) WHERE conversation IS NOT NULL;
CREATE TABLE IF NOT EXISTS ap_runs (
    id            BIGSERIAL PRIMARY KEY,
    run_no        TEXT UNIQUE NOT NULL,
    pay_date      DATE NOT NULL,
    cash_account  INTEGER NOT NULL,                           -- the cash account (cash and bank) it is paid from
    format        TEXT NOT NULL DEFAULT 'PESALINK_CSV' CHECK (format IN ('PESALINK_CSV', 'PAIN001', 'BANK_CSV')),
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'COMPLETED', 'CANCELLED', 'REJECTED')),
    checks        JSONB,                                      -- PIN / TCC results per supplier before approval
    total         NUMERIC NOT NULL DEFAULT 0,
    count         INTEGER NOT NULL DEFAULT 0,
    file_sha      TEXT,
    file_dms_id   BIGINT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_ap_runs_acc ON ap_runs (cash_account);
CREATE TABLE IF NOT EXISTS ap_wht_certs (
    id            BIGSERIAL PRIMARY KEY,
    cert_no       TEXT UNIQUE NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('WHT', 'WHVAT')),
    supplier_id   INTEGER NOT NULL REFERENCES ap_suppliers(id),
    voucher_id    BIGINT NOT NULL REFERENCES ap_vouchers(id),
    taxable       NUMERIC NOT NULL,
    rate          NUMERIC NOT NULL,
    amount        NUMERIC NOT NULL,
    period        DATE NOT NULL,
    dms_id        BIGINT,
    filed_ref     TEXT,                                       -- the iTax acknowledgement once filed
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (voucher_id, kind)
);
CREATE INDEX IF NOT EXISTS ix_ap_wht_supplier ON ap_wht_certs (supplier_id, period);
CREATE INDEX IF NOT EXISTS ix_ap_runs_status ON ap_runs (status);
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-2110', 'Trade payables (provisional)', 'POSTING', 'LIABILITY', TRUE, 9008, TRUE, 'ERP'),
    ('P-2120', 'Goods received not invoiced (provisional)', 'POSTING', 'LIABILITY', TRUE, 9009, TRUE, 'ERP'),
    ('P-2210', 'Withholding income tax payable (provisional)', 'POSTING', 'LIABILITY', TRUE, 9010, TRUE, 'ERP'),
    ('P-2220', 'Withholding VAT payable (provisional)', 'POSTING', 'LIABILITY', TRUE, 9011, TRUE, 'ERP'),
    ('P-1410', 'Input VAT (provisional)', 'POSTING', 'ASSET', TRUE, 9012, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v424_controls') THEN
        UPDATE gl_accounts SET direct_posting = FALSE WHERE account_no IN ('P-2110', 'P-2120');
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v424_controls', 'true', 'v4.24');
    END IF;
END $$;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('SUPPLIER_INVOICE','Supplier invoice','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.24'),
 ('DELIVERY_NOTE','Delivery note','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.24'),
 ('WHT_CERTIFICATE','Withholding tax certificate','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.24'),
 ('PAYMENT_FILE','Bank payment file','FINANCE',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.24'),
 ('SUPPLIER_KYC','Supplier registration (PIN, TCC, bank letter)','FINANCE',7,'RECORD_CLOSED',TRUE,FALSE,NULL,TRUE,'v4.24')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.25: receivables (non-water)
CREATE TABLE IF NOT EXISTS ar_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE SEQUENCE IF NOT EXISTS ar_seq;
CREATE TABLE IF NOT EXISTS ar_debtors (
    id               SERIAL PRIMARY KEY,
    code             TEXT UNIQUE NOT NULL,                    -- DR-00001
    name             TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('COUNTY', 'GOVERNMENT', 'INSTITUTION', 'CONTRACTOR', 'INSURER', 'STAFF', 'OTHER')),
    pin              TEXT,
    staff_username   TEXT,                                    -- a staff debtor: the member of staff (payroll recovers from them)
    staff_no         TEXT,
    email            TEXT,
    phone            TEXT,
    address          TEXT,
    contact          TEXT,
    terms_days       INTEGER NOT NULL DEFAULT 30,
    credit_limit     NUMERIC,
    interest_rate    NUMERIC,                                 -- % a year on overdue amounts, only where the contract allows it
    interest_grace   INTEGER NOT NULL DEFAULT 0,              -- days past due before interest runs
    interest_basis   TEXT,                                    -- the contract clause that allows it
    status           TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'ON_HOLD', 'INACTIVE')),
    note             TEXT,
    created_by       TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ar_debtor_staff ON ar_debtors (lower(staff_username)) WHERE staff_username IS NOT NULL;
CREATE TABLE IF NOT EXISTS ar_items (
    code          TEXT PRIMARY KEY,                           -- what we invoice: CONSULTANCY, LAB_TESTS, HIRE_EXHAUSTER, BULK_WATER …
    label         TEXT NOT NULL,
    account_no    TEXT NOT NULL,                              -- the income account
    vat_rate      NUMERIC NOT NULL DEFAULT 16,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ar_invoices (
    id            BIGSERIAL PRIMARY KEY,
    inv_no        TEXT UNIQUE NOT NULL,                       -- SI-2026-00001 (invoices), SC- (credit notes), INT- (interest)
    debtor_id     INTEGER NOT NULL REFERENCES ar_debtors(id),
    kind          TEXT NOT NULL DEFAULT 'INVOICE' CHECK (kind IN ('INVOICE', 'CREDIT_NOTE', 'INTEREST')),
    inv_date      DATE NOT NULL,
    due_date      DATE NOT NULL,
    fy            INTEGER NOT NULL,
    reference     TEXT,                                       -- the debtor's order / LPO / claim number
    description   TEXT,
    lines         JSONB NOT NULL,                             -- [{item, description, qty, unit_price, vat_rate, account_no, department, project}]
    subtotal      NUMERIC NOT NULL,
    vat           NUMERIC NOT NULL,
    total         NUMERIC NOT NULL,
    original_id   BIGINT REFERENCES ar_invoices(id),          -- a credit note's invoice
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'PARTLY_PAID', 'PAID', 'CANCELLED', 'REJECTED')),
    posting_id    BIGINT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_ar_inv_debtor ON ar_invoices (debtor_id, status);
CREATE INDEX IF NOT EXISTS ix_ar_inv_orig ON ar_invoices (original_id);
CREATE TABLE IF NOT EXISTS ar_receipts (
    id            BIGSERIAL PRIMARY KEY,
    receipt_no    TEXT UNIQUE NOT NULL,
    debtor_id     INTEGER NOT NULL REFERENCES ar_debtors(id),
    receipt_date  DATE NOT NULL,
    amount        NUMERIC NOT NULL CHECK (amount > 0),
    method        TEXT NOT NULL CHECK (method IN ('BANK', 'MPESA', 'CHEQUE', 'CASH', 'PAYROLL', 'OFFSET')),
    cash_account  INTEGER,
    ref           TEXT,
    status        TEXT NOT NULL DEFAULT 'POSTED' CHECK (status IN ('POSTED', 'REVERSED')),
    posting_id    BIGINT,
    cash_entry_id BIGINT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    reversed_by   TEXT,
    reversed_at   TIMESTAMPTZ,
    reverse_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_ar_rec_debtor ON ar_receipts (debtor_id, receipt_date);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ar_rec_ref ON ar_receipts (method, upper(ref)) WHERE ref IS NOT NULL AND status='POSTED' AND method IN ('BANK','MPESA','CHEQUE');
CREATE TABLE IF NOT EXISTS ar_allocations (
    id            BIGSERIAL PRIMARY KEY,
    receipt_id    BIGINT REFERENCES ar_receipts(id),
    credit_id     BIGINT REFERENCES ar_invoices(id),          -- a credit note used against an invoice
    invoice_id    BIGINT NOT NULL REFERENCES ar_invoices(id),
    amount        NUMERIC NOT NULL CHECK (amount > 0),
    alloc_date    DATE NOT NULL,                              -- the receipt's (or credit note's) date: ageing at an earlier date ignores it
    status        TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'UNDONE')),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((receipt_id IS NULL) <> (credit_id IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_ar_alloc_inv ON ar_allocations (invoice_id) WHERE status='ACTIVE';
CREATE INDEX IF NOT EXISTS ix_ar_alloc_rec ON ar_allocations (receipt_id);
CREATE INDEX IF NOT EXISTS ix_ar_alloc_cr ON ar_allocations (credit_id);
CREATE TABLE IF NOT EXISTS ar_advances (
    id            BIGSERIAL PRIMARY KEY,
    adv_no        TEXT UNIQUE NOT NULL,                       -- SA-2026-00001
    debtor_id     INTEGER NOT NULL REFERENCES ar_debtors(id),
    kind          TEXT NOT NULL CHECK (kind IN ('ADVANCE', 'LOAN', 'IMPREST', 'OTHER')),
    purpose       TEXT NOT NULL,
    principal     NUMERIC NOT NULL CHECK (principal > 0),
    interest_rate NUMERIC NOT NULL DEFAULT 0,                 -- loans: % a year, on the reducing balance
    months        INTEGER NOT NULL CHECK (months BETWEEN 1 AND 120),
    first_month   DATE NOT NULL,                              -- the first payroll month it is recovered in
    schedule      JSONB NOT NULL,                             -- [{month, principal, interest, due, recovered}]
    recovered     NUMERIC NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'APPROVED', 'RECOVERING', 'CLEARED', 'REJECTED', 'CANCELLED', 'WRITTEN_OFF')),
    source_ref    TEXT,                                       -- the imprest it came from
    paid_from     INTEGER,
    posting_id    BIGINT,
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_ar_adv_debtor ON ar_advances (debtor_id, status);
CREATE TABLE IF NOT EXISTS ar_recoveries (
    id            BIGSERIAL PRIMARY KEY,
    advance_id    BIGINT NOT NULL REFERENCES ar_advances(id),
    month         DATE NOT NULL,                              -- the payroll month (first of month)
    principal     NUMERIC NOT NULL,
    interest      NUMERIC NOT NULL DEFAULT 0,
    source        TEXT NOT NULL CHECK (source IN ('PAYROLL', 'CASH')),
    ref           TEXT,
    posting_id    BIGINT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ar_recovery_month ON ar_recoveries (advance_id, month) WHERE source = 'PAYROLL';
CREATE TABLE IF NOT EXISTS ar_interest_runs (
    id            BIGSERIAL PRIMARY KEY,
    month         DATE NOT NULL,
    debtor_id     INTEGER NOT NULL REFERENCES ar_debtors(id),
    invoice_id    BIGINT REFERENCES ar_invoices(id),
    amount        NUMERIC NOT NULL,
    detail        JSONB NOT NULL,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (month, debtor_id)
);
CREATE INDEX IF NOT EXISTS ix_ar_interest_inv ON ar_interest_runs (invoice_id);
CREATE INDEX IF NOT EXISTS ix_ar_interest_debtor ON ar_interest_runs (debtor_id);
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-1220', 'Sundry debtors (provisional)', 'POSTING', 'ASSET', TRUE, 9013, TRUE, 'ERP'),
    ('P-1230', 'Staff debtors (provisional)', 'POSTING', 'ASSET', TRUE, 9014, TRUE, 'ERP'),
    ('P-2230', 'Output VAT (provisional)', 'POSTING', 'LIABILITY', TRUE, 9015, TRUE, 'ERP'),
    ('P-2240', 'Net salaries payable (provisional)', 'POSTING', 'LIABILITY', TRUE, 9016, TRUE, 'ERP'),
    ('P-4920', 'Interest on overdue debts (provisional)', 'POSTING', 'INCOME', TRUE, 9017, TRUE, 'ERP'),
    ('P-4930', 'Interest on staff loans (provisional)', 'POSTING', 'INCOME', TRUE, 9018, TRUE, 'ERP'),
    ('P-4940', 'Sundry income (provisional)', 'POSTING', 'INCOME', TRUE, 9019, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v425_controls') THEN
        UPDATE gl_accounts SET direct_posting = FALSE WHERE account_no IN ('P-1220', 'P-1230');
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v425_controls', 'true', 'v4.25');
    END IF;
END $$;
INSERT INTO ar_items (code, label, account_no, vat_rate, updated_by) VALUES
    ('BULK_WATER', 'Bulk water supply', 'P-4940', 0, 'v4.25'),
    ('EXHAUSTER', 'Exhauster hire', 'P-4940', 16, 'v4.25'),
    ('LAB_TESTS', 'Laboratory tests', 'P-4940', 16, 'v4.25'),
    ('CONSULTANCY', 'Consultancy and technical services', 'P-4940', 16, 'v4.25'),
    ('DAMAGE', 'Damage to utility property', 'P-4940', 0, 'v4.25'),
    ('INSURANCE_CLAIM', 'Insurance claim', 'P-4940', 0, 'v4.25'),
    ('RENT', 'Rent of premises', 'P-4940', 16, 'v4.25'),
    ('OTHER', 'Other', 'P-4940', 16, 'v4.25')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.26: fixed assets (roadmap module 9)
CREATE TABLE IF NOT EXISTS fa_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE SEQUENCE IF NOT EXISTS fa_seq;
CREATE SEQUENCE IF NOT EXISTS fa_asset_seq;
CREATE TABLE IF NOT EXISTS fa_classes (
    code             TEXT PRIMARY KEY,                       -- PUMPS, PIPELINES, VEHICLES …
    name             TEXT NOT NULL,
    category         TEXT NOT NULL,                          -- the PPE note line: Land and buildings, Network, Plant, Meters, Vehicles, ICT and office
    method           TEXT NOT NULL CHECK (method IN ('SL', 'RB', 'NONE')),   -- straight line, reducing balance, not depreciated (land, CWIP)
    life_months      INTEGER,                                -- straight line: the useful life
    rate_pct         NUMERIC,                                -- reducing balance: % a year of the carrying amount
    residual_pct     NUMERIC NOT NULL DEFAULT 0,             -- of cost
    convention       TEXT NOT NULL DEFAULT 'NEXT_MONTH' CHECK (convention IN ('DAILY', 'FULL_MONTH', 'NEXT_MONTH', 'HALF_MONTH')),
    cost_account     TEXT NOT NULL REFERENCES gl_accounts(account_no),
    accdep_account   TEXT NOT NULL REFERENCES gl_accounts(account_no),   -- accumulated depreciation and impairment
    expense_account  TEXT NOT NULL REFERENCES gl_accounts(account_no),
    network          BOOLEAN NOT NULL DEFAULT FALSE,         -- a network asset: linked to its GIS feature
    threshold        NUMERIC NOT NULL DEFAULT 0,             -- below this an item is expensed, not capitalised
    policy           TEXT,                                   -- the accounting policy in words (IPSAS 17 / IAS 16)
    active           BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by       TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fa_classes_cost ON fa_classes (cost_account);
CREATE INDEX IF NOT EXISTS ix_fa_classes_accdep ON fa_classes (accdep_account);
CREATE INDEX IF NOT EXISTS ix_fa_classes_exp ON fa_classes (expense_account);
CREATE TABLE IF NOT EXISTS fa_locations (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    scheme        TEXT,
    zone          TEXT,
    latitude      NUMERIC,
    longitude     NUMERIC,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS fa_assets (
    id              BIGSERIAL PRIMARY KEY,
    asset_no        TEXT UNIQUE NOT NULL,                   -- FA-000001: also the tag the QR code carries
    name            TEXT NOT NULL,
    description     TEXT,
    class_code      TEXT NOT NULL REFERENCES fa_classes(code),
    parent_id       BIGINT REFERENCES fa_assets(id),        -- a component of a larger work
    is_group        BOOLEAN NOT NULL DEFAULT FALSE,         -- a work made of components: its value is theirs
    serial_no       TEXT,
    make_model      TEXT,
    location_code   TEXT REFERENCES fa_locations(code),
    custodian       TEXT,
    department      TEXT,
    scheme          TEXT,
    zone            TEXT,
    project         TEXT,
    fund            TEXT,
    latitude        NUMERIC,
    longitude       NUMERIC,
    gis_layer       TEXT,
    gis_feature_id  TEXT,
    acquired_on     DATE,
    in_service_on   DATE,                                   -- depreciation starts from here, by the class convention
    life_months     INTEGER,                                -- this asset's useful life (from its class unless changed)
    rate_pct        NUMERIC,
    residual        NUMERIC NOT NULL DEFAULT 0,
    method          TEXT,
    convention      TEXT,
    supplier        TEXT,
    source          TEXT,                                   -- OPENING | ADDITION | PROJECT | GROUP
    source_ref      TEXT,                                   -- PO-…/GRN-… or the project code
    status          TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISPOSED', 'WRITTEN_OFF')),
    condition       TEXT,                                   -- from the last verification
    last_seen_at    TIMESTAMPTZ,
    last_seen_by    TEXT,
    disposed_on     DATE,
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fa_assets_class ON fa_assets (class_code, status);
CREATE INDEX IF NOT EXISTS ix_fa_assets_parent ON fa_assets (parent_id);
CREATE INDEX IF NOT EXISTS ix_fa_assets_loc ON fa_assets (location_code);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fa_assets_gis ON fa_assets (gis_layer, gis_feature_id) WHERE gis_feature_id IS NOT NULL AND status='ACTIVE';
-- every change in value is an event; the register is the sum of the events and each event names its ledger posting
CREATE TABLE IF NOT EXISTS fa_events (
    id            BIGSERIAL PRIMARY KEY,
    asset_id      BIGINT NOT NULL REFERENCES fa_assets(id),
    kind          TEXT NOT NULL CHECK (kind IN ('OPENING', 'ACQUIRE', 'DEPRECIATE', 'REVALUE', 'IMPAIR', 'IMPAIR_REVERSE', 'DISPOSE', 'TRANSFER', 'RECLASS')),
    event_date    DATE NOT NULL,
    cost          NUMERIC NOT NULL DEFAULT 0,             -- change in cost (or revalued amount)
    accdep        NUMERIC NOT NULL DEFAULT 0,             -- change in accumulated depreciation (positive = more)
    impairment    NUMERIC NOT NULL DEFAULT 0,             -- change in accumulated impairment
    reserve       NUMERIC NOT NULL DEFAULT 0,             -- change in this asset's revaluation reserve
    months        NUMERIC NOT NULL DEFAULT 0,             -- depreciation: the fraction of life used
    detail        JSONB,
    posting_id    BIGINT,
    run_id        BIGINT,
    status        TEXT NOT NULL DEFAULT 'POSTED' CHECK (status IN ('POSTED', 'REVERSED')),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fa_events_asset ON fa_events (asset_id, event_date);
CREATE INDEX IF NOT EXISTS ix_fa_events_run ON fa_events (run_id);
CREATE TABLE IF NOT EXISTS fa_dep_runs (
    id            BIGSERIAL PRIMARY KEY,
    run_no        TEXT UNIQUE NOT NULL,
    period        DATE NOT NULL,
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'POSTED', 'REVERSED', 'CANCELLED')),
    total         NUMERIC NOT NULL DEFAULT 0,
    assets        INTEGER NOT NULL DEFAULT 0,
    lines         JSONB,                                    -- the preview: per asset
    posting_id    BIGINT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fa_dep_run_period ON fa_dep_runs (period) WHERE status IN ('DRAFT', 'POSTED');
-- ledger lines turned into assets (from purchase orders, journals, projects): never capitalised twice
CREATE TABLE IF NOT EXISTS fa_capitalised (
    posting_id    BIGINT NOT NULL,
    line          INTEGER NOT NULL,
    amount        NUMERIC NOT NULL,
    asset_ids     BIGINT[] NOT NULL,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (posting_id, line)
);
-- value changes that need a second person: revaluation, impairment, disposal
CREATE TABLE IF NOT EXISTS fa_requests (
    id            BIGSERIAL PRIMARY KEY,
    req_no        TEXT UNIQUE NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('REVALUE', 'IMPAIR', 'DISPOSE')),
    asset_id      BIGINT NOT NULL REFERENCES fa_assets(id),
    body          JSONB NOT NULL,
    status        TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED', 'DONE', 'REJECTED', 'CANCELLED')),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    decision_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_fa_requests_asset ON fa_requests (asset_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fa_requests_open ON fa_requests (asset_id) WHERE status='SUBMITTED';
CREATE TABLE IF NOT EXISTS fa_maintenance (
    id            BIGSERIAL PRIMARY KEY,
    asset_id      BIGINT NOT NULL REFERENCES fa_assets(id),
    done_on       DATE NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('PREVENTIVE', 'CORRECTIVE', 'INSPECTION', 'BREAKDOWN', 'OVERHAUL')),
    description   TEXT NOT NULL,
    cost          NUMERIC NOT NULL DEFAULT 0,
    downtime_hours NUMERIC,
    ref           TEXT,                                     -- the work order, ticket or job card
    source        TEXT NOT NULL DEFAULT 'MANUAL',
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fa_maint_asset ON fa_maintenance (asset_id, done_on);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fa_maint_ref ON fa_maintenance (asset_id, source, ref) WHERE ref IS NOT NULL;
CREATE TABLE IF NOT EXISTS fa_gis_features (
    layer         TEXT NOT NULL,
    feature_id    TEXT NOT NULL,
    geometry      TEXT,                                     -- Point | LineString | Polygon …
    latitude      NUMERIC,
    longitude     NUMERIC,
    length_m      NUMERIC,
    props         JSONB,
    imported_by   TEXT,
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (layer, feature_id)
);
CREATE TABLE IF NOT EXISTS fa_counts (
    id            BIGSERIAL PRIMARY KEY,
    count_no      TEXT UNIQUE NOT NULL,
    name          TEXT NOT NULL,
    scope         JSONB NOT NULL,                           -- {location, class_code, department, scheme}
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    expected      INTEGER NOT NULL DEFAULT 0,
    opened_by     TEXT NOT NULL,
    opened_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_by     TEXT,
    closed_at     TIMESTAMPTZ,
    summary       JSONB
);
CREATE TABLE IF NOT EXISTS fa_count_lines (
    id            BIGSERIAL PRIMARY KEY,
    count_id      BIGINT NOT NULL REFERENCES fa_counts(id),
    asset_id      BIGINT NOT NULL REFERENCES fa_assets(id),
    expected      BOOLEAN NOT NULL DEFAULT TRUE,            -- FALSE: scanned but not in the count's scope
    result        TEXT NOT NULL DEFAULT 'PENDING' CHECK (result IN ('PENDING', 'FOUND', 'MISSING')),
    condition     TEXT CHECK (condition IN ('GOOD', 'FAIR', 'POOR', 'UNSERVICEABLE')),
    latitude      NUMERIC,
    longitude     NUMERIC,
    gps_accuracy  NUMERIC,
    distance_m    NUMERIC,                                  -- from where the register says it is
    photo         TEXT,
    note          TEXT,
    scanned_by    TEXT,
    scanned_at    TIMESTAMPTZ,
    UNIQUE (count_id, asset_id)
);
CREATE INDEX IF NOT EXISTS ix_fa_count_lines_asset ON fa_count_lines (asset_id);
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-1510', 'Land and buildings at cost (provisional)', 'POSTING', 'ASSET', TRUE, 9020, TRUE, 'ERP'),
    ('P-1520', 'Water and sewer network at cost (provisional)', 'POSTING', 'ASSET', TRUE, 9021, TRUE, 'ERP'),
    ('P-1530', 'Plant and machinery at cost (provisional)', 'POSTING', 'ASSET', TRUE, 9022, TRUE, 'ERP'),
    ('P-1540', 'Customer meters at cost (provisional)', 'POSTING', 'ASSET', TRUE, 9023, TRUE, 'ERP'),
    ('P-1550', 'Motor vehicles at cost (provisional)', 'POSTING', 'ASSET', TRUE, 9024, TRUE, 'ERP'),
    ('P-1560', 'ICT, office equipment and furniture at cost (provisional)', 'POSTING', 'ASSET', TRUE, 9025, TRUE, 'ERP'),
    ('P-1590', 'Capital work in progress (provisional)', 'POSTING', 'ASSET', TRUE, 9026, TRUE, 'ERP'),
    ('P-1610', 'Accumulated depreciation: land and buildings (provisional)', 'POSTING', 'ASSET', TRUE, 9027, TRUE, 'ERP'),
    ('P-1620', 'Accumulated depreciation: network (provisional)', 'POSTING', 'ASSET', TRUE, 9028, TRUE, 'ERP'),
    ('P-1630', 'Accumulated depreciation: plant and machinery (provisional)', 'POSTING', 'ASSET', TRUE, 9029, TRUE, 'ERP'),
    ('P-1640', 'Accumulated depreciation: meters (provisional)', 'POSTING', 'ASSET', TRUE, 9030, TRUE, 'ERP'),
    ('P-1650', 'Accumulated depreciation: motor vehicles (provisional)', 'POSTING', 'ASSET', TRUE, 9031, TRUE, 'ERP'),
    ('P-1660', 'Accumulated depreciation: ICT, office equipment and furniture (provisional)', 'POSTING', 'ASSET', TRUE, 9032, TRUE, 'ERP'),
    ('P-3510', 'Revaluation reserve (provisional)', 'POSTING', 'EQUITY', TRUE, 9033, TRUE, 'ERP'),
    ('P-3520', 'Accumulated surplus (provisional)', 'POSTING', 'EQUITY', TRUE, 9034, TRUE, 'ERP'),
    ('P-3590', 'Fixed asset register take-on (provisional)', 'POSTING', 'EQUITY', TRUE, 9035, TRUE, 'ERP'),
    ('P-4950', 'Gain on disposal of assets (provisional)', 'POSTING', 'INCOME', TRUE, 9036, TRUE, 'ERP'),
    ('P-6510', 'Depreciation (provisional)', 'POSTING', 'EXPENSE', TRUE, 9037, TRUE, 'ERP'),
    ('P-6520', 'Impairment and revaluation losses (provisional)', 'POSTING', 'EXPENSE', TRUE, 9038, TRUE, 'ERP'),
    ('P-6530', 'Loss on disposal of assets (provisional)', 'POSTING', 'EXPENSE', TRUE, 9039, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v426_controls') THEN
        UPDATE gl_accounts SET direct_posting = FALSE WHERE account_no IN ('P-1610', 'P-1620', 'P-1630', 'P-1640', 'P-1650', 'P-1660', 'P-3510');
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v426_controls', 'true', 'v4.26');
    END IF;
END $$;
INSERT INTO fa_classes (code, name, category, method, life_months, rate_pct, residual_pct, convention, cost_account, accdep_account, expense_account, network, threshold, policy, updated_by) VALUES
    ('LAND', 'Land', 'Land and buildings', 'NONE', NULL, NULL, 0, 'NEXT_MONTH', 'P-1510', 'P-1610', 'P-6510', FALSE, 0, 'Land is not depreciated; carried at revalued amount.', 'v4.26'),
    ('BUILDINGS', 'Buildings and civil works', 'Land and buildings', 'SL', 600, NULL, 0, 'NEXT_MONTH', 'P-1510', 'P-1610', 'P-6510', FALSE, 50000, 'Straight line over 50 years from the month after it comes into use.', 'v4.26'),
    ('PIPELINES', 'Water mains and pipelines', 'Water and sewer network', 'SL', 480, NULL, 0, 'NEXT_MONTH', 'P-1520', 'P-1620', 'P-6510', TRUE, 50000, 'Straight line over 40 years; each main linked to its GIS feature.', 'v4.26'),
    ('SEWERS', 'Sewer lines and manholes', 'Water and sewer network', 'SL', 480, NULL, 0, 'NEXT_MONTH', 'P-1520', 'P-1620', 'P-6510', TRUE, 50000, 'Straight line over 40 years.', 'v4.26'),
    ('RESERVOIRS', 'Reservoirs, tanks and intakes', 'Water and sewer network', 'SL', 600, NULL, 0, 'NEXT_MONTH', 'P-1520', 'P-1620', 'P-6510', TRUE, 50000, 'Straight line over 50 years.', 'v4.26'),
    ('PUMPS', 'Pumps, motors and switchgear', 'Plant and machinery', 'SL', 180, NULL, 5, 'NEXT_MONTH', 'P-1530', 'P-1630', 'P-6510', TRUE, 50000, 'Straight line over 15 years to a 5% residual.', 'v4.26'),
    ('TREATMENT', 'Treatment works plant', 'Plant and machinery', 'SL', 300, NULL, 0, 'NEXT_MONTH', 'P-1530', 'P-1630', 'P-6510', FALSE, 50000, 'Straight line over 25 years.', 'v4.26'),
    ('METERS', 'Customer and bulk meters', 'Customer meters', 'SL', 120, NULL, 0, 'NEXT_MONTH', 'P-1540', 'P-1640', 'P-6510', FALSE, 0, 'Straight line over 10 years.', 'v4.26'),
    ('VEHICLES', 'Motor vehicles', 'Motor vehicles', 'RB', NULL, 25, 0, 'NEXT_MONTH', 'P-1550', 'P-1650', 'P-6510', FALSE, 50000, 'Reducing balance at 25% a year.', 'v4.26'),
    ('MOTORCYCLES', 'Motorcycles', 'Motor vehicles', 'RB', NULL, 25, 0, 'NEXT_MONTH', 'P-1550', 'P-1650', 'P-6510', FALSE, 20000, 'Reducing balance at 25% a year.', 'v4.26'),
    ('ICT', 'Computers and ICT equipment', 'ICT, office equipment and furniture', 'SL', 36, NULL, 0, 'NEXT_MONTH', 'P-1560', 'P-1660', 'P-6510', FALSE, 20000, 'Straight line over 3 years.', 'v4.26'),
    ('FURNITURE', 'Furniture and fittings', 'ICT, office equipment and furniture', 'SL', 96, NULL, 0, 'NEXT_MONTH', 'P-1560', 'P-1660', 'P-6510', FALSE, 20000, 'Straight line over 8 years.', 'v4.26'),
    ('EQUIPMENT', 'Tools, laboratory and office equipment', 'ICT, office equipment and furniture', 'SL', 60, NULL, 0, 'NEXT_MONTH', 'P-1560', 'P-1660', 'P-6510', FALSE, 20000, 'Straight line over 5 years.', 'v4.26')
ON CONFLICT (code) DO NOTHING;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('FA_PHOTO','Asset photo (verification)','TECHNICAL',10,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.26'),
 ('FA_DOC','Asset document (title, logbook, valuation, board of survey)','FINANCE',30,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.26')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.27: tax (roadmap module 10)
ALTER TABLE kra_checks DROP CONSTRAINT IF EXISTS kra_checks_kind_check;
ALTER TABLE kra_checks ADD CONSTRAINT kra_checks_kind_check CHECK (kind IN ('PIN', 'TCC', 'PRN'));
CREATE TABLE IF NOT EXISTS tax_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- what the utility must file and pay, and when
CREATE TABLE IF NOT EXISTS tax_obligations (
    code          TEXT PRIMARY KEY,                           -- VAT, WHT, WHVAT, PAYE, NSSF, SHIF, AHL, NITA …
    name          TEXT NOT NULL,
    tax_head      TEXT NOT NULL,                              -- as on the KRA payment slip
    due_day       INTEGER NOT NULL CHECK (due_day BETWEEN 1 AND 28),
    months        INTEGER[],                                  -- NULL = every month; else the months a return falls due in (instalments)
    return_kind   TEXT,                                       -- VAT3, WHT, WHVAT, P10 …: how the return is built (NULL: the amount is entered)
    liability_account TEXT REFERENCES gl_accounts(account_no),-- what the payment clears
    reminder_days INTEGER[] NOT NULL DEFAULT '{5,1}',
    notify        TEXT,                                       -- email addresses or user names, comma separated
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    note          TEXT,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_tax_obl_acc ON tax_obligations (liability_account);
-- one return a month (or instalment) per obligation: prepared, approved, filed on iTax, slip, paid
CREATE TABLE IF NOT EXISTS tax_returns (
    id            BIGSERIAL PRIMARY KEY,
    obligation    TEXT NOT NULL REFERENCES tax_obligations(code),
    period        DATE NOT NULL,                              -- the month the return covers
    due_date      DATE NOT NULL,                              -- moved to the working day before when the date falls on a weekend or holiday
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'PREPARED', 'APPROVED', 'FILED', 'PAID', 'NIL')),
    amount        NUMERIC,                                    -- payable (negative: a credit carried forward)
    figures       JSONB,                                      -- the computation as prepared
    prepared_by   TEXT,
    prepared_at   TIMESTAMPTZ,
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ,
    filed_ref     TEXT,                                       -- the iTax acknowledgement number
    filed_by      TEXT,
    filed_at      TIMESTAMPTZ,
    prn           TEXT,                                       -- the payment slip
    prn_amount    NUMERIC,
    prn_at        TIMESTAMPTZ,
    prn_doc_id    BIGINT,
    settle_posting_id BIGINT,                                 -- VAT: output against input at filing
    paid_on       DATE,
    paid_ref      TEXT,
    paid_account  INTEGER,
    paid_by       TEXT,
    pay_posting_id BIGINT,
    UNIQUE (obligation, period)
);
CREATE INDEX IF NOT EXISTS ix_tax_returns_due ON tax_returns (due_date, status);
CREATE TABLE IF NOT EXISTS tax_reminders (
    return_id     BIGINT NOT NULL REFERENCES tax_returns(id),
    days_before   INTEGER NOT NULL,
    sent_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_to       TEXT,
    PRIMARY KEY (return_id, days_before)
);
-- VAT withheld from us by customers (government bodies), certificate by certificate: a credit in our VAT return
CREATE TABLE IF NOT EXISTS tax_whvat_received (
    id            BIGSERIAL PRIMARY KEY,
    cert_no       TEXT UNIQUE NOT NULL,
    customer_pin  TEXT NOT NULL,
    customer_name TEXT,
    invoice_ref   TEXT,                                       -- our invoice the VAT was withheld from
    cert_date     DATE NOT NULL,
    taxable       NUMERIC,
    amount        NUMERIC NOT NULL CHECK (amount > 0),
    period        DATE NOT NULL,                              -- the VAT return it is claimed in
    receipt_no    TEXT,                                       -- the receivables offset that settled the invoice
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_tax_whvat_period ON tax_whvat_received (period);
-- purchases reconciled to the eTIMS purchases schedule from iTax (sales use etims_recons)
CREATE TABLE IF NOT EXISTS tax_recons (
    id            BIGSERIAL PRIMARY KEY,
    period        DATE NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('PURCHASES')),
    filename      TEXT,
    result        JSONB NOT NULL,
    uploaded_by   TEXT NOT NULL,
    uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-1420', 'VAT withheld by customers (provisional)', 'POSTING', 'ASSET', TRUE, 9040, TRUE, 'ERP'),
    ('P-2250', 'VAT payable to KRA (provisional)', 'POSTING', 'LIABILITY', TRUE, 9041, TRUE, 'ERP'),
    ('P-2260', 'PAYE payable (provisional)', 'POSTING', 'LIABILITY', TRUE, 9042, TRUE, 'ERP'),
    ('P-2270', 'Statutory deductions payable: NSSF, SHIF, housing levy, NITA (provisional)', 'POSTING', 'LIABILITY', TRUE, 9043, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
INSERT INTO tax_obligations (code, name, tax_head, due_day, months, return_kind, liability_account, note, updated_by) VALUES
    ('VAT', 'Value added tax (VAT3)', 'VAT', 20, NULL, 'VAT3', 'P-2250', 'Sales from eTIMS, purchases from payables; filed and paid by the 20th', 'v4.27'),
    ('WHT', 'Withholding income tax', 'Withholding Income Tax', 20, NULL, 'WHT', 'P-2210', 'Withheld from suppliers at payment; remitted by the 20th', 'v4.27'),
    ('WHVAT', 'Withholding VAT', 'Withholding VAT', 20, NULL, 'WHVAT', 'P-2220', 'Withheld from suppliers at payment; remitted by the 20th', 'v4.27'),
    ('PAYE', 'PAYE (P10)', 'PAYE', 9, NULL, NULL, 'P-2260', 'From payroll; by the 9th', 'v4.27'),
    ('SHIF', 'Social Health Insurance Fund', 'SHIF', 9, NULL, NULL, 'P-2270', 'From payroll; by the 9th', 'v4.27'),
    ('AHL', 'Affordable housing levy', 'Housing Levy', 9, NULL, NULL, 'P-2270', 'From payroll; by the 9th', 'v4.27'),
    ('NSSF', 'NSSF contributions', 'NSSF', 9, NULL, NULL, 'P-2270', 'From payroll; by the 9th', 'v4.27'),
    ('NITA', 'NITA training levy', 'NITA', 9, NULL, NULL, 'P-2270', 'From payroll; by the 9th', 'v4.27')
ON CONFLICT (code) DO NOTHING;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('TAX_RETURN','Tax return and its schedules (as filed)','FINANCE',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.27'),
 ('TAX_SLIP','KRA payment slip','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.27'),
 ('WHVAT_CERT_IN','Withholding VAT certificate received from a customer','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.27')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.28: procurement (roadmap module 11a)
CREATE TABLE IF NOT EXISTS proc_settings (
    key           TEXT PRIMARY KEY,
    value         JSONB NOT NULL,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE SEQUENCE IF NOT EXISTS proc_seq;
-- the methods of the Public Procurement and Asset Disposal Act, with their thresholds as parameters
CREATE TABLE IF NOT EXISTS proc_methods (
    code            TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    min_value       NUMERIC NOT NULL DEFAULT 0,
    max_value       NUMERIC,                                  -- NULL: no ceiling
    min_bidders     INTEGER NOT NULL DEFAULT 1,               -- invitations (RFQ, restricted) or responsive bids expected
    advert_days     INTEGER NOT NULL DEFAULT 0,               -- days from publication to closing at least
    standstill_days INTEGER NOT NULL DEFAULT 0,               -- after notification of award, before the contract or order
    committee       BOOLEAN NOT NULL DEFAULT TRUE,            -- opening and evaluation committees
    opinion         BOOLEAN NOT NULL DEFAULT TRUE,            -- the head of procurement's professional opinion
    open_call       BOOLEAN NOT NULL DEFAULT FALSE,           -- advertised to all (else by invitation)
    justification   BOOLEAN NOT NULL DEFAULT FALSE,           -- needs a written justification (direct procurement)
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    note            TEXT,
    updated_by      TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- the annual procurement plan, line by line, each tied to a budget vote
CREATE TABLE IF NOT EXISTS proc_plans (
    id            BIGSERIAL PRIMARY KEY,
    fy            INTEGER UNIQUE NOT NULL,
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED')),
    version       INTEGER NOT NULL DEFAULT 0,
    submitted_by  TEXT,
    submitted_at  TIMESTAMPTZ,
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS proc_plan_lines (
    id            BIGSERIAL PRIMARY KEY,
    plan_id       BIGINT NOT NULL REFERENCES proc_plans(id),
    ref           TEXT UNIQUE NOT NULL,                       -- PL-2026-0001
    description   TEXT NOT NULL,
    category      TEXT NOT NULL CHECK (category IN ('GOODS', 'WORKS', 'SERVICES', 'CONSULTANCY')),
    code          TEXT NOT NULL,                              -- the budget vote it is paid from
    dept          TEXT,
    estimate      NUMERIC NOT NULL CHECK (estimate > 0),
    method        TEXT NOT NULL REFERENCES proc_methods(code),
    quarter       INTEGER NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    agpo          BOOLEAN NOT NULL DEFAULT FALSE,             -- reserved for the Access to Government Procurement Opportunities groups
    agpo_group    TEXT CHECK (agpo_group IN ('YOUTH', 'WOMEN', 'PWD', 'ANY')),
    status        TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (status IN ('PROPOSED', 'APPROVED', 'DROPPED')),
    added_in      INTEGER NOT NULL DEFAULT 0,                 -- the plan version that brought it in (an amendment if > 1)
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_proc_pl_plan ON proc_plan_lines (plan_id);
CREATE INDEX IF NOT EXISTS ix_proc_pl_method ON proc_plan_lines (method);
-- supplier prequalification, by financial year (the supplier itself lives in payables)
CREATE TABLE IF NOT EXISTS proc_prequal (
    id            BIGSERIAL PRIMARY KEY,
    supplier_id   INTEGER NOT NULL REFERENCES ap_suppliers(id),
    fy            INTEGER NOT NULL,
    categories    TEXT[] NOT NULL,                            -- what it is prequalified to supply
    brs_no        TEXT,                                       -- registration number at the Business Registration Service
    agpo_group    TEXT CHECK (agpo_group IN ('YOUTH', 'WOMEN', 'PWD')),
    agpo_cert     TEXT,
    agpo_expiry   DATE,
    checks        JSONB,                                      -- {PIN, TCC, BRS}: what KRA and BRS said, when
    status        TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'WITHDRAWN')),
    note          TEXT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    UNIQUE (supplier_id, fy)
);
-- a procurement: from the requisition(s) to the award
CREATE TABLE IF NOT EXISTS proc_tenders (
    id              BIGSERIAL PRIMARY KEY,
    tender_no       TEXT UNIQUE NOT NULL,
    title           TEXT NOT NULL,
    category        TEXT NOT NULL CHECK (category IN ('GOODS', 'WORKS', 'SERVICES', 'CONSULTANCY')),
    method          TEXT NOT NULL REFERENCES proc_methods(code),
    fy              INTEGER NOT NULL,
    plan_line_id    BIGINT REFERENCES proc_plan_lines(id),
    req_nos         TEXT[] NOT NULL DEFAULT '{}',
    estimate        NUMERIC NOT NULL,
    agpo            BOOLEAN NOT NULL DEFAULT FALSE,
    agpo_group      TEXT,
    justification   TEXT,
    status          TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'PUBLISHED', 'CLOSED', 'EVALUATED', 'OPINION', 'AWARDED', 'CONTRACTED', 'CANCELLED')),
    published_on    DATE,
    closing_at      TIMESTAMPTZ,
    opened_at       TIMESTAMPTZ,
    tech_pass       NUMERIC NOT NULL DEFAULT 70,              -- the technical score a bid needs to be compared on price
    evaluation      JSONB,                                    -- the evaluation committee's report (ranking, reasons)
    recommended_bid BIGINT,
    opinion         TEXT,
    opinion_concurs BOOLEAN,
    opinion_by      TEXT,
    opinion_at      TIMESTAMPTZ,
    awarded_bid     BIGINT,
    award_value     NUMERIC,
    awarded_by      TEXT,
    awarded_at      TIMESTAMPTZ,
    notified_at     TIMESTAMPTZ,
    standstill_until DATE,
    po_no           TEXT,
    contract_no     TEXT,
    cancel_reason   TEXT,
    egp_ref         TEXT,                                     -- its number on the e-GP portal, once exported
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_proc_tenders_status ON proc_tenders (status, fy);
CREATE INDEX IF NOT EXISTS ix_proc_tenders_plan ON proc_tenders (plan_line_id);
CREATE INDEX IF NOT EXISTS ix_proc_tenders_method ON proc_tenders (method);
CREATE TABLE IF NOT EXISTS proc_invites (
    tender_id     BIGINT NOT NULL REFERENCES proc_tenders(id),
    supplier_id   INTEGER NOT NULL REFERENCES ap_suppliers(id),
    invited_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tender_id, supplier_id)
);
CREATE INDEX IF NOT EXISTS ix_proc_invites_sup ON proc_invites (supplier_id);
CREATE TABLE IF NOT EXISTS proc_notes (                       -- clarifications and addenda, issued to every bidder
    id            BIGSERIAL PRIMARY KEY,
    tender_id     BIGINT NOT NULL REFERENCES proc_tenders(id),
    kind          TEXT NOT NULL CHECK (kind IN ('CLARIFICATION', 'ADDENDUM')),
    question      TEXT,
    answer        TEXT NOT NULL,
    new_closing   TIMESTAMPTZ,
    issued_by     TEXT NOT NULL,
    issued_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_proc_notes_t ON proc_notes (tender_id);
CREATE TABLE IF NOT EXISTS proc_bids (
    id            BIGSERIAL PRIMARY KEY,
    tender_id     BIGINT NOT NULL REFERENCES proc_tenders(id),
    supplier_id   INTEGER NOT NULL REFERENCES ap_suppliers(id),
    bid_no        INTEGER NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL,
    amount        NUMERIC,                                    -- read out at opening
    line_prices   JSONB,                                      -- [{n, unit_price}] against the requisition lines, if priced by line
    security      NUMERIC,
    security_ref  TEXT,
    late          BOOLEAN NOT NULL DEFAULT FALSE,             -- received after closing: returned unopened
    withdrawn     BOOLEAN NOT NULL DEFAULT FALSE,
    received_by   TEXT NOT NULL,
    UNIQUE (tender_id, supplier_id),
    UNIQUE (tender_id, bid_no)
);
CREATE INDEX IF NOT EXISTS ix_proc_bids_sup ON proc_bids (supplier_id);
CREATE TABLE IF NOT EXISTS proc_committee (
    tender_id     BIGINT NOT NULL REFERENCES proc_tenders(id),
    kind          TEXT NOT NULL CHECK (kind IN ('OPENING', 'EVALUATION', 'INSPECTION')),
    username      TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('CHAIR', 'SECRETARY', 'MEMBER')),
    appointed_by  TEXT NOT NULL,
    appointed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tender_id, kind, username)
);
CREATE TABLE IF NOT EXISTS proc_declarations (                -- conflict of interest, before seeing the bids
    tender_id     BIGINT NOT NULL REFERENCES proc_tenders(id),
    username      TEXT NOT NULL,
    conflict      BOOLEAN NOT NULL,
    detail        TEXT,
    declared_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tender_id, username)
);
CREATE TABLE IF NOT EXISTS proc_criteria (
    id            BIGSERIAL PRIMARY KEY,
    tender_id     BIGINT NOT NULL REFERENCES proc_tenders(id),
    stage         TEXT NOT NULL CHECK (stage IN ('PRELIMINARY', 'TECHNICAL')),
    n             INTEGER NOT NULL,
    text          TEXT NOT NULL,
    max_score     NUMERIC,                                    -- technical criteria; preliminary ones are pass / fail
    UNIQUE (tender_id, stage, n)
);
CREATE TABLE IF NOT EXISTS proc_scores (
    bid_id        BIGINT NOT NULL REFERENCES proc_bids(id),
    criterion_id  BIGINT NOT NULL REFERENCES proc_criteria(id),
    username      TEXT NOT NULL,
    passed        BOOLEAN,                                    -- preliminary
    score         NUMERIC,                                    -- technical
    note          TEXT,
    scored_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (bid_id, criterion_id, username)
);
CREATE INDEX IF NOT EXISTS ix_proc_scores_crit ON proc_scores (criterion_id);
-- contracts: the award's terms, milestones, performance security and variations
CREATE TABLE IF NOT EXISTS proc_contracts (
    id              BIGSERIAL PRIMARY KEY,
    contract_no     TEXT UNIQUE NOT NULL,
    tender_id       BIGINT REFERENCES proc_tenders(id),
    supplier_id     INTEGER NOT NULL REFERENCES ap_suppliers(id),
    title           TEXT NOT NULL,
    value           NUMERIC NOT NULL,                         -- as signed
    start_date      DATE NOT NULL,
    end_date        DATE NOT NULL,
    signed_on       DATE NOT NULL,
    po_no           TEXT,
    security_amount NUMERIC,
    security_kind   TEXT,                                     -- bank guarantee, insurance bond …
    security_issuer TEXT,
    security_ref    TEXT,
    security_expiry DATE,
    status          TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'COMPLETED', 'TERMINATED')),
    egp_ref         TEXT,
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_proc_contracts_t ON proc_contracts (tender_id);
CREATE INDEX IF NOT EXISTS ix_proc_contracts_s ON proc_contracts (supplier_id);
CREATE TABLE IF NOT EXISTS proc_milestones (
    id            BIGSERIAL PRIMARY KEY,
    contract_id   BIGINT NOT NULL REFERENCES proc_contracts(id),
    n             INTEGER NOT NULL,
    description   TEXT NOT NULL,
    due_date      DATE NOT NULL,
    amount        NUMERIC NOT NULL DEFAULT 0,
    done_on       DATE,
    done_by       TEXT,
    UNIQUE (contract_id, n)
);
CREATE TABLE IF NOT EXISTS proc_variations (
    id            BIGSERIAL PRIMARY KEY,
    var_no        TEXT UNIQUE NOT NULL,
    contract_id   BIGINT NOT NULL REFERENCES proc_contracts(id),
    amount        NUMERIC NOT NULL,                           -- + or −
    days          INTEGER NOT NULL DEFAULT 0,                 -- extension of time
    reason        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED', 'APPROVED', 'REJECTED')),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_proc_var_c ON proc_variations (contract_id);
-- every step, dated, signed by the person and chained: each entry's hash covers the one before
CREATE TABLE IF NOT EXISTS proc_trail (
    id            BIGSERIAL PRIMARY KEY,
    subject       TEXT NOT NULL,                              -- TENDER:<no> | PLAN:<fy> | CONTRACT:<no> | REQ:<no>
    step          TEXT NOT NULL,
    detail        JSONB,
    by_user       TEXT NOT NULL,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    prev_hash     TEXT,
    hash          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_proc_trail_subject ON proc_trail (subject, id);
ALTER TABLE ap_orders ADD COLUMN IF NOT EXISTS order_kind TEXT NOT NULL DEFAULT 'LPO';
ALTER TABLE ap_orders ADD COLUMN IF NOT EXISTS tender_no TEXT;
INSERT INTO proc_methods (code, name, min_value, max_value, min_bidders, advert_days, standstill_days, committee, opinion, open_call, justification, note, updated_by) VALUES
    ('OPEN', 'Open tender (national)', 0, NULL, 1, 14, 14, TRUE, TRUE, TRUE, FALSE, 'PPADA s.96: advertised; 14 days at least to close; 14-day standstill after notification', 'v4.28'),
    ('RESTRICTED', 'Restricted tender', 0, NULL, 3, 7, 14, TRUE, TRUE, FALSE, TRUE, 'PPADA s.102: complex or specialised; by invitation of prequalified suppliers', 'v4.28'),
    ('RFQ', 'Request for quotations', 0, 1000000, 3, 3, 0, TRUE, TRUE, FALSE, FALSE, 'PPADA s.105: at least three prequalified suppliers invited; the ceiling is a parameter', 'v4.28'),
    ('LOW_VALUE', 'Low-value procurement', 0, 50000, 1, 0, 0, FALSE, FALSE, FALSE, FALSE, 'PPADA s.107: one quotation; the ceiling is a parameter', 'v4.28'),
    ('DIRECT', 'Direct procurement', 0, NULL, 1, 0, 0, TRUE, TRUE, FALSE, TRUE, 'PPADA s.103: only where the conditions are met; written justification; reported to PPRA', 'v4.28'),
    ('FRAMEWORK', 'Call-off under a framework agreement', 0, NULL, 1, 0, 0, FALSE, FALSE, FALSE, FALSE, 'PPADA s.114: against a framework already awarded', 'v4.28')
ON CONFLICT (code) DO NOTHING;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('PROC_DOC','Tender document, addendum or evaluation report','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.28'),
 ('PROC_LETTER','Notification of award / regret letter','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.28'),
 ('PROC_LPO','Local purchase / service order (signed)','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.28'),
 ('PROC_CONTRACT','Contract and performance security','PROCUREMENT',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.28')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.29: inventory (roadmap module 11b)
-- The stores ledger: every store, every item, every movement at cost, and the same value in the GL inventory account.
-- The catalogue stays in cis_materials (the connection BOMs and store requisitions already use it); quantities live per store.
CREATE SEQUENCE IF NOT EXISTS inv_seq;
CREATE TABLE IF NOT EXISTS inv_settings (
    key         TEXT PRIMARY KEY,
    value       JSONB,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS inv_stores (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'STORE' CHECK (kind IN ('STORE', 'SUB', 'VAN', 'SITE')),
    location    TEXT,
    keeper      TEXT,                                       -- the storekeeper (issues from it on the phone)
    department  TEXT,
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    counting_id INTEGER,                                    -- a stock take is running: nothing moves in or out until it is decided
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO inv_stores (code, name, kind) VALUES ('MAIN', 'Main store', 'STORE') ON CONFLICT (code) DO NOTHING;
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS category TEXT;
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS barcode TEXT;
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS reorder_qty NUMERIC NOT NULL DEFAULT 0;
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS max_level NUMERIC NOT NULL DEFAULT 0;
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS serialised BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS legacy_qty NUMERIC NOT NULL DEFAULT 0;    -- counted before v4.29, not yet taken on at cost
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS issue_account TEXT;                         -- consumables charged elsewhere (chemicals ...)
ALTER TABLE cis_materials ADD COLUMN IF NOT EXISTS last_cost NUMERIC;
CREATE UNIQUE INDEX IF NOT EXISTS ux_cis_materials_barcode ON cis_materials (barcode) WHERE barcode IS NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM inv_settings WHERE key = 'v429_legacy') THEN
        UPDATE cis_materials SET legacy_qty = stock_qty, stock_qty = 0 WHERE stock_qty > 0;
        INSERT INTO inv_settings (key, value, updated_by) VALUES ('v429_legacy', 'true', 'v4.29');
    END IF;
END $$;
CREATE TABLE IF NOT EXISTS inv_balances (
    store       TEXT NOT NULL REFERENCES inv_stores (code),
    code        TEXT NOT NULL REFERENCES cis_materials (code),
    qty         NUMERIC NOT NULL DEFAULT 0 CHECK (qty >= 0),
    value       NUMERIC(16,2) NOT NULL DEFAULT 0,
    bin         TEXT,
    PRIMARY KEY (store, code)
);
-- receipt layers: FIFO takes from the oldest; under weighted average they only age the stock
CREATE TABLE IF NOT EXISTS inv_layers (
    id          BIGSERIAL PRIMARY KEY,
    store       TEXT NOT NULL,
    code        TEXT NOT NULL,
    received_on DATE NOT NULL,
    qty_in      NUMERIC NOT NULL,
    qty_left    NUMERIC NOT NULL,
    value_left  NUMERIC(16,2) NOT NULL,
    unit_cost   NUMERIC(18,6) NOT NULL,
    move_id     BIGINT
);
CREATE INDEX IF NOT EXISTS ix_inv_layers_open ON inv_layers (store, code, id) WHERE qty_left > 0;
CREATE TABLE IF NOT EXISTS inv_moves (
    id          BIGSERIAL PRIMARY KEY,
    doc_no      TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('TAKE_ON', 'RECEIPT', 'DIRECT', 'ISSUE', 'RETURN', 'TRANSFER_OUT', 'TRANSFER_IN', 'COUNT', 'REVALUE', 'GRN_REVERSAL')),
    store       TEXT NOT NULL,
    code        TEXT NOT NULL,
    qty         NUMERIC NOT NULL,                           -- + in, - out
    value       NUMERIC(16,2) NOT NULL,                     -- + in, - out, at cost
    on_date     DATE NOT NULL,
    method      TEXT,
    target_kind TEXT,                                       -- JOB, WORK, PROJECT, ASSET, DEPT (issues and returns)
    target      TEXT,
    account_no  TEXT,                                       -- the other side of the posting
    issue_id    BIGINT,                                     -- a return: the issue it comes back from
    serial      TEXT,
    posting_id  INTEGER,
    note        TEXT,
    by_user     TEXT NOT NULL,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_inv_moves_item ON inv_moves (store, code, id);
CREATE INDEX IF NOT EXISTS ix_inv_moves_doc ON inv_moves (doc_no);
CREATE INDEX IF NOT EXISTS ix_inv_moves_target ON inv_moves (target_kind, target);
CREATE INDEX IF NOT EXISTS ix_inv_moves_date ON inv_moves (on_date);
-- goods received against an order, inspected and accepted by a committee before they enter the stores ledger
CREATE TABLE IF NOT EXISTS inv_inspections (
    id            SERIAL PRIMARY KEY,
    ins_no        TEXT NOT NULL UNIQUE,
    po_id         INTEGER NOT NULL,
    po_no         TEXT NOT NULL,
    supplier      TEXT,
    store         TEXT NOT NULL REFERENCES inv_stores (code),
    delivery_note TEXT,
    received_on   DATE NOT NULL,
    lines         JSONB NOT NULL,                           -- [{n, code, description, qty, serials}]
    committee     JSONB NOT NULL,                           -- usernames
    status        TEXT NOT NULL DEFAULT 'INSPECTION' CHECK (status IN ('INSPECTION', 'ACCEPTED', 'REJECTED', 'CANCELLED', 'REVERSED')),
    accepted      JSONB,                                    -- [{n, code, qty, value}]
    value         NUMERIC(16,2),
    grn_id        INTEGER,                                  -- payables GRN that posted it
    grn_no        TEXT,
    received_by   TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at    TIMESTAMPTZ,
    note          TEXT
);
CREATE INDEX IF NOT EXISTS ix_inv_inspections_po ON inv_inspections (po_id);
CREATE TABLE IF NOT EXISTS inv_signoffs (
    inspection_id INTEGER NOT NULL REFERENCES inv_inspections (id),
    member        TEXT NOT NULL,
    verdict       TEXT NOT NULL CHECK (verdict IN ('ACCEPT', 'PART', 'REJECT')),
    lines         JSONB,                                    -- [{n, qty}] accepted
    note          TEXT,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (inspection_id, member)
);
-- materials asked for (by a plumber on the phone, a foreman, a department) and issued by the store
CREATE TABLE IF NOT EXISTS inv_requests (
    id            SERIAL PRIMARY KEY,
    req_no        TEXT NOT NULL UNIQUE,
    store         TEXT NOT NULL REFERENCES inv_stores (code),
    target_kind   TEXT NOT NULL CHECK (target_kind IN ('JOB', 'WORK', 'PROJECT', 'ASSET', 'DEPT')),
    target        TEXT NOT NULL,
    department    TEXT,
    purpose       TEXT,
    lines         JSONB NOT NULL,                           -- [{code, name, unit, qty, issued, returned}]
    status        TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'ISSUED', 'CANCELLED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_by     TEXT,
    issued_at     TIMESTAMPTZ,
    issued_to     TEXT,
    doc_no        TEXT,
    value         NUMERIC(16,2)
);
CREATE INDEX IF NOT EXISTS ix_inv_requests_status ON inv_requests (status, store);
CREATE TABLE IF NOT EXISTS inv_transfers (
    id            SERIAL PRIMARY KEY,
    tr_no         TEXT NOT NULL UNIQUE,
    from_store    TEXT NOT NULL REFERENCES inv_stores (code),
    to_store      TEXT NOT NULL REFERENCES inv_stores (code),
    lines         JSONB NOT NULL,                           -- [{code, qty, value, slices: [[qty, value], ...]}]
    value         NUMERIC(16,2) NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'IN_TRANSIT' CHECK (status IN ('IN_TRANSIT', 'RECEIVED')),
    note          TEXT,
    sent_by       TEXT NOT NULL,
    sent_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    received_by   TEXT,
    received_at   TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS inv_counts (
    id            SERIAL PRIMARY KEY,
    count_no      TEXT NOT NULL UNIQUE,
    store         TEXT NOT NULL REFERENCES inv_stores (code),
    blind         BOOLEAN NOT NULL DEFAULT TRUE,            -- counters do not see the system quantity
    status        TEXT NOT NULL DEFAULT 'COUNTING' CHECK (status IN ('COUNTING', 'SUBMITTED', 'APPROVED', 'CANCELLED')),
    lines         JSONB NOT NULL,                           -- [{code, name, unit, system, counted, by, at}]
    variance      JSONB,                                    -- at submission: [{code, qty, value}]
    gain          NUMERIC(16,2),
    loss          NUMERIC(16,2),
    posting_id    INTEGER,
    note          TEXT,
    started_by    TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    submitted_by  TEXT,
    submitted_at  TIMESTAMPTZ,
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ
);
-- the valuation method by financial year: changed only from the first day of a year, with a revaluation journal and a note
CREATE TABLE IF NOT EXISTS inv_policy (
    fy            INTEGER PRIMARY KEY,
    method        TEXT NOT NULL CHECK (method IN ('FIFO', 'WAC')),
    previous      TEXT NOT NULL,
    effective_from DATE NOT NULL,
    status        TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED')),
    reason        TEXT NOT NULL,
    note          TEXT NOT NULL,                            -- the policy-change note for the financial statements
    revaluation   NUMERIC(16,2),
    details       JSONB,
    posting_id    INTEGER,
    doc_id        INTEGER,
    proposed_by   TEXT NOT NULL,
    proposed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ
);
ALTER TABLE cis_meter_stock ADD COLUMN IF NOT EXISTS item TEXT;
ALTER TABLE cis_meter_stock ADD COLUMN IF NOT EXISTS store TEXT;
ALTER TABLE cis_meter_stock ADD COLUMN IF NOT EXISTS ref TEXT;
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-1450', 'Inventory: stores (provisional)', 'POSTING', 'ASSET', TRUE, 9040, TRUE, 'ERP'),
    ('P-3595', 'Stores take-on (provisional)', 'POSTING', 'EQUITY', TRUE, 9041, TRUE, 'ERP'),
    ('P-6610', 'Materials used on connections and meter jobs (provisional)', 'POSTING', 'EXPENSE', TRUE, 9042, TRUE, 'ERP'),
    ('P-6620', 'Materials used on repairs and maintenance (provisional)', 'POSTING', 'EXPENSE', TRUE, 9043, TRUE, 'ERP'),
    ('P-6630', 'General stores consumed (provisional)', 'POSTING', 'EXPENSE', TRUE, 9044, TRUE, 'ERP'),
    ('P-6640', 'Stock count gains and losses (provisional)', 'POSTING', 'EXPENSE', TRUE, 9045, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v429_controls') THEN
        UPDATE gl_accounts SET direct_posting = FALSE WHERE account_no IN ('P-1450');
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v429_controls', 'true', 'v4.29');
    END IF;
END $$;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('INV_INSPECTION','Inspection and acceptance certificate (goods received)','PROCUREMENT',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.29'),
 ('INV_POLICY','Inventory valuation policy change note','FINANCE',0,'PERMANENT',FALSE,FALSE,NULL,TRUE,'v4.29'),
 ('INV_COUNT','Stock take sheets and variance report','FINANCE',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.29')
ON CONFLICT (code) DO NOTHING;
CREATE INDEX IF NOT EXISTS ix_inv_balances_code ON inv_balances (code);
CREATE INDEX IF NOT EXISTS ix_inv_transfers_from ON inv_transfers (from_store);
CREATE INDEX IF NOT EXISTS ix_inv_transfers_to ON inv_transfers (to_store);
CREATE INDEX IF NOT EXISTS ix_inv_inspections_store ON inv_inspections (store);
CREATE INDEX IF NOT EXISTS ix_inv_requests_store ON inv_requests (store);
CREATE INDEX IF NOT EXISTS ix_inv_counts_store ON inv_counts (store);

-- ============================================================================================ v4.30: fleet (roadmap module 11c)
-- Every vehicle's cost per kilometre, and every litre of fuel accounted for.
CREATE SEQUENCE IF NOT EXISTS fleet_seq;
CREATE TABLE IF NOT EXISTS fleet_settings (
    key         TEXT PRIMARY KEY,
    value       JSONB,
    updated_by  TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS fleet_vehicles (
    id            SERIAL PRIMARY KEY,
    reg_no        TEXT NOT NULL UNIQUE,
    kind          TEXT NOT NULL DEFAULT 'VEHICLE' CHECK (kind IN ('VEHICLE', 'PICKUP', 'MOTORBIKE', 'EXHAUSTER', 'BOWSER', 'TRUCK', 'PLANT', 'GENERATOR')),
    make          TEXT,
    model         TEXT,
    year          INTEGER,
    fuel_type     TEXT NOT NULL DEFAULT 'DIESEL' CHECK (fuel_type IN ('DIESEL', 'PETROL', 'ELECTRIC')),
    tank_litres   NUMERIC,
    meter         TEXT NOT NULL DEFAULT 'KM' CHECK (meter IN ('KM', 'HOURS')),
    expected_l100 NUMERIC,                                   -- litres per 100 km (or per 100 hours for plant)
    odo_reading   NUMERIC NOT NULL DEFAULT 0,                -- the last odometer (or hour-meter) read by a person
    odo_read_at   TIMESTAMPTZ NOT NULL DEFAULT now(),        -- GPS kilometres after this are added to it
    asset_no      TEXT,                                      -- the fixed asset (depreciation joins its cost per km)
    department    TEXT,
    station       TEXT,
    driver        TEXT,                                      -- the usual driver / custodian
    gps_unit      TEXT,                                      -- the tracker's id on the tracking platform
    fuel_card     TEXT,
    status        TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'IN_REPAIR', 'GROUNDED', 'DISPOSED')),
    note          TEXT,
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS fleet_drivers (
    username      TEXT PRIMARY KEY,
    full_name     TEXT NOT NULL,
    phone         TEXT,
    licence_no    TEXT,
    licence_classes TEXT,
    licence_expiry DATE,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS fleet_documents (
    id            SERIAL PRIMARY KEY,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    kind          TEXT NOT NULL CHECK (kind IN ('INSURANCE', 'INSPECTION', 'ROAD_LICENCE', 'SPEED_GOVERNOR', 'TRACKER', 'OTHER')),
    number        TEXT,
    provider      TEXT,
    starts_on     DATE,
    expires_on    DATE NOT NULL,
    amount        NUMERIC(16,2),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fleet_documents_vehicle ON fleet_documents (vehicle_id, kind, expires_on);
CREATE TABLE IF NOT EXISTS fleet_schedules (
    id            SERIAL PRIMARY KEY,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    name          TEXT NOT NULL,
    every_km      NUMERIC,                                   -- or hours, for plant
    every_days    INTEGER,
    last_km       NUMERIC NOT NULL DEFAULT 0,
    last_date     DATE,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS ix_fleet_schedules_vehicle ON fleet_schedules (vehicle_id);
CREATE TABLE IF NOT EXISTS fleet_services (
    id            SERIAL PRIMARY KEY,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    schedule_id   INTEGER REFERENCES fleet_schedules (id),
    done_on       DATE NOT NULL,
    odometer      NUMERIC,
    description   TEXT NOT NULL,
    cost          NUMERIC(16,2),
    supplier      TEXT,
    invoice_ref   TEXT,                                      -- the supplier invoice in payables (its cost posts there, by vehicle)
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fleet_services_vehicle ON fleet_services (vehicle_id);
CREATE INDEX IF NOT EXISTS ix_fleet_services_schedule ON fleet_services (schedule_id);
CREATE TABLE IF NOT EXISTS fleet_incidents (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    kind          TEXT NOT NULL CHECK (kind IN ('ACCIDENT', 'BREAKDOWN', 'REPAIR', 'THEFT')),
    occurred_at   TIMESTAMPTZ NOT NULL,
    driver        TEXT,
    place         TEXT,
    description   TEXT NOT NULL,
    police_ob     TEXT,
    third_party   TEXT,
    estimate      NUMERIC(16,2),
    actual        NUMERIC(16,2),
    insurer_claim TEXT,
    recovered     NUMERIC(16,2),
    days_off_road INTEGER,
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_by     TEXT,
    closed_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_fleet_incidents_vehicle ON fleet_incidents (vehicle_id);
-- work tickets: a trip asked for, approved with a vehicle and a driver, driven, closed with the odometer
CREATE TABLE IF NOT EXISTS fleet_tickets (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    vehicle_id    INTEGER REFERENCES fleet_vehicles (id),
    driver        TEXT,
    requested_by  TEXT NOT NULL,
    purpose       TEXT NOT NULL,
    destination   TEXT,
    target_kind   TEXT NOT NULL CHECK (target_kind IN ('JOB', 'WORK', 'PROJECT', 'DEPT', 'EXHAUSTER')),
    target        TEXT NOT NULL,
    department    TEXT,
    project       TEXT,
    depart_at     TIMESTAMPTZ NOT NULL,
    return_by     TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'APPROVED', 'OUT', 'CLOSED', 'REJECTED', 'CANCELLED')),
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ,
    odo_out       NUMERIC,
    odo_in        NUMERIC,
    out_at        TIMESTAMPTZ,
    in_at         TIMESTAMPTZ,
    km            NUMERIC,                                   -- by the odometer
    gps_km        NUMERIC,                                   -- by the trips matched to it
    note          TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fleet_tickets_vehicle ON fleet_tickets (vehicle_id, out_at);
CREATE INDEX IF NOT EXISTS ix_fleet_tickets_status ON fleet_tickets (status);
CREATE TABLE IF NOT EXISTS fleet_trips (
    id            BIGSERIAL PRIMARY KEY,
    source        TEXT NOT NULL,                             -- WIALON, GPS_SIM, CSV
    ext_id        TEXT NOT NULL,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    started_at    TIMESTAMPTZ NOT NULL,
    ended_at      TIMESTAMPTZ NOT NULL,
    start_lat     NUMERIC, start_lon NUMERIC, end_lat NUMERIC, end_lon NUMERIC,
    km            NUMERIC NOT NULL,
    max_speed     NUMERIC,
    idle_min      NUMERIC,
    path          JSONB,                                     -- [[lat, lon], ...] simplified
    ticket_id     INTEGER REFERENCES fleet_tickets (id),
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, ext_id)
);
CREATE INDEX IF NOT EXISTS ix_fleet_trips_vehicle ON fleet_trips (vehicle_id, started_at);
CREATE INDEX IF NOT EXISTS ix_fleet_trips_ticket ON fleet_trips (ticket_id);
CREATE TABLE IF NOT EXISTS fleet_fuel (
    id            BIGSERIAL PRIMARY KEY,
    source        TEXT NOT NULL,                             -- CARD, PESAPAL, MANUAL
    ext_id        TEXT NOT NULL,
    batch         TEXT NOT NULL,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    driver        TEXT,
    at            TIMESTAMPTZ NOT NULL,
    litres        NUMERIC NOT NULL,
    amount        NUMERIC(16,2) NOT NULL,
    station       TEXT,
    odometer      NUMERIC,
    card_no       TEXT,
    flags         JSONB NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'OK' CHECK (status IN ('OK', 'FLAGGED', 'CLEARED')),
    cleared_by    TEXT,
    clear_note    TEXT,
    posting_id    INTEGER,
    imported_by   TEXT NOT NULL,
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, ext_id)
);
CREATE INDEX IF NOT EXISTS ix_fleet_fuel_vehicle ON fleet_fuel (vehicle_id, at);
CREATE TABLE IF NOT EXISTS fleet_tank (
    id            BIGSERIAL PRIMARY KEY,
    vehicle_id    INTEGER NOT NULL REFERENCES fleet_vehicles (id),
    at            TIMESTAMPTZ NOT NULL,
    litres        NUMERIC NOT NULL,
    UNIQUE (vehicle_id, at)
);
CREATE TABLE IF NOT EXISTS fleet_alloc_runs (
    id            SERIAL PRIMARY KEY,
    run_no        TEXT NOT NULL UNIQUE,
    period        DATE NOT NULL,
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'POSTED', 'REVERSED', 'CANCELLED')),
    vehicles      JSONB NOT NULL,                            -- per vehicle: pool, km, rate
    lines         JSONB NOT NULL,                            -- per ticket: km, amount, target
    total         NUMERIC(16,2) NOT NULL,
    posting_id    INTEGER,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fleet_alloc_period ON fleet_alloc_runs (period) WHERE status IN ('DRAFT', 'POSTED');
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-1135', 'Fuel wallet: Pesapal Drive prepaid (provisional)', 'POSTING', 'ASSET', TRUE, 9046, TRUE, 'ERP'),
    ('P-2140', 'Fuel cards payable (provisional)', 'POSTING', 'LIABILITY', TRUE, 9047, TRUE, 'ERP'),
    ('P-6710', 'Fuel and oil (provisional)', 'POSTING', 'EXPENSE', TRUE, 9048, TRUE, 'ERP'),
    ('P-6720', 'Vehicle repairs, servicing and tyres (provisional)', 'POSTING', 'EXPENSE', TRUE, 9049, TRUE, 'ERP'),
    ('P-6730', 'Vehicle insurance and licences (provisional)', 'POSTING', 'EXPENSE', TRUE, 9050, TRUE, 'ERP'),
    ('P-6750', 'Transport charged to jobs and repairs (provisional)', 'POSTING', 'EXPENSE', TRUE, 9051, TRUE, 'ERP'),
    ('P-6760', 'Transport charged to departments (provisional)', 'POSTING', 'EXPENSE', TRUE, 9052, TRUE, 'ERP'),
    ('P-6770', 'Exhauster trips: transport cost (provisional)', 'POSTING', 'EXPENSE', TRUE, 9053, TRUE, 'ERP'),
    ('P-6790', 'Fleet costs recovered (provisional)', 'POSTING', 'EXPENSE', TRUE, 9054, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
-- the vehicle dimension: dimension 6, while finance has not given it another use
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gl_settings WHERE key = 'v430_vehicle_dim') THEN
        UPDATE gl_dimensions SET label = 'Vehicle', active = TRUE, updated_by = 'v4.30'
         WHERE code = 'dim6' AND label = 'Dimension 6' AND NOT EXISTS (SELECT 1 FROM gl_posting_lines WHERE dim6 IS NOT NULL LIMIT 1);
        INSERT INTO gl_settings (key, value, updated_by) VALUES ('v430_vehicle_dim', 'true', 'v4.30');
    END IF;
END $$;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('FLEET_DOC','Vehicle document (logbook, insurance, inspection)','TECHNICAL',7,'RECORD_CLOSED',FALSE,FALSE,NULL,TRUE,'v4.30'),
 ('FLEET_INCIDENT','Accident / repair report, police abstract, photos','TECHNICAL',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.30')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.31: people (roadmap module 12)
-- One true staff record from offer letter to exit; payroll that matches Business Central to the shilling; leave everyone trusts.
CREATE SEQUENCE IF NOT EXISTS hr_seq;
CREATE TABLE IF NOT EXISTS hr_settings (key TEXT PRIMARY KEY, value JSONB, updated_by TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
-- statutory rates as dated data: a change is data entry (with its source and approver), never a code change
CREATE TABLE IF NOT EXISTS stat_rates (
    id            SERIAL PRIMARY KEY,
    code          TEXT NOT NULL CHECK (code IN ('PAYE_BANDS', 'PERSONAL_RELIEF', 'SHIF', 'NSSF', 'AHL', 'NITA')),
    effective_from DATE NOT NULL,
    value         JSONB NOT NULL,
    source        TEXT,                                      -- Finance Act, gazette notice, circular
    reference     TEXT,
    status        TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED')),
    proposed_by   TEXT NOT NULL,
    proposed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_stat_rates ON stat_rates (code, effective_from) WHERE status IN ('PROPOSED', 'APPROVED');
CREATE TABLE IF NOT EXISTS hr_positions (
    id            SERIAL PRIMARY KEY,
    code          TEXT NOT NULL UNIQUE,
    title         TEXT NOT NULL,
    department    TEXT,
    grade         TEXT,
    approved      INTEGER NOT NULL DEFAULT 1 CHECK (approved >= 0),   -- approved establishment
    profile       TEXT,                                      -- the system profile a holder gets on day one
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS hr_employees (
    id            SERIAL PRIMARY KEY,
    staff_no      TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    id_no         TEXT NOT NULL,
    kra_pin       TEXT,
    nssf_no       TEXT,
    sha_no        TEXT,
    phone         TEXT,
    email         TEXT,
    dob           DATE,
    gender        TEXT,
    position_id   INTEGER REFERENCES hr_positions (id),
    department    TEXT,
    grade         TEXT,
    hire_date     DATE NOT NULL,
    contract_type TEXT NOT NULL DEFAULT 'PERMANENT' CHECK (contract_type IN ('PERMANENT', 'CONTRACT', 'CASUAL', 'INTERN')),
    contract_end  DATE,
    status        TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'SUSPENDED', 'EXITED')),
    exit_date     DATE,
    exit_reason   TEXT,
    username      TEXT,
    basic_pay     NUMERIC(16,2) NOT NULL DEFAULT 0,
    bank          JSONB,                                     -- {bank, bank_code, branch, account_no, account_name}
    next_of_kin   JSONB,
    qualifications JSONB,
    iprs          JSONB,                                     -- the result only: {ok, at, name_match}
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_hr_employees_id ON hr_employees (id_no);
CREATE INDEX IF NOT EXISTS ix_hr_employees_position ON hr_employees (position_id);
CREATE TABLE IF NOT EXISTS hr_changes (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    kind          TEXT NOT NULL CHECK (kind IN ('BANK', 'DETAILS')),
    before        JSONB,
    after         JSONB NOT NULL,
    status        TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    note          TEXT
);
CREATE INDEX IF NOT EXISTS ix_hr_changes_emp ON hr_changes (employee_id);
CREATE TABLE IF NOT EXISTS hr_vacancies (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    position_id   INTEGER NOT NULL REFERENCES hr_positions (id),
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'FILLED', 'CANCELLED')),
    note          TEXT,
    opened_by     TEXT NOT NULL,
    opened_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_hr_vacancies_pos ON hr_vacancies (position_id);
CREATE TABLE IF NOT EXISTS hr_candidates (
    id            SERIAL PRIMARY KEY,
    vacancy_id    INTEGER NOT NULL REFERENCES hr_vacancies (id),
    full_name     TEXT NOT NULL,
    id_no         TEXT,
    phone         TEXT,
    email         TEXT,
    stage         TEXT NOT NULL DEFAULT 'APPLIED' CHECK (stage IN ('APPLIED', 'SHORTLISTED', 'INTERVIEWED', 'OFFERED', 'HIRED', 'REJECTED')),
    score         NUMERIC,
    note          TEXT,
    employee_id   INTEGER,
    updated_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_hr_candidates_vac ON hr_candidates (vacancy_id);
CREATE TABLE IF NOT EXISTS hr_exits (
    id            SERIAL PRIMARY KEY,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    exit_date     DATE NOT NULL,
    reason        TEXT NOT NULL,
    clearance     JSONB NOT NULL DEFAULT '{}',              -- {STORES: {by, at, note}, ICT: …, FINANCE: …}
    terminal_dues JSONB,
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLEARED')),
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_hr_exits_emp ON hr_exits (employee_id);
CREATE TABLE IF NOT EXISTS hr_records (                     -- appraisals, training, discipline, contracts: one history per person
    id            SERIAL PRIMARY KEY,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    kind          TEXT NOT NULL CHECK (kind IN ('APPRAISAL', 'TRAINING', 'DISCIPLINE', 'CONTRACT', 'NOTE')),
    title         TEXT NOT NULL,
    starts_on     DATE,
    ends_on       DATE,
    score         NUMERIC,
    detail        JSONB,
    status        TEXT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_hr_records_emp ON hr_records (employee_id, kind);
-- payroll
CREATE TABLE IF NOT EXISTS pay_elements (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('EARNING', 'BENEFIT', 'DEDUCTION')),
    taxable       BOOLEAN NOT NULL DEFAULT TRUE,
    pensionable   BOOLEAN NOT NULL DEFAULT FALSE,
    account_no    TEXT,                                      -- deductions: who it is owed to
    sort          INTEGER NOT NULL DEFAULT 100,
    builtin       BOOLEAN NOT NULL DEFAULT FALSE
);
INSERT INTO pay_elements (code, name, kind, taxable, pensionable, account_no, sort, builtin) VALUES
    ('BASIC', 'Basic salary', 'EARNING', TRUE, TRUE, NULL, 1, TRUE),
    ('HOUSE', 'House allowance', 'EARNING', TRUE, FALSE, NULL, 10, TRUE),
    ('COMMUTER', 'Commuter allowance', 'EARNING', TRUE, FALSE, NULL, 11, TRUE),
    ('ACTING', 'Acting allowance', 'EARNING', TRUE, FALSE, NULL, 12, TRUE),
    ('OVERTIME', 'Overtime', 'EARNING', TRUE, FALSE, NULL, 20, TRUE),
    ('ARREARS', 'Salary arrears', 'EARNING', TRUE, FALSE, NULL, 21, TRUE),
    ('TERMINAL', 'Terminal dues (leave days, notice)', 'EARNING', TRUE, FALSE, NULL, 22, TRUE),
    ('BIK', 'Benefits in kind (car, housing)', 'BENEFIT', TRUE, FALSE, NULL, 30, TRUE),
    ('UNPAID_LEAVE', 'Unpaid leave', 'DEDUCTION', FALSE, FALSE, NULL, 40, TRUE),
    ('SACCO', 'SACCO savings and loans', 'DEDUCTION', FALSE, FALSE, 'P-2280', 60, TRUE),
    ('UNION', 'Union dues', 'DEDUCTION', FALSE, FALSE, 'P-2280', 61, TRUE),
    ('HELB', 'HELB loan', 'DEDUCTION', FALSE, FALSE, 'P-2280', 62, TRUE),
    ('STAFF_LOAN', 'Staff advance / loan (receivables)', 'DEDUCTION', FALSE, FALSE, 'P-2240', 70, TRUE)
ON CONFLICT (code) DO NOTHING;
CREATE TABLE IF NOT EXISTS pay_recurring (                  -- standing elements: allowances and deductions month after month
    id            SERIAL PRIMARY KEY,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    code          TEXT NOT NULL REFERENCES pay_elements (code),
    amount        NUMERIC(16,2) NOT NULL,
    from_period   DATE NOT NULL,
    to_period     DATE,
    reference     TEXT,
    created_by    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pay_recurring_emp ON pay_recurring (employee_id);
CREATE INDEX IF NOT EXISTS ix_pay_recurring_code ON pay_recurring (code);
CREATE TABLE IF NOT EXISTS pay_inputs (                     -- one month only: overtime, arrears, terminal dues, unpaid leave
    id            SERIAL PRIMARY KEY,
    period        DATE NOT NULL,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    code          TEXT NOT NULL REFERENCES pay_elements (code),
    amount        NUMERIC(16,2) NOT NULL,
    note          TEXT,
    source        TEXT,                                      -- LEAVE:…, EXIT:…, typed
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_pay_inputs ON pay_inputs (period, employee_id);
CREATE INDEX IF NOT EXISTS ix_pay_inputs_code ON pay_inputs (code);
CREATE INDEX IF NOT EXISTS ix_pay_inputs_emp ON pay_inputs (employee_id);
CREATE TABLE IF NOT EXISTS pay_runs (
    id            SERIAL PRIMARY KEY,
    run_no        TEXT NOT NULL UNIQUE,
    period        DATE NOT NULL,
    status        TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'APPROVED', 'PAID', 'CANCELLED')),
    employees     INTEGER NOT NULL DEFAULT 0,
    gross         NUMERIC(16,2) NOT NULL DEFAULT 0,
    net           NUMERIC(16,2) NOT NULL DEFAULT 0,
    rates         JSONB,                                     -- the statutory rates used (as they were)
    flags         JSONB,
    posting_id    INTEGER,
    paid_posting  INTEGER,
    prepared_by   TEXT NOT NULL,
    prepared_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by   TEXT,
    approved_at   TIMESTAMPTZ,
    released_at   TIMESTAMPTZ                                -- payslips to phones
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_runs_period ON pay_runs (period) WHERE status IN ('DRAFT', 'APPROVED', 'PAID');
CREATE TABLE IF NOT EXISTS pay_slips (
    id            BIGSERIAL PRIMARY KEY,
    run_id        INTEGER NOT NULL REFERENCES pay_runs (id),
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    days          NUMERIC,                                   -- days paid of the month (pro-rata)
    lines         JSONB NOT NULL,                            -- [{code, name, kind, amount}]
    gross         NUMERIC(16,2) NOT NULL,
    pensionable   NUMERIC(16,2) NOT NULL,
    nssf          NUMERIC(16,2) NOT NULL,
    nssf_er       NUMERIC(16,2) NOT NULL,
    shif          NUMERIC(16,2) NOT NULL,
    ahl           NUMERIC(16,2) NOT NULL,
    ahl_er        NUMERIC(16,2) NOT NULL,
    taxable       NUMERIC(16,2) NOT NULL,
    tax           NUMERIC(16,2) NOT NULL,
    relief        NUMERIC(16,2) NOT NULL,
    paye          NUMERIC(16,2) NOT NULL,
    other_deductions NUMERIC(16,2) NOT NULL,
    net           NUMERIC(16,2) NOT NULL,
    flags         JSONB NOT NULL DEFAULT '[]',
    UNIQUE (run_id, employee_id)
);
CREATE INDEX IF NOT EXISTS ix_pay_slips_emp ON pay_slips (employee_id);
CREATE TABLE IF NOT EXISTS pay_bc_results (                 -- the parallel run: Business Central's payroll, element by element
    id            BIGSERIAL PRIMARY KEY,
    period        DATE NOT NULL,
    staff_no      TEXT NOT NULL,
    code          TEXT NOT NULL,
    amount        NUMERIC(16,2) NOT NULL,
    batch         TEXT NOT NULL,
    imported_by   TEXT NOT NULL,
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (period, staff_no, code)
);
-- leave
CREATE TABLE IF NOT EXISTS leave_types (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    days_per_year NUMERIC NOT NULL DEFAULT 0,
    accrues       BOOLEAN NOT NULL DEFAULT FALSE,            -- earned month by month (annual leave)
    calendar_days BOOLEAN NOT NULL DEFAULT FALSE,            -- counted in calendar days (maternity)
    paid          BOOLEAN NOT NULL DEFAULT TRUE,
    carry_cap     NUMERIC,                                   -- days carried into the next year at most
    gender        TEXT,
    needs_document BOOLEAN NOT NULL DEFAULT FALSE,
    note          TEXT,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
INSERT INTO leave_types (code, name, days_per_year, accrues, calendar_days, paid, carry_cap, gender, needs_document, note) VALUES
    ('ANNUAL', 'Annual leave', 21, TRUE, FALSE, TRUE, 10, NULL, FALSE, 'Employment Act s.28: at least 21 working days a year, earned 1.75 a month'),
    ('SICK', 'Sick leave', 30, FALSE, FALSE, TRUE, 0, NULL, TRUE, 'Employment Act s.30: 7 days full pay, 7 days half pay after 2 months; HR policy 30 days with a certificate'),
    ('MATERNITY', 'Maternity leave', 90, FALSE, TRUE, TRUE, 0, 'F', TRUE, 'Employment Act s.29: three months with full pay'),
    ('PATERNITY', 'Paternity leave', 14, FALSE, TRUE, TRUE, 0, 'M', FALSE, 'Employment Act s.29(8): two weeks with full pay'),
    ('COMPASSIONATE', 'Compassionate leave', 5, FALSE, FALSE, TRUE, 0, NULL, FALSE, 'HR policy'),
    ('STUDY', 'Study / exam leave', 10, FALSE, FALSE, TRUE, 0, NULL, TRUE, 'HR policy'),
    ('UNPAID', 'Unpaid leave', 30, FALSE, FALSE, FALSE, 0, NULL, FALSE, 'deducted through payroll')
ON CONFLICT (code) DO NOTHING;
CREATE TABLE IF NOT EXISTS hr_holidays (                    -- gazetted holidays not on fixed dates (Idd ul-Fitr, special days)
    day           DATE PRIMARY KEY,
    name          TEXT NOT NULL,
    created_by    TEXT
);
CREATE TABLE IF NOT EXISTS leave_requests (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    type          TEXT NOT NULL REFERENCES leave_types (code),
    starts_on     DATE NOT NULL,
    ends_on       DATE NOT NULL,
    days          NUMERIC NOT NULL,
    relief_id     INTEGER REFERENCES hr_employees (id),
    reason        TEXT,
    status        TEXT NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'CANCELLED')),
    requested_by  TEXT NOT NULL,
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by    TEXT,
    decided_at    TIMESTAMPTZ,
    note          TEXT,
    warning       TEXT
);
CREATE INDEX IF NOT EXISTS ix_leave_requests_emp ON leave_requests (employee_id, starts_on);
CREATE INDEX IF NOT EXISTS ix_leave_requests_relief ON leave_requests (relief_id);
CREATE INDEX IF NOT EXISTS ix_leave_requests_type ON leave_requests (type);
CREATE TABLE IF NOT EXISTS leave_ledger (                    -- every accrual, carry-forward, lapse, adjustment and leave taken
    id            BIGSERIAL PRIMARY KEY,
    employee_id   INTEGER NOT NULL REFERENCES hr_employees (id),
    type          TEXT NOT NULL REFERENCES leave_types (code),
    on_date       DATE NOT NULL,
    days          NUMERIC(8,2) NOT NULL,                     -- + earned, - taken
    kind          TEXT NOT NULL CHECK (kind IN ('ACCRUAL', 'TAKEN', 'CARRY', 'LAPSE', 'ADJUST', 'OPENING')),
    ref           TEXT,
    by_user       TEXT NOT NULL,
    at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_leave_accrual ON leave_ledger (employee_id, type, on_date) WHERE kind = 'ACCRUAL';
CREATE INDEX IF NOT EXISTS ix_leave_ledger_type ON leave_ledger (type);
INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin) VALUES
    ('P-6110', 'Salaries and wages (provisional)', 'POSTING', 'EXPENSE', TRUE, 9060, TRUE, 'ERP'),
    ('P-6120', 'Employer pension and NSSF (provisional)', 'POSTING', 'EXPENSE', TRUE, 9061, TRUE, 'ERP'),
    ('P-6130', 'Employer housing levy and NITA (provisional)', 'POSTING', 'EXPENSE', TRUE, 9062, TRUE, 'ERP'),
    ('P-2280', 'Third-party payroll deductions payable: SACCO, union, HELB (provisional)', 'POSTING', 'LIABILITY', TRUE, 9063, TRUE, 'ERP')
ON CONFLICT (account_no) DO NOTHING;
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('HR_FILE','Staff file: offer, contract, ID, certificates, appraisal','HR',7,'RECORD_CLOSED',TRUE,TRUE,NULL,TRUE,'v4.31'),
 ('PAYSLIP','Payslip','HR',7,'FY_END',TRUE,TRUE,NULL,TRUE,'v4.31'),
 ('PAYROLL','Payroll register, bank file and statutory files','HR',7,'FY_END',TRUE,FALSE,NULL,TRUE,'v4.31')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.31: operations (roadmap module 13)
-- Production every morning, the sewer and treatment works, exhauster service like ordering a ride, every pipe, valve and pump with a history.
CREATE SEQUENCE IF NOT EXISTS ops_seq;
CREATE TABLE IF NOT EXISTS ops_settings (key TEXT PRIMARY KEY, value JSONB, updated_by TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS ops_works (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('TREATMENT', 'BOREHOLE', 'SPRING', 'BOOSTER', 'STP')),
    scheme        TEXT,
    zone          TEXT,                                      -- the zone (DMA) it feeds
    latitude      NUMERIC,
    longitude     NUMERIC,
    design_m3_day NUMERIC,
    target_m3_day NUMERIC,
    operator      TEXT,                                      -- who logs it
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS ops_daily_logs (
    id            BIGSERIAL PRIMARY KEY,
    works         TEXT NOT NULL REFERENCES ops_works (code),
    log_date      DATE NOT NULL,
    meter_start   NUMERIC,
    meter_end     NUMERIC,
    volume_m3     NUMERIC NOT NULL,                          -- produced (or received, at an STP)
    pump_hours    NUMERIC,
    pumps         JSONB,                                     -- [{asset, hours}]
    kwh           NUMERIC,
    supply_hours  NUMERIC,
    chemicals     JSONB,                                     -- [{code, name, qty, unit, cost}]
    chemical_cost NUMERIC(16,2),
    note          TEXT,
    source        TEXT NOT NULL DEFAULT 'MANUAL',            -- MANUAL, APP, SCADA
    logged_by     TEXT NOT NULL,
    logged_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (works, log_date)
);
CREATE TABLE IF NOT EXISTS ops_params (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    unit          TEXT,
    min_value     NUMERIC,
    max_value     NUMERIC,
    kind          TEXT NOT NULL CHECK (kind IN ('WATER', 'EFFLUENT')),
    standard      TEXT,
    critical      BOOLEAN NOT NULL DEFAULT FALSE             -- a failure opens an incident ticket
);
INSERT INTO ops_params (code, name, unit, min_value, max_value, kind, standard, critical) VALUES
    ('RCL', 'Residual chlorine', 'mg/L', 0.2, 0.5, 'WATER', 'KS EAS 12 / WASREB', FALSE),
    ('TURB', 'Turbidity', 'NTU', NULL, 5, 'WATER', 'KS EAS 12', FALSE),
    ('PH', 'pH', NULL, 6.5, 8.5, 'WATER', 'KS EAS 12', FALSE),
    ('ECOLI', 'E. coli', 'CFU/100 mL', NULL, 0, 'WATER', 'KS EAS 12', TRUE),
    ('BOD', 'BOD5', 'mg/L', NULL, 30, 'EFFLUENT', 'EMCA (Water Quality) Regulations, 3rd Schedule', FALSE),
    ('COD', 'COD', 'mg/L', NULL, 50, 'EFFLUENT', 'EMCA (Water Quality) Regulations, 3rd Schedule', FALSE),
    ('TSS', 'Total suspended solids', 'mg/L', NULL, 30, 'EFFLUENT', 'EMCA (Water Quality) Regulations, 3rd Schedule', FALSE),
    ('FCOLI', 'Faecal coliforms', 'CFU/100 mL', NULL, 1000, 'EFFLUENT', 'EMCA (Water Quality) Regulations, 3rd Schedule', FALSE),
    ('EPH', 'pH (effluent)', NULL, 6.5, 8.5, 'EFFLUENT', 'EMCA (Water Quality) Regulations, 3rd Schedule', FALSE)
ON CONFLICT (code) DO NOTHING;
CREATE TABLE IF NOT EXISTS ops_tests (
    id            BIGSERIAL PRIMARY KEY,
    works         TEXT NOT NULL REFERENCES ops_works (code),
    point         TEXT,                                      -- outlet, reservoir, a tap in the zone, final effluent
    sampled_at    TIMESTAMPTZ NOT NULL,
    param         TEXT NOT NULL REFERENCES ops_params (code),
    value         NUMERIC NOT NULL,
    passed        BOOLEAN NOT NULL,
    ticket_ref    TEXT,
    tested_by     TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_ops_tests_works ON ops_tests (works, sampled_at);
CREATE INDEX IF NOT EXISTS ix_ops_tests_param ON ops_tests (param);
CREATE TABLE IF NOT EXISTS ops_compliance (                -- a failed effluent (or water) test: visible until closed with the corrective action
    id            SERIAL PRIMARY KEY,
    test_id       BIGINT NOT NULL REFERENCES ops_tests (id),
    works         TEXT NOT NULL,
    param         TEXT NOT NULL,
    value         NUMERIC NOT NULL,
    limit_text    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    action        TEXT,
    closed_by     TEXT,
    closed_at     TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_ops_compliance_test ON ops_compliance (test_id);
CREATE TABLE IF NOT EXISTS ops_dma_inputs (                  -- per zone and month: unbilled authorised use, and the zone's inflow if metered at the inlet
    zone          TEXT NOT NULL,
    month         DATE NOT NULL,
    inflow_m3     NUMERIC,                                   -- empty: the works feeding the zone
    unbilled_m3   NUMERIC NOT NULL DEFAULT 0,                -- flushing, fire fighting, own use, kiosks not billed
    updated_by    TEXT,
    PRIMARY KEY (zone, month)
);
CREATE TABLE IF NOT EXISTS ops_sludge (
    id            SERIAL PRIMARY KEY,
    works         TEXT NOT NULL REFERENCES ops_works (code),
    on_date       DATE NOT NULL,
    volume_m3     NUMERIC NOT NULL,
    destination   TEXT NOT NULL,
    ref           TEXT,
    created_by    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ops_sludge_works ON ops_sludge (works);
-- the network: every pipe, valve, pump, hydrant, manhole … one record, one map object
CREATE TABLE IF NOT EXISTS ops_assets (
    id            SERIAL PRIMARY KEY,
    code          TEXT NOT NULL UNIQUE,
    kind          TEXT NOT NULL CHECK (kind IN ('PIPE', 'VALVE', 'PUMP', 'HYDRANT', 'RESERVOIR', 'BULK_METER', 'MANHOLE', 'SEWER_LINE', 'PUMP_STATION', 'POND', 'OTHER')),
    name          TEXT NOT NULL,
    works         TEXT,                                      -- the works it belongs to (pumps)
    zone          TEXT,
    scheme        TEXT,
    material      TEXT,
    size_mm       NUMERIC,
    length_m      NUMERIC,
    install_year  INTEGER,
    criticality   INTEGER CHECK (criticality BETWEEN 1 AND 5),
    condition     INTEGER CHECK (condition BETWEEN 1 AND 5),
    replacement_cost NUMERIC(16,2),
    latitude      NUMERIC,
    longitude     NUMERIC,
    geometry      JSONB,                                     -- a line: [[lat, lon], …]
    gis_layer     TEXT,
    gis_feature   TEXT,
    asset_no      TEXT,                                      -- the fixed asset, where it is capitalised
    run_hours     NUMERIC NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'IN_SERVICE' CHECK (status IN ('IN_SERVICE', 'OUT_OF_SERVICE', 'ABANDONED')),
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_ops_assets_kind ON ops_assets (kind, zone);
CREATE TABLE IF NOT EXISTS ops_pm_plans (
    id            SERIAL PRIMARY KEY,
    asset_id      INTEGER NOT NULL REFERENCES ops_assets (id),
    name          TEXT NOT NULL,
    every_hours   NUMERIC,
    every_days    INTEGER,
    last_hours    NUMERIC NOT NULL DEFAULT 0,
    last_date     DATE,
    tasks         TEXT,
    active        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS ix_ops_pm_asset ON ops_pm_plans (asset_id);
CREATE TABLE IF NOT EXISTS ops_work_orders (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    asset_id      INTEGER REFERENCES ops_assets (id),
    kind          TEXT NOT NULL CHECK (kind IN ('CORRECTIVE', 'PREVENTIVE', 'CAPITAL', 'BURST', 'BLOCKAGE', 'OVERFLOW')),
    source        TEXT NOT NULL DEFAULT 'MANUAL' CHECK (source IN ('MANUAL', 'CRM', 'PM', 'SCADA', 'APP')),
    ticket_ref    TEXT,
    pm_plan_id    INTEGER REFERENCES ops_pm_plans (id),
    title         TEXT NOT NULL,
    description   TEXT,
    priority      TEXT NOT NULL DEFAULT 'P3',
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'ASSIGNED', 'IN_PROGRESS', 'DONE', 'CLOSED', 'CANCELLED')),
    assigned_to   TEXT,
    contractor    TEXT,
    contractor_cost NUMERIC(16,2),
    project       TEXT,                                      -- capital work: spares to the project's work in progress
    latitude      NUMERIC,
    longitude     NUMERIC,
    failure       BOOLEAN NOT NULL DEFAULT FALSE,            -- counts in the mean time between failures
    labour        JSONB NOT NULL DEFAULT '[]',               -- [{who, hours}]
    issues        JSONB NOT NULL DEFAULT '[]',               -- stores issues to the job: [{doc_no, value, kind}]
    cost          NUMERIC(16,2) NOT NULL DEFAULT 0,          -- spares + labour + contractor, when closed
    photos        JSONB NOT NULL DEFAULT '[]',               -- [{stage BEFORE / AFTER, doc_no}]
    findings      TEXT,
    opened_by     TEXT NOT NULL,
    opened_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    due_at        TIMESTAMPTZ,
    started_at    TIMESTAMPTZ,
    done_at       TIMESTAMPTZ,
    closed_by     TEXT,
    closed_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_ops_wo_asset ON ops_work_orders (asset_id);
CREATE INDEX IF NOT EXISTS ix_ops_wo_status ON ops_work_orders (status);
CREATE INDEX IF NOT EXISTS ix_ops_wo_plan ON ops_work_orders (pm_plan_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ops_wo_ticket ON ops_work_orders (ticket_ref) WHERE ticket_ref IS NOT NULL;
-- onsite sanitation: septic tanks and pits, exhauster requests and trips
CREATE TABLE IF NOT EXISTS ops_septic (
    id            SERIAL PRIMARY KEY,
    kind          TEXT NOT NULL DEFAULT 'SEPTIC' CHECK (kind IN ('SEPTIC', 'PIT', 'HOLDING')),
    owner         TEXT NOT NULL,
    phone         TEXT,
    acc_no        TEXT,
    latitude      NUMERIC,
    longitude     NUMERIC,
    landmark      TEXT,
    volume_m3     NUMERIC,
    informal      BOOLEAN NOT NULL DEFAULT FALSE,            -- informal settlement: the lower gazetted charge
    last_emptied  DATE,
    reminded_at   DATE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ops_exhauster_jobs (
    id            SERIAL PRIMARY KEY,
    no            TEXT NOT NULL UNIQUE,
    channel       TEXT NOT NULL DEFAULT 'OFFICE' CHECK (channel IN ('OFFICE', 'WEB', 'USSD', 'WHATSAPP', 'APP')),
    septic_id     INTEGER REFERENCES ops_septic (id),
    name          TEXT NOT NULL,
    phone         TEXT NOT NULL,
    acc_no        TEXT,
    latitude      NUMERIC,
    longitude     NUMERIC,
    landmark      TEXT,
    access_notes  TEXT,
    tank_m3       NUMERIC NOT NULL,
    distance_km   NUMERIC,
    trips         INTEGER NOT NULL,
    quote         NUMERIC(16,2) NOT NULL,
    quote_basis   TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'QUOTED' CHECK (status IN ('QUOTED', 'PAID', 'SCHEDULED', 'ON_SITE', 'DISCHARGED', 'CLOSED', 'CANCELLED')),
    payment_ref   TEXT,
    invoice_no    TEXT,
    vehicle_id    INTEGER,
    driver        TEXT,
    scheduled_at  TIMESTAMPTZ,
    pickup_at     TIMESTAMPTZ,
    pickup_lat    NUMERIC, pickup_lon NUMERIC,
    pickup_photo  TEXT,
    discharge_at  TIMESTAMPTZ,
    discharge_works TEXT,
    discharge_m3  NUMERIC,
    discharge_photo TEXT,
    discharge_lat NUMERIC, discharge_lon NUMERIC,
    rating        INTEGER,
    comment       TEXT,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_ops_exh_status ON ops_exhauster_jobs (status, scheduled_at);
CREATE INDEX IF NOT EXISTS ix_ops_exh_septic ON ops_exhauster_jobs (septic_id);
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('OPS_PHOTO','Field photo: job card before / after, exhauster pickup and discharge','TECHNICAL',3,'CREATED',FALSE,FALSE,NULL,TRUE,'v4.31'),
 ('OPS_LAB','Laboratory result sheet (water / effluent)','TECHNICAL',7,'FY_END',FALSE,FALSE,NULL,TRUE,'v4.31')
ON CONFLICT (code) DO NOTHING;

-- ============================================================================================ v4.32: reporting, phase gates, backups
CREATE TABLE IF NOT EXISTS rpt_settings (key TEXT PRIMARY KEY, value JSONB, updated_by TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rpt_reports (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    description   TEXT,
    spec          JSONB NOT NULL,                            -- dataset, fields, group_by, measures, filters, sort, chart
    owner         TEXT NOT NULL,
    shared        BOOLEAN NOT NULL DEFAULT FALSE,           -- everyone with the dataset's right sees it
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rpt_schedules (
    id            SERIAL PRIMARY KEY,
    report_id     INTEGER NOT NULL REFERENCES rpt_reports (id),
    frequency     TEXT NOT NULL CHECK (frequency IN ('DAILY', 'WEEKLY', 'MONTHLY')),
    hour          INTEGER NOT NULL DEFAULT 7,
    weekday       INTEGER NOT NULL DEFAULT 0,
    monthday      INTEGER NOT NULL DEFAULT 1,
    format        TEXT NOT NULL DEFAULT 'PDF' CHECK (format IN ('PDF', 'XLSX')),
    recipients    TEXT[] NOT NULL,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    next_run      TIMESTAMPTZ NOT NULL,
    last_run      TIMESTAMPTZ,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_rpt_schedules_report ON rpt_schedules (report_id);
CREATE TABLE IF NOT EXISTS rpt_deliveries (
    id            BIGSERIAL PRIMARY KEY,
    schedule_id   INTEGER NOT NULL REFERENCES rpt_schedules (id),
    username      TEXT NOT NULL,
    status        TEXT NOT NULL,                             -- SENT, KEPT (no email), SKIPPED (no right / no user)
    note          TEXT,
    doc_id        BIGINT,
    at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_rpt_deliveries_schedule ON rpt_deliveries (schedule_id);
CREATE TABLE IF NOT EXISTS gate_bc_tb (                      -- Business Central's trial balance, month end, accounts mapped to the ERP's
    month         DATE NOT NULL,
    account_no    TEXT NOT NULL,
    balance       NUMERIC(18,2) NOT NULL,                    -- debit positive
    imported_by   TEXT NOT NULL,
    imported_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (month, account_no)
);
CREATE TABLE IF NOT EXISTS gate_signoffs (
    id            SERIAL PRIMARY KEY,
    phase         INTEGER NOT NULL CHECK (phase BETWEEN 0 AND 4),
    signed_by     TEXT NOT NULL,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    note          TEXT,
    evidence      JSONB,
    withdrawn     BOOLEAN NOT NULL DEFAULT FALSE,
    withdrawn_by  TEXT,
    withdrawn_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_gate_signoffs_phase ON gate_signoffs (phase);
CREATE TABLE IF NOT EXISTS bk_settings (key TEXT PRIMARY KEY, value JSONB, updated_by TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS bk_backups (
    id            SERIAL PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('MANUAL', 'SCHEDULED')),
    status        TEXT NOT NULL CHECK (status IN ('RUNNING', 'OK', 'FAILED', 'PRUNED')),
    started_by    TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    db_file       TEXT,
    files_file    TEXT,
    size_bytes    BIGINT,
    sha256        TEXT,
    tables        INTEGER,
    counts        JSONB,
    encrypted     BOOLEAN NOT NULL DEFAULT FALSE,
    copied_to     TEXT,
    manifest      JSONB,
    error         TEXT,
    verified_at   TIMESTAMPTZ,
    verified_ok   BOOLEAN,
    restore_tested_at TIMESTAMPTZ,
    restore_ok    BOOLEAN,
    restore_note  JSONB,
    pruned_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_bk_backups_started ON bk_backups (started_at);
CREATE TABLE IF NOT EXISTS bk_events (
    id            BIGSERIAL PRIMARY KEY,
    backup_id     INTEGER REFERENCES bk_backups (id),
    kind          TEXT NOT NULL,                             -- DOWNLOAD, TEST_RESTORE
    by_user       TEXT NOT NULL,
    note          TEXT,
    at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_bk_events_backup ON bk_events (backup_id);
INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, note, builtin, updated_by) VALUES
 ('REPORT','Report sent on a schedule (PDF / Excel)','ADMIN',2,'CREATED',TRUE,FALSE,NULL,TRUE,'v4.32')
ON CONFLICT (code) DO NOTHING;
