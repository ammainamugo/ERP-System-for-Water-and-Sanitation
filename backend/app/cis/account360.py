"""The customer account view: everything about one account, one tab at a time.

History before go-live comes from the uploaded billing reports (billing listing, sales, collections, adjustments);
from go-live on it comes from this system's modules (meter readings, billing run, invoices, receipts). Each row says
which. Every query reads by account number on an index, so a tab opens in milliseconds even with years of history.
"""
from datetime import date

from .. import db
from .common import plain


def counts(acc_no: str) -> dict:
    """Tab badges in one round trip."""
    from ..dms import core as dms
    out = dict(db.fetch_one("""SELECT
        (SELECT count(*) FROM cis_readings WHERE acc_no=%(a)s AND status NOT IN ('SUPERSEDED')) +
        (SELECT count(*) FROM billing_listing WHERE acc_no=%(a)s AND stage='POSTED' AND origin='FILE') readings,
        (SELECT count(*) FROM cis_invoices WHERE acc_no=%(a)s) + (SELECT count(*) FROM billing_listing WHERE acc_no=%(a)s AND stage='POSTED' AND origin='FILE') bills,
        (SELECT count(*) FROM cis_payments WHERE acc_no=%(a)s) + (SELECT count(DISTINCT rcpt_code) FROM collections WHERE acc_no=%(a)s AND origin='FILE') payments,
        (SELECT count(*) FROM cis_disconnections WHERE acc_no=%(a)s) disconnections,
        (SELECT count(*) FROM cis_promises WHERE acc_no=%(a)s AND status='OPEN') + (SELECT count(*) FROM cis_payment_plans WHERE acc_no=%(a)s AND status IN ('PENDING','ACTIVE')) commitments,
        (SELECT count(*) FROM cis_recurring_bills WHERE acc_no=%(a)s AND active) recurring,
        (SELECT count(*) FROM cis_requests WHERE acc_no=%(a)s AND status NOT IN ('RESOLVED','CLOSED','CANCELLED','REJECTED')) open_requests,
        (SELECT count(*) FROM cis_requests WHERE acc_no=%(a)s) requests,
        (SELECT count(*) FROM cis_messages WHERE acc_no=%(a)s) + (SELECT count(*) FROM cis_sms_outbox WHERE acc_no=%(a)s) messages,
        0 documents""", {"a": acc_no}))
    out["documents"] = dms.count("ACCOUNT", acc_no)          # v4.20: the documents service holds them
    return out


def readings(acc_no: str, limit: int = 600):
    """This system's readings (with photo, reader, decision) and, for months before it, the billing listing's readings."""
    cis = plain(db.fetch_all("""SELECT id, period, prev_rdg, cur_rdg, consumption, billed_m3, rdg_date, reader, source, exception_code, note, photo,
                                       latitude, longitude, flags, status, method, bill_type, expected, decided_by, decision_note, cancel_reason
                                FROM cis_readings WHERE acc_no=%s ORDER BY period DESC, id DESC LIMIT %s""", (acc_no, limit)))
    have = {r["period"] for r in cis}
    old = plain(db.fetch_all("""SELECT period, prev_rdg, cur_rdg, consp consumption, reading, exempt_type, exempt_reason, rdg_date, acc_status,
                                       water_billed, latitude, longitude
                                FROM billing_listing WHERE acc_no=%s AND stage='POSTED' AND origin='FILE' ORDER BY period DESC LIMIT %s""", (acc_no, limit)))
    for r in cis:
        r["origin"] = "READINGS"
    rows = cis + [{**r, "origin": "LISTING", "status": "BILLED", "method": (r["reading"] or "").upper() or None,
                   "exception_code": r["exempt_type"], "note": r["exempt_reason"]} for r in old if r["period"] not in have]
    rows.sort(key=lambda r: (r["period"] or "", r.get("id") or 0), reverse=True)
    return rows[:limit]


# Material invoices: materials for a connection (survey bill of materials, incl. instalments) and for a repair.
# Connection / reconnection fees, deposits, penalties etc. are other invoices.
MATERIAL_TYPES = ("MATERIAL_FITTINGS", "REPAIR_MATERIALS")
MATERIAL_WORDS = ("material", "fitting")


def bills(acc_no: str, limit: int = 600):
    """Monthly bills (billing run, or the billing listing before it) and one-off invoices, newest first."""
    inv = plain(db.fetch_all("""SELECT i.id, i.invoice_no, i.period, i.inv_date, i.kind, i.amount, i.status, i.basis, i.m3,
                                       (SELECT string_agg(coalesce(nullif(l.description, ''), bt.name, l.bill_type), ', ' ORDER BY l.line) FROM cis_invoice_lines l
                                          LEFT JOIN cis_bill_types bt ON bt.code=l.bill_type WHERE l.invoice_id=i.id) items,
                                       EXISTS (SELECT 1 FROM cis_invoice_lines l WHERE l.invoice_id=i.id AND l.bill_type = ANY(%s)) material
                                FROM cis_invoices i WHERE i.acc_no=%s ORDER BY i.inv_date DESC, i.id DESC LIMIT %s""", (list(MATERIAL_TYPES), acc_no, limit)))
    for r in inv:
        r["origin"] = "BILLING"
    cisp = {r["period"] for r in inv if r["kind"] == "PERIODIC" and r["status"] != "CANCELLED"}
    old = plain(db.fetch_all("""SELECT period, consp m3, water, sewer, sanitation_levy levy, meter_rent, fittings, connection, others, total_bill amount,
                                       opening_bal, closing_bal, reading
                                FROM billing_listing WHERE acc_no=%s AND stage='POSTED' AND origin='FILE' ORDER BY period DESC LIMIT %s""", (acc_no, limit)))
    hist = [{**r, "origin": "LISTING", "kind": "PERIODIC", "status": "BILLED", "invoice_no": None, "inv_date": r["period"],
             "items": ", ".join(k.replace("_", " ") for k in ("water", "sewer", "levy", "meter_rent", "fittings", "connection", "others") if float(r.get(k) or 0)),
             "material": bool(float(r.get("fittings") or 0))} for r in old if r["period"] not in cisp]
    # one-off invoices before go-live (sales file): anything other than the monthly water/sewer/levy/rent lines
    oneoff = plain(db.fetch_all("""SELECT invoice_code invoice_no, min(invo_date) inv_date, min(period) period, sum(amount) amount,
                                          string_agg(DISTINCT bill_type, ', ') items
                                   FROM sales WHERE acc_no=%s AND lower(trim(bill_type)) NOT IN ('water bill','sewer bill','sanitation levy','meter rent')
                                   GROUP BY invoice_code ORDER BY min(invo_date) DESC LIMIT 300""", (acc_no,)))
    for r in oneoff:
        r.update(origin="LISTING", kind="ONE_OFF", status="BILLED", material=any(w in (r["items"] or "").lower() for w in MATERIAL_WORDS))
    rows = inv + hist + oneoff
    rows.sort(key=lambda r: (str(r.get("inv_date") or r.get("period") or "")), reverse=True)
    return rows


def materials(acc_no: str):
    """Material invoices (connection materials from the survey, repair materials from plumbers), the connection bill of
    materials, repairs recorded at the premises, and the materials instalment plan(s)."""
    inv = [r for r in bills(acc_no, 600) if r.get("material")]
    conn = plain(db.fetch_all("""SELECT app_no, status, bom, survey_by, survey_at, quote_amount, invoice_no FROM cis_applications
                                 WHERE acc_no=%s AND bom IS NOT NULL AND jsonb_array_length(bom) > 0 ORDER BY id DESC""", (acc_no,)))
    repairs = plain(db.fetch_all("""SELECT repair_no, request_ref, plumber, work_done, chargeable, lines, total, photos, status, decided_by,
                                           decided_at, decision_note, invoice_no, created_at FROM cis_repairs WHERE acc_no=%s ORDER BY id DESC""", (acc_no,)))
    plans = plain(db.fetch_all("""SELECT p.id, p.plan_no, p.status, p.arrears total, p.down_payment, p.installments, p.installment, p.start_date, a.app_no
                                  FROM cis_payment_plans p LEFT JOIN cis_applications a ON a.id=p.application_id
                                  WHERE p.acc_no=%s AND p.plan_type='MATERIALS' ORDER BY p.id DESC""", (acc_no,)))
    for p in plans:
        p["schedule"] = plain(db.fetch_all("SELECT n, due_date, amount, paid, status, invoice_no FROM cis_plan_installments WHERE plan_id=%s ORDER BY n", (p["id"],)))
    return {"invoices": inv, "plans": plans, "connection": conn, "repairs": repairs}


def payments(acc_no: str, limit: int = 1000):
    cis = plain(db.fetch_all("""SELECT receipt_no ref, paid_at at, amount, method, reference, payer, status, received_by, reversal_reason, transferred_to
                                FROM cis_payments WHERE acc_no=%s ORDER BY paid_at DESC LIMIT %s""", (acc_no, limit)))
    for r in cis:
        r["origin"] = "RECEIPTS"
    # uploaded receipts, one row per receipt number (the report splits a receipt over bill types); none that the system also holds
    old = plain(db.fetch_all("""SELECT rcpt_code ref, min(rcpt_date) at, sum(amount) amount, string_agg(DISTINCT bill_type, ', ') method,
                                       max(reference) reference, NULL payer, 'POSTED' status, max(upload_id) upload_id
                                FROM collections WHERE acc_no=%s AND origin='FILE'
                                  AND coalesce(reference,'') NOT IN (SELECT reference FROM cis_payments WHERE acc_no=%s AND reference IS NOT NULL)
                                GROUP BY rcpt_code ORDER BY min(rcpt_date) DESC LIMIT %s""", (acc_no, acc_no, limit)))
    for r in old:
        r["origin"] = "LISTING"
    rows = cis + old
    rows.sort(key=lambda r: str(r["at"] or ""), reverse=True)
    return rows[:limit]


def ledger(acc_no: str):
    """Running balance: billing listing months before go-live, then every invoice, receipt and adjustment."""
    a = db.fetch_one("SELECT opening_balance, opening_date FROM cis_accounts WHERE acc_no=%s", (acc_no,)) or {}
    since = a.get("opening_date") or date(1900, 1, 1)
    hist = plain(db.fetch_all("""SELECT period, opening_bal, total_bill, closing_bal FROM billing_listing
                                 WHERE acc_no=%s AND stage='POSTED' AND period < %s ORDER BY period""", (acc_no, since)))
    rec = {r["period"]: float(r["v"]) for r in db.fetch_all("SELECT period, sum(amount) v FROM collections WHERE acc_no=%s AND period < %s GROUP BY 1", (acc_no, since))}
    rows = [{"date": h["period"], "kind": "MONTH", "ref": None, "text": "Monthly bill (billing listing)", "debit": float(h["total_bill"] or 0),
             "credit": rec.get(h["period"], 0.0), "balance": float(h["closing_bal"]) if h["closing_bal"] is not None else None, "origin": "LISTING"} for h in hist]
    # v4.5: the same rows as the balance, the statement and the portal (system and uploaded, de-duplicated)
    from .ledger import transactions
    tx = []
    for t in transactions(acc_no)["rows"]:
        t = dict(t)
        t["origin"] = "LISTING" if t["origin"] == "FILE" else ("RECEIPTS" if t["kind"] in ("RECEIPT", "REVERSAL") else "BILLING")
        tx.append(t)
    tx.sort(key=lambda t: (str(t["date"] or ""), {"INVOICE": 0, "ADJUSTMENT": 1, "RECEIPT": 2, "REVERSAL": 3}[t["kind"]]))
    run = float(a.get("opening_balance") or 0)
    opening = {"date": since if a.get("opening_date") else None, "kind": "OPENING", "ref": None, "text": "Opening balance at go-live", "debit": None,
               "credit": None, "balance": run, "origin": "BILLING"}
    for t in tx:
        run += t["debit"] - t["credit"]
        t["balance"] = round(run, 2)
    return {"rows": plain(rows + [opening] + tx)[::-1], "balance": round(run, 2)}


def disconnections(acc_no: str):
    orders = plain(db.fetch_all("SELECT * FROM cis_disconnections WHERE acc_no=%s ORDER BY created_at DESC", (acc_no,)))
    status_changes = plain(db.fetch_all("""SELECT at, old, new, reason, by_user FROM cis_account_changes WHERE acc_no=%s AND field='status'
                                           ORDER BY at DESC LIMIT 100""", (acc_no,)))
    listing = plain(db.fetch_all("""SELECT period, acc_status, disc_type FROM billing_listing WHERE acc_no=%s AND stage='POSTED'
                                    AND coalesce(disc_type,'') <> '' ORDER BY period DESC LIMIT 36""", (acc_no,)))
    return {"orders": orders, "status_changes": status_changes, "listing": listing}


def commitments(acc_no: str):
    promises = plain(db.fetch_all("SELECT * FROM cis_promises WHERE acc_no=%s ORDER BY created_at DESC LIMIT 50", (acc_no,)))
    plans = plain(db.fetch_all("SELECT * FROM cis_payment_plans WHERE acc_no=%s AND coalesce(plan_type,'ARREARS')='ARREARS' ORDER BY id DESC", (acc_no,)))
    for p in plans:
        p["schedule"] = plain(db.fetch_all("SELECT n, due_date, amount, paid, status FROM cis_plan_installments WHERE plan_id=%s ORDER BY n", (p["id"],)))
    actions = plain(db.fetch_all("SELECT * FROM cis_debt_actions WHERE acc_no=%s ORDER BY at DESC LIMIT 100", (acc_no,)))
    return {"promises": promises, "plans": plans, "actions": actions}


def location(acc_no: str):
    a = db.fetch_one("SELECT acc_no, name, latitude, longitude, plot_no, landmark, zone, route, meter_no FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    pts = []
    if a and a["latitude"] is not None:
        pts.append({"lat": float(a["latitude"]), "lon": float(a["longitude"]), "label": "Account location", "kind": "ACCOUNT"})
    for r in db.fetch_all("""SELECT DISTINCT ON (period) period, latitude, longitude FROM billing_listing WHERE acc_no=%s AND stage='POSTED'
                             AND latitude IS NOT NULL AND latitude <> 0 ORDER BY period DESC LIMIT 1""", (acc_no,)):
        pts.append({"lat": float(r["latitude"]), "lon": float(r["longitude"]), "label": f"Billing listing {r['period']:%b %Y}", "kind": "LISTING"})
    for r in db.fetch_all("""SELECT period, latitude, longitude, reader FROM cis_readings WHERE acc_no=%s AND latitude IS NOT NULL
                             ORDER BY period DESC LIMIT 3""", (acc_no,)):
        pts.append({"lat": float(r["latitude"]), "lon": float(r["longitude"]), "label": f"Reading {r['period']:%b %Y} ({r['reader']})", "kind": "READING"})
    for r in db.fetch_all("""SELECT period, latitude, longitude, meter_no, meter_mismatch FROM cis_reading_geo WHERE acc_no=%s
                             ORDER BY period DESC LIMIT 2""", (acc_no,)):     # v4.12: uploaded coordinates report
        pts.append({"lat": float(r["latitude"]), "lon": float(r["longitude"]), "kind": "UPLOAD", "mismatch": r["meter_mismatch"],
                    "label": f"Coordinates report {r['period']:%b %Y}" + (f" (meter {r['meter_no']} differs from the account's: check)" if r["meter_mismatch"] else "")})
    for r in db.fetch_all("""SELECT job_no, kind, latitude, longitude, installed_at FROM cis_meter_jobs WHERE acc_no=%s AND latitude IS NOT NULL
                             ORDER BY installed_at DESC NULLS LAST LIMIT 3""", (acc_no,)):
        pts.append({"lat": float(r["latitude"]), "lon": float(r["longitude"]), "label": f"Meter {r['kind'].lower()} {r['job_no']}", "kind": "METER_JOB"})
    for r in db.fetch_all("""SELECT order_no, latitude, longitude, disconnected_at FROM cis_disconnections WHERE acc_no=%s AND latitude IS NOT NULL
                             ORDER BY disconnected_at DESC NULLS LAST LIMIT 3""", (acc_no,)):
        pts.append({"lat": float(r["latitude"]), "lon": float(r["longitude"]), "label": f"Disconnection {r['order_no']}", "kind": "DISCONNECTION"})
    pts = [p for p in pts if p["lat"] and p["lon"]]                  # 0,0 is "not captured"
    if not any(p["kind"] == "ACCOUNT" for p in pts):                 # no confirmed position: best evidence first, a mismatched upload last
        pts.sort(key=lambda p: (p.get("mismatch") is True, {"READING": 0, "METER_JOB": 1, "LISTING": 2, "UPLOAD": 3, "DISCONNECTION": 4}.get(p["kind"], 5)))
    return {"account": plain(a), "points": pts}


def messages(acc_no: str):
    rows = plain(db.fetch_all("""SELECT id, channel, to_addr, subject, body, doc_kind, doc_ref, status, error, created_by, created_at, sent_at
                                 FROM cis_messages WHERE acc_no=%s ORDER BY created_at DESC LIMIT 200""", (acc_no,)))
    sms = plain(db.fetch_all("""SELECT id, 'SMS' channel, to_phone to_addr, NULL subject, message body, kind doc_kind, NULL doc_ref, status, error,
                                       created_by, created_at, sent_at FROM cis_sms_outbox WHERE acc_no=%s ORDER BY created_at DESC LIMIT 200""", (acc_no,)))
    out = rows + sms
    out.sort(key=lambda r: str(r["created_at"]), reverse=True)
    return out[:300]


def audit_trail(acc_no: str, limit: int = 300):
    """Every recorded action on the account and its documents, plus who opened it."""
    refs = [acc_no]
    for q in ("SELECT invoice_no r FROM cis_invoices WHERE acc_no=%s", "SELECT receipt_no r FROM cis_payments WHERE acc_no=%s",
              "SELECT order_no r FROM cis_disconnections WHERE acc_no=%s", "SELECT ref r FROM cis_requests WHERE acc_no=%s",
              "SELECT plan_no r FROM cis_payment_plans WHERE acc_no=%s", "SELECT term_no r FROM cis_terminations WHERE acc_no=%s",
              "SELECT job_no r FROM cis_meter_jobs WHERE acc_no=%s", "SELECT id::text r FROM cis_readings WHERE acc_no=%s"):
        refs += [r["r"] for r in db.fetch_all(q + " LIMIT 2000", (acc_no,))]
    acts = plain(db.fetch_all("""SELECT at, entity, ref, action, detail, by_user FROM cis_audit
                                 WHERE ref = ANY(%s) OR detail->>'acc_no' = %s ORDER BY at DESC LIMIT %s""", (refs, acc_no, limit)))
    changes = plain(db.fetch_all("SELECT at, field, old, new, reason, by_user FROM cis_account_changes WHERE acc_no=%s ORDER BY at DESC LIMIT %s", (acc_no, limit)))
    views = plain(db.fetch_all("""SELECT at, username, action, method, path, status, ip FROM sys_audit
                                  WHERE (path LIKE %s OR path LIKE %s) ORDER BY at DESC LIMIT 100""",
                               (f"/api/cis/accounts/{acc_no}%", f"/api/accounts/{acc_no}%")))
    return {"actions": acts, "changes": changes, "access": views}
