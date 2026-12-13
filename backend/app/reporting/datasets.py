"""The datasets the report builder works on. Each is a fixed query with named, typed fields; a report picks fields, filters,
groups and totals from these names only (never raw SQL), and is allowed only to people with the dataset's right — the same right
that opens the module's own screens. Sensitive columns (bank accounts, ID numbers, passwords, tokens) are simply not in any dataset.

Field types: text, number, money, date, bool. Date fields group by day, month, quarter (financial) or year.
"""
from __future__ import annotations

T, N, M, D, B = "text", "number", "money", "date", "bool"

DATASETS: dict[str, dict] = {
    "accounts": {"label": "Customer accounts", "right": "cis_accounts", "path": "/cis/accounts/{acc_no}", "sql": """
        SELECT acc_no, name, status, zone, scheme, route, category, service, meter_status, meter_size, created_on, closed_on
        FROM cis_accounts""",
        "fields": {"acc_no": ("Account", T), "name": ("Name", T), "status": ("Status", T), "zone": ("Zone", T), "scheme": ("Scheme", T),
                   "route": ("Route", T), "category": ("Category", T), "service": ("Service", T), "meter_status": ("Meter status", T),
                   "meter_size": ("Meter size", T), "created_on": ("Opened", D), "closed_on": ("Closed", D)}},
    "invoices": {"label": "Bills and invoices (water)", "right": "cis_invoices", "path": "/cis/accounts/{acc_no}", "sql": """
        SELECT i.invoice_no, i.acc_no, i.customer, i.period, i.inv_date, i.kind, i.series, i.status, i.amount, i.m3, a.zone, a.scheme, a.category
        FROM cis_invoices i LEFT JOIN cis_accounts a ON a.acc_no=i.acc_no""",
        "fields": {"invoice_no": ("Invoice", T), "acc_no": ("Account", T), "customer": ("Customer", T), "period": ("Billing month", D),
                   "inv_date": ("Invoice date", D), "kind": ("Kind", T), "series": ("Series", T), "status": ("Status", T), "amount": ("Amount", M),
                   "m3": ("m³", N), "zone": ("Zone", T), "scheme": ("Scheme", T), "category": ("Category", T)}},
    "payments": {"label": "Customer payments (collections)", "right": "payments", "path": "/cis/accounts/{acc_no}", "sql": """
        SELECT p.receipt_no, p.acc_no, p.payer, p.method, p.channel, (p.paid_at AT TIME ZONE 'Africa/Nairobi')::date paid_on, p.status, p.amount,
               p.received_by, a.zone, a.scheme
        FROM cis_payments p LEFT JOIN cis_accounts a ON a.acc_no=p.acc_no""",
        "fields": {"receipt_no": ("Receipt", T), "acc_no": ("Account", T), "payer": ("Payer", T), "method": ("Method", T), "channel": ("Channel", T),
                   "paid_on": ("Paid on", D), "status": ("Status", T), "amount": ("Amount", M), "received_by": ("Received by", T),
                   "zone": ("Zone", T), "scheme": ("Scheme", T)}},
    "readings": {"label": "Meter readings", "right": "cis_readings", "path": "/cis/accounts/{acc_no}", "sql": """
        SELECT r.period, r.acc_no, r.reader, r.source, r.status, r.exception_code, r.consumption, r.billed_m3, r.rdg_date, a.zone, a.route
        FROM cis_readings r LEFT JOIN cis_accounts a ON a.acc_no=r.acc_no""",
        "fields": {"period": ("Month", D), "acc_no": ("Account", T), "reader": ("Reader", T), "source": ("Source", T), "status": ("Status", T),
                   "exception_code": ("Exception", T), "consumption": ("Consumption m³", N), "billed_m3": ("Billed m³", N), "rdg_date": ("Read on", D),
                   "zone": ("Zone", T), "route": ("Route", T)}},
    "tickets": {"label": "Customer care tickets", "right": "crm_tickets", "path": "/crm/tickets/{ref}", "sql": """
        SELECT t.ref, t.acc_no, t.channel, c.name category, s.name subcategory, t.priority, t.status, t.dept, t.assigned_to, t.zone,
               (t.created_at AT TIME ZONE 'Africa/Nairobi')::date opened_on, t.breached, t.resolution_mins
        FROM crm.ticket t LEFT JOIN crm.category s ON s.id=t.subcategory_id LEFT JOIN crm.category c ON c.id=t.category_id""",
        "fields": {"ref": ("Ticket", T), "acc_no": ("Account", T), "channel": ("Channel", T), "category": ("Category", T), "subcategory": ("Sub-category", T),
                   "priority": ("Priority", T), "status": ("Status", T), "dept": ("Department", T), "assigned_to": ("Assigned to", T), "zone": ("Zone", T),
                   "opened_on": ("Opened", D), "breached": ("SLA breached", B), "resolution_mins": ("Minutes to resolve", N)}},
    "ledger": {"label": "General ledger lines", "right": "gl", "path": "/finance/ledger?account={account_no}", "sql": """
        SELECT p.posting_date, p.period, p.source, p.event_type, l.account_no, a.name account_name, a.class account_class, l.debit, l.credit,
               l.debit - l.credit net, l.scheme, l.zone, l.department, l.fund, l.project, l.dim6 vehicle
        FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no""",
        "fields": {"posting_date": ("Date", D), "period": ("Month", D), "source": ("Source", T), "event_type": ("Event", T), "account_no": ("Account", T),
                   "account_name": ("Account name", T), "account_class": ("Class", T), "debit": ("Debit", M), "credit": ("Credit", M), "net": ("Debit − credit", M),
                   "scheme": ("Scheme", T), "zone": ("Zone", T), "department": ("Department", T), "fund": ("Fund", T), "project": ("Project", T),
                   "vehicle": ("Vehicle", T)}},
    "supplier_invoices": {"label": "Supplier invoices", "right": "payables", "path": "/finance/payables", "sql": """
        SELECT i.inv_no, s.name supplier, s.category supplier_category, i.kind, i.inv_date, i.due_date, i.status, i.etims_status, i.total, i.paid,
               i.total - i.paid balance, i.vat, i.wht
        FROM ap_invoices i JOIN ap_suppliers s ON s.id=i.supplier_id""",
        "fields": {"inv_no": ("Invoice", T), "supplier": ("Supplier", T), "supplier_category": ("Supplier category", T), "kind": ("Kind", T),
                   "inv_date": ("Invoice date", D), "due_date": ("Due", D), "status": ("Status", T), "etims_status": ("eTIMS", T), "total": ("Total", M),
                   "paid": ("Paid", M), "balance": ("Balance", M), "vat": ("VAT", M), "wht": ("Withholding tax", M)}},
    "orders": {"label": "Purchase orders", "right": "procurement", "path": "/finance/payables", "sql": """
        SELECT o.po_no, s.name supplier, o.order_kind, o.order_date, o.deliver_by, o.status, o.total, o.fy
        FROM ap_orders o JOIN ap_suppliers s ON s.id=o.supplier_id""",
        "fields": {"po_no": ("Order", T), "supplier": ("Supplier", T), "order_kind": ("Kind", T), "order_date": ("Ordered", D), "deliver_by": ("Deliver by", D),
                   "status": ("Status", T), "total": ("Total", M), "fy": ("Financial year", N)}},
    "cash_book": {"label": "Cash book", "right": "cash", "path": "/finance/cash", "sql": """
        SELECT b.entry_no, a.name account, b.entry_date, b.kind, b.amount, b.counterparty, b.source, b.status, b.matched
        FROM cash_book b JOIN cash_accounts a ON a.id=b.account_id""",
        "fields": {"entry_no": ("Entry", T), "account": ("Bank / cash account", T), "entry_date": ("Date", D), "kind": ("Kind", T), "amount": ("Amount", M),
                   "counterparty": ("Counterparty", T), "source": ("Source", T), "status": ("Status", T), "matched": ("Matched", B)}},
    "fixed_assets": {"label": "Fixed assets", "right": "fixed_assets", "path": "/finance/assets", "sql": """
        SELECT asset_no, name, class_code, department, zone, scheme, location_code, custodian, acquired_on, status, condition FROM fa_assets WHERE NOT is_group""",
        "fields": {"asset_no": ("Asset", T), "name": ("Name", T), "class_code": ("Class", T), "department": ("Department", T), "zone": ("Zone", T),
                   "scheme": ("Scheme", T), "location_code": ("Location", T), "custodian": ("Custodian", T), "acquired_on": ("Acquired", D),
                   "status": ("Status", T), "condition": ("Condition", T)}},
    "staff": {"label": "Staff", "right": "hr", "path": "/people?tab=staff", "sql": """
        SELECT e.staff_no, e.full_name, e.department, e.grade, p.title position, e.status, e.gender, e.contract_type, e.hire_date, e.exit_date, e.basic_pay
        FROM hr_employees e LEFT JOIN hr_positions p ON p.id=e.position_id""",
        "fields": {"staff_no": ("Staff no", T), "full_name": ("Name", T), "department": ("Department", T), "grade": ("Grade", T), "position": ("Position", T),
                   "status": ("Status", T), "gender": ("Gender", T), "contract_type": ("Terms", T), "hire_date": ("Hired", D), "exit_date": ("Exit", D),
                   "basic_pay": ("Basic pay", M)}},
    "payslips": {"label": "Payslips", "right": "payroll", "path": "/people?tab=payroll", "sql": """
        SELECT r.period, r.run_no, r.status run_status, e.staff_no, e.full_name, e.department, s.gross, s.nssf, s.shif, s.ahl, s.paye, s.other_deductions, s.net,
               s.nssf_er + s.ahl_er employer_cost
        FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id JOIN hr_employees e ON e.id=s.employee_id WHERE r.status IN ('APPROVED','PAID')""",
        "fields": {"period": ("Month", D), "run_no": ("Payroll", T), "run_status": ("Payroll status", T), "staff_no": ("Staff no", T), "full_name": ("Name", T),
                   "department": ("Department", T), "gross": ("Gross", M), "nssf": ("NSSF", M), "shif": ("SHIF", M), "ahl": ("Housing levy", M),
                   "paye": ("PAYE", M), "other_deductions": ("Other deductions", M), "net": ("Net", M), "employer_cost": ("Employer NSSF + levy", M)}},
    "leave": {"label": "Leave", "right": "hr", "path": "/people?tab=leave", "sql": """
        SELECT l.no, e.full_name, e.department, t.name leave_type, l.starts_on, l.ends_on, l.days, l.status
        FROM leave_requests l JOIN hr_employees e ON e.id=l.employee_id JOIN leave_types t ON t.code=l.type""",
        "fields": {"no": ("Request", T), "full_name": ("Staff", T), "department": ("Department", T), "leave_type": ("Leave", T), "starts_on": ("From", D),
                   "ends_on": ("To", D), "days": ("Days", N), "status": ("Status", T)}},
    "plant_logs": {"label": "Daily plant logs", "right": "operations", "path": "/operations?tab=production", "sql": """
        SELECT w.name works, w.kind works_kind, w.zone, l.log_date, l.volume_m3, l.kwh, l.pump_hours, l.supply_hours, l.chemical_cost, l.logged_by
        FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works""",
        "fields": {"works": ("Works", T), "works_kind": ("Kind", T), "zone": ("Zone", T), "log_date": ("Day", D), "volume_m3": ("Volume m³", N), "kwh": ("kWh", N),
                   "pump_hours": ("Pump hours", N), "supply_hours": ("Hours of supply", N), "chemical_cost": ("Chemicals", M), "logged_by": ("Logged by", T)}},
    "quality": {"label": "Water and effluent tests", "right": "operations", "path": "/operations?tab=quality", "sql": """
        SELECT w.name works, p.name parameter, p.kind, (t.sampled_at AT TIME ZONE 'Africa/Nairobi')::date sampled_on, t.value, t.passed, t.point
        FROM ops_tests t JOIN ops_works w ON w.code=t.works JOIN ops_params p ON p.code=t.param""",
        "fields": {"works": ("Works", T), "parameter": ("Parameter", T), "kind": ("Water / effluent", T), "sampled_on": ("Sampled", D), "value": ("Result", N),
                   "passed": ("Within limit", B), "point": ("Point", T)}},
    "work_orders": {"label": "Work orders", "right": "operations", "path": "/operations?tab=maintenance&wo={no}", "sql": """
        SELECT w.no, w.kind, w.source, w.status, w.priority, a.code asset, a.kind asset_kind, a.zone, (w.opened_at AT TIME ZONE 'Africa/Nairobi')::date opened_on,
               (w.closed_at AT TIME ZONE 'Africa/Nairobi')::date closed_on, w.cost, w.assigned_to
        FROM ops_work_orders w LEFT JOIN ops_assets a ON a.id=w.asset_id""",
        "fields": {"no": ("Work order", T), "kind": ("Kind", T), "source": ("From", T), "status": ("Status", T), "priority": ("Priority", T), "asset": ("Asset", T),
                   "asset_kind": ("Asset kind", T), "zone": ("Zone", T), "opened_on": ("Opened", D), "closed_on": ("Closed", D), "cost": ("Cost", M),
                   "assigned_to": ("Assigned to", T)}},
    "exhauster_jobs": {"label": "Exhauster jobs", "right": "operations", "path": "/operations?tab=onsite&job={no}", "sql": """
        SELECT no, channel, status, (created_at AT TIME ZONE 'Africa/Nairobi')::date requested_on, tank_m3, trips, quote, driver FROM ops_exhauster_jobs""",
        "fields": {"no": ("Job", T), "channel": ("Channel", T), "status": ("Status", T), "requested_on": ("Requested", D), "tank_m3": ("Tank m³", N),
                   "trips": ("Loads", N), "quote": ("Quote", M), "driver": ("Driver", T)}},
    "fuel": {"label": "Fuel purchases", "right": "fleet", "path": "/fleet?tab=fuel", "sql": """
        SELECT v.reg_no vehicle, v.kind vehicle_kind, v.department, (f.at AT TIME ZONE 'Africa/Nairobi')::date bought_on, f.litres, f.amount, f.station, f.status, f.driver
        FROM fleet_fuel f JOIN fleet_vehicles v ON v.id=f.vehicle_id""",
        "fields": {"vehicle": ("Vehicle", T), "vehicle_kind": ("Kind", T), "department": ("Department", T), "bought_on": ("Date", D), "litres": ("Litres", N),
                   "amount": ("Amount", M), "station": ("Station", T), "status": ("Status", T), "driver": ("Driver", T)}},
}


def available(rights: dict | None) -> list[dict]:
    """The datasets a person may use (rights: {module: [actions]}; None = everything, for the system itself)."""
    return [{"key": k, "label": d["label"], "right": d["right"], "fields": [{"name": f, "label": l, "type": t} for f, (l, t) in d["fields"].items()]}
            for k, d in DATASETS.items() if rights is None or "view" in (rights.get(d["right"]) or [])]
