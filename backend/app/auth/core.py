"""Users, profiles (roles), rights, sessions and the audit trail.

Every /api request is checked here: the session cookie identifies the user, the request is mapped to a module and
an action (view, add, edit, delete, approve) and refused unless the user's profile grants it. Every change, export,
download, account look-up, sign-in and refusal is written to the audit trail.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from .. import db

ACTIONS = ["view", "add", "edit", "delete", "approve"]

# module key -> (label, group)
MODULES = {
    "dashboard": ("Dashboard & common look-ups", "General"),
    "data": ("Upload data & monthly data", "Data"),
    "analysis": ("Billing analysis, pre-billing checks, account history, bills & statements", "Billing"),
    "reports": ("Reports (billing, sales, collections, ageing)", "Reports"),
    "budget": ("Budget & performance", "Budget"),
    "gl": ("General ledger & PSASB statements", "Budget"),
    "waris": ("WARIS / WASREB", "Regulatory"),
    "config": ("Tariffs, sewer methods & system settings", "Settings"),
    "cis_accounts": ("Customer accounts", "Customers"),
    "cis_readings": ("Meter readings & exceptions", "Billing"),
    "cis_billing": ("Billing run & billing rules", "Billing"),
    "cis_invoices": ("Invoices & cancellations", "Billing"),
    "meters": ("Meter stock, replacement & installation", "Field operations"),
    "map": ("Meter location map", "Field operations"),
    "customers": ("Connections, requests, leads & closures", "Customers"),
    "payments": ("Receipts, payment exceptions, transfers & reversals", "Payments"),
    "refunds": ("Refunds", "Payments"),
    "disconnections": ("Disconnections & reconnections", "Collection"),
    "debt": ("Debt follow-up, promises & payment plans", "Collection"),
    "collections_l2": ("Collections, manager level: arrangements up to KES 500,000, protected-customer orders, provision sign-off, overrides", "Collection"),
    "revenue_l2": ("Revenue integrity, finance manager level: re-allocations, reversals and refunds up to KES 500,000; guarantee credits", "Payments"),
    "revenue_l3": ("Revenue integrity, managing director level: re-allocations, reversals and refunds above KES 500,000", "Payments"),
    "integrity": ("Integrity cases & internal audit: red flags, blocked cases, conflict-of-interest register, receipt chain (approve = release / decide)", "Payments"),
    "route_books": ("Route books: assign meter readers to routes each month (rotation enforced)", "Billing"),
    "otp_desk": ("Verification-code desk: read a customer's one-time sign-up / tracking code from the SMS outbox, by phone number (every look-up is logged)", "Customer care"),
    "bank_recon": ("Bank & M-Pesa reconciliation: upload statements (add), sign off (approve), post missing receipts (edit)", "Payments"),
    "mobile_app": ("Employee mobile app: sign in on a phone (what it shows follows the other rights)", "Field operations"),
    "collections_l3": ("Collections, executive level: arrangements above KES 500,000 (managing director)", "Collection"),
    "field": ("Field app (phone)", "Field operations"),
    "recurring": ("Recurring bills on accounts (switch on / off, add)", "Billing"),
    "adjustments": ("Account adjustments: credit and debit notes", "Billing"),
    "messaging": ("Send bills, statements and messages to customers (SMS, WhatsApp, email, app)", "Customers"),
    "marketing": ("Marketing: campaigns, leads, conversion & CRM link", "Customers"),
    "nc_water_1": ("New connections: water approval, level 1", "Customers"),
    "nc_water_2": ("New connections: water approval, level 2 (final)", "Customers"),
    "nc_sewer_1": ("New connections: sewer approval, level 1", "Customers"),
    "nc_sewer_2": ("New connections: sewer approval, level 2 (final)", "Customers"),
    "sewer_works": ("Sewer connection works: assign crews, record installation", "Field operations"),
    "reading_l1": ("Reading approvals, level 1 (zone billing supervisor: risk score 20–49, impact up to KES 10,000)", "Billing"),
    "reading_l2": ("Reading approvals, level 2 (billing / revenue manager: score 50–79, impact up to KES 100,000)", "Billing"),
    "reading_l3": ("Reading approvals, level 3 (commercial manager: score 80–99, larger impact, large customers)", "Billing"),
    "crm_tickets": ("CRM: raise, work and resolve tickets (complaints, enquiries, service requests)", "CRM"),
    "crm_supervise": ("CRM: supervise — assign anyone, cancel, extend times (approve), outages, escalations", "CRM"),
    "crm_reports": ("CRM: dashboards, SLA compliance and the WASREB complaints return (approve = managing director alerts)", "CRM"),
    "crm_settings": ("CRM: settings — categories, SLA policies, routing, escalation, templates (approve = CRM manager alerts)", "CRM"),
    "crm_restricted": ("CRM: see restricted tickets (staff conduct)", "CRM"),
    "documents": ("Document library & records: search the library, scan and file, document types and retention, legal holds and disposal (approve = holds, disposal, integrity)", "Administration"),
    "integrations": ("Integration hub: connectors and their modes, secrets vault, queues, callbacks, alerts (approve = secrets, replay)", "Administration"),
    "tax": ("KRA eTIMS and tax: item map, signing queue, iTax reconciliation, PIN / TCC checks, certification (approve = the item map)", "Budget"),
    "cash": ("Cash & bank: bank, M-Pesa and petty cash accounts, statements, matching, reconciliations, transfers, petty cash, imprests, cash-flow forecast (approve = sign-offs, transfers, vouchers, imprests)", "Budget"),
    "imprest": ("My imprests: ask for a cash advance and surrender it with receipts", "Budget"),
    "payables": ("Payables: suppliers, orders and goods received, supplier invoices (three-way match, eTIMS), withholding tax, payment vouchers and runs (approve = payment details, orders, invoices, vouchers, runs)", "Budget"),
    "receivables": ("Receivables (not water): debtors, sundry invoices and credit notes, receipts, staff advances and loans, ageing, interest (approve = invoices, advances, reversing receipts)", "Budget"),
    "fixed_assets": ("Fixed assets: register, classes and policies, capitalisation from orders and projects, depreciation runs, transfers, maintenance, GIS links, QR labels and verification counts (approve = depreciation runs, revaluations, impairments, disposals)", "Budget"),
    "procurement": ("Procurement: the annual plan, methods and thresholds, supplier prequalification, tenders and RFQs from requisition to LPO/LSO, contracts, AGPO, e-GP and PPRA exports (approve = the plan, awards, variations, prequalification, appointing committees)", "Budget"),
    "inventory": ("Inventory: stores and items, receiving against orders with inspection committees, issues to jobs, projects and assets at cost, returns, transfers, stock takes, reorder, meters by serial, the valuation method (approve = stock-take variances, a change of method)", "Budget"),
    "fleet": ("Fleet: vehicles and plant, drivers and licences, work tickets, GPS trips, fuel and its checks, services, documents, accidents and repairs, cost per km and its allocation (approve = work tickets, the monthly allocation)", "Field operations"),
    "hr": ("HR: establishment and positions, recruitment, staff records, contracts, appraisals, training, discipline, changes of details, exits and clearance, leave (approve = leave, changes of details)", "People"),
    "payroll": ("Payroll: elements, standing and one-month items, statutory rates (dated, approved), monthly runs, payslips, bank, P10, SHA, NSSF and P9 files, parallel run with Business Central (approve = payroll, rates)", "People"),
    "operations": ("Operations: works and daily plant logs, water and effluent quality, DMAs and the water balance, sewer and treatment, exhausters and the septic register, network assets, PM plans and work orders (approve = closing jobs)", "Field operations"),
    "report_builder": ("Report builder: build, save, export and schedule reports on the datasets the user's other rights open", "Reports"),
    "board_pack": ("Board pack (finance, commercial, operations, people, WASREB indicators, phase gates) as PDF", "Reports"),
    "phase_gates": ("Phase gates: the live exit tests for go-live; named owners sign off (set owners: edit)", "Admin"),
    "backups": ("Backups: see them, back up now, verify and test-restore (settings: edit)", "Admin"),
    "backup_download": ("Download backup files (they hold every customer's data: give to very few)", "Admin"),
    "requisitions": ("Purchase requisitions: raise them with the budget left in view (approve = approve requisitions, cancel approved ones)", "Budget"),
    "audit": ("Audit trail", "Administration"),
    "admin": ("Users, profiles & rights", "Administration"),
}

ALL = {m: list(ACTIONS) for m in MODULES}
NEW_MODULES = {"recurring", "messaging",      # v3.11
               "marketing", "nc_water_1", "nc_water_2", "nc_sewer_1", "nc_sewer_2", "sewer_works",   # v3.13
               "adjustments",                                                                             # v3.16
               "crm_tickets", "crm_supervise", "crm_reports", "crm_settings", "crm_restricted",             # v4.0
               "reading_l1", "reading_l2", "reading_l3",                                                       # v4.1
               "collections_l2", "collections_l3",                                                             # v4.2
               "revenue_l2", "revenue_l3", "integrity",                                                        # v4.3
               "route_books", "mobile_app",                                                                    # v4.4
               "bank_recon",                                                                                   # v4.5
               "otp_desk",                                                                                     # v4.8
               "documents",                                                                                    # v4.20
               "integrations", "tax",                                                                          # v4.21
               "cash", "imprest",                                                                              # v4.22
               "requisitions", "budget",                                                                       # v4.23
               "payables",                                                                                     # v4.24
               "receivables",                                                                                  # v4.25
               "fixed_assets",                                                                                 # v4.26
               "procurement",                                                                                  # v4.28
               "inventory",                                                                                    # v4.29
               "fleet",                                                                                        # v4.30
               "hr", "payroll", "operations",
               "report_builder", "board_pack", "phase_gates", "backups", "backup_download"}                                                                                        # v4.30
# the approval queue is open to every signed-in user: what each person sees and can decide follows the
# water / sewer level 1 / 2 rights above (checked in connections.decide)
SELF_CHECKED = {"nc_approval", "my_approvals", "dms_record"}   # v4.20 dms_record: a document opens for whoever may see its record


def _r(**kw):
    """rights helper: module=actions string e.g. cis_readings='vae'"""
    code = {"v": "view", "a": "add", "e": "edit", "d": "delete", "p": "approve"}
    return {m: [code[c] for c in s] for m, s in kw.items()}


# "see everything" profiles do not get the live customer sign-in codes (otp_desk: reading one lets you reset a customer's
# portal password) or staff-conduct tickets; those are given deliberately to the people who need them
SENSITIVE_VIEW = ("admin", "otp_desk", "crm_restricted", "backup_download")
VIEW_ALL = {m: ["view"] for m in MODULES if m not in SENSITIVE_VIEW}

BUILTIN_PROFILES = {
    "Administrator": ("Everything, including users, profiles and rights", ALL),
    "Management (view only)": ("Sees every module and report; changes nothing", {**VIEW_ALL, "audit": []}),
    "Auditor": ("Sees everything including the audit trail; reviews integrity cases", {**VIEW_ALL, "integrity": ["view", "add", "edit", "approve"]}),
    "Records officer": ("Document library: scans and files, document types and retention, proposes disposal lists, places legal holds", _r(
        documents="vaedp", dashboard="v", cis_accounts="v", customers="v", adjustments="v", payments="v", gl="v", crm_tickets="v")),
    "Finance manager": ("Approves re-allocations, reversals and refunds up to KES 500,000, releases refunds, guarantee credits, reconciliation", _r(mobile_app="v", bank_recon="vaep", 
        dashboard="v", reports="v", analysis="v", cis_accounts="v", cis_invoices="v", payments="vep", refunds="vep", revenue_l2="vp", adjustments="vp", debt="v",
        integrity="v", collections_l2="vp", cash="vp", imprest="va", budget="vp", requisitions="vp", payables="vp", receivables="vp", fixed_assets="vp", tax="vp", procurement="vp", inventory="vp", fleet="vp", payroll="vp", operations="v", report_builder="va", board_pack="v", phase_gates="v", waris="v")),
    "Billing officer": ("Readings, billing drafts, invoices, accounts", _r(
        crm_tickets="vae", adjustments="vae", recurring="v", messaging="va", dashboard="v", data="vae", analysis="vae", reports="v", cis_accounts="vae", cis_readings="vae", cis_billing="va",
        cis_invoices="va", map="v", customers="v", payments="v", field="v", disconnections="v", debt="v", meters="v")),
    "Billing supervisor": ("Approves bills, invoice cancellations and account changes", _r(mobile_app="v", route_books="vaep", 
        reading_l1="vp", reading_l2="vp", crm_tickets="vae", crm_reports="v", adjustments="vaep", nc_water_1="vp", nc_sewer_1="vp", recurring="vaep", messaging="va", dashboard="v", data="vaed", analysis="vaep", reports="v", config="v", cis_accounts="vaep", cis_readings="vaep",
        cis_billing="vaep", cis_invoices="vaep", map="v", customers="vp", payments="v", refunds="vp", field="v",
        disconnections="vp", debt="vp", meters="vp")),
    "Meter reader": ("Phone app: routes, readings, account look-up and map", _r(mobile_app="v", 
        dashboard="v", field="vae", cis_readings="va", map="v", cis_accounts="v")),
    "Technician / installer": ("Meter servicing, replacement and installation jobs", _r(mobile_app="v", 
        crm_tickets="vae", sewer_works="ve", dashboard="v", field="vae", meters="vae", map="v", cis_accounts="v", cis_readings="v")),
    "Disconnection officer": ("Disconnection and reconnection orders in the field", _r(mobile_app="v", 
        crm_tickets="vae", dashboard="v", field="vae", disconnections="vae", map="v", cis_accounts="v", debt="v")),
    "Credit controller": ("Debt collection, payment plans, disconnection lists", _r(mobile_app="v", 
        crm_tickets="vae", messaging="va", recurring="v", dashboard="v", reports="v", analysis="v", cis_accounts="v", cis_invoices="v", payments="v", debt="vaep",
        disconnections="vaep", map="v", field="va")),
    "Plumber / surveyor": ("New connection surveys and meter installations in the phone app", _r(mobile_app="v", 
        crm_tickets="vae", sewer_works="ve", dashboard="v", field="vae", customers="ve", meters="ve", map="v", cis_accounts="v", cis_readings="v")),
    "Cashier": ("Receipting payments", _r(crm_tickets="va", messaging="va", dashboard="v", cis_accounts="v", cis_invoices="v", payments="va", customers="v")),
    "Customer service": ("Leads, applications, terminations, refunds requests, account look-up", _r(otp_desk="v", 
        crm_tickets="vae", adjustments="vae", marketing="vae", messaging="va", recurring="v", dashboard="v", analysis="v", cis_accounts="vae", cis_invoices="va", customers="vae", payments="v", refunds="va",
        map="v", debt="va", disconnections="v")),
    "Commercial manager": ("Approves connections, terminations, refunds, meter requisitions", _r(mobile_app="v", route_books="vaep", 
        reading_l1="vp", reading_l2="vp", reading_l3="vp", crm_tickets="vae", crm_supervise="vaep", crm_reports="v", adjustments="vaep", marketing="vaedp", nc_water_1="vp", nc_water_2="vp", nc_sewer_1="vp", nc_sewer_2="vp", sewer_works="vaep", recurring="vaep", messaging="va", audit="v", dashboard="v", reports="v", analysis="v", cis_accounts="vaep", cis_invoices="vp", customers="vaep", payments="v",
        refunds="vaep", meters="vaep", map="v", disconnections="vaep", debt="vaep", cis_billing="v", cis_readings="v", collections_l2="vp")),
    "Marketing officer": ("Campaigns, leads, follow-ups and conversion to applications", _r(
        marketing="vaed", dashboard="v", customers="va", cis_accounts="v", map="v", messaging="va", reports="v")),
    "Sewer engineer": ("Approves sewer connections and runs the sewer connection works", _r(mobile_app="v", 
        crm_tickets="vae", nc_sewer_1="vp", nc_sewer_2="vp", sewer_works="vaep", customers="v", cis_accounts="v", map="v", dashboard="v", field="v")),
    "Revenue accountant": ("Payment exceptions and reconciliation, receipt transfers and reversals, refunds", _r(bank_recon="vae", 
        reading_l2="vp", crm_tickets="vae", adjustments="vp", dashboard="v", reports="v", analysis="v", cis_accounts="v", cis_invoices="v", payments="vaep", refunds="vaep", customers="v", debt="v",
        collections_l2="v")),
    "Customer care agent": ("CRM front line: raise, validate, work and resolve tickets; account look-up; adjustment requests", _r(mobile_app="v", otp_desk="v", 
        crm_tickets="vae", crm_reports="v", adjustments="va", dashboard="v", cis_accounts="v", cis_invoices="v", payments="v", customers="va",
        messaging="va", map="v", debt="v", disconnections="v")),
    "CRM manager": ("Runs customer care: settings, routing, escalations, outages, reports, restricted tickets", _r(otp_desk="v", 
        crm_tickets="vaed", crm_supervise="vaedp", crm_reports="va", crm_settings="vaedp", crm_restricted="v", adjustments="va", dashboard="v",
        cis_accounts="v", cis_invoices="v", payments="v", customers="va", messaging="va", map="v", reports="v", audit="v")),
    "Finance / budget": ("Budget, ledger, reports", _r(
        dashboard="v", data="vae", reports="v", analysis="v", budget="vaedp", gl="vaedp", waris="vae", payments="v", refunds="vp", tax="vae", cash="vae", imprest="va", requisitions="vae", payables="vae", receivables="vae", fixed_assets="vae", inventory="v")),
    "Treasury / cash office": ("Cash office: bank and M-Pesa statements, matching and exceptions, reconciliations (prepares), petty cash, "
                               "imprests (issues), transfers (asks)", _r(cash="vae", payables="v", imprest="va", dashboard="v", reports="v", gl="v", payments="v",
                                                                       cis_accounts="v", customers="v", mobile_app="v")),
    "Accounts payable": ("Suppliers, orders, goods received, supplier invoices, payment vouchers and runs (prepares; others approve)", _r(
        payables="vae", requisitions="va", cash="v", tax="v", dashboard="v", reports="v", gl="v", imprest="va", documents="va")),
    "Accounts receivable": ("Debtors that are not water customers: invoices, credit notes, receipts, staff advances, statements, ageing (prepares; others approve)", _r(
        receivables="vae", cash="v", tax="v", dashboard="v", reports="v", gl="v", imprest="va", documents="va", requisitions="va")),
    "Procurement officer": ("Runs procurement: the plan, prequalification, RFQs and tenders, bid opening, notifications, LPOs/LSOs and the contract register (others approve and evaluate)", _r(
        procurement="vae", payables="va", requisitions="va", gl="v", dashboard="v", reports="v", documents="va")),
    "Accounting officer": ("The managing director's procurement role: approves the plan, appoints committees, awards, approves variations", _r(
        procurement="vp", requisitions="vp", payables="vp", gl="v", dashboard="v", reports="v", documents="v")),
    "Fixed assets officer": ("The asset register: capitalises additions, prepares depreciation, transfers, labels, verification counts and maintenance (prepares; others approve)", _r(
        fixed_assets="vae", payables="v", gl="v", dashboard="v", reports="v", documents="va", mobile_app="v", map="v")),
    "Storekeeper": ("Runs a store: records deliveries for inspection, issues requests by scanning (on the phone too), returns, transfers, stock takes, labels (others approve variances)", _r(
        inventory="vae", payables="v", meters="v", requisitions="va", dashboard="v", reports="v", documents="va", mobile_app="v")),
    "Inventory accountant": ("The stores ledger: tie-out to the GL, valuation, reorder requisitions, approves stock-take variances; proposes a change of method", _r(
        inventory="vaep", payables="v", gl="v", requisitions="va", dashboard="v", reports="v", documents="va")),
    "Transport officer": ("Runs the fleet: approves trip requests with a vehicle and a driver, fuel and its flags, services, documents, accidents, the monthly cost allocation (finance approves it)", _r(
        fleet="vaep", requisitions="va", payables="v", gl="v", dashboard="v", reports="v", documents="va", mobile_app="v", map="v")),
    "Driver": ("Drives on work tickets: starts and closes trips with the odometer on the phone", _r(
        requisitions="va", dashboard="v", mobile_app="v", map="v")),
    "Head of department": ("Raises and approves the department's requisitions with the budget in view; imprests; approves the team's leave", _r(
        requisitions="vaep", budget="v", imprest="va", dashboard="v", reports="v", mobile_app="v", hr="p")),
    "HR officer": ("Staff records, recruitment, contracts, leave, exits and clearance; approves another officer's changes of details", _r(
        hr="vaep", payroll="v", documents="va", dashboard="v", reports="v", mobile_app="v", requisitions="va")),
    "HR manager": ("The establishment, hiring, discipline; approves leave, changes of details and exits", _r(
        hr="vaedp", payroll="vp", documents="vaep", dashboard="v", reports="v", mobile_app="v", requisitions="vap", gl="v")),
    "Payroll officer": ("Prepares the monthly payroll, the statutory files and the parallel run; proposes rate changes (others approve)", _r(
        payroll="vae", hr="v", receivables="v", tax="v", gl="v", cash="v", documents="va", dashboard="v", reports="v", mobile_app="v")),
    "Plant operator": ("Logs the works or borehole every morning (bulk meter, pumps, power, chemicals) and the water-quality tests", _r(
        operations="va", dashboard="v", mobile_app="v", map="v", requisitions="va")),
    "Operations engineer": ("Production, quality, the water balance, sewer and treatment, exhausters, assets, PM plans; closes work orders", _r(
        operations="vaep", crm_tickets="vae", inventory="v", fleet="va", fixed_assets="v", gl="v", dashboard="v", reports="v", mobile_app="v", map="v",
        documents="va", requisitions="vap")),
    "Maintenance technician": ("Work orders on the phone: photos, labour, findings; materials from the store", _r(
        operations="va", dashboard="v", mobile_app="v", map="v", requisitions="va")),
    "Sanitation officer": ("Exhauster bookings, quotes, payments and the truck schedule; the septic register; sewer jobs", _r(
        operations="vae", cis_accounts="v", cis_invoices="va", payments="v", fleet="v", crm_tickets="vae", dashboard="v", mobile_app="v", map="v", requisitions="va")),
    "Tax accountant": ("Prepares the VAT and withholding returns from the registers, reconciles them to iTax, files, raises payment slips and records payments (others approve)", _r(
        tax="vae", payables="v", receivables="v", cash="v", gl="v", dashboard="v", reports="v", documents="va", cis_invoices="v")),
    "Tax adviser": ("Approves the eTIMS item map; reviews eTIMS signing, iTax reconciliation and KRA checks", _r(
        dashboard="v", tax="vp", gl="v", reports="v", cis_invoices="v", adjustments="v")),
}

# v4.22: every working profile may ask for and surrender its own imprests (self-service; the cash office approves and issues)
for _name, (_d, _rights) in BUILTIN_PROFILES.items():
    if _name not in ("Administrator", "Management (view only)", "Auditor") and "imprest" not in _rights:
        _rights["imprest"] = ["view", "add"]
    if _name not in ("Administrator", "Management (view only)", "Auditor") and "requisitions" not in _rights:      # v4.23: anyone may raise one
        _rights["requisitions"] = ["view", "add"]

# ------------------------------------------------------------------ request -> module/action
# first match wins
ROUTES = [
    (r"^/api/admin/phase-gates", "phase_gates"),                       # v4.32
    (r"^/api/admin/backups/\d+/download", "backup_download"),          # v4.32: the files themselves
    (r"^/api/admin/backups", "backups"),                               # v4.32
    (r"^/api/auth/", None),
    (r"^/api/admin/audit", "audit"),
    (r"^/api/admin/", "admin"),
    (r"^/api/approvals/(inbox|delegations)", "my_approvals"),          # v4.19: every signed-in user; what each sees follows their rights
    (r"^/api/approvals/sod", "admin"),                                 # v4.19: segregation-of-duties rules
    (r"^/api/approvals", "config"),
    (r"^/api/dms/(search|documents|records|types$|kinds)", "dms_record"),  # v4.20: checked in code against the document's records
    (r"^/api/dms", "documents"),
    (r"^/api/hub", "integrations"),                                    # v4.21: the integration hub
    (r"^/api/etims", "tax"),                                           # v4.21: KRA eTIMS and GavaConnect
    (r"^/api/tax", "tax"),                                             # v4.27: returns, registers, calendar
    (r"^/api/procurement/(my-committees|tenders/\d+/(declare|scores|evaluate))", "requisitions"),   # v4.28: any member of staff on a committee (membership checked)
    (r"^/api/procurement", "procurement"),                             # v4.28: procurement
    (r"^/api/cash/my/", "imprest"),                                    # v4.22: a member of staff's own imprests
    (r"^/api/cash", "cash"),                                           # v4.22: cash and bank
    (r"^/api/payables", "payables"),                                   # v4.24: payables
    (r"^/api/receivables/my", "imprest"),                              # v4.25: my staff debts and advance requests
    (r"^/api/receivables", "receivables"),                             # v4.25: receivables (non-water)
    (r"^/api/insight/dashboards", "dashboard"),                        # v4.32: everyone; each number shown only with its module's right
    (r"^/api/insight/packs/wasreb", "waris"),                          # v4.32: the WASREB indicator pack
    (r"^/api/insight/packs/board", "board_pack"),                      # v4.32: the board pack
    (r"^/api/insight", "report_builder"),                              # v4.32: builder, saved and scheduled reports (datasets checked in code)
    (r"^/api/people/my/", "requisitions"),                             # v4.31: my payslips, leave and details
    (r"^/api/people/payroll", "payroll"),                              # v4.31: payroll
    (r"^/api/people", "hr"),                                           # v4.31: HR and leave
    (r"^/api/ops/my/", "requisitions"),                                # v4.31: a driver's / technician's own jobs (checked in code)
    (r"^/api/ops", "operations"),                                      # v4.31: operations
    (r"^/api/fleet/my/", "requisitions"),                              # v4.30: anyone asks for a trip; drivers start and close their own
    (r"^/api/fleet", "fleet"),                                         # v4.30: fleet
    (r"^/api/inventory/my/", "requisitions"),                          # v4.29: anyone asks the store for materials / signs an inspection they sit on
    (r"^/api/inventory", "inventory"),                                 # v4.29: inventory
    (r"^/api/fixed-assets", "fixed_assets"),                            # v4.26: fixed assets
    (r"^/api/budget/requisitions", "requisitions"),                    # v4.23: purchase requisitions
    (r"^/api/budget", "budget"),                                       # v4.23: budget control                                  # v4.17: the approvals register and levels
    (r"^/api/crm/settings", "crm_settings"),
    (r"^/api/crm/(reports|escalations)", "crm_reports"),
    (r"^/api/crm/outages", "crm_supervise"),
    (r"^/api/crm/", "crm_tickets"),
    (r"^/api/cis/my-approvals", "my_approvals"),
    (r"^/api/cis/readings/(\d+/)?decide$", "my_approvals"),       # decisions: the approval matrix decides (screening.check_decider)
    (r"^/api/cis/photos/", "cis_accounts"),
    (r"^/api/cis/(m2c|field-jobs)", "cis_readings"),
    (r"^/api/cis/billing-settings", "config"),
    (r"^/api/cis/invoice-register", "cis_invoices"),
    (r"^/api/cis/field", "field"),
    (r"^/api/cis/(status|series)$", "dashboard"),
    (r"^/api/cis/accounts/[^/]+/recurring", "recurring"),
    (r"^/api/cis/accounts/[^/]+/sewer-basis", "recurring"),
    (r"^/api/cis/accounts/[^/]+/(send|messages)", "messaging"),
    (r"^/api/cis/accounts/[^/]+/audit$", "audit"),
    (r"^/api/cis/(accounts|migrate)", "cis_accounts"),
    (r"^/api/cis/(readings|cycles|routes|photos|services)", "cis_readings"),
    (r"^/api/cis/(billing|rules)", "cis_billing"),
    (r"^/api/cis/(invoices|bill-types|rebill|audit)", "cis_invoices"),
    (r"^/api/cis/meters", "meters"),
    (r"^/api/cis/map", "map"),
    (r"^/api/cis/connections/(approvals$|\d+/(approve|reject|return)$)", "nc_approval"),
    (r"^/api/cis/marketing", "marketing"),
    (r"^/api/cis/charges", "cis_invoices"),
    (r"^/api/cis/adjustments", "adjustments"),
    (r"^/api/cis/approval-levels", "config"),
    (r"^/api/cis/settings/connections$", "config"),
    (r"^/api/cis/data-archive/purge", "admin"),
    (r"^/api/cis/data-archive", "audit"),
    (r"^/api/cis/sewer-works", "sewer_works"),
    (r"^/api/cis/(leads|applications|terminations|closures|account-audit|customers|connections|requests|schemes|documents|portal-users|lookup)", "customers"),
    (r"^/api/cis/payments", "payments"),
    (r"^/api/cis/refunds", "refunds"),
    (r"^/api/cis/route-books", "route_books"),                                     # v4.4
    (r"^/api/cis/recon", "bank_recon"),                                            # v4.5
    (r"^/api/cis/integrity/comms/codes", "otp_desk"),                              # v4.8
    (r"^/api/cis/ledger/(coverage|templates)", "data"),
    (r"^/api/cis/ledger", "cis_accounts"),
    (r"^/api/mobile/device$", None),                                               # the phone introduces itself (any signed-in user)
    (r"^/api/mobile/", "mobile_app"),
    (r"^/api/cis/integrity/cases/[^/]+/(approve|reject)$", "my_approvals"),        # v4.3: level by amount, checked in code
    (r"^/api/cis/integrity/(events|scan|links|chain)", "integrity"),
    (r"^/api/cis/integrity/comms", "messaging"),
    (r"^/api/cis/integrity/deposits", "refunds"),
    (r"^/api/cis/integrity/guarantee", "adjustments"),
    (r"^/api/cis/integrity/access", "admin"),
    (r"^/api/cis/integrity/policy", "config"),
    (r"^/api/cis/integrity/till", "payments"),
    (r"^/api/cis/integrity", "payments"),
    (r"^/api/cis/collections/arrangements/\d+/(approve|reject)$", "my_approvals"),   # v4.2: the level by amount is checked in code
    (r"^/api/cis/collections/orders", "disconnections"),
    (r"^/api/cis/collections", "debt"),
    (r"^/api/cis/disconnections", "disconnections"),
    (r"^/api/cis/debt", "debt"),
    (r"^/api/cis/staff$", "cis_accounts"),                                         # v4.13: staff list for the assign dialogs, stated explicitly
    (r"^/api/cis/", "cis_accounts"),
    (r"^/api/(uploads|monthly|audit$)", "data"),
    (r"^/api/(billing-analysis|validation|accounts/|documents)", "analysis"),
    (r"^/api/(reports|aging|weekly)", "reports"),
    (r"^/api/(dashboard|defaults|periods|health)", "dashboard"),
    (r"^/api/perf", "budget"),
    (r"^/api/gl", "gl"),
    (r"^/api/(waris|settings/wasreb)", "waris"),
    (r"^/api/settings/reference$", "dashboard"),
    (r"^/api/(tariffs|sewer-methods|settings)", "config"),
]
APPROVE = re.compile(r"/(approve|reject|withdraw|cancel/decide|authorise|authorize|verify|return)(/|$)")
DOWNLOAD = re.compile(r"/(export|pdf|template|photos|download|statement|bill|bills|ledger)(/|$|\?)|\.(pdf|xlsx)$")
VIEW_LOGGED = re.compile(r"^/api/(cis/accounts/[^/]+$|accounts/[^/]+$|cis/field/account/)")
# read-only POSTs (searches, previews)
READ_POSTS = re.compile(r"/(preview|search|calc)$")


# v4.13 default-deny: a path that matches no rule above is refused for every user (test_v413 checks that every route has one)
UNMAPPED = "unmapped"


def classify(method: str, path: str):
    module = next((m for rx, m in ROUTES if re.search(rx, path)), UNMAPPED)
    if method in ("GET", "HEAD", "OPTIONS") or READ_POSTS.search(path):
        return module, "view"
    if APPROVE.search(path):
        return module, "approve"
    if method == "DELETE":
        return module, "delete"
    if method in ("PUT", "PATCH"):
        return module, "edit"
    return module, "add"


# ------------------------------------------------------------------ passwords
ITER = 240_000


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ITER)
    return f"pbkdf2_sha256${ITER}${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, it, salt, h = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(dk.hex(), h)
    except (ValueError, AttributeError):
        return False


def password_problem(pw: str, username: str = "") -> str | None:
    if len(pw or "") < 8:
        return "Use at least 8 characters"
    if not (re.search(r"[A-Za-z]", pw) and re.search(r"\d", pw)):
        return "Use letters and at least one number"
    if username and username.lower() in pw.lower():
        return "The password must not contain the username"
    return None


def temp_password() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10)) + str(secrets.randbelow(10))


# ------------------------------------------------------------------ seed
def seed():
    for name, (desc, rights) in BUILTIN_PROFILES.items():
        db.execute("""INSERT INTO sys_profiles (name, description, rights, builtin) VALUES (%s,%s,%s,TRUE)
                      ON CONFLICT (name) DO NOTHING""", (name, desc, json.dumps(rights)))
    # modules added in a later version: give the built-in profiles their default rights for them, once
    # (stored rights win: `default || stored`, so anything an administrator already set is kept)
    for name, (desc, rights) in BUILTIN_PROFILES.items():
        new = {m: v for m, v in rights.items() if m in NEW_MODULES}
        if new:
            db.execute("UPDATE sys_profiles SET rights = %s::jsonb || rights WHERE name=%s AND builtin", (json.dumps(new), name))
    # v4.11.1, once: take the code desk / restricted tickets back from the built-in view-everything profiles
    if not db.fetch_one("SELECT 1 FROM cis_settings WHERE key='mig_4111_sensitive_view'"):
        db.execute("""UPDATE sys_profiles SET rights = rights - 'otp_desk' - 'crm_restricted'
                      WHERE builtin AND name IN ('Management (view only)', 'Auditor')""")
        db.execute("INSERT INTO cis_settings (key, value) VALUES ('mig_4111_sensitive_view', 'true') ON CONFLICT (key) DO NOTHING")
    # Administrator always holds every right, including modules added in later versions
    db.execute("UPDATE sys_profiles SET rights=%s WHERE name='Administrator'", (json.dumps(ALL),))
    pw = os.getenv("ADMIN_PASSWORD")
    if pw and not db.fetch_one("SELECT 1 FROM sys_users LIMIT 1"):
        create_user({"username": os.getenv("ADMIN_USERNAME", "admin"), "full_name": "System administrator",
                     "profile": "Administrator", "password": pw, "must_change": True}, "setup")


def setup_needed() -> bool:
    return not db.fetch_one("SELECT 1 FROM sys_users LIMIT 1")


def _norm(u: str) -> str:
    u = (u or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,40}", u):
        raise HTTPException(400, "Usernames are 3-40 letters, numbers, dots, dashes or underscores")
    return u


def create_user(body: dict, by: str) -> dict:
    u = _norm(body.get("username"))
    if db.fetch_one("SELECT 1 FROM sys_users WHERE username=%s", (u,)):
        raise HTTPException(400, f"The username {u} is taken")
    prof = body.get("profile_id")
    if not prof and body.get("profile"):
        prof = (db.fetch_one("SELECT id FROM sys_profiles WHERE name=%s", (body["profile"],)) or {}).get("id")
    if not prof:
        raise HTTPException(400, "Choose a profile")
    pw = body.get("password") or temp_password()
    prob = password_problem(pw, u)
    if prob:
        raise HTTPException(400, prob)
    if not (body.get("full_name") or "").strip():
        raise HTTPException(400, "Enter the person's full name")
    db.execute("""INSERT INTO sys_users (username, full_name, email, phone, staff_no, profile_id, zones, must_change, pw_hash, created_by)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (u, body["full_name"].strip(), body.get("email"), body.get("phone"), body.get("staff_no"), prof,
                body.get("zones") or None, body.get("must_change", True), hash_password(pw), by))
    return {"username": u, "temporary_password": None if body.get("password") else pw}


# ------------------------------------------------------------------ sessions
COOKIE = "sid"


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(username: str, password: str, remember: bool, ip: str, ua: str):
    u = (username or "").strip().lower()
    row = db.fetch_one("SELECT * FROM sys_users WHERE username=%s", (u,))
    now = datetime.now(timezone.utc)
    if row and row["locked_until"] and row["locked_until"] > now:
        audit_write(row["id"], u, "LOGIN_FAILED", "auth", detail="account locked", ip=ip, ua=ua)
        mins = int((row["locked_until"] - now).total_seconds() // 60) + 1
        raise HTTPException(423, f"Too many wrong passwords. Try again in {mins} minute(s) or ask an administrator.")
    if row and row.get("expires_at") and row["expires_at"] < now:
        audit_write(row["id"], u, "LOGIN_FAILED", "auth", detail="temporary account expired", ip=ip, ua=ua)
        raise HTTPException(401, "This temporary account has expired: ask ICT security for time-limited access")
    if not row or not row["active"] or not check_password(password or "", row["pw_hash"]):
        if row:
            failed = row["failed"] + 1
            lock = now + timedelta(minutes=15) if failed >= 5 else None
            db.execute("UPDATE sys_users SET failed=%s, locked_until=%s WHERE id=%s", (0 if lock else failed, lock, row["id"]))
        audit_write(row["id"] if row else None, u, "LOGIN_FAILED", "auth",
                    detail="inactive user" if row and not row["active"] else "wrong username or password", ip=ip, ua=ua)
        raise HTTPException(401, "Wrong username or password")
    token = secrets.token_urlsafe(32)
    days, idle = (30, 24 * 7) if remember else (1, 12)
    db.execute("""INSERT INTO sys_sessions (token_hash, user_id, expires_at, idle_hours, ip, user_agent)
                  VALUES (%s,%s,%s,%s,%s,%s)""", (_th(token), row["id"], now + timedelta(days=days), idle, ip, (ua or "")[:300]))
    db.execute("UPDATE sys_users SET failed=0, locked_until=NULL, last_login=now() WHERE id=%s", (row["id"],))
    audit_write(row["id"], u, "LOGIN", "auth", detail="remember this device" if remember else None, ip=ip, ua=ua)
    return token, days


def session_user(token: str | None):
    if not token:
        return None
    r = db.fetch_one("""SELECT s.id sid, s.last_seen, s.idle_hours, u.id, u.username, u.full_name, u.must_change, u.active,
                               u.zones, u.email, u.phone, p.name profile, p.rights
                        FROM sys_sessions s JOIN sys_users u ON u.id = s.user_id LEFT JOIN sys_profiles p ON p.id = u.profile_id
                        WHERE s.token_hash=%s AND NOT s.revoked AND s.expires_at > now() AND (u.expires_at IS NULL OR u.expires_at > now())""", (_th(token),))
    if not r or not r["active"]:
        return None
    now = datetime.now(timezone.utc)
    if r["last_seen"] < now - timedelta(hours=r["idle_hours"]):
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE id=%s", (r["sid"],))
        return None
    if r["last_seen"] < now - timedelta(minutes=2):
        db.execute("UPDATE sys_sessions SET last_seen=now() WHERE id=%s", (r["sid"],))
    rights = r["rights"] if isinstance(r["rights"], dict) else json.loads(r["rights"] or "{}")
    if r["profile"] == "Administrator":           # always every right, including areas added since the last start
        rights = ALL
    from ..approvals import delegation          # v4.19: approve rights delegated to this user, while the delegation runs
    rights, delegated = delegation.effective(r["username"], rights)
    return {**{k: r[k] for k in ("id", "username", "full_name", "must_change", "zones", "profile", "email", "phone", "sid")},
            "rights": rights, "delegated": delegated}


# ------------------------------------------------------------------ the user directory the approvals package reads (v4.19)
def directory_user(username: str) -> dict | None:
    r = db.fetch_one("""SELECT u.username, u.full_name, u.active AND (u.expires_at IS NULL OR u.expires_at > now()) active, p.name profile, p.rights
                        FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id WHERE lower(u.username)=lower(%s)""", (username,))
    if not r:
        return None
    rights = r["rights"] if isinstance(r["rights"], dict) else json.loads(r["rights"] or "{}")
    if r["profile"] == "Administrator":
        rights = ALL
    return {**r, "rights": rights}


def directory_profiles() -> set[str]:
    return {r["name"] for r in db.fetch_all("SELECT name FROM sys_profiles")}


def directory_users(q: str = "") -> list[dict]:
    like = f"%{(q or '').strip().lower()}%"
    return db.fetch_all("""SELECT u.username, u.full_name, p.name profile FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id
                           WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now())
                             AND (lower(u.username) LIKE %s OR lower(coalesce(u.full_name,'')) LIKE %s) ORDER BY u.full_name, u.username LIMIT 50""",
                        (like, like))


def register_directory():
    from ..approvals import directory
    directory.register(directory_user, directory_profiles, directory_users, lambda: (set(MODULES), list(ACTIONS)))


register_directory()


def logout(token: str | None):
    if token:
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE token_hash=%s", (_th(token),))


def allowed(user: dict, module: str, action: str) -> bool:
    return action in (user.get("rights") or {}).get(module, [])


def need(user: dict, module: str, action: str):
    if not allowed(user, module, action):
        raise HTTPException(403, f"Your profile does not allow you to {action} in {MODULES.get(module, (module,))[0]}")


# ------------------------------------------------------------------ audit trail
SECRET_KEYS = re.compile(r'("(?:password|old|new|new_password|pw|token|secret|pin)"\s*:\s*)"[^"]*"', re.I)


def redact(text: str | None) -> str | None:
    if not text:
        return text
    return SECRET_KEYS.sub(r'\1"***"', text)[:4000]


def audit_write(user_id, username, action, module=None, method=None, path=None, query=None, status=None, ms=None,
                ip=None, ua=None, detail=None):
    try:
        db.execute("""INSERT INTO sys_audit (user_id, username, action, module, method, path, query, status, ms, ip, user_agent, detail)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (user_id, username, action, module, method, path, (query or None) and query[:1000], status, ms, ip,
                    (ua or "")[:300] or None, redact(detail)))
    except Exception:  # noqa: BLE001 - the audit must never break a request
        pass
