-- Optional (v4.0): database roles that enforce the Billing / CRM boundary inside PostgreSQL as well as in code.
-- The application runs as one role by default. Use this script if you later split CRM into its own process
-- (or for read-only reporting users). Run as the database owner:
--   docker compose exec -T db psql -U billing billing < docs/db_roles.sql
-- Then give the passwords with:  ALTER ROLE crm_app PASSWORD '…';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'crm_app') THEN CREATE ROLE crm_app LOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'reports_ro') THEN CREATE ROLE reports_ro LOGIN; END IF;
END $$;

-- CRM: its own schema, the outbox, and Billing's published views (read-only). Nothing in public (Billing's tables).
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM crm_app;
GRANT USAGE ON SCHEMA crm, integration, billing_api TO crm_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA crm TO crm_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA crm, integration TO crm_app;
GRANT SELECT, INSERT ON integration.events TO crm_app;
GRANT SELECT, INSERT, UPDATE ON integration.offsets TO crm_app;
GRANT SELECT ON ALL TABLES IN SCHEMA billing_api TO crm_app;
-- shared platform tables the CRM reads: users / profiles (rights), documents store, portal links, settings
GRANT SELECT ON sys_users, sys_profiles, portal_accounts, portal_users TO crm_app;
GRANT SELECT, INSERT ON cis_documents TO crm_app;
GRANT SELECT, INSERT, UPDATE ON cis_settings, cis_audit TO crm_app;
GRANT INSERT ON cis_sms_outbox TO crm_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA crm GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO crm_app;

-- Reporting / BI: read-only on the published views and the CRM schema.
GRANT USAGE ON SCHEMA crm, billing_api TO reports_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, billing_api TO reports_ro;
