"""Bank and M-Pesa statement reconciliation by period (v4.5).

A user with the right uploads the statement exactly as the bank or Safaricom gave it (CSV or Excel), chooses the channel and
the period; every credit on the statement is matched to the receipts of that period — the system's own receipts and the
receipts uploaded from the old system, as one set — and both ways are flagged:
  STATEMENT_ONLY  money on the statement with no receipt in the system     (missed callback, unposted bank deposit, theft risk)
  SYSTEM_ONLY     a receipt in the system with no money on the statement   (fictitious / mis-keyed receipt, deposit not banked)
  AMOUNT_DIFF     the same reference with a different amount
  PROBABLE        same amount and day, no reference: a person confirms
  MATCHED / EXCLUDED (debits, charges, settlements, transfers between own accounts) / DUPLICATE (the same line twice)
Maker uploads; a different person signs off (approve), which opens a break for each unresolved difference. A statement-only
line can be posted as a receipt from here (through the Payments Hub, so it is resolved, receipted and SMSed like any payment).
Formats understood: Safaricom M-Pesa organisation portal export, Finacle-style bank exports (Tran Date / Tran Particulars /
Debit / Credit — Equity, Co-op, NCBA, Family ...), KCB (Money In / Money Out), single signed-amount exports, and the two
templates this module provides.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import db
from ..cash.statements import _date, _num, parse_tabular as parse  # noqa: F401  v4.22: the statement reader lives with the treasury
from .common import audit, need_user, next_ref, not_same, plain

MPESA_CODE = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z][A-Z0-9]{9}\b")
NUM_REF = re.compile(r"\b\d{6,16}\b")
ACC_RE = re.compile(r"\b\d{6,9}\b")

# credits that are not customer payments (moves between the company's own accounts, interest, reversals, balance lines)
NOT_CUSTOMER = re.compile(r"(SETTLEMENT|ORGANI[SZ]ATION (TRANSFER|SETTLEMENT)|UTILITY ACCOUNT TO|WORKING ACCOUNT|MMF|TRANSFER FROM .*ACCOUNT|"
                          r"FUNDS TRANSFER BETWEEN|INTEREST|BALANCE B/?F|B/?FWD|OPENING BALANCE|REVERSAL|SWEEP|INTERNAL TRANSFER|BUSINESS PAY BILL TO)")
CHANNEL_METHODS = {"MPESA": ("MPESA",), "BANK": ("BANK", "EFT", "CHEQUE", "CARD")}


def _key(channel: str, x: dict) -> str:
    base = x["ref"] or f"{x['date']}|{x['credit']}|{x['details'][:60]}"
    return hashlib.sha1(f"{channel}|{base}".encode()).hexdigest()[:24]


def _classify(x: dict, channel: str) -> str | None:
    """Why a statement line is not a customer payment (None = it is one)."""
    if x["credit"] <= 0:
        return "debit / charge"
    if x["status"] and x["status"] not in ("COMPLETED", "COMPLETE", "SUCCESS", "SUCCESSFUL", "POSTED"):
        return f"status {x['status'].lower()}"
    text = f"{x['details']} {x['reason']}".upper()
    if NOT_CUSTOMER.search(text):
        if channel == "BANK" and "MPESA" in text and ("SETTLEMENT" in text or "C2B" in text or "PAYBILL" in text):
            return "M-Pesa settlement (reconcile the M-Pesa statement)"
        return "transfer / settlement / interest"
    return None


# ------------------------------------------------------------------------------------------------ the receipts of the period
def system_receipts(channel: str, d0: date, d1: date, pad: int = 3) -> list[dict]:
    """The receipts the statement should carry, both origins, one entry per payment reference."""
    lo, hi = d0 - timedelta(days=pad), d1 + timedelta(days=pad)
    out = []
    methods = CHANNEL_METHODS.get(channel, ())
    for r in db.fetch_all("""SELECT coalesce(reference, receipt_no) k, array_agg(receipt_no ORDER BY receipt_no) refs, sum(amount) amount,
                                    min(paid_at)::date d, min(acc_no) acc_no, min(reference) reference
                             FROM cis_payments WHERE status='POSTED' AND amount > 0 AND method = ANY(%s) AND paid_at::date BETWEEN %s AND %s
                             GROUP BY 1""", (list(methods), lo, hi)):
        out.append({"key": r["k"].upper(), "refs": r["refs"], "amount": float(r["amount"]), "date": r["d"], "acc_no": r["acc_no"],
                    "reference": (r["reference"] or "").upper(), "origin": "SYSTEM"})
    ref_rule = "reference ~ '^[A-Z][A-Z0-9]{9}$' AND reference ~ '[0-9]'" if channel == "MPESA" else \
               "reference IS NOT NULL AND NOT (reference ~ '^[A-Z][A-Z0-9]{9}$' AND reference ~ '[0-9]')"
    for r in db.fetch_all(f"""SELECT upper(reference) k, array_agg(DISTINCT rcpt_code) refs, sum(amount) amount, min(rcpt_date) d, min(acc_no) acc_no
                              FROM collections c WHERE origin='FILE' AND rcpt_date BETWEEN %s AND %s AND {ref_rule}
                                AND NOT EXISTS (SELECT 1 FROM cis_payments p WHERE p.reference = c.reference AND p.status='POSTED')
                              GROUP BY 1""", (lo, hi)):
        out.append({"key": r["k"], "refs": r["refs"], "amount": float(r["amount"]), "date": r["d"], "acc_no": r["acc_no"], "reference": r["k"],
                    "origin": "FILE"})
    if channel == "BANK":                     # cash taken at the counters is on the bank statement as the day's banking
        for r in db.fetch_all("""SELECT session_no, deposit_slip, banked_amount, banked_at::date d FROM cis_till_sessions
                                 WHERE status='BANKED' AND banked_at::date BETWEEN %s AND %s""", (lo, hi)):
            out.append({"key": (r["deposit_slip"] or r["session_no"]).upper(), "refs": [r["session_no"]], "amount": float(r["banked_amount"] or 0),
                        "date": r["d"], "acc_no": None, "reference": (r["deposit_slip"] or "").upper(), "origin": "TILL"})
    for x in out:
        x["in_period"] = x["date"] is not None and d0 <= x["date"] <= d1
    return out


def match(channel: str, d0: date, d1: date, lines: list[dict]) -> tuple[list[dict], list[dict]]:
    recs = system_receipts(channel, d0, d1)
    by_key: dict[str, list] = {}
    for r in recs:
        for k in {r["key"], r["reference"], *[x.upper() for x in r["refs"]]}:
            if k:
                by_key.setdefault(k, []).append(r)
    used: set[int] = set()
    seen: dict[str, int] = {}
    accs = {r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_accounts")}
    out = []
    for x in lines:
        it = {"line_no": x["n"], "txn_date": x["date"], "txn_ref": x["ref"], "details": x["details"][:400], "payer": x["payer"],
              "amount": x["credit"] if x["credit"] > 0 else -x["debit"], "side": "STATEMENT", "line_key": _key(channel, x)}
        why = _classify(x, channel)
        hint = x["account"] if x["account"] in accs else next((t for t in ACC_RE.findall(f"{x['details']} {x['account']}") if t in accs), None)
        it["acc_hint"] = hint
        if why:
            it.update(status="EXCLUDED", how=why)
            out.append(it)
            continue
        if not (d0 <= x["date"] <= d1):
            it.update(status="EXCLUDED", how="outside the period chosen")
            out.append(it)
            continue
        if it["line_key"] in seen:
            it.update(status="DUPLICATE", how=f"same as statement line {seen[it['line_key']]}")
            out.append(it)
            continue
        seen[it["line_key"]] = x["n"]
        tokens = [x["ref"]] + MPESA_CODE.findall(x["details"].upper()) + NUM_REF.findall(x["details"])
        hit = None
        for t in tokens:
            for r in by_key.get(t, []):
                if id(r) not in used:
                    hit = (r, "reference")
                    break
            if hit:
                break
        if not hit and hint:
            hit = next(((r, "account, amount and date") for r in recs if id(r) not in used and r["acc_no"] == hint
                        and abs(r["amount"] - x["credit"]) < 0.5 and r["date"] and abs((r["date"] - x["date"]).days) <= 3), None)
        if not hit:
            same = [r for r in recs if id(r) not in used and abs(r["amount"] - x["credit"]) < 0.5 and r["date"] == x["date"] and not r["reference"]]
            same = same or [r for r in recs if id(r) not in used and abs(r["amount"] - x["credit"]) < 0.5 and r["date"] == x["date"]
                            and r["origin"] == "TILL"]
            if len(same) == 1:
                hit = (same[0], "amount and day only")
        if hit:
            r, how = hit
            used.add(id(r))
            st = "PROBABLE" if how == "amount and day only" else ("MATCHED" if abs(r["amount"] - x["credit"]) < 0.5 else "AMOUNT_DIFF")
            note = None if r["in_period"] else f"receipt dated {r['date']} (outside the period)"
            it.update(status=st, how=how, receipt_refs=r["refs"], receipt_amount=r["amount"], origin=r["origin"], acc_no=r["acc_no"], note=note)
        else:
            it.update(status="STATEMENT_ONLY", how="no receipt with this reference, account or amount")
        out.append(it)
    only = [{"side": "SYSTEM", "status": "SYSTEM_ONLY", "txn_date": r["date"], "txn_ref": r["reference"] or None, "details": None, "payer": None,
             "acc_hint": None, "amount": r["amount"], "receipt_refs": r["refs"], "receipt_amount": r["amount"], "origin": r["origin"], "acc_no": r["acc_no"],
             "how": "no matching money on the statement", "line_no": None, "line_key": None}
            for r in recs if id(r) not in used and r["in_period"]]
    return out, only


def _stats(items: list[dict]) -> dict:
    s: dict = {}
    for it in items:
        k = it["status"]
        s.setdefault(k, {"n": 0, "amount": 0.0})
        s[k]["n"] += 1
        s[k]["amount"] = round(s[k]["amount"] + float(it["amount"] or 0), 2)
    cust = [i for i in items if i["side"] == "STATEMENT" and i["status"] not in ("EXCLUDED", "DUPLICATE")]
    sysr = [i for i in items if i["status"] in ("MATCHED", "AMOUNT_DIFF", "PROBABLE", "SYSTEM_ONLY")]
    return {"by_status": s, "statement_receipts": round(sum(float(i["amount"]) for i in cust), 2),
            "system_receipts": round(sum(float(i.get("receipt_amount") or 0) for i in sysr), 2),
            "differences": sum(v["n"] for k, v in s.items() if k in ("STATEMENT_ONLY", "SYSTEM_ONLY", "AMOUNT_DIFF", "PROBABLE"))}


# ------------------------------------------------------------------------------------------------ runs
def create_run(content: bytes, file_name: str, channel: str, period_from: str, period_to: str, bank_account: str, by) -> dict:
    by = need_user(by)
    channel = (channel or "").upper()
    if channel not in CHANNEL_METHODS:
        raise HTTPException(400, "Choose M-Pesa or bank")
    try:
        d0, d1 = date.fromisoformat(period_from[:10]), date.fromisoformat(period_to[:10])
    except (TypeError, ValueError):
        raise HTTPException(400, "Choose the period (from and to dates)") from None
    if d1 < d0 or (d1 - d0).days > 92:
        raise HTTPException(400, "The period must run forwards and be at most three months")
    fh = hashlib.sha256(content).hexdigest()
    prev = db.fetch_one("SELECT run_no FROM cis_recon_runs WHERE file_hash=%s AND period_from=%s AND period_to=%s AND status <> 'CANCELLED'", (fh, d0, d1))
    if prev:
        raise HTTPException(400, f"This file was already reconciled for this period ({prev['run_no']})")
    p = parse(content, file_name)
    if not p["lines"]:
        raise HTTPException(400, "No transactions found in the file")
    stmt, only = match(channel, d0, d1, p["lines"])
    items = stmt + only
    done = {r["line_key"]: r["run_no"] for r in db.fetch_all("""SELECT i.line_key, r.run_no FROM cis_recon_items i JOIN cis_recon_runs r ON r.id=i.run_id
                                                               WHERE r.status='APPROVED' AND i.line_key = ANY(%s)""",
                                                            ([i["line_key"] for i in stmt if i["line_key"]],))}
    for i in stmt:
        if i["line_key"] in done and i["status"] not in ("EXCLUDED",):
            i["note"] = ((i.get("note") or "") + f" already reconciled in {done[i['line_key']]}").strip()
    st = _stats(items)
    with db.connect() as c:
        no = next_ref(c, "RR")
        rid = c.execute("""INSERT INTO cis_recon_runs (run_no, channel, bank_account, period_from, period_to, file_name, file_hash, format, stats,
                              opening_balance, closing_balance, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, channel, bank_account or None, d0, d1, file_name, fh, p["format"], _json(st), p["opening"], p["closing"], by)).fetchone()[0]
        for i in items:
            c.execute("""INSERT INTO cis_recon_items (run_id, side, line_no, txn_date, txn_ref, details, payer, acc_hint, amount, line_key, status, how,
                                                      receipt_refs, receipt_amount, origin, acc_no, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (rid, i["side"], i.get("line_no"), i.get("txn_date"), i.get("txn_ref"), i.get("details"), i.get("payer"), i.get("acc_hint"),
                       i["amount"], i.get("line_key"), i["status"], i.get("how"), i.get("receipt_refs"), i.get("receipt_amount"), i.get("origin"),
                       i.get("acc_no"), i.get("note")))
        audit("recon_run", no, "UPLOAD", {"channel": channel, "from": str(d0), "to": str(d1), "format": p["format"], "lines": len(p["lines"]),
                                         "differences": st["differences"]}, by, c)
    return {"id": rid, "run_no": no, "format": p["format"], "lines": len(p["lines"]), **st}


def _json(x):
    import json
    return json.dumps(x, default=str)


def runs() -> list:
    return plain(db.fetch_all("SELECT id, run_no, channel, bank_account, period_from, period_to, file_name, format, status, stats, uploaded_by, created_at, "
                              "approved_by, approved_at FROM cis_recon_runs ORDER BY id DESC LIMIT 100"))


def run(rid: int, status: str = "") -> dict:
    r = db.fetch_one("SELECT * FROM cis_recon_runs WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Reconciliation not found")
    w, a = "run_id=%s", [rid]
    if status:
        w += " AND status = ANY(%s)"
        a.append(status.split(","))
    items = db.fetch_all(f"SELECT * FROM cis_recon_items WHERE {w} ORDER BY side DESC, txn_date NULLS LAST, line_no NULLS LAST, id", a)
    return plain({"run": r, "items": items})


def rematch(rid: int, by) -> dict:
    """Match again (after missing receipts were posted or uploaded): statement lines are kept, system side recomputed."""
    by = need_user(by)
    r = db.fetch_one("SELECT * FROM cis_recon_runs WHERE id=%s", (rid,))
    if not r or r["status"] != "DRAFT":
        raise HTTPException(400, "Only a draft can be matched again")
    old = db.fetch_all("SELECT * FROM cis_recon_items WHERE run_id=%s AND side='STATEMENT' ORDER BY line_no", (rid,))
    keep = {o["line_no"]: o for o in old}
    keep_sys = {tuple(o["receipt_refs"] or []): o for o in db.fetch_all(
        "SELECT * FROM cis_recon_items WHERE run_id=%s AND side='SYSTEM'", (rid,))}     # explanations survive a re-match
    lines = [{"n": o["line_no"], "date": o["txn_date"], "ref": o["txn_ref"] or "", "details": o["details"] or "", "payer": o["payer"] or "",
              "account": o["acc_hint"] or "", "credit": float(o["amount"]), "debit": 0.0, "status": "", "reason": "", "balance": None}
             for o in old if o["status"] != "EXCLUDED"]
    stmt, only = match(r["channel"], r["period_from"], r["period_to"], lines)
    with db.connect() as c:
        c.execute("DELETE FROM cis_recon_items WHERE run_id=%s AND (side='SYSTEM' OR status <> 'EXCLUDED')", (rid,))
        for i in stmt + only:
            o = (keep.get(i.get("line_no")) if i["side"] == "STATEMENT" else keep_sys.get(tuple(i.get("receipt_refs") or []))) or {}
            c.execute("""INSERT INTO cis_recon_items (run_id, side, line_no, txn_date, txn_ref, details, payer, acc_hint, amount, line_key, status, how,
                                                      receipt_refs, receipt_amount, origin, acc_no, note, action, resolved_by, resolved_at)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (rid, i["side"], i.get("line_no"), i.get("txn_date"), i.get("txn_ref"), i.get("details"), i.get("payer"), i.get("acc_hint"),
                       i["amount"], i.get("line_key"), i["status"], i.get("how"), i.get("receipt_refs"), i.get("receipt_amount"), i.get("origin"),
                       i.get("acc_no"), i.get("note") or o.get("note"), o.get("action") if i["status"] == o.get("status") else None,
                       o.get("resolved_by") if i["status"] == o.get("status") else None, o.get("resolved_at") if i["status"] == o.get("status") else None))
        items = c.execute("SELECT side, status, amount, receipt_amount FROM cis_recon_items WHERE run_id=%s", (rid,)).fetchall()
        st = _stats([{"side": x[0], "status": x[1], "amount": x[2], "receipt_amount": x[3]} for x in items])
        c.execute("UPDATE cis_recon_runs SET stats=%s WHERE id=%s", (_json(st), rid))
        audit("recon_run", r["run_no"], "REMATCH", {"differences": st["differences"]}, by, c)
    return {"ok": True, **st}


def resolve(iid: int, body: dict, by) -> dict:
    """Explain a difference, confirm a probable match, or post a statement-only line as a receipt."""
    by = need_user(by)
    it = db.fetch_one("SELECT i.*, r.channel, r.status run_status, r.run_no FROM cis_recon_items i JOIN cis_recon_runs r ON r.id=i.run_id WHERE i.id=%s", (iid,))
    if not it:
        raise HTTPException(404, "Line not found")
    action = (body.get("action") or "").upper()
    note = (body.get("note") or "").strip()
    if action == "CONFIRM":
        if it["status"] != "PROBABLE":
            raise HTTPException(400, "Only a probable match is confirmed")
        db.execute("UPDATE cis_recon_items SET status='MATCHED', how='confirmed: ' || how, action='CONFIRMED', resolved_by=%s, resolved_at=now(), note=%s WHERE id=%s",
                   (by, note or None, iid))
    elif action == "POST":
        if it["status"] != "STATEMENT_ONLY" or float(it["amount"]) <= 0:
            raise HTTPException(400, "Only money on the statement with no receipt can be posted")
        acc = (body.get("acc_no") or it["acc_hint"] or "").strip()
        from .integrity import ingest
        ref = it["txn_ref"] or (MPESA_CODE.findall((it["details"] or "").upper()) or [None])[0] or f"{it['run_no']}-{it['line_no']}"
        res = ingest(it["channel"], ref, float(it["amount"]), None, it["payer"] or None, acc or None,
                     datetime.combine(it["txn_date"], datetime.min.time()) if it["txn_date"] else None,
                     {"reconciliation": it["run_no"], "line": it["line_no"], "by": by}, source="RECONCILIATION")
        posted = res.get("status") == "POSTED"
        db.execute("""UPDATE cis_recon_items SET status=%s, how=%s, receipt_refs=%s, receipt_amount=%s, acc_no=%s, action='POSTED', resolved_by=%s,
                      resolved_at=now(), note=%s WHERE id=%s""",
                   ("MATCHED" if posted else "STATEMENT_ONLY", "posted from the statement" if posted else "sent to suspense (account not found)",
                    [res.get("receipt_no") or res.get("exception_no")], float(it["amount"]) if posted else None, res.get("acc_no") or acc or None, by,
                    note or None, iid))
        audit("recon_item", iid, "POST", {"run": it["run_no"], "ref": ref, "result": res.get("status")}, by)
        return {"ok": True, **res}
    elif action == "EXPLAIN":
        if len(note) < 5:
            raise HTTPException(400, "Write what explains the difference")
        db.execute("UPDATE cis_recon_items SET action='EXPLAINED', note=%s, resolved_by=%s, resolved_at=now() WHERE id=%s", (note, by, iid))
    else:
        raise HTTPException(400, "Unknown action")
    audit("recon_item", iid, action, {"run": it["run_no"], "note": note}, by)
    return {"ok": True}


def approve(rid: int, by) -> dict:
    """A second person signs the reconciliation off; every unresolved difference becomes a break that is followed up."""
    by = need_user(by)
    r = db.fetch_one("SELECT * FROM cis_recon_runs WHERE id=%s", (rid,))
    if not r or r["status"] != "DRAFT":
        raise HTTPException(400, "Nothing to sign off")
    not_same(r["uploaded_by"], by, "uploaded this statement")
    kinds = {"STATEMENT_ONLY": "NOT_IN_SYSTEM", "SYSTEM_ONLY": "NOT_ON_STATEMENT", "AMOUNT_DIFF": "AMOUNT_DIFF", "PROBABLE": "UNCONFIRMED"}
    n = 0
    for it in db.fetch_all("SELECT * FROM cis_recon_items WHERE run_id=%s AND status = ANY(%s) AND action IS NULL", (rid, list(kinds))):
        ref = f"{r['run_no']}:{it['txn_ref'] or (it['receipt_refs'] or ['?'])[0]}:{it['id']}"
        db.execute("""INSERT INTO cis_recon_breaks (kind, channel, ref, amount, detail, status) VALUES (%s,%s,%s,%s,%s,'OPEN') ON CONFLICT (kind, ref) DO NOTHING""",
                   (kinds[it["status"]], r["channel"], ref, it["amount"], f"{it['how']} · {it['txn_date']} · {it['details'] or it['acc_no'] or ''}"[:300]))
        n += 1
    db.execute("UPDATE cis_recon_runs SET status='APPROVED', approved_by=%s, approved_at=now() WHERE id=%s", (by, rid))
    audit("recon_run", r["run_no"], "APPROVE", {"breaks": n}, by)
    return {"ok": True, "breaks": n}


def cancel(rid: int, note: str, by) -> dict:
    by = need_user(by)
    r = db.fetch_one("SELECT * FROM cis_recon_runs WHERE id=%s AND status='DRAFT'", (rid,))
    if not r:
        raise HTTPException(400, "Only a draft can be cancelled")
    db.execute("UPDATE cis_recon_runs SET status='CANCELLED', note=%s WHERE id=%s", (note, rid))
    audit("recon_run", r["run_no"], "CANCEL", {"note": note}, by)
    return {"ok": True}


def export(rid: int) -> tuple[bytes, str]:
    import xlsxwriter
    d = run(rid)
    r = d["run"]
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    b = wb.add_format({"bold": True})
    hd = wb.add_format({"bold": True, "bg_color": "#13294B", "font_color": "#FFFFFF"})
    money = wb.add_format({"num_format": "#,##0.00"})
    ws = wb.add_worksheet("Summary")
    ws.set_column(0, 0, 34)
    ws.set_column(1, 2, 18)
    rows = [("Reconciliation", r["run_no"]), ("Channel", r["channel"]), ("Bank / paybill account", r["bank_account"] or ""),
            ("Period", f"{r['period_from']} to {r['period_to']}"), ("File", r["file_name"]), ("Format", r["format"]), ("Status", r["status"]),
            ("Uploaded by", r["uploaded_by"]), ("Signed off by", r["approved_by"] or ""),
            ("Customer money on the statement", r["stats"]["statement_receipts"]), ("Receipts in the system", r["stats"]["system_receipts"])]
    for i, (k, v) in enumerate(rows):
        ws.write(i, 0, k, b)
        ws.write(i, 1, v, money if isinstance(v, (int, float)) else None)
    i = len(rows) + 1
    ws.write_row(i, 0, ["Result", "Lines", "Amount"], hd)
    for k, v in r["stats"]["by_status"].items():
        i += 1
        ws.write_row(i, 0, [k.replace("_", " ").title(), v["n"]])
        ws.write(i, 2, v["amount"], money)
    cols = ["Side", "Result", "Date", "Statement ref", "Details", "Payer", "Account", "Amount", "Receipt(s)", "Receipt amount", "Source", "How", "Note",
            "Action", "By"]
    groups = [("Differences", ("STATEMENT_ONLY", "SYSTEM_ONLY", "AMOUNT_DIFF", "PROBABLE", "DUPLICATE")), ("Matched", ("MATCHED",)), ("Excluded", ("EXCLUDED",))]
    for title, sts in groups:
        ws = wb.add_worksheet(title)
        ws.write_row(0, 0, cols, hd)
        ws.set_column(0, 3, 14)
        ws.set_column(4, 4, 50)
        ws.set_column(5, 14, 16)
        n = 0
        for it in d["items"]:
            if it["status"] not in sts:
                continue
            n += 1
            ws.write_row(n, 0, [it["side"], it["status"].replace("_", " ").lower(), str(it["txn_date"] or ""), it["txn_ref"] or "", it["details"] or "",
                                it["payer"] or "", it["acc_no"] or it["acc_hint"] or ""])
            ws.write(n, 7, float(it["amount"] or 0), money)
            ws.write(n, 8, ", ".join(it["receipt_refs"] or []))
            if it["receipt_amount"] is not None:
                ws.write(n, 9, float(it["receipt_amount"]), money)
            ws.write_row(n, 10, [it["origin"] or "", it["how"] or "", it["note"] or "", it["action"] or "", it["resolved_by"] or ""])
        ws.autofilter(0, 0, max(n, 1), len(cols) - 1)
        ws.freeze_panes(1, 0)
    wb.close()
    return buf.getvalue(), f"reconciliation_{r['run_no']}.xlsx"


# ------------------------------------------------------------------------------------------------ templates
TEMPLATES = {
    "MPESA": (["Receipt No.", "Completion Time", "Initiation Time", "Details", "Transaction Status", "Paid In", "Withdrawn", "Balance",
               "Reason Type", "Other Party Info", "A/C No."],
              [["TL31AB2C3D", "2026-11-03 08:14:22", "2026-11-03 08:14:20", "Pay Bill from 2547******11 - JANE WANJIKU Acc. 10100276", "Completed",
                1500, "", 152340.00, "Pay Bill Online", "2547******11 - JANE WANJIKU", "10100276"],
               ["TL31AB9Z8Y", "2026-11-03 09:02:10", "2026-11-03 09:02:07", "Pay Bill from 2547******52 - PETER OTIENO Acc. 10102128", "Completed",
                2300, "", 154640.00, "Pay Bill Online", "2547******52 - PETER OTIENO", "10102128"],
               ["TL31AC0000", "2026-11-03 23:59:00", "2026-11-03 23:59:00", "Organization Settlement to bank", "Completed", "", 150000, 4640.00,
                "Business Pay Bill to Bank", "", ""]],
              "Export from the M-Pesa organisation portal (org.ke.m-pesa.com): Browse Organisation → Review Transaction → Utility account → "
              "Completed → choose the dates → Export (Excel or CSV). Upload the file as exported; this sheet shows the columns used."),
    "BANK": (["Transaction Date", "Value Date", "Reference", "Narrative", "Customer Account", "Debit", "Credit", "Balance"],
             [["2026-11-03", "2026-11-03", "FT26307ABC12", "AGENCY DEPOSIT 10100276 JANE WANJIKU", "10100276", "", 4500, 1204500.00],
              ["2026-11-03", "2026-11-03", "DS-000431", "CASH DEPOSIT - DEPOSIT SLIP DS-000431 (counter banking 2 Nov)", "", "", 186350, 1390850.00],
              ["2026-11-04", "2026-11-04", "MP2611030001", "MPESA C2B SETTLEMENT PAYBILL 641771", "", "", 150000, 1540850.00],
              ["2026-11-04", "2026-11-04", "CHG0411", "LEDGER FEE", "", 350, "", 1540500.00]],
             "Most bank exports (Equity, Co-op, KCB, NCBA, Family, Stanbic ...) are read as they come: a date, a reference or narrative, and "
             "credit / debit (or a signed amount) column. If yours is not recognised, copy it into this layout. 'Customer Account' is optional: "
             "the water account number if the bank captured it."),
}


def template(channel: str) -> tuple[bytes, str]:
    import xlsxwriter
    channel = channel.upper()
    cols, rows, note = TEMPLATES[channel]
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    hd = wb.add_format({"bold": True, "bg_color": "#13294B", "font_color": "#FFFFFF"})
    ws = wb.add_worksheet("Statement")
    ws.write_row(0, 0, cols, hd)
    for i, r in enumerate(rows, 1):
        ws.write_row(i, 0, r)
    for i, c in enumerate(cols):
        ws.set_column(i, i, 46 if c in ("Details", "Narrative") else max(14, len(c) + 2))
    ws.freeze_panes(1, 0)
    info = wb.add_worksheet("How to use")
    info.set_column(0, 0, 120)
    for i, line in enumerate([f"{'M-Pesa paybill' if channel == 'MPESA' else 'Bank'} statement template", "", note, "",
                              "Only money paid in is reconciled; withdrawals, charges, settlements and transfers between the company's accounts are",
                              "listed as excluded. Every credit is matched to the receipts of the period you choose (system receipts and receipts uploaded",
                              "from the old system) by reference first, then account + amount + date, then amount + day (to be confirmed).",
                              "Delete the example rows before uploading your own data."]):
        info.write(i, 0, line)
    wb.close()
    return buf.getvalue(), f"statement_template_{channel.lower()}.xlsx"
