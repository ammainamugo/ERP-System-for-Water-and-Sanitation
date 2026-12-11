"""Account closures (v4.10): one case per closure, worked stage by stage in the Account closures queue.

  FINAL_READING   final meter reading -> final bill (water used since the last billed reading)
  METER_REMOVAL   meter removed and returned to the store (serial checked; GOOD back to stock, FAULTY set aside)
  DEPOSIT         deposit set against the final balance; what is left is refunded in cash (a refund in the Refunds
                  queue: approval and release by other people) or moved to another account as a payment, which the
                  customer approves with a one-time code sent to the account's registered phone
  AWAITING_CODE   waiting for the customer's code (transfer only)
  APPROVAL        a different person checks the case and closes the account
  CLOSED / CANCELLED

Every case carries the Customer care ticket with the customer's request (an "ADM-CLOSE" ticket is opened when none is
given); each stage is noted on that ticket. Every change to the account is recorded in the account's change history.
"""
import json
from datetime import datetime

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, next_ref, not_same, plain

STAGES = [("FINAL_READING", "Final reading & bill"), ("METER_REMOVAL", "Meter removal & store"), ("DEPOSIT", "Deposit refund / transfer"),
          ("AWAITING_CODE", "Waiting for the customer's code"), ("APPROVAL", "Approval to close"), ("CLOSED", "Closed"), ("CANCELLED", "Cancelled")]
OPEN = ("FINAL_READING", "METER_REMOVAL", "DEPOSIT", "AWAITING_CODE", "APPROVAL")


def _case(cid: int, lock_open: bool = True) -> dict:
    t = db.fetch_one("SELECT * FROM cis_terminations WHERE id=%s", (cid,))
    if not t or not t.get("stage"):
        raise HTTPException(404, "Closure case not found")
    if lock_open and t["stage"] not in OPEN:
        raise HTTPException(400, f"This closure is {t['stage'].lower().replace('_', ' ')}")
    return t


def _need(t: dict, stage: str):
    if t["stage"] != stage:
        raise HTTPException(400, f"This step is not next: the case is at “{dict(STAGES)[t['stage']]}”")


def _log(c, t: dict, stage: str, note: str, by: str, data: dict | None = None):
    """Stage history on the case and an internal note on the Customer care ticket."""
    c.execute("UPDATE cis_terminations SET stage=%s, stage_at=now(), stage_log = coalesce(stage_log,'[]'::jsonb) || %s::jsonb WHERE id=%s",
              (stage, json.dumps([{"stage": stage, "at": datetime.now().isoformat(timespec="seconds"), "by": by, "note": note, **(data or {})}], default=str), t["id"]))
    if t.get("crm_ticket"):
        row = c.execute("SELECT id FROM crm.ticket WHERE ref=%s", (t["crm_ticket"],)).fetchone()
        if row:
            c.execute("INSERT INTO crm.comment (ticket_id, author_type, author, body, visibility) VALUES (%s,'SYSTEM',%s,%s,'INTERNAL')",
                      (row[0], by, f"Closure {t['term_no']}: {note}"))
    audit("termination", t["term_no"], stage, {"note": note, **(data or {})}, by, c)


def _ticket_for(acc: dict, ticket: str | None, by: str) -> str:
    if ticket:
        t = db.fetch_one("SELECT ref, acc_no, status FROM crm.ticket WHERE ref=%s", (ticket.strip().upper(),))
        if not t:
            raise HTTPException(400, f"Customer care ticket {ticket} not found")
        if t["acc_no"] and t["acc_no"] != acc["acc_no"]:
            raise HTTPException(400, f"Ticket {t['ref']} is for account {t['acc_no']}, not {acc['acc_no']}")
        return t["ref"]
    from ..crm import tickets as T
    r = T.create({"subcategory": "ADM-CLOSE", "acc_no": acc["acc_no"], "short_message": f"Customer asks to close account {acc['acc_no']}",
                  "force": True}, by, "WALK_IN", strict=False)
    return r.get("ref") or r["ticket"]["ref"]


def start(acc_no: str, by, reason: str | None = None, crm_ticket: str | None = None, request_ref: str | None = None) -> dict:
    by = need_user(by)
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not acc:
        raise HTTPException(404, "Account not found")
    if refdata.status(acc["status"]).get("grp") == "CLOSED":
        raise HTTPException(400, "The account is already closed")
    if db.fetch_one("SELECT term_no FROM cis_terminations WHERE acc_no=%s AND (status IN ('REQUESTED','APPROVED') OR stage = ANY(%s))", (acc_no, list(OPEN))):
        raise HTTPException(400, "A closure is already in progress for this account")
    ticket = _ticket_for(acc, crm_ticket, by)
    first = "FINAL_READING" if acc.get("meter_no") or acc.get("last_reading") is not None else "DEPOSIT"
    with db.connect() as c:
        no = next_ref(c, "TRM")
        tid = c.execute("""INSERT INTO cis_terminations (term_no, acc_no, reason, requested_by, crm_ticket, request_ref, stage, stage_at, stage_log)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,now(),'[]'::jsonb) RETURNING id""",
                        (no, acc_no, reason or (f"customer request {request_ref}" if request_ref else "customer request"), by, ticket, request_ref, first)).fetchone()[0]
        _log(c, {"id": tid, "term_no": no, "crm_ticket": ticket}, first, "closure opened" + ("" if first == "FINAL_READING" else " (unmetered: no final reading)"), by,
             {"request": request_ref})
    return case(tid)


def final_bill(cid: int, final_reading, by) -> dict:
    by = need_user(by)
    t = _case(cid)
    _need(t, "FINAL_READING")
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],))
    if final_reading in (None, ""):
        raise HTTPException(400, "Enter the final meter reading (read on site)")
    final = float(final_reading)
    inv, m3 = None, 0.0
    if acc["last_reading"] is not None:
        m3 = final - float(acc["last_reading"])
        if m3 < 0:
            raise HTTPException(400, f"The final reading is below the last reading ({acc['last_reading']})")
        if m3 > 0:
            from .billing import bill_final
            inv = bill_final(acc["acc_no"], m3, final, by)
    nxt = "METER_REMOVAL" if acc.get("meter_no") else "DEPOSIT"
    with db.connect() as c:
        c.execute("UPDATE cis_terminations SET final_reading=%s, final_invoice_no=%s WHERE id=%s", (final, inv, cid))
        _log(c, t, nxt, f"final reading {final:,.0f}" + (f", final bill {inv} for {m3:,.0f} m³" if inv else ", nothing more to bill"), by,
             {"final_reading": final, "m3": m3, "invoice": inv})
    return case(cid)


def meter_removed(cid: int, body: dict, by) -> dict:
    """The meter comes off and goes back to the store: GOOD returns to stock, FAULTY is set aside for repair or scrapping."""
    by = need_user(by)
    t = _case(cid)
    _need(t, "METER_REMOVAL")
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],))
    serial = (body.get("meter_no") or "").strip().upper()
    if not serial:
        raise HTTPException(400, "Enter the serial of the meter removed")
    if acc.get("meter_no") and serial != str(acc["meter_no"]).strip().upper():
        raise HTTPException(400, f"The account's meter is {acc['meter_no']}, not {serial}: check the serial on the meter")
    cond = (body.get("condition") or "GOOD").upper()
    if cond not in ("GOOD", "FAULTY"):
        raise HTTPException(400, "Say whether the meter is good (back to stock) or faulty")
    rdg = body.get("removal_reading")
    if rdg not in (None, "") and t["final_reading"] is not None and float(rdg) < float(t["final_reading"]):
        raise HTTPException(400, f"The reading at removal is below the final reading ({float(t['final_reading']):,.0f})")
    extra = None
    if rdg not in (None, "") and t["final_reading"] is not None and float(rdg) > float(t["final_reading"]):
        from .billing import bill_final         # used between the final reading and the removal: billed too
        extra = bill_final(acc["acc_no"], float(rdg) - float(t["final_reading"]), float(rdg), by)
    with db.connect() as c:
        st = "IN_STORE" if cond == "GOOD" else "FAULTY"
        n = c.execute("UPDATE cis_meter_stock SET status=%s, acc_no=NULL, job_id=NULL, note=%s, updated_at=now() WHERE upper(serial)=%s",
                      (st, f"returned from closed account {acc['acc_no']} ({t['term_no']})", serial)).rowcount
        if not n:
            c.execute("""INSERT INTO cis_meter_stock (serial, size, status, received_on, received_by, note)
                         VALUES (%s,%s,%s,current_date,%s,%s)""", (serial, acc.get("meter_size"), st, by, f"returned from closed account {acc['acc_no']} ({t['term_no']})"))
        c.execute("INSERT INTO cis_store_moves (code, qty, kind, ref, by_user) VALUES ('METER',1,%s,%s,%s)", (f"RETURN_{cond}", f"{t['term_no']} {serial}", by))
        c.execute("UPDATE cis_accounts SET meter_no=NULL, water_disconnected=TRUE, updated_by=%s, updated_at=now() WHERE acc_no=%s", (by, acc["acc_no"]))
        c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'meter_no',%s,NULL,%s,%s)",
                  (acc["acc_no"], acc.get("meter_no"), f"meter removed on closure {t['term_no']}", by))
        c.execute("UPDATE cis_terminations SET meter_removed_no=%s, meter_condition=%s, meter_removed_by=%s, meter_removed_at=now(), removal_reading=%s WHERE id=%s",
                  (serial, cond, body.get("technician") or by, rdg if rdg not in (None, "") else None, cid))
        _log(c, t, "DEPOSIT", f"meter {serial} removed by {body.get('technician') or by} and returned to the store ({'back to stock' if cond == 'GOOD' else 'faulty, set aside'})"
             + (f"; extra use billed on {extra}" if extra else ""), by, {"meter": serial, "condition": cond})
    return case(cid)


def _money(acc_no: str) -> dict:
    from .accounts import balance
    from .customers import deposit_held
    bal = float(balance(acc_no)["balance"])
    dep = float(deposit_held(acc_no))
    applied = round(min(dep, max(bal, 0.0)), 2)
    return {"balance": round(bal, 2), "deposit": round(dep, 2), "applied": applied, "refund": round(max(dep - bal, 0.0), 2),
            "still_owed": round(max(bal - dep, 0.0), 2)}


def _apply_deposit(c, t: dict, dep: float, by: str):
    if dep > 0:
        c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, amount, method, reference, note, received_by)
                     VALUES (%s,%s,%s,'DEPOSIT',%s,%s,%s)""", (next_ref(c, "RC"), t["acc_no"], dep, t["term_no"], f"deposit applied on closing ({t['term_no']})", by))


def settle(cid: int, body: dict, by, ip: str | None = None) -> dict:
    """Deposit against the final balance; the rest refunded in cash or moved to another account (code to the customer)."""
    by = need_user(by)
    t = _case(cid)
    _need(t, "DEPOSIT")
    m = _money(t["acc_no"])
    mode = (body.get("mode") or ("NONE" if m["refund"] <= 0 else "")).upper()
    with db.connect() as c:
        c.execute("UPDATE cis_terminations SET deposit_held=%s, balance_at_close=%s, refund_due=%s WHERE id=%s", (m["deposit"], m["balance"], m["refund"], cid))
    if m["refund"] <= 0:
        with db.connect() as c:
            _apply_deposit(c, t, m["deposit"], by)
            c.execute("UPDATE cis_terminations SET refund_mode='NONE' WHERE id=%s", (cid,))
            _log(c, t, "APPROVAL", f"deposit KES {m['deposit']:,.2f} set against the balance" + (f"; KES {m['still_owed']:,.2f} still owed" if m["still_owed"] else "; nothing to refund"), by, m)
        return case(cid)
    if mode == "CASH":
        acc = db.fetch_one("SELECT name, mobile FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],))
        pay_to = (body.get("pay_to") or acc["mobile"] or "").strip()
        if not pay_to:
            raise HTTPException(400, "Enter the M-Pesa number or bank account the refund is paid to")
        with db.connect() as c:
            _apply_deposit(c, t, m["deposit"], by)
            rno = next_ref(c, "RF")
            rid = c.execute("""INSERT INTO cis_refunds (refund_no, acc_no, termination_id, reason, amount, payee, method, pay_to, requested_by, reason_code)
                               VALUES (%s,%s,%s,'DEPOSIT',%s,%s,%s,%s,%s,'RF-01') RETURNING id""",
                            (rno, t["acc_no"], cid, m["refund"], body.get("payee") or acc["name"], (body.get("method") or "MPESA").upper(), pay_to, by)).fetchone()[0]
            c.execute("UPDATE cis_terminations SET refund_id=%s, refund_mode='CASH' WHERE id=%s", (rid, cid))
            _log(c, t, "APPROVAL", f"deposit KES {m['deposit']:,.2f} applied; refund {rno} of KES {m['refund']:,.2f} raised to {pay_to} (approved and paid under Refunds)", by,
                 {"refund": rno, **m})
        return case(cid)
    if mode == "TRANSFER":
        to = (body.get("to_acc") or "").strip()
        if not to or to == t["acc_no"]:
            raise HTTPException(400, "Enter the other account the refund moves to")
        dest = db.fetch_one("SELECT acc_no, name, status FROM cis_accounts WHERE acc_no=%s", (to,))
        if not dest:
            raise HTTPException(404, f"Account {to} not found")
        if refdata.status(dest["status"]).get("grp") == "CLOSED":
            raise HTTPException(400, f"Account {to} is closed")
        acc = db.fetch_one("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],))
        if not acc["mobile"]:
            raise HTTPException(400, "The account has no registered phone for the customer's code: refund in cash, or update the phone first")
        from ..portal import security as SEC
        phone = "254" + "".join(ch for ch in acc["mobile"] if ch.isdigit())[-9:]
        o = SEC.issue(phone, "CLOSURE_TRANSFER", ip, None, t["acc_no"])
        with db.connect() as c:
            c.execute("UPDATE cis_terminations SET refund_mode='TRANSFER', transfer_acc=%s, otp_vid=%s WHERE id=%s", (to, o["verification_id"], cid))
            _log(c, t, "AWAITING_CODE", f"customer asked to move KES {m['refund']:,.2f} to account {to} ({dest['name']}); code sent to {o['sent_to']}", by, {"to": to})
        return {**case(cid), "code": {k: v for k, v in o.items() if k != "verification_id"}}
    raise HTTPException(400, "Choose how the deposit balance is refunded: cash, or a transfer to another account")


def resend_code(cid: int, by, ip: str | None = None) -> dict:
    by = need_user(by)
    t = _case(cid)
    _need(t, "AWAITING_CODE")
    acc = db.fetch_one("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],))
    from ..portal import security as SEC
    o = SEC.issue("254" + "".join(ch for ch in acc["mobile"] if ch.isdigit())[-9:], "CLOSURE_TRANSFER", ip, None, t["acc_no"])
    db.execute("UPDATE cis_terminations SET otp_vid=%s WHERE id=%s", (o["verification_id"], cid))
    return {k: v for k, v in o.items() if k != "verification_id"}


def verify_transfer(cid: int, code: str, by) -> dict:
    by = need_user(by)
    t = _case(cid)
    _need(t, "AWAITING_CODE")
    from ..portal import security as SEC
    SEC.verify(t["otp_vid"], code, "CLOSURE_TRANSFER")           # raises on a wrong, old or expired code
    m = _money(t["acc_no"])
    with db.connect() as c:
        _apply_deposit(c, t, m["deposit"], by)
        out_no, in_no = next_ref(c, "RC"), next_ref(c, "RC")
        c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, amount, method, reference, note, received_by, channel, resolution)
                     VALUES (%s,%s,%s,'TRANSFER',%s,%s,%s,'TRANSFER','CASE')""",
                  (out_no, t["acc_no"], -m["refund"], f"{t['term_no']}/OUT", f"deposit refund moved to account {t['transfer_acc']} ({t['term_no']}, customer code verified)", by))
        c.execute("""INSERT INTO cis_payments (receipt_no, acc_no, amount, method, reference, note, received_by, channel, resolution)
                     VALUES (%s,%s,%s,'TRANSFER',%s,%s,%s,'TRANSFER','CASE')""",
                  (in_no, t["transfer_acc"], m["refund"], t["term_no"], f"deposit refund from closed account {t['acc_no']} ({t['term_no']})", by))
        c.execute("UPDATE cis_terminations SET transfer_receipt=%s, otp_verified_at=now() WHERE id=%s", (in_no, cid))
        _log(c, t, "APPROVAL", f"customer's code verified; KES {m['refund']:,.2f} paid into account {t['transfer_acc']} (receipt {in_no})", by,
             {"receipt": in_no, **m})
    return case(cid)


def approve(cid: int, body: dict, by) -> dict:
    by = need_user(by)
    t = _case(cid)
    _need(t, "APPROVAL")
    not_same(t["requested_by"], by, "opened this closure")
    m = _money(t["acc_no"])
    if m["balance"] > 0.5 and not body.get("accept_debt"):
        raise HTTPException(400, f"KES {m['balance']:,.2f} is still owed: tick that the debt stays on the closed account (for collection)")
    closed = refdata.status_for("CLOSED", "TERMINATED")
    with db.connect() as c:
        old = c.execute("SELECT status, mobile FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],)).fetchone()
        c.execute("UPDATE cis_accounts SET status=%s, closed_on=current_date, water_disconnected=TRUE, updated_by=%s, updated_at=now() WHERE acc_no=%s",
                  (closed, by, t["acc_no"]))
        c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'status',%s,%s,%s,%s)",
                  (t["acc_no"], old[0], closed, f"closure {t['term_no']}", by))
        c.execute("UPDATE cis_terminations SET status='CLOSED', approved_by=%s, approved_at=now(), decision_note=%s, closed_at=now() WHERE id=%s",
                  (by, body.get("note"), cid))
        _log(c, t, "CLOSED", "account closed" + (f"; KES {m['balance']:,.2f} left for collection" if m["balance"] > 0.5 else ""), by, m)
        if old[1]:
            from .messaging import queue_sms
            how = (f" Your deposit balance was moved to account {t['transfer_acc']}." if t.get("refund_mode") == "TRANSFER"
                   else " Your deposit refund is being paid." if t.get("refund_mode") == "CASH" else "")
            queue_sms(c, old[1], f"Account {t['acc_no']} is now closed ({t['term_no']}).{how} Your final statement is on the customer portal for 90 days. Thank you.",
                      t["acc_no"], "closure", by)
    from ..dms import core as dms          # v4.20: retention of the account's documents runs from the closure
    dms.close_record("ACCOUNT", t["acc_no"])
    if t.get("crm_ticket"):
        try:
            from ..crm import tickets as T
            T.resolve(t["crm_ticket"], {"resolution_code": "DONE", "resolution_public": f"Account {t['acc_no']} closed ({t['term_no']})."}, by)
        except Exception:       # noqa: BLE001 - the ticket may already be resolved or need other steps
            pass
    return case(cid)


def cancel(cid: int, reason: str, by) -> dict:
    by = need_user(by)
    t = _case(cid)
    if t["stage"] not in ("FINAL_READING", "METER_REMOVAL", "DEPOSIT", "AWAITING_CODE"):
        raise HTTPException(400, "Money has already moved on this closure: it can only be approved")
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason")
    with db.connect() as c:
        c.execute("UPDATE cis_terminations SET status='REJECTED', decision_note=%s, approved_by=%s, approved_at=now() WHERE id=%s", (reason, by, cid))
        _log(c, t, "CANCELLED", f"cancelled: {reason}", by)
    return case(cid)


def case(cid: int) -> dict:
    t = db.fetch_one("""SELECT t.*, a.name, a.mobile, a.zone, a.route, a.status acc_status, a.meter_no, a.last_reading, a.meter_size,
                               r.refund_no, r.status refund_status, ct.status ticket_status, rq.details request_details
                          FROM cis_terminations t LEFT JOIN cis_accounts a USING (acc_no) LEFT JOIN cis_refunds r ON r.id=t.refund_id
                          LEFT JOIN crm.ticket ct ON ct.ref=t.crm_ticket LEFT JOIN cis_requests rq ON rq.ref=t.request_ref WHERE t.id=%s""", (cid,))
    if not t:
        raise HTTPException(404, "Closure case not found")
    out = plain(t)
    out["stage_label"] = dict(STAGES).get(t["stage"] or "", t["status"])
    out["money"] = _money(t["acc_no"]) if t["stage"] in OPEN else None
    return out


def queue(stage: str = "", q: str = "") -> dict:
    w, a = ["t.stage IS NOT NULL"], []
    if stage == "OPEN" or not stage:
        w.append("t.stage = ANY(%s)"); a.append(list(OPEN))
    elif stage != "ALL":
        w.append("t.stage=%s"); a.append(stage)
    if q:
        w.append("(t.term_no ILIKE %s OR t.acc_no ILIKE %s OR a.name ILIKE %s OR t.crm_ticket ILIKE %s)"); a += [f"%{q}%"] * 4
    rows = db.fetch_all(f"""SELECT t.id, t.term_no, t.acc_no, a.name, a.zone, t.stage, t.stage_at, t.requested_by, t.requested_at, t.crm_ticket, t.request_ref,
                                   t.final_reading, t.final_invoice_no, t.meter_removed_no, t.deposit_held, t.balance_at_close, t.refund_due, t.refund_mode,
                                   t.transfer_acc, t.closed_at, extract(day from now() - t.requested_at)::int age_days
                              FROM cis_terminations t LEFT JOIN cis_accounts a USING (acc_no) WHERE {' AND '.join(w)} ORDER BY t.id DESC LIMIT 300""", a)
    counts = {r["stage"]: r["n"] for r in db.fetch_all("SELECT stage, count(*) n FROM cis_terminations WHERE stage IS NOT NULL GROUP BY 1")}
    return {"rows": [{**plain(r), "stage_label": dict(STAGES).get(r["stage"], r["stage"])} for r in rows], "counts": counts, "stages": STAGES}
