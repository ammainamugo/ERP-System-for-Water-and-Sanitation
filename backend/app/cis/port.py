"""Billing's published interface for other modules (v4.0).

Other modules of the ERP (CRM first) use Billing only through this file:
  reads     from the billing_api views (the read model Billing publishes) — never from Billing's own tables
  commands  by calling these functions, which run Billing's own rules (validation, approvals, numbering, audit)
  events    Billing publishes AccountStatusChanged, AccountUpdated, PaymentReceived, PaymentReversed, BillIssued and
            AdjustmentDecided into integration.events from database triggers (same transaction as the change)
Changing a billing table means keeping these views and functions stable; the boundary test (tests/test_boundaries.py)
fails the build if CRM code reaches past them.
"""
from .. import db, refdata
from .common import plain

ACCOUNT_COLS = ("acc_no, legacy_acc, name, mobile, mobile2, email, id_no, status, status_group, status_label, service, category, scheme, "
                "zone, route, plot_no, landmark, latitude, longitude, meter_no, meter_size, households, sewer_basis")


def search_accounts(q: str, limit: int = 15) -> list:
    """Account search by account / old account, meter serial, phone, ID, name or plot."""
    q = (q or "").strip()
    if len(q) < 2:
        return []
    digits = "".join(c for c in q if c.isdigit())
    tail = digits[-9:] if len(digits) >= 9 else None
    return plain(db.fetch_all(f"""SELECT {ACCOUNT_COLS} FROM billing_api.accounts
        WHERE acc_no = %s OR legacy_acc = %s OR meter_no ILIKE %s OR id_no = %s OR (length(%s) >= 4 AND (acc_no LIKE %s OR meter_no ILIKE %s))
           OR (%s::text IS NOT NULL AND (right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9) = %s OR right(regexp_replace(coalesce(mobile2,''),'\\D','','g'),9) = %s))
           OR name ILIKE %s OR plot_no ILIKE %s
        ORDER BY (acc_no = %s) DESC, name LIMIT %s""",
        (q, q, q, q, q, f"{q}%", f"{q}%", tail, tail, tail, f"%{q}%", f"%{q}%", q, limit)))


def account(acc_no: str) -> dict | None:
    return plain(db.fetch_one(f"SELECT {ACCOUNT_COLS} FROM billing_api.accounts WHERE acc_no=%s", (acc_no,)))


def accounts_by_phone(phone: str) -> list:
    digits = "".join(c for c in str(phone or "") if c.isdigit())[-9:]
    if len(digits) < 9:
        return []
    return plain(db.fetch_all(f"""SELECT {ACCOUNT_COLS} FROM billing_api.accounts WHERE right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9) = %s
                                  OR right(regexp_replace(coalesce(mobile2,''),'\\D','','g'),9) = %s ORDER BY acc_no LIMIT 9""", (digits, digits)))


def balance(acc_no: str) -> float:
    from .common import balances
    return float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)


def panel(acc_no: str) -> dict | None:
    """Everything Billing knows that a complaint handler needs, read-only."""
    a = account(acc_no)
    if not a:
        return None
    rd = plain(db.fetch_one("SELECT period, reading, consumption, method, rdg_date FROM billing_api.readings WHERE acc_no=%s ORDER BY period DESC LIMIT 1", (acc_no,)))
    bills = plain(db.fetch_all("""SELECT DISTINCT ON (period) period, invoice_no, consumption, amount, source FROM billing_api.bills WHERE acc_no=%s
                                  ORDER BY period DESC, source LIMIT 6""", (acc_no,)))
    pays = plain(db.fetch_all("SELECT receipt_no, amount, method, reference, paid_at FROM billing_api.payments WHERE acc_no=%s AND status='POSTED' ORDER BY paid_at DESC LIMIT 3",
                              (acc_no,)))
    plan = plain(db.fetch_one("SELECT plan_no, installments, installment, start_date FROM billing_api.payment_plans WHERE acc_no=%s AND status='ACTIVE' LIMIT 1", (acc_no,)))
    disc = plain(db.fetch_one("SELECT old, new, reason, by_user, at FROM billing_api.disconnections WHERE acc_no=%s ORDER BY at DESC LIMIT 1", (acc_no,)))
    return {"account": a, "balance": balance(acc_no), "last_reading": rd, "bills": bills, "payments": pays, "plan": plan, "last_status_change": disc,
            "collection": collection_status(acc_no)}


def collection_status(acc_no: str) -> dict | None:
    """v4.2: where the account stands in collections, so an agent can answer "why was I cut off / when will I be reconnected"."""
    k = plain(db.fetch_one("""SELECT balance, overdue, dpd, stage, band, next_action, next_action_at, owner, holds, status
                              FROM billing_api.collection_cases WHERE acc_no=%s""", (acc_no,)))
    o = plain(db.fetch_one("""SELECT order_no, kind, status, notice_due, planned_on, disconnected_at, reconnect_due, reconnected_at, on_hold
                              FROM billing_api.collection_orders WHERE acc_no=%s ORDER BY order_no DESC LIMIT 1""", (acc_no,)))
    ar = plain(db.fetch_one("""SELECT plan_no, status, installments, installment, misses FROM billing_api.arrangements
                               WHERE acc_no=%s AND status IN ('PENDING','ACTIVE') LIMIT 1""", (acc_no,)))
    if not k and not o:
        return None
    return {"case": k, "order": o, "arrangement": ar}


def status_group(code: str | None) -> str | None:
    return refdata.status(code).get("grp") if code else None


def adjustment_status(adj_no: str) -> dict | None:
    return plain(db.fetch_one("SELECT adj_no, doc_no, status, kind, total FROM billing_api.adjustments WHERE adj_no=%s", (adj_no,)))


# ------------------------------------------------------------------ commands (Billing's rules apply)
def request_adjustment(acc_no: str, kind: str, category: str, lines: list, particulars: str, by: str, ticket_ref: str, documents=None) -> dict:
    """Ask Billing for a credit / debit note; it goes through Billing's approvals and comes back as AdjustmentDecided."""
    from .adjustments import create
    return create({"acc_no": acc_no, "kind": kind, "category": category, "lines": lines, "particulars": particulars,
                   "ticket_ref": ticket_ref, "documents": documents or []}, by)


def adjustment_options() -> dict:
    from .adjustments import options
    return options()


def request_service(kind: str, acc_no: str, body: dict, by: str) -> dict:
    """Raise a Billing service request (change of details, closure, add service …) from a CRM ticket."""
    from .requests import create
    return create({**body, "kind": kind, "acc_no": acc_no}, by, "WALK_IN")


def stock_issue(materials: list, ref: str, by: str) -> list:
    """Repair materials used on a CRM task: priced from the store catalogue (the store keeps the stock)."""
    out = []
    for m in materials or []:
        item = db.fetch_one("SELECT code, name, unit, unit_price FROM cis_materials WHERE code=%s", (m.get("code"),))
        if item:
            out.append({"code": item["code"], "name": item["name"], "unit": item["unit"], "qty": float(m.get("qty") or 0),
                        "unit_price": float(item["unit_price"] or 0)})
    return out


def request_reread(acc_no: str, reason: str, by: str, ticket_ref: str | None = None, kind: str = "REREAD") -> int:
    """A billing dispute from the CRM: Billing sends a different reader (or a verification team) to the meter; the result goes
    through Billing's screening and comes back as a FieldJobDone event."""
    from .screening import create_job
    period = db.fetch_one("SELECT period FROM billing_api.cycles ORDER BY period DESC LIMIT 1")
    last = db.fetch_one("SELECT id, reader FROM billing_api.readings_full WHERE acc_no=%s ORDER BY period DESC, id DESC LIMIT 1", (acc_no,))
    with db.connect() as c:
        return create_job(c, kind, acc_no, period and period["period"], last and last["id"], reason, "DISPUTE", by,
                          last and last["reader"], ticket_ref)


def field_job(job_id: int) -> dict | None:
    return plain(db.fetch_one("SELECT * FROM billing_api.field_jobs WHERE id=%s", (job_id,)))


def last_reading_evidence(acc_no: str) -> dict | None:
    """The latest reading with its photo, for a dispute shown next to the customer's complaint."""
    return plain(db.fetch_one("""SELECT id, period, reading, consumption, billed_m3, method, status, source, risk_score, photo, rdg_date, reader
                                 FROM billing_api.readings_full WHERE acc_no=%s ORDER BY period DESC, id DESC LIMIT 1""", (acc_no,)))


def new_connection_enquiry(conn, ticket: dict, by: str):
    """v4.10 (published to the CRM): a Customer care 'New connection follow-up' ticket with no account opens a lead in
    Marketing, linked to the ticket; marketing then notes the lead's progress on the ticket."""
    from .marketing import lead_from_ticket
    return lead_from_ticket(conn, ticket, by)
