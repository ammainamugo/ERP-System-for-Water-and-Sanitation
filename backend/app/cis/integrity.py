"""Revenue Integrity Suite (v4.3): the controls around customer money.

Principles (from the blueprint, made concrete here and in schema.sql):
  1. Money is immutable   - receipts are never edited or deleted (database triggers); each one is hash-chained and carries
                            a public verification code. Corrections are cases that post new, linked receipts.
  2. Validate at the door - one Payments Hub stores every channel payment raw (UPID) and resolves the reference in a
                            fixed order (account, application, old account number, meter, invoice, payer phone, suspense).
  3. Four eyes            - re-allocation, reversal, refund and deposit application are cases: a maker, a different
                            checker (never the receipter, never someone linked to either account), limits by amount.
  4. The customer is a control - the original payer confirms a re-allocation (one-time code or link); both account
                            holders are told of every move, reversal and refund.
  5. Detect what slips through - a rule-based Integrity Risk Engine scores each case and sweeps the ledger for the
                            classic schemes (lapping, false voids, ghost refunds, favouritism, rubber-stamping).
"""
import hashlib
import json
import os
import random
import re
import secrets
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, balances, need_user, next_ref, plain, setting
from .messaging import phone254, queue_sms, sms_configured

DEFAULTS = {
    "realloc_levels": [[50000, "SUPERVISOR"], [500000, "FINANCE"], [None, "FINANCE_AUDIT"]],
    "reversal_levels": [[50000, "SUPERVISOR"], [500000, "FINANCE"], [None, "MD"]],
    "refund_levels": [[50000, "SUPERVISOR"], [500000, "FINANCE"], [None, "MD"]],
    "refund_third_party_levels": [[500000, "FINANCE"], [None, "MD"]],
    "consent_min": 0,                   # payer consent needed for re-allocations of at least this amount (0 = every one)
    "consent_hours": 48,
    "cooling_hours": 72,                # no refund within this time of a re-allocation or reversal on the account
    "beneficiary_days": 7,              # a mobile number changed this recently cannot receive a refund
    "overpay_multiple": 3,              # overpayment above this many average bills: AML review before refund
    "dormant_months": 12, "peer_multiple": 2, "rubber_stamp_seconds": 30, "office_hours": [7, 19],
    "realloc_per_day": 5, "sample_pct": 5, "suspense_days": 30,
    "guarantee": {"outage_hours": 24, "outage_credit": 300, "sla_credit": 200, "monthly_budget": 1000000},
    "till": {"variance_tolerance": 50, "unbanked_hours": 24},
}
LEVEL_RIGHT = {"SUPERVISOR": ("payments", "approve"), "FINANCE": ("revenue_l2", "approve"), "FINANCE_AUDIT": ("revenue_l2", "approve"),
               "MD": ("revenue_l3", "approve")}
LEVEL_LABEL = {"SUPERVISOR": "Revenue supervisor", "FINANCE": "Finance manager", "FINANCE_AUDIT": "Finance manager (internal audit told)",
               "MD": "Managing director"}
REASONS = {
    "RA-01": ("REALLOCATION", "Customer quoted a wrong account number", "Payer's M-Pesa message / statement and the claimant's ID"),
    "RA-02": ("REALLOCATION", "Paid for a neighbour / tenant with consent", "Written consent of the payer"),
    "RA-03": ("REALLOCATION", "Old account number used after migration", "Alias record"),
    "RA-04": ("REALLOCATION", "Landlord / bulk payment split", "Payer's remittance schedule"),
    "RA-05": ("REALLOCATION", "Receipted to the wrong account at the counter", "Supervisor note and the original slip"),
    "RV-01": ("REVERSAL", "Dishonoured cheque", "Bank return advice"),
    "RV-02": ("REVERSAL", "Duplicate posting", "The duplicate receipt"),
    "RV-03": ("REVERSAL", "Channel reversal at the payer's request", "Channel reversal ID"),
    "RV-04": ("REVERSAL", "Keying error", "Supervisor note and the original document"),
    "RV-05": ("REVERSAL", "Fraud / disputed payment / court order", "Compliance officer's note"),
    "DA-01": ("DEPOSIT_APPLY", "Deposit applied to the final bill on closure", "Final bill and closure record"),
    "RF-01": ("REFUND", "Deposit refund on closure", "Final bill and closure record"),
    "RF-02": ("REFUND", "Credit balance refund", "Customer request"),
    "RF-03": ("REFUND", "Overpayment / duplicate", "Duplicate evidence"),
    "RF-04": ("REFUND", "Estate of a deceased customer", "Grant of representation"),
    "RF-05": ("REFUND", "Unallocated payment returned to the payer", "Payment exception record"),
}


def settings() -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    for k, v in (setting("integrity") or {}).items():
        s[k] = {**s[k], **v} if isinstance(v, dict) and isinstance(s.get(k), dict) else v
    return s


def check_settings(v: dict):
    for k in ("realloc_levels", "reversal_levels", "refund_levels", "refund_third_party_levels"):
        lv = v.get(k)
        if lv is None:
            continue
        lims = [x[0] for x in lv if x[0] is not None]
        if lims != sorted(lims) or lv[-1][0] is not None or any(x[1] not in LEVEL_RIGHT for x in lv):
            raise HTTPException(400, f"{k}: rising limits, the last one open-ended, levels {', '.join(LEVEL_RIGHT)}")
    if v.get("cooling_hours") is not None and int(v["cooling_hours"]) < 24:
        raise HTTPException(400, "The refund cooling-off cannot be shorter than 24 hours")


def _has(username, module, action) -> bool:
    from .screening import _has as h
    return h(username, module, action)


def level_for(amount: float, table: list) -> str:
    for lim, lv in table:
        if lim is None or float(amount) <= float(lim):
            return lv
    return table[-1][1]


def _bump(level: str) -> str:
    order = ["SUPERVISOR", "FINANCE", "FINANCE_AUDIT", "MD"]
    return order[min(len(order) - 1, order.index(level) + 1)] if level in order else level


def _digits(p) -> str:
    return "".join(ch for ch in str(p or "") if ch.isdigit())[-9:]


def mask_name(name: str | None) -> str:
    """'JANE WANJIKU NJOROGE' -> 'J* W* N.' (confirmation of payee without exposing the name)."""
    parts = [p for p in (name or "").split() if p]
    return " ".join(f"{p[0]}*" for p in parts[:-1]) + (f" {parts[-1][0]}." if parts else "")


def mask_acc(acc: str | None) -> str:
    a = acc or ""
    return a[:2] + "*" * max(0, len(a) - 4) + a[-2:] if len(a) > 4 else a


# ------------------------------------------------------------------------------------------------ conflict of interest
def staff_links(username: str | None = None, acc_no: str | None = None) -> list:
    w, a = ["status='ACTIVE'"], []
    if username:
        w.append("lower(username)=lower(%s)"); a.append(username)
    if acc_no:
        w.append("acc_no=%s"); a.append(acc_no)
    return plain(db.fetch_all(f"SELECT * FROM cis_staff_links WHERE {' AND '.join(w)} ORDER BY username, acc_no", a))


def linked(username: str, acc_nos: list) -> list:
    accs = [x for x in acc_nos if x]
    if not accs or not username:
        return []
    return db.fetch_all("SELECT acc_no, relation, source FROM cis_staff_links WHERE status='ACTIVE' AND lower(username)=lower(%s) AND acc_no = ANY(%s)",
                        (username, accs))


def guard(by: str, acc_nos: list, what: str):
    """Staff never act on money of accounts they are linked to (declared or detected)."""
    hit = linked(by, acc_nos)
    if hit:
        raise HTTPException(403, f"You are linked to account {hit[0]['acc_no']} ({hit[0]['relation'].lower()}): another officer must {what}")


def declare_link(body: dict, by) -> dict:
    by = need_user(by)
    u = (body.get("username") or by).strip().lower()
    if not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (body.get("acc_no"),)):
        raise HTTPException(404, "Account not found")
    rel = (body.get("relation") or "OWN").upper()
    db.execute("""INSERT INTO cis_staff_links (username, acc_no, relation, source, note, created_by) VALUES (%s,%s,%s,'DECLARED',%s,%s)
                  ON CONFLICT (username, acc_no) DO UPDATE SET relation=EXCLUDED.relation, status='ACTIVE', note=EXCLUDED.note""",
               (u, body["acc_no"], rel, body.get("note"), by))
    audit("staff_link", f"{u}:{body['acc_no']}", "DECLARE", {"relation": rel}, by)
    return {"ok": True}


def remove_link(lid: int, by) -> dict:
    by = need_user(by)
    l = db.fetch_one("SELECT * FROM cis_staff_links WHERE id=%s", (lid,))
    if not l:
        raise HTTPException(404, "Not found")
    if l["username"].lower() == by.lower():
        raise HTTPException(403, "You cannot remove your own link: ask internal audit")
    db.execute("UPDATE cis_staff_links SET status='REMOVED' WHERE id=%s", (lid,))
    audit("staff_link", f"{l['username']}:{l['acc_no']}", "REMOVE", {}, by)
    return {"ok": True}


def detect_links() -> int:
    """Staff phone numbers and emails matched against customer accounts."""
    n = 0
    for u in db.fetch_all("SELECT username, phone, email FROM sys_users WHERE active"):
        ph = _digits(u["phone"])
        rows = []
        if len(ph) == 9:
            rows += db.fetch_all("""SELECT acc_no, 'PHONE' how FROM cis_accounts WHERE right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9)=%s
                                    OR right(regexp_replace(coalesce(mobile2,''),'\\D','','g'),9)=%s""", (ph, ph))
        if u["email"] and "@" in u["email"]:
            rows += db.fetch_all("SELECT acc_no, 'EMAIL' how FROM cis_accounts WHERE lower(email)=lower(%s)", (u["email"],))
        for r in rows:
            n += db.execute("""INSERT INTO cis_staff_links (username, acc_no, relation, source, created_by) VALUES (%s,%s,'DETECTED',%s,'system')
                               ON CONFLICT (username, acc_no) DO NOTHING""", (u["username"], r["acc_no"], f"AUTO_{r['how']}")) or 0
    return n


def staff_phones() -> dict:
    return {_digits(u["phone"]): u["username"] for u in db.fetch_all("SELECT username, phone FROM sys_users WHERE active AND phone IS NOT NULL") if len(_digits(u["phone"])) == 9}


# ------------------------------------------------------------------------------------------------ risk events
def raise_event(rule: str, kind: str, ref: str, score: int, detail: str, acc_no: str | None = None, actor: str | None = None):
    db.execute("""INSERT INTO cis_risk_events (rule, object_kind, object_ref, acc_no, actor, score, detail) VALUES (%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (rule, object_ref) DO NOTHING""", (rule, kind, ref, acc_no, actor, score, detail))


RULES = {   # the red-flag catalogue implemented (blueprint appendix C numbering)
    "R01": "Re-allocation to an account linked to a staff member", "R02": "Re-allocation without the payer's consent",
    "R03": "Officer requests more re-allocations than usual", "R04": "Receipt moved more than once",
    "R05": "Re-allocation to an account in the disconnection process", "R06": "Payment from a staff phone onto an unrelated account",
    "R07": "Payer's phone never seen on the target account", "R09": "Reversals / re-allocations per officer above twice the peer average",
    "R11": "Receipt number gap", "R12": "Hash-chain verification failure", "R13": "Refund beneficiary is not the original payer",
    "R14": "Same refund beneficiary for several customers", "R15": "Refund beneficiary is a staff phone",
    "R16": "Refund soon after a re-allocation or reversal", "R17": "Deposit refund without account closure",
    "R18": "Refund on a dormant account", "R19": "Large overpayment from a third party (AML)", "R23": "Financial adjustment out of hours",
    "R25": "Approver rubber-stamps (approves everything within seconds)", "R26": "Waivers concentrated on one officer",
    "R30": "Customer says paid but not reflected", "R31": "Cash not banked within 24 hours", "R32": "Suspense item older than 30 days",
    "R33": "Mobile number changed shortly before a refund", "R34": "Vendor / temporary account used on financial screens",
    "R37": "Customer data-quality defect (digits in names, ID -1)", "R38": "Payment to a closed account",
    "R39": "Duplicate payment within 10 minutes", "R40": "Re-allocation chain A → B → C (lapping)", "SAMPLE": "Random post-approval sample",
    "R21": "Statement import with control-total mismatch", "TILL": "Cash over / short at cash-up",
}


def events(status: str = "OPEN", rule: str = "", limit: int = 300) -> dict:
    w, a = ["TRUE"], []
    if status:
        w.append("status=%s"); a.append(status)
    if rule:
        w.append("rule=%s"); a.append(rule)
    rows = db.fetch_all(f"SELECT * FROM cis_risk_events WHERE {' AND '.join(w)} ORDER BY score DESC, id DESC LIMIT %s", (*a, limit))
    counts = db.fetch_all("SELECT rule, status, count(*) n FROM cis_risk_events GROUP BY 1, 2")
    return {"rows": plain(rows), "counts": plain(counts), "rules": RULES}


def review_event(eid: int, body: dict, by) -> dict:
    by = need_user(by)
    e = db.fetch_one("SELECT * FROM cis_risk_events WHERE id=%s", (eid,))
    if not e:
        raise HTTPException(404, "Not found")
    st = (body.get("decision") or "").upper()
    if st not in ("CLEARED", "CONFIRMED", "ESCALATED"):
        raise HTTPException(400, "Decide: cleared, confirmed or escalated")
    if not (body.get("note") or "").strip():
        raise HTTPException(400, "Write what you found")
    if e["actor"] and e["actor"].lower() == by.lower():
        raise HTTPException(403, "The event concerns you: another reviewer must decide it")
    db.execute("UPDATE cis_risk_events SET status=%s, reviewed_by=%s, reviewed_at=now(), review_note=%s WHERE id=%s", (st, by, body["note"], eid))
    audit("risk_event", eid, st, {"note": body["note"]}, by)
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ payments hub
def new_upid(channel: str) -> str:
    return f"UP{date.today():%y%m%d}{channel[:2].upper()}{secrets.token_hex(5).upper()}"


def resolve(ref: str | None, phone: str | None = None) -> tuple[dict | None, str]:
    """Reference resolution in a fixed, recorded order. Returns ({acc_no | application_id}, rule)."""
    r = re.sub(r"\s+", "", str(ref or "")).upper()
    if r:
        a = db.fetch_one("SELECT acc_no, status FROM cis_accounts WHERE acc_no=%s", (r,))
        if a:
            return {"acc_no": a["acc_no"], "status": a["status"]}, "ACCOUNT"
        if r.startswith("NC"):
            ap = db.fetch_one("SELECT id, acc_no, status FROM cis_applications WHERE app_no=%s", (r,))
            if ap:
                return {"application_id": ap["id"], "acc_no": ap["acc_no"], "app_status": ap["status"]}, "APPLICATION"
        a = db.fetch_one("SELECT acc_no, status FROM cis_accounts WHERE upper(legacy_acc)=%s LIMIT 2", (r,))
        if a:
            return {"acc_no": a["acc_no"], "status": a["status"]}, "OLD_ACCOUNT_NUMBER"
        rows = db.fetch_all("SELECT acc_no, status FROM cis_accounts WHERE upper(meter_no)=%s LIMIT 2", (r,))
        if len(rows) == 1:
            return {"acc_no": rows[0]["acc_no"], "status": rows[0]["status"]}, "METER_NUMBER"
        inv = db.fetch_one("SELECT acc_no FROM cis_invoices WHERE upper(invoice_no)=%s AND acc_no IS NOT NULL", (r,))
        if inv:
            st = db.fetch_one("SELECT status FROM cis_accounts WHERE acc_no=%s", (inv["acc_no"],))
            return {"acc_no": inv["acc_no"], "status": (st or {}).get("status")}, "INVOICE_NUMBER"
    ph = _digits(phone)
    if len(ph) == 9:
        rows = db.fetch_all("SELECT acc_no, status FROM cis_accounts WHERE right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9)=%s LIMIT 2", (ph,))
        if len(rows) == 1:
            return {"acc_no": rows[0]["acc_no"], "status": rows[0]["status"]}, "PAYER_PHONE"
    return None, "UNRESOLVED"


def validate(ref: str, amount=None) -> dict:
    """At the door (M-Pesa C2B validation): accept only references that resolve; show the masked holder name."""
    t, rule = resolve(ref)
    if not t:
        return {"ok": False, "rule": rule}
    if t.get("acc_no"):
        a = db.fetch_one("SELECT name, status FROM cis_accounts WHERE acc_no=%s", (t["acc_no"],))
        return {"ok": True, "rule": rule, "acc_no": mask_acc(t["acc_no"]), "name": mask_name(a["name"] if a else ""),
                "closed": refdata.status((a or {}).get("status") or "").get("grp") == "CLOSED"}
    return {"ok": True, "rule": rule}


def ingest(channel: str, txn: str | None, amount, phone=None, name=None, bill_ref=None, paid_at=None, raw=None, source="CALLBACK") -> dict:
    """Every channel payment: stored raw first (idempotent on the channel transaction), then posted or sent to suspense."""
    from .customers import receipt
    from .exceptions import record
    txn = (str(txn).strip().upper() or None) if txn else None
    upid = new_upid(channel)
    rh = hashlib.sha256(json.dumps(raw or {}, sort_keys=True, default=str).encode()).hexdigest()
    ins = db.fetch_one("""INSERT INTO cis_payment_inbox (upid, channel, channel_txn, amount, payer_phone, payer_name, bill_ref, paid_at, raw, raw_hash, source)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (channel, channel_txn) DO NOTHING RETURNING upid""",
                       (upid, channel, txn, float(amount or 0), phone, name, bill_ref, paid_at or datetime.now(), json.dumps(raw or {}, default=str), rh, source))
    if not ins:
        prev = db.fetch_one("SELECT upid, status, receipt_no FROM cis_payment_inbox WHERE channel=%s AND channel_txn=%s", (channel, txn))
        return {"duplicate": True, **plain(prev)}
    method = {"MPESA": "MPESA", "AIRTEL": "MPESA", "BANK": "BANK", "CARD": "CARD"}.get(channel, "EFT")
    t, rule = resolve(bill_ref, phone)
    src = {"MPESA": "MPESA_PAYBILL", "BANK": "BANK"}.get(channel, "OTHER")

    def suspense(reason, detail):
        no = record(src, reason, amount, txn, name, phone, bill_ref, paid_at, detail, raw, "PAYMENTS-HUB")
        db.execute("UPDATE cis_payment_inbox SET status='SUSPENSE', resolution=%s, exception_no=%s WHERE upid=%s", (rule, no, upid))
        if no and phone and sms_configured():
            with db.connect() as c:
                queue_sms(c, phone, f"We received KES {float(amount):,.0f} (ref {txn}) but could not match account '{bill_ref or ''}'. "
                                    f"Reply with your water account number or call us.", None, "suspense_trace", "system")
        return {"upid": upid, "status": "SUSPENSE", "exception_no": no, "rule": rule}
    if not t:
        return suspense("UNKNOWN_ACCOUNT", f"Reference '{bill_ref or ''}' did not resolve")
    if t.get("application_id") and t.get("app_status") in ("REJECTED", "CANCELLED"):
        return suspense("RECEIPT_FAILED", f"Application is {t['app_status'].lower()}")
    if t.get("acc_no") and not t.get("application_id") and refdata.status(t.get("status") or "").get("grp") == "CLOSED":
        raise_event("R38", "inbox", upid, 40, f"KES {float(amount):,.0f} paid to closed account {t['acc_no']}", t["acc_no"])
        return suspense("CLOSED_ACCOUNT", f"Account {t['acc_no']} is closed")
    try:
        r = receipt({"acc_no": t.get("acc_no"), "application_id": t.get("application_id"), "amount": amount, "method": method, "reference": txn,
                     "payer": name, "phone": phone, "paid_at": paid_at, "note": f"{channel.lower()} via payments hub ({rule.lower().replace('_', ' ')})",
                     "upid": upid, "channel": channel, "resolution": rule, "recovered": source == "RECONCILIATION"}, None)
    except HTTPException as e:
        if "already been receipted" in str(e.detail):
            db.execute("UPDATE cis_payment_inbox SET status='DUPLICATE', note=%s WHERE upid=%s", (str(e.detail), upid))
            return {"upid": upid, "status": "DUPLICATE"}
        return suspense("RECEIPT_FAILED", str(e.detail))
    db.execute("UPDATE cis_payment_inbox SET status='POSTED', resolution=%s, receipt_no=%s WHERE upid=%s", (rule, r["receipt_no"], upid))
    sp = staff_phones()
    if _digits(phone) in sp and t.get("acc_no") and not linked(sp[_digits(phone)], [t["acc_no"]]):
        raise_event("R06", "receipt", r["receipt_no"], 30, f"Paid from {sp[_digits(phone)]}'s phone onto {t['acc_no']}", t["acc_no"], sp[_digits(phone)])
    return {"upid": upid, "status": "POSTED", "receipt_no": r["receipt_no"], "rule": rule}


# ------------------------------------------------------------------------------------------------ receipt ledger
def verify_chain() -> dict:
    rows = db.fetch_all("""SELECT id, receipt_no, prev_hash, hash,
                                  encode(sha256(convert_to(prev_hash || '|' || cis_receipt_payload(p), 'UTF8')), 'hex') calc
                           FROM cis_payments p WHERE hash IS NOT NULL ORDER BY id""")
    bad = [r["receipt_no"] for r in rows if r["calc"] != r["hash"]]
    hashes = {r["hash"] for r in rows}
    prevs: dict = {}
    for r in rows:
        prevs[r["prev_hash"]] = prevs.get(r["prev_hash"], 0) + 1
    broken = [r["receipt_no"] for r in rows if r["prev_hash"] != "GENESIS" and r["prev_hash"] not in hashes]
    forks = [p for p, n in prevs.items() if n > 1]
    unhashed = db.fetch_one("SELECT count(*) n FROM cis_payments WHERE hash IS NULL")["n"]
    ok = not bad and not broken and not forks and not unhashed
    if not ok:
        raise_event("R12", "chain", f"chain:{date.today()}", 100, f"altered {bad[:5]}, broken links {broken[:5]}, forks {len(forks)}, unhashed {unhashed}")
    last = rows[-1] if rows else None
    return {"ok": ok, "receipts": len(rows), "altered": bad, "broken_links": broken, "forks": len(forks), "unhashed": unhashed,
            "head": last["hash"] if last else None, "head_receipt": last["receipt_no"] if last else None,
            "anchor": plain(db.fetch_one("SELECT * FROM cis_receipt_anchors ORDER BY day DESC LIMIT 1"))}


def anchor(day: date | None = None) -> dict:
    """End-of-day anchor: the day's last hash, count and total, kept outside the receipt table."""
    d = day or date.today()
    last = db.fetch_one("SELECT receipt_no, hash FROM cis_payments WHERE created_at::date <= %s AND hash IS NOT NULL ORDER BY id DESC LIMIT 1", (d,))
    agg = db.fetch_one("SELECT count(*) n, coalesce(sum(amount),0) s FROM cis_payments WHERE created_at::date=%s", (d,))
    if not last:
        return {}
    db.execute("""INSERT INTO cis_receipt_anchors (day, last_receipt, last_hash, receipts, total) VALUES (%s,%s,%s,%s,%s)
                  ON CONFLICT (day) DO UPDATE SET last_receipt=EXCLUDED.last_receipt, last_hash=EXCLUDED.last_hash, receipts=EXCLUDED.receipts,
                  total=EXCLUDED.total, created_at=now()""", (d, last["receipt_no"], last["hash"], agg["n"], agg["s"]))
    return {"day": d.isoformat(), "last_receipt": last["receipt_no"], "hash": last["hash"], "receipts": agg["n"], "total": float(agg["s"])}


def public_verify(code: str) -> dict:
    """Anyone holding a receipt can check it is genuine — without seeing personal data."""
    p = db.fetch_one("""SELECT receipt_no, acc_no, amount, method, paid_at, status, verify_code, hash, prev_hash,
                               encode(sha256(convert_to(prev_hash || '|' || cis_receipt_payload(x), 'UTF8')), 'hex') calc
                        FROM cis_payments x WHERE verify_code=%s OR receipt_no=%s""", ((code or "").strip().upper(), (code or "").strip().upper()))
    if not p:
        return {"genuine": False, "message": "No receipt with this code. It may be forged: please contact us."}
    return {"genuine": p["calc"] == p["hash"], "receipt_no": p["receipt_no"], "account": mask_acc(p["acc_no"]), "amount": float(p["amount"]),
            "method": p["method"], "date": p["paid_at"].date().isoformat(), "status": p["status"],
            "message": "Genuine receipt" + (" — later reversed" if p["status"] == "REVERSED" else "") if p["calc"] == p["hash"] else "Altered record: reported to internal audit"}


def receipt_detail(no: str) -> dict:
    p = db.fetch_one("""SELECT p.*, c.name, c.mobile acc_mobile FROM cis_payments p LEFT JOIN cis_accounts c USING (acc_no) WHERE receipt_no=%s""", (no,))
    if not p:
        raise HTTPException(404, "Receipt not found")
    inbox = db.fetch_one("SELECT upid, channel, channel_txn, payer_phone, payer_name, bill_ref, received_at, source, resolution FROM cis_payment_inbox WHERE upid=%s", (p["upid"],)) if p["upid"] else None
    related = db.fetch_all("""SELECT receipt_no, acc_no, amount, status, case_no, created_at FROM cis_payments
                              WHERE receipt_no <> %s AND ((upid IS NOT NULL AND upid=%s) OR (reference IS NOT NULL AND reference=%s AND method=%s)) ORDER BY id""",
                           (no, p["upid"], p["reference"], p["method"]))
    cases = db.fetch_all("SELECT * FROM cis_money_cases WHERE receipt_no=%s OR receipt_no = ANY(%s) ORDER BY id", (no, [r["receipt_no"] for r in related]))
    moves = sum(1 for c in cases if c["kind"] == "REALLOCATION" and c["status"] == "POSTED")
    return {"receipt": plain(p), "provenance": plain(inbox), "related": plain(related), "cases": plain(cases), "moves": moves,
            "links": plain(linked(p["received_by"] or "", [p["acc_no"]]))}


# ------------------------------------------------------------------------------------------------ money cases
CONSENT_MAX_TRIES = 5          # wrong payer codes before the case stops accepting codes (a new code must be sent)
CONSENT_MAX_SENDS = 3          # codes sent to the payer per case (first one + 2 resends)


def _otp_hash(phone: str | None, code: str) -> str:
    """Keyed with the server secret, so a database read cannot brute-force the 6 digits offline."""
    from ..portal.security import _mac
    return _mac("consent", phone254(phone), code)


def _otp(phone: str | None) -> tuple[str, str]:
    code = f"{secrets.randbelow(10**6):06d}"
    return code, _otp_hash(phone, code)


def _otp_ok(phone: str | None, code: str, stored: str | None) -> bool:
    code = str(code or "").strip()
    if not stored or not code:
        return False
    legacy = hashlib.sha256(f"{phone254(phone)}:{code}".encode()).hexdigest()       # cases opened before v4.11.1
    return secrets.compare_digest(_otp_hash(phone, code), stored) or secrets.compare_digest(legacy, stored)


def _consent_link(token: str) -> str:
    """The payer's own link on the customer website (only when its public address is configured)."""
    base = (os.getenv("PORTAL_URL") or os.getenv("PUBLIC_BASE_URL") or "").rstrip("/")
    return f" Or answer here: {base}/consent/{token}" if base and token else ""


def _dev(out: dict, code: str):
    if not sms_configured() and os.getenv("PORTAL_SHOW_OTP", "").lower() in ("1", "true", "yes"):
        out["dev_code"] = code


def _hits_realloc(p: dict, to_acc: str, by: str, s: dict) -> list:
    hits = []
    for l in db.fetch_all("SELECT username, relation FROM cis_staff_links WHERE status='ACTIVE' AND acc_no=%s", (to_acc,)):
        hits.append({"rule": "R01", "points": 100, "detail": f"{to_acc} is linked to {l['username']} ({l['relation'].lower()})"})
    n = db.fetch_one("SELECT count(*) n FROM cis_money_cases WHERE kind='REALLOCATION' AND lower(created_by)=lower(%s) AND created_at::date=current_date", (by,))["n"]
    if n >= int(s["realloc_per_day"]):
        hits.append({"rule": "R03", "points": 20, "detail": f"{n + 1} re-allocations by {by} today"})
    moved = db.fetch_one("""SELECT count(*) n FROM cis_money_cases WHERE kind='REALLOCATION' AND status='POSTED' AND (receipt_no=%s OR upid=%s)""",
                         (p["receipt_no"], p["upid"] or "-"))["n"]
    if moved or p["case_no"]:
        hits.append({"rule": "R04", "points": 40, "detail": "this money has been moved before"})
    if db.fetch_one("SELECT 1 FROM cis_disconnections WHERE acc_no=%s AND status IN ('NOTICE','ORDERED','DISCONNECTED')", (to_acc,)):
        hits.append({"rule": "R05", "points": 25, "detail": f"{to_acc} is in the disconnection process"})
    ph = _digits(p["phone"])
    if len(ph) == 9 and not db.fetch_one("""SELECT 1 FROM cis_accounts WHERE acc_no=%s AND (right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9)=%s
                                             OR right(regexp_replace(coalesce(mobile2,''),'\\D','','g'),9)=%s)""", (to_acc, ph, ph)) \
            and not db.fetch_one("SELECT 1 FROM cis_payments WHERE acc_no=%s AND right(regexp_replace(coalesce(phone,''),'\\D','','g'),9)=%s AND status='POSTED'", (to_acc, ph)):
        hits.append({"rule": "R07", "points": 15, "detail": "the payer's phone has never been seen on the target account"})
    if db.fetch_one("""SELECT 1 FROM cis_money_cases WHERE kind='REALLOCATION' AND status='POSTED' AND to_acc=%s AND posted_at > now() - interval '30 days'""",
                    (p["acc_no"],)):
        hits.append({"rule": "R40", "points": 35, "detail": f"{p['acc_no']} itself received a re-allocated payment this month (chain)"})
    h = datetime.now().hour
    if not s["office_hours"][0] <= h < s["office_hours"][1] or datetime.now().weekday() >= 5:
        hits.append({"rule": "R23", "points": 10, "detail": "raised out of office hours"})
    return hits


def _score(hits: list) -> int:
    return 100 if any(h["points"] >= 100 for h in hits) else min(99, sum(h["points"] for h in hits))


def open_case(body: dict, by) -> dict:
    """Re-allocation, reversal or deposit application: one case with reason code, evidence, payer consent and risk score."""
    from . import docs
    by = need_user(by)
    s = settings()
    code = (body.get("reason_code") or "").upper()
    if code not in REASONS or REASONS[code][0] not in ("REALLOCATION", "REVERSAL", "DEPOSIT_APPLY"):
        raise HTTPException(400, "Choose the reason code")
    kind = REASONS[code][0]
    if kind == "DEPOSIT_APPLY":
        return _deposit_apply_case(body, by, code)
    p = db.fetch_one("SELECT * FROM cis_payments WHERE receipt_no=%s", (body.get("receipt_no"),))
    if not p or p["status"] != "POSTED":
        raise HTTPException(400, "Only a posted receipt can be corrected")
    if float(p["amount"]) <= 0:
        raise HTTPException(400, "A refund or negative receipt cannot be corrected here")
    if db.fetch_one("SELECT case_no FROM cis_money_cases WHERE receipt_no=%s AND status IN ('AWAITING_CONSENT','PENDING','BLOCKED')", (p["receipt_no"],)):
        raise HTTPException(400, "A case is already open on this receipt")
    if not (body.get("note") or "").strip():
        raise HTTPException(400, "Explain what happened")
    evidence = body.get("documents") or []
    to = None
    if kind == "REALLOCATION":
        to = str(body.get("to_acc") or "").strip().upper()
        if not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (to,)):
            raise HTTPException(404, f"Account {to or '(blank)'} not found")
        if to == (p["acc_no"] or ""):
            raise HTTPException(400, "That is the account it is already on")
        if p["application_id"]:
            raise HTTPException(400, "A new-connection payment is corrected on the application, not moved")
    guard(by, [p["acc_no"], to], "handle this case")
    if code == "RV-03" and not (body.get("channel_ref") or "").strip():
        raise HTTPException(400, "Enter the channel reversal ID")
    if not evidence and not (body.get("evidence_note") or "").strip():
        raise HTTPException(400, f"Attach or describe the evidence: {REASONS[code][2]}")
    amount = float(p["amount"])
    hits = _hits_realloc(p, to, by, s) if kind == "REALLOCATION" else []
    if kind == "REVERSAL":
        n = db.fetch_one("SELECT count(*) n FROM cis_money_cases WHERE kind='REVERSAL' AND lower(created_by)=lower(%s) AND created_at > now() - interval '7 days'", (by,))["n"]
        if n >= 5:
            hits.append({"rule": "R09", "points": 20, "detail": f"{n + 1} reversals by {by} this week"})
    table = s["realloc_levels"] if kind == "REALLOCATION" else s["reversal_levels"]
    level = level_for(amount, table)
    if any(h["rule"] == "R04" for h in hits):
        level = _bump(level)
    if code == "RV-05":
        level = "MD"
    score = _score(hits)
    consent, token, chash, ccode = "NOT_REQUIRED", None, None, None
    status = "PENDING"
    if kind == "REALLOCATION" and amount >= float(s["consent_min"]):
        if phone254(p["phone"]):
            ccode, chash = _otp(p["phone"])
            token = secrets.token_urlsafe(18)
            consent, status = "PENDING", "AWAITING_CONSENT"
        else:
            consent = "NOT_AVAILABLE"           # cash or no phone on record: the claimant's ID and evidence stand instead
            hits.append({"rule": "R02", "points": 15, "detail": "no payer phone to confirm with: evidence only"})
            score = _score(hits)
    if score >= 100:
        status = "BLOCKED"
    with db.connect() as c:
        no = next_ref(c, "MC")
        cid = c.execute("""INSERT INTO cis_money_cases (case_no, kind, reason_code, status, receipt_no, upid, from_acc, to_acc, amount, payer_phone, claimant,
                               evidence, note, consent, consent_hash, consent_token, consent_expires, risk_score, rule_hits, level, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now() + make_interval(hours => %s),%s,%s,%s,%s) RETURNING id""",
                        (no, kind, code, status, p["receipt_no"], p["upid"], p["acc_no"], to, amount, p["phone"], body.get("claimant"),
                         json.dumps([{"note": body.get("evidence_note")}] if body.get("evidence_note") else []), body["note"].strip(), consent, chash, token,
                         int(s["consent_hours"]), score, json.dumps(hits), level, by)).fetchone()[0]
        if evidence:
            ids = docs.save_many("MONEY_CASE", no, evidence, by, c)
            c.execute("UPDATE cis_money_cases SET evidence = evidence || %s::jsonb WHERE id=%s", (json.dumps([{"document_id": i} for i in ids]), cid))
        if consent == "PENDING":
            queue_sms(c, p["phone"], f"NAIVAWASCO: KES {amount:,.0f} you paid on {p['paid_at']:%d/%m/%Y} (ref {p['reference'] or p['receipt_no']}) is being moved "
                                     f"from A/C {mask_acc(p['acc_no'])} to A/C {mask_acc(to)}. Code {ccode} confirms it — give it only if you agree, or call us."
                                     + _consent_link(token),
                      p["acc_no"], "realloc_consent", by)
        audit("money_case", no, "OPEN", {"kind": kind, "reason": code, "receipt": p["receipt_no"], "to": to, "score": score, "level": level}, by, c)
    for h in hits:
        if h["points"] >= 25:
            raise_event(h["rule"], "money_case", no, h["points"], h["detail"], to or p["acc_no"], by)
    out = {"id": cid, "case_no": no, "status": status, "risk_score": score, "level": level, "level_label": LEVEL_LABEL[level], "consent": consent,
           "rule_hits": hits}
    if ccode:
        _dev(out, ccode)           # the payer's link goes only to the payer's phone, never back to the person opening the case
    return out


def _deposit_apply_case(body: dict, by, code) -> dict:
    from .customers import deposit_held
    acc = body.get("acc_no")
    a = db.fetch_one("SELECT acc_no, status FROM cis_accounts WHERE acc_no=%s", (acc,))
    if not a:
        raise HTTPException(404, "Account not found")
    guard(by, [acc], "apply this deposit")
    held = deposit_held(acc)
    bal = float((balances([acc]).get(acc) or {}).get("balance") or 0)
    amt = round(min(held, max(bal, 0)), 2)
    if amt <= 0:
        raise HTTPException(400, "Nothing to apply: no deposit held or nothing owed")
    if refdata.status(a["status"]).get("grp") not in ("CLOSED", "DORMANT", "DISCONNECTED") and not body.get("customer_request"):
        raise HTTPException(400, "A deposit is applied on closure (or at the customer's written request)")
    with db.connect() as c:
        no = next_ref(c, "MC")
        cid = c.execute("""INSERT INTO cis_money_cases (case_no, kind, reason_code, status, from_acc, amount, note, level, created_by, evidence)
                           VALUES (%s,'DEPOSIT_APPLY',%s,'PENDING',%s,%s,%s,'SUPERVISOR',%s,%s) RETURNING id""",
                        (no, code, acc, amt, body.get("note") or "deposit applied to the balance", by,
                         json.dumps([{"note": body.get("evidence_note")}] if body.get("evidence_note") else []))).fetchone()[0]
        audit("money_case", no, "OPEN", {"kind": "DEPOSIT_APPLY", "amount": amt}, by, c)
    return {"id": cid, "case_no": no, "status": "PENDING", "amount": amt, "level": "SUPERVISOR"}


def _case(cid) -> dict:
    k = db.fetch_one("SELECT * FROM cis_money_cases WHERE id=%s OR case_no=%s", (cid if str(cid).isdigit() else -1, str(cid)))
    if not k:
        raise HTTPException(404, "Case not found")
    return k


def consent(cid, code: str | None, by, answer: str = "YES", via: str = "OTP") -> dict:
    k = _case(cid)
    if k["status"] != "AWAITING_CONSENT":
        raise HTTPException(400, "This case is not waiting for the payer")
    if k["consent_expires"] and k["consent_expires"] < datetime.now().astimezone():
        db.execute("UPDATE cis_money_cases SET status='EXPIRED', consent='EXPIRED' WHERE id=%s", (k["id"],))
        raise HTTPException(400, "The payer did not confirm in time: the case has expired")
    if via == "OTP":
        if (k.get("consent_tries") or 0) >= CONSENT_MAX_TRIES:
            raise HTTPException(429, "Too many wrong codes for this case: send the payer a new code")
        if not _otp_ok(k["payer_phone"], code, k["consent_hash"]):
            db.execute("UPDATE cis_money_cases SET consent_tries = coalesce(consent_tries,0) + 1 WHERE id=%s", (k["id"],))
            left = CONSENT_MAX_TRIES - (k.get("consent_tries") or 0) - 1
            raise HTTPException(400, f"Wrong code ({left} tr{'y' if left == 1 else 'ies'} left)" if left > 0 else "Wrong code: send the payer a new code")
    ans = str(answer or "").strip().upper()
    if ans not in ("YES", "NO"):
        raise HTTPException(400, "Answer YES or NO")
    yes = ans == "YES"
    db.execute("""UPDATE cis_money_cases SET consent=%s, consent_at=now(), consent_via=%s, consent_hash=NULL, consent_token=NULL, status=%s WHERE id=%s""",
               ("GIVEN" if yes else "DECLINED", via, "PENDING" if yes else "REJECTED", k["id"]))
    if not yes:
        raise_event("R02", "money_case", k["case_no"], 70, "the payer refused the re-allocation", k["to_acc"], k["created_by"])
    audit("money_case", k["case_no"], "CONSENT_" + ("GIVEN" if yes else "DECLINED"), {"via": via}, by or "payer")
    return {"ok": True, "consent": "GIVEN" if yes else "DECLINED"}


def consent_by_link(token: str, answer: str) -> dict:
    k = db.fetch_one("SELECT id, case_no, amount, from_acc, to_acc, status FROM cis_money_cases WHERE consent_token=%s", (token,))
    if not k:
        return {"ok": False, "message": "This link is no longer valid."}
    r = consent(k["id"], None, "payer-link", answer, via="LINK")
    return {"ok": True, "message": "Thank you: the move has been confirmed." if r["consent"] == "GIVEN" else "Thank you: the move has been stopped and reported."}


def decide_case(cid, approve: bool, note: str | None, by) -> dict:
    """The checker: never the maker, never the original receipter, never linked to either account, with the right
    for the case's level. Approval posts the paired ledger events and tells both customers."""
    by = need_user(by)
    k = _case(cid)
    if k["status"] not in ("PENDING", "BLOCKED"):
        raise HTTPException(400, "This case is not waiting for a decision" + (" (the payer has not confirmed yet)" if k["status"] == "AWAITING_CONSENT" else ""))
    if not (note or "").strip():
        raise HTTPException(400, "Write your decision note")
    if k["created_by"].lower() == by.lower():
        raise HTTPException(403, "You opened this case: another person must decide it")
    p = db.fetch_one("SELECT * FROM cis_payments WHERE receipt_no=%s", (k["receipt_no"],)) if k["receipt_no"] else None
    first = db.fetch_one("SELECT received_by FROM cis_payments WHERE upid=%s ORDER BY id LIMIT 1", (p["upid"],)) if p and p["upid"] else p
    if first and (first["received_by"] or "").lower() == by.lower():
        raise HTTPException(403, "You took this payment: another person must decide the case")
    guard(by, [k["from_acc"], k["to_acc"]], "decide this case")
    lv = "FINANCE_AUDIT" if k["status"] == "BLOCKED" and approve else k["level"]
    if k["status"] == "BLOCKED" and approve and not _has(by, "integrity", "approve"):
        raise HTTPException(403, "A blocked case is released only by internal audit")
    mod, act = LEVEL_RIGHT.get(lv, ("payments", "approve"))
    if approve and not _has(by, mod, act) and not (k["status"] == "BLOCKED" and _has(by, "integrity", "approve")):
        raise HTTPException(403, f"This case (KES {float(k['amount']):,.0f}) needs the {LEVEL_LABEL.get(lv, lv).lower()}")
    age = (datetime.now().astimezone() - (k["consent_at"] or k["created_at"])).total_seconds()
    appr = (k["approvals"] or []) + [{"by": by, "at": datetime.now().isoformat(timespec="seconds"), "approve": approve, "seconds": round(age)}]
    if not approve:
        db.execute("UPDATE cis_money_cases SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s, approvals=%s WHERE id=%s",
                   (by, note, json.dumps(appr), k["id"]))
        audit("money_case", k["case_no"], "REJECT", {"note": note}, by)
        return {"status": "REJECTED"}
    result = _post_case(k, p, by)
    sampled = random.random() * 100 < float(settings()["sample_pct"]) or k["risk_score"] >= 50 or lv == "FINANCE_AUDIT"
    db.execute("""UPDATE cis_money_cases SET status='POSTED', decided_by=%s, decided_at=now(), decision_note=%s, approvals=%s, posted_at=now(), result=%s, sampled=%s
                  WHERE id=%s""", (by, note, json.dumps(appr), json.dumps(result), sampled, k["id"]))
    if sampled:
        raise_event("SAMPLE", "money_case", k["case_no"], max(10, k["risk_score"]), f"post-approval review of {k['kind'].lower()} {k['case_no']}",
                    k["to_acc"] or k["from_acc"], by)
    audit("money_case", k["case_no"], "POSTED", {**result, "note": note}, by)
    return {"status": "POSTED", **result}


def _post_case(k: dict, p: dict | None, by: str) -> dict:
    from .customers import receipt
    from .revenue import after_payment
    out = {}
    if k["kind"] == "DEPOSIT_APPLY":
        r = receipt({"acc_no": k["from_acc"], "amount": float(k["amount"]), "method": "DEPOSIT", "reference": k["case_no"], "note": f"deposit applied ({k['case_no']})",
                     "channel": "INTERNAL", "resolution": "CASE"}, by)
        return {"receipt_no": r["receipt_no"]}
    with db.connect() as c:
        c.execute("""UPDATE cis_payments SET status='REVERSED', reversed_by=%s, reversed_at=now(), reversal_reason=%s, transferred_to=%s, case_no=%s
                     WHERE receipt_no=%s AND status='POSTED'""",
                  (by, f"{k['case_no']} {REASONS[k['reason_code']][1]}", k["to_acc"], k["case_no"], p["receipt_no"]))
    out["reversed"] = p["receipt_no"]
    if k["kind"] == "REALLOCATION":
        r = receipt({"acc_no": k["to_acc"], "amount": float(p["amount"]), "method": p["method"], "reference": p["reference"] if p["method"] != "CASH" else None,
                     "payer": p["payer"], "phone": p["phone"], "paid_at": p["paid_at"], "note": f"re-allocated from {p['receipt_no']} ({p['acc_no']}) by {k['case_no']}",
                     "upid": p["upid"], "channel": p["channel"], "resolution": "REALLOCATION", "case_no": k["case_no"], "_system": True}, by)
        out["receipt_no"] = r["receipt_no"]
        after_payment(k["to_acc"], by)
    if p["acc_no"]:
        after_payment(p["acc_no"], by)      # penalties, disconnection eligibility and reconnection are re-worked
    _notify_case(k, p, out)
    return out


def _notify_case(k, p, out):
    with db.connect() as c:
        for acc, msg in (
            (k["from_acc"], f"NAIVAWASCO: payment {p['receipt_no']} of KES {float(p['amount']):,.0f} has been "
                            + (f"moved from your account {k['from_acc']} to {mask_acc(k['to_acc'])}" if k["kind"] == "REALLOCATION" else f"reversed on account {k['from_acc']}")
                            + f" (case {k['case_no']}). Not right? Call us or reply NOT ME."),
            (k["to_acc"], f"NAIVAWASCO: KES {float(p['amount']):,.0f} has been credited to your account {k['to_acc']} (case {k['case_no']}, receipt {out.get('receipt_no')})."),
        ):
            if not acc:
                continue
            a = c.execute("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (acc,)).fetchone()
            if a and a[0]:
                queue_sms(c, a[0], msg, acc, "money_case", "system")


def cases(kind: str = "", status: str = "", q: str = "", inbox_for: str = "") -> dict:
    w, a = ["TRUE"], []
    if kind:
        w.append("k.kind=%s"); a.append(kind)
    if status == "OPEN":
        w.append("k.status IN ('AWAITING_CONSENT','PENDING','BLOCKED')")
    elif status:
        w.append("k.status=%s"); a.append(status)
    if q:
        w.append("(k.case_no ILIKE %s OR k.receipt_no ILIKE %s OR k.from_acc ILIKE %s OR k.to_acc ILIKE %s)"); a += [f"%{q}%"] * 4
    rows = db.fetch_all(f"""SELECT k.id, k.case_no, k.kind, k.reason_code, k.status, k.receipt_no, k.from_acc, k.to_acc, k.amount, k.consent, k.risk_score,
                                   k.rule_hits, k.level, k.created_by, k.created_at, k.decided_by, k.decided_at, k.note, k.sampled, k.evidence,
                                   f.name from_name, t.name to_name
                            FROM cis_money_cases k LEFT JOIN cis_accounts f ON f.acc_no=k.from_acc LEFT JOIN cis_accounts t ON t.acc_no=k.to_acc
                            WHERE {' AND '.join(w)} ORDER BY k.id DESC LIMIT 400""", a)
    if inbox_for:
        rows = [r for r in rows if r["status"] in ("PENDING", "BLOCKED") and r["created_by"].lower() != inbox_for.lower()
                and _has(inbox_for, *LEVEL_RIGHT.get(r["level"], ("payments", "approve")))]
    counts = db.fetch_all("SELECT kind, status, count(*) n, sum(amount) amount FROM cis_money_cases GROUP BY 1, 2")
    return {"rows": plain(rows), "counts": plain(counts), "reasons": {k: {"kind": v[0], "label": v[1], "evidence": v[2]} for k, v in REASONS.items()},
            "levels": LEVEL_LABEL}


def case_detail(cid) -> dict:
    from . import docs
    k = _case(cid)
    k.pop("consent_hash", None)
    k.pop("consent_token", None)
    rcpt = receipt_detail(k["receipt_no"]) if k["receipt_no"] else None
    return {"case": plain(k), "receipt": rcpt, "documents": docs.listing("MONEY_CASE", k["case_no"]),
            "reason": REASONS.get(k["reason_code"]), "level_label": LEVEL_LABEL.get(k["level"])}


def resend_consent(cid, by) -> dict:
    by = need_user(by)
    k = _case(cid)
    if k["status"] != "AWAITING_CONSENT":
        raise HTTPException(400, "Not waiting for the payer")
    if (k.get("consent_sends") or 1) >= CONSENT_MAX_SENDS:
        raise HTTPException(429, f"The payer has already been sent {CONSENT_MAX_SENDS} codes for this case: call them, or close the case and use evidence")
    code, h = _otp(k["payer_phone"])
    db.execute("""UPDATE cis_money_cases SET consent_hash=%s, consent_expires=now() + interval '48 hours', consent_tries=0,
                         consent_sends = coalesce(consent_sends,1) + 1 WHERE id=%s""", (h, k["id"]))
    with db.connect() as c:
        queue_sms(c, k["payer_phone"], f"NAIVAWASCO: code {code} confirms moving KES {float(k['amount']):,.0f} to A/C {mask_acc(k['to_acc'])} (case {k['case_no']})."
                  + _consent_link(k.get("consent_token")),
                  k["from_acc"], f"realloc_consent:{secrets.token_hex(3)}", by)
    out = {"ok": True}
    _dev(out, code)
    return out


# ------------------------------------------------------------------------------------------------ refunds
def refund_checks(body: dict, by: str) -> dict:
    """Before a refund request is saved: refund-to-source, beneficiary checks, cooling-off, offsets, AML and limits."""
    s = settings()
    acc = body.get("acc_no")
    reason = (body.get("reason") or "").upper()
    amt = float(body.get("amount") or 0)
    pay_to = phone254(body.get("pay_to")) if (body.get("method") or "MPESA").upper() == "MPESA" else (body.get("pay_to") or None)
    hits, hold = [], None
    source = None
    if acc:
        guard(by, [acc], "request this refund")
        last = db.fetch_one("SELECT phone FROM cis_payments WHERE acc_no=%s AND status='POSTED' AND amount > 0 AND phone IS NOT NULL ORDER BY id DESC LIMIT 1", (acc,))
        a = db.fetch_one("SELECT mobile, status, name FROM cis_accounts WHERE acc_no=%s", (acc,))
        source = phone254((last or {}).get("phone")) or phone254((a or {}).get("mobile"))
        known = {phone254(x) for x in [(a or {}).get("mobile")] + [r["phone"] for r in db.fetch_all(
            "SELECT DISTINCT phone FROM cis_payments WHERE acc_no=%s AND status='POSTED' AND phone IS NOT NULL", (acc,))] if phone254(x)}
        third = bool(pay_to) and (body.get("method") or "MPESA").upper() == "MPESA" and pay_to not in known
        if third:
            hits.append({"rule": "R13", "points": 40, "detail": f"pays {pay_to}, not a phone that paid this account"})
            if not (body.get("kyc_note") or "").strip():
                raise HTTPException(400, "The refund goes to someone other than the payer: record the ID check of the beneficiary (KYC note)")
        if pay_to:
            others = db.fetch_one("""SELECT count(DISTINCT acc_no) n FROM cis_refunds WHERE pay_to=%s AND acc_no IS DISTINCT FROM %s
                                     AND status IN ('REQUESTED','APPROVED','PAID') AND requested_at > now() - interval '180 days'""", (pay_to, acc))["n"]
            if others:
                hits.append({"rule": "R14", "points": 100, "detail": f"{pay_to} is the beneficiary of {others} other customer(s)' refunds"})
            if _digits(pay_to) in staff_phones():
                hits.append({"rule": "R15", "points": 100, "detail": f"{pay_to} belongs to staff member {staff_phones()[_digits(pay_to)]}"})
        recent = db.fetch_one("""SELECT max(posted_at) t FROM cis_money_cases WHERE status='POSTED' AND (from_acc=%s OR to_acc=%s)""", (acc, acc))["t"]
        if recent and recent > datetime.now().astimezone() - timedelta(hours=int(s["cooling_hours"])):
            hold = recent + timedelta(hours=int(s["cooling_hours"]))
            hits.append({"rule": "R16", "points": 30, "detail": f"a re-allocation / reversal was posted {recent:%d %b %H:%M}: held until {hold:%d %b %H:%M}"})
        ch = db.fetch_one("""SELECT max(at) t FROM cis_account_changes WHERE acc_no=%s AND field IN ('mobile','mobile2')""", (acc,))["t"]
        if ch and ch > datetime.now().astimezone() - timedelta(days=int(s["beneficiary_days"])):
            hold = max(hold or ch, ch + timedelta(days=int(s["beneficiary_days"])))
            hits.append({"rule": "R33", "points": 30, "detail": f"the mobile number changed on {ch:%d %b}: cooling-off"})
        grp = refdata.status((a or {}).get("status") or "").get("grp")
        if reason == "DEPOSIT" and grp not in ("CLOSED", "DORMANT") and not body.get("termination_id"):
            hits.append({"rule": "R17", "points": 100, "detail": "deposit refund on an account that is not closed (no final reading)"})
        lastpay = db.fetch_one("""SELECT max(d) d FROM (SELECT max(paid_at)::date d FROM cis_payments WHERE acc_no=%s AND amount > 0
                                  UNION ALL SELECT max(rcpt_date) FROM collections WHERE acc_no=%s) x""", (acc, acc))["d"]
        if lastpay and lastpay < date.today() - timedelta(days=30 * int(s["dormant_months"])):
            hits.append({"rule": "R18", "points": 25, "detail": f"no payment since {lastpay}"})
        if reason in ("OVERPAYMENT", "DOUBLE_PAYMENT"):
            avg = db.fetch_one("SELECT avg_bill FROM cis_collection_cases WHERE acc_no=%s", (acc,))
            ab = float((avg or {}).get("avg_bill") or 0)
            if ab and amt > float(s["overpay_multiple"]) * ab:
                hits.append({"rule": "R19", "points": 45, "detail": f"KES {amt:,.0f} is more than {s['overpay_multiple']} average bills: AML review"})
    third_party = any(h["rule"] == "R13" for h in hits)
    level = level_for(amt, s["refund_third_party_levels"] if third_party else s["refund_levels"])
    if any(h["rule"] == "R19" for h in hits):
        level = _bump(level)
    offsets = []
    if acc:
        a = db.fetch_one("SELECT id_no, mobile FROM cis_accounts WHERE acc_no=%s", (acc,))
        keys = [x for x in ((a or {}).get("id_no"), _digits((a or {}).get("mobile"))) if x and x not in ("-1", "0")]
        if keys:
            others = db.fetch_all("""SELECT acc_no FROM cis_accounts WHERE acc_no <> %s AND ((id_no IS NOT NULL AND id_no=%s)
                                     OR right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9)=%s)""", (acc, (a or {}).get("id_no") or "-", _digits((a or {}).get("mobile")) or "-"))
            bal = balances([o["acc_no"] for o in others]) if others else {}
            offsets = [{"acc_no": k, "owes": float(v["balance"])} for k, v in bal.items() if float(v["balance"]) > 0]
    return {"source_phone": source, "third_party": third_party, "hits": hits, "score": _score(hits), "level": level, "hold_until": hold, "offsets": offsets}


def refund_decide_checks(r: dict, action: str, by: str):
    """Approve: checker with the level's right, not linked. Release: a third person, after any hold."""
    guard(by, [r["acc_no"]], "act on this refund")
    if action == "approve":
        if (r["risk_score"] or 0) >= 100 and not _has(by, "integrity", "approve"):
            raise HTTPException(403, "Blocked by the integrity rules: internal audit must clear it first")
        lv = r["level"] or "SUPERVISOR"
        if lv != "SUPERVISOR" and not _has(by, *LEVEL_RIGHT[lv]):
            raise HTTPException(403, f"This refund needs the {LEVEL_LABEL.get(lv, lv).lower()}")
    if action == "paid":
        if by.lower() in ((r["requested_by"] or "").lower(), (r["approved_by"] or "").lower()):
            raise HTTPException(403, "Request, approval and release must be three different people")
        if r["hold_until"] and r["hold_until"] > datetime.now().astimezone():
            raise HTTPException(400, f"Cooling-off: the refund can be released after {r['hold_until']:%d %b %Y %H:%M}")


# ------------------------------------------------------------------------------------------------ detection sweep
def scan() -> dict:
    """The periodic sweep (also run on demand): each finding is an event, raised once."""
    s = settings()
    found: dict = {}

    def add(rule, n=1):
        found[rule] = found.get(rule, 0) + n
    chain = verify_chain()
    if not chain["ok"]:
        add("R12")
    nums = sorted(int(r["n"]) for r in db.fetch_all(
        "SELECT substring(receipt_no from '-([0-9]+)$') n FROM cis_payments WHERE receipt_no ~ %s", (f"^RC{date.today().year}-[0-9]+$",)))
    if nums:
        miss = sorted(set(range(nums[0], nums[-1] + 1)) - set(nums))
        if nums[0] > 1:
            miss = list(range(1, nums[0])) + miss
        for m in miss[:50]:
            raise_event("R11", "receipt_series", f"RC{date.today().year}-{m:05d}", 90, f"receipt number RC{date.today().year}-{m:05d} is missing from the ledger")
        add("R11", len(miss))
    for r in db.fetch_all("""SELECT a.receipt_no, a.acc_no, b.receipt_no dup, a.amount FROM cis_payments a JOIN cis_payments b ON b.acc_no=a.acc_no AND b.id > a.id
                             AND b.amount=a.amount AND b.status='POSTED' AND a.status='POSTED' AND a.amount > 0
                             AND right(regexp_replace(coalesce(b.phone,''),'\\D','','g'),9)=right(regexp_replace(coalesce(a.phone,''),'\\D','','g'),9) AND coalesce(a.phone,'') <> ''
                             AND b.paid_at BETWEEN a.paid_at AND a.paid_at + interval '10 minutes'"""):
        raise_event("R39", "receipt", r["dup"], 35, f"{r['dup']} repeats {r['receipt_no']} (KES {float(r['amount']):,.0f}) within 10 minutes: offer a refund", r["acc_no"])
        add("R39")
    for r in db.fetch_all("""SELECT exc_no, amount, reason, created_at FROM cis_payment_exceptions WHERE status IN ('OPEN','PROPOSED')
                             AND created_at < now() - make_interval(days => %s)""", (int(s["suspense_days"]),)):
        raise_event("R32", "suspense", r["exc_no"], 30, f"KES {float(r['amount']):,.0f} in suspense since {r['created_at']:%d %b %Y} ({r['reason'].lower()})")
        add("R32")
    acts = db.fetch_all("""SELECT created_by u, count(*) n FROM cis_money_cases WHERE kind IN ('REVERSAL','REALLOCATION') AND created_at > now() - interval '30 days' GROUP BY 1""")
    if len(acts) >= 2:
        for r in acts:
            peers = [x["n"] for x in acts if x["u"] != r["u"]]
            avg = sum(peers) / len(peers) if peers else 0
            if avg and r["n"] > float(s["peer_multiple"]) * avg and r["n"] >= 3:
                raise_event("R09", "user", f"{r['u']}:{date.today():%Y-%m}", 40, f"{r['n']} corrections in 30 days vs peer average {avg:.1f}", None, r["u"])
                add("R09")
    for r in db.fetch_all("""SELECT a.case_no, a.from_acc, a.to_acc, b.case_no nxt, b.to_acc c FROM cis_money_cases a JOIN cis_money_cases b ON b.from_acc=a.to_acc
                             AND b.kind='REALLOCATION' AND b.created_at BETWEEN a.created_at AND a.created_at + interval '30 days'
                             WHERE a.kind='REALLOCATION' AND a.status='POSTED'"""):
        raise_event("R40", "money_case", r["nxt"], 60, f"{r['from_acc']} → {r['to_acc']} ({r['case_no']}) → {r['c']} ({r['nxt']})", r["to_acc"])
        add("R40")
    for r in db.fetch_all("""SELECT decided_by u, count(*) n, avg((x->>'seconds')::numeric) secs,
                                    count(*) FILTER (WHERE (x->>'approve')::boolean) approved
                             FROM cis_money_cases, jsonb_array_elements(approvals) x WHERE decided_at > now() - interval '30 days' GROUP BY 1"""):
        if r["n"] >= 5 and r["approved"] == r["n"] and float(r["secs"] or 0) < float(s["rubber_stamp_seconds"]):
            raise_event("R25", "user", f"{r['u']}:{date.today():%Y-%m}", 45, f"{r['n']} approvals, all approved, average {float(r['secs']):.0f} s after the case was ready", None, r["u"])
            add("R25")
    oh = s["office_hours"]
    for r in db.fetch_all("""SELECT created_by, created_at::date d, count(*) n, sum(total) t FROM cis_adjustments WHERE created_at > now() - interval '30 days'
                             AND created_by NOT IN ('system') AND category NOT IN ('GUARANTEE','ESTIMATE_REVERSAL','WAIVER') AND related_ref IS DISTINCT FROM 'AUTO'
                             AND (extract(hour from created_at) < %s OR extract(hour from created_at) >= %s OR extract(isodow from created_at) >= 6)
                             GROUP BY 1, 2""", (oh[0], oh[1])):
        raise_event("R23", "user", f"{r['created_by']}:{r['d']}", 20, f"{r['n']} adjustment(s), KES {float(r['t']):,.0f}, raised by {r['created_by']} out of hours on {r['d']:%a %d %b}", None, r["created_by"])
        add("R23")
    tot = db.fetch_one("SELECT count(*) n FROM cis_adjustments WHERE category IN ('LEAK_WAIVER','PENALTY','WAIVER') AND kind='CREDIT' AND created_at > now() - interval '90 days'")["n"]
    for r in db.fetch_all("""SELECT created_by u, count(*) n FROM cis_adjustments WHERE category IN ('LEAK_WAIVER','PENALTY','WAIVER') AND kind='CREDIT'
                             AND created_at > now() - interval '90 days' GROUP BY 1"""):
        if tot >= 5 and r["n"] / tot > 0.5:
            raise_event("R26", "user", f"{r['u']}:waivers:{date.today():%Y-%m}", 35, f"{r['n']} of {tot} waivers in 90 days raised by {r['u']}", None, r["u"])
            add("R26")
    for r in db.fetch_all("""SELECT session_no, cashier, declared, verified_at FROM cis_till_sessions WHERE status='VERIFIED'
                             AND verified_at < now() - make_interval(hours => %s)""", (int(s["till"]["unbanked_hours"]),)):
        raise_event("R31", "till", r["session_no"], 50, f"{r['session_no']} ({r['cashier']}): KES {float(r['declared'] or 0):,.0f} not banked since {r['verified_at']:%d %b %H:%M}", None, r["cashier"])
        add("R31")
    for r in db.fetch_all("SELECT ref, acc_no, created_at FROM crm_api.tickets WHERE category='BIL-NOTREFL' AND status NOT IN ('RESOLVED','CLOSED','CANCELLED')"):
        a = db.fetch_one("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (r["acc_no"],))
        ph = _digits((a or {}).get("mobile"))
        cand = db.fetch_one("""SELECT exc_no, amount FROM cis_payment_exceptions WHERE status IN ('OPEN','PROPOSED') AND (bill_ref ILIKE %s OR
                               (%s <> '' AND right(regexp_replace(coalesce(phone,''),'\\D','','g'),9)=%s)) ORDER BY id DESC LIMIT 1""",
                            (f"%{(r['acc_no'] or '')[-5:]}%", ph, ph))
        raise_event("R30", "ticket", r["ref"], 30, f"CRM {r['ref']}: customer says paid but not reflected" + (f" — likely suspense item {cand['exc_no']} (KES {float(cand['amount']):,.0f})" if cand else " — no matching suspense item"), r["acc_no"])
        add("R30")
    for r in db.fetch_all("""SELECT l.username, count(*) n FROM sys_audit l JOIN sys_users u ON u.username=l.username WHERE (u.vendor OR u.expires_at IS NOT NULL)
                             AND l.module IN ('payments','refunds','adjustments','cis_invoices') AND l.at > now() - interval '7 days' GROUP BY 1"""):
        raise_event("R34", "user", f"{r['username']}:{date.today()}", 50, f"temporary / vendor account {r['username']} used financial screens {r['n']} times this week", None, r["username"])
        add("R34")
    dq = db.fetch_one("""SELECT count(*) FILTER (WHERE name ~ '[0-9]{4,}') digits, count(*) FILTER (WHERE id_no IN ('-1','0')) bad_id FROM cis_accounts""")
    if dq["digits"] or dq["bad_id"]:
        raise_event("R37", "data_quality", f"dq:{date.today():%Y-%m}", 10, f"{dq['digits']} account names contain numbers; {dq['bad_id']} ID numbers are -1/0")
    add("links", detect_links())
    anchor()
    return {"found": found, "chain": {k: chain[k] for k in ("ok", "receipts", "forks", "unhashed")}}
