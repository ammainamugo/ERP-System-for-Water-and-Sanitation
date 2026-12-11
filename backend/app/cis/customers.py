"""Customer journey: marketing leads -> new connection applications (survey, quotation, payment, approval) ->
meter installation -> account activation; receipting; termination with final bill and deposit refund; refunds.
"""
import io
import json
from collections import Counter
from datetime import date, datetime

from fastapi import HTTPException

from .. import config, db, refdata
from .common import audit, balances, need_user, next_ref, not_same, plain, setting, save_setting

DEFAULT_FEES = {
    "connection_fee": 2500,          # NEW_CONNECTION_WATER
    "sewer_connection": 5000,        # SEWER_CONNECTION
    "deposit": {"Residential(individual)": 2500, "MULTI DWELLING UNITS": 5000, "COMMERCIAL/INDUSTRIAL": 5000,
                "GOVERNMENT": 10000, "SCHOOLS < 600 M3 PER": 5000, "_default": 2500},
    "free_metres": 20,               # pipe included in the connection fee
    "per_metre": 350,                # MATERIAL_FITTINGS per metre beyond that
}
APP_FLOW = ["SUBMITTED", "SURVEYED", "QUOTED", "PAID", "APPROVED", "INSTALLING", "ACTIVE"]


def fees():
    return {**DEFAULT_FEES, **(setting("connection_fees") or {})}


def save_fees(body: dict, by):
    cur = setting("connection_fees") or {}      # only what is sent changes (the rest is kept)
    save_setting("connection_fees", {**cur, **{k: body[k] for k in DEFAULT_FEES if k in body}}, need_user(by))
    return fees()


def _ensure_bill_types(conn):
    for code, name, amt in (("NEW_CONNECTION_WATER", "New connection water", 2500), ("DEPOSIT", "Deposit", 2500),
                            ("MATERIAL_FITTINGS", "Material / Fittings", 350), ("SEWER_CONNECTION", "Sewer-connection", 5000),
                            ("RECONNECTION_FEE_WATER", "Reconnection fee water", 1000), ("FINAL_BILL", "Final bill", None),
                            ("SURVEY_FEE", "Survey fee", None)):
        conn.execute("INSERT INTO cis_bill_types (code, name, series, default_amount) VALUES (%s,%s,'INV',%s) ON CONFLICT DO NOTHING",
                     (code, name, amt))


# ------------------------------------------------------------------ marketing leads
def leads(status: str = "", q: str = ""):
    w, a = ["TRUE"], []
    if status:
        w.append("status=%s"); a.append(status)
    if q:
        w.append("(name ILIKE %s OR phone ILIKE %s OR location ILIKE %s OR lead_no ILIKE %s)"); a += [f"%{q}%"] * 4
    rows = db.fetch_all(f"SELECT * FROM cis_leads WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT 500", a)
    funnel = db.fetch_all("SELECT status, count(*) n FROM cis_leads GROUP BY 1")
    sources = db.fetch_all("SELECT coalesce(campaign, source, 'other') k, count(*) n, count(*) FILTER (WHERE status='APPLIED') won "
                           "FROM cis_leads GROUP BY 1 ORDER BY 2 DESC LIMIT 12")
    return {"rows": plain(rows), "funnel": {r["status"]: r["n"] for r in funnel}, "sources": plain(sources)}


def save_lead(body: dict, by):
    """One set of lead rules for every screen (v4.11.1): the marketing module's checks (contact, status, duplicate phone,
    zone/route) and its events apply to leads saved from Customer management too."""
    from .marketing import save_lead as _save
    return _save(body, by)


# ------------------------------------------------------------------ applications
def applications(status: str = "", q: str = ""):
    w, a = ["TRUE"], []
    if status == "OPEN":
        w.append("status NOT IN ('ACTIVE','REJECTED','CANCELLED')")
    elif status:
        w.append("status=%s"); a.append(status)
    if q:
        w.append("(name ILIKE %s OR phone ILIKE %s OR app_no ILIKE %s OR acc_no ILIKE %s OR id_no ILIKE %s)"); a += [f"%{q}%"] * 5
    rows = db.fetch_all(f"""SELECT ap.*, (SELECT coalesce(sum(amount),0) FROM cis_payments p WHERE p.application_id=ap.id AND p.status='POSTED') paid
                            FROM cis_applications ap WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT 500""", a)
    counts = db.fetch_all("SELECT status, count(*) n FROM cis_applications GROUP BY 1")
    return {"rows": plain(rows), "counts": {r["status"]: r["n"] for r in counts}, "flow": APP_FLOW}


def application(aid: int):
    ap = db.fetch_one("SELECT * FROM cis_applications WHERE id=%s", (aid,))
    if not ap:
        raise HTTPException(404, "Application not found")
    pays = db.fetch_all("SELECT * FROM cis_payments WHERE application_id=%s ORDER BY id", (aid,))
    job = db.fetch_one("SELECT * FROM cis_meter_jobs WHERE id=%s", (ap["job_id"],)) if ap["job_id"] else None
    trail = db.fetch_all("SELECT * FROM cis_audit WHERE entity='application' AND ref=%s ORDER BY at", (ap["app_no"],))
    return {"application": plain(ap), "payments": plain(pays), "job": plain(job), "trail": plain(trail),
            "paid": sum(float(p["amount"]) for p in pays if p["status"] == "POSTED"), "fees": fees()}


def apply(body: dict, by):
    by = need_user(by)
    for k, label in (("name", "the applicant's name"), ("phone", "a phone number"), ("category", "the category"), ("service", "the service")):
        if not (body.get(k) or "").strip():
            raise HTTPException(400, f"Enter {label}")
    cols = ["lead_id", "name", "id_no", "kra_pin", "phone", "email", "plot_no", "landmark", "zone", "route", "category", "service",
            "households", "latitude", "longitude"]
    vals = {k: (body.get(k) if body.get(k) != "" else None) for k in cols if k in body}
    with db.connect() as c:
        no = next_ref(c, "APP")
        aid = c.execute(f"INSERT INTO cis_applications (app_no, created_by, {', '.join(vals)}) VALUES (%s,%s,{', '.join(['%s'] * len(vals))}) RETURNING id",
                        (no, by, *vals.values())).fetchone()[0]
        if body.get("lead_id"):
            c.execute("UPDATE cis_leads SET status='APPLIED', application_id=%s WHERE id=%s", (aid, body["lead_id"]))
        audit("application", no, "SUBMIT", vals, by, c)
    return {"id": aid, "app_no": no}


def _app(aid):
    ap = db.fetch_one("SELECT * FROM cis_applications WHERE id=%s", (aid,))
    if not ap:
        raise HTTPException(404, "Application not found")
    return ap


def survey(aid: int, body: dict, by):
    by = need_user(by)
    ap = _app(aid)
    if ap["status"] not in ("SUBMITTED", "SURVEYED"):
        raise HTTPException(400, "The survey is done before the quotation")
    feasible = bool(body.get("feasible", True))
    db.execute("""UPDATE cis_applications SET status=%s, feasible=%s, distance_m=%s, pipe_size=%s, survey_note=%s, survey_by=%s, survey_at=now(),
                  latitude=coalesce(%s, latitude), longitude=coalesce(%s, longitude), zone=coalesce(%s, zone), route=coalesce(%s, route) WHERE id=%s""",
               ("SURVEYED" if feasible else "REJECTED", feasible, body.get("distance_m") or 0, body.get("pipe_size"), body.get("note"), by,
                body.get("latitude"), body.get("longitude"), body.get("zone") or None, body.get("route") or None, aid))
    audit("application", ap["app_no"], "SURVEY", body, by)
    return {"ok": True}


def quote_lines(ap: dict) -> list:
    f = fees()
    lines = []
    sv = refdata.service(ap["service"])
    if sv.get("water"):
        lines.append({"bill_type": "NEW_CONNECTION_WATER", "description": "Water connection", "qty": 1, "rate": float(f["connection_fee"])})
    if sv.get("sewer"):
        lines.append({"bill_type": "SEWER_CONNECTION", "description": "Sewer connection", "qty": 1, "rate": float(f["sewer_connection"])})
    dep = f["deposit"].get(ap["category"] or "", f["deposit"].get("_default", 2500))
    lines.append({"bill_type": "DEPOSIT", "description": f"Deposit ({ap['category']})", "qty": 1, "rate": float(dep)})
    extra = max(0.0, float(ap["distance_m"] or 0) - float(f["free_metres"]))
    if extra > 0:
        lines.append({"bill_type": "MATERIAL_FITTINGS", "description": f"Pipe and fittings beyond {f['free_metres']} m",
                      "qty": round(extra, 1), "rate": float(f["per_metre"])})
    return lines


def quote(aid: int, body: dict, by):
    """Issue the quotation as an invoice to the applicant (connection, deposit, materials)."""
    from .billing import create_manual
    by = need_user(by)
    ap = _app(aid)
    if ap["status"] != "SURVEYED":
        raise HTTPException(400, "Survey the site before quoting")
    lines = body.get("lines") or quote_lines(ap)
    with db.connect() as c:
        _ensure_bill_types(c)
    inv = create_manual({"customer": f"{ap['name']} ({ap['app_no']})", "lines": lines, "note": f"Quotation for {ap['app_no']}"}, by)["invoices"][0]
    total = round(sum(float(l["qty"]) * float(l["rate"]) for l in lines), 2)
    db.execute("UPDATE cis_applications SET status='QUOTED', quote=%s, quote_amount=%s, quote_invoice_no=%s, quoted_by=%s, quoted_at=now() WHERE id=%s",
               (json.dumps(lines), total, inv, by, aid))
    audit("application", ap["app_no"], "QUOTE", {"invoice": inv, "amount": total}, by)
    return {"invoice_no": inv, "amount": total}


def _next_account(zone, route):
    rows = db.fetch_all("SELECT acc_no FROM cis_accounts WHERE route=%s AND acc_no ~ '^[0-9]{8}$'", (route,)) if route else []
    if not rows and zone:
        rows = db.fetch_all("SELECT acc_no FROM cis_accounts WHERE zone=%s AND acc_no ~ '^[0-9]{8}$'", (zone,))
    if not rows:
        rows = db.fetch_all("SELECT acc_no FROM cis_accounts WHERE acc_no ~ '^[0-9]{8}$'")
    prefix = Counter(r["acc_no"][:4] for r in rows).most_common(1)[0][0] if rows else "1000"
    m = db.fetch_one("SELECT max(acc_no::bigint) m FROM cis_accounts WHERE acc_no LIKE %s AND acc_no ~ '^[0-9]{8}$'", (prefix + "%",))["m"]
    n = int(m or int(prefix + "0000")) + 1
    while db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (str(n),)):
        n += 1
    return str(n)


def approve(aid: int, approve_: bool, note: str | None, by):
    """Commercial approval once the quotation is paid: the account number is allocated (status PENDING_PAYMENT ->
    installing) and a meter job is raised, already approved, for the store to issue a meter."""
    from .ops import requisition
    by = need_user(by)
    ap = _app(aid)
    if not approve_:
        if ap["status"] in ("ACTIVE", "REJECTED", "CANCELLED"):
            raise HTTPException(400, "This application is closed")
        db.execute("UPDATE cis_applications SET status='REJECTED', approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s", (by, note, aid))
        audit("application", ap["app_no"], "REJECT", {"note": note}, by)
        return {"ok": True}
    if ap["status"] != "PAID":
        raise HTTPException(400, "The quotation must be paid in full before approval")
    not_same(ap["created_by"], by, "registered this application")
    acc = _next_account(ap["zone"], ap["route"])
    with db.connect() as c:
        c.execute("""INSERT INTO cis_accounts (acc_no, name, status, meter_role, service, category, zone, route, households, mobile, email,
                         plot_no, landmark, latitude, longitude, id_no, application_id, created_on, opening_balance, opening_date, source, updated_by)
                     VALUES (%s,%s,'PENDING_PAYMENT','NORMAL',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,current_date,0,current_date,'APPLICATION',%s)""",
                  (acc, ap["name"], ap["service"], ap["category"], ap["zone"], ap["route"], ap["households"], ap["phone"], ap["email"],
                   ap["plot_no"], ap["landmark"], ap["latitude"], ap["longitude"], ap["id_no"], aid, by))
        # the quotation and its payments now belong to the account (the deposit is held against it)
        c.execute("UPDATE cis_invoices SET acc_no=%s WHERE invoice_no=%s", (acc, ap["quote_invoice_no"]))
        c.execute("UPDATE cis_payments SET acc_no=%s WHERE application_id=%s", (acc, aid))
        job = requisition({"kind": "NEW_CONNECTION", "acc_no": None, "application_id": aid,
                           "reason": f"New connection {ap['app_no']} for {acc}"}, ap["created_by"] or by, conn=c)
        c.execute("UPDATE cis_meter_jobs SET acc_no=%s, status='APPROVED', approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s",
                  (acc, by, "approved with the application", job["id"]))
        c.execute("UPDATE cis_applications SET status='INSTALLING', acc_no=%s, approved_by=%s, approved_at=now(), decision_note=%s, job_id=%s WHERE id=%s",
                  (acc, by, note, job["id"], aid))
        audit("application", ap["app_no"], "APPROVE", {"acc_no": acc, "job": job["job_no"]}, by, c)
    return {"acc_no": acc, "job_no": job["job_no"]}


def activate_after_install(aid: int, jid: int | None, by):
    """Called when the water meter or the sewer connection is installed: the account goes ON once every part is in."""
    ap = _app(aid)
    if ap["status"] == "ACTIVE":
        return
    pend = []
    if ap.get("job_id") and (db.fetch_one("SELECT status FROM cis_meter_jobs WHERE id=%s", (ap["job_id"],)) or {}).get("status") != "INSTALLED":
        pend.append("water meter")
    if ap.get("sewer_job_id") and (db.fetch_one("SELECT status FROM cis_sewer_jobs WHERE id=%s", (ap["sewer_job_id"],)) or {}).get("status") != "INSTALLED":
        pend.append("sewer connection")
    if pend:
        audit("application", ap["app_no"], "PART_INSTALLED", {"waiting_for": pend}, by)
        return
    with db.connect() as c:
        on = refdata.status_for("ACTIVE", "ON")
        old = c.execute("SELECT status FROM cis_accounts WHERE acc_no=%s", (ap["acc_no"],)).fetchone()[0]
        c.execute("UPDATE cis_accounts SET status=%s, created_on=current_date WHERE acc_no=%s", (on, ap["acc_no"]))
        c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'status',%s,%s,%s,%s)",
                  (ap["acc_no"], old, on, f"meter installed ({ap['app_no']})", by))
        c.execute("UPDATE cis_applications SET status='ACTIVE' WHERE id=%s", (aid,))
        audit("application", ap["app_no"], "ACTIVATE", {"acc_no": ap["acc_no"]}, by, c)
        if ap.get("lead_id"):
            c.execute("UPDATE cis_leads SET status='CONNECTED', updated_at=now() WHERE id=%s", (ap["lead_id"],))
        from .marketing import emit
        emit(c, "application.stage", "application", ap["app_no"], {"ref": ap["app_no"], "stage": "METERED" if ap.get("job_id") else "CONNECTED",
                                                                  "acc_no": ap["acc_no"], "crm_id": ap.get("crm_id"), "lead_id": ap.get("lead_id")})


# ------------------------------------------------------------------ payments and receipts
def payments(q: str = "", method: str = "", day: str = "", limit: int = 300):
    w, a = ["TRUE"], []
    if q:
        w.append("(p.receipt_no ILIKE %s OR p.acc_no ILIKE %s OR p.reference ILIKE %s OR p.payer ILIKE %s)"); a += [f"%{q}%"] * 4
    if method:
        w.append("p.method=%s"); a.append(method)
    if day:
        w.append("p.paid_at::date=%s"); a.append(date.fromisoformat(day))
    rows = db.fetch_all(f"""SELECT p.*, coalesce(c.name, ap.name, p.payer) name FROM cis_payments p LEFT JOIN cis_accounts c USING (acc_no)
                            LEFT JOIN cis_applications ap ON ap.id=p.application_id WHERE {' AND '.join(w)} ORDER BY p.id DESC LIMIT %s""", (*a, limit))
    today = db.fetch_all("""SELECT method, count(*) n, sum(amount) s FROM cis_payments WHERE status='POSTED' AND paid_at::date = %s
                            GROUP BY 1""", (date.fromisoformat(day) if day else date.today(),))
    return {"rows": plain(rows), "day_totals": plain(today)}


def receipt(body: dict, by, conn=None, request_id=None):
    """Record a payment against an account or an application and issue a receipt number."""
    by = need_user(by) if by else "M-PESA"
    amt = float(body.get("amount") or 0)
    if amt <= 0:
        raise HTTPException(400, "Enter the amount received")
    method = (body.get("method") or "CASH").upper()
    if method not in ("CASH", "MPESA", "BANK", "CHEQUE", "CARD", "EFT", "DEPOSIT"):
        raise HTTPException(400, "Unknown payment method")
    ref = (body.get("reference") or "").strip().upper() or None
    if method != "CASH" and not ref:
        raise HTTPException(400, "Enter the transaction reference (M-Pesa code, bank slip or cheque number)")
    acc, aid = body.get("acc_no") or None, body.get("application_id") or None
    if not acc and not aid:
        raise HTTPException(400, "Choose the account or the application being paid")
    if acc and not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (acc,)):
        raise HTTPException(404, "Account not found")
    if ref and db.fetch_one("SELECT receipt_no FROM cis_payments WHERE method=%s AND reference=%s AND status='POSTED'", (method, ref)):
        raise HTTPException(400, f"{ref} has already been receipted")

    session_id = None
    if method == "CASH" and by not in ("M-PESA", "system") and not body.get("_system"):
        # v4.3: cash is only taken in an open till session (blind cash-up at the end)
        t = db.fetch_one("SELECT id FROM cis_till_sessions WHERE lower(cashier)=lower(%s) AND status='OPEN'", (by,))
        if not t:
            raise HTTPException(400, "Open your till session first (Payments → Cash office): cash is receipted only in an open session")
        session_id = t["id"]
    channel = body.get("channel") or {"MPESA": "MPESA", "BANK": "BANK", "EFT": "BANK", "CHEQUE": "CHEQUE", "CARD": "CARD", "CASH": "CASH"}.get(method, method)

    def go(c):
        no = next_ref(c, "RC")
        c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, application_id, payer, phone, amount, method, reference, paid_at, note,
                         received_by, request_id, upid, channel, resolution, recovered, case_no, cleared, session_id)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, acc, aid, body.get("payer"), body.get("phone"), amt, method, ref, body.get("paid_at") or datetime.now(),
                   body.get("note"), by, request_id, body.get("upid"), channel, body.get("resolution") or ("COUNTER" if by not in ("M-PESA", "system") else None),
                   bool(body.get("recovered")), body.get("case_no"), method != "CHEQUE", session_id))
        audit("payment", no, "RECEIPT", {"acc_no": acc, "application_id": aid, "amount": amt, "method": method, "reference": ref}, by, c)
        return no
    if conn is not None:
        no = go(conn)
    else:
        with db.connect() as c:
            no = go(c)
    out = {"receipt_no": no}
    if aid:
        from .connections import check_paid
        opened = check_paid(int(aid), by)
        if opened:
            out["account_opened"] = opened
    if acc:
        from .revenue import after_payment
        after_payment(acc, by)
    return out


def reverse_payment(no: str, reason: str, by, code: str = "RV-04"):
    """v4.3: a reversal is a case (reason code, evidence, approval by amount) — see integrity.open_case."""
    from .integrity import open_case
    return open_case({"receipt_no": no, "reason_code": code, "note": reason, "evidence_note": reason}, by)


def receipt_pdf(no: str) -> bytes:
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from .. import documents as D
    p = db.fetch_one("""SELECT p.*, coalesce(c.name, ap.name, p.payer) name, ap.app_no FROM cis_payments p LEFT JOIN cis_accounts c USING (acc_no)
                        LEFT JOIN cis_applications ap ON ap.id=p.application_id WHERE receipt_no=%s""", (no,))
    if not p:
        raise HTTPException(404, "Receipt not found")
    bal = balances([p["acc_no"]]).get(p["acc_no"]) if p["acc_no"] else None
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A5, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=14 * mm, title=f"Receipt {no}")
    W = A5[0] - 20 * mm
    story = [D._header(W, "RECEIPT", [("Receipt no", no), ("Date", D.fdate(p["paid_at"].date())), ("Method", p["method"])]), Spacer(1, 4 * mm),
             D._panel("Received from", [("Name", p["name"] or ""), ("Account", p["acc_no"] or p["app_no"] or "–"),
                                       ("Reference", p["reference"] or "–"), ("Received by", p["received_by"] or "")], W),
             Spacer(1, 4 * mm), D._amount_box(W, "Amount received", p["amount"], f"Balance after this payment: KES {D.money(bal['balance'])}" if bal else "")]
    if p["status"] == "REVERSED":
        story += [Spacer(1, 3 * mm), Paragraph(D._esc(f"REVERSED by {p['reversed_by']}: {p['reversal_reason']}"), D.S["note"])]
    if p.get("verify_code"):      # v4.3: tamper-evident receipt — anyone can check it with the code or the QR
        import os
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        from reportlab.platypus import Table
        url = f"{os.getenv('PUBLIC_URL', 'https://pay.naivawasco.co.ke').rstrip('/')}/verify/{p['verify_code']}"
        w = QrCodeWidget(url)
        b = w.getBounds()
        dr = Drawing(24 * mm, 24 * mm, transform=[24 * mm / (b[2] - b[0]), 0, 0, 24 * mm / (b[3] - b[1]), 0, 0])
        dr.add(w)
        story += [Spacer(1, 4 * mm), Table([[dr, Paragraph(D._esc(f"Verification code {p['verify_code']} — check this receipt at {url}. "
                                                                    f"Ledger hash {str(p['hash'])[:16]}…"), D.S["note"])]], colWidths=[28 * mm, W - 28 * mm])]
    D._build(doc, story)
    return buf.getvalue()


# ------------------------------------------------------------------ termination and refunds
def deposit_held(acc_no: str) -> float:
    legacy = db.fetch_one("SELECT coalesce(sum(amount),0) s FROM sales WHERE acc_no=%s AND bill_type ILIKE 'deposit%%'", (acc_no,))["s"]
    here = db.fetch_one("""SELECT coalesce(sum(l.amount),0) s FROM cis_invoice_lines l JOIN cis_invoices i ON i.id=l.invoice_id
                           WHERE i.acc_no=%s AND i.status <> 'CANCELLED' AND l.bill_type='DEPOSIT'""", (acc_no,))["s"]
    refunded = db.fetch_one("""SELECT coalesce(sum(amount),0) s FROM cis_refunds WHERE acc_no=%s AND reason='DEPOSIT' AND termination_id IS NULL
                               AND status IN ('APPROVED','PAID')""", (acc_no,))["s"]
    applied = db.fetch_one("SELECT coalesce(sum(amount),0) s FROM cis_payments WHERE acc_no=%s AND method='DEPOSIT' AND status='POSTED'", (acc_no,))["s"]
    return round(max(0.0, float(legacy) + float(here) - float(refunded) - float(applied)), 2)


def terminations(status: str = ""):
    w, a = ("status=%s", [status]) if status else ("TRUE", [])
    return plain(db.fetch_all(f"""SELECT t.*, c.name, c.zone, c.route FROM cis_terminations t LEFT JOIN cis_accounts c USING (acc_no)
                                  WHERE {w} ORDER BY t.id DESC LIMIT 300""", a))


def request_termination(body: dict, by):
    """Customer asks to close the account: final reading -> final bill; deposit set against the balance."""
    from .billing import bill_final
    by = need_user(by)
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (body.get("acc_no"),))
    if not acc:
        raise HTTPException(404, "Account not found")
    if refdata.status(acc["status"]).get("grp") == "CLOSED":
        raise HTTPException(400, "The account is already closed")
    if db.fetch_one("SELECT 1 FROM cis_terminations WHERE acc_no=%s AND status IN ('REQUESTED','APPROVED')", (acc["acc_no"],)):
        raise HTTPException(400, "A termination is already in progress for this account")
    final = body.get("final_reading")
    inv = None
    if final not in (None, "") and acc["last_reading"] is not None:
        m3 = float(final) - float(acc["last_reading"])
        if m3 < 0:
            raise HTTPException(400, f"The final reading is below the last reading ({acc['last_reading']})")
        if m3 > 0:
            inv = bill_final(acc["acc_no"], m3, float(final), by)
    from .accounts import balance
    bal = balance(acc["acc_no"])["balance"]
    dep = deposit_held(acc["acc_no"])
    refund = round(dep - bal, 2) if dep > bal else 0.0
    with db.connect() as c:
        no = next_ref(c, "TRM")
        c.execute("""INSERT INTO cis_terminations (term_no, acc_no, reason, final_reading, final_invoice_no, deposit_held, balance_at_close,
                         refund_due, requested_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, acc["acc_no"], body.get("reason"), final or None, inv, dep, bal, refund, by))
        audit("termination", no, "REQUEST", {"acc_no": acc["acc_no"], "final_reading": final, "final_invoice": inv,
                                             "deposit": dep, "balance": bal, "refund_due": refund}, by, c)
    return {"term_no": no, "final_invoice": inv, "deposit": dep, "balance": bal, "refund_due": refund,
            "still_owed": round(bal - dep, 2) if bal > dep else 0.0}


def decide_termination(tid: int, approve_: bool, note: str | None, payee: dict | None, by):
    by = need_user(by)
    t = db.fetch_one("SELECT * FROM cis_terminations WHERE id=%s", (tid,))
    if not t or t["status"] != "REQUESTED":
        raise HTTPException(400, "No termination waiting for a decision")
    not_same(t["requested_by"], by, "requested this termination")
    if not approve_:
        db.execute("UPDATE cis_terminations SET status='REJECTED', approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s", (by, note, tid))
        audit("termination", t["term_no"], "REJECT", {"note": note}, by)
        return {"ok": True}
    refund_no = None
    with db.connect() as c:
        closed = refdata.status_for("CLOSED", "TERMINATED")
        old = c.execute("SELECT status FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],)).fetchone()[0]
        c.execute("UPDATE cis_accounts SET status=%s, closed_on=current_date, water_disconnected=TRUE, updated_by=%s, updated_at=now() "
                  "WHERE acc_no=%s", (closed, by, t["acc_no"]))
        c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'status',%s,%s,%s,%s)",
                  (t["acc_no"], old, closed, f"termination {t['term_no']}", by))
        dep = deposit_held(t["acc_no"])
        if dep > 0:
            # the deposit is set against the final balance; anything left over is refunded
            c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, amount, method, reference, note, received_by)
                         VALUES (%s,%s,%s,'DEPOSIT',%s,%s,%s)""", (next_ref(c, "RC"), t["acc_no"], dep, t["term_no"],
                                                                 f"deposit applied on closing ({t['term_no']})", by))
        if float(t["refund_due"] or 0) > 0:
            refund_no = next_ref(c, "RF")
            rid = c.execute("""INSERT INTO cis_refunds (refund_no, acc_no, termination_id, reason, amount, payee, method, pay_to, requested_by)
                               VALUES (%s,%s,%s,'DEPOSIT',%s,%s,%s,%s,%s) RETURNING id""",
                            (refund_no, t["acc_no"], tid, t["refund_due"], (payee or {}).get("payee"), (payee or {}).get("method") or "MPESA",
                             (payee or {}).get("pay_to"), t["requested_by"])).fetchone()[0]
            c.execute("UPDATE cis_terminations SET refund_id=%s WHERE id=%s", (rid, tid))
        c.execute("UPDATE cis_terminations SET status='CLOSED', approved_by=%s, approved_at=now(), decision_note=%s, closed_at=now() WHERE id=%s",
                  (by, note, tid))
        audit("termination", t["term_no"], "APPROVE", {"refund": refund_no}, by, c)
    from ..dms import core as dms          # v4.20: retention of the account's documents runs from the closure
    dms.close_record("ACCOUNT", t["acc_no"])
    return {"ok": True, "refund_no": refund_no}


def refunds(status: str = ""):
    w, a = ("r.status=%s", [status]) if status else ("TRUE", [])
    return plain(db.fetch_all(f"""SELECT r.*, c.name FROM cis_refunds r LEFT JOIN cis_accounts c USING (acc_no)
                                  WHERE {w} ORDER BY r.id DESC LIMIT 300""", a))


def request_refund(body: dict, by):
    by = need_user(by)
    amt = float(body.get("amount") or 0)
    if amt <= 0:
        raise HTTPException(400, "Enter the amount")
    reason = (body.get("reason") or "").upper()
    if reason not in ("DEPOSIT", "OVERPAYMENT", "DOUBLE_PAYMENT", "CANCELLED_APPLICATION", "OTHER"):
        raise HTTPException(400, "Choose the reason")
    if not body.get("acc_no") and reason in ("DEPOSIT", "OVERPAYMENT", "DOUBLE_PAYMENT"):
        raise HTTPException(400, "Choose the account: deposit and overpayment refunds are always tied to an account (and its controls)")
    if body.get("acc_no"):
        from .accounts import balance
        bal = balance(body["acc_no"])["balance"]
        if reason in ("OVERPAYMENT", "DOUBLE_PAYMENT") and amt > -bal + 0.5:
            raise HTTPException(400, f"The account is only KES {max(-bal, 0):,.2f} in credit")
        if reason == "DEPOSIT" and amt > deposit_held(body["acc_no"]) + 0.5:
            raise HTTPException(400, "The amount is more than the deposit held")
    from .integrity import raise_event, refund_checks
    chk = refund_checks(body, by)               # v4.3: refund-to-source, beneficiary, cooling-off, offsets, AML, level
    if chk["offsets"] and not body.get("offset_ack"):
        raise HTTPException(400, "The customer owes on other accounts (" + ", ".join(f"{o['acc_no']} KES {o['owes']:,.0f}" for o in chk["offsets"])
                            + "): offset first, or tick that the customer was told and it is not offset")
    with db.connect() as c:
        no = next_ref(c, "RF")
        c.execute("""INSERT INTO cis_refunds (refund_no, acc_no, reason, amount, payee, method, pay_to, requested_by, source_phone, third_party, kyc_note,
                         risk_score, rule_hits, level, hold_until, offsets, reason_code)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, body.get("acc_no"), reason, amt, body.get("payee"), body.get("method") or "MPESA", body.get("pay_to") or chk["source_phone"], by,
                   chk["source_phone"], chk["third_party"], body.get("kyc_note"), chk["score"], json.dumps(chk["hits"]), chk["level"], chk["hold_until"],
                   json.dumps(chk["offsets"]), body.get("reason_code") or {"DEPOSIT": "RF-01", "OVERPAYMENT": "RF-02", "DOUBLE_PAYMENT": "RF-03"}.get(reason)))
        audit("refund", no, "REQUEST", {**body, "risk": chk["score"], "level": chk["level"]}, by, c)
    for h in chk["hits"]:
        if h["points"] >= 25:
            raise_event(h["rule"], "refund", no, h["points"], h["detail"], body.get("acc_no"), by)
    return {"refund_no": no, "risk_score": chk["score"], "level": chk["level"], "rule_hits": chk["hits"], "hold_until": chk["hold_until"],
            "third_party": chk["third_party"], "blocked": chk["score"] >= 100}


def decide_refund(rid: int, action: str, body: dict, by):
    by = need_user(by)
    r = db.fetch_one("SELECT * FROM cis_refunds WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Refund not found")
    from .integrity import refund_decide_checks
    if action in ("approve", "reject"):
        if r["status"] != "REQUESTED":
            raise HTTPException(400, "This refund is not waiting for approval")
        not_same(r["requested_by"], by, "requested this refund")
        if action == "approve":
            refund_decide_checks(r, "approve", by)
        st = "APPROVED" if action == "approve" else "REJECTED"
        db.execute("UPDATE cis_refunds SET status=%s, approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s", (st, by, body.get("note"), rid))
        audit("refund", r["refund_no"], st, body, by)
    elif action == "paid":
        if r["status"] != "APPROVED":
            raise HTTPException(400, "Only an approved refund can be paid")
        if not (body.get("paid_ref") or "").strip():
            raise HTTPException(400, "Enter the payment reference (M-Pesa B2C, cheque or EFT number)")
        refund_decide_checks(r, "paid", by)
        with db.connect() as c:
            c.execute("UPDATE cis_refunds SET status='PAID', paid_by=%s, paid_at=now(), paid_ref=%s WHERE id=%s", (by, body["paid_ref"], rid))
            if r["acc_no"]:
                # money paid back to the customer: recorded as a negative receipt so the account balance is right
                no = next_ref(c, "RC")
                c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, payer, phone, amount, method, reference, note, received_by, channel, resolution)
                             VALUES (%s,%s,%s,%s,%s,'REFUND',%s,%s,%s,'REFUND','CASE')""", (no, r["acc_no"], r["payee"], r["pay_to"], -float(r["amount"]), r["refund_no"],
                                                                        f"refund {r['refund_no']} paid ({body['paid_ref']})", by))
                a = c.execute("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (r["acc_no"],)).fetchone()
                if a and a[0]:
                    from .messaging import queue_sms
                    queue_sms(c, a[0], f"NAIVAWASCO: refund {r['refund_no']} of KES {float(r['amount']):,.0f} on account {r['acc_no']} has been paid to {r['pay_to'] or r['payee']} "
                                       f"(ref {body['paid_ref']}). Not you? Call us.", r["acc_no"], "refund_paid", by)
            audit("refund", r["refund_no"], "PAID", body, by, c)
    else:
        raise HTTPException(400, "Unknown action")
    return {"ok": True}


def customer_summary(acc_no: str):
    """One-page customer view used by customer service and the phone app."""
    from .accounts import balance, get
    a = get(acc_no)
    return {"account": a, "balance": balance(acc_no), "deposit": deposit_held(acc_no),
            "invoices": plain(db.fetch_all("SELECT invoice_no, inv_date, period, amount, status, kind FROM cis_invoices WHERE acc_no=%s "
                                           "ORDER BY inv_date DESC, id DESC LIMIT 12", (acc_no,))),
            "payments": plain(db.fetch_all("SELECT receipt_no, paid_at, amount, method, reference, status FROM cis_payments WHERE acc_no=%s "
                                           "ORDER BY paid_at DESC LIMIT 12", (acc_no,))),
            "legacy_payments": plain(db.fetch_all("SELECT rcpt_code, rcpt_date, amount FROM collections WHERE acc_no=%s ORDER BY rcpt_date DESC LIMIT 6",
                                                  (acc_no,))),
            "company": {"paybill": config.COMPANY["paybill"], "name": config.COMPANY["name"], "phone": config.COMPANY["phone"]}}
