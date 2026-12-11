"""CRM module (v4.0): complaints, enquiries and service tickets.

It lives in the same database as Billing but in its own schema (crm), and uses Billing only through
app.cis.port (reads from the billing_api views, commands through Billing's own functions) and the
integration.events bus. See docs/ARCHITECTURE.md.
"""
