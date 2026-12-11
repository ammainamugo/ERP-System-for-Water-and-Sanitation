"""CRM settings and the starter configuration (loaded once; everything is editable under CRM → Settings).

Resolution targets come from the NAIVAWASCO Service Charter; WASREB's 14-business-day ceiling caps every target."""
import json

from .. import db
from ..cis.common import save_setting, setting

DEFAULTS = {
    "attachment_slots": 3, "max_file_mb": 10, "quiet_from": 21, "quiet_to": 7, "throttle_per_day": 3, "ussd_code": "*xxx#",
    "portal_link": "", "reopen_days": 7, "autoclose_days": 7, "dup_days": 14, "unassigned_mins": 60, "warn_pct": 75,
    "next_update_hours": 48, "wasreb_ceiling_days": 14, "missed_target_credit": False, "retention_days": 90,
    "first_response": {"P1": 60, "P2": 240, "P3": 720, "P4": 720},
    "trusted_channels": ["CALL", "FIELD"],      # P1 tickets from these skip Validated
    "reread_categories": ["BIL-READ", "BIL-HIGH", "BIL-EST"],   # billing disputes: Billing sends a re-read automatically (v4.1)
}
CHANNELS = {"WALK_IN": "Walk-in", "CALL": "Call centre", "FIELD": "Staff app (field)", "PORTAL": "Customer web portal", "APP": "Customer app",
            "USSD": "USSD", "WHATSAPP": "WhatsApp", "SMS": "SMS short code", "EMAIL": "Email", "LETTER": "Letter",
            "SYSTEM": "System (raised automatically)"}
SPOKEN = ("WALK_IN", "CALL", "FIELD")      # "customer query or complaint (call, walk-in)": 12 h; written channels: 3 days
PRIORITIES = {"P1": "P1 Critical", "P2": "P2 High", "P3": "P3 Medium", "P4": "P4 Low"}
STATUSES = {"NEW": "Received", "VALIDATED": "Received", "ASSIGNED": "Being handled", "IN_PROGRESS": "Being worked on",
            "AWAITING_CUSTOMER": "We need something from you", "AWAITING_THIRD_PARTY": "Waiting on a third party",
            "RESOLVED": "Resolved", "CLOSED": "Closed", "CANCELLED": "Not taken forward"}
OPEN = ("NEW", "VALIDATED", "ASSIGNED", "IN_PROGRESS", "AWAITING_CUSTOMER", "AWAITING_THIRD_PARTY")
PAUSED = ("AWAITING_CUSTOMER", "AWAITING_THIRD_PARTY")
RESOLUTION_CODES = {"FIXED": "Fixed / repaired", "FIRST_CONTACT": "Resolved at first contact", "EXPLAINED": "Explained to the customer",
                    "ADJUSTED": "Bill adjusted", "SERVICE_DONE": "Service request carried out", "NO_FAULT": "No fault found",
                    "NOT_UTILITY": "Not the utility's responsibility", "REFERRED": "Referred elsewhere"}
PENDING_REASONS = {"AWAITING_CUSTOMER": {"INFO": "Information needed", "ACCESS": "Access to the premises", "PAYMENT": "Payment needed",
                                         "DOCUMENT": "Document needed"},
                   "AWAITING_THIRD_PARTY": {"POLICE": "Police abstract", "KPLC": "Power (KPLC)", "CONTRACTOR": "Contractor",
                                            "COUNTY": "County / road authority"}}
CANCEL_REASONS = {"DUPLICATE": "Duplicate (merged)", "INVALID": "Invalid / false report", "WITHDRAWN": "Withdrawn by the customer",
                  "NOT_UTILITY": "Not for the utility"}
TASK_KINDS = {"INSPECT": "Inspect", "REPAIR": "Repair", "RECONNECT": "Reconnect", "VERIFY_PAYMENT": "Verify payment", "ADJUST_BILL": "Adjust bill",
              "CALL_CUSTOMER": "Call the customer", "READ_METER": "Read / test meter", "OTHER": "Other"}
DOC_TYPES = {"PHOTO": "Photo", "RECEIPT": "Receipt", "ID": "ID copy", "APPROVAL_LETTER": "Approval letter", "POLICE_ABSTRACT": "Police abstract",
             "OTHER": "Other"}

SLA_POLICIES = [
    # code, name, minutes, clock, no_breach, source
    ("C12H", "Customer query or complaint (call, walk-in)", 720, "H24", False, "Service charter: 12 hours"),
    ("F3D", "Formal request (letter, email, portal, app)", 4320, "CALENDAR", False, "Service charter: within 3 days"),
    ("B36", "Burst: pipes under 100 mm (4\")", 2160, "H24", False, "Service charter: within 36 hours"),
    ("B72", "Burst: pipes 100–250 mm (4\"–10\")", 4320, "H24", False, "Service charter: within 72 hours"),
    ("RC24", "Reconnection, water or sewer (after payment)", 1440, "H24", False, "Service charter: 24 hours after payment"),
    ("NW4D", "New water connection", 5760, "CALENDAR", False, "Service charter: within 4 days after application"),
    ("NS10D", "New sewer connection", 14400, "CALENDAR", False, "Service charter: within 10 days after application"),
    ("CPLX", "Complex complaint (marked at validation)", 3780, "BUSINESS", False, "7 working days (within WASREB's 14 business days)"),
    ("REV", "Stage 2 internal review", 5400, "BUSINESS", False, "10 working days (Ofwat / CCW model)"),
    ("ENQ", "Enquiry, compliment, suggestion", 4320, "CALENDAR", True, "Tracked, never breached"),
]

DEPARTMENTS = [("CUSTOMER_CARE", "Customer care"), ("BILLING", "Billing"), ("TECHNICAL", "Technical: water distribution"),
               ("METER", "Meter management"), ("SEWER", "Sewer services"), ("COMMERCIAL", "Commercial: connections"),
               ("ADMIN", "Administration / CRM manager")]

S_BURST_S = [{"key": "VALIDATE", "name": "Validate", "public": "Received", "limit": 30}, {"key": "DISPATCH", "name": "Dispatch crew", "public": "Technician assigned", "limit": 120},
             {"key": "ASSESS", "name": "Travel and assess on site", "public": "Officer on the way", "limit": 240}, {"key": "REPAIR", "name": "Repair", "public": "Repair under way", "limit": 1440},
             {"key": "TEST", "name": "Test and restore supply", "public": "Restoring supply", "limit": 240}, {"key": "REINSTATE", "name": "Reinstate and close out", "public": "Finishing", "limit": 90}]
S_BURST_L = [{"key": "VALIDATE", "name": "Validate", "public": "Received", "limit": 60}, {"key": "DISPATCH", "name": "Dispatch crew", "public": "Technician assigned", "limit": 180},
             {"key": "ASSESS", "name": "Travel and assess on site", "public": "Officer on the way", "limit": 360}, {"key": "REPAIR", "name": "Repair", "public": "Repair under way", "limit": 2880},
             {"key": "TEST", "name": "Test and restore supply", "public": "Restoring supply", "limit": 480}, {"key": "REINSTATE", "name": "Reinstate and close out", "public": "Finishing", "limit": 360}]
S_RECON = [{"key": "VERIFY", "name": "Verify payment", "public": "Checking your payment", "limit": 120}, {"key": "DISPATCH", "name": "Dispatch", "public": "Technician assigned", "limit": 240},
           {"key": "RECONNECT", "name": "Reconnect", "public": "Reconnecting", "limit": 960}, {"key": "CONFIRM", "name": "Confirm with the customer", "public": "Confirming", "limit": 120}]
S_BILL = [{"key": "VALIDATE", "name": "Validate", "public": "Received", "limit": 60}, {"key": "INVESTIGATE", "name": "Investigate (readings, payments)", "public": "Being checked", "limit": 1440},
          {"key": "DECIDE", "name": "Decide / adjust", "public": "Decision being made", "limit": 1440}, {"key": "INFORM", "name": "Inform the customer", "public": "Finishing", "limit": 360}]

F_PAY = [{"key": "payment_ref", "label": "M-Pesa / bank reference", "type": "text", "required": True},
         {"key": "amount", "label": "Amount paid", "type": "number", "required": True}, {"key": "date_paid", "label": "Date paid", "type": "date", "required": True}]

# code, name, public name, priority, dept, sla, dispatch, restricted, required docs, fields, stages, auto events, service kind, icon
CATEGORIES = {
    ("BIL", "Billing", "Bill query"): [
        ("BIL-HIGH", "High bill", "High bill", "P3", "BILLING", "CHANNEL", False, [], [], S_BILL, [], None, "bill"),
        ("BIL-EST", "Estimated bill", "Estimated bill", "P3", "BILLING", "CHANNEL", False, [], [], S_BILL, [], None, "bill"),
        ("BIL-READ", "Wrong reading", "Wrong meter reading", "P3", "BILLING", "F3D", True, [], [{"key": "reading_seen", "label": "Reading on the meter now", "type": "number", "required": False}], S_BILL, [], None, "meter"),
        ("BIL-TARIFF", "Wrong tariff", "Wrong tariff", "P3", "BILLING", "F3D", False, [], [], S_BILL, [], None, "bill"),
        ("BIL-NOTREFL", "Payment not reflected", "Payment not reflected", "P3", "BILLING", "CHANNEL", False, [], F_PAY, [], ["PaymentReceived"], None, "payment"),
        ("BIL-WRONGACC", "Paid to wrong account", "Paid to the wrong account", "P3", "BILLING", "CHANNEL", False, ["RECEIPT"],
         F_PAY + [{"key": "wrong_account", "label": "Account paid to", "type": "text", "required": True}], [], [], None, "payment"),
        ("BIL-RECEIPT", "Wrong receipting", "Wrong receipt", "P3", "BILLING", "CHANNEL", False, [], F_PAY, [], [], None, "payment"),
        ("BIL-REFUND", "Refund / deposit", "Refund or deposit", "P3", "BILLING", "F3D", False, [], [], [], [], None, "bill"),
        ("BIL-ARREARS", "Disputed arrears", "Billing query", "P3", "BILLING", "F3D", False, [], [], S_BILL, [], None, "bill"),
    ],
    ("TEC", "Technical: water", "Water supply"): [
        ("TEC-NOWATER", "No water", "No water", "P2", "TECHNICAL", "CHANNEL", True, [], [], [], ["AccountReconnected"], None, "tap"),
        ("TEC-PRESSURE", "Low pressure", "Low pressure", "P3", "TECHNICAL", "CHANNEL", True, [], [], [], [], None, "tap"),
        ("TEC-BURST-S", "Burst / leak on main, under 100 mm", "Leak or burst", "P2", "TECHNICAL", "B36", True, ["PHOTO"],
         [{"key": "size", "label": "Size", "type": "select", "options": ["small", "medium", "large"], "required": False}], S_BURST_S, [], None, "leak"),
        ("TEC-BURST-L", "Burst on main, 100–250 mm", "Major burst", "P1", "TECHNICAL", "B72", True, ["PHOTO"], [], S_BURST_L, [], None, "leak"),
        ("TEC-LEAK-BM", "Leak before the meter", "Leak before the meter", "P2", "TECHNICAL", "B36", True, [], [], [], [], None, "leak"),
        ("TEC-QUALITY", "Dirty or discoloured water", "Water quality", "P1", "TECHNICAL", "C12H", True, [], [], [], [], None, "drop"),
        ("TEC-ILLEGAL", "Illegal connection report", "Illegal connection", "P3", "TECHNICAL", "F3D", True, [], [], [], [], None, "alert"),
    ],
    ("SEW", "Technical: sewer", "Sewer"): [
        ("SEW-BLOCK", "Sewer blockage", "Sewer blockage", "P2", "SEWER", "CHANNEL", True, [], [], [], [], None, "sewer"),
        ("SEW-OVERFLOW", "Sewer overflow", "Sewer overflow", "P1", "SEWER", "C12H", True, ["PHOTO"], [], [], [], None, "sewer"),
        ("SEW-MANHOLE", "Manhole cover missing", "Missing manhole cover", "P1", "SEWER", "C12H", True, [], [], [], [], None, "alert"),
    ],
    ("MTR", "Meter", "Meter problem"): [
        ("MTR-STUCK", "Meter stuck", "Meter not moving", "P3", "METER", "F3D", True, [], [], [], [], None, "meter"),
        ("MTR-THEFT", "Meter loss / theft", "Meter stolen", "P3", "METER", "F3D", True, ["POLICE_ABSTRACT"],
         [{"key": "ob_number", "label": "Police OB number", "type": "text", "required": True}], [], [], None, "meter"),
        ("MTR-DAMAGED", "Meter damaged", "Meter damaged", "P3", "METER", "F3D", True, ["PHOTO"], [], [], [], None, "meter"),
        ("MTR-NONE", "No meter present", "No meter", "P3", "METER", "F3D", True, [], [], [], [], None, "meter"),
        ("MTR-RELOC", "Meter relocation", "Move my meter", "P4", "METER", "F3D", True, [], [], [], [], None, "meter"),
    ],
    ("CON", "Connections", "Connection"): [
        ("CON-DISC-PAID", "Disconnected but paid", "Disconnected after paying", "P2", "COMMERCIAL", "RC24", True, [], F_PAY, S_RECON, ["AccountReconnected"], None, "plug"),
        ("CON-PAID-NOTCONN", "Paid but not connected", "Paid, not connected", "P2", "COMMERCIAL", "NW4D", True, [], [], [], ["AccountReconnected"], None, "plug"),
        ("CON-RECON", "Reconnection request", "Reconnection", "P2", "COMMERCIAL", "RC24", True, [], [], S_RECON, ["AccountReconnected"], None, "plug"),
        ("CON-NEW-FU", "New connection follow-up", "New connection", "P3", "COMMERCIAL", "NW4D", False, [], [{"key": "application_ref", "label": "Application reference (NC…)", "type": "text", "required": False}], [], [], None, "plug"),
    ],
    ("ADM", "Administrative", "Account"): [
        ("ADM-DETAILS", "Change of account details", "Change my details", "P4", "CUSTOMER_CARE", "F3D", False, ["APPROVAL_LETTER", "ID"], [], [], [], "DETAILS_UPDATE", "user"),
        ("ADM-CLOSE", "Close of account", "Close my account", "P4", "CUSTOMER_CARE", "F3D", False, ["ID"], [], [], [], "CLOSURE", "user"),
        ("ADM-OWNER", "Transfer of ownership", "Transfer of ownership", "P4", "CUSTOMER_CARE", "F3D", False, ["ID"], [], [], [], "OWNERSHIP", "user"),
        ("ADM-OTHER", "Administrative, other", "Account query", "P4", "CUSTOMER_CARE", "CHANNEL", False, [], [], [], [], None, "user"),
    ],
    ("STF", "Staff conduct", "Staff conduct"): [
        ("STF-RUDE", "Rude staff", "Staff conduct", "P2", "ADMIN", "F3D", False, [], [{"key": "staff_name", "label": "Staff member (name or username)", "type": "text", "required": False}], [], [], None, "shield"),
        ("STF-BRIBE", "Solicitation / bribery", "Staff conduct", "P1", "ADMIN", "F3D", False, [], [{"key": "staff_name", "label": "Staff member (name or username)", "type": "text", "required": False}], [], [], None, "shield"),
        ("STF-IMPERSON", "Staff impersonation", "Staff conduct", "P1", "ADMIN", "F3D", False, [], [], [], [], None, "shield"),
    ],
    ("ENQ", "Enquiry / compliment", "Enquiry"): [
        ("ENQ-GENERAL", "General enquiry", "Enquiry", "P4", "CUSTOMER_CARE", "ENQ", False, [], [], [], [], None, "info"),
        ("ENQ-COMPLIMENT", "Compliment", "Compliment", "P4", "CUSTOMER_CARE", "ENQ", False, [], [], [], [], None, "star"),
        ("ENQ-SUGGEST", "Suggestion", "Suggestion", "P4", "CUSTOMER_CARE", "ENQ", False, [], [], [], [], None, "info"),
    ],
}
RESTRICTED_PARENTS = ("STF",)
ESCALATION = [  # level, trigger, value, recipient, actions
    (0, "PCT", 75, "ASSIGNEE", ["NOTIFY"]),
    (1, "PCT", 100, "SUPERVISOR", ["NOTIFY"]),
    (1, "UNASSIGNED_MINS", 60, "SUPERVISOR", ["NOTIFY"]),
    (2, "PCT", 150, "DEPT_MANAGER", ["NOTIFY"]),
    (2, "REOPENED", 2, "DEPT_MANAGER", ["NOTIFY"]),
    (3, "PCT", 200, "CRM_MANAGER", ["NOTIFY", "RAISE_PRIORITY"]),
    (3, "P1_BREACH", None, "CRM_MANAGER", ["NOTIFY"]),
    (3, "LOW_CSAT", 2, "CRM_MANAGER", ["NOTIFY"]),
    (4, "AGE_BUSINESS_DAYS", 14, "MD", ["NOTIFY"]),
]
TEMPLATES = {
    "CREATED": ("Dear {first_name}, your complaint {ref} ({short_category}) has been received. Expected resolution by {due_date}. Track: dial {ussd} or {portal_link}",
                "Mpendwa {first_name}, malalamiko yako {ref} ({short_category}) yamepokelewa. Yatashughulikiwa kufikia {due_date}. Fuatilia: piga {ussd} au {portal_link}"),
    "ASSIGNED": ("{ref}: our officer {officer_first_name} will handle your {short_category}. Expected by {due_date}.",
                 "{ref}: afisa wetu {officer_first_name} atashughulikia {short_category}. Inatarajiwa kufikia {due_date}."),
    "VISIT": ("{ref}: our officer {officer_first_name} ({officer_phone_masked}) is on the way to {location}.",
              "{ref}: afisa wetu {officer_first_name} ({officer_phone_masked}) yuko njiani kuja {location}."),
    "INFO_NEEDED": ("{ref}: we need {what}. Reply on WhatsApp or SMS with {ref}, upload at {portal_link} or visit any office.",
                    "{ref}: tunahitaji {what}. Jibu kwa WhatsApp au SMS ukitaja {ref}, pakia kwenye {portal_link} au tembelea ofisi yoyote."),
    "EXTENDED": ("{ref}: resolution needs more time because {reason_public}. New expected date {new_due}. Sorry for the delay.",
                 "{ref}: tunahitaji muda zaidi kwa sababu {reason_public}. Tarehe mpya {new_due}. Samahani kwa kuchelewa."),
    "UPDATE": ("{ref}: we are still working on your {short_category}. Expected by {due_date}.",
               "{ref}: bado tunashughulikia {short_category}. Inatarajiwa kufikia {due_date}."),
    "RESOLVED": ("{ref} is resolved: {resolution_public}. Not fixed? Reply NO {ref} within 7 days to reopen.",
                 "{ref} imetatuliwa: {resolution_public}. Haijatatuliwa? Jibu NO {ref} ndani ya siku 7."),
    "SURVEY": ("How did we handle {ref}? Reply {ref} 1-5 (5 = excellent).", "Tulishughulikiaje {ref}? Jibu {ref} 1-5 (5 = bora kabisa)."),
    "CLOSED": ("{ref} is now closed. Thank you.", "{ref} imefungwa. Asante."),
    "REOPENED": ("{ref} has been reopened. We will update you.", "{ref} imefunguliwa tena. Tutakujulisha."),
    "OUTAGE_LINKED": ("{ref}: your area has a known {outage_type}. Expected restoration {eta}. We will update you.",
                      "{ref}: eneo lako lina {outage_type}. Huduma inatarajiwa kurejea {eta}. Tutakujulisha."),
    "REVIEW_OUTCOME": ("{ref}: our review is complete: {resolution_public}. Still not satisfied? You may escalate to WASREB (www.wasreb.go.ke).",
                       "{ref}: ukaguzi umekamilika: {resolution_public}. Bado hujaridhika? Unaweza kuwasilisha WASREB (www.wasreb.go.ke)."),
}


def settings() -> dict:
    s = setting("crm") or {}
    return {**DEFAULTS, **{k: v for k, v in s.items() if k != "calendar"}, "calendar": s.get("calendar")}


def save_settings(body: dict, by: str) -> dict:
    s = setting("crm") or {}
    for k in list(DEFAULTS) + ["calendar"]:
        if k in body:
            s[k] = body[k]
    if int(s.get("autoclose_days", 7)) < 1 or int(s.get("reopen_days", 7)) < 1:
        raise ValueError("Days must be at least 1")
    save_setting("crm", s, by)
    return settings()


def seed():
    """Load the starter configuration once (kept as edited afterwards)."""
    if db.fetch_one("SELECT 1 FROM crm.category LIMIT 1"):
        return
    with db.connect() as c:
        for code, name in DEPARTMENTS:
            c.execute("INSERT INTO crm.department (code, name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (code, name))
        for code, name, mins, clock, nb, src in SLA_POLICIES:
            c.execute("INSERT INTO crm.sla_policy (code, name, resolution_mins, clock, no_breach, source) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                      (code, name, mins, clock, nb, src))
        sort = 0
        for (pcode, pname, ppub), subs in CATEGORIES.items():
            sort += 10
            pid = c.execute("""INSERT INTO crm.category (code, name, public_name, sort, restricted) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                            (pcode, pname, ppub, sort, pcode in RESTRICTED_PARENTS)).fetchone()[0]
            for i, (code, name, pub, prio, dept, sla, disp, docs, fields, stages, auto, svc, icon) in enumerate(subs):
                c.execute("""INSERT INTO crm.category (code, name, parent_id, public_name, default_priority, default_dept, sla_code, requires_dispatch,
                             restricted, required_docs, fields, stages, auto_events, service_kind, icon, sort)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                          (code, name, pid, pub, prio, dept, sla, disp, pcode in RESTRICTED_PARENTS, docs, json.dumps(fields), json.dumps(stages),
                           auto, svc, icon, sort + i))
        rules = [(10, "BIL", "DEPT", "BILLING"), (20, "TEC", "DEPT", "TECHNICAL"), (30, "SEW", "DEPT", "SEWER"), (40, "MTR", "DEPT", "METER"),
                 (50, "CON", "DEPT", "COMMERCIAL"), (60, "ADM", "DEPT", "CUSTOMER_CARE"), (70, "STF", "DEPT", "ADMIN"), (80, "ENQ", "DEPT", "CUSTOMER_CARE")]
        for sort_, cat, tt, target in rules:
            c.execute("INSERT INTO crm.routing_rule (sort, category_code, target_type, target, method) VALUES (%s,%s,%s,%s,'LEAST_LOADED')",
                      (sort_, cat, tt, target))
        for level, trig, val, rec, acts in ESCALATION:
            c.execute("INSERT INTO crm.escalation_rule (level, trigger_type, trigger_value, recipient, actions) VALUES (%s,%s,%s,%s,%s)",
                      (level, trig, val, rec, acts))
        for ev, (en, sw) in TEMPLATES.items():
            for lang, body in (("en", en), ("sw", sw)):
                c.execute("INSERT INTO crm.template (event, channel, language, body) VALUES (%s,'SMS',%s,%s) ON CONFLICT DO NOTHING", (ev, lang, body))
