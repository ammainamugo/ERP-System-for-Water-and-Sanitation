"""Votes, availability, commitments, the posting guard and overrides.

  budget     the approved version in force (perf.budget.current), the whole year (basis ANNUAL) or the months to date (YTD)
  actual     per month: the figure the budget monitoring holds (trial balance or typed) where there is one, else what the posting
             engine has posted through the accounts mapped to the line (debit − credit)
  committed  open requisitions, orders and contracts not yet spent
  available  budget − actual − committed

The posting guard (registered with gl.posting) runs inside every posting of a spending source, after the vote locks: postings
that would take a vote past 100 % are refused when posting control is ENFORCE (journals, petty cash, other payments; payables
later), warned otherwise; 80 % warns. A commitment names the posting that will spend it, so it is not counted twice.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from psycopg.rows import dict_row

from .. import db
from ..approvals import service as S
from ..gl import coa
from ..gl import posting as P
from ..perf import budget as PB
from ..perf import periods

CENT = Decimal("0.01")
DEFAULTS = {
    "posting_mode": "WARN",            # OFF | WARN | ENFORCE: postings over budget (journals, petty cash, payments)
    "requisition_mode": "ENFORCE",     # WARN | ENFORCE: requisitions and orders over budget
    "warn_pct": 80,
    "stop_pct": 100,
    "basis": "ANNUAL",                 # ANNUAL: the year's budget; YTD: the months up to the one spent in
    "controlled_types": ["EXPENSE", "CAPEX"],
    "unbudgeted": "WARN",              # ALLOW | WARN | BLOCK: an expense account with no budget line
    "watched_sources": ["journal", "cash", "cash_imprest", "payables", "procurement"],
    "blocking": ["journal", "cash:CASH_PETTY_EXPENSE", "cash:CASH_OTHER_OUT", "payables", "procurement"],
}


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


# ------------------------------------------------------------------------------------------------ settings
def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM bc_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k == "posting_mode" and v not in ("OFF", "WARN", "ENFORCE") or k == "requisition_mode" and v not in ("WARN", "ENFORCE") \
                or k == "basis" and v not in ("ANNUAL", "YTD") or k == "unbudgeted" and v not in ("ALLOW", "WARN", "BLOCK"):
            raise HTTPException(400, f"{k}: not a choice")
        if k in ("warn_pct", "stop_pct"):
            v = float(v)
            if not 1 <= v <= 200:
                raise HTTPException(400, "Percentages run from 1 to 200")
        db.execute("""INSERT INTO bc_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
        log(None, None, "SETTING", None, None, None, {k: v}, by)
    s = settings()
    if float(s["warn_pct"]) >= float(s["stop_pct"]):
        raise HTTPException(400, "The warning comes before the stop")
    return s


def log(fy, code, action, source, ref, amount, detail, by, cur=None):
    sql = "INSERT INTO bc_events (fy, code, action, source, source_ref, amount, detail, by_user) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"
    args = (fy, code, action, source, ref, amount, json.dumps(detail, default=str) if detail is not None else None, by)
    if cur is not None:
        cur.execute(sql, args)
    else:
        db.execute(sql, args)


# ------------------------------------------------------------------------------------------------ budget and actuals
def budget_lines(fy: int) -> dict:
    v = PB.current(fy)
    if not v:
        return {}
    out = {}
    for ln in PB.lines(v["id"]):
        ln = dict(ln)
        ln["months"] = [float(x or 0) for x in ln["months"]]
        ln["total"] = sum(ln["months"])
        out[ln["code"]] = ln
    return out


def original_lines(fy: int) -> dict:
    v = PB.original(fy)
    if not v:
        return {}
    return {ln["code"]: {**ln, "months": [float(x or 0) for x in ln["months"]]} for ln in PB.lines(v["id"])}


def actual_months(fy: int, lines: dict, cur=None, exclude: tuple[str, str] | None = None) -> dict:
    """{code: [12 monthly actuals]}: the budget monitoring's own figure for a month (trial balance, typed) where it holds one, else
    the posting engine's."""
    if not lines:
        return {}
    held = PB.line_actuals(fy, {c: {**ln, "auto_source": ln.get("auto_source") if ln["line_type"] == "INCOME" else None} for c, ln in lines.items()})
    gl = P.budget_line_actuals(periods.fy_start(fy), periods.fy_end(fy), list(lines), cur, exclude)
    ms = periods.months(fy)
    out = {}
    for code, ln in lines.items():
        sign = -1 if ln["line_type"] == "INCOME" else 1
        out[code] = [float(held[code][i]) if held.get(code) and held[code][i] is not None else float(sign * gl.get((code, ms[i]), 0)) for i in range(12)]
    return out


def committed(fy: int, codes: list[str], cur=None, exclude: tuple[str, str] | None = None, split: bool = False):
    """Open commitments per vote. exclude: the posting being checked (source, source_id); commitments waiting for it (their
    consume_source equal and consume_ref equal to the posting's id or a prefix of it before a "/", e.g. PO-1 for PO-1/GRN-3) are
    returned apart when split, so the caller counts only what this posting does not spend of them."""
    src, sid = exclude or ("~none~", "~none~")
    sql = """SELECT code, sum(amount - consumed) FILTER (WHERE NOT mine) s, sum(amount - consumed) FILTER (WHERE mine) m FROM (
               SELECT code, amount, consumed, coalesce(consume_source = %s AND (%s = consume_ref OR %s LIKE consume_ref || '/%%'), FALSE) AS mine
               FROM bc_commitments WHERE fy=%s AND status='OPEN' AND code = ANY(%s)) x GROUP BY code"""
    args = (src, sid, sid, fy, codes)
    if cur is not None:
        cur.execute(sql, args)
        rows = cur.fetchall()
    else:
        rows = db.fetch_all(sql, args)
    other = {r["code"]: _d(r["s"]) for r in rows}
    mine = {r["code"]: _d(r["m"]) for r in rows}
    return (other, mine) if split else {c: other.get(c, _d(0)) + mine.get(c, _d(0)) for c in set(other) | set(mine)} if not exclude else other


def _budget_for(ln: dict, basis: str, month_idx: int | None) -> Decimal:
    if basis == "YTD" and month_idx is not None:
        return _d(sum(ln["months"][: month_idx + 1]))
    return _d(ln["total"])


def votes(fy: int, dept: str | None = None, q: str = "", codes: list[str] | None = None) -> list[dict]:
    """Every controlled vote with its budget, actual, commitments, what is left and how much is used."""
    cfg = settings()
    ls = {c: ln for c, ln in budget_lines(fy).items() if ln["line_type"] in cfg["controlled_types"]
          and (not dept or (ln.get("dept") or "") == dept) and (not codes or c in codes)
          and (not q or q.lower() in (c + " " + ln["name"] + " " + (ln.get("grp") or "")).lower())}
    if not ls:
        return []
    act = actual_months(fy, ls)
    com = committed(fy, list(ls))
    mi = periods.month_index(date.today()) if periods.fy_of(date.today()) == fy else (11 if fy < periods.fy_of(date.today()) else 0)
    out = []
    for code, ln in sorted(ls.items(), key=lambda kv: (kv[1]["sort"], kv[0])):
        b = _budget_for(ln, cfg["basis"], mi)
        a = _d(sum(act[code]))
        c = com.get(code, _d(0))
        used = a + c
        pct = float(used / b * 100) if b else (100.0 if used else 0.0)
        out.append({"fy": fy, "code": code, "name": ln["name"], "grp": ln["grp"], "section": ln["section"], "dept": ln.get("dept"), "type": ln["line_type"],
                    "budget": b, "annual": _d(ln["total"]), "actual": a, "committed": c, "available": b - used, "pct": round(pct, 1),
                    "status": "OVER" if pct > float(cfg["stop_pct"]) or (b <= 0 and used > 0) else "WARN" if pct >= float(cfg["warn_pct"]) else "OK",
                    "months": ln["months"], "actual_months": act[code]})
    return out


# ------------------------------------------------------------------------------------------------ evaluating a need
def _lock(cur, fy: int, codes):
    for c in sorted(set(codes)):
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"bc:{fy}:{c}",))


def evaluate(fy: int, needs: dict, month: date | None = None, cur=None, exclude: tuple[str, str] | None = None) -> list[dict]:
    """What spending `needs` ({code: amount}) would do to each vote. Rows: budget, actual, committed, available before, this,
    available after, % used after, OK / WARN / OVER / UNBUDGETED."""
    cfg = settings()
    ls = budget_lines(fy)
    rows = []
    codes = [c for c in needs if c in ls]
    act = actual_months(fy, {c: ls[c] for c in codes}, cur, exclude) if codes else {}
    com, mine = committed(fy, codes, cur, exclude, split=True) if codes else ({}, {})
    mi = periods.month_index(month) if month and periods.fy_of(month) == fy else None
    for code, amt in needs.items():
        amt = _d(amt)
        ln = ls.get(code)
        if not ln:
            rows.append({"code": code, "name": "(not in the approved budget)", "this": amt, "status": "UNBUDGETED", "budget": _d(0), "available": _d(0),
                         "available_after": -amt, "pct_after": None})
            continue
        b = _budget_for(ln, cfg["basis"], mi)
        a = _d(sum(act[code][: (mi + 1) if (mi is not None and cfg["basis"] == "YTD") else 12]))
        c = com.get(code, _d(0)) + max(mine.get(code, _d(0)) - amt, _d(0))   # what this spends of its own commitment is not counted twice
        before = b - a - c - min(mine.get(code, _d(0)), amt)
        after = before - amt + min(mine.get(code, _d(0)), amt)
        pct = float((a + c + amt) / b * 100) if b else (999.0 if amt > 0 else 0.0)
        status = "OVER" if (pct > float(cfg["stop_pct"]) and amt > 0) else "WARN" if pct >= float(cfg["warn_pct"]) and amt > 0 else "OK"
        rows.append({"code": code, "name": ln["name"], "dept": ln.get("dept"), "budget": b, "actual": a, "committed": c, "available": before,
                     "this": amt, "available_after": after, "pct_after": round(pct, 1), "status": status,
                     "over_by": max(_d(-after - b * (Decimal(str(cfg["stop_pct"])) / 100 - 1)), _d(0)) if status == "OVER" else _d(0)})
    return rows


def _overrides(cur, rows: list[dict], fy: int, source: str, ref: str, by: str) -> list[dict]:
    """Over-budget rows lifted by an approved override for this very document."""
    for r in rows:
        if r["status"] != "OVER":
            continue
        cur.execute("""SELECT id, override_no, amount FROM bc_overrides WHERE fy=%s AND code=%s AND source=%s AND source_ref=%s AND status='APPROVED'
                       ORDER BY id DESC LIMIT 1""", (fy, r["code"], source, ref))
        o = cur.fetchone()
        if o and _d(o["amount"]) >= _d(r["over_by"]):
            cur.execute("UPDATE bc_overrides SET status='USED', used_at=now() WHERE id=%s", (o["id"],))
            r["status"] = "OVERRIDDEN"
            r["override"] = o["override_no"]
            log(fy, r["code"], "OVERRIDE_USED", source, ref, r["this"], {"override": o["override_no"], "over_by": r["over_by"]}, by, cur)
    return rows


def _message(rows: list[dict]) -> str:
    over = [r for r in rows if r["status"] in ("OVER", "UNBUDGETED")]
    parts = [(f"{r['code']} {r['name']}: {r['available']:,.2f} left, this needs {r['this']:,.2f}" if r["status"] == "OVER"
              else f"{r['code']} is not in the approved budget") for r in over]
    return "Over budget — " + "; ".join(parts) + ". Ask the finance manager for an override (Budget control → Overrides), or reallocate."


# ------------------------------------------------------------------------------------------------ commitments
def reserve(source: str, ref: str, fy: int, needs: dict, by, stage: str = "COMMIT", dept: str | None = None, month: date | None = None,
            consume: tuple[str, str] | None = None, enforce: bool | None = None, note: str | None = None) -> list[dict]:
    """Reserve budget for a document, all votes or none: locks the votes, checks, and writes the commitments in one transaction
    (two documents racing for the last of a vote are served one after the other; the second sees the first)."""
    by = user(by)
    needs = {c: _d(a) for c, a in needs.items() if _d(a) > 0}
    if not needs:
        raise HTTPException(400, "Nothing to reserve")
    enforce = settings()["requisition_mode"] == "ENFORCE" if enforce is None else enforce
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        _lock(cur, fy, needs)
        cur.execute("SELECT 1 FROM bc_commitments WHERE source=%s AND source_ref=%s AND status='OPEN' LIMIT 1", (source, ref))
        if cur.fetchone():
            raise HTTPException(409, f"{source} {ref} already holds budget")
        rows = _overrides(cur, evaluate(fy, needs, month, cur, consume), fy, source, ref, by)
        if enforce and any(r["status"] in ("OVER", "UNBUDGETED") for r in rows):
            log(fy, None, "BLOCK", source, ref, sum(needs.values()), {"rows": rows}, by)
            raise HTTPException(409, _message(rows))
        for r in rows:
            cur.execute("""INSERT INTO bc_commitments (fy, code, source, source_ref, stage, amount, consume_source, consume_ref, dept, note, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (source, source_ref, code) DO UPDATE SET amount=EXCLUDED.amount, status='OPEN', consumed=0, closed_by=NULL, closed_at=NULL""",
                        (fy, r["code"], source, ref, stage, r["this"], (consume or (None, None))[0], (consume or (None, None))[1], dept, note, by))
            log(fy, r["code"], "RESERVE", source, ref, r["this"], {"status": r["status"], "pct_after": r["pct_after"]}, by, cur)
    return rows


def release(source: str, ref: str, by, reason: str) -> int:
    """Give the budget back (a cancelled requisition or order)."""
    by = user(by)
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""UPDATE bc_commitments SET status='RELEASED', closed_by=%s, closed_at=now(), note=coalesce(note || '; ', '') || %s
                       WHERE source=%s AND source_ref=%s AND status='OPEN' RETURNING fy, code, amount - consumed left""", (by, reason, source, ref))
        rows = cur.fetchall()
        for r in rows:
            log(r["fy"], r["code"], "RELEASE", source, ref, r["left"], {"reason": reason}, by, cur)
    return len(rows)


def transfer(from_source: str, from_ref: str, to_source: str, to_ref: str, fy: int, needs: dict, by, consume: tuple[str, str] | None = None) -> list[dict]:
    """An order takes over its requisition's reservation: the requisition's commitment closes, the order's opens; only an increase
    over what the requisition held is checked against the budget."""
    by = user(by)
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        _lock(cur, fy, needs)
        cur.execute("SELECT * FROM bc_commitments WHERE source=%s AND source_ref=%s AND status='OPEN' FOR UPDATE", (from_source, from_ref))
        held = {r["code"]: r for r in cur.fetchall()}
        extra = {c: _d(a) - (_d(held[c]["amount"]) - _d(held[c]["consumed"]) if c in held else 0) for c, a in needs.items()}
        rows = evaluate(fy, {c: x for c, x in extra.items() if x > 0}, None, cur, consume) if any(x > 0 for x in extra.values()) else []
        rows = _overrides(cur, rows, fy, to_source, to_ref, by)
        if settings()["requisition_mode"] == "ENFORCE" and any(r["status"] in ("OVER", "UNBUDGETED") for r in rows):
            raise HTTPException(409, _message(rows))
        for code, r in held.items():
            cur.execute("UPDATE bc_commitments SET status='CLOSED', closed_by=%s, closed_at=now(), note=coalesce(note || '; ','') || %s WHERE id=%s",
                        (by, f"taken over by {to_source} {to_ref}", r["id"]))
        for code, a in needs.items():
            cur.execute("""INSERT INTO bc_commitments (fy, code, source, source_ref, stage, amount, consume_source, consume_ref, parent_id, created_by)
                           VALUES (%s,%s,%s,%s,'COMMIT',%s,%s,%s,%s,%s)""",
                        (fy, code, to_source, to_ref, _d(a), (consume or (None, None))[0], (consume or (None, None))[1], held.get(code, {}).get("id"), by))
            log(fy, code, "TRANSFER", to_source, to_ref, _d(a), {"from": f"{from_source} {from_ref}"}, by, cur)
    return rows


def consume(source: str, ref: str, code: str, amount, by) -> dict:
    """Spending that a commitment was waiting for has posted: the commitment shrinks, and closes when spent."""
    by = user(by)
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""SELECT * FROM bc_commitments WHERE source=%s AND source_ref=%s AND code=%s AND (status='OPEN' OR (%s < 0 AND status='CLOSED'))
                       ORDER BY id DESC LIMIT 1 FOR UPDATE""", (source, ref, code, _d(amount)))
        c = cur.fetchone()
        if not c:
            raise HTTPException(404, "No open commitment")
        used = max(min(_d(c["consumed"]) + _d(amount), _d(c["amount"])), _d(0))      # negative: spending undone (a GRN reversed)
        cur.execute("UPDATE bc_commitments SET consumed=%s, status=CASE WHEN %s >= amount THEN 'CLOSED' ELSE 'OPEN' END, "
                    "closed_at=CASE WHEN %s >= amount THEN now() END, closed_by=CASE WHEN %s >= amount THEN %s END WHERE id=%s RETURNING *",
                    (used, used, used, used, by, c["id"]))
        out = cur.fetchone()
        log(c["fy"], code, "CONSUME", source, ref, _d(amount), None, by, cur)
    return out


def commitments(fy: int | None = None, code: str | None = None, status: str = "OPEN", source: str = "", limit: int = 1000) -> list[dict]:
    return db.fetch_all("""SELECT *, amount - consumed open_amount FROM bc_commitments WHERE (%s::int IS NULL OR fy=%s) AND (%s::text IS NULL OR code=%s)
                           AND (%s='' OR status=%s) AND (%s='' OR source=%s) ORDER BY created_at DESC LIMIT %s""",
                        (fy, fy, code, code, status, status, source, source, limit))


def commitments_of(source: str, ref: str) -> list[dict]:
    return db.fetch_all("SELECT code, amount, consumed, status FROM bc_commitments WHERE source=%s AND source_ref=%s ORDER BY code", (source, ref))


def events(fy: int | None = None, code: str | None = None, limit: int = 300) -> list[dict]:
    return db.fetch_all("""SELECT * FROM bc_events WHERE (%s::int IS NULL OR fy=%s) AND (%s::text IS NULL OR code=%s) ORDER BY at DESC LIMIT %s""",
                        (fy, fy, code, code, limit))


# ------------------------------------------------------------------------------------------------ the posting guard
def _needs_from_lines(lines: list[dict], cur) -> tuple[dict, list[str]]:
    accs = sorted({l["account_no"] for l in lines})
    mapped = P.budget_lines_of(accs, cur)
    needs: dict[str, Decimal] = {}
    unmapped = []
    for l in lines:
        code = mapped.get(l["account_no"])
        net = _d(l.get("debit")) - _d(l.get("credit"))
        if code:
            needs[code] = needs.get(code, _d(0)) + net
        elif net > 0 and coa.account(l["account_no"])["class"] == "EXPENSE":
            unmapped.append(l["account_no"])
    return needs, sorted(set(unmapped))


@P.guard
def _guard(cur, ev: dict) -> list[str]:
    cfg = settings()
    if cfg["posting_mode"] == "OFF" or ev["source"] not in cfg["watched_sources"]:
        return []
    fy = periods.fy_of(ev["posting_date"])
    ls = budget_lines(fy)
    if not ls:
        return []
    needs, unmapped = _needs_from_lines(ev["lines"], cur)
    needs = {c: a for c, a in needs.items() if a > 0 and (c not in ls or ls[c]["line_type"] in cfg["controlled_types"])}
    blocking = cfg["posting_mode"] == "ENFORCE" and (ev["source"] in cfg["blocking"] or f"{ev['source']}:{ev['event_type']}" in cfg["blocking"])
    notes = []
    if unmapped and cfg["unbudgeted"] != "ALLOW":
        msg = f"Expense account(s) {', '.join(unmapped)} have no budget line"
        if cfg["unbudgeted"] == "BLOCK" and blocking:
            raise HTTPException(409, msg + ": map them to a budget line before spending through them")
        notes.append(msg)
    if not needs:
        return notes
    _lock(cur, fy, needs)
    rows = _overrides(cur, evaluate(fy, needs, ev["posting_date"], cur, (ev["source"], ev["source_id"])), fy, ev["source"], ev["source_id"], ev["by"])
    bad = [r for r in rows if r["status"] in ("OVER", "UNBUDGETED")]
    if bad and blocking:
        log(fy, None, "BLOCK", ev["source"], ev["source_id"], sum(needs.values()), {"rows": rows}, ev["by"])     # kept: its own connection
        raise HTTPException(409, _message(rows))
    for r in rows:
        if r["status"] in ("WARN", "OVER", "UNBUDGETED", "OVERRIDDEN"):
            log(fy, r["code"], "WARN" if r["status"] == "WARN" else r["status"], ev["source"], ev["source_id"], r["this"], {"pct_after": r["pct_after"]},
                ev["by"], cur)
            notes.append(f"{r['code']} {r['name']}: {r['pct_after']}% of the budget used after this" if r["status"] in ("WARN", "OVERRIDDEN", "OVER")
                         else f"{r['code']} is not in the approved budget")
    return notes


def check_lines(lines: list[dict], on: date, source: str = "journal", ref: str = "") -> list[dict]:
    """Preview: what posting these lines on that day would do to the votes (nothing is written)."""
    fy = periods.fy_of(on)
    clean = [{"account_no": str(l.get("account_no") or "").strip(), "debit": _d(l.get("debit")), "credit": _d(l.get("credit"))} for l in lines if l.get("account_no")]
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        needs, unmapped = _needs_from_lines(clean, cur)
        rows = evaluate(fy, {c: a for c, a in needs.items() if a > 0}, on, cur, (source, ref) if ref else None)
    return rows + [{"code": None, "account_no": a, "status": "UNMAPPED", "name": f"{a} has no budget line"} for a in unmapped]


# ------------------------------------------------------------------------------------------------ overrides
def override_get(oid: int) -> dict:
    o = db.fetch_one("SELECT * FROM bc_overrides WHERE id=%s", (oid,))
    if not o:
        raise HTTPException(404, "Override not found")
    o["levels_given"] = S.pending("budget_override", o["override_no"])
    return o


def override_request(body: dict, by) -> dict:
    by = user(by)
    code = (body.get("code") or "").strip()
    source, ref = (body.get("source") or "").strip(), (body.get("source_ref") or "").strip()
    fy = int(body.get("fy") or periods.fy_of(date.today()))
    amt = _d(body.get("amount"))
    reason = (body.get("reason") or "").strip()
    if not code or not source or not ref:
        raise HTTPException(400, "Name the vote and the document (source and reference)")
    if code not in budget_lines(fy):
        raise HTTPException(400, f"{code} is not a vote of FY {periods.fy_label(fy)}: add it in a budget revision instead")
    if amt <= 0 or len(reason) < 15:
        raise HTTPException(400, "Give how far over it may go and why (at least a sentence)")
    if db.fetch_one("SELECT 1 FROM bc_overrides WHERE source=%s AND source_ref=%s AND code=%s AND status IN ('REQUESTED','APPROVED')", (source, ref, code)):
        raise HTTPException(409, "An override for this document and vote is already asked for")
    with db.connect() as c:
        no = f"BO-{date.today().year}-{c.execute('SELECT nextval(%s)', ('bc_override_seq',)).fetchone()[0]:05d}"
        oid = c.execute("""INSERT INTO bc_overrides (override_no, fy, code, source, source_ref, amount, reason, funding, requested_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, fy, code, source, ref, amt, reason, (body.get("funding") or "").strip() or None, by)).fetchone()[0]
    return override_get(oid)


def override_approve(oid: int, by, note: str | None = None) -> dict:
    by = user(by)
    o = override_get(oid)
    if o["status"] != "REQUESTED":
        raise HTTPException(409, f"The override is {o['status'].lower()}")

    def do():
        db.execute("UPDATE bc_overrides SET status='APPROVED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, oid))
        log(o["fy"], o["code"], "OVERRIDE", o["source"], o["source_ref"], o["amount"], {"override": o["override_no"]}, by)
        return override_get(oid)
    return S.gated("budget_override", o["override_no"], by, do, note, maker=o["requested_by"], what="asked for the override", amount=o["amount"])


def override_reject(oid: int, by, note: str) -> dict:
    by = user(by)
    o = override_get(oid)
    if o["status"] != "REQUESTED":
        raise HTTPException(409, f"The override is {o['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(o["requested_by"], by, "asked for the override", "budget_override", o["override_no"])
    db.execute("UPDATE bc_overrides SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), oid))
    S.reset("budget_override", o["override_no"], by, "rejected")
    return override_get(oid)


def overrides(status: str = "") -> list[dict]:
    return db.fetch_all("SELECT * FROM bc_overrides WHERE (%s='' OR status=%s) ORDER BY requested_at DESC LIMIT 300", (status, status))
