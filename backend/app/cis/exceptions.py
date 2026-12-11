"""Payment exceptions: money received that could not be receipted automatically, kept for manual reconciliation.

How they arise
  * M-Pesa paybill payment with an account number that does not exist (typing error)      UNKNOWN_ACCOUNT
  * payment to a closed (terminated / cancelled) account                                  CLOSED_ACCOUNT
  * an automatic receipt that failed (e.g. a new-connection reference already cancelled)  RECEIPT_FAILED
  * bank deposits, cheques or EFTs that arrived without a usable reference (entered here)  UNIDENTIFIED

How they are cleared (every step recorded in the audit trail)
  allocate -> approve   one person proposes the account / application, another approves; the receipt is then issued
                        with the original transaction reference (so the same money can never be receipted twice)
  refund                a refund request is raised in Payments -> Refunds (it is approved and paid there)
  close                 with a reason (e.g. reversed by the bank, test transaction) - needs the approve right

Receipt transfers (adjustments): a receipt posted to the wrong account is moved to the right one: the original is
reversed and a new receipt with the same reference is issued to the correct account, in one step, by someone other
than the person who took the payment.
"""
from datetime import datetime

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, next_ref, not_same, plain

REASONS = {"UNKNOWN_ACCOUNT": "Account number not found", "CLOSED_ACCOUNT": "Paid to a closed account",
           "RECEIPT_FAILED": "Automatic receipt failed", "AMOUNT_MISMATCH": "M-Pesa prompt paid a different amount",
           "UNIDENTIFIED": "Unidentified deposit", "OTHER": "Other"}
SOURCES = {"MPESA_PAYBILL": "M-Pesa paybill", "MPESA_PROMPT": "M-Pesa prompt", "BANK": "Bank deposit / EFT", "CHEQUE": "Cheque", "OTHER": "Other"}
METHOD_OF = {"MPESA_PAYBILL": "MPESA", "MPESA_PROMPT": "MPESA", "BANK": "BANK", "CHEQUE": "CHEQUE", "OTHER": "EFT"}


def record(source: str, reason: str, amount, trans_ref=None, payer=None, phone=None, bill_ref=None, paid_at=None, detail=None,
           raw=None, by="system", conn=None):
    """Keep a payment that needs manual reconciliation. The same transaction is only kept once."""
    import json
    method = METHOD_OF.get(source, "EFT")
    ref = (str(trans_ref).strip().upper() or None) if trans_ref else None

    def go(c):
        if ref and c.execute("SELECT 1 FROM cis_payment_exceptions WHERE method=%s AND trans_ref=%s", (method, ref)).fetchone():
            return None
        no = next_ref(c, "PX")
        c.execute("""INSERT INTO cis_payment_exceptions (exc_no, source, method, trans_ref, amount, paid_at, payer, phone, bill_ref, reason, detail, raw, created_by)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, source, method, ref, float(amount or 0), paid_at or datetime.now(), payer, phone, bill_ref, reason, detail,
                   json.dumps(raw, default=str) if raw is not None else None, by))
        audit("payment_exception", no, "RECORD", {"reason": reason, "amount": amount, "ref": ref, "bill_ref": bill_ref}, by, c)
        return no
    if conn is not None:
        return go(conn)
    with db.connect() as c:
        return go(c)


def add_manual(body: dict, by):
    by = need_user(by)
    src = (body.get("source") or "BANK").upper()
    if src not in SOURCES:
        raise HTTPException(400, "Choose where the money came from")
    amt = float(body.get("amount") or 0)
    if amt <= 0:
        raise HTTPException(400, "Enter the amount")
    if not (body.get("trans_ref") or "").strip():
        raise HTTPException(400, "Enter the bank / cheque / transaction reference")
    ref = body["trans_ref"].strip().upper()
    if db.fetch_one("SELECT receipt_no FROM cis_payments WHERE method=%s AND reference=%s AND status='POSTED'", (METHOD_OF[src], ref)):
        raise HTTPException(400, f"{ref} has already been receipted")
    no = record(src, (body.get("reason") or "UNIDENTIFIED").upper(), amt, ref, body.get("payer"), body.get("phone"), body.get("bill_ref"),
                body.get("paid_at") or None, body.get("detail"), None, by)
    if not no:
        raise HTTPException(400, f"{ref} is already in the exceptions list")
    return {"exc_no": no}


def listing(status: str = "OPEN", q: str = ""):
    w, a = ["TRUE"], []
    if status == "OPEN":
        w.append("e.status IN ('OPEN','PROPOSED')")
    elif status:
        w.append("e.status=%s"); a.append(status)
    if q:
        w.append("(e.trans_ref ILIKE %s OR e.payer ILIKE %s OR e.phone ILIKE %s OR e.bill_ref ILIKE %s OR e.exc_no ILIKE %s)"); a += [f"%{q}%"] * 5
    rows = db.fetch_all(f"""SELECT e.id, e.exc_no, e.source, e.method, e.trans_ref, e.amount, e.paid_at, e.payer, e.phone, e.bill_ref, e.reason, e.detail,
                                   e.status, e.proposed_acc, e.proposed_app_id, ap.app_no proposed_app_no, e.proposed_by, e.proposed_at, e.proposal_note,
                                   e.resolved_by, e.resolved_at, e.receipt_no, e.refund_no, e.close_note, e.created_by, e.created_at,
                                   pc.name proposed_name
                            FROM cis_payment_exceptions e LEFT JOIN cis_accounts pc ON pc.acc_no=e.proposed_acc
                            LEFT JOIN cis_applications ap ON ap.id=e.proposed_app_id
                            WHERE {' AND '.join(w)} ORDER BY e.id DESC LIMIT 500""", a)
    summary = db.fetch_all("""SELECT status, count(*) n, coalesce(sum(amount),0) amount FROM cis_payment_exceptions GROUP BY 1""")
    return {"rows": plain(rows), "summary": plain(summary), "reasons": REASONS, "sources": SOURCES}


def _get(eid: int):
    e = db.fetch_one("SELECT * FROM cis_payment_exceptions WHERE id=%s", (eid,))
    if not e:
        raise HTTPException(404, "Payment exception not found")
    return e


def suggest(eid: int):
    """Likely accounts: similar account numbers, the payer's phone, the payer's name."""
    e = _get(eid)
    out, seen = [], set()

    def add(rows, why):
        for r in rows:
            if r["acc_no"] not in seen:
                seen.add(r["acc_no"]); out.append({**plain(r), "why": why})
    ref = (e["bill_ref"] or "").strip()
    if ref:
        add(db.fetch_all("""SELECT acc_no, name, status, zone, route, mobile FROM cis_accounts
                            WHERE acc_no ILIKE %s OR levenshtein_less_equal(acc_no, %s, 2) <= 2 LIMIT 8""", (f"%{ref[-6:]}%", ref))
            if _has_fuzzy() else db.fetch_all("SELECT acc_no, name, status, zone, route, mobile FROM cis_accounts WHERE acc_no ILIKE %s LIMIT 8", (f"%{ref[-6:]}%",)),
            "similar account number")
    ph = "".join(ch for ch in (e["phone"] or "") if ch.isdigit())[-9:]
    if len(ph) == 9:
        add(db.fetch_all("SELECT acc_no, name, status, zone, route, mobile FROM cis_accounts WHERE regexp_replace(coalesce(mobile,''), '\\D', '', 'g') LIKE %s LIMIT 8",
                         (f"%{ph}",)), "payer's phone is on this account")
        add(db.fetch_all("""SELECT DISTINCT p.acc_no, c.name, c.status, c.zone, c.route, c.mobile FROM cis_payments p JOIN cis_accounts c USING (acc_no)
                            WHERE regexp_replace(coalesce(p.phone,''), '\\D', '', 'g') LIKE %s LIMIT 8""", (f"%{ph}",)), "payer paid this account before")
    if e["payer"] and len(e["payer"].strip()) >= 4:
        parts = [x for x in e["payer"].split() if len(x) >= 3][:2]
        if parts:
            add(db.fetch_all(f"""SELECT acc_no, name, status, zone, route, mobile FROM cis_accounts
                                 WHERE {' AND '.join(['name ILIKE %s'] * len(parts))} LIMIT 8""", [f"%{p}%" for p in parts]), "name matches the payer")
    return out[:15]


_fuzzy = {}


def _has_fuzzy():
    if "ok" not in _fuzzy:
        _fuzzy["ok"] = bool(db.fetch_one("SELECT 1 FROM pg_extension WHERE extname='fuzzystrmatch'"))
    return _fuzzy["ok"]


def allocate(eid: int, body: dict, by):
    """Propose the account (or new-connection reference) the money belongs to. A second person approves."""
    by = need_user(by)
    e = _get(eid)
    if e["status"] not in ("OPEN", "PROPOSED"):
        raise HTTPException(400, "This exception has already been dealt with")
    target = str(body.get("target") or "").strip().upper()
    if not target:
        raise HTTPException(400, "Enter the account number or new-connection reference")
    if not (body.get("note") or "").strip():
        raise HTTPException(400, "Say how you confirmed it (e.g. called the payer, bank slip)")
    acc, app_id = None, None
    if target.startswith("NC"):
        ap = db.fetch_one("SELECT id, status FROM cis_applications WHERE app_no=%s", (target,))
        if not ap:
            raise HTTPException(404, f"Application {target} not found")
        if ap["status"] in ("REJECTED", "CANCELLED"):
            raise HTTPException(400, f"{target} is {ap['status'].lower()}: refund the payer instead")
        app_id = ap["id"]
    else:
        a = db.fetch_one("SELECT acc_no, status FROM cis_accounts WHERE acc_no=%s", (target,))
        if not a:
            raise HTTPException(404, f"Account {target} not found")
        if refdata.status(a["status"]).get("grp") == "CLOSED" and not body.get("allow_closed"):
            raise HTTPException(400, f"Account {target} is closed: refund the payer, or tick 'allocate to a closed account'")
        acc = a["acc_no"]
    db.execute("""UPDATE cis_payment_exceptions SET status='PROPOSED', proposed_acc=%s, proposed_app_id=%s, proposed_by=%s, proposed_at=now(), proposal_note=%s
                  WHERE id=%s""", (acc, app_id, by, body["note"], eid))
    audit("payment_exception", e["exc_no"], "ALLOCATE", {"target": target, "note": body["note"]}, by)
    return {"status": "PROPOSED"}


def decide(eid: int, approve: bool, note: str | None, by):
    from .customers import receipt
    by = need_user(by)
    e = _get(eid)
    if e["status"] != "PROPOSED":
        raise HTTPException(400, "Nothing is waiting for approval on this exception")
    not_same(e["proposed_by"], by, "proposed this allocation")
    if not approve:
        db.execute("UPDATE cis_payment_exceptions SET status='OPEN', proposed_acc=NULL, proposed_app_id=NULL WHERE id=%s", (eid,))
        audit("payment_exception", e["exc_no"], "ALLOCATION_REJECTED", {"note": note}, by)
        return {"status": "OPEN"}
    r = receipt({"acc_no": e["proposed_acc"], "application_id": e["proposed_app_id"], "amount": e["amount"], "method": e["method"],
                 "reference": e["trans_ref"] or e["exc_no"], "payer": e["payer"], "phone": e["phone"], "paid_at": e["paid_at"],
                 "note": f"allocated from payment exception {e['exc_no']}"}, by)
    db.execute("""UPDATE cis_payment_exceptions SET status='RESOLVED', resolved_by=%s, resolved_at=now(), receipt_no=%s WHERE id=%s""",
               (by, r["receipt_no"], eid))
    db.execute("UPDATE cis_payments SET exception_id=%s WHERE receipt_no=%s", (eid, r["receipt_no"]))
    audit("payment_exception", e["exc_no"], "RESOLVED", {"receipt_no": r["receipt_no"], "note": note}, by)
    return {"status": "RESOLVED", **r}


def refund(eid: int, body: dict, by):
    by = need_user(by)
    e = _get(eid)
    if e["status"] not in ("OPEN", "PROPOSED"):
        raise HTTPException(400, "This exception has already been dealt with")
    with db.connect() as c:
        no = next_ref(c, "RF")
        c.execute("""INSERT INTO cis_refunds (refund_no, acc_no, reason, amount, payee, method, pay_to, requested_by)
                     VALUES (%s,NULL,'UNALLOCATED_PAYMENT',%s,%s,%s,%s,%s)""",
                  (no, e["amount"], body.get("payee") or e["payer"], body.get("method") or e["method"], body.get("pay_to") or e["phone"], by))
        c.execute("UPDATE cis_payment_exceptions SET status='REFUND', refund_no=%s, resolved_by=%s, resolved_at=now(), close_note=%s WHERE id=%s",
                  (no, by, body.get("note"), eid))
        audit("payment_exception", e["exc_no"], "REFUND", {"refund_no": no, "note": body.get("note")}, by, c)
        audit("refund", no, "REQUEST", {"from_exception": e["exc_no"], "amount": float(e["amount"])}, by, c)
    return {"status": "REFUND", "refund_no": no}


def close(eid: int, note: str, by):
    by = need_user(by)
    e = _get(eid)
    if e["status"] not in ("OPEN", "PROPOSED"):
        raise HTTPException(400, "This exception has already been dealt with")
    if not (note or "").strip():
        raise HTTPException(400, "Give the reason for closing it without a receipt")
    db.execute("UPDATE cis_payment_exceptions SET status='CLOSED', resolved_by=%s, resolved_at=now(), close_note=%s WHERE id=%s", (by, note, eid))
    audit("payment_exception", e["exc_no"], "CLOSE", {"note": note}, by)
    return {"status": "CLOSED"}


# ------------------------------------------------------------------ receipt transfer (mis-posting)
def transfer_receipt(no: str, body: dict, by):
    """v4.3: "Transfer payment" is gone. Moving money is a re-allocation case: reason code, evidence, the payer's
    consent, a checker by amount, both customers told (integrity.open_case)."""
    from .integrity import open_case
    return open_case({"receipt_no": no, "to_acc": body.get("to_acc") or body.get("acc_no"), "reason_code": body.get("reason_code") or "RA-05",
                      "note": body.get("reason") or body.get("note"), "evidence_note": body.get("evidence_note") or body.get("reason")}, by)


def adjustments(days: int = 90):
    """Reversed and transferred receipts (payment adjustments)."""
    return plain(db.fetch_all("""SELECT p.receipt_no, p.acc_no, c.name, p.amount, p.method, p.reference, p.paid_at, p.received_by,
                                        p.reversed_by, p.reversed_at, p.reversal_reason, p.transferred_to,
                                        (SELECT n.receipt_no FROM cis_payments n WHERE n.acc_no=p.transferred_to AND n.reference IS NOT DISTINCT FROM p.reference
                                           AND n.status='POSTED' ORDER BY n.id DESC LIMIT 1) new_receipt
                                 FROM cis_payments p LEFT JOIN cis_accounts c USING (acc_no)
                                 WHERE p.status='REVERSED' AND p.reversed_at >= now() - make_interval(days => %s)
                                 ORDER BY p.reversed_at DESC LIMIT 500""", (days,)))
