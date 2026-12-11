"""Revenue assurance (v4.3): continuous reconciliation, the cash office, the communications hub, the deposit
register, service-guarantee credits, the revenue integrity cockpit and identity & access governance."""
import base64
import csv
import hashlib
import io
import json
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import db
from .common import audit, need_user, next_ref, not_same, plain
from .integrity import LEVEL_LABEL, _has, ingest, raise_event, settings, verify_chain
from .messaging import queue_sms

# ------------------------------------------------------------------------------------------------ reconciliation
COLS = {"txn": ("receipt no", "receipt no.", "transid", "trans id", "transaction id", "txn id", "reference", "bank reference", "ref"),
        "time": ("completion time", "trans time", "date", "value date", "transaction date", "time"),
        "amount": ("paid in", "amount", "credit", "trans amount", "transamount"),
        "phone": ("msisdn", "phone", "other party info", "mobile"),
        "name": ("name", "payer", "payer name", "first name"),
        "ref": ("a/c no.", "a/c no", "account", "billrefnumber", "bill ref", "account no", "narrative", "details")}


def _pick(header: list, key: str):
    h = [x.strip().lower() for x in header]
    for c in COLS[key]:
        if c in h:
            return h.index(c)
    return None


def _when(v: str):
    v = (v or "").strip()
    for f in ("%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y%m%d%H%M%S", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(v, f)
        except ValueError:
            continue
    return None


def import_statement(body: dict, by) -> dict:
    """The only file route: an unmodified channel or bank statement, with the uploader's control totals. Staged, never
    posted; a second person approves before matching. The same file (hash) or transaction can never be imported twice."""
    by = need_user(by)
    channel = (body.get("channel") or "MPESA").upper()
    raw = body.get("content") or ""
    data = base64.b64decode(raw.split(",", 1)[1] if raw.startswith("data:") else raw) if not body.get("text") else body["text"].encode()
    fh = hashlib.sha256(data).hexdigest()
    if db.fetch_one("SELECT import_no FROM cis_statement_imports WHERE file_hash=%s", (fh,)):
        raise HTTPException(400, "This exact file has already been imported")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
    hi = next((i for i, r in enumerate(rows[:15]) if _pick(r, "txn") is not None and _pick(r, "amount") is not None), None)
    if hi is None:
        raise HTTPException(400, "Not a statement this system knows: it needs a transaction / receipt number column and an amount (paid in / credit) column")
    head = rows[hi]
    ix = {k: _pick(head, k) for k in COLS}
    lines = []
    for r in rows[hi + 1:]:
        if not r or len(r) <= max(v for v in ix.values() if v is not None):
            continue
        txn = (r[ix["txn"]] or "").strip().upper()
        try:
            amt = float((r[ix["amount"]] or "0").replace(",", "").strip() or 0)
        except ValueError:
            continue
        if not txn or amt <= 0:
            continue
        lines.append({"txn": txn, "amount": amt, "time": _when(r[ix["time"]]) if ix["time"] is not None else None,
                      "phone": (r[ix["phone"]].split("-")[0].strip() if ix["phone"] is not None else None),
                      "name": (r[ix["name"]].strip() if ix["name"] is not None else (r[ix["phone"]].split("-", 1)[1].strip() if ix["phone"] is not None and "-" in r[ix["phone"]] else None)),
                      "ref": r[ix["ref"]].strip() if ix["ref"] is not None else None})
    total = round(sum(x["amount"] for x in lines), 2)
    dl, dt = body.get("declared_lines"), body.get("declared_total")
    if dl in (None, "") or dt in (None, ""):
        raise HTTPException(400, "Enter the control totals: number of credit lines and their total, as printed on the statement")
    if int(dl) != len(lines) or abs(float(dt) - total) > 0.5:
        raise_event("R21", "statement", fh[:16], 40, f"control totals {dl} / {float(dt):,.2f} vs file {len(lines)} / {total:,.2f}", None, by)
        raise HTTPException(400, f"Control totals do not match the file: you entered {dl} lines / KES {float(dt):,.2f}; the file has {len(lines)} / KES {total:,.2f}")
    times = [x["time"] for x in lines if x["time"]]
    with db.connect() as c:
        no = next_ref(c, "ST")
        iid = c.execute("""INSERT INTO cis_statement_imports (import_no, channel, file_name, file_hash, lines, total, declared_lines, declared_total,
                               period_from, period_to, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, channel, body.get("file_name"), fh, len(lines), total, int(dl), float(dt), min(times) if times else None,
                         max(times) if times else None, by)).fetchone()[0]
        dup = 0
        for x in lines:
            r = c.execute("""INSERT INTO cis_statement_lines (import_id, channel, txn_id, txn_time, amount, payer, phone, bill_ref) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                             ON CONFLICT (channel, txn_id) DO NOTHING RETURNING id""",
                          (iid, channel, x["txn"], x["time"], x["amount"], x["name"], x["phone"], x["ref"])).fetchone()
            dup += 0 if r else 1
        audit("statement_import", no, "UPLOAD", {"lines": len(lines), "total": total, "already_imported_lines": dup}, by, c)
    return {"id": iid, "import_no": no, "lines": len(lines), "total": total, "already_imported_lines": dup, "status": "PENDING"}


def approve_import(iid: int, by) -> dict:
    """Second person: match each line to the ledger; recover missed callbacks; list breaks."""
    by = need_user(by)
    imp = db.fetch_one("SELECT * FROM cis_statement_imports WHERE id=%s", (iid,))
    if not imp or imp["status"] != "PENDING":
        raise HTTPException(400, "No import waiting for approval")
    not_same(imp["uploaded_by"], by, "uploaded this statement")
    stats = {"matched": 0, "recovered": 0, "suspense": 0, "amount_diff": 0}
    method = {"MPESA": "MPESA", "BANK": "BANK"}.get(imp["channel"], "EFT")
    for l in db.fetch_all("SELECT * FROM cis_statement_lines WHERE import_id=%s AND match_status='STAGED'", (iid,)):
        p = db.fetch_one("SELECT receipt_no, amount FROM cis_payments WHERE reference=%s AND method=%s ORDER BY id LIMIT 1", (l["txn_id"], method))
        e = None if p else db.fetch_one("SELECT exc_no, amount FROM cis_payment_exceptions WHERE trans_ref=%s", (l["txn_id"],))
        if p or e:
            amt = float((p or e)["amount"])
            st = "MATCHED" if abs(amt - float(l["amount"])) < 0.5 else "AMOUNT_DIFF"
            if st == "AMOUNT_DIFF":
                _break("AMOUNT_DIFF", imp["channel"], l["txn_id"], float(l["amount"]) - amt, f"statement KES {float(l['amount']):,.2f}, ledger KES {amt:,.2f}")
                stats["amount_diff"] += 1
            else:
                stats["matched"] += 1
            db.execute("UPDATE cis_statement_lines SET match_status=%s, receipt_no=%s, exception_no=%s WHERE id=%s",
                       (st, (p or {}).get("receipt_no"), (e or {}).get("exc_no"), l["id"]))
            continue
        r = ingest(imp["channel"], l["txn_id"], l["amount"], l["phone"], l["payer"], l["bill_ref"], l["txn_time"],
                   {"statement": imp["import_no"], "line": l["id"]}, source="RECONCILIATION")
        st = "RECOVERED" if r.get("status") == "POSTED" else "SUSPENSE"
        stats["recovered" if st == "RECOVERED" else "suspense"] += 1
        db.execute("UPDATE cis_statement_lines SET match_status=%s, receipt_no=%s, exception_no=%s WHERE id=%s",
                   (st, r.get("receipt_no"), r.get("exception_no"), l["id"]))
        _break("MISSED_CALLBACK", imp["channel"], l["txn_id"], float(l["amount"]),
               f"on the statement but not received by callback — {'posted' if st == 'RECOVERED' else 'sent to suspense'} by reconciliation", resolved=st == "RECOVERED")
    if imp["period_from"] and imp["period_to"]:
        orphans = db.fetch_all("""SELECT receipt_no, reference, amount FROM cis_payments p WHERE method=%s AND amount > 0 AND paid_at BETWEEN %s AND %s
                                  AND recovered IS FALSE AND reference IS NOT NULL
                                  AND NOT EXISTS (SELECT 1 FROM cis_statement_lines l WHERE l.channel=%s AND l.txn_id=p.reference)""",
                               (method, imp["period_from"], imp["period_to"], imp["channel"]))
        for o in orphans:
            _break("NOT_ON_STATEMENT", imp["channel"], o["reference"], float(o["amount"]), f"receipt {o['receipt_no']} has no matching statement line")
        stats["not_on_statement"] = len(orphans)
    db.execute("UPDATE cis_statement_imports SET status='APPROVED', approved_by=%s, approved_at=now(), stats=%s WHERE id=%s", (by, json.dumps(stats), iid))
    audit("statement_import", imp["import_no"], "APPROVE", stats, by)
    return {"ok": True, **stats}


def reject_import(iid: int, note: str, by) -> dict:
    by = need_user(by)
    imp = db.fetch_one("SELECT * FROM cis_statement_imports WHERE id=%s AND status='PENDING'", (iid,))
    if not imp:
        raise HTTPException(400, "No import waiting for approval")
    db.execute("UPDATE cis_statement_imports SET status='REJECTED', approved_by=%s, approved_at=now() WHERE id=%s", (by, iid))
    db.execute("UPDATE cis_statement_lines SET match_status='REJECTED', txn_id = txn_id || ':REJ' || %s WHERE import_id=%s AND match_status='STAGED'", (iid, iid))
    audit("statement_import", imp["import_no"], "REJECT", {"note": note}, by)
    return {"ok": True}


def _break(kind, channel, ref, amount, detail, resolved=False):
    db.execute("""INSERT INTO cis_recon_breaks (kind, channel, ref, amount, detail, status, resolved_by, resolved_at)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (kind, ref) DO NOTHING""",
               (kind, channel, ref, amount, detail, "RESOLVED" if resolved else "OPEN", "system" if resolved else None, datetime.now() if resolved else None))


def reconciliation() -> dict:
    imports = db.fetch_all("SELECT * FROM cis_statement_imports ORDER BY id DESC LIMIT 50")
    breaks = db.fetch_all("SELECT *, extract(epoch from now() - created_at)/86400 age_days FROM cis_recon_breaks ORDER BY status, id DESC LIMIT 300")
    by_ch = db.fetch_all("""SELECT channel, match_status, count(*) n, sum(amount) amount FROM cis_statement_lines GROUP BY 1, 2""")
    tills = db.fetch_all("""SELECT session_no, cashier, status, declared, banked_amount, deposit_slip, verified_at, banked_at FROM cis_till_sessions
                            WHERE status IN ('VERIFIED','BANKED') ORDER BY id DESC LIMIT 30""")
    return plain({"imports": imports, "breaks": breaks, "lines": by_ch, "tills": tills,
                  "open_breaks": sum(1 for b in breaks if b["status"] == "OPEN"),
                  "old_breaks": sum(1 for b in breaks if b["status"] == "OPEN" and float(b["age_days"]) > 2)})


def resolve_break(bid: int, note: str, by) -> dict:
    by = need_user(by)
    if not (note or "").strip():
        raise HTTPException(400, "Explain how the break was resolved")
    db.execute("UPDATE cis_recon_breaks SET status='RESOLVED', resolved_by=%s, resolved_at=now(), note=%s WHERE id=%s AND status='OPEN'", (by, note, bid))
    audit("recon_break", bid, "RESOLVE", {"note": note}, by)
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ cash office
DENOMS = [1000, 500, 200, 100, 50, 40, 20, 10, 5, 1]


def till_open(body: dict, by) -> dict:
    by = need_user(by)
    if db.fetch_one("SELECT 1 FROM cis_till_sessions WHERE lower(cashier)=lower(%s) AND status='OPEN'", (by,)):
        raise HTTPException(400, "You already have an open till session")
    with db.connect() as c:
        no = next_ref(c, "TS")
        sid = c.execute("INSERT INTO cis_till_sessions (session_no, cashier, branch, device, opening_float) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                        (no, by, body.get("branch") or "HQ", body.get("device"), float(body.get("opening_float") or 0))).fetchone()[0]
        audit("till", no, "OPEN", body, by, c)
    return {"id": sid, "session_no": no}


def _expected(sid: int) -> float:
    s = db.fetch_one("SELECT opening_float FROM cis_till_sessions WHERE id=%s", (sid,))
    cash = db.fetch_one("SELECT coalesce(sum(amount),0) s FROM cis_payments WHERE session_id=%s AND method='CASH' AND status='POSTED'", (sid,))["s"]
    return round(float(s["opening_float"]) + float(cash), 2)


def my_till(by) -> dict:
    """The cashier sees counts and the receipts — not the expected cash total (blind cash-up)."""
    t = db.fetch_one("SELECT * FROM cis_till_sessions WHERE lower(cashier)=lower(%s) ORDER BY id DESC LIMIT 1", (by,))
    rec = db.fetch_all("SELECT receipt_no, acc_no, amount, method, status, paid_at FROM cis_payments WHERE session_id=%s ORDER BY id DESC", (t["id"],)) if t else []
    if t and t["status"] == "OPEN":
        t = {k: v for k, v in t.items() if k not in ("expected", "variance")}
    return {"session": plain(t), "receipts": plain(rec), "denominations": DENOMS, "count": len(rec)}


def till_declare(body: dict, by) -> dict:
    by = need_user(by)
    t = db.fetch_one("SELECT * FROM cis_till_sessions WHERE lower(cashier)=lower(%s) AND status='OPEN'", (by,))
    if not t:
        raise HTTPException(400, "No open till session")
    den = {str(k): int(v or 0) for k, v in (body.get("denominations") or {}).items()}
    declared = round(sum(float(k) * n for k, n in den.items()), 2)
    db.execute("UPDATE cis_till_sessions SET status='DECLARED', declared=%s, denominations=%s, declared_at=now() WHERE id=%s", (declared, json.dumps(den), t["id"]))
    audit("till", t["session_no"], "DECLARE", {"declared": declared}, by)
    return {"ok": True, "declared": declared, "message": "Cash declared. A supervisor now verifies it against the system."}


def till_verify(sid: int, body: dict, by) -> dict:
    by = need_user(by)
    t = db.fetch_one("SELECT * FROM cis_till_sessions WHERE id=%s", (sid,))
    if not t or t["status"] != "DECLARED":
        raise HTTPException(400, "This session has not been declared")
    not_same(t["cashier"], by, "ran this till")
    exp = _expected(sid)
    var = round(float(t["declared"]) - exp, 2)
    tol = float(settings()["till"]["variance_tolerance"])
    if abs(var) > tol and not (body.get("reason") or "").strip():
        raise HTTPException(400, f"Over / short of KES {var:,.2f}: write the reason (it is posted to the cash variance account)")
    db.execute("""UPDATE cis_till_sessions SET status='VERIFIED', expected=%s, variance=%s, variance_reason=%s, verified_by=%s, verified_at=now() WHERE id=%s""",
               (exp, var, body.get("reason"), by, sid))
    if abs(var) > tol:
        raise_event("TILL", "till", t["session_no"], 40 if var < 0 else 20, f"{t['session_no']} ({t['cashier']}) {'short' if var < 0 else 'over'} by KES {abs(var):,.2f}", None, t["cashier"])
    audit("till", t["session_no"], "VERIFY", {"expected": exp, "variance": var}, by)
    return {"ok": True, "expected": exp, "declared": float(t["declared"]), "variance": var}


def till_bank(sid: int, body: dict, by) -> dict:
    by = need_user(by)
    t = db.fetch_one("SELECT * FROM cis_till_sessions WHERE id=%s", (sid,))
    if not t or t["status"] != "VERIFIED":
        raise HTTPException(400, "Only a verified session is banked")
    if not (body.get("deposit_slip") or "").strip():
        raise HTTPException(400, "Enter the bank deposit slip number")
    amt = float(body.get("amount") or 0)
    if abs(amt - (float(t["declared"]) - float(t["opening_float"]))) > 0.5:
        raise HTTPException(400, f"Bank the takings intact: KES {float(t['declared']) - float(t['opening_float']):,.2f} (declared less the float)")
    db.execute("UPDATE cis_till_sessions SET status='BANKED', deposit_slip=%s, banked_amount=%s, banked_by=%s, banked_at=now() WHERE id=%s",
               (body["deposit_slip"].strip(), amt, by, sid))
    audit("till", t["session_no"], "BANK", body, by)
    return {"ok": True}


def tills(status: str = "") -> list:
    w, a = ("status=%s", [status]) if status else ("TRUE", [])
    rows = db.fetch_all(f"SELECT * FROM cis_till_sessions WHERE {w} ORDER BY id DESC LIMIT 200", a)
    for r in rows:
        r["receipts"] = db.fetch_one("SELECT count(*) n FROM cis_payments WHERE session_id=%s", (r["id"],))["n"]
        if r["status"] == "OPEN":
            r.pop("expected", None)
    return plain(rows)


# ------------------------------------------------------------------------------------------------ communications hub
def comms_monitor() -> dict:
    st = db.fetch_all("SELECT status, count(*) n, min(created_at) oldest FROM cis_sms_outbox GROUP BY 1 ORDER BY 2 DESC")
    by_kind = db.fetch_all("""SELECT coalesce(kind,'other') kind, count(*) n, count(*) FILTER (WHERE status IN ('SENT','DELIVERED')) sent,
                                     count(*) FILTER (WHERE status='DEAD') dead FROM cis_sms_outbox WHERE created_at > now() - interval '30 days' GROUP BY 1 ORDER BY 2 DESC""")
    last7 = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE status IN ('SENT','DELIVERED')) ok,
                                   count(*) FILTER (WHERE status IN ('SENT','DELIVERED') AND sent_at <= created_at + interval '15 minutes') fast
                            FROM cis_sms_outbox WHERE created_at > now() - interval '7 days' AND status <> 'NOT_CONFIGURED'""")
    dupes = db.fetch_one("""SELECT coalesce(sum(n - 1),0) d FROM (SELECT count(*) n FROM cis_sms_outbox WHERE idem_key IS NULL
                            GROUP BY to_phone, message, created_at::date HAVING count(*) > 1) x""")["d"]
    dead = db.fetch_all("SELECT id, to_phone, kind, attempts, error, created_at FROM cis_sms_outbox WHERE status='DEAD' ORDER BY id DESC LIMIT 50")
    from .messaging import sms_configured
    return plain({"status": st, "by_kind": by_kind, "delivery_7d": last7, "legacy_duplicates": int(dupes), "dead": dead, "configured": sms_configured(),
                  "queue_depth": sum(r["n"] for r in st if r["status"] in ("QUEUED", "RETRYING", "NOT_CONFIGURED"))})


# ------------------------------------------------------------------------------------------------ v4.8 outbox & code desk
OTP_KINDS = ("otp", "crm_otp")
_CODE = __import__("re").compile(r"\b(\d{6})\b")


def outbox(phone: str = "", kind: str = "", status: str = "", limit: int = 200) -> list:
    """Every SMS the system has written (sent or waiting), newest first. One-time codes are masked here: they are read only through
    the code desk."""
    from .messaging import phone254
    w, a = ["TRUE"], []
    if phone:
        p = phone254(phone) or phone
        w.append("right(regexp_replace(to_phone,'\\D','','g'),9) = right(regexp_replace(%s,'\\D','','g'),9)"); a.append(p)
    if kind:
        w.append("kind=%s"); a.append(kind)
    if status:
        w.append("status=%s"); a.append(status)
    rows = plain(db.fetch_all(f"""SELECT id, to_phone, acc_no, kind, status, message, created_by, created_at, sent_at, attempts, error FROM cis_sms_outbox
                                  WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT %s""", (*a, min(limit, 1000))))
    for r in rows:
        if (r["kind"] or "") in OTP_KINDS:
            r["message"] = _CODE.sub("••••••", r["message"] or "")
    return rows


def codes(phone: str, by, ip: str | None = None) -> dict:
    """The code desk: a customer who cannot receive SMS (or before SMS is connected) calls from their number or comes to the counter;
    the agent searches THAT number and reads out the latest code. Only the latest unused, unexpired code is shown in full — any
    earlier code for the same purpose no longer works, so it is shown as replaced. Every look-up is in the audit trail."""
    from ..portal.security import desk_codes
    from .messaging import phone254, sms_configured
    by = need_user(by)
    p = phone254(phone)
    if not p:
        raise HTTPException(400, "Enter the customer's mobile number")
    out = []
    purpose = {"REGISTER": "verify the number (sign up / new password)", "LOGIN": "sign in on a new device", "LINK": "add an account to a profile"}
    for r in desk_codes(p):
        exp = r["expires_at"] < datetime.now(r["expires_at"].tzinfo)
        state = ("used" if r["used"] else "replaced by a newer code" if r["superseded"] else "locked (too many wrong tries)" if r["locked"]
                 else "expired" if exp else "valid")
        m = _CODE.search(r["message"] or "") if state == "valid" else None
        out.append({"id": r["id"], "purpose": purpose.get(r["purpose"], r["purpose"].lower()) + (f" — account {r['acc_no']}" if r["acc_no"] else ""),
                    "code": m.group(1) if m else None, "state": state, "created_at": r["created_at"], "expires_at": r["expires_at"],
                    "tries": r["attempts"], "sms": r["sms"]})
    for r in db.fetch_all("""SELECT id, message, status, created_at FROM cis_sms_outbox WHERE kind='crm_otp' AND right(regexp_replace(to_phone,'\\D','','g'),9) = right(%s,9)
                             AND created_at > now() - interval '15 minutes' ORDER BY id DESC LIMIT 2""", (p,)):
        m = _CODE.search(r["message"] or "")
        out.append({"id": r["id"], "purpose": "track a reported problem", "code": m.group(1) if m else None, "state": "valid" if m else "expired",
                    "created_at": r["created_at"], "expires_at": r["created_at"] + timedelta(minutes=10), "tries": None, "sms": r["status"]})
    audit("otp_desk", p, "LOOKUP", {"found": len(out), "shown": sum(1 for x in out if x["code"]), "ip": ip}, by)
    return plain({"phone": p, "sms_connected": sms_configured(), "codes": out})


def requeue(ids: list, by) -> dict:
    by = need_user(by)
    from .messaging import sms_configured
    n = db.execute("UPDATE cis_sms_outbox SET status=%s, attempts=0, next_attempt_at=now() WHERE id = ANY(%s) AND status IN ('DEAD','FAILED','NOT_CONFIGURED')",
                   ("QUEUED" if sms_configured() else "NOT_CONFIGURED", ids))
    audit("outbox", ",".join(map(str, ids[:20])), "REQUEUE", {"n": n}, by)
    return {"requeued": n}


# ------------------------------------------------------------------------------------------------ deposits
DEPOSIT_SQL = """
WITH legacy AS (SELECT acc_no, sum(amount) s FROM sales WHERE bill_type ILIKE 'deposit%%' GROUP BY 1),
here AS (SELECT i.acc_no, sum(l.amount) s FROM cis_invoice_lines l JOIN cis_invoices i ON i.id=l.invoice_id WHERE i.status <> 'CANCELLED' AND l.bill_type='DEPOSIT' GROUP BY 1),
ref AS (SELECT acc_no, sum(amount) s FROM cis_refunds WHERE reason='DEPOSIT' AND status IN ('APPROVED','PAID') GROUP BY 1),
app AS (SELECT acc_no, sum(amount) s FROM cis_payments WHERE method='DEPOSIT' AND status='POSTED' GROUP BY 1),
d AS (SELECT a.acc_no, coalesce(l.s,0) legacy, coalesce(h.s,0) billed, coalesce(r.s,0) refunded, coalesce(p.s,0) applied
      FROM cis_accounts a LEFT JOIN legacy l USING (acc_no) LEFT JOIN here h USING (acc_no) LEFT JOIN ref r USING (acc_no) LEFT JOIN app p USING (acc_no))
SELECT d.*, round(greatest(0, d.legacy + d.billed - d.refunded - d.applied), 2) held, a.name, a.status, a.category, a.zone, st.grp
FROM d JOIN cis_accounts a USING (acc_no) LEFT JOIN cfg_statuses st ON st.code=a.status
WHERE d.legacy + d.billed - d.refunded - d.applied > 0.5
"""


def deposits(cls: str = "", q: str = "", limit: int = 500) -> dict:
    """The deposit register: a ring-fenced liability, classified for the legacy clean-up."""
    rows = db.fetch_all(DEPOSIT_SQL)
    from .common import balances
    bal = balances([r["acc_no"] for r in rows]) if rows else {}
    last = {r["acc_no"]: r["d"] for r in db.fetch_all("""SELECT acc_no, max(d) d FROM (SELECT acc_no, max(rcpt_date) d FROM collections GROUP BY 1
                                                       UNION ALL SELECT acc_no, max(paid_at)::date FROM cis_payments GROUP BY 1) x GROUP BY 1""")}
    today = date.today()
    out, summ = [], {}
    for r in rows:
        b = float((bal.get(r["acc_no"]) or {}).get("balance") or 0)
        lp = last.get(r["acc_no"])
        if r["grp"] in ("CLOSED", "DORMANT"):
            if lp and lp < today - timedelta(days=365 * 5):
                c = "UNCLAIMED"           # dormant beyond the statutory period: tracing, then the Unclaimed Financial Assets Authority
            elif b > 0.5:
                c = "APPLY_TO_FINAL_BILL"
            else:
                c = "REFUND_DUE"
        elif r["grp"] == "DISCONNECTED":
            c = "DISCONNECTED_HOLD"
        else:
            c = "ACTIVE"
        x = summ.setdefault(c, {"class": c, "n": 0, "held": 0.0})
        x["n"] += 1
        x["held"] += float(r["held"])
        if (not cls or c == cls) and (not q or q.lower() in f"{r['acc_no']} {r['name']}".lower()):
            out.append({**plain(r), "class": c, "balance": b, "last_paid": lp, "legacy_only": float(r["billed"]) == 0})
    out.sort(key=lambda r: -float(r["held"]))
    total = sum(x["held"] for x in summ.values())
    return {"rows": plain(out[:limit]), "summary": sorted(summ.values(), key=lambda x: -x["held"]), "total": round(total, 2),
            "classes": {"ACTIVE": "Active customer: keep", "APPLY_TO_FINAL_BILL": "Closed and owing: apply to the final bill",
                        "REFUND_DUE": "Closed, nothing owed: refund to the verified payer", "DISCONNECTED_HOLD": "Disconnected: hold against arrears",
                        "UNCLAIMED": "Dormant 5+ years: trace, then report to UFAA"}}


# ------------------------------------------------------------------------------------------------ service guarantee credits
def guarantee_candidates() -> dict:
    s = settings()["guarantee"]
    done = {(r["rule"], r["event_ref"]) for r in db.fetch_all("SELECT rule, event_ref FROM cis_guarantee_runs WHERE status <> 'REJECTED'")}
    out = []
    for o in db.fetch_all("""SELECT ref, zones, cause, starts_at, coalesce(restored_at, now()) ended, status,
                                    extract(epoch from coalesce(restored_at, now()) - starts_at)/3600 hours FROM crm_api.outages_history
                             WHERE kind <> 'PLANNED' ORDER BY starts_at DESC LIMIT 100"""):
        if float(o["hours"]) >= float(s["outage_hours"]) and ("OUTAGE", o["ref"]) not in done:
            n = db.fetch_one("""SELECT count(*) n FROM cis_accounts a JOIN cfg_statuses st ON st.code=a.status WHERE a.zone = ANY(%s) AND st.grp='ACTIVE'""",
                             (o["zones"],))["n"]
            out.append({"rule": "OUTAGE", "event_ref": o["ref"], "description": f"Supply interruption {o['ref']} ({', '.join(o['zones'])}) lasted {float(o['hours']):.0f} h"
                        + (" — still running" if o["status"] == "ACTIVE" else ""), "accounts": n, "amount_each": float(s["outage_credit"]),
                        "total": n * float(s["outage_credit"]), "ongoing": o["status"] == "ACTIVE"})
    m = date.today().replace(day=1)
    br = db.fetch_all("SELECT ref, acc_no FROM crm_api.sla_breaches WHERE created_at >= %s", (m - timedelta(days=31),))
    if br and ("SLA", f"SLA:{m:%Y-%m}") not in done:
        out.append({"rule": "SLA", "event_ref": f"SLA:{m:%Y-%m}", "description": f"{len(br)} complaint(s) not resolved within the charter time ({m:%b %Y})",
                    "accounts": len({b['acc_no'] for b in br}), "amount_each": float(s["sla_credit"]), "total": len({b['acc_no'] for b in br}) * float(s["sla_credit"])})
    runs = db.fetch_all("SELECT id, run_no, rule, event_ref, description, accounts, amount_each, total, status, created_by, approved_by, posted, created_at FROM cis_guarantee_runs ORDER BY id DESC LIMIT 50")
    spent = db.fetch_one("SELECT coalesce(sum(total),0) s FROM cis_guarantee_runs WHERE status='POSTED' AND approved_at >= date_trunc('month', now())")["s"]
    return plain({"candidates": out, "runs": runs, "budget": s["monthly_budget"], "spent_month": float(spent), "rules": s})


def guarantee_propose(body: dict, by) -> dict:
    by = need_user(by)
    rule, ref = body.get("rule"), body.get("event_ref")
    cand = next((c for c in guarantee_candidates()["candidates"] if c["rule"] == rule and c["event_ref"] == ref), None)
    if not cand:
        raise HTTPException(400, "Not an eligible event (or already proposed)")
    if cand.get("ongoing"):
        raise HTTPException(400, "The interruption is still running: propose the credit once supply is restored")
    if rule == "OUTAGE":
        zones = db.fetch_one("SELECT zones FROM crm_api.outages_history WHERE ref=%s", (ref,))["zones"]
        accs = [r["acc_no"] for r in db.fetch_all("""SELECT a.acc_no FROM cis_accounts a JOIN cfg_statuses st ON st.code=a.status
                                                     WHERE a.zone = ANY(%s) AND st.grp='ACTIVE' ORDER BY 1""", (zones,))]
    else:
        m = date.today().replace(day=1)
        accs = sorted({r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM crm_api.sla_breaches WHERE created_at >= %s", (m - timedelta(days=31),))})
    with db.connect() as c:
        no = next_ref(c, "GC")
        gid = c.execute("""INSERT INTO cis_guarantee_runs (run_no, rule, event_ref, description, accounts, amount_each, total, detail, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, rule, ref, cand["description"], len(accs), cand["amount_each"], len(accs) * cand["amount_each"], json.dumps(accs), by)).fetchone()[0]
        audit("guarantee_run", no, "PROPOSE", {"accounts": len(accs), "total": len(accs) * cand["amount_each"]}, by, c)
    return {"id": gid, "run_no": no, "accounts": len(accs), "total": len(accs) * cand["amount_each"]}


def guarantee_decide(gid: int, approve: bool, by) -> dict:
    """A finance manager approves; each customer gets a credit note (category GUARANTEE) and an SMS."""
    from .adjustments import _post, create
    by = need_user(by)
    g = db.fetch_one("SELECT * FROM cis_guarantee_runs WHERE id=%s", (gid,))
    if not g or g["status"] != "PROPOSED":
        raise HTTPException(400, "No proposed run with that number")
    not_same(g["created_by"], by, "proposed this run")
    if not approve:
        db.execute("UPDATE cis_guarantee_runs SET status='REJECTED', approved_by=%s, approved_at=now() WHERE id=%s", (by, gid))
        return {"status": "REJECTED"}
    if not _has(by, "revenue_l2", "approve"):
        raise HTTPException(403, "A finance manager approves guarantee credits")
    s = settings()["guarantee"]
    spent = db.fetch_one("SELECT coalesce(sum(total),0) s FROM cis_guarantee_runs WHERE status='POSTED' AND approved_at >= date_trunc('month', now())")["s"]
    if float(spent) + float(g["total"]) > float(s["monthly_budget"]):
        raise HTTPException(400, f"Over the monthly guarantee budget (KES {float(s['monthly_budget']):,.0f}; KES {float(spent):,.0f} used)")
    posted = 0
    for acc in g["detail"] or []:
        try:
            r = create({"acc_no": acc, "kind": "CREDIT", "category": "GUARANTEE", "related_ref": g["run_no"],
                        "particulars": f"Service guarantee credit {g['run_no']}: {g['description']}",
                        "lines": [{"bill_type": "MISCELLANEOUS", "mode": "AMOUNT", "qty": 1, "rate": float(g["amount_each"]), "description": "Service guarantee credit"}]},
                       g["created_by"])
            h = db.fetch_one("SELECT * FROM cis_adjustments WHERE id=%s", (r["id"],))
            _post(h, 1, f"guarantee run {g['run_no']} approved", by, [g["created_by"], by])
            posted += 1
        except HTTPException:
            continue
    with db.connect() as c:
        for a in db.fetch_all("SELECT acc_no, mobile FROM cis_accounts WHERE acc_no = ANY(%s) AND mobile IS NOT NULL", (g["detail"] or [],)):
            queue_sms(c, a["mobile"], f"NAIVAWASCO: we are sorry for {g['description'].split(':')[0].lower()}. KES {float(g['amount_each']):,.0f} has been credited to "
                                      f"account {a['acc_no']} under our customer service charter ({g['run_no']}).", a["acc_no"], "guarantee", by)
    db.execute("UPDATE cis_guarantee_runs SET status='POSTED', approved_by=%s, approved_at=now(), posted=%s WHERE id=%s", (by, posted, gid))
    audit("guarantee_run", g["run_no"], "POSTED", {"posted": posted}, by)
    return {"status": "POSTED", "posted": posted}


# ------------------------------------------------------------------------------------------------ identity & access
def sod_conflicts(rights: dict) -> list:
    """v4.19: the rules are data (Settings → Segregation of duties, app.approvals.sod); the names of the rules broken."""
    from ..approvals import sod
    return [c["name"] for c in sod.conflicts(rights)]


def sod_report() -> dict:
    out = []
    for p in db.fetch_all("SELECT id, name, rights, (SELECT count(*) FROM sys_users u WHERE u.profile_id=p.id AND u.active) users FROM sys_profiles p"):
        r = p["rights"] if isinstance(p["rights"], dict) else json.loads(p["rights"] or "{}")
        c = sod_conflicts(r)
        if c and p["name"] != "Administrator":
            out.append({"profile": p["name"], "users": p["users"], "conflicts": c})
    from ..approvals import sod
    return {"profiles": out, "rules": [r["name"] for r in sod.rules(active_only=True)]}


def start_review(cycle: str, by) -> dict:
    by = need_user(by)
    cycle = cycle or f"{date.today().year}-Q{(date.today().month - 1) // 3 + 1}"
    for u in db.fetch_all("""SELECT u.username, p.name profile, p.rights, u.last_login FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id WHERE u.active"""):
        r = u["rights"] if isinstance(u["rights"], dict) else json.loads(u["rights"] or "{}")
        db.execute("""INSERT INTO sys_access_reviews (cycle, username, profile, rights, sod_conflicts, last_login) VALUES (%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (cycle, username) DO NOTHING""", (cycle, u["username"], u["profile"], json.dumps(r), json.dumps(sod_conflicts(r)), u["last_login"]))
    n = db.fetch_one("SELECT count(*) n FROM sys_access_reviews WHERE cycle=%s", (cycle,))["n"]
    audit("access_review", cycle, "START", {"users": n}, by)
    return {"cycle": cycle, "users": n}


def reviews(cycle: str = "") -> dict:
    cyc = cycle or (db.fetch_one("SELECT cycle FROM sys_access_reviews ORDER BY id DESC LIMIT 1") or {}).get("cycle")
    rows = db.fetch_all("SELECT id, cycle, username, profile, sod_conflicts, last_login, decision, reviewer, decided_at, note FROM sys_access_reviews WHERE cycle=%s ORDER BY username", (cyc,)) if cyc else []
    users = db.fetch_all("SELECT username, full_name, vendor, expires_at, last_login, active FROM sys_users WHERE vendor OR expires_at IS NOT NULL ORDER BY username")
    return plain({"cycle": cyc, "rows": rows, "cycles": [r["cycle"] for r in db.fetch_all("SELECT DISTINCT cycle FROM sys_access_reviews ORDER BY 1 DESC")],
                  "temporary": users, "sod": sod_report()})


def review_decide(rid: int, body: dict, by) -> dict:
    by = need_user(by)
    r = db.fetch_one("SELECT * FROM sys_access_reviews WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Not found")
    if r["username"].lower() == by.lower():
        raise HTTPException(403, "You cannot recertify your own access")
    d = (body.get("decision") or "").upper()
    if d not in ("KEEP", "REVOKE"):
        raise HTTPException(400, "Keep or revoke")
    db.execute("UPDATE sys_access_reviews SET decision=%s, reviewer=%s, decided_at=now(), note=%s WHERE id=%s", (d, by, body.get("note"), rid))
    if d == "REVOKE":
        db.execute("UPDATE sys_users SET active=FALSE WHERE username=%s", (r["username"],))
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=(SELECT id FROM sys_users WHERE username=%s)", (r["username"],))
    audit("access_review", f"{r['cycle']}:{r['username']}", d, {"note": body.get("note")}, by)
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ cockpit
def cockpit() -> dict:
    today = date.today()
    coll = db.fetch_all("""SELECT coalesce(channel, method) channel, count(*) n, sum(amount) s FROM cis_payments WHERE status='POSTED' AND amount > 0
                           AND paid_at::date = current_date GROUP BY 1 ORDER BY 3 DESC""")
    p30 = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE received_by='M-PESA' AND coalesce(resolution,'ACCOUNT') <> 'REALLOCATION') stp, coalesce(sum(amount),0) total,
                                 count(*) FILTER (WHERE resolution='REALLOCATION') moved, count(*) FILTER (WHERE status='REVERSED') reversed
                          FROM cis_payments WHERE amount > 0 AND paid_at > now() - interval '30 days'""")
    inbox = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE status='POSTED') posted, count(*) FILTER (WHERE status='SUSPENSE') suspense,
                                   count(*) FILTER (WHERE source='RECONCILIATION') recovered, max(received_at) last FROM cis_payment_inbox WHERE received_at > now() - interval '30 days'""")
    susp = db.fetch_one("""SELECT coalesce(sum(amount),0) s, coalesce(sum(amount) FILTER (WHERE created_at < now() - interval '7 days'),0) old, count(*) n
                           FROM cis_payment_exceptions WHERE status IN ('OPEN','PROPOSED')""")
    month_coll = db.fetch_one("""SELECT coalesce(sum(amount),0) s FROM (SELECT amount FROM cis_payments WHERE status='POSTED' AND amount > 0 AND paid_at > now() - interval '30 days'
                                 UNION ALL SELECT amount FROM collections WHERE origin='FILE' AND rcpt_date > current_date - 30) x""")["s"]
    ageing = db.fetch_all("""SELECT CASE WHEN age <= 2 THEN '0-2' WHEN age <= 7 THEN '3-7' WHEN age <= 30 THEN '8-30' WHEN age <= 90 THEN '31-90' ELSE '90+' END b,
                                    count(*) n, sum(amount) s FROM (SELECT amount, extract(epoch from now() - created_at)/86400 age FROM cis_payment_exceptions
                                    WHERE status IN ('OPEN','PROPOSED')) x GROUP BY 1""")
    cases = db.fetch_one("""SELECT count(*) FILTER (WHERE status IN ('AWAITING_CONSENT','PENDING','BLOCKED')) open,
                                   count(*) FILTER (WHERE status='BLOCKED') blocked, count(*) FILTER (WHERE status='AWAITING_CONSENT') consent,
                                   count(*) FILTER (WHERE status='POSTED' AND decided_at <= created_at + interval '2 days') in_sla,
                                   count(*) FILTER (WHERE status IN ('POSTED','REJECTED')) decided FROM cis_money_cases""")
    refunds = db.fetch_one("""SELECT count(*) FILTER (WHERE status IN ('REQUESTED','APPROVED')) open, coalesce(sum(amount) FILTER (WHERE status IN ('REQUESTED','APPROVED')),0) open_amt,
                                     avg(extract(epoch from paid_at - requested_at)/86400) FILTER (WHERE status='PAID') cycle_days FROM cis_refunds""")
    risk = db.fetch_all("SELECT rule, count(*) n, max(score) top FROM cis_risk_events WHERE status='OPEN' GROUP BY 1 ORDER BY 3 DESC, 2 DESC")
    breaks = db.fetch_one("""SELECT count(*) FILTER (WHERE status='OPEN') open, count(*) FILTER (WHERE status='OPEN' AND created_at < now() - interval '2 days') old,
                                    coalesce(sum(amount) FILTER (WHERE status='OPEN'),0) amount FROM cis_recon_breaks""")
    tills = db.fetch_one("""SELECT count(*) FILTER (WHERE status='OPEN') open, count(*) FILTER (WHERE status='DECLARED') to_verify,
                                   count(*) FILTER (WHERE status='VERIFIED') unbanked, coalesce(sum(variance) FILTER (WHERE verified_at > now() - interval '30 days'),0) variance
                            FROM cis_till_sessions""")
    dep = deposits(limit=0)
    comms = comms_monitor()
    chain = verify_chain()
    cons = db.fetch_one("SELECT last_id FROM integration.offsets WHERE consumer='collections'")
    lag = db.fetch_one("SELECT coalesce(max(id),0) m FROM integration.events")["m"] - ((cons or {}).get("last_id") or 0)
    n = int(p30["n"] or 0)
    return plain({
        "kpis": {
            "collections_today": sum(float(r["s"]) for r in coll), "stp_rate": round(100 * p30["stp"] / n, 1) if n else None,
            "reallocation_rate": round(100 * p30["moved"] / n, 2) if n else None, "reversal_rate": round(100 * p30["reversed"] / n, 2) if n else None,
            "suspense": float(susp["s"]), "suspense_old_pct": round(100 * float(susp["old"]) / float(month_coll), 2) if float(month_coll) else None,
            "recon_breaks_old": breaks["old"], "refund_cycle_days": round(float(refunds["cycle_days"]), 1) if refunds["cycle_days"] is not None else None,
            "deposit_liability": dep["total"], "delivery_rate": round(100 * comms["delivery_7d"]["ok"] / comms["delivery_7d"]["n"], 1) if comms["delivery_7d"]["n"] else None,
            "cases_in_sla": round(100 * cases["in_sla"] / cases["decided"], 1) if cases["decided"] else None,
            "risk_open": sum(r["n"] for r in risk), "chain_ok": chain["ok"],
        },
        "channels_today": coll, "inbox": inbox, "suspense_ageing": ageing, "cases": cases, "refunds": refunds, "risk": risk, "breaks": breaks,
        "tills": tills, "deposits": dep["summary"], "comms": {k: comms[k] for k in ("status", "queue_depth", "configured")},
        "chain": {k: chain[k] for k in ("ok", "receipts", "head_receipt", "anchor", "altered", "broken_links", "forks", "unhashed")},
        "health": {"event_lag": lag, "last_payment_in": (inbox or {}).get("last"), "today": today.isoformat()},
        "levels": LEVEL_LABEL,
    })
