"""Every approval in the system, in one register (v4.17).

A route that approves, rejects, decides, verifies or releases something must be listed here (tests/test_v417.py walks the
routes), so a new approval path cannot be added without saying who may give it and who may not.

Each entry:
  key      stable name
  area     where it belongs (for grouping on the screen)
  label    what is approved
  routes   "METHOD /api/path" (path parameters as in the router)
  right    (module, action) the access rule of the main (first) route; the test checks it against auth.core.ROUTES.
           Flows that check more in code say so in `extra`
  maker    who must NOT approve it (the two-person rule), or None when no one asks first
  why      for maker=None: why one person may do it alone (shown on the screen, so the gap is visible and decided)
  levels   key in LEVELS when the number of approvers can be set, else None
"""
from __future__ import annotations

from dataclasses import dataclass

AREAS = {
    "billing": "Billing & invoices",
    "payments": "Payments & revenue integrity",
    "collection": "Collection & closures",
    "customers": "Customers & new connections",
    "field": "Field & meters",
    "finance": "Finance, budget & tariffs",
    "records": "Records & documents",
    "treasury": "Cash, bank & treasury",
    "procurement": "Procurement & contracts",
    "people": "People: HR, payroll & leave",
    "governance": "Governance: go-live gates",
}

# number of different people who approve, per kind: (label, default)
LEVELS: dict[str, tuple[str, int]] = {
    # requests (cis.requests) and new connections (cis.connections) count their own levels
    "details_update": ("Request: update account details", 1),
    "closure": ("Request: close the account", 1),
    "incident": ("Request: report an incident", 1),
    "add_service": ("Request: add a service (water / sewer)", 1),
    "tariff_review": ("Request: tariff (category) review", 2),
    "connection": ("New connection (per part: water and sewer)", 2),
    "adjustment": ("Account adjustment (credit / debit note)", 2),
    # the rest go through service.gated()
    "billing": ("Approving the monthly bills (billing run)", 1),
    "invoice_cancel": ("Cancelling an invoice", 1),
    "refund": ("Refund", 1),
    "payment_exception": ("Allocating a payment exception", 1),
    "exception_close": ("Closing a payment exception (refund / written off)", 1),
    "termination": ("Account closure (final bill and deposit)", 1),
    "meter_job": ("Meter requisition / replacement", 1),
    "meter_swap": ("Correcting an installed meter serial", 1),
    "repair": ("Charging (or not) a repair", 1),
    "gl_journal": ("Manual ledger journal (general, accrual, recurring, opening balances, year-end)", 1),
    "doc_disposal": ("Destroying documents at the end of their retention (disposal list)", 2),
    "etims_item": ("eTIMS item map: KRA item code, class and tax type of what we sell", 1),
    "cash_recon": ("Signing off a bank / cash reconciliation", 1),
    "cash_transfer": ("Transfer between the organisation's own cash accounts", 1),
    "petty_cash": ("Petty cash voucher", 1),
    "imprest": ("Imprest (cash advance to staff)", 1),
    "imprest_surrender": ("Accepting an imprest surrender", 1),
    "requisition": ("Purchase requisition (reserves the budget)", 1),
    "budget_override": ("Spending beyond the approved budget (override)", 1),
    "supplier_bank": ("A supplier's payment details (bank account, M-Pesa)", 1),
    "purchase_order": ("Purchase order (commits the budget)", 1),
    "ap_invoice": ("Supplier invoice (posted to payables)", 1),
    "payment_voucher": ("Payment voucher", 1),
    "payment_run": ("Payment run (the bank file and payouts)", 1),
    "ar_invoice": ("Sundry invoice or credit note (receivables)", 1),
    "staff_advance": ("Salary advance or staff loan", 1),
    "fa_dep_run": ("Monthly depreciation run (fixed assets)", 1),
    "fa_revaluation": ("Revaluation of a fixed asset", 1),
    "fa_impairment": ("Impairment of a fixed asset (or its reversal)", 1),
    "fa_disposal": ("Disposal or write-off of a fixed asset", 1),
    "tax_return": ("Tax return before filing (VAT, withholding, payroll taxes)", 1),
    "proc_plan": ("Annual procurement plan or its amendment", 1),
    "proc_award": ("Award of a tender, RFQ or direct procurement", 1),
    "proc_variation": ("Contract variation (value or time)", 1),
    "inv_count": ("Stock take variance (stores)", 1),
    "inv_method": ("Change of the inventory valuation method", 1),
    "fleet_ticket": ("Work ticket: a trip with a vehicle and a driver", 1),
    "fleet_allocation": ("Monthly allocation of vehicle costs per km", 1),
    "stat_rate": ("Statutory payroll rate (PAYE bands, relief, NSSF, SHIF, housing levy, NITA)", 1),
    "hr_change": ("Change of a member of staff's bank or personal details", 1),
    "leave": ("Leave", 1),
    "payroll": ("Monthly payroll", 1),
}

# levels kept in settings before v4.17 that no approval reads any more (receipt transfers / reversals became integrity
# cases in v4.3, payment plans follow the collections policy since v4.2); dropped from the screen
RETIRED_LEVELS = ("receipt_transfer", "receipt_reversal", "payment_plan")


@dataclass(frozen=True)
class Approval:
    key: str
    area: str
    label: str
    routes: tuple[str, ...]
    right: tuple[str, str]
    maker: str | None = None
    why: str | None = None
    levels: str | None = None
    extra: str | None = None              # other rules the flow applies (amount levels, protected customers …)
    request_only: bool = False            # only asks: another approval (listed here) carries it out


A = Approval
APPROVALS: tuple[Approval, ...] = (
    # ------------------------------------------------------------------ billing
    A("billing", "billing", "Monthly bills (billing run)", ("POST /api/cis/billing/{period}/approve",), ("cis_billing", "approve"),
      maker="drafted the billing run", levels="billing"),
    A("invoice_cancel", "billing", "Cancelling an invoice", ("POST /api/cis/invoices/{no}/cancel/decide",), ("cis_invoices", "approve"),
      maker="asked for the cancellation", levels="invoice_cancel"),
    A("adjustment", "billing", "Credit and debit notes (and their reversal)",
      ("POST /api/cis/adjustments/{aid}/approve", "POST /api/cis/adjustments/{aid}/reject", "POST /api/cis/adjustments/{aid}/reverse"),
      ("adjustments", "approve"), maker="raised the note", levels="adjustment",
      extra="a reversal is raised as a new note and approved the same way"),
    A("billing_settings", "billing", "Changes to billing settings",
      ("POST /api/cis/billing-settings/{cid}/approve", "POST /api/cis/billing-settings/{cid}/reject"), ("config", "approve"),
      maker="proposed the change"),
    A("reading", "billing", "Meter reading exceptions", ("POST /api/cis/readings/{rid}/decide", "POST /api/cis/readings/decide"),
      ("my_approvals", "add"), maker="took the reading (field, re-read or customer reading)",
      extra="the approval matrix decides who may: reading level 1 / level 2 rights, by the size of the exception"),
    # ------------------------------------------------------------------ payments
    A("refund", "payments", "Refunds", ("POST /api/cis/refunds/{rid}/approve", "POST /api/cis/refunds/{rid}/reject"),
      ("refunds", "approve"), maker="requested the refund", levels="refund", extra="amount limits by revenue level 2 / 3"),
    A("payment_exception", "payments", "Allocating a payment exception",
      ("POST /api/cis/payments/exceptions/{eid}/approve", "POST /api/cis/payments/exceptions/{eid}/reject"), ("payments", "approve"),
      maker="proposed the allocation", levels="payment_exception"),
    A("exception_close", "payments", "Closing a payment exception without a receipt (refunded / written off)",
      ("POST /api/cis/payments/exceptions/{eid}/close/approve",), ("payments", "approve"),
      why="no one proposes the closure first: set 2 levels to make it a two-person decision", levels="exception_close"),
    A("receipt_case", "payments", "Asking to move or reverse a receipt (opens an integrity case)",
      ("POST /api/cis/payments/{no}/transfer/approve", "POST /api/cis/payments/{no}/reverse/approve"), ("payments", "approve"),
      why="this only opens the case; the case itself is approved by another person (Integrity cases)", request_only=True),
    A("integrity_case", "payments", "Integrity cases: re-allocations, reversals and refunds",
      ("POST /api/cis/integrity/cases/{cid}/approve", "POST /api/cis/integrity/cases/{cid}/reject"), ("my_approvals", "approve"),
      maker="opened the case or received the payment", extra="the level needed follows the amount (supervisor, finance, MD)"),
    A("recon_import", "payments", "Bank / M-Pesa statement imports",
      ("POST /api/cis/integrity/recon/imports/{iid}/approve", "POST /api/cis/integrity/recon/imports/{iid}/reject"), ("payments", "approve"),
      maker="uploaded the statement"),
    A("till", "payments", "Verifying a cashier's till", ("POST /api/cis/integrity/till/{sid}/verify",), ("payments", "approve"),
      maker="ran the till"),
    A("guarantee", "payments", "Service-guarantee credit runs",
      ("POST /api/cis/integrity/guarantee/{gid}/approve", "POST /api/cis/integrity/guarantee/{gid}/reject"), ("adjustments", "approve"),
      maker="proposed the run", extra="also needs revenue level 2 (checked by the flow)"),
    A("access_review", "payments", "Access recertification", ("POST /api/cis/integrity/access/{rid}/decide",), ("admin", "add"),
      maker="holds the access being recertified"),
    A("recon_run", "payments", "Signing off a bank reconciliation", ("POST /api/cis/recon/runs/{rid}/approve",), ("bank_recon", "approve"),
      maker="uploaded the statement"),
    # ------------------------------------------------------------------ collection
    A("arrangement", "collection", "Payment arrangements and plans",
      ("POST /api/cis/collections/arrangements/{pid}/approve", "POST /api/cis/collections/arrangements/{pid}/reject",
       "POST /api/cis/debt/plans/{pid}/approve", "POST /api/cis/debt/plans/{pid}/reject"), ("my_approvals", "approve"),
      maker="set up the arrangement", extra="the level needed follows the amount (supervisor, manager, MD)"),
    A("provision", "collection", "Bad-debt provision runs", ("POST /api/cis/collections/provision/{rid}/approve",),
      ("debt", "approve"), maker="prepared the run", extra="also needs collections manager level (checked by the flow)"),
    A("disconnection_order", "collection", "Ordering disconnections",
      ("POST /api/cis/collections/orders/approve", "POST /api/cis/disconnections/order/approve"), ("disconnections", "approve"),
      maker="issued the notice", extra="protected customers need a commercial manager"),
    A("hold_release", "collection", "Releasing a disconnection hold", ("POST /api/cis/collections/holds/{hid}/release",),
      ("debt", "add"), why="releasing a hold only lets the normal notice and order steps continue"),
    A("termination", "collection", "Account closure: final bill and deposit",
      ("POST /api/cis/terminations/{tid}/approve", "POST /api/cis/terminations/{tid}/reject"), ("customers", "approve"),
      maker="requested the closure", levels="termination"),
    A("closure", "collection", "Closing an account (closures desk)",
      ("POST /api/cis/closures/{cid}/approve", "POST /api/cis/closures/{cid}/verify"), ("customers", "approve"),
      maker="opened the closure", extra="verify checks the customer's transfer code; it approves nothing"),
    # ------------------------------------------------------------------ customers
    A("request", "customers", "Customer requests (details, closure, services, tariff review, incidents)",
      ("POST /api/cis/requests/{ref}/approve", "POST /api/cis/requests/{ref}/reject"), ("customers", "approve"),
      maker="registered the request (requests from the portal have no staff maker)",
      extra="levels per kind of request; no one approves twice"),
    A("connection", "customers", "New connections (water and sewer parts)",
      ("POST /api/cis/connections/{aid}/approve", "POST /api/cis/connections/{aid}/reject"), ("nc_approval", "approve"),
      maker="registered or surveyed the application", levels="connection",
      extra="each part needs its own new-connection approval rights; no one approves twice"),
    A("crm_key", "customers", "Issuing the CRM link key", ("POST /api/cis/marketing/crm/key/approve",), ("marketing", "approve"),
      why="a technical key for the CRM link; issuing it is audited"),
    # ------------------------------------------------------------------ field
    A("meter_job", "field", "Meter requisitions and replacements",
      ("POST /api/cis/meters/jobs/{jid}/approve", "POST /api/cis/meters/jobs/{jid}/reject"), ("meters", "approve"),
      maker="requested the meter", levels="meter_job"),
    A("meter_swap", "field", "Correcting an installed meter serial", ("POST /api/cis/meters/jobs/{jid}/swap/approve",),
      ("meters", "approve"), why="the correction is asked and approved in one step: set 2 levels to make it a two-person decision",
      levels="meter_swap"),
    A("repair", "field", "Charging (or not) a repair", ("POST /api/cis/meters/repairs/{no}/approve",), ("meters", "approve"),
      maker="recorded the repair", levels="repair"),
    # ------------------------------------------------------------------ finance
    A("tariff", "finance", "Tariffs (rates and effective date)", ("POST /api/tariffs/{tid}/approve",), ("config", "approve"),
      maker="drafted or last changed the tariff"),
    A("budget", "finance", "Budget versions and revisions", ("POST /api/perf/budget/versions/{vid}/approve",), ("budget", "approve"),
      maker="prepared the draft"),
    A("gl_journal", "finance", "Manual ledger journals (general, accrual, recurring, opening balances, year-end)",
      ("POST /api/gl/erp/journals/{jid}/approve", "POST /api/gl/erp/journals/{jid}/reject"), ("gl", "approve"),
      maker="prepared or submitted the journal", levels="gl_journal"),
    A("gl_reverse", "finance", "Reversing a ledger posting", ("POST /api/gl/posting/journal/{posting_id}/reverse",
                                                             "POST /api/gl/erp/journals/{jid}/reverse"), ("gl", "add"),
      extra="the flow also needs ledger approve rights", why="a correction of the ledger, recorded with its reason; postings themselves come from approved source documents"),
    A("etims_item", "finance", "eTIMS item map (KRA item code, class and tax type of each thing we sell)",
      ("POST /api/etims/items/{key}/approve",), ("tax", "approve"), maker="proposed or last changed the mapping", levels="etims_item",
      extra="bills with an item not approved are held, not signed; approving releases them"),
    # ------------------------------------------------------------------ records (v4.20)
    A("doc_disposal", "records", "Destroying documents at the end of their retention (disposal list)",
      ("POST /api/dms/disposals/{bid}/approve", "POST /api/dms/disposals/{bid}/reject"), ("documents", "approve"),
      maker="proposed the disposal list", levels="doc_disposal",
      extra="documents under a legal hold are taken off the list when it is carried out; a destruction certificate is kept"),
    # ------------------------------------------------------------------ treasury (v4.22)
    A("cash_recon", "treasury", "Bank / cash reconciliation sign-off",
      ("POST /api/cash/recons/{rid}/approve", "POST /api/cash/recons/{rid}/reject"), ("cash", "approve"), maker="prepared the reconciliation",
      levels="cash_recon", extra="refused if the cash book or statement changed since it was prepared; the signed statement is filed and its matches locked"),
    A("cash_transfer", "treasury", "Transfers between own cash accounts (sweeps, top-ups)",
      ("POST /api/cash/transfers/{tid}/approve", "POST /api/cash/transfers/{tid}/reject"), ("cash", "approve"), maker="asked for the transfer",
      levels="cash_transfer", extra="amount bands and step-up from the approval chains"),
    A("petty_cash", "treasury", "Petty cash vouchers", ("POST /api/cash/petty/{vid}/approve", "POST /api/cash/petty/{vid}/reject"), ("cash", "approve"),
      maker="raised the voucher", levels="petty_cash", extra="the box's custodian never approves; receipts attached first; within the box's limit"),
    A("imprest", "treasury", "Imprests (cash advances to staff)", ("POST /api/cash/imprests/{iid}/approve", "POST /api/cash/imprests/{iid}/reject"),
      ("cash", "approve"), maker="is the imprest holder", levels="imprest",
      extra="no second imprest while one is outstanding; the holder never issues their own"),
    A("imprest_surrender", "treasury", "Imprest surrenders", ("POST /api/cash/imprests/{iid}/surrender/approve",), ("cash", "approve"),
      maker="is the imprest holder", levels="imprest_surrender", extra="spent + returned = the imprest; receipts attached"),
    # ------------------------------------------------------------------ budget control (v4.23)
    A("requisition", "finance", "Purchase requisitions", ("POST /api/budget/requisitions/{rid}/approve", "POST /api/budget/requisitions/{rid}/reject"),
      ("requisitions", "approve"), maker="raised the requisition", levels="requisition",
      extra="approval reserves the budget of every vote or none (votes locked: two requisitions cannot both take the last of a vote)"),
    A("budget_override", "finance", "Budget overrides (spending past 100 % of a vote)", ("POST /api/budget/overrides/{oid}/approve",
      "POST /api/budget/overrides/{oid}/reject"), ("budget", "approve"), maker="asked for the override", levels="budget_override",
      extra="for one document and one vote, up to an amount; used once"),
    # ------------------------------------------------------------------ payables (v4.24)
    A("supplier_bank", "finance", "Supplier payment details (new or changed)", ("POST /api/payables/suppliers/{sid}/payment-details/approve",
      "POST /api/payables/suppliers/{sid}/payment-details/reject"), ("payables", "approve"), maker="entered the payment details", levels="supplier_bank",
      extra="a supplier with details waiting is not paid"),
    A("purchase_order", "finance", "Purchase orders", ("POST /api/payables/orders/{oid}/approve", "POST /api/payables/orders/{oid}/reject"),
      ("payables", "approve"), maker="raised the order", levels="purchase_order", extra="takes over the requisition's budget or reserves its own"),
    A("grn_reverse", "finance", "Reversing a goods received note", ("POST /api/payables/grns/{gid}/reverse",), ("payables", "add"),
      maker="received the goods", extra="the flow also needs payables approve rights", why="one action: the receiver never reverses their own; refused once the order is invoiced"),
    A("ap_invoice", "finance", "Supplier invoices", ("POST /api/payables/invoices/{iid}/approve", "POST /api/payables/invoices/{iid}/reject"),
      ("payables", "approve"), maker="captured the invoice", levels="ap_invoice",
      extra="refused without a valid eTIMS invoice (or an exemption) and with an unaccepted three-way variance"),
    A("payment_voucher", "finance", "Payment vouchers", ("POST /api/payables/vouchers/{vid}/approve", "POST /api/payables/vouchers/{vid}/reject"),
      ("payables", "approve"), maker="prepared the voucher", levels="payment_voucher", extra="levels by amount from the approval chains"),
    A("payment_run", "finance", "Payment runs", ("POST /api/payables/runs/{rid}/approve",), ("payables", "approve"), maker="made up the run",
      levels="payment_run", extra="every supplier's PIN and TCC checked at KRA first; writes the bank file and sends the M-Pesa payouts"),
    # ------------------------------------------------------------------ receivables (v4.25)
    A("ar_invoice", "finance", "Sundry invoices and credit notes", ("POST /api/receivables/invoices/{iid}/approve", "POST /api/receivables/invoices/{iid}/reject"),
      ("receivables", "approve"), maker="raised the invoice", levels="ar_invoice", extra="signed by KRA eTIMS once approved"),
    A("staff_advance", "finance", "Salary advances and staff loans", ("POST /api/receivables/advances/{aid}/approve", "POST /api/receivables/advances/{aid}/reject"),
      ("receivables", "approve"), maker="asked for it", levels="staff_advance", extra="the member of staff never approves their own; paid out at approval"),
    A("ar_receipt_reverse", "finance", "Reversing a receipt (a bounced cheque)", ("POST /api/receivables/receipts/{rid}/reverse",), ("receivables", "add"),
      maker="entered the receipt", extra="the flow also needs receivables approve rights",
      why="one action: undoes the receipt's allocations and posting; the person who entered it never reverses it"),
    # ------------------------------------------------------------------ fixed assets (v4.26)
    A("fa_dep_run", "finance", "Monthly depreciation run", ("POST /api/fixed-assets/depreciation/{rid}/approve",), ("fixed_assets", "approve"),
      maker="prepared the run", levels="fa_dep_run", extra="recomputed at approval; refused if the register changed since it was prepared"),
    A("fa_revaluation", "finance", "Revaluing a fixed asset", ("POST /api/fixed-assets/changes/{rid}/approve", "POST /api/fixed-assets/changes/{rid}/reject"),
      ("fixed_assets", "approve"), maker="asked for it", levels="fa_revaluation", extra="to the revaluation reserve, losses first against it"),
    A("fa_impairment", "finance", "Impairing a fixed asset", ("POST /api/fixed-assets/changes/{rid}/approve", "POST /api/fixed-assets/changes/{rid}/reject"),
      ("fixed_assets", "approve"), maker="asked for it", levels="fa_impairment"),
    A("fa_disposal", "finance", "Disposing of or writing off a fixed asset", ("POST /api/fixed-assets/changes/{rid}/approve", "POST /api/fixed-assets/changes/{rid}/reject"),
      ("fixed_assets", "approve"), maker="asked for it", levels="fa_disposal", extra="the board of survey reference; proceeds banked, gain or loss posted"),
    A("fa_dep_reverse", "finance", "Reversing the latest depreciation run", ("POST /api/fixed-assets/depreciation/{rid}/reverse",), ("fixed_assets", "add"),
      extra="the flow also needs fixed assets approve rights", why="one action on the latest run only; the ledger keeps both postings"),
    A("fa_count_close", "finance", "Closing a verification count", ("POST /api/fixed-assets/counts/{cid}/close",), ("fixed_assets", "add"),
      extra="the flow also needs fixed assets edit rights",
      why="marks what was not scanned as missing; changes no value (a missing asset is written off through a disposal, approved by another person)"),
    # ------------------------------------------------------------------ tax (v4.27)
    A("tax_return", "finance", "Tax returns before filing", ("POST /api/tax/returns/{rid}/approve",), ("tax", "approve"),
      maker="prepared the return", levels="tax_return", extra="the return and its files kept in the document library as approved"),
    # ------------------------------------------------------------------ procurement (v4.28)
    A("proc_plan", "procurement", "The annual procurement plan", ("POST /api/procurement/plan/{fy}/approve",), ("procurement", "approve"),
      maker="submitted the plan", levels="proc_plan", extra="no line over its budget vote; new lines later are amendments approved the same way"),
    A("proc_award", "procurement", "Awarding a procurement", ("POST /api/procurement/tenders/{tid}/approve",), ("procurement", "approve"),
      maker="gave the professional opinion", levels="proc_award", extra="the recommended bid; every bidder notified; the standstill period runs before the order"),
    A("proc_variation", "procurement", "Contract variations", ("POST /api/procurement/variations/{var_no}/approve", "POST /api/procurement/variations/{var_no}/reject"),
      ("procurement", "approve"), maker="asked for the variation", levels="proc_variation", extra="never past the cap (25 % by default)"),
    A("proc_prequal", "procurement", "Supplier prequalification", ("POST /api/procurement/prequal/{pid}/approve", "POST /api/procurement/prequal/{pid}/reject"),
      ("procurement", "approve"), maker="entered it", why="one decision on a supplier's application; the KRA and BRS checks are recorded with it"),
    A("proc_contract_close", "procurement", "Completing or terminating a contract", ("POST /api/procurement/contracts/{cid}/close",), ("procurement", "add"),
      why="records the end of a contract in the register (signed into its trail); termination needs the reason"),
    # ------------------------------------------------------------------ inventory (v4.29)
    A("inv_count", "finance", "Stock take variances", ("POST /api/inventory/counts/{cid}/approve", "POST /api/inventory/counts/{cid}/reject"),
      ("inventory", "approve"), maker="submitted the count", levels="inv_count",
      extra="the store stays closed until it is decided; sent back, it is counted again; amount bands by the value of the variance"),
    A("inv_method", "finance", "Changing the inventory valuation method (FIFO / weighted average)",
      ("POST /api/inventory/policy/{fy}/approve", "POST /api/inventory/policy/{fy}/reject"), ("inventory", "approve"), maker="proposed the change",
      levels="inv_method", extra="only from the first day of a financial year with no movements yet; revaluation journal and policy note"),
    # ------------------------------------------------------------------ fleet (v4.30)
    A("fleet_ticket", "field", "Work tickets (trips)", ("POST /api/fleet/tickets/{tid}/approve", "POST /api/fleet/tickets/{tid}/reject"),
      ("fleet", "approve"), maker="asked for the trip", levels="fleet_ticket",
      extra="the vehicle must be active and not out; the driver's licence valid on the day"),
    A("fleet_allocation", "finance", "Vehicle costs charged per km (monthly)", ("POST /api/fleet/allocations/{rid}/approve",), ("fleet", "approve"),
      maker="prepared the allocation", levels="fleet_allocation", extra="reversed by someone other than the approver"),
    A("fleet_alloc_reverse", "finance", "Reversing a month's vehicle cost allocation", ("POST /api/fleet/allocations/{rid}/reverse",), ("fleet", "add"),
      why="undoes a posted allocation with a reason; never by the person who approved it; the ledger keeps both postings"),
    A("fleet_incident_close", "field", "Closing an accident or repair", ("POST /api/fleet/incidents/{iid}/close",), ("fleet", "add"),
      why="records the final cost, insurance recovery and days off the road; the vehicle goes back into service"),
    A("cash_entry_reverse", "treasury", "Reversing a cash book entry explained from the statement", ("POST /api/cash/entries/{eid}/reverse",),
      ("cash", "add"), extra="the flow also needs cash approve rights",
      why="undoes only an unmatched entry made here (charges, interest, suspense, other); the ledger keeps both postings"),
    # ------------------------------------------------------------------ people (v4.31)
    A("stat_rate", "people", "Statutory payroll rates (PAYE bands, relief, NSSF, SHIF, housing levy, NITA)",
      ("POST /api/people/payroll/rates/{rid}/approve", "POST /api/people/payroll/rates/{rid}/reject"), ("payroll", "approve"), maker="proposed the rate",
      levels="stat_rate", extra="dated: payroll uses the rate in force on each day of the month; never back-dated into an approved month"),
    A("hr_change", "people", "Changes of a member of staff's bank or personal details",
      ("POST /api/people/changes/{ref}/approve", "POST /api/people/changes/{ref}/reject"), ("hr", "approve"), maker="asked for the change",
      levels="hr_change", extra="the approver also needs HR edit rights and is never the staff member; an SMS goes to the phone on record"),
    A("leave", "people", "Leave", ("POST /api/people/leave/{rid}/approve", "POST /api/people/leave/{rid}/reject"), ("hr", "approve"),
      maker="asked for the leave", levels="leave", extra="the relief officer is not away the same days; a department below its minimum staffing is warned"),
    A("leave_cancel", "people", "Cancelling leave (HR)", ("POST /api/people/leave/{rid}/cancel",), ("hr", "add"),
      why="the days go back to the balance; unpaid days come out of an open payroll only (an approved month is refunded as arrears)"),
    A("payroll", "people", "Monthly payroll", ("POST /api/people/payroll/runs/{rid}/approve",), ("payroll", "approve"), maker="prepared the payroll",
      levels="payroll", extra="refused while a slip is below the net-pay floor; posts the journal by department and recovers staff loans; locks the month"),
    A("payroll_cancel", "people", "Cancelling a draft payroll", ("POST /api/people/payroll/runs/{rid}/cancel",), ("payroll", "add"),
      why="only a draft, which nothing has used; an approved payroll is corrected in the next month"),
    A("payslip_release", "people", "Sending the payslips", ("POST /api/people/payroll/runs/{rid}/release",), ("payroll", "add"),
      why="only after the payroll is approved, once; the payslips go to the staff app and by email"),
    # ------------------------------------------------------------------ operations (v4.31)
    A("wo_close", "field", "Closing a work order (job card)", ("POST /api/ops/jobs/{ref}/close",), ("operations", "add"), maker="did the work",
      extra="the cost stays on the asset and its fixed-asset maintenance history; a PM plan restarts from the asset's run hours"),
    A("wo_cancel", "field", "Cancelling a work order", ("POST /api/ops/jobs/{ref}/cancel",), ("operations", "add"),
      why="with a reason, and only while no spares were issued to it"),
    A("ops_compliance_close", "field", "Closing a water-quality or effluent exceedance", ("POST /api/ops/compliance/{cid}/close",), ("operations", "add"),
      why="needs the corrective action written down (what was done and the re-sample); the alert stays open until then"),
    A("exh_close", "field", "Closing an exhauster trip", ("POST /api/ops/exhauster/{ref}/close",), ("operations", "add"),
      why="only with a discharge record at a treatment works (GPS and photo); restarts the tank's reminder clock"),
    A("gate_withdraw", "governance", "Withdrawing a phase-gate sign-off", ("POST /api/admin/phase-gates/{phase}/withdraw",), ("phase_gates", "approve"),
      why="with a reason; the gate's live test keeps running and the owner signs again when it passes"),
    A("exh_cancel", "field", "Cancelling an exhauster booking", ("POST /api/ops/exhauster/{ref}/cancel",), ("operations", "add"),
      why="only before payment; a paid job goes through the invoice cancellation and a refund"),
)

BY_KEY = {a.key: a for a in APPROVALS}

# routes that look like approvals but are not staff approvals (customer one-time-code checks on the portal and tracking page)
NOT_APPROVALS = ("POST /api/portal/accounts/link/verify", "POST /api/portal/auth/login/verify", "POST /api/portal/auth/verify",
                 "POST /api/public/crm/track/verify")
