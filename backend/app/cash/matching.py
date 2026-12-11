"""Matching statement lines to the cash book, with a confidence score a person can read.

Score (0–100) of a line against an entry of the same sign:
  reference    the entry's reference (M-Pesa code, cheque / EFT reference, deposit slip) is the line's reference or appears in its
               narrative: +55
  amount       exactly the same: +25 (a different amount is never auto-matched)
  date         same day +15, within 2 days +10, within the window +5
  name         the payer / payee shares a word with the entry's counterparty: +5
Auto-matching takes a candidate at or above the auto-accept score (default 90) only when it is clearly the best (no other
candidate within 10 points), so two equal deposits on the same day wait for a person. Below that, candidates from the suggest
score are offered. A line may also be matched to several entries (one bank deposit of many receipts) or several lines to one
entry (a payment the bank split), always for exactly the same total.

Nothing is matched twice: a line or an entry already matched is refused (and unique indexes enforce it), and matches inside a
reconciliation that has been signed off cannot be undone.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from fastapi import HTTPException

from .. import db
from . import accounts as A
from . import book as B

TOKEN = re.compile(r"[A-Z0-9]{6,}")
WORD = re.compile(r"[A-Z]{3,}")
STOP = {"LTD", "LIMITED", "THE", "AND", "MPESA", "PAYMENT", "TRANSFER", "BANK", "KENYA", "FROM", "DEPOSIT", "CASH", "COMPANY", "WATER"}


def _tokens(*texts) -> set[str]:
    out = set()
    for t in texts:
        out |= set(TOKEN.findall(str(t or "").upper()))
    return out


def _words(t) -> set[str]:
    return {w for w in WORD.findall(str(t or "").upper()) if w not in STOP}


def score(line: dict, e: dict, window: int) -> tuple[int, list[str]]:
    la, ea = A._d(line["amount"]), A._d(e["amount"])
    if (la > 0) != (ea > 0):
        return 0, []
    s, why = 0, []
    toks = _tokens(line.get("ref"), line.get("details"))
    refs = {x for x in (str(e.get("ref") or "").upper(), str(e.get("source_ref") or "").upper()) if len(x) >= 6}
    if refs & toks or any(r and r in (line.get("details") or "").upper() for r in refs):
        s += 55
        why.append("reference")
    if la == ea:
        s += 25
        why.append("amount")
    days = abs((line["book_date"] - e["entry_date"]).days)
    if days == 0:
        s += 15
        why.append("same day")
    elif days <= 2:
        s += 10
        why.append(f"{days} days apart")
    elif days <= window:
        s += 5
        why.append(f"{days} days apart")
    else:
        return 0, []
    if _words(line.get("payer")) & _words(e.get("counterparty")) or _words(line.get("details")) & _words(e.get("counterparty")):
        s += 5
        why.append("name")
    return min(s, 100), why


def _open_lines(aid: int, ids: list[int] | None = None) -> list[dict]:
    return db.fetch_all("""SELECT * FROM cash_lines WHERE account_id=%s AND status='UNMATCHED' AND (%s::bigint[] IS NULL OR id = ANY(%s))
                           ORDER BY book_date, id""", (aid, ids, ids))


def _open_entries(aid: int, d0: date | None = None, d1: date | None = None) -> list[dict]:
    return db.fetch_all("""SELECT * FROM cash_book WHERE account_id=%s AND status='ACTIVE' AND NOT matched
                           AND (%s::date IS NULL OR entry_date >= %s) AND (%s::date IS NULL OR entry_date <= %s) ORDER BY entry_date, id""",
                        (aid, d0, d0, d1, d1))


def candidates(line: dict, entries: list[dict], cfg: dict, top: int = 5) -> list[dict]:
    out = []
    for e in entries:
        s, why = score(line, e, int(cfg["date_window"]))
        if s >= float(cfg["suggest_from"]):
            out.append({"entry_id": e["id"], "entry_no": e["entry_no"], "entry_date": e["entry_date"], "amount": e["amount"], "ref": e["ref"],
                        "kind": e["kind"], "counterparty": e["counterparty"], "score": s, "why": why})
    out.sort(key=lambda x: (-x["score"], abs((x["entry_date"] - line["book_date"]).days)))
    return out[:top]


def _group_sums(line: dict, entries: list[dict], window: int) -> list[dict]:
    """A deposit of several receipts: the open entries of one day (near the line's date) that add up to the line exactly."""
    target = A._d(line["amount"])
    out = []
    by_day: dict[date, list[dict]] = {}
    for e in entries:
        if (A._d(e["amount"]) > 0) == (target > 0) and abs((e["entry_date"] - line["book_date"]).days) <= min(window, 2):
            by_day.setdefault(e["entry_date"], []).append(e)
    for d, es in sorted(by_day.items(), key=lambda kv: abs((kv[0] - line["book_date"]).days)):
        if 1 < len(es) <= 400 and sum(A._d(e["amount"]) for e in es) == target:
            out.append({"entries": [e["id"] for e in es], "entry_date": d, "count": len(es), "amount": target, "score": 70,
                        "why": [f"all {len(es)} open entries of {d:%d %b} add up to the line"]})
    return out[:3]


# ------------------------------------------------------------------------------------------------ making and undoing matches
def _make(aid: int, line_ids: list[int], entry_ids: list[int], by: str, method: str, score_: int | None = None, note: str | None = None) -> int:
    with db.connect() as c:
        lines = c.execute("SELECT id, amount, status, account_id FROM cash_lines WHERE id = ANY(%s) FOR UPDATE", (line_ids,)).fetchall() if line_ids else []
        ents = c.execute("SELECT id, amount, matched, status, account_id FROM cash_book WHERE id = ANY(%s) FOR UPDATE", (entry_ids,)).fetchall()
        if len(lines) != len(set(line_ids)) or len(ents) != len(set(entry_ids)):
            raise HTTPException(404, "A line or entry was not found")
        if any(r[3] != aid for r in lines) or any(r[4] != aid for r in ents):
            raise HTTPException(400, "Lines and entries must belong to the same cash account")
        if any(r[2] != "UNMATCHED" for r in lines):
            raise HTTPException(409, "A statement line chosen is already matched (or ignored)")
        if any(r[2] or r[3] != "ACTIVE" for r in ents):
            raise HTTPException(409, "A cash book entry chosen is already matched (or reversed)")
        sl, se = sum(A._d(r[1]) for r in lines), sum(A._d(r[1]) for r in ents)
        if method == "CONTRA":
            if se != 0 or len(ents) != 2:
                raise HTTPException(400, "A contra pairs two entries that cancel out")
        elif sl != se:
            raise HTTPException(400, f"The lines total {sl:,.2f} and the entries {se:,.2f}: a match must be exact (explain the difference first)")
        if method != "CONTRA" and len(lines) > 1 and len(ents) > 1:
            raise HTTPException(400, "Match one line to several entries, or several lines to one entry")
        grp = c.execute("SELECT nextval('cash_match_grp')").fetchone()[0]
        pairs = [(lid, eid) for lid in line_ids for eid in entry_ids] if line_ids else [(None, eid) for eid in entry_ids]
        for lid, eid in pairs:
            c.execute("""INSERT INTO cash_matches (account_id, grp, line_id, entry_id, score, method, matched_by, note)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (aid, grp, lid, eid, score_, method, by, note))
        if line_ids:
            c.execute("UPDATE cash_lines SET status='MATCHED' WHERE id = ANY(%s)", (line_ids,))
        c.execute("UPDATE cash_book SET matched=TRUE WHERE id = ANY(%s)", (entry_ids,))
    return grp


def locked_until(aid: int) -> date | None:
    r = db.fetch_one("SELECT max(as_at) d FROM cash_recons WHERE account_id=%s AND status='APPROVED'", (aid,))
    return r["d"] if r else None


def match(aid: int, line_ids: list[int], entry_ids: list[int], by, note: str | None = None) -> dict:
    by = A.user(by)
    if not line_ids or not entry_ids:
        raise HTTPException(400, "Choose at least one statement line and one cash book entry")
    grp = _make(aid, [int(x) for x in line_ids], [int(x) for x in entry_ids], by, "MANUAL", None, note)
    return group(grp)


def contra(e1: int, e2: int, by: str, note: str) -> int:
    a = db.fetch_one("SELECT account_id FROM cash_book WHERE id=%s", (e1,))["account_id"]
    return _make(a, [], [e1, e2], by, "CONTRA", None, note)


def group(grp: int) -> dict:
    rows = db.fetch_all("SELECT * FROM cash_matches WHERE grp=%s", (grp,))
    if not rows:
        raise HTTPException(404, "Match not found")
    lids = sorted({r["line_id"] for r in rows if r["line_id"]})
    eids = sorted({r["entry_id"] for r in rows})
    return {"grp": grp, "account_id": rows[0]["account_id"], "method": rows[0]["method"], "score": rows[0]["score"], "matched_by": rows[0]["matched_by"],
            "matched_at": rows[0]["matched_at"], "undone_at": rows[0]["undone_at"], "note": rows[0]["note"],
            "lines": db.fetch_all("SELECT * FROM cash_lines WHERE id = ANY(%s) ORDER BY id", (lids,)) if lids else [],
            "entries": db.fetch_all("SELECT * FROM cash_book WHERE id = ANY(%s) ORDER BY id", (eids,))}


def undo(grp: int, by, reason: str = "", system: bool = False) -> dict:
    by = A.user(by)
    g = group(grp)
    if g["undone_at"]:
        raise HTTPException(409, "This match was already undone")
    if not system:
        if not (reason or "").strip():
            raise HTTPException(400, "Give the reason")
        lock = locked_until(g["account_id"])
        dates = [l["book_date"] for l in g["lines"]] + [e["entry_date"] for e in g["entries"]]
        if lock and min(dates) <= lock:
            raise HTTPException(409, f"This match is part of the reconciliation signed off to {lock:%d %b %Y}: it cannot be undone")
    with db.connect() as c:
        c.execute("UPDATE cash_matches SET undone_by=%s, undone_at=now(), note=coalesce(note || '; ', '') || %s WHERE grp=%s AND undone_at IS NULL",
                  (by, f"undone: {reason}", grp))
        if g["lines"]:
            c.execute("UPDATE cash_lines SET status='UNMATCHED' WHERE id = ANY(%s)", ([l["id"] for l in g["lines"]],))
        c.execute("UPDATE cash_book SET matched=FALSE WHERE id = ANY(%s)", ([e["id"] for e in g["entries"]],))
    return group(grp)


def undo_entry(eid: int, by: str, reason: str):
    r = db.fetch_one("SELECT grp FROM cash_matches WHERE entry_id=%s AND undone_at IS NULL LIMIT 1", (eid,))
    if r:
        undo(r["grp"], by, reason, system=True)


# ------------------------------------------------------------------------------------------------ automatic matching
def auto(aid: int, by: str = "system", sync: bool = True) -> dict:
    """Match every open line that has one clear candidate at or above the auto-accept score."""
    cfg = A.settings()
    lines = _open_lines(aid)
    if not lines:
        return {"matched": 0, "open": 0}
    w = int(cfg["date_window"])
    d0, d1 = min(l["book_date"] for l in lines) - timedelta(days=w), max(l["book_date"] for l in lines) + timedelta(days=w)
    if sync:
        B.sync_receipts(aid, d0, min(d1, date.today()), by)
    entries = _open_entries(aid, d0, d1)
    taken: set[int] = set()
    n = 0
    for l in lines:
        cs = [c for c in candidates(l, [e for e in entries if e["id"] not in taken], cfg, top=3)]
        if not cs or cs[0]["score"] < float(cfg["auto_accept"]) or "amount" not in cs[0]["why"]:
            continue
        if len(cs) > 1 and cs[1]["score"] >= cs[0]["score"] - 10:
            continue                                  # two near-equal candidates: a person decides
        try:
            _make(aid, [l["id"]], [cs[0]["entry_id"]], by, "AUTO", cs[0]["score"], ", ".join(cs[0]["why"]))
        except HTTPException:
            continue
        taken.add(cs[0]["entry_id"])
        n += 1
    return {"matched": n, "open": len(lines) - n}


# ------------------------------------------------------------------------------------------------ the exceptions queue
def exceptions(aid: int, older_than: int = 0, limit: int = 300) -> dict:
    """Open statement lines with what they might be: candidates, a group of the day's receipts, or what to do instead."""
    cfg = A.settings()
    lines = db.fetch_all("""SELECT *, (current_date - book_date) age_days FROM cash_lines WHERE account_id=%s AND status='UNMATCHED'
                            AND book_date <= current_date - %s ORDER BY book_date, id LIMIT %s""", (aid, older_than, limit))
    if not lines:
        return {"lines": [], "entries": _open_entries(aid)[:limit]}
    w = int(cfg["date_window"])
    entries = _open_entries(aid, min(l["book_date"] for l in lines) - timedelta(days=w), max(l["book_date"] for l in lines) + timedelta(days=w))
    for l in lines:
        l["candidates"] = candidates(l, entries, cfg)
        l["groups"] = [] if l["candidates"] and l["candidates"][0]["score"] >= 80 else _group_sums(l, entries, w)
        txt = f"{l['details'] or ''} {l['ref'] or ''}".upper()
        l["hint"] = ("CHARGE" if A._d(l["amount"]) < 0 and re.search(r"CHARGE|FEE|COMMISSION|LEDGER FEE|EXCISE|SMS ALERT|STAMP DUTY", txt) else
                     "INTEREST" if A._d(l["amount"]) > 0 and "INTEREST" in txt else
                     "TRANSFER" if re.search(r"TRANSFER|SWEEP|SETTLEMENT|RTGS|OWN ACCOUNT", txt) else
                     "CUSTOMER" if A._d(l["amount"]) > 0 else None)
    return {"lines": lines, "entries": _open_entries(aid)[:limit]}


def resolve(line_id: int, body: dict, by) -> dict:
    """Explain an open statement line:
      CHARGE / INTEREST / OTHER   post it (to the charges or interest account, or the account given) and match it
      SUSPENSE                    money in that no one has identified: to the bank suspense account, cleared later
      CUSTOMER                    money from a customer: a receipt on their account through the customer system, then matched
      IGNORE                      not a movement (a balance line, a duplicate the bank printed): kept, with the reason"""
    by = A.user(by)
    l = db.fetch_one("SELECT * FROM cash_lines WHERE id=%s", (line_id,))
    if not l:
        raise HTTPException(404, "Statement line not found")
    if l["status"] != "UNMATCHED":
        raise HTTPException(409, "This line is already matched or explained")
    action = (body.get("action") or "").upper()
    note = (body.get("note") or "").strip() or None
    amt = A._d(l["amount"])
    cfg = A.settings()
    aid = l["account_id"]
    desc = (note or l["details"] or l["ref"] or "")[:200]
    if action in ("CHARGE", "INTEREST", "OTHER", "SUSPENSE"):
        kind = {"CHARGE": "CHARGE", "INTEREST": "INTEREST", "SUSPENSE": "SUSPENSE"}.get(action) or ("OTHER_IN" if amt > 0 else "OTHER_OUT")
        other = {"CHARGE": cfg["charges_account"], "INTEREST": cfg["interest_account"], "SUSPENSE": cfg["suspense_account"]}.get(action) \
            or (body.get("gl_account_no") or "").strip()
        if action == "OTHER" and not other:
            raise HTTPException(400, "Choose the ledger account")
        if body.get("gl_account_no") and action in ("CHARGE", "INTEREST"):
            other = body["gl_account_no"].strip()
        if action == "SUSPENSE" and amt < 0:
            raise HTTPException(400, "Only money in goes to suspense: a payment out must be explained")
        e = B.post(aid, l["book_date"], amt, kind, other, by, "STATEMENT", str(line_id), l["ref"], desc, l["payer"],
                   dims={k: body.get(k) for k in ("department", "project", "fund", "scheme", "zone") if body.get(k)},
                   manual_check=action == "OTHER")
        grp = _make(aid, [line_id], [e["id"]], by, "MANUAL", None, f"{action.lower()}: {desc}")
        return {"action": action, "entry": B.entry(e["id"]), "grp": grp}
    if action == "CUSTOMER":
        acc = (body.get("acc_no") or "").strip()
        a = A.get(aid)
        if amt <= 0:
            raise HTTPException(400, "Only money in is a customer receipt")
        if not a["receipts_channel"]:
            raise HTTPException(400, f"{a['code']} does not take customer receipts")
        if not acc:
            raise HTTPException(400, "Give the customer's account number (or send the money to suspense)")
        fn = B.RECEIPT_MAKER.get("post")
        if not fn:
            raise HTTPException(503, "The customer system is not available")
        ref = l["ref"] or f"CL{line_id}"
        res = fn(a["receipts_channel"], ref, float(amt), l["payer"], acc, l["book_date"], {"cash_line": line_id, "by": by, "note": note})
        if res.get("status") != "POSTED":
            raise HTTPException(400, f"The customer system did not take the receipt ({res.get('status')}: {res.get('message') or 'account not found'})")
        B.sync_receipts(aid, l["book_date"] - timedelta(days=3), max(l["book_date"], date.today()), by)
        e = db.fetch_one("""SELECT id FROM cash_book WHERE account_id=%s AND source='CIS_RECEIPT' AND status='ACTIVE' AND NOT matched AND amount=%s
                            AND (upper(ref)=upper(%s) OR upper(source_ref)=upper(%s)) ORDER BY id DESC LIMIT 1""", (aid, amt, ref, ref))
        if not e:
            return {"action": action, "receipt_no": res.get("receipt_no"), "note": "Receipt posted; it will be matched when the cash book is next read"}
        grp = _make(aid, [line_id], [e["id"]], by, "MANUAL", None, f"receipted to {acc}")
        return {"action": action, "receipt_no": res.get("receipt_no"), "grp": grp}
    if action == "IGNORE":
        if not note or len(note) < 5:
            raise HTTPException(400, "Say why the line is not a movement")
        db.execute("UPDATE cash_lines SET status='IGNORED', note=%s WHERE id=%s AND status='UNMATCHED'", (f"{note} — {by}", line_id))
        return {"action": action}
    raise HTTPException(400, "Unknown action")


def unignore(line_id: int, by) -> dict:
    by = A.user(by)
    l = db.fetch_one("SELECT * FROM cash_lines WHERE id=%s", (line_id,))
    if not l or l["status"] != "IGNORED":
        raise HTTPException(400, "Only an ignored line is brought back")
    lock = locked_until(l["account_id"])
    if lock and l["book_date"] <= lock:
        raise HTTPException(409, f"The line is inside the reconciliation signed off to {lock:%d %b %Y}")
    db.execute("UPDATE cash_lines SET status='UNMATCHED', note=coalesce(note,'') || %s WHERE id=%s", (f" (brought back by {by})", line_id))
    return {"ok": True}


def lines(aid: int, status: str = "", d0: date | None = None, d1: date | None = None, q: str = "", limit: int = 1000) -> list[dict]:
    return db.fetch_all("""
        SELECT l.*, (SELECT grp FROM cash_matches m WHERE m.line_id=l.id AND m.undone_at IS NULL LIMIT 1) match_grp,
               (SELECT method FROM cash_matches m WHERE m.line_id=l.id AND m.undone_at IS NULL LIMIT 1) match_method,
               (SELECT score FROM cash_matches m WHERE m.line_id=l.id AND m.undone_at IS NULL LIMIT 1) match_score
        FROM cash_lines l WHERE l.account_id=%(a)s AND (%(st)s = '' OR l.status=%(st)s)
          AND (%(d0)s::date IS NULL OR l.book_date >= %(d0)s) AND (%(d1)s::date IS NULL OR l.book_date <= %(d1)s)
          AND (%(q)s = '' OR l.ref ILIKE %(p)s OR l.details ILIKE %(p)s OR l.payer ILIKE %(p)s OR l.amount::text = %(q)s)
        ORDER BY l.book_date DESC, l.id DESC LIMIT %(n)s""",
                        {"a": aid, "st": (status or "").upper(), "d0": d0, "d1": d1, "q": q.strip(), "p": f"%{q.strip()}%", "n": limit})


def stats(aid: int) -> dict:
    r = db.fetch_one("""SELECT count(*) FILTER (WHERE status='MATCHED') matched, count(*) FILTER (WHERE status='UNMATCHED') open,
                               count(*) FILTER (WHERE status='IGNORED') ignored, count(*) total FROM cash_lines WHERE account_id=%s""", (aid,))
    m = db.fetch_one("""SELECT count(DISTINCT grp) FILTER (WHERE method='AUTO') auto, count(DISTINCT grp) FILTER (WHERE method='MANUAL') manual
                        FROM cash_matches WHERE account_id=%s AND undone_at IS NULL""", (aid,))
    r.update(m)
    r["auto_rate"] = round(100 * (m["auto"] or 0) / max(1, (m["auto"] or 0) + (m["manual"] or 0)), 1)
    return r

