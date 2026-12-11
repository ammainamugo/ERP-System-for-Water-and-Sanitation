"""Customer self-service on the one ledger (v4.6): everything a customer may see or do about an account registered under
their name, read from the same rows staff see (ledger.py), so the portal, the customer app, the staff app and the back office
always agree.

  overview      balance, what is due and by when, last bill and payment, usage trend and insights, what to do next
  statement     every invoice, payment, adjustment and reversal with a running balance (system and uploaded history)
  bills         monthly bills (system and uploaded) with a plain-language explanation of each
  payments      receipts (system and uploaded) with receipt PDFs; live status of an M-Pesa prompt until the receipt exists
  invoices / adjustments / readings / tickets
  self-reading  photo + figure in the reading window → screened like a field reading → billed on it, or a re-read is sent to the
                route's reader (staff app) when it does not look right; the customer sees the estimated bill and can pay at once
  preferences   paperless bill, payment reminders, high-usage alert
Access: an account must be LINKED to the signed-in customer (registered phone or ID match, or verified by customer service).
"""
from __future__ import annotations

import os
import secrets
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import Response

from .. import config, db
from ..cis import ledger as L
from ..cis.common import balances, plain
from .api import _log, _mine, me

router = APIRouter(prefix="/api/portal", tags=["customer self-service"])
DEFAULT_PREFS = {"paperless": False, "reminders": True, "remind_days": 3, "high_usage_alert": True, "high_usage_pct": 50}


def _settings() -> dict:
    r = db.fetch_one("SELECT value FROM cis_settings WHERE key='portal'")
    v = (r or {}).get("value") or {}
    return {"due_days": 14, "reading_window_days": 7, "self_readings_per_cycle": 3, **(v if isinstance(v, dict) else {})}


def _acc(acc_no: str) -> dict:
    a = db.fetch_one("""SELECT acc_no, name, status, service, category, zone, route, meter_no, plot_no, landmark, mobile, email, households,
                               opening_balance, opening_date, last_reading, last_reading_date, latitude, longitude
                        FROM cis_accounts WHERE acc_no=%s""", (acc_no,))
    if not a:
        raise HTTPException(404, "Account not found")
    return a


def _prefs(uid: int, acc_no: str) -> dict:
    r = db.fetch_one("SELECT prefs FROM portal_preferences WHERE user_id=%s AND acc_no=%s", (uid, acc_no))
    return {**DEFAULT_PREFS, **((r or {}).get("prefs") or {})}


def _usage(acc_no: str, months: int = 13) -> list:
    return plain(db.fetch_all("""SELECT period, consumption m3, kind, cur_rdg, prev_rdg FROM (
                                     SELECT * FROM cis_history WHERE acc_no=%s ORDER BY period DESC LIMIT %s) h ORDER BY period""", (acc_no, months)))


def _bills(acc_no: str, limit: int = 24) -> list:
    """One row per billing month: the system's periodic invoice, else the uploaded listing month."""
    sysb = {r["period"]: r for r in db.fetch_all("""SELECT period, invoice_no, inv_date, amount, basis, m3, status FROM cis_invoices
                                                     WHERE acc_no=%s AND kind='PERIODIC' AND status <> 'CANCELLED' ORDER BY period DESC LIMIT %s""",
                                                  (acc_no, limit))}
    out = []
    for r in db.fetch_all("""SELECT period, total_bill, water_billed, consp, reading, origin FROM billing_listing
                             WHERE acc_no=%s AND stage='POSTED' ORDER BY period DESC LIMIT %s""", (acc_no, limit)):
        s = sysb.pop(r["period"], None)
        out.append({"period": r["period"], "amount": float(s["amount"] if s else r["total_bill"] or 0), "m3": float((s or {}).get("m3") or r["water_billed"] or r["consp"] or 0),
                    "basis": (s or {}).get("basis") or (r["reading"] or "").upper() or None, "invoice_no": (s or {}).get("invoice_no"),
                    "date": (s or {}).get("inv_date") or (r["period"] + timedelta(days=31)).replace(day=1) - timedelta(days=1),
                    "origin": "SYSTEM" if s else r["origin"]})
    for p, s in sysb.items():
        out.append({"period": p, "amount": float(s["amount"]), "m3": float(s["m3"] or 0), "basis": s["basis"], "invoice_no": s["invoice_no"],
                    "date": s["inv_date"], "origin": "SYSTEM"})
    out.sort(key=lambda b: b["period"], reverse=True)
    return plain(out[:limit])


def _reading_window(acc: dict) -> dict:
    """Is there a billing month open for this account's readings, and may the customer send one?"""
    cyc = db.fetch_one("SELECT period, status FROM cis_cycles WHERE status NOT IN ('BILLED') ORDER BY period DESC LIMIT 1")
    if not cyc:
        return {"open": False, "why": "Readings open a few days before the billing date."}
    sent = db.fetch_one("SELECT count(*) n FROM cis_readings WHERE acc_no=%s AND period=%s AND source='SELF'", (acc["acc_no"], cyc["period"]))["n"]
    done = db.fetch_one("""SELECT source, status, cur_rdg FROM cis_readings WHERE acc_no=%s AND period=%s AND status <> 'SUPERSEDED'
                           ORDER BY id DESC LIMIT 1""", (acc["acc_no"], cyc["period"]))
    lim = int(_settings()["self_readings_per_cycle"])
    from .. import refdata
    if not acc.get("meter_no") or refdata.is_sewer_only(acc.get("service")):
        return {"open": False, "period": cyc["period"], "why": "This account is not billed on a meter reading (flat rate or assessed sewer)."}
    return {"open": sent < lim and cyc["status"] in ("OPEN", "DRAFT"), "period": cyc["period"], "sent": sent, "limit": lim,
            "latest": plain(done) if done else None,
            "why": None if sent < lim else f"You have sent {sent} readings this month; the meter reader will confirm it."}


def _insights(acc: dict, usage: list, bills: list) -> list:
    out = []
    vals = [float(u["m3"] or 0) for u in usage if u["m3"] is not None]
    if len(vals) >= 4:
        last, avg = vals[-1], sum(vals[-7:-1]) / max(1, len(vals[-7:-1]))
        if avg > 0 and last > avg * 1.5 and last - avg >= 5:
            out.append({"tone": "warn", "title": "Higher than usual",
                        "text": f"You used {last:,.0f} m³ last month against your usual {avg:,.0f} m³. If nothing changed at home, check for a leak: "
                                "close all taps and watch the meter for 30 minutes — if it moves, there is a leak.", "action": "leak"})
        elif avg > 0 and last < avg * 0.5 and avg >= 5:
            out.append({"tone": "info", "title": "Much lower than usual",
                        "text": f"{last:,.0f} m³ against your usual {avg:,.0f} m³. If the meter is stuck or was not read, send us a reading.", "action": "read"})
        med = db.fetch_one("""SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY h.consumption) m FROM cis_history h JOIN cis_accounts a USING (acc_no)
                              WHERE a.category=%s AND h.period=%s AND h.consumption > 0""", (acc["category"], usage[-1]["period"]))
        if med and med["m"]:
            m = float(med["m"])
            out.append({"tone": "info", "title": "Compared with similar customers",
                        "text": f"Customers in your category used about {m:,.0f} m³ that month; you used {last:,.0f} m³."})
    est = [b for b in bills[:3] if (b.get("basis") or "").upper() not in ("ACTUAL", "ASSESSED", "")]
    from .. import refdata
    if len(est) >= 2 and acc.get("meter_no") and not refdata.is_sewer_only(acc.get("service")):
        out.append({"tone": "warn", "title": "Your recent bills were estimated",
                    "text": "We could not read the meter. Send a photo of your meter in the reading window and you will be billed on it.", "action": "read"})
    return out


# ------------------------------------------------------------------ overview
@router.get("/accounts/{acc_no}/overview")
def overview(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    a = _acc(acc_no)
    bal = float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)
    bills = _bills(acc_no, 13)
    last_bill = bills[0] if bills else None
    due = None
    if last_bill and bal > 0:
        due = (date.fromisoformat(str(last_bill["date"])[:10]) + timedelta(days=int(_settings()["due_days"]))).isoformat()
    last_pay = (L.receipts(acc_no=acc_no, limit=1) or [None])[0]
    usage = _usage(acc_no)
    plan = db.fetch_one("""SELECT plan_no, installment, installments, status, (SELECT min(due_date) FROM cis_plan_installments i WHERE i.plan_id=p.id
                           AND i.status <> 'PAID') next_due FROM cis_payment_plans p WHERE acc_no=%s AND status='ACTIVE' ORDER BY id DESC LIMIT 1""", (acc_no,))
    tickets = db.fetch_one("SELECT count(*) n FROM crm.ticket WHERE acc_no=%s AND status NOT IN ('RESOLVED','CLOSED','CANCELLED')", (acc_no,))["n"]
    pending_req = db.fetch_one("""SELECT id, amount, status, created_at FROM cis_payment_requests WHERE acc_no=%s AND status IN ('SENT','PENDING')
                                  AND created_at > now() - interval '10 minutes' ORDER BY id DESC LIMIT 1""", (acc_no,))
    keep = ("acc_no", "name", "status", "service", "category", "zone", "route", "meter_no", "plot_no", "landmark", "households")
    from .api import access, closed_grace_days
    acc_access = access(u["id"], acc_no)
    closure = None
    if acc_access != "FULL":
        cl = db.fetch_one("""SELECT t.term_no, t.stage, t.refund_mode, t.refund_due, t.transfer_acc, t.final_invoice_no, r.refund_no, r.status refund_status, r.paid_at
                               FROM cis_terminations t LEFT JOIN cis_refunds r ON r.id=t.refund_id WHERE t.acc_no=%s ORDER BY t.id DESC LIMIT 1""", (acc_no,))
        closure = {**(plain(cl) if cl else {}), "closed_on": plain(a.get("closed_on")),
                   "visible_until": plain(a["closed_on"] + timedelta(days=closed_grace_days())) if a.get("closed_on") else None}
    return plain({"account": {k: a[k] for k in keep}, "access": acc_access, "closure": closure, "balance": bal, "due_date": due, "last_bill": last_bill, "last_payment": last_pay,
                  "usage": usage, "insights": _insights(a, usage, bills), "plan": plan, "open_tickets": tickets,
                  "reading": _reading_window(a) if acc_access == "FULL" else {"open": False},
                  "preferences": _prefs(u["id"], acc_no), "pending_payment": pending_req, "paybill": config.COMPANY["paybill"],
                  "last_reading": {"value": a["last_reading"], "date": a["last_reading_date"]}})


# ------------------------------------------------------------------ statement and lists
@router.get("/accounts/{acc_no}/statement")
def statement(acc_no: str, date_from: str = "", date_to: str = "", u=Depends(me)):
    _mine(u, acc_no)
    t = L.transactions(acc_no)
    d0 = date.fromisoformat(date_from) if date_from else None
    d1 = date.fromisoformat(date_to) if date_to else None
    rows, opening = [], t["opening_balance"]
    for r in t["rows"]:
        d = date.fromisoformat(str(r["date"])[:10]) if r["date"] else None
        if d0 and d and d < d0:
            opening = r["balance"]
            continue
        if d1 and d and d > d1:
            continue
        rows.append({k: r[k] for k in ("date", "kind", "ref", "text", "debit", "credit", "balance", "origin")})
    return {"opening_balance": opening, "opening_date": str(d0 or t["opening_date"]), "rows": rows,
            "closing_balance": rows[-1]["balance"] if rows else opening,
            "totals": {"billed": round(sum(r["debit"] for r in rows), 2), "paid": round(sum(r["credit"] for r in rows), 2)}}


@router.get("/accounts/{acc_no}/bills")
def bills(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    return _bills(acc_no, 36)


@router.get("/accounts/{acc_no}/bills/{period}/explain")
def explain(acc_no: str, period: str, u=Depends(me)):
    """Why this bill is what it is, in plain words."""
    _mine(u, acc_no)
    p = date.fromisoformat(period[:10]).replace(day=1)
    a = _acc(acc_no)
    row = db.fetch_one("""SELECT * FROM billing_listing WHERE acc_no=%s AND period=%s AND stage='POSTED'""", (acc_no, p))
    inv = db.fetch_one("""SELECT i.*, r.exception_code, r.rdg_date, r.source rsource FROM cis_invoices i LEFT JOIN cis_readings r ON r.id=i.reading_id
                          WHERE i.acc_no=%s AND i.period=%s AND i.kind='PERIODIC' AND i.status <> 'CANCELLED'""", (acc_no, p))
    if not row and not inv:
        raise HTTPException(404, "No bill for that month")
    lines = []
    if inv:
        for l in db.fetch_all("""SELECT coalesce(bt.name, l.bill_type) name, l.qty, l.rate, l.amount, l.description FROM cis_invoice_lines l
                                 LEFT JOIN cis_bill_types bt ON bt.code=l.bill_type WHERE l.invoice_id=%s ORDER BY l.line""", (inv["id"],)):
            lines.append({"name": l["name"], "amount": float(l["amount"]), "detail": l["description"]})
    else:
        for k, n in (("water", "Water"), ("sewer", "Sewer"), ("sanitation_levy", "Sanitation levy"), ("meter_rent", "Meter rent"),
                     ("fittings", "Fittings"), ("connection", "Connection"), ("others", "Other charges")):
            if float(row.get(k) or 0):
                lines.append({"name": n, "amount": float(row[k]), "detail": None})
    h = db.fetch_one("SELECT * FROM cis_history WHERE acc_no=%s AND period=%s", (acc_no, p)) or {}
    m3 = float((inv or {}).get("m3") or h.get("consumption") or (row or {}).get("water_billed") or (row or {}).get("consp") or 0)
    basis = ((inv or {}).get("basis") or h.get("kind") or (row or {}).get("reading") or "").upper()
    prev = db.fetch_all("SELECT period, consumption FROM cis_history WHERE acc_no=%s AND period < %s ORDER BY period DESC LIMIT 6", (acc_no, p))
    avg = sum(float(x["consumption"] or 0) for x in prev) / len(prev) if prev else None
    last = float(prev[0]["consumption"] or 0) if prev else None
    total = float((inv or {}).get("amount") or (row or {}).get("total_bill") or sum(l["amount"] for l in lines))
    prev_bill = db.fetch_one("""SELECT coalesce((SELECT amount FROM cis_invoices WHERE acc_no=%(a)s AND period=%(p)s AND kind='PERIODIC' AND status <> 'CANCELLED' LIMIT 1),
                                         (SELECT total_bill FROM billing_listing WHERE acc_no=%(a)s AND period=%(p)s AND stage='POSTED')) v""",
                             {"a": acc_no, "p": (p - timedelta(days=1)).replace(day=1)})["v"]
    why = []
    if basis == "ACTUAL":
        why.append(f"Billed on an actual reading: {h.get('prev_rdg') if h.get('prev_rdg') is not None else '–'} → {h.get('cur_rdg') if h.get('cur_rdg') is not None else '–'}"
                   f" = {m3:,.0f} m³" + (" (a reading you sent)" if (inv or {}).get("rsource") == "SELF" else "") + ".")
    elif basis == "ASSESSED":
        why.append(f"Sewer-only account: billed on the assessed volume of {m3:,.0f} m³ a month (from your water source or the number of houses). "
                   "Ask us to review it if your use has changed.")
    elif basis:
        code = str((inv or {}).get("exception_code") or "").replace("_", " ").lower()
        why.append(f"Estimated at {m3:,.0f} m³ because the meter was not read{(' (' + code + ')') if code else ''}. Your next actual reading corrects it "
                   "automatically. Send us a meter photo next month to avoid estimates.")
    if avg is not None and avg > 0:
        diff = (m3 - avg) / avg * 100
        if abs(diff) >= 20:
            why.append(f"{'More' if diff > 0 else 'Less'} water than your 6-month average of {avg:,.0f} m³ ({diff:+.0f}%).")
    if prev_bill is not None and float(prev_bill) > 0:
        d = total - float(prev_bill)
        if abs(d) >= 1:
            why.append(f"KES {abs(d):,.0f} {'more' if d > 0 else 'less'} than last month's bill (KES {float(prev_bill):,.0f}).")
    if any("sewer" in l["name"].lower() for l in lines):
        why.append("Sewer is charged as a share of the water you use (or per house where there is no meter).")
    return plain({"period": p, "invoice_no": (inv or {}).get("invoice_no"), "total": total, "m3": m3, "basis": basis or None, "lines": lines,
                  "readings": {"previous": h.get("prev_rdg"), "current": h.get("cur_rdg")}, "average_m3": avg, "last_m3": last, "why": why,
                  "category": a["category"]})


@router.get("/accounts/{acc_no}/payments")
def payments(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    rows = L.receipts(acc_no=acc_no, limit=200)
    for r in rows:
        r["pdf"] = r["origin"] == "SYSTEM" and r["status"] == "POSTED"
    return rows


@router.get("/accounts/{acc_no}/invoices")
def invoices(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    return [r for r in L.invoices(acc_no=acc_no, limit=200) if r["status"] != "CANCEL_PENDING"]


@router.get("/accounts/{acc_no}/adjustments")
def adjustments(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    return plain(db.fetch_all("""SELECT coalesce(adj_no, 'ADJ-' || id) ref, coalesce(adj_date, period) date, period, adj_type kind, amount, particulars,
                                        CASE WHEN source='CIS' THEN 'SYSTEM' ELSE 'FILE' END origin
                                 FROM adjustments WHERE acc_no=%s ORDER BY coalesce(adj_date, period) DESC LIMIT 100""", (acc_no,)))


@router.get("/accounts/{acc_no}/readings")
def readings(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    a = _acc(acc_no)
    mine = plain(db.fetch_all("""SELECT id, period, cur_rdg, consumption, status, received_at, photo IS NOT NULL has_photo, decision_note FROM cis_readings
                                 WHERE acc_no=%s AND source='SELF' ORDER BY id DESC LIMIT 24""", (acc_no,)))
    from ..cis.readings import STATUS_GROUP
    for r in mine:
        g = STATUS_GROUP.get(r["status"], "")
        r["state"] = {"OK": "accepted", "ACCEPTED": "accepted", "CORRECTED": "accepted", "FLAGGED": "being checked", "REREAD": "a reader will visit",
                      "SUPERSEDED": "replaced by a later reading", "ESTIMATE": "not used: billed on estimate", "CARRIED": "accepted"}.get(r["status"], g.lower())
    return {"history": _usage(acc_no, 36), "mine": mine, "window": _reading_window(a), "meter_no": a["meter_no"],
            "last": {"value": a["last_reading"], "date": a["last_reading_date"]}}


@router.post("/accounts/{acc_no}/readings")
def submit_reading(req: Request, acc_no: str, body: dict = Body(...), u=Depends(me)):
    """The customer reads the meter: figure + photo. Screened exactly like a field reading; the response says what happens next and
    what the bill will roughly be, so the customer can pay straight away."""
    _mine(u, acc_no, write=True)
    a = _acc(acc_no)
    w = _reading_window(a)
    if not w["open"]:
        raise HTTPException(400, w.get("why") or "Readings are not open right now")
    try:
        cur = float(str(body.get("reading")).replace(",", "").strip())
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter the black numbers on the meter (whole cubic metres)") from None
    if not body.get("photo"):
        raise HTTPException(400, "Add a clear photo of the meter face so we can check the figure")
    if a["last_reading"] is not None and cur < float(a["last_reading"]):
        raise HTTPException(400, f"That is lower than the last reading ({float(a['last_reading']):,.0f}). Check the figure — read only the black digits.")
    from ..cis.readings import STATUS_GROUP, capture
    r = capture({"period": str(w["period"]), "acc_no": acc_no, "cur_rdg": cur, "photo": body["photo"], "rdg_date": date.today().isoformat(),
                 "reader": f"customer {u['phone']}", "note": (body.get("note") or "")[:300] or "sent by the customer",
                 "latitude": body.get("latitude"), "longitude": body.get("longitude"), "client_uuid": body.get("client_uuid")},
                f"portal:{u['phone']}", source="SELF")
    last = float(a["last_reading"]) if a["last_reading"] is not None else cur
    m3 = max(0.0, cur - last)
    est = None
    try:
        from ..cis.billing import compute_one
        acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
        wtr, sew, lev = compute_one(acc, m3, last, cur, "ACTUAL", w["period"])
        est = round(wtr + sew + lev + float(acc.get("meter_rent") or 0), 2)
    except Exception:  # noqa: BLE001
        pass
    st = db.fetch_one("SELECT status FROM cis_readings WHERE id=%s", (r["id"],))["status"]
    ok = st in ("OK", "ACCEPTED", "CORRECTED")
    bal = float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)
    _log(req, u, "PORTAL_READING", f"{acc_no} {cur} {st}")
    return {"id": r["id"], "status": st, "accepted": ok, "m3": m3, "estimated_bill": est, "balance": bal,
            "message": ("Thank you — your reading is accepted and this month's bill will use it." if ok else
                        "Thank you — your reading looks different from what we expected, so we will check it (a meter reader may visit). "
                        "You will be billed on it once confirmed."),
            "pay_suggestion": round(max(bal, 0) + (est or 0), 0) if est is not None else round(max(bal, 0), 0),
            "group": STATUS_GROUP.get(st)}


@router.get("/accounts/{acc_no}/tickets")
def tickets(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    from ..crm import setup
    rows = plain(db.fetch_all("""SELECT t.ref, t.status, t.short_message, t.created_at, t.resolution_due, t.resolved_at, coalesce(s.public_name, s.name) category
                                 FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id WHERE t.acc_no=%s ORDER BY t.id DESC LIMIT 50""", (acc_no,)))
    for r in rows:
        r["status_public"] = setup.STATUSES.get(r["status"], r["status"])
    return rows


@router.get("/receipts/{no}.pdf")
def receipt_pdf(no: str, u=Depends(me)):
    p = db.fetch_one("SELECT acc_no FROM cis_payments WHERE receipt_no=%s", (no,))
    if not p or not p["acc_no"]:
        raise HTTPException(404, "Receipt not found")
    _mine(u, p["acc_no"])
    from ..cis.customers import receipt_pdf as pdf
    return Response(pdf(no), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="receipt_{no}.pdf"'})


# ------------------------------------------------------------------ paying: prompt → live status → receipt
@router.post("/accounts/{acc_no}/pay")
def pay(req: Request, acc_no: str, body: dict = Body(...), u=Depends(me)):
    """M-Pesa prompt to the customer's phone. Returns the request id to follow until the receipt exists."""
    from ..cis.revenue import pay_prompt
    _mine(u, acc_no)
    from .api import access
    if access(u["id"], acc_no) != "FULL":         # closed: only what is still owed can be paid
        owes = float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)
        if owes <= 0.5:
            raise HTTPException(400, "This account is closed and owes nothing")
        if float(body.get("amount") or 0) > owes + 0.5:
            raise HTTPException(400, f"This account is closed: pay up to KES {owes:,.2f}, what is still owed")
    r = pay_prompt({"acc_no": acc_no, "phone": body.get("phone") or u["phone"], "amount": body.get("amount"), "kind": "PORTAL"}, f"portal:{u['phone']}")
    _log(req, u, "PORTAL_PAY_PROMPT", f"{acc_no} {body.get('amount')} {r.get('status')}")
    if r.get("status") == "NOT_CONFIGURED" and os.getenv("MPESA_SANDBOX_AUTOPAY", "").lower() in ("1", "true", "yes"):
        _sandbox_complete(r["id"])        # test environments only: behave as if the customer entered the PIN
        r["status"] = "SENT"
        r.pop("message", None)
        r["sandbox"] = True
    return r


def _sandbox_complete(rid: int):
    from ..cis.revenue import mpesa_stk_callback
    q = db.fetch_one("SELECT * FROM cis_payment_requests WHERE id=%s", (rid,))
    ck = f"ws_CO_SANDBOX_{rid}"
    code = "TS" + secrets.token_hex(4).upper()
    db.execute("UPDATE cis_payment_requests SET status='SENT', checkout_id=%s WHERE id=%s", (ck, rid))
    mpesa_stk_callback({"Body": {"stkCallback": {"CheckoutRequestID": ck, "ResultCode": 0, "ResultDesc": "sandbox",
                        "CallbackMetadata": {"Item": [{"Name": "Amount", "Value": float(q["amount"])}, {"Name": "MpesaReceiptNumber", "Value": code},
                                                      {"Name": "PhoneNumber", "Value": q["phone"]}]}}}})


@router.get("/payments/{rid}")
def payment_status(rid: int, u=Depends(me)):
    q = db.fetch_one("SELECT * FROM cis_payment_requests WHERE id=%s", (rid,))
    if not q:
        raise HTTPException(404, "Payment not found")
    _mine(u, q["acc_no"])
    out = {"id": rid, "status": q["status"], "amount": float(q["amount"]), "acc_no": q["acc_no"], "detail": q["result"] if q["status"] == "FAILED" else None}
    if q["status"] == "PAID":
        p = db.fetch_one("""SELECT receipt_no, verify_code, amount, paid_at FROM cis_payments WHERE reference=%s AND acc_no=%s AND status='POSTED'
                            ORDER BY id DESC LIMIT 1""", (q["result"], q["acc_no"]))
        out.update({"mpesa_code": q["result"], "receipt": plain(p) if p else None,
                    "balance": float((balances([q["acc_no"]]).get(q["acc_no"]) or {}).get("balance") or 0)})
    elif q["status"] == "SENT" and q["created_at"] < datetime.now(q["created_at"].tzinfo) - timedelta(minutes=3):
        out["status"] = "TIMEOUT"
    return out


# ------------------------------------------------------------------ preferences
@router.get("/accounts/{acc_no}/preferences")
def get_prefs(acc_no: str, u=Depends(me)):
    _mine(u, acc_no)
    return _prefs(u["id"], acc_no)


@router.put("/accounts/{acc_no}/preferences")
def put_prefs(req: Request, acc_no: str, body: dict = Body(...), u=Depends(me)):
    _mine(u, acc_no, write=True)
    p = {**_prefs(u["id"], acc_no)}
    for k, v in body.items():
        if k in ("paperless", "reminders", "high_usage_alert"):
            p[k] = bool(v)
        elif k == "remind_days":
            p[k] = max(1, min(10, int(v)))
        elif k == "high_usage_pct":
            p[k] = max(20, min(300, int(v)))
    import json
    db.execute("""INSERT INTO portal_preferences (user_id, acc_no, prefs) VALUES (%s,%s,%s)
                  ON CONFLICT (user_id, acc_no) DO UPDATE SET prefs=EXCLUDED.prefs, updated_at=now()""", (u["id"], acc_no, json.dumps(p)))
    _log(req, u, "PORTAL_PREFS", f"{acc_no} {p}")
    return p


# ------------------------------------------------------------------ alerts sent by the system
def notify_bills(period: date) -> int:
    """After the month's bills are sent: an in-app message per linked customer, and a high-usage alert where it applies."""
    rows = db.fetch_all("""SELECT pa.user_id, i.acc_no, i.invoice_no, i.amount, i.m3, i.basis, coalesce(pp.prefs, '{}'::jsonb) prefs
                           FROM cis_invoices i JOIN portal_accounts pa ON pa.acc_no=i.acc_no AND pa.status='LINKED'
                           LEFT JOIN portal_preferences pp ON pp.user_id=pa.user_id AND pp.acc_no=i.acc_no
                           WHERE i.period=%s AND i.kind='PERIODIC' AND i.status='ISSUED'
                             AND NOT EXISTS (SELECT 1 FROM portal_notifications n WHERE n.user_id=pa.user_id AND n.acc_no=i.acc_no AND n.title LIKE %s)""",
                        (period, f"%{period:%B %Y}%"))
    n = 0
    due = int(_settings()["due_days"])
    for r in rows:
        prefs = {**DEFAULT_PREFS, **(r["prefs"] or {})}
        db.execute("INSERT INTO portal_notifications (user_id, acc_no, title, body, link) VALUES (%s,%s,%s,%s,%s)",
                   (r["user_id"], r["acc_no"], f"Your {period:%B %Y} bill: KES {float(r['amount']):,.0f}",
                    f"{float(r['m3'] or 0):,.0f} m³{' (estimated)' if r['basis'] not in ('ACTUAL', 'ASSESSED') else ''}. Please pay within {due} days.",
                    f"/portal/account/{r['acc_no']}?tab=bills"))
        n += 1
        if prefs["high_usage_alert"] and r["m3"]:
            avg = db.fetch_one("""SELECT avg(consumption) a FROM (SELECT consumption FROM cis_history WHERE acc_no=%s AND period < %s
                                  ORDER BY period DESC LIMIT 6) x""", (r["acc_no"], period))["a"]
            if avg and float(avg) > 0 and float(r["m3"]) > float(avg) * (1 + prefs["high_usage_pct"] / 100) and float(r["m3"]) - float(avg) >= 5:
                db.execute("INSERT INTO portal_notifications (user_id, acc_no, title, body, link) VALUES (%s,%s,%s,%s,%s)",
                           (r["user_id"], r["acc_no"], "Higher water use than usual",
                            f"{float(r['m3']):,.0f} m³ against your usual {float(avg):,.0f} m³. Check for leaks: close all taps and watch the meter.",
                            f"/portal/account/{r['acc_no']}?tab=usage"))
    return n


def send_reminders() -> int:
    """Once a day: customers who asked for reminders get one when their latest bill falls due within their chosen days and is unpaid."""
    due = int(_settings()["due_days"])
    rows = db.fetch_all("""SELECT pa.user_id, pa.acc_no, coalesce(pp.prefs, '{}'::jsonb) prefs, i.inv_date, i.period
                           FROM portal_accounts pa LEFT JOIN portal_preferences pp ON pp.user_id=pa.user_id AND pp.acc_no=pa.acc_no
                           JOIN LATERAL (SELECT inv_date, period FROM cis_invoices WHERE acc_no=pa.acc_no AND kind='PERIODIC' AND status='ISSUED'
                                         ORDER BY period DESC LIMIT 1) i ON TRUE
                           WHERE pa.status='LINKED'""")
    if not rows:
        return 0
    bal = balances(list({r["acc_no"] for r in rows}))
    n = 0
    for r in rows:
        prefs = {**DEFAULT_PREFS, **(r["prefs"] or {})}
        b = float((bal.get(r["acc_no"]) or {}).get("balance") or 0)
        if not prefs["reminders"] or b <= 0:
            continue
        d = r["inv_date"] + timedelta(days=due)
        left = (d - date.today()).days
        if left != int(prefs["remind_days"]):
            continue
        if db.fetch_one("SELECT 1 FROM portal_notifications WHERE user_id=%s AND acc_no=%s AND title LIKE 'Reminder%%' AND created_at::date = current_date",
                        (r["user_id"], r["acc_no"])):
            continue
        db.execute("INSERT INTO portal_notifications (user_id, acc_no, title, body, link) VALUES (%s,%s,%s,%s,%s)",
                   (r["user_id"], r["acc_no"], f"Reminder: KES {b:,.0f} due on {d:%d %b}",
                    f"Account {r['acc_no']}. Pay in the app or M-Pesa Paybill {config.COMPANY['paybill']}.", f"/portal/account/{r['acc_no']}?tab=overview&pay=1"))
        n += 1
    return n
