"""The cash book: every movement of money in and out of each cash account.

Where entries come from
  CIS_RECEIPT   customer receipts, from the customer system (it registers a receipts source and posts them to the ledger itself:
                the cash book only mirrors them, so nothing is posted twice). A receipt reversed in the customer system leaves the
                cash book the next time it is read.
  STATEMENT     a line on the statement explained here (bank charges, interest, unidentified money to suspense, anything else):
                the entry is posted (Dr / Cr the cash account's ledger account against the account chosen) and matched to the line
  TRANSFER, PETTY, IMPREST   transfers between accounts, petty cash vouchers and imprests (posted by those modules)
  SUSPENSE_CLEAR   suspense cleared to a customer: the receipt comes in from the customer system and this entry cancels it
                   (CONTRA), so the bank's money is counted once
Every entry this module posts goes through the posting engine (source "cash", one event per entry, idempotent).
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Callable

from fastapi import HTTPException

from .. import db
from ..gl import coa
from ..gl import posting as P
from . import accounts as A

KINDS_IN = {"RECEIPT", "TRANSFER_IN", "INTEREST", "SUSPENSE", "IMPREST_RETURN", "OTHER_IN"}
KINDS_OUT = {"PAYMENT", "TRANSFER_OUT", "CHARGE", "PETTY_EXPENSE", "IMPREST_ISSUE", "OTHER_OUT", "SUSPENSE_CLEAR"}
LABELS = {"RECEIPT": "Customer receipt", "PAYMENT": "Payment", "TRANSFER_IN": "Transfer in", "TRANSFER_OUT": "Transfer out", "CHARGE": "Bank charge",
          "INTEREST": "Interest", "SUSPENSE": "Unidentified (suspense)", "SUSPENSE_CLEAR": "Suspense cleared to a customer",
          "PETTY_EXPENSE": "Petty cash voucher", "IMPREST_ISSUE": "Imprest issued", "IMPREST_RETURN": "Imprest cash returned",
          "OTHER_IN": "Other money in", "OTHER_OUT": "Other money out"}

# ------------------------------------------------------------------------------------------------ sources other packages register
RECEIPTS: dict[str, Callable] = {}       # channel -> fn(channel, d0, d1) -> [{key, refs, amount, date, acc_no, reference, payer}]
RECEIPT_MAKER: dict[str, Callable] = {}  # "post" -> fn(channel, ref, amount, payer, acc_no, on, raw) -> {status, receipt_no, key …}


def receipts_source(fn):
    """The customer system registers how to read its receipts for a channel (MPESA, BANK)."""
    RECEIPTS["*"] = fn
    return fn


def receipt_maker(fn):
    """The customer system registers how to post a receipt to a customer account (identifying money on the statement)."""
    RECEIPT_MAKER["post"] = fn
    return fn


# ------------------------------------------------------------------------------------------------ entries
def _no(conn) -> str:
    n = conn.execute("SELECT nextval('cash_book_seq')").fetchone()[0]
    return f"CB-{date.today().year}-{n:06d}"


def insert(aid: int, on: date, amount, kind: str, source: str, source_ref: str, by: str, ref: str | None = None, description: str | None = None,
           counterparty: str | None = None, gl_account_no: str | None = None, posting_id: int | None = None, conn=None) -> dict:
    sql = """INSERT INTO cash_book (entry_no, account_id, entry_date, amount, kind, ref, description, counterparty, source, source_ref, posting_id,
                                    gl_account_no, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
             ON CONFLICT (account_id, source, source_ref) DO NOTHING RETURNING id"""

    def run(c):
        r = c.execute(sql, (_no(c), aid, on, amount, kind, ref, description, counterparty, source, source_ref, posting_id, gl_account_no, by)).fetchone()
        if not r:
            r = c.execute("SELECT id FROM cash_book WHERE account_id=%s AND source=%s AND source_ref=%s", (aid, source, source_ref)).fetchone()
        return r[0]
    if conn is not None:
        return {"id": run(conn)}          # inside the caller's transaction: read it after the commit
    else:
        with db.connect() as c:
            eid = run(c)
    return entry(eid)


def entry(eid: int) -> dict:
    e = db.fetch_one("SELECT b.*, a.code account_code, a.gl_account_no cash_gl FROM cash_book b JOIN cash_accounts a ON a.id=b.account_id WHERE b.id=%s", (eid,))
    if not e:
        raise HTTPException(404, "Cash book entry not found")
    e["kind_label"] = LABELS.get(e["kind"], e["kind"])
    return e


def post(aid: int, on: date, amount, kind: str, other_account: str, by: str, source: str, source_ref: str, ref: str | None = None,
         description: str | None = None, counterparty: str | None = None, dims: dict | None = None, other_lines: list[dict] | None = None,
         manual_check: bool = True) -> dict:
    """A movement this module explains: the cash book entry and its ledger posting (Dr cash / Cr other for money in, the other way
    for money out). other_lines: several accounts on the other side (petty cash expenses, imprest surrenders)."""
    a = A.get(aid)
    amt = A._d(amount)
    if not amt:
        raise HTTPException(400, "The amount cannot be zero")
    if kind in KINDS_IN and amt < 0 or kind in KINDS_OUT and amt > 0:
        raise HTTPException(400, f"{LABELS.get(kind, kind)} goes the other way: check the sign of the amount")
    if other_lines is None:
        other_lines = [{"account_no": other_account, "amount": -amt, "memo": description, **(dims or {})}]
    if manual_check:
        coa.check_lines([{"account_no": l["account_no"], "debit": max(A._d(l["amount"]), 0), "credit": max(-A._d(l["amount"]), 0),
                          **{k: l.get(k) for k in P.DIMS}} for l in other_lines], manual=True)
    lines = [{"account_no": a["gl_account_no"], "debit": amt if amt > 0 else 0, "credit": -amt if amt < 0 else 0, "memo": description}]
    for l in other_lines:          # l["amount"]: + debit, − credit (the other side of the cash movement)
        v = A._d(l["amount"])
        lines.append({**{k: l.get(k) for k in P.DIMS}, "account_no": l["account_no"], "debit": v if v > 0 else 0, "credit": -v if v < 0 else 0,
                      "memo": l.get("memo") or description})
    if sum(A._d(l["debit"]) - A._d(l["credit"]) for l in lines):
        raise HTTPException(400, "The lines do not add up to the amount")
    e = insert(aid, on, amt, kind, source, source_ref, by, ref, description, counterparty,
               other_account or (other_lines[0]["account_no"] if len(other_lines) == 1 else None))
    if e["posting_id"]:
        return e
    try:
        p = P.post_event("cash", e["entry_no"], 1, f"CASH_{kind}", on, lines, by, description=f"{LABELS.get(kind, kind)}: {description or ref or ''}"[:300],
                         posting_date=on)
    except Exception:
        db.execute("DELETE FROM cash_book WHERE id=%s AND posting_id IS NULL AND NOT matched", (e["id"],))
        raise
    db.execute("UPDATE cash_book SET posting_id=%s WHERE id=%s", (p["id"], e["id"]))
    return entry(e["id"])


def reverse(eid: int, by, reason: str) -> dict:
    """Undo an entry this module posted (never a customer receipt: that is reversed in the customer system)."""
    by = A.user(by)
    e = entry(eid)
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason")
    if e["status"] != "ACTIVE":
        raise HTTPException(409, "The entry is already reversed")
    if e["matched"]:
        raise HTTPException(409, "Unmatch the entry first: it is matched to the statement")
    if e["source"] not in ("STATEMENT", "MANUAL"):
        raise HTTPException(409, f"This entry belongs to {e['source'].lower().replace('_', ' ')}: reverse it there")
    if e["cleared_at"]:
        raise HTTPException(409, "This suspense entry has been cleared")
    if e["posting_id"]:
        P.reverse(e["posting_id"], by, reason.strip())
    db.execute("UPDATE cash_book SET status='REVERSED' WHERE id=%s", (eid,))
    return entry(eid)


def mark_reversed(eid: int, by: str, reason: str) -> dict:
    """The module that posted an entry reversed it (a bounced cheque receipt, a payment the bank returned): the cash book follows."""
    e = entry(eid)
    if e["status"] == "REVERSED":
        return e
    if e["matched"]:
        from . import matching
        matching.undo_entry(eid, by, f"reversed: {reason}")
    db.execute("UPDATE cash_book SET status='REVERSED', description=coalesce(description,'') || %s WHERE id=%s", (f" (reversed: {reason})"[:200], eid))
    return entry(eid)


def book(aid: int, d0: date | None = None, d1: date | None = None, status: str = "", q: str = "", limit: int = 1000) -> list[dict]:
    rows = db.fetch_all("""
        SELECT b.*, (SELECT grp FROM cash_matches m WHERE m.entry_id=b.id AND m.undone_at IS NULL LIMIT 1) match_grp
        FROM cash_book b WHERE b.account_id=%(a)s AND (%(d0)s::date IS NULL OR b.entry_date >= %(d0)s) AND (%(d1)s::date IS NULL OR b.entry_date <= %(d1)s)
          AND (%(st)s = '' OR (%(st)s='OPEN' AND NOT b.matched AND b.status='ACTIVE') OR (%(st)s='MATCHED' AND b.matched) OR b.status=%(st)s)
          AND (%(q)s = '' OR b.ref ILIKE %(p)s OR b.description ILIKE %(p)s OR b.counterparty ILIKE %(p)s OR b.entry_no ILIKE %(p)s OR b.amount::text = %(q)s)
        ORDER BY b.entry_date DESC, b.id DESC LIMIT %(n)s""",
                        {"a": aid, "d0": d0, "d1": d1, "st": (status or "").upper(), "q": q.strip(), "p": f"%{q.strip()}%", "n": limit})
    for r in rows:
        r["kind_label"] = LABELS.get(r["kind"], r["kind"])
    return rows


# ------------------------------------------------------------------------------------------------ customer receipts
def sync_receipts(aid: int, d0: date, d1: date, by: str = "system") -> dict:
    """Bring the customer system's receipts for the account's channel into its cash book; drop those it has since reversed."""
    a = A.get(aid)
    ch = a["receipts_channel"]
    fn = RECEIPTS.get("*")
    if not ch or not fn:
        return {"added": 0, "dropped": 0}
    d0 = max(d0, a["opening_date"])
    if d1 < d0:
        return {"added": 0, "dropped": 0}
    recs = fn(ch, d0, d1)
    keys = set()
    added = 0
    with db.connect() as c:
        for r in recs:
            if not r.get("date") or r["date"] < d0 or r["date"] > d1 or not r.get("amount"):
                continue
            key = str(r["key"]).upper()
            keys.add(key)
            x = c.execute("""INSERT INTO cash_book (entry_no, account_id, entry_date, amount, kind, ref, description, counterparty, source, source_ref,
                                                    created_by) VALUES (%s,%s,%s,%s,'RECEIPT',%s,%s,%s,'CIS_RECEIPT',%s,%s)
                             ON CONFLICT (account_id, source, source_ref) DO NOTHING RETURNING id""",
                          (_no(c), aid, r["date"], r["amount"], (r.get("reference") or key)[:60],
                           ("Receipt " + ", ".join(r.get("refs") or [])[:200]) if r.get("refs") else None,
                           r.get("payer") or r.get("acc_no"), key, by)).fetchone()
            added += 1 if x else 0
    gone = [e for e in db.fetch_all("""SELECT id, matched, source_ref FROM cash_book WHERE account_id=%s AND source='CIS_RECEIPT' AND status='ACTIVE'
                                       AND entry_date BETWEEN %s AND %s""", (aid, d0, d1)) if e["source_ref"] not in keys]
    from . import matching
    for e in gone:
        if e["matched"]:
            matching.undo_entry(e["id"], by, "the receipt was reversed in the customer system")
        db.execute("UPDATE cash_book SET status='REVERSED' WHERE id=%s", (e["id"],))
    return {"added": added, "dropped": len(gone)}


def sync_all(days: int = 7, by: str = "system") -> dict:
    out = {}
    for a in db.fetch_all("SELECT id, code FROM cash_accounts WHERE active AND receipts_channel IS NOT NULL"):
        out[a["code"]] = sync_receipts(a["id"], date.today() - timedelta(days=days), date.today(), by)
    return out


# ------------------------------------------------------------------------------------------------ suspense
def clear_suspense(eid: int, body: dict, by) -> dict:
    """Unidentified money found its owner: to a customer account (a receipt in the customer system, cancelled here so the bank's
    money counts once; the suspense account is emptied) or to a ledger account (a reclassification)."""
    by = A.user(by)
    e = entry(eid)
    if e["kind"] != "SUSPENSE" or e["status"] != "ACTIVE":
        raise HTTPException(400, "Only an active suspense entry is cleared")
    if e["cleared_at"]:
        raise HTTPException(409, f"Already cleared to {e['cleared_to']} by {e['cleared_by']}")
    a = A.get(e["account_id"])
    note = (body.get("note") or "").strip()
    amt = A._d(e["amount"])
    acc_no = (body.get("acc_no") or "").strip()
    gl_to = (body.get("gl_account_no") or "").strip()
    if bool(acc_no) == bool(gl_to):
        raise HTTPException(400, "Clear it to a customer account or to a ledger account")
    if gl_to:
        coa.check_lines([{"account_no": gl_to, "debit": 0, "credit": amt}], manual=True)
        p = P.post_event("cash_suspense", e["entry_no"], 1, "CASH_SUSPENSE_CLEAR", date.today(),
                         [{"account_no": e["gl_account_no"], "debit": amt, "credit": 0, "memo": note or None},
                          {"account_no": gl_to, "debit": 0, "credit": amt, "memo": note or None}], by,
                         description=f"Suspense {e['entry_no']} cleared to {gl_to}", posting_date=date.today())
        db.execute("UPDATE cash_book SET cleared_at=now(), cleared_by=%s, cleared_to=%s, clear_posting_id=%s WHERE id=%s",
                   (by, f"GL {gl_to}", p["id"], eid))
        return entry(eid)
    if not a["receipts_channel"]:
        raise HTTPException(400, f"{a['code']} does not take customer receipts: clear it to a ledger account")
    fn = RECEIPT_MAKER.get("post")
    if not fn:
        raise HTTPException(503, "The customer system is not available")
    ref = f"SUS{e['entry_no'].replace('-', '')}"
    res = fn(a["receipts_channel"], ref, float(amt), e["counterparty"], acc_no, e["entry_date"],
             {"cash_suspense": e["entry_no"], "by": by, "note": note})
    if res.get("status") != "POSTED":
        raise HTTPException(400, f"The customer system did not take the receipt ({res.get('status')}: {res.get('message') or 'account not found'})")
    # the receipt (Dr cash, Cr customer) arrives in the cash book; this entry cancels it (Dr suspense, Cr cash)
    sync_receipts(a["id"], e["entry_date"] - timedelta(days=3), date.today(), by)
    rec = db.fetch_one("""SELECT id FROM cash_book WHERE account_id=%s AND source='CIS_RECEIPT' AND status='ACTIVE' AND NOT matched
                          AND (upper(ref)=%s OR upper(source_ref)=%s) ORDER BY id DESC LIMIT 1""", (a["id"], ref, ref))
    clr = post(a["id"], date.today(), -amt, "SUSPENSE_CLEAR", e["gl_account_no"], by, "SUSPENSE", e["entry_no"], ref,
               f"Suspense {e['entry_no']} cleared to customer {acc_no}", acc_no, manual_check=False)
    db.execute("UPDATE cash_book SET cleared_at=now(), cleared_by=%s, cleared_to=%s, clear_posting_id=%s WHERE id=%s",
               (by, f"customer {acc_no} ({res.get('receipt_no')})", clr["posting_id"], eid))
    if rec:
        from . import matching
        matching.contra(rec["id"], clr["id"], by, f"suspense {e['entry_no']} cleared to {acc_no}")
    return {**entry(eid), "receipt_no": res.get("receipt_no")}


def suspense(open_only: bool = True) -> list[dict]:
    return db.fetch_all("""SELECT b.*, a.code account_code, (current_date - b.entry_date) age_days FROM cash_book b JOIN cash_accounts a ON a.id=b.account_id
                           WHERE b.kind='SUSPENSE' AND b.status='ACTIVE' AND (NOT %s OR b.cleared_at IS NULL) ORDER BY b.entry_date""", (open_only,))


def sum_of(ids: list[int]) -> Decimal:
    r = db.fetch_one("SELECT coalesce(sum(amount),0) s FROM cash_book WHERE id = ANY(%s)", (ids,))
    return A._d(r["s"])
