"""Collections & Disconnection Management (v4.2).

Debt collection and disconnection are one process, run on one record per account (the collection case) and one
order life cycle. The engine re-scores every account in arrears each night and after every payment, bill or CRM
event that touches it:

  ageing (FIFO)  ->  stage by days past due  ->  explainable scorecard (risk band)  ->  value tier
  ->  strategy (risk x value matrix)  ->  next action (bounded by holds, eligibility, capacity and contact hours)

Hard rules that protect the customer and the utility are checked twice: when a notice or an order is raised and
again by the field officer's phone at the meter (live balance, holds, permitted days and hours). Disputes and outages
come from CRM through CRM's published views (crm_api.*), never CRM's tables; CRM sees the collection position through
billing_api.collection_cases.
"""
import hashlib
import json
import logging
import math
import os
import secrets
import threading
import time
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, balances, need_user, next_ref, not_same, plain, setting
from .messaging import mpesa_configured, phone254, queue_sms, sms_configured

log = logging.getLogger("collections")
CONSUMER = "collections"

# ------------------------------------------------------------------------------------------------ policy
BUCKETS = ["CURRENT", "1-30", "31-60", "61-90", "91-180", "181-365", "365+"]
STAGES = {
    "PREVENT": "Prevent — not yet due", "EARLY": "Early — reminders", "ENGAGE": "Engage — contact and agree",
    "ENFORCE": "Enforce — notice and disconnection", "RECOVER": "Recover — disconnected / long overdue",
    "RESOLVE": "Resolve — legal, agency or write-off",
}
ACTIONS = {
    "NONE": "Nothing due", "SMS_REMINDER": "Reminder SMS", "SMS_OVERDUE": "Overdue SMS", "SMS_STK": "SMS + M-Pesa prompt",
    "CALL": "Call the customer", "VISIT": "Field visit", "FINAL_NOTICE": "Serve final notice", "AWAIT_NOTICE": "Notice running",
    "ORDER": "Order disconnection", "IN_FIELD": "Order in the field", "DISCONNECT": "Disconnect", "RECOVERY_CALL": "Recovery call (disconnected)",
    "METER_REMOVAL": "Meter removal order", "MONITOR_PLAN": "Monitor arrangement", "MONITOR_PTP": "Monitor promise",
    "HOLD": "On hold", "PROTECTED_REVIEW": "Protected customer — manager review", "LEGAL": "Legal / agency referral",
    "WRITE_OFF_REVIEW": "Write-off review", "RECONNECT": "Reconnect (SLA running)",
    "COLLECT_CONTACT": "Collect a mobile number (next reading round)",
}
AUTO_ACTIONS = {"SMS_REMINDER": "reminder", "SMS_OVERDUE": "overdue", "SMS_STK": "overdue"}
ENFORCEMENT = {"FINAL_NOTICE", "ORDER", "DISCONNECT", "METER_REMOVAL"}
DISPOSITIONS = {   # code: (label, right-party contact)
    "RPC_PTP": ("Spoke to customer — promised to pay", True), "RPC_ARRANGEMENT": ("Spoke to customer — arrangement agreed", True),
    "RPC_PAID": ("Spoke to customer — says already paid", True), "RPC_REFUSED": ("Spoke to customer — refused to pay", True),
    "RPC_DISPUTE": ("Spoke to customer — disputes the bill", True), "RPC_CALLBACK": ("Spoke to customer — call back later", True),
    "RPC_HARDSHIP": ("Spoke to customer — hardship declared", True), "THIRD_PARTY": ("Spoke to a third party (message left)", False),
    "NO_ANSWER": ("No answer", False), "SWITCHED_OFF": ("Phone off / unreachable", False), "WRONG_NUMBER": ("Wrong number", False),
    "NOT_AT_PREMISES": ("Visit — nobody at the premises", False), "SENT": ("Message sent", False),
}
REASONS = {
    "FORGOT": "Forgot / missed the date", "CASH_FLOW": "Temporary cash-flow problem", "UNEMPLOYED": "Lost job / income",
    "ILLNESS": "Illness or bereavement", "HIGH_BILL": "Bill higher than expected", "DISPUTE": "Disputes the bill",
    "TENANT": "Tenant / landlord issue", "BUSINESS_DOWN": "Business closed or slow", "SERVICE": "Unhappy with the service",
    "GOVT_BUDGET": "Waiting for government budget release", "WILL_NOT": "Able but unwilling to pay", "OTHER": "Other",
}
FIELD_OUTCOMES = {
    "DISCONNECTED": "Disconnected", "PAID_ON_SITE": "Customer showed payment (live balance checked)", "NO_ACCESS": "No access to the meter",
    "RESISTED": "Customer resisted / threats (police assistance needed)", "METER_NOT_FOUND": "Meter not found",
    "ALREADY_OFF": "Already disconnected", "DISPUTE_RAISED": "Customer raised a dispute on site", "PROTECTED_FOUND": "Vulnerable / protected occupant found",
    "UNSAFE": "Unsafe to work", "WRONG_ADDRESS": "Wrong address / account details",
}
METHODS = {   # how the supply was cut: the gazetted reconnection charge follows from it
    "VALVE_LOCKED": ("Valve locked at the meter", "RC_METER"), "METER_PLUGGED": ("Meter removed and plugged", "RC_METER"),
    "MAINS": ("Cut at the mains (ferrule)", "RC_MAINS"), "SEWER_PLUG": ("Sewer connection plugged", "RC_SEWER"),
}
CANCEL_CODES = {"PAID": "Paid", "ARRANGEMENT": "Arrangement agreed", "DISPUTE": "Dispute upheld / under review", "ERROR": "Raised in error",
                "PROTECTED": "Protected customer", "HOLD": "Hold / moratorium", "OTHER": "Other"}
VULNERABILITY = {"MEDICAL": "Medical dependency on water (e.g. dialysis)", "ELDERLY": "Elderly person living alone",
                 "DISABILITY": "Person with disability", "CHILD_HEADED": "Child-headed household", "HARDSHIP": "Financial hardship (assessed)"}

DEFAULTS = {
    "due_days": 21,                     # a bill falls due this many days after it is issued
    "min_case": 100,                    # balances below this are not chased
    "stages": {"EARLY": 1, "ENGAGE": 11, "ENFORCE": 31, "RECOVER": 61, "RESOLVE": 181},   # first day past due of each stage
    "eligibility": {"min_arrears": 1000, "min_avg_bills": 1, "min_dpd": 30, "notice_days": 7, "notice_proof": True,
                    "days": [0, 1, 2, 3], "from_hour": 8, "to_hour": 16, "recent_payment_hours": 48},
    "holidays": ["2026-12-12", "2026-12-25", "2026-12-26", "2027-01-01"],
    "moratoria": [],                    # [{from, to, reason, zones[]}] e.g. drought, elections, Christmas freeze
    "protected_keywords": ["HOSPITAL", "HEALTH", "CLINIC", "SCHOOL", "PRISON", "CARE", "CHILDREN"],
    "contact": {"days": [0, 1, 2, 3, 4, 5], "from_hour": 8, "to_hour": 19},
    "scorecard": {
        "dpd": [[30, 0], [60, 8], [90, 14], [180, 20], [None, 25]],
        "months": [[1, 0], [2, 5], [3, 10], [6, 15], [None, 20]],
        "paid_months": [[0, 20], [1, 15], [3, 10], [5, 5], [None, 0]],
        "broken": [[0, 0], [1, 5], [None, 10]],
        "disconnections": [[0, 0], [1, 5], [None, 10]],
        "no_phone": 8, "new_customer": 7,
    },
    "bands": {"MEDIUM": 35, "HIGH": 65},
    "tiers": {"HIGH": 10, "MEDIUM": 30},  # top 10 % of balances high value, next 30 % medium
    "matrix": {"LOW": {"LOW": "DIGITAL", "MEDIUM": "DIGITAL", "HIGH": "NUDGE"},
               "MEDIUM": {"LOW": "STANDARD", "MEDIUM": "NUDGE", "HIGH": "KEY"},
               "HIGH": {"LOW": "FAST", "MEDIUM": "FAST", "HIGH": "INTENSIVE"}},
    "strategies": {
        "DIGITAL": {"label": "Digital self-cure", "EARLY": "SMS_REMINDER", "ENGAGE": "SMS_STK", "ENFORCE": "FINAL_NOTICE", "RECOVER": "RECOVERY_CALL", "RESOLVE": "WRITE_OFF_REVIEW"},
        "NUDGE": {"label": "Digital + call", "EARLY": "SMS_REMINDER", "ENGAGE": "CALL", "ENFORCE": "FINAL_NOTICE", "RECOVER": "RECOVERY_CALL", "RESOLVE": "WRITE_OFF_REVIEW"},
        "STANDARD": {"label": "Standard", "EARLY": "SMS_REMINDER", "ENGAGE": "SMS_STK", "ENFORCE": "FINAL_NOTICE", "RECOVER": "RECOVERY_CALL", "RESOLVE": "LEGAL"},
        "KEY": {"label": "Key account (relationship)", "EARLY": "CALL", "ENGAGE": "VISIT", "ENFORCE": "FINAL_NOTICE", "RECOVER": "VISIT", "RESOLVE": "LEGAL"},
        "FAST": {"label": "Early enforcement", "EARLY": "SMS_OVERDUE", "ENGAGE": "FINAL_NOTICE", "ENFORCE": "FINAL_NOTICE", "RECOVER": "RECOVERY_CALL", "RESOLVE": "WRITE_OFF_REVIEW"},
        "INTENSIVE": {"label": "Intensive (senior officer)", "EARLY": "CALL", "ENGAGE": "VISIT", "ENFORCE": "FINAL_NOTICE", "RECOVER": "VISIT", "RESOLVE": "LEGAL"},
    },
    "cadence_days": 7,                  # an automated message is not repeated within this many days
    "control_pct": 10,                  # share of low-risk accounts held out of automated messages (to measure their effect)
    "capacity": {"CALL": 40, "VISIT": 12},   # per officer per day
    "daily_sms_cap": 3000,
    "portfolios": {},                   # {username: {"zones": [...], "target": amount per month}}
    "arrangements": {
        "DOMESTIC": {"label": "Domestic", "min_down_pct": 20, "max_months": 6},
        "HARDSHIP": {"label": "Domestic — hardship (assessed)", "min_down_pct": 10, "max_months": 12},
        "LANDLORD": {"label": "Landlord / multi-dwelling", "min_down_pct": 30, "max_months": 6},
        "COMMERCIAL": {"label": "Commercial / industrial", "min_down_pct": 40, "max_months": 6},
        "GOVERNMENT": {"label": "Government / institution (per MoU)", "min_down_pct": 0, "max_months": 12},
    },
    "approval": [[20000, "AUTO"], [100000, "SUPERVISOR"], [500000, "MANAGER"], [None, "MD"]],
    "ptp_max_days": 14, "grace_days": 3, "max_misses": 2, "max_plans_12m": 2, "earned_waiver_pct": 50,
    "reconnect_sla_hours": 24, "reconnect_alerts": [12, 20], "removal_after_days": 90, "geofence_m": 50, "max_attempts": 3,
    "forecast_p30": {"LOW": 0.25, "MEDIUM": 0.10, "HIGH": 0.03},
    "provision": {"DOMESTIC": [1, 3, 8, 15, 30, 60, 100], "COMMERCIAL": [1, 2, 6, 12, 25, 50, 100],
                  "PUBLIC": [0.5, 1, 3, 6, 12, 30, 60], "INACTIVE": [5, 15, 30, 50, 75, 90, 100]},
    "write_off": {"min_dpd": 365, "no_payment_days": 365, "min_attempts": 3, "statuses": ["DORMANT", "CLOSED", "DISCONNECTED"]},
    "templates": {
        "reminder": "Dear {name}, your water account {acc} has KES {balance} due. Pay via M-Pesa Paybill {paybill}, account {acc}. Thank you.",
        "overdue": "{name}, account {acc} is {dpd} days overdue: KES {overdue}. Pay now via Paybill {paybill} acc {acc}, or call {phone} to agree a plan.",
        "final": "FINAL NOTICE {order}: {name}, account {acc} owes KES {overdue}. Supply may be disconnected from {due} unless you pay (Paybill {paybill}, acc {acc}) or agree a plan. Call {phone}.",
        "plan_otp": "{name}, to accept payment arrangement {plan} for account {acc} (KES {down} now, then KES {instalment} x {n} months plus your bill) give code {code} to our officer.",
        "plan_active": "{name}, arrangement {plan} for account {acc} is active: KES {instalment} per month for {n} months from {first}, plus your monthly bill.",
        "plan_warning": "{name}, an instalment of arrangement {plan} (account {acc}) is overdue. Pay KES {due} within {grace} days to keep the arrangement.",
        "plan_default": "{name}, arrangement {plan} for account {acc} has been cancelled after missed instalments. The full balance of KES {balance} is now due.",
        "reconnect": "{name}, payment received for account {acc}. Your supply will be restored within {hours} hours (order {order}).",
        "ptp": "Thank you {name}. We have noted your promise to pay KES {amount} by {due} for account {acc}. Paybill {paybill}, account {acc}.",
    },
}


def settings() -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    cur = setting("collections") or {}
    for k, v in cur.items():
        if isinstance(v, dict) and isinstance(s.get(k), dict) and k not in ("portfolios", "matrix"):
            s[k] = {**s[k], **v}
        else:
            s[k] = v
    return s


def check_settings(v: dict):
    """Validation for a proposed policy change (maker-checker in changes.py)."""
    st = v.get("stages")
    if st:
        seq = [int(st[k]) for k in ("EARLY", "ENGAGE", "ENFORCE", "RECOVER", "RESOLVE")]
        if seq != sorted(seq) or len(set(seq)) != 5:
            raise HTTPException(400, "Stage start days must rise: early < engage < enforce < recover < resolve")
    b = v.get("bands")
    if b and not 0 < int(b["MEDIUM"]) < int(b["HIGH"]) <= 100:
        raise HTTPException(400, "Risk bands: 0 < medium < high ≤ 100")
    el = v.get("eligibility") or {}
    if el and int(el.get("notice_days", 7)) < 7:
        raise HTTPException(400, "The disconnection notice cannot be shorter than 7 days")
    for seg, p in (v.get("arrangements") or {}).items():
        if not 0 <= float(p["min_down_pct"]) <= 100 or not 1 <= int(p["max_months"]) <= 36:
            raise HTTPException(400, f"{seg}: down payment 0–100 % and 1–36 months")
    for seg, r in (v.get("provision") or {}).items():
        if len(r) != len(BUCKETS) or any(not 0 <= float(x) <= 100 for x in r):
            raise HTTPException(400, f"Provision rates for {seg}: one rate (0–100 %) per ageing bucket")
    m = v.get("matrix") or {}
    strategies = (v.get("strategies") or DEFAULTS["strategies"]).keys()
    for rb, row in m.items():
        for tier, code in row.items():
            if code not in strategies:
                raise HTTPException(400, f"Matrix {rb}/{tier}: unknown strategy {code}")


def _render(tpl: str, **kw) -> str:
    from .revenue import render
    return render(tpl, **kw)


def _fmt(v) -> str:
    return f"{float(v or 0):,.0f}"


def _first(name) -> str:
    return ((name or "Customer").split(" ")[0]).title()


def bucket_of(days: int | None) -> str:
    if days is None or days <= 0:
        return "CURRENT"
    for lim, b in ((30, "1-30"), (60, "31-60"), (90, "61-90"), (180, "91-180"), (365, "181-365")):
        if days <= lim:
            return b
    return "365+"


def stage_of(dpd: int, s: dict) -> str:
    st = s["stages"]
    out = "PREVENT"
    for k in ("EARLY", "ENGAGE", "ENFORCE", "RECOVER", "RESOLVE"):
        if dpd >= int(st[k]):
            out = k
    return out


def segment_of(category: str | None, status_grp: str | None = None) -> str:
    c = (category or "").upper()
    if "MULTI" in c or "DWELLING" in c or "LANDLORD" in c:
        return "LANDLORD"
    if any(k in c for k in ("GOVERN", "SCHOOL", "HOSPITAL", "INSTITUT", "PRISON", "COUNTY")):
        return "GOVERNMENT"
    if any(k in c for k in ("COMMERC", "INDUSTR", "KIOSK", "BULK", "EXHAUST", "HOTEL")):
        return "COMMERCIAL"
    return "DOMESTIC"


def provision_segment(category, status_grp) -> str:
    if status_grp in ("DORMANT", "CLOSED", "DISCONNECTED"):
        return "INACTIVE"
    seg = segment_of(category)
    return {"LANDLORD": "DOMESTIC", "GOVERNMENT": "PUBLIC"}.get(seg, seg)


def _points(bins, value) -> int:
    for lim, p in bins:
        if lim is None or value <= lim:
            return int(p)
    return 0


def score(f: dict, s: dict) -> tuple[int, list]:
    """Explainable scorecard: every point comes from a named factor the officer can read."""
    sc = s["scorecard"]
    months = f.get("months")
    rows = [
        ("dpd", "Days past due", f["dpd"], _points(sc["dpd"], f["dpd"])),
        ("months", "Arrears in months of average bill", months if months is not None else "no bill history",
         _points(sc["months"], months if months is not None else 6)),
        ("paid_months", "Months with a payment (last 6)", f["paid_months"], _points(sc["paid_months"], f["paid_months"])),
        ("broken", "Broken promises / arrangements (12 months)", f["broken"], _points(sc["broken"], f["broken"])),
        ("disconnections", "Disconnections (12 months)", f["disconnections"], _points(sc["disconnections"], f["disconnections"])),
        ("no_phone", "No valid mobile number", not f["has_phone"], int(sc["no_phone"]) if not f["has_phone"] else 0),
        ("new_customer", "Customer for less than a year", f["new_customer"], int(sc["new_customer"]) if f["new_customer"] else 0),
    ]
    total = min(100, sum(r[3] for r in rows))
    return total, [{"factor": a, "label": b, "value": c, "points": d} for a, b, c, d in rows]


def band_of(sc: int, s: dict) -> str:
    return "HIGH" if sc >= int(s["bands"]["HIGH"]) else "MEDIUM" if sc >= int(s["bands"]["MEDIUM"]) else "LOW"


def control_group(acc_no: str, pct: float) -> bool:
    return int(hashlib.sha1(f"cg:{acc_no}".encode()).hexdigest()[:8], 16) % 100 < float(pct)


def protected_kind(category: str | None, s: dict, register: str | None = None) -> str | None:
    if register:
        return register
    c = (category or "").upper()
    return next((k for k in s["protected_keywords"] if k in c), None)


def _in_window(now: datetime, days, h0, h1, holidays=()) -> bool:
    return now.weekday() in days and h0 <= now.hour < h1 and now.date().isoformat() not in holidays


def contact_open(now: datetime | None = None, s: dict | None = None) -> bool:
    s = s or settings()
    c = s["contact"]
    return _in_window(now or datetime.now(), c["days"], c["from_hour"], c["to_hour"], s["holidays"])


def _moratorium(zone: str | None, s: dict, on: date | None = None) -> dict | None:
    d = (on or date.today()).isoformat()
    for m in s.get("moratoria") or []:
        if (m.get("from") or "") <= d <= (m.get("to") or "9999") and (not m.get("zones") or zone in m["zones"]):
            return m
    return None


# ------------------------------------------------------------------------------------------------ facts
AGEING_SQL = """
WITH b AS (SELECT acc_no, balance FROM ({bal}) z WHERE balance > 0),
ch AS (
  SELECT i.acc_no, i.inv_date d, i.amount FROM cis_invoices i JOIN b USING (acc_no) WHERE i.status <> 'CANCELLED' AND i.amount > 0
  UNION ALL
  SELECT l.acc_no, (l.period + interval '1 month' - interval '1 day')::date, l.total_bill FROM billing_listing l JOIN b USING (acc_no)
   WHERE l.stage='POSTED' AND l.total_bill > 0 AND l.period >= current_date - interval '42 months'
     AND NOT EXISTS (SELECT 1 FROM cis_invoices x WHERE x.acc_no=l.acc_no AND x.kind='PERIODIC' AND x.period=l.period AND x.status <> 'CANCELLED')
),
r AS (SELECT ch.acc_no, ch.d, ch.amount, b.balance,
             sum(ch.amount) OVER (PARTITION BY ch.acc_no ORDER BY ch.d DESC, ch.amount ROWS UNBOUNDED PRECEDING) cum
      FROM ch JOIN b USING (acc_no))
SELECT acc_no, d, least(amount, balance - (cum - amount)) part FROM r WHERE cum - amount < balance
"""


def ageing(acc_nos: list | None = None, due_days: int = 21) -> dict:
    """FIFO ageing: payments clear the oldest charges first, so what is owed sits on the most recent ones. A balance
    older than the charge history goes to the oldest bucket."""
    from .common import BALANCE_SQL
    where = "WHERE acc_no = ANY(%s)" if acc_nos is not None else ""
    bal = BALANCE_SQL.format(where=where)
    sql = AGEING_SQL.format(bal=bal)
    rows = db.fetch_all(sql, (acc_nos,) if acc_nos is not None else None)
    today = date.today()
    out: dict = {}
    for r in rows:
        x = out.setdefault(r["acc_no"], {"parts": 0.0, "dpd": 0, "ageing": {b: 0.0 for b in BUCKETS}})
        days = (today - (r["d"] + timedelta(days=due_days))).days
        x["ageing"][bucket_of(days)] += float(r["part"])
        x["parts"] += float(r["part"])
        if days > 0:
            x["dpd"] = max(x["dpd"], days)
    return out


def _facts(acc_nos: list | None = None) -> dict:
    """Everything the engine needs about every account in arrears, in a fixed number of queries."""
    s = settings()
    bal = {a: b for a, b in balances(acc_nos).items() if acc_nos is not None or float(b["balance"]) >= float(s["min_case"])}
    keys = list(bal)
    if not keys:
        return {}
    age = ageing(keys, int(s["due_days"]))
    accs = {r["acc_no"]: r for r in db.fetch_all(
        """SELECT a.acc_no, a.name, a.status, a.zone, a.route, a.category, a.mobile, a.email, a.service, a.latitude, a.meter_no,
                  st.grp, st.pursue_debt FROM cis_accounts a LEFT JOIN cfg_statuses st ON st.code=a.status WHERE a.acc_no = ANY(%s)""", (keys,))}
    avg = {r["acc_no"]: float(r["a"]) for r in db.fetch_all(
        """SELECT acc_no, avg(t) a FROM (SELECT acc_no, total_bill t, row_number() OVER (PARTITION BY acc_no ORDER BY period DESC) k
           FROM billing_listing WHERE stage='POSTED' AND acc_no = ANY(%s) AND period >= current_date - interval '9 months') x
           WHERE k <= 6 AND t > 0 GROUP BY 1""", (keys,))}
    for r in db.fetch_all("""SELECT acc_no, avg(amount) a FROM (SELECT acc_no, amount, row_number() OVER (PARTITION BY acc_no ORDER BY period DESC) k
                             FROM cis_invoices WHERE kind='PERIODIC' AND status <> 'CANCELLED' AND acc_no = ANY(%s)) x WHERE k <= 6 GROUP BY 1""", (keys,)):
        avg[r["acc_no"]] = float(r["a"])
    since = date.today() - timedelta(days=183)
    paid_m = {r["acc_no"]: r["n"] for r in db.fetch_all(
        """SELECT acc_no, count(DISTINCT date_trunc('month', d)) n FROM (
             SELECT acc_no, rcpt_date d FROM collections WHERE rcpt_date >= %s AND acc_no = ANY(%s)
             UNION ALL SELECT acc_no, paid_at::date FROM cis_payments WHERE status='POSTED' AND amount > 0 AND paid_at >= %s AND acc_no = ANY(%s)) x
           GROUP BY 1""", (since, keys, since, keys))}
    lastpay = {r["acc_no"]: r["d"] for r in db.fetch_all(       # including legacy receipts from before the opening balance
        """SELECT acc_no, max(d) d FROM (SELECT acc_no, max(rcpt_date) d FROM collections WHERE acc_no = ANY(%s) AND amount > 0 GROUP BY 1
             UNION ALL SELECT acc_no, max(paid_at)::date FROM cis_payments WHERE status='POSTED' AND amount > 0 AND acc_no = ANY(%s) GROUP BY 1) x GROUP BY 1""",
        (keys, keys))}
    first = {r["acc_no"]: r["p"] for r in db.fetch_all(
        "SELECT acc_no, min(period) p FROM billing_listing WHERE acc_no = ANY(%s) GROUP BY 1", (keys,))}
    broken = {r["acc_no"]: r["n"] for r in db.fetch_all(
        """SELECT acc_no, sum(n) n FROM (SELECT acc_no, count(*) n FROM cis_promises WHERE status IN ('BROKEN','PARTIAL')
               AND created_at > now() - interval '12 months' AND acc_no = ANY(%s) GROUP BY 1
             UNION ALL SELECT acc_no, count(*) FROM cis_payment_plans WHERE status='DEFAULTED' AND created_at > now() - interval '12 months'
               AND acc_no = ANY(%s) GROUP BY 1) x GROUP BY 1""", (keys, keys))}
    discs = {r["acc_no"]: r["n"] for r in db.fetch_all(
        """SELECT acc_no, count(*) n FROM cis_disconnections WHERE disconnected_at > now() - interval '12 months' AND acc_no = ANY(%s) GROUP BY 1""", (keys,))}
    plan = {r["acc_no"]: r for r in db.fetch_all(
        "SELECT acc_no, plan_no, status FROM cis_payment_plans WHERE status IN ('ACTIVE','PENDING') AND plan_type='ARREARS' AND acc_no = ANY(%s)", (keys,))}
    ptp = {r["acc_no"]: r for r in db.fetch_all(
        "SELECT acc_no, amount, due_date FROM cis_promises WHERE status='OPEN' AND due_date >= current_date AND acc_no = ANY(%s)", (keys,))}
    orders = {r["acc_no"]: r for r in db.fetch_all(
        """SELECT DISTINCT ON (acc_no) * FROM cis_disconnections WHERE status IN ('NOTICE','ORDERED','DISCONNECTED','RECONNECT') AND acc_no = ANY(%s)
           ORDER BY acc_no, id DESC""", (keys,))}
    disputes: dict = {}
    for r in db.fetch_all("SELECT ref, acc_no, category_name FROM crm_api.open_disputes WHERE acc_no = ANY(%s)", (keys,)):
        disputes.setdefault(r["acc_no"], []).append(r)
    outages = db.fetch_all("SELECT ref, zones, cause FROM crm_api.active_outages")
    holds: dict = {}
    for r in db.fetch_all("""SELECT * FROM cis_collection_holds WHERE status='ACTIVE' AND (until IS NULL OR until >= current_date)
                             AND acc_no = ANY(%s)""", (keys,)):
        holds.setdefault(r["acc_no"], []).append(r)
    vuln = {r["acc_no"]: r["kind"] for r in db.fetch_all("SELECT acc_no, kind FROM cis_vulnerable WHERE status='ACTIVE' AND acc_no = ANY(%s)", (keys,))}
    last_sms = {r["acc_no"]: r["at"] for r in db.fetch_all(
        """SELECT acc_no, max(at) at FROM cis_debt_actions WHERE kind IN ('SMS','STK','NOTICE') AND outcome <> 'NO_PHONE' AND acc_no = ANY(%s)
           GROUP BY 1""", (keys,))}
    attempts = {r["acc_no"]: r["n"] for r in db.fetch_all(
        "SELECT acc_no, count(*) n FROM cis_debt_actions WHERE acc_no = ANY(%s) AND at > now() - interval '24 months' GROUP BY 1", (keys,))}
    today = date.today()
    out = {}
    for acc, b in bal.items():
        a = accs.get(acc)
        if not a:
            continue
        balance = float(b["balance"])
        ag = age.get(acc) or {"parts": 0.0, "dpd": 0, "ageing": {k: 0.0 for k in BUCKETS}}
        rest = round(balance - ag["parts"], 2)
        if rest > 0.5:                      # older than the charge history we hold
            ag["ageing"]["365+"] += rest
            ag["dpd"] = max(ag["dpd"], 400)
        overdue = round(sum(v for k, v in ag["ageing"].items() if k != "CURRENT"), 2) if balance > 0 else 0.0
        if overdue < float(s["min_case"]):             # immaterial remainders (cents, rounding) do not make an account overdue
            ag["dpd"] = 0
        bill = avg.get(acc) or 0.0
        zone_out = next((o for o in outages if a["zone"] and a["zone"] in (o["zones"] or [])), None)
        out[acc] = {
            "acc_no": acc, "acc": a, "balance": balance, "overdue": overdue, "dpd": ag["dpd"] if balance > 0 else 0,
            "ageing": {k: round(v, 2) for k, v in ag["ageing"].items()}, "avg_bill": round(bill, 2),
            "months": round(balance / bill, 1) if bill > 0 else None, "last_paid": lastpay.get(acc) or b["last_paid"], "paid_months": paid_m.get(acc, 0),
            "broken": int(broken.get(acc, 0)), "disconnections": discs.get(acc, 0), "has_phone": bool(phone254(a["mobile"])),
            "new_customer": bool(first.get(acc) and first[acc] > today - timedelta(days=365)) or (acc not in first),
            "plan": plan.get(acc), "ptp": ptp.get(acc), "order": orders.get(acc), "disputes": disputes.get(acc, []),
            "outage": zone_out, "holds": holds.get(acc, []), "vulnerable": vuln.get(acc), "last_sms": last_sms.get(acc),
            "attempts": attempts.get(acc, 0),
        }
    return out


def holds_of(f: dict, s: dict) -> list:
    """Every reason not to enforce (or not to contact) this account now, with where it comes from."""
    out = []
    for d in f["disputes"]:
        out.append({"kind": "DISPUTE", "scope": "ENFORCEMENT", "ref": d["ref"], "label": f"Billing dispute {d['ref']} ({d['category_name']}) open in CRM"})
    if f["outage"]:
        out.append({"kind": "OUTAGE", "scope": "ENFORCEMENT", "ref": f["outage"]["ref"], "label": f"Supply interruption {f['outage']['ref']} in this zone"})
    for h in f["holds"]:
        out.append({"kind": h["kind"], "scope": h["scope"], "ref": str(h["id"]), "label": h["reason"], "until": h["until"]})
    m = _moratorium(f["acc"]["zone"], s)
    if m:
        out.append({"kind": "MORATORIUM", "scope": "ENFORCEMENT", "ref": m.get("reason"), "label": f"Moratorium: {m.get('reason')}", "until": m.get("to")})
    pk = protected_kind(f["acc"]["category"], s, f["vulnerable"])
    if pk:
        out.append({"kind": "PROTECTED", "scope": "APPROVAL", "ref": pk,
                    "label": f"Protected customer ({VULNERABILITY.get(pk, pk.title())}): disconnection needs a manager's approval"})
    if f["plan"]:
        out.append({"kind": "ARRANGEMENT", "scope": "ENFORCEMENT", "ref": f["plan"]["plan_no"], "label": f"Arrangement {f['plan']['plan_no']} ({f['plan']['status'].lower()})"})
    if f["ptp"]:
        out.append({"kind": "PTP", "scope": "ENFORCEMENT", "ref": str(f["ptp"]["due_date"]),
                    "label": f"Promise to pay KES {_fmt(f['ptp']['amount'])} by {f['ptp']['due_date']}"})
    return out


def _tier_cuts(values: list, s: dict) -> tuple[float, float]:
    v = sorted(values, reverse=True)
    if not v:
        return (math.inf, math.inf)
    hi = v[max(0, math.ceil(len(v) * float(s["tiers"]["HIGH"]) / 100) - 1)]
    md = v[max(0, math.ceil(len(v) * (float(s["tiers"]["HIGH"]) + float(s["tiers"]["MEDIUM"])) / 100) - 1)]
    return (hi, md)


_zone_owners: dict = {}


def owner_of(zone: str | None, s: dict) -> str | None:
    """The officer whose portfolio holds the zone; failing that (v4.4) the collections officer whose user record lists it."""
    for u, p in (s.get("portfolios") or {}).items():
        if zone and zone in (p.get("zones") or []):
            return u
    if zone and not _zone_owners.get("_loaded"):
        _zone_owners.clear()
        for r in db.fetch_all("""SELECT u.username, u.zones FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                                 WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND u.zones IS NOT NULL AND p.rights->'debt' ? 'add' ORDER BY u.username"""):
            for z in r["zones"] or []:
                _zone_owners.setdefault(z, r["username"])
        _zone_owners["_loaded"] = True
    return _zone_owners.get(zone) if zone else None


def decide(f: dict, s: dict, cuts: tuple) -> dict:
    """Stage, score, band, tier, strategy, holds and the next action for one account."""
    sc, factors = score(f, s)
    band = band_of(sc, s)
    tier = "HIGH" if f["overdue"] >= cuts[0] else "MEDIUM" if f["overdue"] >= cuts[1] else "LOW"
    stage = stage_of(f["dpd"], s)
    grp = f["acc"]["grp"]
    o = f["order"]
    if grp in ("DISCONNECTED",) or (o and o["status"] in ("DISCONNECTED", "RECONNECT")):
        stage = "RESOLVE" if f["dpd"] >= int(s["stages"]["RESOLVE"]) else "RECOVER"
    strategy = s["matrix"][band][tier]
    ladder = s["strategies"].get(strategy) or s["strategies"]["STANDARD"]
    action = "NONE" if stage == "PREVENT" else ladder.get(stage, "NONE")
    hs = holds_of(f, s)
    blocking = [h for h in hs if h["scope"] in ("ENFORCEMENT", "ALL")]
    el = s["eligibility"]
    threshold = max(float(el["min_arrears"]), f["avg_bill"] * float(el["min_avg_bills"]))
    # the order already running decides what happens next
    if o and o["status"] == "RECONNECT":
        action = "RECONNECT"
    elif o and o["status"] == "DISCONNECTED":
        since = (datetime.now().astimezone() - o["disconnected_at"]).days if o["disconnected_at"] else 0
        action = "METER_REMOVAL" if since >= int(s["removal_after_days"]) and o["kind"] == "DISCONNECT" else \
            ("WRITE_OFF_REVIEW" if stage == "RESOLVE" and action == "WRITE_OFF_REVIEW" else "RECOVERY_CALL")
    elif o and o["status"] == "ORDERED":
        action = "IN_FIELD"
    elif o and o["status"] == "NOTICE":
        action = "ORDER" if o["notice_due"] and o["notice_due"] <= date.today() else "AWAIT_NOTICE"
    elif f["plan"]:
        action = "MONITOR_PLAN"
    elif f["ptp"]:
        action = "MONITOR_PTP"
    elif action in ("FINAL_NOTICE", "DISCONNECT") and f["overdue"] < threshold:
        action = "SMS_OVERDUE"            # below the disconnection threshold: keep reminding, never cut off
    elif action == "RECOVERY_CALL" and grp not in ("DISCONNECTED", "DORMANT", "CLOSED"):
        action = "CALL" if f["has_phone"] else "VISIT"
    if action in ENFORCEMENT | {"AWAIT_NOTICE", "IN_FIELD"} and blocking:
        action = "HOLD"
    if action in ("FINAL_NOTICE", "ORDER") and any(h["kind"] == "PROTECTED" for h in hs):
        action = "PROTECTED_REVIEW" if action == "ORDER" else action
    if action in ("CALL", "SMS_REMINDER", "SMS_OVERDUE", "SMS_STK", "RECOVERY_CALL") and not f["has_phone"]:
        # no number to message: small debts get the number collected on the next meter-reading round, larger ones a visit
        action = "COLLECT_CONTACT" if tier == "LOW" and action != "RECOVERY_CALL" else "VISIT"
    if stage == "RESOLVE" and action in ("RECOVERY_CALL", "LEGAL") and _write_off_ok(f, s):
        action = "WRITE_OFF_REVIEW"
    nxt = date.today()
    if action in AUTO_ACTIONS and f["last_sms"]:
        nxt = max(nxt, (f["last_sms"] + timedelta(days=int(s["cadence_days"]))).date())
    if action == "MONITOR_PTP":
        nxt = f["ptp"]["due_date"]
    if action == "AWAIT_NOTICE":
        nxt = o["notice_due"]
    stage_w = {"PREVENT": 0.2, "EARLY": 0.6, "ENGAGE": 1.0, "ENFORCE": 1.4, "RECOVER": 1.2, "RESOLVE": 0.5}[stage]
    return {"stage": stage, "score": sc, "band": band, "tier": tier, "strategy": strategy, "factors": factors, "holds": hs,
            "next_action": action, "next_action_at": nxt, "priority": round(f["overdue"] * sc / 100 * stage_w, 2),
            "segment": segment_of(f["acc"]["category"]), "control_group": band == "LOW" and control_group(f["acc_no"], s["control_pct"]),
            "owner": owner_of(f["acc"]["zone"], s)}


def _write_off_ok(f: dict, s: dict) -> bool:
    w = s["write_off"]
    lp = f["last_paid"]
    return (f["dpd"] >= int(w["min_dpd"]) and (f["acc"]["grp"] or "") in w["statuses"]
            and (not lp or (date.today() - lp).days >= int(w["no_payment_days"])) and f["attempts"] >= int(w["min_attempts"]))


# ------------------------------------------------------------------------------------------------ engine
def _cuts(s: dict) -> tuple:
    r = db.fetch_one("SELECT stats FROM cis_collection_runs WHERE kind='FULL' AND finished_at IS NOT NULL ORDER BY id DESC LIMIT 1")
    c = ((r or {}).get("stats") or {}).get("tier_cuts")
    return tuple(c) if c else (50000.0, 10000.0)


def refresh(acc_nos: list | None = None, by: str = "system") -> dict:
    """Re-score accounts (all of them when acc_nos is None) and write their cases."""
    s = settings()
    facts = _facts(acc_nos)
    full = acc_nos is None
    cuts = _tier_cuts([f["overdue"] for f in facts.values() if f["overdue"] > 0], s) if full else _cuts(s)
    rows = []
    for acc, f in facts.items():
        d = decide(f, s, cuts)
        status = "OPEN" if f["balance"] >= float(s["min_case"]) else "CLOSED"
        rows.append((acc, f["balance"], f["overdue"], f["dpd"], json.dumps(f["ageing"]), d["stage"], d["segment"], d["score"], d["band"], d["tier"],
                     d["strategy"], json.dumps(d["factors"], default=str), d["next_action"], d["next_action_at"], d["priority"], d["owner"],
                     d["control_group"], json.dumps(d["holds"], default=str), f["avg_bill"], f["last_paid"], status))
    with db.connect() as c:
        with c.cursor() as cur:
            cur.executemany("""INSERT INTO cis_collection_cases (acc_no, balance, overdue, dpd, ageing, stage, segment, score, band, tier, strategy, factors,
                                   next_action, next_action_at, priority, owner, control_group, holds, avg_bill, last_paid, status)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (acc_no) DO UPDATE SET balance=EXCLUDED.balance, overdue=EXCLUDED.overdue, dpd=EXCLUDED.dpd,
                                   ageing=EXCLUDED.ageing, stage=EXCLUDED.stage, segment=EXCLUDED.segment, score=EXCLUDED.score, band=EXCLUDED.band,
                                   tier=EXCLUDED.tier, strategy=EXCLUDED.strategy, factors=EXCLUDED.factors, next_action=EXCLUDED.next_action,
                                   next_action_at=EXCLUDED.next_action_at, priority=EXCLUDED.priority,
                                   owner=coalesce(EXCLUDED.owner, cis_collection_cases.owner), control_group=EXCLUDED.control_group,
                                   holds=EXCLUDED.holds, avg_bill=EXCLUDED.avg_bill, last_paid=EXCLUDED.last_paid,
                                   opened_at=CASE WHEN cis_collection_cases.status='CLOSED' AND EXCLUDED.status='OPEN' THEN now() ELSE cis_collection_cases.opened_at END,
                                   status=EXCLUDED.status, updated_at=now()""", rows)
        if full:   # accounts that no longer owe
            c.execute("""UPDATE cis_collection_cases SET status='CLOSED', stage='PREVENT', next_action='NONE', balance=0, overdue=0, dpd=0, updated_at=now()
                         WHERE status='OPEN' AND NOT (acc_no = ANY(%s))""", (list(facts),))
        elif acc_nos:
            gone = [a for a in acc_nos if a not in facts]
            if gone:
                c.execute("UPDATE cis_collection_cases SET status='CLOSED', stage='PREVENT', next_action='NONE', updated_at=now() WHERE acc_no = ANY(%s)", (gone,))
    if full:
        _apply_capacity(s)
        _zone_owners.clear()
    return {"accounts": len(rows), "tier_cuts": list(cuts) if full else None}


def _apply_capacity(s: dict):
    """Calls and visits beyond each officer's daily capacity wait (highest priority first)."""
    db.execute("UPDATE cis_collection_cases SET queued=FALSE WHERE queued")
    for act, cap in (s.get("capacity") or {}).items():
        db.execute("""UPDATE cis_collection_cases SET queued=TRUE WHERE acc_no IN (
                        SELECT acc_no FROM (SELECT acc_no, row_number() OVER (PARTITION BY coalesce(owner,'') ORDER BY priority DESC) k
                                            FROM cis_collection_cases WHERE status='OPEN' AND next_action=%s) x WHERE k > %s)""", (act, int(cap)))


_run_lock = threading.Lock()


def run(kind: str = "FULL", by: str = "system", auto: bool = True) -> dict:
    """The nightly run (and 'Run now'): score, plans and promises, automated messages, SLA alerts, tamper scan, snapshot.
    One run at a time: a second request waits for the first."""
    with _run_lock:
        return _run(kind, by, auto)


def _run(kind: str, by: str, auto: bool) -> dict:
    from . import revenue as R
    rid = db.fetch_one("INSERT INTO cis_collection_runs (kind, by_user) VALUES (%s,%s) RETURNING id", (kind, by))["id"]
    stats: dict = {}
    t0 = time.time()
    R.refresh_promises()
    stats["plans"] = refresh_plans()
    stats.update(refresh(None, by))
    stats["tamper"] = tamper_scan()
    stats["alerts"] = sla_alerts()
    if auto:
        stats["auto"] = auto_actions(by)
    stats["snapshot"] = snapshot()
    try:                                    # v4.6: due-date reminders to customers who asked for them in the portal / app
        from ..portal.selfservice import send_reminders
        stats["portal_reminders"] = send_reminders()
    except Exception as e:  # noqa: BLE001
        stats["portal_reminders"] = f"failed: {e}"
    stats["seconds"] = round(time.time() - t0, 1)
    db.execute("UPDATE cis_collection_runs SET finished_at=now(), stats=%s WHERE id=%s", (json.dumps(stats, default=str), rid))
    return stats


def auto_actions(by: str = "system", dry_run: bool = False) -> dict:
    """Automated reminders for cases whose next action is a message, within contact hours, at the set cadence,
    never to the control group, at most the daily cap."""
    s = settings()
    if not contact_open(s=s) and not dry_run:
        return {"sent": 0, "note": "outside the permitted contact hours: nothing sent"}
    sent_today = db.fetch_one("SELECT count(*) n FROM cis_debt_actions WHERE rule_id LIKE 'AUTO:%%' AND at::date = current_date")["n"]
    room = max(0, int(s["daily_sms_cap"]) - sent_today)
    rows = db.fetch_all("""SELECT k.*, a.name, a.mobile FROM cis_collection_cases k JOIN cis_accounts a USING (acc_no)
                           WHERE k.status='OPEN' AND k.next_action = ANY(%s) AND k.next_action_at <= current_date AND NOT k.control_group
                           ORDER BY k.priority DESC LIMIT %s""", (list(AUTO_ACTIONS), room))
    held = db.fetch_one("""SELECT count(*) n FROM cis_collection_cases WHERE status='OPEN' AND next_action = ANY(%s) AND next_action_at <= current_date
                           AND control_group""", (list(AUTO_ACTIONS),))["n"]
    if dry_run:
        return {"would_send": len(rows), "control_group_held": held, "cap_left": room}
    from .revenue import _stk
    sms = stk = 0
    with db.connect() as c:
        for k in rows:
            tpl = s["templates"][AUTO_ACTIONS[k["next_action"]]]
            msg = _render(tpl, name=_first(k["name"]), acc=k["acc_no"], balance=_fmt(k["balance"]), overdue=_fmt(k["overdue"]), dpd=k["dpd"])
            if queue_sms(c, k["mobile"], msg, k["acc_no"], "collections_auto", by):
                c.execute("""INSERT INTO cis_debt_actions (acc_no, kind, message, amount, outcome, by_user, rule_id, stage, disposition)
                             VALUES (%s,'SMS',%s,%s,'SENT',%s,%s,%s,'SENT')""",
                          (k["acc_no"], msg, k["overdue"], by, f"AUTO:{k['strategy']}:{k['next_action']}", k["stage"]))
                sms += 1
            if k["next_action"] == "SMS_STK" and mpesa_configured():
                _stk(c, k["acc_no"], phone254(k["mobile"]), float(k["overdue"]), "AUTO", by)
                stk += 1
            c.execute("UPDATE cis_collection_cases SET next_action_at=current_date + %s WHERE acc_no=%s", (int(s["cadence_days"]), k["acc_no"]))
    from .messaging import send_queued
    if sms and sms_configured():
        send_queued(sms)
    return {"sent": sms, "stk": stk, "control_group_held": held}


def handle(ev: dict):
    p = ev["payload"] or {}
    acc = p.get("acc_no") or ev.get("key")
    if not acc:
        return
    if ev["topic"] in ("PaymentReceived", "PaymentReversed", "BillIssued", "AdjustmentDecided", "AccountStatusChanged"):
        refresh([acc])
    elif ev["topic"] in ("TicketCreated", "TicketResolved", "TicketClosed", "TicketReopened"):
        disputed = bool(db.fetch_one("SELECT 1 FROM crm_api.open_disputes WHERE acc_no=%s", (acc,)))
        refs = ", ".join(r["ref"] for r in db.fetch_all("SELECT ref FROM crm_api.open_disputes WHERE acc_no=%s", (acc,)))
        for o in db.fetch_all("SELECT id, order_no, on_hold FROM cis_disconnections WHERE acc_no=%s AND status IN ('NOTICE','ORDERED')", (acc,)):
            if disputed and not o["on_hold"]:
                db.execute("UPDATE cis_disconnections SET on_hold=%s WHERE id=%s", (f"Dispute {refs}", o["id"]))
                _alert("DISPUTE_HOLD", o["order_no"], acc, f"{o['order_no']} put on hold: billing dispute {refs} opened in CRM")
            elif not disputed and (o["on_hold"] or "").startswith("Dispute"):
                db.execute("UPDATE cis_disconnections SET on_hold=NULL WHERE id=%s", (o["id"],))
        refresh([acc])


def consume(limit: int = 500) -> int:
    db.execute("INSERT INTO integration.offsets (consumer, last_id) VALUES (%s, (SELECT coalesce(max(id),0) FROM integration.events)) ON CONFLICT DO NOTHING", (CONSUMER,))
    last = db.fetch_one("SELECT last_id FROM integration.offsets WHERE consumer=%s", (CONSUMER,))["last_id"]
    evs = db.fetch_all("""SELECT * FROM integration.events WHERE id > %s AND topic IN ('PaymentReceived','PaymentReversed','BillIssued','AdjustmentDecided',
                          'AccountStatusChanged','TicketCreated','TicketResolved','TicketClosed','TicketReopened') ORDER BY id LIMIT %s""", (last, limit))
    for ev in evs:
        try:
            handle(ev)
        except Exception as e:  # noqa: BLE001
            log.warning("collections could not handle event %s %s: %s", ev["id"], ev["topic"], e)
        db.execute("UPDATE integration.offsets SET last_id=%s, at=now() WHERE consumer=%s", (ev["id"], CONSUMER))
    if not evs:
        mx = db.fetch_one("SELECT coalesce(max(id),0) m FROM integration.events")["m"]
        db.execute("UPDATE integration.offsets SET last_id=greatest(last_id, %s), at=now() WHERE consumer=%s", (mx, CONSUMER))
    return len(evs)


_started = False


def start():
    global _started
    if _started or os.getenv("COLLECTIONS_ENGINE", "1") == "0":
        return
    _started = True

    def loop():
        time.sleep(20)
        while True:
            try:
                consume()
                sla_alerts()
                last = db.fetch_one("SELECT started_at FROM cis_collection_runs WHERE kind='FULL' ORDER BY id DESC LIMIT 1")
                now = datetime.now().astimezone()
                if not last or (now - last["started_at"]).total_seconds() > 20 * 3600 and now.hour >= 2:
                    run("FULL", "system", auto=True)
                    from . import integrity          # v4.3: the integrity sweep and the end-of-day receipt anchor
                    integrity.scan()
            except Exception as e:  # noqa: BLE001
                log.warning("collections engine: %s", e)
            time.sleep(60)
    threading.Thread(target=loop, daemon=True, name="collections-engine").start()


def engine_status() -> dict:
    off = db.fetch_one("SELECT last_id, at FROM integration.offsets WHERE consumer=%s", (CONSUMER,))
    mx = db.fetch_one("SELECT coalesce(max(id),0) m FROM integration.events")["m"]
    last = db.fetch_one("SELECT * FROM cis_collection_runs ORDER BY id DESC LIMIT 1")
    return plain({"offset": (off or {}).get("last_id"), "lag": mx - ((off or {}).get("last_id") or 0), "last_run": last,
                  "contact_open": contact_open(), "sms_configured": sms_configured(), "mpesa_configured": mpesa_configured()})


# ------------------------------------------------------------------------------------------------ workbench
def cases(stage: str = "", band: str = "", tier: str = "", action: str = "", owner: str = "", zone: str = "", q: str = "",
          hold: str = "", strategy: str = "", mine: str = "", limit: int = 300, offset: int = 0) -> dict:
    w, a = ["k.status='OPEN'"], []
    for col, v in (("k.stage", stage), ("k.band", band), ("k.tier", tier), ("k.next_action", action), ("c.zone", zone), ("k.strategy", strategy)):
        if v:
            w.append(f"{col}=%s"); a.append(v)
    if owner or mine:
        w.append("lower(k.owner)=lower(%s)"); a.append(owner or mine)
    if hold == "ANY":
        w.append("jsonb_array_length(k.holds) > 0")
    elif hold:
        w.append("k.holds @> %s::jsonb"); a.append(json.dumps([{"kind": hold}]))
    if q:
        w.append("(k.acc_no ILIKE %s OR c.name ILIKE %s OR c.mobile ILIKE %s)"); a += [f"%{q}%"] * 3
    where = " AND ".join(w)
    rows = db.fetch_all(f"""SELECT k.acc_no, c.name, c.zone, c.route, c.category, c.mobile, c.status acc_status, k.balance, k.overdue, k.dpd, k.stage,
                                   k.score, k.band, k.tier, k.strategy, k.next_action, k.next_action_at, k.priority, k.owner, k.holds, k.queued,
                                   k.control_group, k.reason_code, k.last_paid, k.segment
                            FROM cis_collection_cases k JOIN cis_accounts c USING (acc_no) WHERE {where}
                            ORDER BY k.priority DESC LIMIT %s OFFSET %s""", (*a, limit, offset))
    total = db.fetch_one(f"SELECT count(*) n, coalesce(sum(k.overdue),0) s FROM cis_collection_cases k JOIN cis_accounts c USING (acc_no) WHERE {where}", a)
    stages = db.fetch_all("""SELECT stage, count(*) n, sum(balance) balance, sum(overdue) overdue FROM cis_collection_cases WHERE status='OPEN'
                             GROUP BY 1""")
    acts = db.fetch_all("SELECT next_action, count(*) n FROM cis_collection_cases WHERE status='OPEN' GROUP BY 1 ORDER BY 2 DESC")
    holdsum = db.fetch_all("""SELECT h->>'kind' kind, count(*) n FROM cis_collection_cases, jsonb_array_elements(holds) h WHERE status='OPEN'
                              GROUP BY 1 ORDER BY 2 DESC""")
    return {"rows": plain(rows), "total": total["n"], "overdue": float(total["s"]), "stages": plain(stages), "actions": plain(acts),
            "holds": plain(holdsum), "labels": {"stages": STAGES, "actions": ACTIONS}, "engine": engine_status()}


def customer360(acc_no: str) -> dict:
    """One page per customer: position, ageing, why the score, holds, eligibility, timeline and what to do next."""
    from .accounts import balance
    refresh([acc_no])
    k = db.fetch_one("SELECT * FROM cis_collection_cases WHERE acc_no=%s", (acc_no,))
    a = db.fetch_one("""SELECT a.acc_no, a.name, a.status, a.zone, a.route, a.category, a.mobile, a.mobile2, a.email, a.plot_no, a.landmark,
                               a.meter_no, a.latitude, a.longitude, st.label status_label, st.grp
                        FROM cis_accounts a LEFT JOIN cfg_statuses st ON st.code=a.status WHERE a.acc_no=%s""", (acc_no,))
    if not a:
        raise HTTPException(404, "Account not found")
    tl = db.fetch_all("""
        SELECT * FROM (
          SELECT 'BILL' t, inv_date::timestamptz at, invoice_no ref, amount, kind || ' ' || coalesce(to_char(period,'Mon YYYY'),'') detail, created_by who FROM cis_invoices WHERE acc_no=%(a)s AND status <> 'CANCELLED'
          UNION ALL SELECT 'PAYMENT', paid_at, receipt_no, amount, method, received_by FROM cis_payments WHERE acc_no=%(a)s AND status='POSTED'
          UNION ALL SELECT 'PAYMENT', rcpt_date::timestamptz, rcpt_code, amount, 'uploaded receipt', NULL FROM collections WHERE origin='FILE' AND acc_no=%(a)s AND rcpt_date > current_date - 400
          UNION ALL SELECT 'ACTION', at, kind, amount, concat_ws(' · ', coalesce(disposition, outcome), reason_code, note, left(message, 120)), by_user FROM cis_debt_actions WHERE acc_no=%(a)s
          UNION ALL SELECT 'PTP', created_at, status, amount, 'promise for ' || due_date, created_by FROM cis_promises WHERE acc_no=%(a)s
          UNION ALL SELECT 'PLAN', created_at, plan_no, arrears, status || ' · ' || installments || ' x ' || installment, created_by FROM cis_payment_plans WHERE acc_no=%(a)s
          UNION ALL SELECT 'ORDER', created_at, order_no, balance, status || coalesce(' · ' || outcome_code, ''), created_by FROM cis_disconnections WHERE acc_no=%(a)s
          UNION ALL SELECT 'CRM', created_at, ref, NULL, category_name || ' · ' || status, NULL FROM crm_api.tickets WHERE acc_no=%(a)s
        ) x ORDER BY at DESC NULLS LAST LIMIT 120""", {"a": acc_no})
    orders = db.fetch_all("SELECT * FROM cis_disconnections WHERE acc_no=%s ORDER BY id DESC LIMIT 10", (acc_no,))
    plans_ = db.fetch_all("SELECT * FROM cis_payment_plans WHERE acc_no=%s AND plan_type='ARREARS' ORDER BY id DESC LIMIT 10", (acc_no,))
    open_order = next((o for o in orders if o["status"] in ("NOTICE", "ORDERED")), None)
    dq = []
    if not phone254(a["mobile"]):
        dq.append("No valid mobile number")
    if a["latitude"] is None:
        dq.append("No GPS position for the premises")
    if not a["email"]:
        dq.append("No email address")
    if not a["meter_no"]:
        dq.append("No meter number")
    return {"account": plain(a), "case": plain(k), "balance": balance(acc_no), "timeline": plain(tl), "orders": plain(orders), "plans": plain(plans_),
            "eligibility": eligibility(acc_no, "ORDER" if open_order else "NOTICE", open_order),
            "holds_manual": plain(db.fetch_all("SELECT * FROM cis_collection_holds WHERE acc_no=%s ORDER BY id DESC LIMIT 20", (acc_no,))),
            "vulnerable": plain(db.fetch_all("SELECT * FROM cis_vulnerable WHERE acc_no=%s ORDER BY id DESC", (acc_no,))),
            "data_quality": dq, "quote": _safe_quote(acc_no), "codes": codes()}


def _safe_quote(acc_no):
    try:
        return arrangement_quote(acc_no, None, None, None)
    except HTTPException as e:
        return {"error": e.detail}


def codes() -> dict:
    s = settings()
    return {"dispositions": {k: v[0] for k, v in DISPOSITIONS.items()}, "reasons": REASONS, "field_outcomes": FIELD_OUTCOMES,
            "methods": {k: v[0] for k, v in METHODS.items()}, "cancel": CANCEL_CODES, "vulnerability": VULNERABILITY,
            "segments": {k: v["label"] for k, v in s["arrangements"].items()}, "stages": STAGES, "actions": ACTIONS, "buckets": BUCKETS}


def log_contact(body: dict, by) -> dict:
    """A call, visit or message with its disposition (right-party contact or not) and the non-payment reason;
    a promise to pay can be taken in the same step."""
    by = need_user(by)
    acc = body.get("acc_no")
    kind = (body.get("kind") or "CALL").upper()
    if kind not in ("CALL", "VISIT", "SMS", "WHATSAPP", "EMAIL", "LETTER", "NOTE"):
        raise HTTPException(400, "Choose how you contacted the customer")
    disp = (body.get("disposition") or "").upper()
    if kind in ("CALL", "VISIT") and disp not in DISPOSITIONS:
        raise HTTPException(400, "Choose the outcome of the contact")
    reason = (body.get("reason_code") or "").upper() or None
    if reason and reason not in REASONS:
        raise HTTPException(400, "Unknown non-payment reason")
    rpc = DISPOSITIONS.get(disp, (None, False))[1]
    if disp == "RPC_PTP" and not body.get("ptp_amount"):
        raise HTTPException(400, "Enter the amount and date promised")
    k = db.fetch_one("SELECT stage FROM cis_collection_cases WHERE acc_no=%s", (acc,))
    warn = None if contact_open() or kind in ("NOTE", "LETTER") else "Recorded outside the permitted contact hours (Mon–Sat 08:00–19:00)."
    db.execute("""INSERT INTO cis_debt_actions (acc_no, kind, message, outcome, note, by_user, disposition, rpc, reason_code, stage)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (acc, kind, body.get("message"), disp or "LOGGED", body.get("note"), by, disp or None, rpc, reason, (k or {}).get("stage")))
    if reason:
        db.execute("UPDATE cis_collection_cases SET reason_code=%s WHERE acc_no=%s", (reason, acc))
    out = {"ok": True, "warning": warn}
    if disp == "RPC_PTP":
        out["ptp"] = promise({"acc_no": acc, "amount": body["ptp_amount"], "due_date": body.get("ptp_date"), "made_via": kind}, by)
    if disp == "RPC_DISPUTE":
        out["hint"] = "Raise the dispute in CRM (Billing → Bill query): enforcement pauses automatically while it is open."
    if disp == "RPC_HARDSHIP":
        out["hint"] = "Record the hardship in the vulnerability register and offer a hardship arrangement."
    refresh([acc])
    return out


def promise(body: dict, by) -> dict:
    s = settings()
    from .revenue import promise as _p
    due = date.fromisoformat(str(body.get("due_date"))[:10]) if body.get("due_date") else None
    if not due:
        raise HTTPException(400, "Enter the date promised")
    if due > date.today() + timedelta(days=int(s["ptp_max_days"])):
        raise HTTPException(400, f"A promise to pay must fall within {s['ptp_max_days']} days; offer an arrangement for longer")
    if db.fetch_one("SELECT 1 FROM cis_promises WHERE acc_no=%s AND status='OPEN' AND due_date >= current_date", (body["acc_no"],)):
        raise HTTPException(400, "There is already an open promise on this account")
    r = _p({**body, "confirm_sms": True}, by)
    refresh([body["acc_no"]])
    return r


def add_hold(body: dict, by) -> dict:
    by = need_user(by)
    if not (body.get("reason") or "").strip():
        raise HTTPException(400, "Write why enforcement is held")
    until = body.get("until") or None
    if until and date.fromisoformat(str(until)[:10]) > date.today() + timedelta(days=90):
        raise HTTPException(400, "A manual hold lasts at most 90 days; renew it if needed")
    hid = db.fetch_one("""INSERT INTO cis_collection_holds (acc_no, kind, scope, reason, until, created_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                       (body["acc_no"], (body.get("kind") or "MANUAL").upper(), (body.get("scope") or "ENFORCEMENT").upper(), body["reason"].strip(),
                        until, by))["id"]
    audit("collection_hold", hid, "ADD", body, by)
    refresh([body["acc_no"]])
    return {"id": hid}


def release_hold(hid: int, by) -> dict:
    by = need_user(by)
    h = db.fetch_one("SELECT * FROM cis_collection_holds WHERE id=%s AND status='ACTIVE'", (hid,))
    if not h:
        raise HTTPException(404, "No active hold with that number")
    db.execute("UPDATE cis_collection_holds SET status='RELEASED', released_by=%s, released_at=now() WHERE id=%s", (by, hid))
    audit("collection_hold", hid, "RELEASE", {}, by)
    refresh([h["acc_no"]])
    return {"ok": True}


def add_vulnerable(body: dict, by) -> dict:
    by = need_user(by)
    kind = (body.get("kind") or "").upper()
    if kind not in VULNERABILITY:
        raise HTTPException(400, "Choose the kind of vulnerability")
    vid = db.fetch_one("""INSERT INTO cis_vulnerable (acc_no, kind, note, evidence, review_on, created_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                       (body["acc_no"], kind, body.get("note"), body.get("evidence"),
                        body.get("review_on") or (date.today() + timedelta(days=180)), by))["id"]
    audit("vulnerable", vid, "ADD", {"acc_no": body["acc_no"], "kind": kind}, by)
    refresh([body["acc_no"]])
    return {"id": vid}


def assign(body: dict, by) -> dict:
    by = need_user(by)
    owner = body.get("owner") or None
    from ..auth.workload import require_active
    require_active(owner, "officer")
    if owner and not db.fetch_one("SELECT 1 FROM sys_users WHERE lower(username)=lower(%s) AND active", (owner,)):
        raise HTTPException(400, "Unknown officer")
    n = db.execute("UPDATE cis_collection_cases SET owner=%s WHERE acc_no = ANY(%s)", (owner, body.get("acc_nos") or []))
    audit("collection_case", ",".join((body.get("acc_nos") or [])[:20]), "ASSIGN", {"owner": owner}, by)
    return {"ok": True, "updated": n}


# ------------------------------------------------------------------------------------------------ eligibility
def eligibility(acc_no: str, at: str = "ORDER", order: dict | None = None, now: datetime | None = None) -> dict:
    """The hard rules before a notice (NOTICE), an order (ORDER) or the cut itself (FIELD). The same function runs in the
    office and on the officer's phone, so a payment made this morning or a dispute raised an hour ago stops the cut."""
    s = settings()
    el = s["eligibility"]
    now = now or datetime.now()
    f = (_facts([acc_no]) or {}).get(acc_no)
    checks = []

    def chk(code, label, ok, detail="", blocking=True):
        checks.append({"code": code, "label": label, "ok": bool(ok), "detail": detail, "blocking": blocking})

    if not f:
        chk("ARREARS", "Arrears above the threshold", False, "the account owes nothing")
        return {"ok": False, "checks": checks, "at": now.isoformat(timespec="seconds"), "stage": at}
    a = f["acc"]
    st = refdata.status(a["status"] or "")
    chk("ACCOUNT", "Connected account that is pursued for debt",
        st.get("pursue_debt") and (st.get("grp") not in ("DISCONNECTED", "DORMANT", "CLOSED") or (order and order["status"] == "ORDERED" and at == "FIELD")),
        f"status {a['status']}")
    threshold = max(float(el["min_arrears"]), f["avg_bill"] * float(el["min_avg_bills"]))
    chk("ARREARS", f"Overdue at least KES {threshold:,.0f} (KES {el['min_arrears']:,} or {el['min_avg_bills']} average bill)",
        f["overdue"] >= threshold, f"overdue KES {f['overdue']:,.0f}")
    need_dpd = int(el["min_dpd"]) - (int(el["notice_days"]) if at == "NOTICE" else 0)
    chk("AGE", f"Oldest unpaid bill at least {need_dpd} days past due", f["dpd"] >= need_dpd, f"{f['dpd']} days")
    if at in ("ORDER", "FIELD"):
        if not order:
            chk("NOTICE", "Final notice served", False, "no notice on record")
        else:
            served = order.get("notice_at")
            days = (now.astimezone() - served).days if served else -1
            chk("NOTICE", f"Final notice served at least {el['notice_days']} days ago", served and days >= int(el["notice_days"]),
                f"served {served:%d %b %Y}" if served else "not served")
            if el.get("notice_proof"):
                proof = order.get("notice_proof") or _sms_proof(order)
                chk("NOTICE_PROOF", "Proof the notice reached the customer (SMS delivered, hand delivery or post)", bool(proof), proof or "none yet")
    chk("DISPUTE", "No open billing dispute", not f["disputes"], ", ".join(d["ref"] for d in f["disputes"]))
    chk("OUTAGE", "No supply interruption in the zone", not f["outage"], (f["outage"] or {}).get("ref") or "")
    chk("ARRANGEMENT", "No arrangement or promise in force", not f["plan"] and not f["ptp"],
        (f["plan"] or {}).get("plan_no") or (f"promise to {f['ptp']['due_date']}" if f["ptp"] else ""))
    manual = [h for h in f["holds"] if h["scope"] in ("ENFORCEMENT", "ALL")]
    m = _moratorium(a["zone"], s, now.date())
    chk("HOLD", "No hold or moratorium", not manual and not m, "; ".join([h["reason"] for h in manual] + ([m.get("reason")] if m else [])))
    pk = protected_kind(a["category"], s, f["vulnerable"])
    if pk:
        approved = bool(order and order.get("protected_approved_by"))
        chk("PROTECTED", "Protected customer: approved by a commercial manager", approved or at == "NOTICE",
            f"{VULNERABILITY.get(pk, pk.title())}" + (f" — approved by {order['protected_approved_by']}" if approved else ""), blocking=at != "NOTICE")
    if at in ("ORDER", "FIELD"):
        hrs = int(el["recent_payment_hours"])
        recent = db.fetch_one("""SELECT max(paid_at) t FROM cis_payments WHERE acc_no=%s AND status='POSTED' AND amount > 0
                                 AND paid_at > now() - make_interval(hours => %s)""", (acc_no, hrs))["t"]
        chk("RECENT_PAYMENT", f"No payment in the last {hrs} hours (could still be posting)", not recent, f"paid {recent:%d %b %H:%M}" if recent else "")
    if at == "FIELD":
        ok = _in_window(now, el["days"], int(el["from_hour"]), int(el["to_hour"]), s["holidays"])
        days = ", ".join(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d] for d in el["days"])
        chk("WINDOW", f"Permitted time ({days} {el['from_hour']:02d}:00–{el['to_hour']:02d}:00, not a public holiday)", ok, now.strftime("%a %d %b %H:%M"))
    elif at == "ORDER" and order and order.get("planned_on"):
        p = order["planned_on"] if isinstance(order["planned_on"], date) else date.fromisoformat(str(order["planned_on"]))
        chk("WINDOW", "Planned on a permitted day", p.weekday() in el["days"] and p.isoformat() not in s["holidays"], p.strftime("%a %d %b"))
    ok = all(c["ok"] for c in checks if c["blocking"])
    return {"ok": ok, "checks": checks, "at": now.isoformat(timespec="seconds"), "stage": at, "overdue": f["overdue"], "dpd": f["dpd"],
            "balance": f["balance"]}


def _sms_proof(order: dict) -> str | None:
    if not order.get("notice_sms_id"):
        return None
    r = db.fetch_one("SELECT status FROM cis_sms_outbox WHERE id=%s", (order["notice_sms_id"],))
    return "SMS_DELIVERED" if r and r["status"] in ("SENT", "DELIVERED", "Success") else None


# ------------------------------------------------------------------------------------------------ orders
def board(q: str = "", officer: str = "") -> dict:
    """Every open order by state, with the SLA clock and whether it is still eligible."""
    w, a = ["(d.status IN ('NOTICE','ORDERED','RECONNECT') OR (d.status='DISCONNECTED') OR (d.status IN ('RECONNECTED','CANCELLED','REMOVED') AND coalesce(d.reconnected_at, d.created_at) > now() - interval '14 days'))"], []
    if q:
        w.append("(d.acc_no ILIKE %s OR c.name ILIKE %s OR d.order_no ILIKE %s)"); a += [f"%{q}%"] * 3
    if officer:
        w.append("lower(d.assigned_to)=lower(%s)"); a.append(officer)
    rows = db.fetch_all(f"""SELECT d.*, c.name, c.zone, c.route, c.category, c.mobile, k.overdue overdue_now, k.balance balance_now, k.holds
                            FROM cis_disconnections d LEFT JOIN cis_accounts c USING (acc_no) LEFT JOIN cis_collection_cases k USING (acc_no)
                            WHERE {' AND '.join(w)} ORDER BY d.id DESC LIMIT 1500""", a)
    now = datetime.now().astimezone()
    cols = {"NOTICE": [], "READY": [], "ORDERED": [], "DISCONNECTED": [], "RECONNECT": [], "DONE": []}
    for r in rows:
        r["holds"] = r.get("holds") or []
        if r["status"] == "NOTICE":
            col = "READY" if r["notice_due"] and r["notice_due"] <= date.today() else "NOTICE"
        elif r["status"] in ("RECONNECTED", "CANCELLED", "REMOVED"):
            col = "DONE"
        else:
            col = r["status"]
        if r["status"] == "RECONNECT" and r["reconnect_due"]:
            r["sla_hours_left"] = round((r["reconnect_due"] - now).total_seconds() / 3600, 1)
        if r["status"] == "DISCONNECTED" and r["disconnected_at"]:
            r["days_off"] = (now - r["disconnected_at"]).days
        cols[col].append(r)
    alerts = db.fetch_all("SELECT * FROM cis_collection_alerts WHERE NOT seen ORDER BY id DESC LIMIT 50")
    officers = db.fetch_all("""SELECT u.username, p.name profile FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                               WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND (p.rights->'disconnections') ? 'edit' ORDER BY 1""")
    return {"columns": plain(cols), "alerts": plain(alerts), "officers": plain(officers), "codes": codes(), "counts": {k: len(v) for k, v in cols.items()}}


def issue_notices(body: dict, by) -> dict:
    """Final notices for chosen accounts — each one is checked against the notice rules first."""
    by = need_user(by)
    s = settings()
    accs = body.get("acc_nos") or []
    if not accs:
        raise HTTPException(400, "Choose the accounts")
    days = int(s["eligibility"]["notice_days"])
    due = date.today() + timedelta(days=days)
    made, skipped = [], []
    for acc in accs:
        if db.fetch_one("SELECT 1 FROM cis_disconnections WHERE acc_no=%s AND status IN ('NOTICE','ORDERED','DISCONNECTED','RECONNECT')", (acc,)):
            skipped.append({"acc_no": acc, "why": "already in the disconnection process"}); continue
        e = eligibility(acc, "NOTICE")
        if not e["ok"]:
            skipped.append({"acc_no": acc, "why": "; ".join(c["label"] for c in e["checks"] if c["blocking"] and not c["ok"])}); continue
        a = db.fetch_one("SELECT name, mobile FROM cis_accounts WHERE acc_no=%s", (acc,))
        with db.connect() as c:
            no = next_ref(c, "DC")
            msg = _render(s["templates"]["final"], order=no, name=_first(a["name"]), acc=acc, overdue=_fmt(e["overdue"]), due=due.strftime("%d %b %Y"))
            sms_id = queue_sms(c, a["mobile"], msg, acc, "final_notice", by)
            pk = next((x["detail"] for x in e["checks"] if x["code"] == "PROTECTED"), None)
            c.execute("""INSERT INTO cis_disconnections (order_no, acc_no, reason, balance, months_arrears, status, notice_at, notice_due, created_by,
                             notice_channel, notice_sms_id, eligibility, protected_kind)
                         VALUES (%s,%s,%s,%s,%s,'NOTICE',now(),%s,%s,%s,%s,%s,%s)""",
                      (no, acc, body.get("reason") or "ARREARS", e["balance"], None, due, by, "SMS" if sms_id else "NONE", sms_id,
                       json.dumps(e, default=str), pk))
            c.execute("""INSERT INTO cis_debt_actions (acc_no, kind, message, amount, outcome, by_user, stage, disposition)
                         VALUES (%s,'NOTICE',%s,%s,'SENT',%s,'ENFORCE','SENT')""", (acc, msg, e["overdue"], by))
            audit("disconnection", no, "NOTICE", {"due": due, "sms": sms_id}, by, c)
        made.append(no)
    if made:
        refresh(accs)
    return {"notices": len(made), "orders": made, "skipped": skipped, "due": due.isoformat()}


def serve_notice(did: int, body: dict, by) -> dict:
    """Proof of service: hand delivery (photo), registered post or email."""
    from .readings import _save_photo
    by = need_user(by)
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d or d["status"] != "NOTICE":
        raise HTTPException(400, "This order is not at notice stage")
    how = (body.get("proof") or "HAND_DELIVERED").upper()
    if how not in ("HAND_DELIVERED", "POSTED", "EMAIL", "SMS_DELIVERED"):
        raise HTTPException(400, "Choose how the notice was served")
    if how == "HAND_DELIVERED" and not body.get("photo"):
        raise HTTPException(400, "A photo of the served notice (or of it fixed at the premises) is required")
    photo = _save_photo(body["photo"]) if body.get("photo") else None
    db.execute("UPDATE cis_disconnections SET notice_proof=%s, notice_proof_at=now(), field_note=coalesce(%s, field_note), photo_before=coalesce(photo_before, %s) WHERE id=%s",
               (how, body.get("note"), photo, did))
    audit("disconnection", d["order_no"], "NOTICE_SERVED", {"proof": how}, by)
    return {"ok": True}


def order_orders(body: dict, by) -> dict:
    """Second person orders disconnections whose notice has run: each is re-checked and the check is kept with the order."""
    from .screening import _has
    by = need_user(by)
    officer = body.get("assigned_to")
    from ..auth.workload import require_active
    require_active(officer, "disconnection officer")
    if not officer or not db.fetch_one("SELECT 1 FROM sys_users WHERE username=%s AND active", (officer,)):
        raise HTTPException(400, "Assign the orders to an active disconnection officer")
    planned = body.get("planned_on") or None
    done, skipped = [], []
    for i in body.get("ids") or []:
        d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (i,))
        if not d or d["status"] != "NOTICE":
            skipped.append({"id": i, "why": "not at notice stage"}); continue
        if (d["created_by"] or "").lower() == by.lower():
            skipped.append({"id": i, "order_no": d["order_no"], "why": "you issued the notice: another person must order it"}); continue
        if planned:
            d = {**d, "planned_on": planned}
        if d.get("protected_kind") and not d.get("protected_approved_by"):
            if _has(by, "collections_l2", "approve"):
                d = {**d, "protected_approved_by": by}
            else:
                skipped.append({"id": i, "order_no": d["order_no"], "why": "protected customer: a commercial manager must order it"}); continue
        e = eligibility(d["acc_no"], "ORDER", d)
        if not e["ok"]:
            failed = [c for c in e["checks"] if c["blocking"] and not c["ok"]]
            if any(c["code"] in ("ARREARS",) for c in failed) and e.get("overdue", 0) < float(settings()["eligibility"]["min_arrears"]):
                db.execute("UPDATE cis_disconnections SET status='CANCELLED', cancel_code='PAID', cancel_reason='paid during the notice period', cancelled_by=%s WHERE id=%s", (by, i))
                skipped.append({"id": i, "order_no": d["order_no"], "why": "paid — cancelled"}); continue
            skipped.append({"id": i, "order_no": d["order_no"], "why": "; ".join(f"{c['label']} ({c['detail']})" if c["detail"] else c["label"] for c in failed)}); continue
        db.execute("""UPDATE cis_disconnections SET status='ORDERED', approved_by=%s, approved_at=now(), assigned_to=%s, planned_on=%s,
                      eligibility=%s, protected_approved_by=%s, dispatched_at=now() WHERE id=%s""",
                   (by, officer, planned, json.dumps(e, default=str), d.get("protected_approved_by"), i))
        audit("disconnection", d["order_no"], "ORDER", {"assigned_to": officer, "planned_on": planned}, by)
        done.append(d["order_no"])
    accs = [r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_disconnections WHERE order_no = ANY(%s)", (done,))]
    if accs:
        refresh(accs)
    return {"ordered": len(done), "orders": done, "skipped": skipped}


def cancel(did: int, body: dict, by) -> dict:
    by = need_user(by)
    code = (body.get("code") or "").upper()
    if code not in CANCEL_CODES:
        raise HTTPException(400, "Choose why the order is cancelled")
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d or d["status"] not in ("NOTICE", "ORDERED"):
        raise HTTPException(400, "Only a notice or an order can be cancelled")
    db.execute("UPDATE cis_disconnections SET status='CANCELLED', cancel_code=%s, cancelled_by=%s, cancel_reason=%s WHERE id=%s",
               (code, by, body.get("note") or CANCEL_CODES[code], did))
    audit("disconnection", d["order_no"], "CANCEL", {"code": code, "note": body.get("note")}, by)
    refresh([d["acc_no"]])
    return {"ok": True}


def _dist_m(lat1, lon1, lat2, lon2) -> float | None:
    if None in (lat1, lon1, lat2, lon2):
        return None
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * 6371000 * math.asin(math.sqrt(h)), 1)


def field_check(did: int) -> dict:
    """What the officer's phone shows before the cut: live balance and every rule, now."""
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d:
        raise HTTPException(404, "Order not found")
    e = eligibility(d["acc_no"], "FIELD", d)
    a = db.fetch_one("SELECT latitude, longitude, name, plot_no, landmark, meter_no FROM cis_accounts WHERE acc_no=%s", (d["acc_no"],))
    return {"order": plain(d), "eligibility": e, "account": plain(a), "geofence_m": settings()["geofence_m"], "codes": codes()}


def field_execute(did: int, body: dict, by) -> dict:
    """The officer at the meter: disconnect (live re-check, seal, photos before and after, GPS within the geofence),
    record why it could not be done, reconnect, or remove the meter."""
    from .readings import _save_photo
    by = need_user(by)
    s = settings()
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d:
        raise HTTPException(404, "Order not found")
    action = (body.get("action") or "DISCONNECT").upper()
    acc = db.fetch_one("SELECT acc_no, name, mobile, latitude, longitude, status FROM cis_accounts WHERE acc_no=%s", (d["acc_no"],))
    dist = _dist_m(acc["latitude"], acc["longitude"], body.get("latitude"), body.get("longitude"))
    geo_ok = dist is None or dist <= float(s["geofence_m"])
    if action in ("DISCONNECT", "REMOVE_METER", "RECONNECT"):
        if body.get("latitude") in (None, ""):
            raise HTTPException(400, "The phone's GPS position is required")
        if not geo_ok and not (body.get("gps_reason") or "").strip():
            raise HTTPException(400, f"You are {dist:,.0f} m from the premises on record (limit {s['geofence_m']} m): say why, or move closer")
    if action in ("DISCONNECT", "REMOVE_METER"):
        if d["status"] != "ORDERED":
            raise HTTPException(400, "This order is not approved for the field")
        e = eligibility(d["acc_no"], "FIELD", d)
        if not e["ok"]:
            failed = [c for c in e["checks"] if c["blocking"] and not c["ok"]]
            db.execute("UPDATE cis_disconnections SET field_eligibility=%s, attempts=attempts+1 WHERE id=%s", (json.dumps(e, default=str), did))
            audit("disconnection", d["order_no"], "BLOCKED", {"failed": [c["code"] for c in failed]}, by)
            raise HTTPException(409, "Do not disconnect: " + "; ".join(f"{c['label']} ({c['detail']})" if c["detail"] else c["label"] for c in failed))
        method = (body.get("method") or "VALVE_LOCKED").upper()
        if method not in METHODS:
            raise HTTPException(400, "Choose how the supply was cut")
        if action == "DISCONNECT" and not (body.get("seal_no") or "").strip():
            raise HTTPException(400, "Enter the number of the seal fitted")
        if not body.get("photo_before") or not body.get("photo"):
            raise HTTPException(400, "Photos before and after are required")
        if body.get("reading") in (None, ""):
            raise HTTPException(400, "Enter the meter reading at disconnection (it is the baseline for tamper checks)")
        pb, pa = _save_photo(body["photo_before"]), _save_photo(body["photo"])
        new_status = "DISCONNECTED" if action == "DISCONNECT" else "REMOVED"
        with db.connect() as c:
            c.execute("""UPDATE cis_disconnections SET status=%s, disconnected_by=%s, disconnected_at=now(), method=%s, reading=%s, latitude=%s,
                         longitude=%s, photo=%s, photo_before=%s, seal_no=%s, distance_m=%s, gps_reason=%s, field_note=%s, outcome_code='DISCONNECTED',
                         field_eligibility=%s, attempts=attempts+1 WHERE id=%s""",
                      (new_status, by, method, body["reading"], body["latitude"], body["longitude"], pa, pb, body.get("seal_no"), dist,
                       body.get("gps_reason"), body.get("note"), json.dumps(e, default=str), did))
            old = acc["status"]
            new = refdata.status_for("DISCONNECTED", "DISCONNECTED") if action == "DISCONNECT" else refdata.status_for("DORMANT", "NAWC")
            c.execute("UPDATE cis_accounts SET status=%s, water_disconnected=TRUE, updated_by=%s, updated_at=now() WHERE acc_no=%s", (new, by, d["acc_no"]))
            c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'status',%s,%s,%s,%s)",
                      (d["acc_no"], old, new, f"{'disconnection' if action == 'DISCONNECT' else 'meter removal'} {d['order_no']}", by))
            audit("disconnection", d["order_no"], new_status, {"method": method, "seal": body.get("seal_no"), "distance_m": dist, "reading": body["reading"]}, by, c)
    elif action == "OUTCOME":
        code = (body.get("outcome_code") or "").upper()
        if code not in FIELD_OUTCOMES or code == "DISCONNECTED":
            raise HTTPException(400, "Choose why the order could not be done")
        if d["status"] != "ORDERED":
            raise HTTPException(400, "This order is not open")
        db.execute("UPDATE cis_disconnections SET outcome_code=%s, field_note=%s, attempts=attempts+1, latitude=coalesce(%s, latitude), longitude=coalesce(%s, longitude) WHERE id=%s",
                   (code, body.get("note"), body.get("latitude") or None, body.get("longitude") or None, did))
        audit("disconnection", d["order_no"], "NOT_DONE", {"code": code, "note": body.get("note")}, by)
        if code == "PAID_ON_SITE":
            e = eligibility(d["acc_no"], "FIELD", d)
            if not next(c for c in e["checks"] if c["code"] == "ARREARS")["ok"] or not next((c for c in e["checks"] if c["code"] == "RECENT_PAYMENT"), {"ok": True})["ok"]:
                db.execute("UPDATE cis_disconnections SET status='CANCELLED', cancel_code='PAID', cancel_reason='paid — confirmed on site', cancelled_by=%s WHERE id=%s", (by, did))
            else:
                _alert("PAYMENT_CLAIM", d["order_no"], d["acc_no"], f"{d['order_no']}: customer showed a payment that is not on the account yet — check with cashiers")
        elif code == "PROTECTED_FOUND":
            add_vulnerable({"acc_no": d["acc_no"], "kind": body.get("vulnerability") or "MEDICAL", "note": f"found on site: {body.get('note') or ''}"}, by)
            db.execute("UPDATE cis_disconnections SET on_hold='Protected occupant found on site' WHERE id=%s", (did,))
        elif code == "DISPUTE_RAISED":
            db.execute("UPDATE cis_disconnections SET on_hold='Dispute raised on site' WHERE id=%s", (did,))
        elif code == "RESISTED":
            _alert("RESISTED", d["order_no"], d["acc_no"], f"{d['order_no']}: customer resisted — plan a supervised visit")
        n = db.fetch_one("SELECT attempts FROM cis_disconnections WHERE id=%s", (did,))["attempts"]
        if n >= int(s["max_attempts"]):
            _alert("ATTEMPTS", d["order_no"], d["acc_no"], f"{d['order_no']}: {n} unsuccessful attempts — supervisor to decide")
    elif action == "RECONNECT":
        if d["status"] != "RECONNECT":
            raise HTTPException(400, "This account is not cleared for reconnection")
        if not body.get("photo"):
            raise HTTPException(400, "A photo of the restored supply is required")
        photo = _save_photo(body["photo"])
        with db.connect() as c:
            c.execute("""UPDATE cis_disconnections SET status='RECONNECTED', reconnected_by=%s, reconnected_at=now(), reconnect_photo=%s,
                         reconnect_reading=%s, reconnect_seal=%s WHERE id=%s""", (by, photo, body.get("reading") or None, body.get("seal_removed") or d["seal_no"], did))
            on = refdata.status_for("ACTIVE", "ON")
            c.execute("UPDATE cis_accounts SET status=%s, water_disconnected=FALSE, updated_by=%s, updated_at=now() WHERE acc_no=%s", (on, by, d["acc_no"]))
            c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'status',%s,%s,%s,%s)",
                      (d["acc_no"], acc["status"], on, f"reconnection {d['order_no']}", by))
            audit("disconnection", d["order_no"], "RECONNECTED", {"reading": body.get("reading")}, by, c)
            c.execute("UPDATE cis_collection_alerts SET seen=TRUE WHERE ref=%s", (d["order_no"],))
    else:
        raise HTTPException(400, "Unknown action")
    refresh([d["acc_no"]])
    return {"ok": True, "distance_m": dist, "geofence_ok": geo_ok}


def reassign_order(did: int, body: dict, by) -> dict:
    """Give an order in the field (or a reconnection) to another officer, with the reason; the change is kept."""
    from .screening import _has
    by = need_user(by)
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d or d["status"] not in ("ORDERED", "RECONNECT"):
        raise HTTPException(400, "Only an order in the field or a reconnection can be re-assigned")
    if not _has(by, "disconnections", "approve"):
        raise HTTPException(403, "A supervisor re-assigns orders")
    to = (body.get("assigned_to") or "").strip()
    from ..auth.workload import require_active
    require_active(to, "disconnection officer")
    if not to or not db.fetch_one("""SELECT 1 FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id WHERE u.username=%s AND u.active
                                     AND p.rights->'disconnections' ? 'edit'""", (to,)):
        raise HTTPException(400, "Choose an active disconnection officer")
    if (d["assigned_to"] or "").lower() == to.lower():
        raise HTTPException(400, "The order is already with that officer")
    if not (body.get("reason") or "").strip():
        raise HTTPException(400, "Say why the order is re-assigned (leave, workload, conflict of interest…)")
    from .integrity import linked
    if linked(to, [d["acc_no"]]):
        raise HTTPException(403, f"{to} is linked to account {d['acc_no']}: choose another officer")
    planned = body.get("planned_on") or d["planned_on"]
    with db.connect() as c:
        c.execute("UPDATE cis_disconnections SET assigned_to=%s, planned_on=%s WHERE id=%s", (to, planned, did))
        c.execute("""INSERT INTO cis_order_assignments (order_id, order_no, from_user, to_user, planned_on, reason, by_user) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                  (did, d["order_no"], d["assigned_to"], to, planned, body["reason"].strip(), by))
        c.execute("UPDATE cis_collection_alerts SET seen=TRUE WHERE ref=%s AND kind IN ('ATTEMPTS','RESISTED')", (d["order_no"],))
        audit("disconnection", d["order_no"], "REASSIGN", {"from": d["assigned_to"], "to": to, "reason": body["reason"]}, by, c)
    return {"ok": True, "from": d["assigned_to"], "to": to}


def mark_wrongful(did: int, body: dict, by) -> dict:
    by = need_user(by)
    if not (body.get("note") or "").strip():
        raise HTTPException(400, "Explain why the disconnection was wrongful")
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d or not d["disconnected_at"]:
        raise HTTPException(400, "Only a disconnection that was carried out can be marked wrongful")
    db.execute("UPDATE cis_disconnections SET wrongful=TRUE, wrongful_note=%s WHERE id=%s", (body["note"], did))
    if d["status"] == "DISCONNECTED":
        request_reconnection(did, by, reason="wrongful", fee=False)
    audit("disconnection", d["order_no"], "WRONGFUL", {"note": body["note"]}, by)
    return {"ok": True}


def request_reconnection(did: int, by, reason: str = "paid", fee: bool = True, auto: bool = False) -> dict:
    """Cleared: the gazetted reconnection charge for the way the supply was cut is invoiced, the 24-hour clock starts
    and the customer is told."""
    from .billing import create_manual
    from .charges import charge
    s = settings()
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE id=%s", (did,))
    if not d or d["status"] != "DISCONNECTED":
        raise HTTPException(400, "The account is not disconnected")
    code = METHODS.get((d["method"] or "VALVE_LOCKED").upper(), METHODS["VALVE_LOCKED"])[1]
    inv = None
    if fee:
        ch = charge(code)
        if ch:
            try:
                inv = create_manual({"acc_nos": [d["acc_no"]], "lines": [{"bill_type": ch["bill_type"], "charge_code": code, "qty": 1}],
                                     "note": f"reconnection {d['order_no']}"}, by or "system")["invoices"][0]
            except HTTPException as e:
                log.warning("reconnection fee not invoiced for %s: %s", d["order_no"], e.detail)
    due = datetime.now().astimezone() + timedelta(hours=int(s["reconnect_sla_hours"]))
    with db.connect() as c:
        c.execute("""UPDATE cis_disconnections SET status='RECONNECT', reconnect_requested_by=%s, reconnect_requested_at=now(), reconnect_due=%s,
                     reconnection_invoice_no=%s, reconnect_fee_code=%s, assigned_to=coalesce(assigned_to, disconnected_by) WHERE id=%s""",
                  (by or "system", due, inv, code if inv else None, did))
        a = c.execute("SELECT name, mobile FROM cis_accounts WHERE acc_no=%s", (d["acc_no"],)).fetchone()
        if a:
            queue_sms(c, a[1], _render(s["templates"]["reconnect"], name=_first(a[0]), acc=d["acc_no"], hours=s["reconnect_sla_hours"], order=d["order_no"]),
                      d["acc_no"], "reconnect", by or "system")
        audit("disconnection", d["order_no"], "RECONNECT_REQUEST", {"invoice": inv, "fee_code": code if inv else None, "reason": reason, "automatic": auto,
                                                                   "due": due.isoformat()}, by or "system", c)
    return {"ok": True, "invoice": inv, "fee_code": code if inv else None, "due": due.isoformat()}


def _alert(kind: str, ref: str, acc_no: str | None, msg: str, to_user: str | None = None):
    db.execute("INSERT INTO cis_collection_alerts (kind, ref, acc_no, message, to_user) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (kind, ref) DO NOTHING",
               (kind, ref, acc_no, msg, to_user))


def sla_alerts() -> int:
    s = settings()
    n = 0
    now = datetime.now().astimezone()
    for d in db.fetch_all("SELECT * FROM cis_disconnections WHERE status='RECONNECT' AND reconnect_requested_at IS NOT NULL"):
        hrs = (now - d["reconnect_requested_at"]).total_seconds() / 3600
        for h in s["reconnect_alerts"]:
            if hrs >= h:
                _alert(f"RC{h}", d["order_no"], d["acc_no"], f"Reconnection {d['order_no']} waiting {hrs:.0f} h (SLA {s['reconnect_sla_hours']} h) — {d['assigned_to'] or 'unassigned'}",
                       d["assigned_to"]); n += 1
        if hrs >= int(s["reconnect_sla_hours"]):
            _alert("RC_BREACH", d["order_no"], d["acc_no"], f"Reconnection {d['order_no']} breached the {s['reconnect_sla_hours']} h SLA"); n += 1
    return n


def seen_alert(aid: int, by) -> dict:
    db.execute("UPDATE cis_collection_alerts SET seen=TRUE WHERE id=%s", (aid,))
    return {"ok": True}


def after_payment(acc_no: str, by):
    """Every receipt and arrangement: notices and orders of accounts that have paid are cancelled, disconnected accounts
    that are cleared go for reconnection (24-hour clock), and the case is re-scored."""
    s = settings()
    b = balances([acc_no]).get(acc_no)
    bal = float(b["balance"]) if b else 0.0
    f = (_facts([acc_no]) or {}).get(acc_no)
    overdue = f["overdue"] if f else 0.0
    on_plan = bool(db.fetch_one("SELECT 1 FROM cis_payment_plans WHERE acc_no=%s AND status='ACTIVE' AND plan_type='ARREARS'", (acc_no,)))
    threshold = float(s["eligibility"]["min_arrears"])
    for d in db.fetch_all("SELECT * FROM cis_disconnections WHERE acc_no=%s AND status IN ('NOTICE','ORDERED','DISCONNECTED')", (acc_no,)):
        if d["status"] in ("NOTICE", "ORDERED") and (overdue < threshold or on_plan):
            db.execute("UPDATE cis_disconnections SET status='CANCELLED', cancel_code=%s, cancel_reason=%s, cancelled_by=%s WHERE id=%s",
                       ("ARRANGEMENT" if on_plan else "PAID", "payment arrangement approved" if on_plan else "paid", by or "system", d["id"]))
        elif d["status"] == "DISCONNECTED" and d["kind"] == "DISCONNECT" and (bal <= float(setting_debt("reconnect_balance_max")) or overdue < 1 or on_plan):
            request_reconnection(d["id"], by or "system", reason="arrangement" if on_plan else "paid", auto=True)
    refresh([acc_no])


def setting_debt(k):
    from .revenue import settings as debt
    return debt().get(k, 0)


# ------------------------------------------------------------------------------------------------ tamper
def tamper_check(c, acc_no: str, cur, period, reading_id, reader):
    """A reading on a disconnected account that has moved on from the reading at disconnection: someone has
    reconnected without authority. A verification visit is created (source TAMPER)."""
    if cur in (None, ""):
        return None
    d = c.execute("""SELECT id, order_no, reading FROM cis_disconnections WHERE acc_no=%s AND status='DISCONNECTED' AND reading IS NOT NULL
                     ORDER BY id DESC LIMIT 1""", (acc_no,)).fetchone()
    if not d or float(cur) <= float(d[2]) + 1:
        return None
    from .screening import create_job
    return create_job(c, "VERIFY", acc_no, period, reading_id,
                      f"consumption on a disconnected account: {float(cur) - float(d[2]):.0f} m³ since {d[1]}", "TAMPER", reader or "system")


def tamper_scan() -> int:
    """Nightly sweep for the same, across readings and smart-meter reads that arrived some other way."""
    rows = db.fetch_all("""SELECT d.acc_no, d.order_no, d.reading base, r.cur_rdg, r.period, r.id rid FROM cis_disconnections d
                           JOIN LATERAL (SELECT id, cur_rdg, period FROM cis_readings x WHERE x.acc_no=d.acc_no AND x.captured_at > d.disconnected_at
                                         AND x.cur_rdg IS NOT NULL AND x.status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY x.captured_at DESC LIMIT 1) r ON TRUE
                           WHERE d.status='DISCONNECTED' AND d.reading IS NOT NULL AND r.cur_rdg > d.reading + 1
                             AND NOT EXISTS (SELECT 1 FROM cis_field_jobs j WHERE j.acc_no=d.acc_no AND j.source='TAMPER' AND j.created_at > d.disconnected_at)""")
    n = 0
    with db.connect() as c:
        for r in rows:
            if tamper_check(c, r["acc_no"], r["cur_rdg"], r["period"], r["rid"], "system"):
                n += 1
    return n


def on_tamper_confirmed(job: dict, by: str) -> dict | None:
    """Verification found self-reconnection: gazetted penalty invoiced, order flagged, and a new order to cut at the mains."""
    from .billing import create_manual
    from .charges import charge
    d = db.fetch_one("SELECT * FROM cis_disconnections WHERE acc_no=%s AND status IN ('DISCONNECTED','RECONNECT') ORDER BY id DESC LIMIT 1", (job["acc_no"],))
    if not d:
        return None
    ch = charge("PEN_SELF_RECON")
    inv = None
    if ch:
        inv = create_manual({"acc_nos": [d["acc_no"]], "lines": [{"bill_type": ch["bill_type"], "charge_code": "PEN_SELF_RECON", "qty": 1}],
                             "note": f"self-reconnection after {d['order_no']} (verification job {job['id']})"}, by)["invoices"][0]
    with db.connect() as c:
        c.execute("UPDATE cis_disconnections SET self_reconnected=TRUE, penalty_invoice_no=%s WHERE id=%s", (inv, d["id"]))
        no = next_ref(c, "DC")
        c.execute("""INSERT INTO cis_disconnections (order_no, acc_no, reason, balance, status, notice_at, notice_due, created_by, approved_by, approved_at,
                         assigned_to, notice_proof, field_note, dispatched_at)
                     VALUES (%s,%s,'SELF_RECONNECTION',%s,'ORDERED',now(),current_date,%s,%s,now(),%s,'NOT_REQUIRED',%s,now())""",
                  (no, d["acc_no"], d["balance"], by, by, d["disconnected_by"] or d["assigned_to"], f"re-disconnect at the mains after self-reconnection ({d['order_no']})"))
        audit("disconnection", d["order_no"], "SELF_RECONNECTED", {"penalty_invoice": inv, "new_order": no, "job": job["id"]}, by, c)
    _alert("SELF_RECON", d["order_no"], d["acc_no"], f"Self-reconnection confirmed on {d['acc_no']}: penalty {inv or '-'} and order {no} to cut at the mains")
    refresh([d["acc_no"]])
    return {"penalty_invoice": inv, "order": no}


# ------------------------------------------------------------------------------------------------ arrangements
def _level_for(amount: float, s: dict) -> str:
    for lim, lv in s["approval"]:
        if lim is None or amount <= float(lim):
            return lv
    return "MD"


LEVEL_RIGHT = {"SUPERVISOR": ("debt", "approve"), "MANAGER": ("collections_l2", "approve"), "MD": ("collections_l3", "approve")}
LEVEL_LABEL = {"AUTO": "Within policy — approved automatically", "SUPERVISOR": "Credit control supervisor",
               "MANAGER": "Commercial manager", "MD": "Managing director"}


def arrangement_quote(acc_no: str, segment: str | None, down, months) -> dict:
    """Policy for the customer's segment, the down payment and the schedule (instalment + the monthly bill)."""
    from .accounts import balance
    s = settings()
    a = db.fetch_one("SELECT acc_no, category, name FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not a:
        raise HTTPException(404, "Account not found")
    seg = (segment or "").upper() or ("HARDSHIP" if db.fetch_one("SELECT 1 FROM cis_vulnerable WHERE acc_no=%s AND kind='HARDSHIP' AND status='ACTIVE'", (acc_no,))
                                      else segment_of(a["category"]))
    pol = s["arrangements"].get(seg)
    if not pol:
        raise HTTPException(400, "Unknown customer segment")
    bal = float(balance(acc_no)["balance"])
    if bal <= 0:
        raise HTTPException(400, "The account owes nothing")
    k = db.fetch_one("SELECT avg_bill FROM cis_collection_cases WHERE acc_no=%s", (acc_no,))
    months = int(months or pol["max_months"])
    if not 1 <= months <= int(pol["max_months"]):
        raise HTTPException(400, f"{pol['label']}: 1 to {pol['max_months']} months")
    min_down = round(bal * float(pol["min_down_pct"]) / 100, 2)
    down = float(down) if down not in (None, "") else min_down
    if down < min_down - 0.5:
        raise HTTPException(400, f"The down payment must be at least KES {min_down:,.0f} ({pol['min_down_pct']} % for {pol['label'].lower()})")
    if down > bal:
        raise HTTPException(400, "The down payment is more than the balance")
    inst = round((bal - down) / months, 2)
    recent = db.fetch_one("""SELECT count(*) n FROM cis_payment_plans WHERE acc_no=%s AND plan_type='ARREARS' AND created_at > now() - interval '12 months'
                             AND status NOT IN ('CANCELLED')""", (acc_no,))["n"]
    active = db.fetch_one("SELECT plan_no FROM cis_payment_plans WHERE acc_no=%s AND plan_type='ARREARS' AND status IN ('ACTIVE','PENDING')", (acc_no,))
    first = (date.today().replace(day=1) + timedelta(days=32)).replace(day=10)
    sched = [{"n": 0, "due": (date.today() + timedelta(days=3)).isoformat(), "amount": down, "label": "Down payment"}] if down > 0 else []
    d = first
    for n in range(1, months + 1):
        sched.append({"n": n, "due": d.isoformat(), "amount": inst, "label": f"Instalment {n}"})
        d = (d.replace(day=1) + timedelta(days=32)).replace(day=10)
    lv = _level_for(bal, s)
    blockers = []
    if active:
        blockers.append(f"arrangement {active['plan_no']} is already in force")
    if recent >= int(s["max_plans_12m"]):
        blockers.append(f"{recent} arrangements in the last 12 months (limit {s['max_plans_12m']})")
    return {"acc_no": acc_no, "segment": seg, "policy": pol, "balance": bal, "down_payment": down, "min_down": min_down, "months": months,
            "instalment": inst, "avg_bill": float((k or {}).get("avg_bill") or 0), "monthly_commitment": round(inst + float((k or {}).get("avg_bill") or 0), 2),
            "schedule": sched, "approval_level": lv, "approval_label": LEVEL_LABEL[lv], "blockers": blockers, "segments": {x: p["label"] for x, p in s["arrangements"].items()}}


def _otp(phone: str | None) -> tuple[str, str]:
    code = f"{secrets.randbelow(10**6):06d}"
    return code, hashlib.sha256(f"{phone}:{code}".encode()).hexdigest()


def arrangement_create(body: dict, by, channel: str = "OFFICE") -> dict:
    """Offer an arrangement: the customer accepts it with a one-time code sent to their phone (or a signed form), and it
    is approved at the level its amount requires. It takes effect when both are done."""
    by = need_user(by)
    s = settings()
    acc = body["acc_no"]
    q = arrangement_quote(acc, body.get("segment"), body.get("down_payment"), body.get("months"))
    if q["blockers"] and not (body.get("override_reason") or "").strip():
        raise HTTPException(400, "Not allowed: " + "; ".join(q["blockers"]) + " (a manager may override with a reason)")
    if q["blockers"]:
        from .screening import _has
        if not _has(by, "collections_l2", "approve"):
            raise HTTPException(403, "Only a commercial manager may override the arrangement limits")
    reason = (body.get("reason_code") or "").upper() or None
    a = db.fetch_one("SELECT name, mobile FROM cis_accounts WHERE acc_no=%s", (acc,))
    phone = phone254(body.get("phone") or a["mobile"])
    accepted = channel == "PORTAL" or (body.get("acceptance") == "SIGNED" and body.get("signed_form"))
    code, h = _otp(phone)
    if not accepted and not phone:
        raise HTTPException(400, "The customer has no valid mobile number for the acceptance code: use a signed form instead")
    with db.connect() as c:
        no = next_ref(c, "PP")
        pid = c.execute("""INSERT INTO cis_payment_plans (plan_no, acc_no, arrears, down_payment, installments, installment, start_date, note, created_by,
                               plan_type, segment, reason_code, approval_level, otp_hash, otp_expires, accepted_at, accepted_via, channel)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'ARREARS',%s,%s,%s,%s,now() + interval '30 minutes',%s,%s,%s) RETURNING id""",
                        (no, acc, q["balance"], q["down_payment"], q["months"], q["instalment"], next(x["due"] for x in q["schedule"] if x["n"] >= 1),
                         (body.get("note") or "") + (f" [override: {body['override_reason']}]" if q["blockers"] else ""), by, q["segment"], reason,
                         q["approval_level"], None if accepted else h, datetime.now() if accepted else None,
                         channel if channel == "PORTAL" else ("SIGNED_FORM" if accepted else None), channel)).fetchone()[0]
        for x in q["schedule"]:
            c.execute("INSERT INTO cis_plan_installments (plan_id, n, due_date, amount) VALUES (%s,%s,%s,%s)", (pid, x["n"], x["due"], x["amount"]))
        if not accepted:
            queue_sms(c, phone, _render(s["templates"]["plan_otp"], name=_first(a["name"]), plan=no, acc=acc, down=_fmt(q["down_payment"]),
                                        instalment=_fmt(q["instalment"]), n=q["months"], code=code), acc, "plan_otp", by)
        c.execute("""INSERT INTO cis_debt_actions (acc_no, kind, amount, outcome, note, by_user, disposition, rpc, reason_code)
                     VALUES (%s,%s,%s,'ARRANGEMENT',%s,%s,'RPC_ARRANGEMENT',TRUE,%s)""",
                  (acc, "PORTAL" if channel == "PORTAL" else "CALL", q["balance"], f"arrangement {no} offered ({q['segment'].lower()}, {q['months']} months)", by, reason))
        audit("payment_plan", no, "CREATE", {k: q[k] for k in ("segment", "balance", "down_payment", "months", "instalment", "approval_level")}, by, c)
    out = {"id": pid, "plan_no": no, **{k: q[k] for k in ("balance", "down_payment", "months", "instalment", "approval_level", "approval_label")},
           "accepted": bool(accepted)}
    if not accepted and not sms_configured() and os.getenv("PORTAL_SHOW_OTP", "").lower() in ("1", "true", "yes"):
        out["dev_code"] = code
    _maybe_activate(pid, by)
    out["status"] = db.fetch_one("SELECT status FROM cis_payment_plans WHERE id=%s", (pid,))["status"]
    return out


def arrangement_accept(pid: int, code: str, by) -> dict:
    by = need_user(by)
    p = db.fetch_one("SELECT p.*, a.mobile FROM cis_payment_plans p JOIN cis_accounts a USING (acc_no) WHERE p.id=%s", (pid,))
    if not p or p["status"] != "PENDING":
        raise HTTPException(400, "No arrangement waiting for acceptance")
    if p["accepted_at"]:
        return {"ok": True, "status": p["status"]}
    if not p["otp_expires"] or p["otp_expires"] < datetime.now().astimezone():
        raise HTTPException(400, "The code has expired: resend it")
    ok = False
    for ph in {phone254(p["mobile"])} | {r["to_phone"] for r in db.fetch_all("SELECT to_phone FROM cis_sms_outbox WHERE acc_no=%s AND kind='plan_otp' ORDER BY id DESC LIMIT 3", (p["acc_no"],))}:
        if secrets.compare_digest(hashlib.sha256(f"{ph}:{str(code).strip()}".encode()).hexdigest(), p["otp_hash"] or ""):
            ok = True
    if not ok:
        raise HTTPException(400, "Wrong code")
    db.execute("UPDATE cis_payment_plans SET accepted_at=now(), accepted_via='OTP', otp_hash=NULL WHERE id=%s", (pid,))
    audit("payment_plan", p["plan_no"], "ACCEPTED", {"via": "OTP"}, by)
    _maybe_activate(pid, by)
    return {"ok": True, "status": db.fetch_one("SELECT status FROM cis_payment_plans WHERE id=%s", (pid,))["status"]}


def arrangement_resend(pid: int, by) -> dict:
    by = need_user(by)
    s = settings()
    p = db.fetch_one("SELECT p.*, a.mobile, a.name FROM cis_payment_plans p JOIN cis_accounts a USING (acc_no) WHERE p.id=%s", (pid,))
    if not p or p["status"] != "PENDING" or p["accepted_at"]:
        raise HTTPException(400, "Nothing to accept")
    phone = phone254(p["mobile"])
    code, h = _otp(phone)
    db.execute("UPDATE cis_payment_plans SET otp_hash=%s, otp_expires=now() + interval '30 minutes' WHERE id=%s", (h, pid))
    with db.connect() as c:
        queue_sms(c, phone, _render(s["templates"]["plan_otp"], name=_first(p["name"]), plan=p["plan_no"], acc=p["acc_no"], down=_fmt(p["down_payment"]),
                                    instalment=_fmt(p["installment"]), n=p["installments"], code=code), p["acc_no"], "plan_otp", by)
    out = {"ok": True}
    if not sms_configured() and os.getenv("PORTAL_SHOW_OTP", "").lower() in ("1", "true", "yes"):
        out["dev_code"] = code
    return out


def arrangement_decide(pid: int, approve: bool, note: str | None, by) -> dict:
    from .screening import _has
    by = need_user(by)
    p = db.fetch_one("SELECT * FROM cis_payment_plans WHERE id=%s", (pid,))
    if not p or p["status"] != "PENDING":
        raise HTTPException(400, "No arrangement waiting for approval")
    not_same(p["created_by"], by, "set up this arrangement")
    lv = p["approval_level"] or "SUPERVISOR"
    if approve and lv in LEVEL_RIGHT:
        mod, act = LEVEL_RIGHT[lv]
        if not _has(by, mod, act):
            raise HTTPException(403, f"This arrangement (KES {float(p['arrears']):,.0f}) needs approval by the {LEVEL_LABEL[lv].lower()}")
    if not approve:
        db.execute("UPDATE cis_payment_plans SET status='CANCELLED', approved_by=%s, approved_at=now(), note=concat_ws(' | ', note, %s::text), ended_at=now() WHERE id=%s",
                   (by, note, pid))
        audit("payment_plan", p["plan_no"], "REJECT", {"note": note}, by)
        refresh([p["acc_no"]])
        return {"status": "CANCELLED"}
    db.execute("UPDATE cis_payment_plans SET approved_by=%s, approved_at=now(), note=concat_ws(' | ', note, %s::text) WHERE id=%s", (by, note, pid))
    audit("payment_plan", p["plan_no"], "APPROVE", {"level": lv, "note": note}, by)
    _maybe_activate(pid, by)
    return {"status": db.fetch_one("SELECT status FROM cis_payment_plans WHERE id=%s", (pid,))["status"]}


def _maybe_activate(pid: int, by):
    s = settings()
    p = db.fetch_one("SELECT p.*, a.name, a.mobile FROM cis_payment_plans p JOIN cis_accounts a USING (acc_no) WHERE p.id=%s", (pid,))
    if not p or p["status"] != "PENDING" or not p["accepted_at"]:
        return
    if p["approval_level"] != "AUTO" and not p["approved_by"]:
        return
    with db.connect() as c:
        c.execute("UPDATE cis_payment_plans SET status='ACTIVE', approved_by=coalesce(approved_by, 'policy'), approved_at=coalesce(approved_at, now()) WHERE id=%s", (pid,))
        first = c.execute("SELECT min(due_date) FROM cis_plan_installments WHERE plan_id=%s AND n >= 1", (pid,)).fetchone()[0]
        queue_sms(c, p["mobile"], _render(s["templates"]["plan_active"], name=_first(p["name"]), plan=p["plan_no"], acc=p["acc_no"],
                                          instalment=_fmt(p["installment"]), n=p["installments"], first=(first or date.today()).strftime("%d %b %Y")),
                  p["acc_no"], "plan", by)
        audit("payment_plan", p["plan_no"], "ACTIVE", {"approval_level": p["approval_level"]}, by, c)
    if float(p["down_payment"] or 0) > 0 and mpesa_configured() and phone254(p["mobile"]):
        from .revenue import _stk
        with db.connect() as c:
            _stk(c, p["acc_no"], phone254(p["mobile"]), float(p["down_payment"]), "PLAN_DOWN", by)
    after_payment(p["acc_no"], by)


def _paid_since(acc_no: str, since: datetime) -> float:
    from .revenue import _paid_since as ps
    return ps(acc_no, since)


def refresh_plans(acc_no: str | None = None) -> dict:
    """Allocate receipts to the schedule; a missed instalment past the grace days earns a warning, a second one ends
    the arrangement and the account returns to enforcement. A kept arrangement earns a waiver of penalties."""
    s = settings()
    grace = int(s["grace_days"])
    rows = db.fetch_all("SELECT p.*, a.name, a.mobile FROM cis_payment_plans p JOIN cis_accounts a USING (acc_no) WHERE p.status='ACTIVE' AND p.plan_type='ARREARS'"
                        + (" AND p.acc_no=%s" if acc_no else ""), (acc_no,) if acc_no else None)
    out = {"checked": len(rows), "completed": 0, "defaulted": 0, "warned": 0}
    today = date.today()
    for p in rows:
        inst = db.fetch_all("SELECT * FROM cis_plan_installments WHERE plan_id=%s ORDER BY n", (p["id"],))
        paid = _paid_since(p["acc_no"], p["created_at"])
        if not any(i["n"] == 0 for i in inst):          # arrangements made before v4.2: the down payment was taken before approval
            paid = _paid_since(p["acc_no"], p["approved_at"] or p["created_at"]) - float(p["down_payment"] or 0)
        left = paid
        misses = 0
        overdue_amt = 0.0
        for i in inst:
            got = min(float(i["amount"]), max(0.0, left))
            left -= got
            short = float(i["amount"]) - got
            st = "PAID" if short <= 0.5 else ("LATE" if i["due_date"] < today else "DUE")
            if st == "LATE" and i["due_date"] + timedelta(days=grace) < today:
                misses += 1
                overdue_amt += short
            db.execute("UPDATE cis_plan_installments SET paid=%s, status=%s WHERE plan_id=%s AND n=%s", (got, st, p["id"], i["n"]))
        total = sum(float(i["amount"]) for i in inst)
        with db.connect() as c:
            if paid >= total - 0.5:
                c.execute("UPDATE cis_payment_plans SET status='COMPLETED', misses=%s, ended_at=now() WHERE id=%s", (misses, p["id"]))
                audit("payment_plan", p["plan_no"], "COMPLETED", {}, "system", c)
                out["completed"] += 1
                done = True
            elif misses >= int(s["max_misses"]):
                c.execute("UPDATE cis_payment_plans SET status='DEFAULTED', misses=%s, ended_at=now() WHERE id=%s", (misses, p["id"]))
                b = balances([p["acc_no"]]).get(p["acc_no"]) or {"balance": 0}
                queue_sms(c, p["mobile"], _render(s["templates"]["plan_default"], name=_first(p["name"]), plan=p["plan_no"], acc=p["acc_no"],
                                                  balance=_fmt(b["balance"])), p["acc_no"], "plan_default", "system")
                audit("payment_plan", p["plan_no"], "DEFAULTED", {"misses": misses}, "system", c)
                out["defaulted"] += 1
                done = False
            else:
                done = False
                c.execute("UPDATE cis_payment_plans SET misses=%s WHERE id=%s", (misses, p["id"]))
                if misses >= 1 and not p["warned_at"]:
                    queue_sms(c, p["mobile"], _render(s["templates"]["plan_warning"], name=_first(p["name"]), plan=p["plan_no"], acc=p["acc_no"],
                                                      due=_fmt(overdue_amt), grace=grace), p["acc_no"], "plan_warning", "system")
                    c.execute("UPDATE cis_payment_plans SET warned_at=now() WHERE id=%s", (p["id"],))
                    out["warned"] += 1
        if done:
            _earned_waiver(p)
    return out


def _earned_waiver(p: dict):
    """A kept arrangement earns a credit of part of the penalties and reconnection fees charged in the 12 months before it."""
    s = settings()
    pct = float(s["earned_waiver_pct"])
    if pct <= 0:
        return
    pen = db.fetch_one("""SELECT coalesce(sum(l.amount),0) s FROM cis_invoice_lines l JOIN cis_invoices i ON i.id=l.invoice_id
                          WHERE i.acc_no=%s AND i.status <> 'CANCELLED' AND i.inv_date > %s::date - 365
                            AND l.bill_type IN ('RECONNECTION_FEE_WATER','RECONNECTION_FEE_SEWER','OTHER_PENALTIES','TURN_OFF_FEE')""",
                       (p["acc_no"], p["created_at"]))["s"]
    amt = round(float(pen) * pct / 100, 2)
    if amt < 1:
        return
    from .adjustments import create
    try:
        r = create({"acc_no": p["acc_no"], "kind": "CREDIT", "category": "WAIVER", "ticket_ref": None,
                    "particulars": f"Earned waiver: arrangement {p['plan_no']} kept in full ({pct:.0f}% of penalties and reconnection fees)",
                    "lines": [{"bill_type": "MISCELLANEOUS", "mode": "AMOUNT", "qty": 1, "rate": amt, "description": f"Earned waiver {p['plan_no']}"}]}, "system")
        db.execute("UPDATE cis_payment_plans SET waiver_adj_no=%s WHERE id=%s", (r["adj_no"], p["id"]))
    except HTTPException as e:
        log.warning("earned waiver for %s not raised: %s", p["plan_no"], e.detail)


def arrangements(status: str = "", level: str = "", by: str | None = None) -> dict:
    refresh_plans()
    w, a = ["p.plan_type='ARREARS'"], []
    if status == "INBOX":
        w.append("p.status='PENDING'")
    elif status == "AT_RISK":
        w.append("p.status='ACTIVE' AND p.misses >= 1")
    elif status:
        w.append("p.status=%s"); a.append(status)
    if level:
        w.append("p.approval_level=%s"); a.append(level)
    rows = db.fetch_all(f"""SELECT p.id, p.plan_no, p.acc_no, c.name, p.arrears, p.down_payment, p.installments, p.installment, p.status, p.segment,
                                   p.approval_level, p.accepted_at, p.accepted_via, p.approved_by, p.created_by, p.created_at, p.misses, p.channel, p.reason_code,
                                   (SELECT coalesce(sum(paid),0) FROM cis_plan_installments i WHERE i.plan_id=p.id) paid,
                                   (SELECT min(due_date) FROM cis_plan_installments i WHERE i.plan_id=p.id AND i.status IN ('DUE','LATE')) next_due
                            FROM cis_payment_plans p LEFT JOIN cis_accounts c USING (acc_no) WHERE {' AND '.join(w)} ORDER BY p.id DESC LIMIT 400""", a)
    counts = db.fetch_all("SELECT status, count(*) n, sum(arrears) arrears FROM cis_payment_plans WHERE plan_type='ARREARS' GROUP BY 1")
    return {"rows": plain(rows), "counts": plain(counts), "levels": LEVEL_LABEL}


def arrangement_detail(pid: int) -> dict:
    p = db.fetch_one("SELECT p.*, c.name, c.mobile FROM cis_payment_plans p LEFT JOIN cis_accounts c USING (acc_no) WHERE p.id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Arrangement not found")
    p.pop("otp_hash", None)
    return {"plan": plain(p), "installments": plain(db.fetch_all("SELECT * FROM cis_plan_installments WHERE plan_id=%s ORDER BY n", (pid,))),
            "levels": LEVEL_LABEL}


# ------------------------------------------------------------------------------------------------ KPIs
def _month_add(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


SNAP_SQL = """
WITH b AS (SELECT acc_no, closing_bal bal, category FROM billing_listing WHERE period=%(m)s AND stage='POSTED' AND closing_bal > 0),
ch AS (SELECT l.acc_no, l.period d, l.total_bill amount FROM billing_listing l JOIN b USING (acc_no)
       WHERE l.stage='POSTED' AND l.period <= %(m)s AND l.period > %(m)s::date - interval '30 months' AND l.total_bill > 0),
r AS (SELECT ch.*, b.bal, sum(ch.amount) OVER (PARTITION BY ch.acc_no ORDER BY ch.d DESC ROWS UNBOUNDED PRECEDING) cum FROM ch JOIN b USING (acc_no)),
o AS (SELECT acc_no, min(d) oldest, sum(least(amount, bal - (cum - amount))) covered FROM r WHERE cum - amount < bal GROUP BY 1)
SELECT b.acc_no, b.bal, b.category, o.oldest, coalesce(o.covered, 0) covered FROM b LEFT JOIN o USING (acc_no)
"""


def snapshot(backfill_months: int = 12) -> dict:
    """Month-end ageing per account: from the legacy listing for past months (closing balance) and from the live cases
    for the current month. Roll and cure rates are read from consecutive snapshots."""
    s = settings()
    due = int(s["due_days"])
    this = date.today().replace(day=1)
    made = []
    have = {r["month"] for r in db.fetch_all("SELECT DISTINCT month FROM cis_collection_snapshots")}
    legacy = {r["period"] for r in db.fetch_all("SELECT DISTINCT period FROM billing_listing WHERE stage='POSTED' AND period >= %s", (_month_add(this, -backfill_months),))}
    for m in sorted(legacy):
        if m in have or m >= this:
            continue
        asof = _month_add(m, 1) - timedelta(days=1)
        rows = db.fetch_all(SNAP_SQL, {"m": m})
        vals = []
        for r in rows:
            if r["oldest"] is None or float(r["covered"]) < float(r["bal"]) - 0.5:
                dpd = 400
            else:
                dpd = max(0, (asof - (_month_add(r["oldest"], 1) - timedelta(days=1) + timedelta(days=due))).days)
            vals.append((m, r["acc_no"], r["bal"], bucket_of(dpd), dpd, segment_of(r["category"])))
        with db.connect() as c:
            with c.cursor() as cur:
                cur.executemany("INSERT INTO cis_collection_snapshots VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", vals)
        made.append(m.isoformat())
    db.execute("DELETE FROM cis_collection_snapshots WHERE month=%s", (this,))
    db.execute("""INSERT INTO cis_collection_snapshots (month, acc_no, balance, bucket, dpd, segment)
                  SELECT %s, acc_no, balance, CASE WHEN dpd <= 0 THEN 'CURRENT' WHEN dpd <= 30 THEN '1-30' WHEN dpd <= 60 THEN '31-60'
                         WHEN dpd <= 90 THEN '61-90' WHEN dpd <= 180 THEN '91-180' WHEN dpd <= 365 THEN '181-365' ELSE '365+' END, dpd, segment
                  FROM cis_collection_cases WHERE status='OPEN' AND balance > 0""", (this,))
    return {"backfilled": made, "current": this.isoformat()}


def roll_rates(months: int = 6) -> dict:
    ms = [r["month"] for r in db.fetch_all("SELECT DISTINCT month FROM cis_collection_snapshots ORDER BY 1 DESC LIMIT %s", (months + 1,))][::-1]
    if len(ms) < 2:
        return {"months": [], "matrix": [], "trend": []}
    trend = []
    matrix = []
    for a, b in zip(ms, ms[1:]):
        rows = db.fetch_all("""SELECT x.bucket f, coalesce(y.bucket, 'CLEARED') t, count(*) n, sum(x.balance) bal
                               FROM cis_collection_snapshots x LEFT JOIN cis_collection_snapshots y ON y.acc_no=x.acc_no AND y.month=%s
                               WHERE x.month=%s GROUP BY 1, 2""", (b, a))
        tot: dict = {}
        for r in rows:
            tot.setdefault(r["f"], 0)
            tot[r["f"]] += r["n"]
        order = {k: i for i, k in enumerate(BUCKETS)}
        fwd = {}
        cure = {}
        for f in BUCKETS[:-1]:
            n = tot.get(f, 0)
            if not n:
                continue
            worse = sum(r["n"] for r in rows if r["f"] == f and r["t"] != "CLEARED" and order.get(r["t"], 0) > order[f])
            cured = sum(r["n"] for r in rows if r["f"] == f and r["t"] in ("CLEARED", "CURRENT"))
            fwd[f] = round(100 * worse / n, 1)
            cure[f] = round(100 * cured / n, 1)
        trend.append({"month": f"{a:%b} → {b:%b %Y}", **{f"roll_{k}": v for k, v in fwd.items()}, **{f"cure_{k}": v for k, v in cure.items()}})
        if b == ms[-1]:
            for f in BUCKETS:
                n = tot.get(f, 0)
                if not n:
                    continue
                row = {"from": f, "n": n}
                for t in BUCKETS + ["CLEARED"]:
                    row[t] = round(100 * sum(r["n"] for r in rows if r["f"] == f and r["t"] == t) / n, 1)
                matrix.append(row)
    return {"months": [m.isoformat() for m in ms], "matrix": matrix, "trend": trend, "from": ms[-2].isoformat(), "to": ms[-1].isoformat()}


def efficiency(months: int = 12) -> list:
    """Collection efficiency = cash collected in the month / amount billed in the month."""
    this = date.today().replace(day=1)
    start = _month_add(this, -(months - 1))
    billed = {r["m"]: float(r["s"]) for r in db.fetch_all(
        """SELECT m, sum(s) s FROM (SELECT period m, sum(total_bill) s FROM billing_listing WHERE stage='POSTED' AND period >= %s GROUP BY 1
             UNION ALL SELECT period, sum(amount) FROM cis_invoices WHERE kind='PERIODIC' AND status <> 'CANCELLED' AND period >= %s
               AND period NOT IN (SELECT DISTINCT period FROM billing_listing WHERE stage='POSTED' AND period >= %s) GROUP BY 1) x GROUP BY 1""",
        (start, start, start))}
    coll = {r["m"]: float(r["s"]) for r in db.fetch_all(
        """SELECT m, sum(s) s FROM (SELECT date_trunc('month', rcpt_date)::date m, sum(amount) s FROM collections WHERE origin='FILE' AND rcpt_date >= %s GROUP BY 1
             UNION ALL SELECT date_trunc('month', paid_at)::date, sum(amount) FROM cis_payments WHERE status='POSTED' AND amount > 0 AND paid_at >= %s
             GROUP BY 1) x GROUP BY 1""", (start, start))}
    out = []
    for i in range(months):
        m = _month_add(start, i)
        b, c = billed.get(m, 0.0), coll.get(m, 0.0)
        e = round(100 * c / b, 1) if b else None
        out.append({"month": m.strftime("%b %Y"), "billed": round(b), "collected": round(c),
                    "efficiency": e if e is not None and e <= 250 else None})      # a month whose bills are not out yet has no ratio
    return out


def dashboard() -> dict:
    s = settings()
    agg = db.fetch_one("""SELECT count(*) n, coalesce(sum(balance),0) bal, coalesce(sum(overdue),0) od FROM cis_collection_cases WHERE status='OPEN'""")
    ageing_ = {b: 0.0 for b in BUCKETS}
    for r in db.fetch_all("SELECT ageing FROM cis_collection_cases WHERE status='OPEN'"):
        for k, v in (r["ageing"] or {}).items():
            ageing_[k] = ageing_.get(k, 0) + float(v)
    eff = efficiency(12)
    billed12 = sum(x["billed"] for x in eff)
    last3 = [x["efficiency"] for x in eff[-4:-1] if x["efficiency"] is not None]
    act = db.fetch_one("""SELECT count(*) FILTER (WHERE kind IN ('CALL','VISIT')) attempts, count(*) FILTER (WHERE kind IN ('CALL','VISIT') AND rpc) rpc,
                                 count(*) FILTER (WHERE disposition='RPC_PTP') ptp, count(*) FILTER (WHERE kind='SMS') sms
                          FROM cis_debt_actions WHERE at > now() - interval '30 days'""")
    ptp = db.fetch_one("""SELECT count(*) FILTER (WHERE status='KEPT') kept, count(*) FILTER (WHERE status IN ('BROKEN','PARTIAL')) broken,
                                 coalesce(sum(amount) FILTER (WHERE status='OPEN'),0) open_amt FROM cis_promises WHERE created_at > now() - interval '180 days'""")
    pl = db.fetch_one("""SELECT count(*) FILTER (WHERE status='COMPLETED') done, count(*) FILTER (WHERE status='DEFAULTED') dflt,
                                count(*) FILTER (WHERE status='ACTIVE') active, count(*) FILTER (WHERE status='ACTIVE' AND misses=0) on_track
                         FROM cis_payment_plans WHERE plan_type='ARREARS'""")
    dc = db.fetch_one("""SELECT count(*) FILTER (WHERE disconnected_at > now() - interval '90 days') done,
                                count(*) FILTER (WHERE disconnected_at > now() - interval '90 days' AND (status IN ('RECONNECT','RECONNECTED') OR wrongful IS FALSE AND EXISTS (
                                   SELECT 1 FROM cis_payments p WHERE p.acc_no=d.acc_no AND p.status='POSTED' AND p.paid_at BETWEEN d.disconnected_at AND d.disconnected_at + interval '30 days'))) paid,
                                count(*) FILTER (WHERE reconnected_at > now() - interval '90 days') rc,
                                count(*) FILTER (WHERE reconnected_at > now() - interval '90 days' AND reconnected_at <= reconnect_requested_at + interval '24 hours') rc24,
                                count(*) FILTER (WHERE wrongful AND disconnected_at > now() - interval '90 days') wrongful,
                                count(*) FILTER (WHERE self_reconnected AND disconnected_at > now() - interval '365 days') selfrc,
                                count(*) FILTER (WHERE disconnected_at > now() - interval '90 days' AND photo IS NOT NULL AND photo_before IS NOT NULL AND seal_no IS NOT NULL
                                                 AND latitude IS NOT NULL AND (distance_m IS NULL OR distance_m <= %s OR gps_reason IS NOT NULL)) evidence,
                                count(*) FILTER (WHERE notice_at > now() - interval '90 days') notices,
                                count(*) FILTER (WHERE notice_at > now() - interval '90 days' AND cancel_code IN ('PAID','ARRANGEMENT')) notice_cured
                         FROM cis_disconnections d""", (float(s["geofence_m"]),))
    cov = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE a.mobile ~ '^(\\+?254|0)?[17][0-9]{8}$') phone, count(*) FILTER (WHERE a.email LIKE '%%@%%') email,
                                 count(*) FILTER (WHERE a.latitude IS NOT NULL) gps, count(*) FILTER (WHERE coalesce(a.meter_no,'') <> '') meter
                          FROM cis_collection_cases k JOIN cis_accounts a USING (acc_no) WHERE k.status='OPEN'""")
    shared = db.fetch_one("""SELECT count(*) n FROM (SELECT mobile FROM cis_accounts WHERE coalesce(mobile,'') <> '' GROUP BY 1 HAVING count(*) > 5) x""")["n"]
    dig = db.fetch_one("""SELECT coalesce(sum(amount) FILTER (WHERE rcpt_code ~ '^[A-Z0-9]{10}$'),0) mp, coalesce(sum(amount),0) total
                          FROM collections WHERE origin='FILE' AND rcpt_date > current_date - 30""")
    dig2 = db.fetch_one("""SELECT coalesce(sum(amount) FILTER (WHERE method IN ('MPESA','BANK','CARD')),0) mp, coalesce(sum(amount),0) total
                           FROM cis_payments WHERE status='POSTED' AND amount > 0 AND paid_at > now() - interval '30 days'""")
    digital = (float(dig["mp"]) + float(dig2["mp"])) / max(1.0, float(dig["total"]) + float(dig2["total"])) * 100
    # 30-day cash forecast
    kept_rate = (ptp["kept"] / (ptp["kept"] + ptp["broken"])) if (ptp["kept"] + ptp["broken"]) else 0.5
    inst = db.fetch_one("""SELECT coalesce(sum(i.amount - coalesce(i.paid,0)),0) s FROM cis_plan_installments i JOIN cis_payment_plans p ON p.id=i.plan_id
                           WHERE p.status='ACTIVE' AND i.status IN ('DUE','LATE') AND i.due_date <= current_date + 30""")["s"]
    plan_rate = ((pl["done"] or 0) + (pl["on_track"] or 0)) / max(1, (pl["done"] or 0) + (pl["dflt"] or 0) + (pl["active"] or 0))
    p30 = s["forecast_p30"]
    arrears_fc = db.fetch_one("""SELECT coalesce(sum(overdue * CASE band WHEN 'LOW' THEN %s WHEN 'MEDIUM' THEN %s ELSE %s END),0) s
                                 FROM cis_collection_cases WHERE status='OPEN' AND next_action NOT IN ('MONITOR_PLAN','MONITOR_PTP')""",
                              (p30["LOW"], p30["MEDIUM"], p30["HIGH"]))["s"]
    last_billed = max([x["billed"] for x in eff[-3:]] or [0])          # a full month's billing (the current month may not be out yet)
    ce = (sum(last3) / len(last3) / 100) if last3 else 0.9
    forecast = [{"source": "Current bills (a month's billing × recent efficiency)", "amount": round(last_billed * min(ce, 1.0))},
                {"source": f"Instalments due (× {plan_rate:.0%} success)", "amount": round(float(inst) * plan_rate)},
                {"source": f"Open promises (× {kept_rate:.0%} kept)", "amount": round(float(ptp["open_amt"]) * kept_rate)},
                {"source": "Other arrears (by risk band)", "amount": round(float(arrears_fc))}]
    officers = db.fetch_all("""
        SELECT a.by_user officer, count(*) actions, count(*) FILTER (WHERE a.kind IN ('CALL','VISIT')) contacts, count(*) FILTER (WHERE a.rpc) rpc,
               count(*) FILTER (WHERE a.disposition='RPC_PTP') ptp, count(*) FILTER (WHERE a.kind='NOTICE') notices,
               coalesce((SELECT sum(p.amount) FROM cis_payments p WHERE p.status='POSTED' AND p.amount > 0 AND EXISTS (
                   SELECT 1 FROM cis_debt_actions z WHERE z.by_user=a.by_user AND z.acc_no=p.acc_no AND z.rpc AND p.paid_at BETWEEN z.at AND z.at + interval '7 days')), 0) collected_after
        FROM cis_debt_actions a WHERE a.at > now() - interval '30 days' AND a.by_user <> 'system' GROUP BY 1 ORDER BY 2 DESC LIMIT 30""")
    targets = []
    for u, p in (s.get("portfolios") or {}).items():
        got = db.fetch_one("""SELECT coalesce(sum(x.amt),0) s FROM (SELECT p.amount amt FROM cis_payments p JOIN cis_accounts a USING (acc_no)
                                 WHERE p.status='POSTED' AND p.amount > 0 AND p.paid_at >= date_trunc('month', now()) AND a.zone = ANY(%s)
                               UNION ALL SELECT c.amount FROM collections c JOIN cis_accounts a USING (acc_no) WHERE c.origin='FILE' AND c.rcpt_date >= date_trunc('month', now())::date
                                 AND a.zone = ANY(%s)) x""", (p.get("zones") or [], p.get("zones") or []))["s"]
        cases_n = db.fetch_one("SELECT count(*) n, coalesce(sum(overdue),0) od FROM cis_collection_cases WHERE status='OPEN' AND lower(owner)=lower(%s)", (u,))
        targets.append({"officer": u, "zones": p.get("zones"), "target": p.get("target") or 0, "collected": float(got), "cases": cases_n["n"], "overdue": float(cases_n["od"])})
    funnel = [{"step": "Final notices (90 days)", "n": dc["notices"]}, {"step": "Cured during notice", "n": dc["notice_cured"]},
              {"step": "Disconnected", "n": dc["done"]}, {"step": "Paid within 30 days of cut", "n": dc["paid"]}, {"step": "Reconnected", "n": dc["rc"]}]
    total_ar = float(agg["bal"])
    return plain({
        "kpis": {
            "receivables": total_ar, "overdue": float(agg["od"]), "cases": agg["n"],
            "efficiency_3m": round(100 * sum(x["collected"] for x in eff[-3:]) / max(1, sum(x["billed"] for x in eff[-3:])), 1),
            "efficiency_12m": round(100 * sum(x["collected"] for x in eff) / max(1, billed12), 1), "debtor_days": round(total_ar / (billed12 / 365)) if billed12 else None,
            "rpc_rate": round(100 * act["rpc"] / act["attempts"], 1) if act["attempts"] else None, "ptp_rate": round(100 * act["ptp"] / act["rpc"], 1) if act["rpc"] else None,
            "ptp_kept": round(100 * kept_rate, 1) if (ptp["kept"] + ptp["broken"]) else None,
            "arrangement_success": round(100 * (pl["done"] or 0) / ((pl["done"] or 0) + (pl["dflt"] or 0)), 1) if ((pl["done"] or 0) + (pl["dflt"] or 0)) else None,
            "arrangements_active": pl["active"], "arrangements_on_track": pl["on_track"],
            "disconnection_conversion": round(100 * dc["paid"] / dc["done"], 1) if dc["done"] else None,
            "reconnect_24h": round(100 * dc["rc24"] / dc["rc"], 1) if dc["rc"] else None, "wrongful": dc["wrongful"], "self_reconnections": dc["selfrc"],
            "evidence": round(100 * dc["evidence"] / dc["done"], 1) if dc["done"] else None,
            "contact_coverage": round(100 * cov["phone"] / cov["n"], 1) if cov["n"] else None,
            "email_coverage": round(100 * cov["email"] / cov["n"], 1) if cov["n"] else None, "digital_share": round(digital, 1),
            "sms_30d": act["sms"], "forecast_30d": sum(x["amount"] for x in forecast),
        },
        "ageing": [{"bucket": k, "amount": round(v)} for k, v in ageing_.items()], "efficiency": eff, "roll": roll_rates(6), "forecast": forecast,
        "officers": officers, "targets": targets, "funnel": funnel,
        "data_quality": {"cases": cov["n"], "no_phone": cov["n"] - cov["phone"], "no_email": cov["n"] - cov["email"], "no_gps": cov["n"] - cov["gps"],
                         "no_meter": cov["n"] - cov["meter"], "shared_phones": shared},
        "stages": db.fetch_all("SELECT stage, count(*) n, sum(overdue) overdue FROM cis_collection_cases WHERE status='OPEN' GROUP BY 1"),
        "bands": db.fetch_all("SELECT band, tier, count(*) n, sum(overdue) overdue FROM cis_collection_cases WHERE status='OPEN' GROUP BY 1, 2"),
        "reasons": db.fetch_all("""SELECT reason_code, count(*) n FROM cis_debt_actions WHERE reason_code IS NOT NULL AND at > now() - interval '90 days'
                                   GROUP BY 1 ORDER BY 2 DESC"""),
        "control": control_effect(),
    })


def control_effect() -> dict:
    """Champion / challenger: cure in 30 days for low-risk accounts that got messages vs the held-out control group."""
    r = db.fetch_one("""SELECT count(*) FILTER (WHERE NOT k.control_group) t_n, count(*) FILTER (WHERE NOT k.control_group AND k.status='CLOSED') t_cured,
                               count(*) FILTER (WHERE k.control_group) c_n, count(*) FILTER (WHERE k.control_group AND k.status='CLOSED') c_cured
                        FROM cis_collection_cases k WHERE k.band='LOW' AND k.opened_at < now() - interval '30 days'""")
    t = round(100 * r["t_cured"] / r["t_n"], 1) if r["t_n"] else None
    c = round(100 * r["c_cured"] / r["c_n"], 1) if r["c_n"] else None
    return {"treated": r["t_n"], "treated_cure": t, "control": r["c_n"], "control_cure": c, "lift": round(t - c, 1) if t is not None and c is not None else None}


# ------------------------------------------------------------------------------------------------ provision and write-off
def provision_preview() -> dict:
    s = settings()
    rates = s["provision"]
    lines: dict = {}
    for r in db.fetch_all("""SELECT k.ageing, a.category, st.grp FROM cis_collection_cases k JOIN cis_accounts a USING (acc_no)
                             LEFT JOIN cfg_statuses st ON st.code=a.status WHERE k.status='OPEN' AND k.balance > 0"""):
        seg = provision_segment(r["category"], r["grp"])
        x = lines.setdefault(seg, {b: 0.0 for b in BUCKETS})
        for b, v in (r["ageing"] or {}).items():
            x[b] = x.get(b, 0.0) + float(v)
    out, gross, prov = [], 0.0, 0.0
    for seg, by_b in lines.items():
        row = {"segment": seg, "buckets": []}
        for i, b in enumerate(BUCKETS):
            rate = float(rates.get(seg, rates["DOMESTIC"])[i])
            amt = by_b.get(b, 0.0)
            row["buckets"].append({"bucket": b, "gross": round(amt, 2), "rate": rate, "provision": round(amt * rate / 100, 2)})
        row["gross"] = round(sum(x["gross"] for x in row["buckets"]), 2)
        row["provision"] = round(sum(x["provision"] for x in row["buckets"]), 2)
        gross += row["gross"]
        prov += row["provision"]
        out.append(row)
    out.sort(key=lambda r: -r["gross"])
    runs = db.fetch_all("SELECT id, as_at, gross, provision, status, created_by, created_at, approved_by, approved_at FROM cis_provision_runs ORDER BY id DESC LIMIT 12")
    return plain({"as_at": date.today(), "lines": out, "gross": round(gross, 2), "provision": round(prov, 2), "coverage": round(100 * prov / gross, 2) if gross else 0,
                  "matrix": rates, "buckets": BUCKETS, "runs": runs})


def provision_run(by) -> dict:
    by = need_user(by)
    p = provision_preview()
    rid = db.fetch_one("""INSERT INTO cis_provision_runs (as_at, matrix, lines, gross, provision, created_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                       (date.today(), json.dumps(p["matrix"]), json.dumps(p["lines"], default=str), p["gross"], p["provision"], by))["id"]
    audit("provision_run", rid, "CREATE", {"gross": p["gross"], "provision": p["provision"]}, by)
    return {"id": rid, "gross": p["gross"], "provision": p["provision"]}


def provision_approve(rid: int, by) -> dict:
    from .screening import _has
    by = need_user(by)
    r = db.fetch_one("SELECT * FROM cis_provision_runs WHERE id=%s", (rid,))
    if not r or r["status"] != "DRAFT":
        raise HTTPException(400, "No draft provision run with that number")
    not_same(r["created_by"], by, "prepared this provision run")
    if not _has(by, "collections_l2", "approve"):
        raise HTTPException(403, "A commercial manager (or the finance manager) approves the provision")
    db.execute("UPDATE cis_provision_runs SET status='APPROVED', approved_by=%s, approved_at=now() WHERE id=%s", (by, rid))
    audit("provision_run", rid, "APPROVE", {}, by)
    return {"ok": True}


def write_off_candidates() -> list:
    s = settings()
    w = s["write_off"]
    rows = db.fetch_all("""SELECT k.acc_no, a.name, a.status, a.category, a.zone, k.balance, k.dpd, k.last_paid, k.stage,
                                  (SELECT count(*) FROM cis_debt_actions x WHERE x.acc_no=k.acc_no) attempts,
                                  (SELECT adj_no FROM cis_adjustments j WHERE j.acc_no=k.acc_no AND j.category='WRITE_OFF' AND j.status IN ('PENDING','APPROVED') LIMIT 1) adj_no
                           FROM cis_collection_cases k JOIN cis_accounts a USING (acc_no) LEFT JOIN cfg_statuses st ON st.code=a.status
                           WHERE k.status='OPEN' AND k.dpd >= %s AND st.grp = ANY(%s) AND (k.last_paid IS NULL OR k.last_paid < current_date - %s)
                           ORDER BY k.balance DESC LIMIT 500""", (int(w["min_dpd"]), w["statuses"], int(w["no_payment_days"])))
    for r in rows:
        r["meets_attempts"] = r["attempts"] >= int(w["min_attempts"])
    return plain(rows)


def propose_write_off(body: dict, by) -> dict:
    """A write-off is a credit note (category WRITE_OFF) through the adjustment approval chain (maker-checker and levels)."""
    from .adjustments import create
    by = need_user(by)
    acc = body["acc_no"]
    c = next((x for x in write_off_candidates() if x["acc_no"] == acc), None)
    if not c:
        raise HTTPException(400, "The account does not meet the write-off criteria")
    if c["adj_no"]:
        raise HTTPException(400, f"Write-off {c['adj_no']} is already raised")
    if not c["meets_attempts"] and not (body.get("note") or "").strip():
        raise HTTPException(400, "Fewer recovery attempts than policy requires: explain why it should still be written off")
    amt = float(body.get("amount") or c["balance"])
    r = create({"acc_no": acc, "kind": "CREDIT", "category": "WRITE_OFF",
                "particulars": f"Bad debt written off: {c['dpd']} days past due, last paid {c['last_paid'] or 'never'}, {c['attempts']} recovery actions. {body.get('note') or ''}".strip(),
                "lines": [{"bill_type": "MISCELLANEOUS", "mode": "AMOUNT", "qty": 1, "rate": round(amt, 2), "description": "Bad debt write-off"}]}, by)
    db.execute("INSERT INTO cis_debt_actions (acc_no, kind, amount, outcome, note, by_user) VALUES (%s,'NOTE',%s,'WRITE_OFF_PROPOSED',%s,%s)",
               (acc, amt, r["adj_no"], by))
    return r


# ------------------------------------------------------------------------------------------------ settings (maker-checker)
def policy() -> dict:
    from . import changes
    return {"settings": settings(), "defaults": DEFAULTS, "codes": codes(), "pending": [p for p in changes.pending() if p["key"] == "collections"],
            "history": changes.history("collections", 20)}
