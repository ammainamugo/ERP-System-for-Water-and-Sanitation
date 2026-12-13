"""The posting engine (v4.14, ERP roadmap Phase 0): one ledger that every module posts to.

A module describes what happened as an event (source, source_id, version, lines) and calls post_event. The engine
  * is idempotent: the same (source, source_id, version) is posted once; asking again returns the posting already made;
  * keeps history: a higher version first reverses the version standing (a REVERSAL posting with every line swapped), then
    posts the new one, so the ledger always shows what was posted, when, and what replaced it;
  * refuses closed periods, unknown or non-posting accounts and unbalanced events (the database checks balance again at
    commit, and refuses any change to a posted line);
  * carries the dimensions (scheme, zone, department, fund, project) on every line.

Which accounts an event goes to is data, not code: posting_rules (event type + bill type / category / account -> debit and
credit account), edited by finance. resolve() picks the matching rule with the lowest priority number.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from psycopg.rows import dict_row

from .. import db
from ..perf import periods
from . import coa

DIMS = ("scheme", "zone", "department", "fund", "project", "dim6", "dim7", "bill_type")
CENT = Decimal("0.01")


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT)


def month_key(period: date) -> str:
    return period.strftime("%Y-%m")


# ------------------------------------------------------------------------------------------------ periods
def period_status(period: date) -> str:
    r = db.fetch_one("SELECT status FROM gl_periods WHERE period=%s", (periods.first_of(period),))
    return r["status"] if r else "OPEN"


def set_period(period: date, status: str, by: str, note: str | None = None) -> dict:
    if status not in ("OPEN", "CLOSED"):
        raise HTTPException(400, "Status is OPEN or CLOSED")
    p = periods.first_of(period)
    db.execute("""INSERT INTO gl_periods (period, status, changed_by, changed_at, note) VALUES (%s,%s,%s,now(),%s)
                  ON CONFLICT (period) DO UPDATE SET status=EXCLUDED.status, changed_by=EXCLUDED.changed_by, changed_at=now(), note=EXCLUDED.note""",
               (p, status, by, note))
    return {"period": p, "status": status}


def period_list() -> list[dict]:
    return db.fetch_all("""
        WITH m AS (SELECT DISTINCT period FROM gl_postings UNION SELECT period FROM gl_periods)
        SELECT m.period, coalesce(p.status, 'OPEN') status, p.changed_by, p.changed_at, p.note,
               (SELECT count(*) FROM gl_postings g WHERE g.period=m.period) postings
        FROM m LEFT JOIN gl_periods p USING (period) ORDER BY m.period DESC""")


# ------------------------------------------------------------------------------------------------ settings (v4.16)
def auto_settings() -> dict:
    """Automatic posting after uploads: on unless switched off; only months from `from` (default: the earliest month already
    posted, so a history file never posts years of pre-ERP months)."""
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM gl_settings WHERE key IN ('auto_post', 'auto_post_from')")}
    start = vals.get("auto_post_from")
    if not start:
        r = db.fetch_one("SELECT min(period) p FROM gl_postings WHERE kind='ORIGINAL'")
        start = r["p"].isoformat() if r and r["p"] else None
    meta = db.fetch_one("SELECT updated_by, updated_at FROM gl_settings WHERE key='auto_post'")
    return {"auto_post": bool(vals.get("auto_post", True)), "from": periods.parse_month(start) if start else None,
            "from_set": bool(vals.get("auto_post_from")), "updated_by": (meta or {}).get("updated_by"), "updated_at": (meta or {}).get("updated_at")}


def save_auto_settings(body: dict, by: str) -> dict:
    if "auto_post" in body:
        db.execute("""INSERT INTO gl_settings (key, value, updated_by) VALUES ('auto_post', %s, %s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                   (json.dumps(bool(body["auto_post"])), by))
    if "from" in body:
        v = periods.parse_month(body["from"]).isoformat() if body.get("from") else None
        if v is None:
            db.execute("DELETE FROM gl_settings WHERE key='auto_post_from'")
        else:
            db.execute("""INSERT INTO gl_settings (key, value, updated_by) VALUES ('auto_post_from', %s, %s)
                          ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                       (json.dumps(v), by))
    return auto_settings()


# ------------------------------------------------------------------------------------------------ rules
# The billing rules seeded in v4.14, checked against FY 2025/26 Business Central income (bill type, category pattern, customer
# account, priority, debit, credit, note). Lowest priority number wins; the last one catches anything not mapped.
SEED_BILLING = [
    ('Water Bill', None, '10102120', 10, 'P-1200', '1001110', 'Keroche Industries water'),
    ('Sewer Bill', None, '10102120', 10, 'P-1200', '1001205', 'Keroche sewer'),
    ('Sewer Bill', None, '10102727', 10, 'P-1200', '1001205', 'Keroche sewer'),
    ('Sewer Bill', None, '10601435', 10, 'P-1200', '1001205', 'Keroche sewer'),
    ('Water Bill', '%BULK%', None, 20, 'P-1200', '1001135', None),
    ('Water Bill', 'WATER KIOSK%', None, 20, 'P-1200', '1001132', 'kiosks, prepaid and post-paid'),
    ('Water Bill', None, None, 50, 'P-1200', '1001120', None),
    ('Sewer Bill', None, None, 50, 'P-1200', '1001200', None),
    ('Sanitation Levy', None, None, 50, 'P-1200', '1001260', None),
    ('Material / Fittings', None, None, 50, 'P-1200', '1001250', None),
    ('New connection water', None, None, 50, 'P-1200', '1001180', None),
    ('Sewer-connection', None, None, 50, 'P-1200', '1001220', None),
    ('Reconnection fee water', None, None, 50, 'P-1200', '1001171', None),
    ('Reconnection Request', None, None, 50, 'P-1200', '1001171', 'ties to BC water reconnections'),
    ('Reconnection fee sewer', None, None, 50, 'P-1200', '1001172', None),
    ('EXHAUSTER', None, None, 50, 'P-1200', '1001240', None),
    ('Exhauster services', None, None, 50, 'P-1200', '1001240', None),
    ('Illegal connection penalties (water related)', None, None, 50, 'P-1200', '1001160', None),
    ('Illegal connection penalties(sewer related)', None, None, 50, 'P-1200', '1001230', None),
    ('stolen meters', None, None, 50, 'P-1200', '1001277', None),
    ('METER TEST', None, None, 50, 'P-1200', '1001140', None),
    ('Sewer unblocking', None, None, 50, 'P-1200', '1001210', None),
    ('Water Kiosk Renewal Fee', None, None, 50, 'P-1200', '1001270', None),
    ('Tender Application Fee', None, None, 50, 'P-1200', '1002000', None),
    ('Turn off fee', None, None, 50, 'P-1200', '1001279', 'ties to BC Closure of Account'),
    ('Turn on fee', None, None, 50, 'P-1200', '1001279', 'ties to BC Closure of Account'),
    ('MISCELLANEOUS', None, None, 50, 'P-1200', '1001266', 'BC shows this account as a debit: check with finance'),
    ('Mainline interference', None, None, 50, 'P-1200', '1001245', 'BC shows Surcharges as a debit of the same amount: check with finance'),
    ('Deposit', None, None, 50, 'P-1200', 'P-2300', 'a liability, not income'),
    (None, None, None, 999, 'P-1200', 'P-9999', 'anything not mapped above goes to suspense'),
]


# v4.15 (event type, channel, priority, debit, credit, note)
SEED_OTHER = [
    ("RECEIPT", "MPESA", 50, "P-1110", "P-1200", "M-Pesa receipts (a Safaricom transaction code)"),
    ("RECEIPT", None, 999, "P-1120", "P-1200", "every other receipt: bank, cheque, cash deposit"),
    ("ADJUSTMENT", None, 999, "P-1200", "1001282", "credit and debit notes, signed; ties to Business Central billing adjustments"),
]


def seed_rules() -> int:
    """Add the seed rules that are missing and whose accounts exist (a fresh install has no Business Central chart until the
    first trial balance is uploaded). A rule finance has changed or switched off is matched by its bill type / category /
    account and never added again."""
    have = {(r["event_type"], r["bill_type"], r["category_like"], r["acc_no"], r["channel"])
            for r in db.fetch_all("SELECT event_type, bill_type, category_like, acc_no, channel FROM posting_rules")}
    accts = {r["account_no"] for r in db.fetch_all("SELECT account_no FROM gl_accounts WHERE kind='POSTING'")}
    want = [("BILLING", bt, cat, acc, None, prio, dr, cr, note) for bt, cat, acc, prio, dr, cr, note in SEED_BILLING]
    want += [(ev, None, None, None, ch, prio, dr, cr, note) for ev, ch, prio, dr, cr, note in SEED_OTHER]
    n = 0
    for ev, bt, cat, acc, ch, prio, dr, cr, note in want:
        if (ev, bt, cat, acc, ch) in have or dr not in accts or cr not in accts:
            continue
        db.execute("""INSERT INTO posting_rules (event_type, bill_type, category_like, acc_no, channel, priority, debit_account, credit_account, note, updated_by)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed')""", (ev, bt, cat, acc, ch, prio, dr, cr, note))
        n += 1
    return n


def rules(event_type: str | None = None) -> list[dict]:
    return db.fetch_all("""SELECT r.*, d.name debit_name, c.name credit_name, d.provisional debit_provisional, c.provisional credit_provisional
                           FROM posting_rules r JOIN gl_accounts d ON d.account_no=r.debit_account JOIN gl_accounts c ON c.account_no=r.credit_account
                           WHERE (%(e)s::text IS NULL OR r.event_type=%(e)s) ORDER BY array_position(ARRAY['BILLING','RECEIPT','ADJUSTMENT'], r.event_type), r.event_type, r.priority,
                                    r.bill_type NULLS LAST, r.id""",
                        {"e": event_type})


def _posting_account(no: str) -> dict:
    a = db.fetch_one("SELECT account_no, name, kind FROM gl_accounts WHERE account_no=%s", (no,))
    if not a:
        raise HTTPException(400, f"Account {no} is not in the chart of accounts")
    if a["kind"] != "POSTING":
        raise HTTPException(400, f"Account {no} ({a['name']}) is a {a['kind'].lower()} line; choose a posting account")
    return a


def save_rule(body: dict, by: str) -> dict:
    for k in ("event_type", "debit_account", "credit_account"):
        if not body.get(k):
            raise HTTPException(400, f"{k.replace('_', ' ')} is required")
    _posting_account(body["debit_account"])
    _posting_account(body["credit_account"])
    vals = {k: (body.get(k) or None) for k in ("event_type", "bill_type", "category_like", "acc_no", "channel", "debit_account", "credit_account", "note")}
    vals.update(priority=int(body.get("priority") or 100), active=bool(body.get("active", True)), by=by)
    if body.get("id"):
        n = db.execute("""UPDATE posting_rules SET event_type=%(event_type)s, bill_type=%(bill_type)s, category_like=%(category_like)s, acc_no=%(acc_no)s, channel=%(channel)s,
                          priority=%(priority)s, debit_account=%(debit_account)s, credit_account=%(credit_account)s, note=%(note)s, active=%(active)s,
                          updated_by=%(by)s, updated_at=now() WHERE id=%(id)s""", {**vals, "id": int(body["id"])})
        if not n:
            raise HTTPException(404, "Rule not found")
        return {"id": int(body["id"])}
    r = db.fetch_one("""INSERT INTO posting_rules (event_type, bill_type, category_like, acc_no, channel, priority, debit_account, credit_account, note, active, updated_by)
                        VALUES (%(event_type)s,%(bill_type)s,%(category_like)s,%(acc_no)s,%(channel)s,%(priority)s,%(debit_account)s,%(credit_account)s,%(note)s,%(active)s,%(by)s)
                        RETURNING id""", vals)
    return {"id": r["id"]}


def _like(pattern: str, value: str) -> bool:
    import re
    rx = "^" + re.escape(pattern.upper()).replace("%", ".*").replace("_", ".") + "$"
    return re.match(rx, value.upper()) is not None


def resolver(event_type: str):
    """A function row -> rule for this event type (rules read once)."""
    seed_rules()
    rs = [r for r in rules(event_type) if r["active"]]

    def resolve(bill_type: str | None, category: str | None, acc_no: str | None, channel: str | None = None):
        b, c, a, ch = (bill_type or "").strip().lower(), category or "", acc_no or "", (channel or "").upper()
        for r in rs:
            if r["channel"] and r["channel"].upper() != ch:
                continue
            if r["bill_type"] and r["bill_type"].strip().lower() != b:
                continue
            if r["category_like"] and not _like(r["category_like"], c):
                continue
            if r["acc_no"] and r["acc_no"] != a:
                continue
            return r
        return None
    return resolve, {r["acc_no"] for r in rs if r["acc_no"]}


# ------------------------------------------------------------------------------------------------ posting
NEW_DIMS = ("dim6", "dim7")     # v4.18: left out of the fingerprint when empty, so months posted before keep their fingerprint


def fingerprint(lines: list[dict]) -> str:
    rows = sorted(json.dumps({k: (str(_d(v)) if k in ("debit", "credit") else v) for k, v in sorted(l.items())
                              if not (k in NEW_DIMS and not v)}, default=str) for l in lines)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def _check(lines: list[dict], manual: bool = False, allow_controls: bool = False) -> tuple[Decimal, list[dict]]:
    if not lines:
        raise HTTPException(400, "An event needs at least one line")
    out, accts = [], {}
    for l in lines:
        net = _d(l.get("debit")) - _d(l.get("credit"))     # one side per line; a negative amount goes to the other side
        dr, cr = (net, Decimal(0)) if net > 0 else (Decimal(0), -net)
        if not net:
            continue
        no = l["account_no"]
        if no not in accts:
            accts[no] = _posting_account(no)
        out.append({**{k: l.get(k) for k in DIMS}, "account_no": no, "debit": dr, "credit": cr, "rule_id": l.get("rule_id"), "memo": l.get("memo")})
    if out:
        coa.check_lines(out, manual=manual, allow_controls=allow_controls)       # v4.18: blocked, control accounts, dimension rules
    d, c = sum(x["debit"] for x in out), sum(x["credit"] for x in out)
    if d != c:
        raise HTTPException(400, f"The event does not balance: debits {d:,.2f}, credits {c:,.2f}")
    return d, out


def _insert(cur, head: dict, lines: list[dict]) -> int:
    cur.execute("""INSERT INTO gl_postings (source, source_id, version, kind, event_type, period, posting_date, description, fingerprint, total,
                                           reverses_id, reason, created_by)
                   VALUES (%(source)s,%(source_id)s,%(version)s,%(kind)s,%(event_type)s,%(period)s,%(posting_date)s,%(description)s,%(fingerprint)s,
                           %(total)s,%(reverses_id)s,%(reason)s,%(by)s) RETURNING id""", head)
    pid = cur.fetchone()["id"]
    cur.executemany("""INSERT INTO gl_posting_lines (posting_id, line, account_no, debit, credit, scheme, zone, department, fund, project, dim6, dim7,
                                                     bill_type, rule_id, memo)
                       VALUES (%(pid)s,%(line)s,%(account_no)s,%(debit)s,%(credit)s,%(scheme)s,%(zone)s,%(department)s,%(fund)s,%(project)s,%(dim6)s,%(dim7)s,
                               %(bill_type)s,%(rule_id)s,%(memo)s)""",
                    [{**l, "pid": pid, "line": i + 1} for i, l in enumerate(lines)])
    return pid


def _reverse_in(cur, orig: dict, by: str, reason: str) -> int:
    if period_status(orig["period"]) == "CLOSED":
        raise HTTPException(409, f"{month_key(orig['period'])} is closed: reopen it to replace posting {orig['id']}")
    cur.execute("SELECT * FROM gl_posting_lines WHERE posting_id=%s ORDER BY line", (orig["id"],))
    swapped = [{**{k: l[k] for k in DIMS}, "account_no": l["account_no"], "debit": l["credit"], "credit": l["debit"], "rule_id": l["rule_id"],
                "memo": l["memo"]} for l in cur.fetchall()]
    rid = _insert(cur, {"source": orig["source"], "source_id": orig["source_id"], "version": orig["version"], "kind": "REVERSAL",
                        "event_type": orig["event_type"], "period": orig["period"], "posting_date": orig["posting_date"],
                        "description": f"Reversal of {orig['description'] or orig['source_id']}", "fingerprint": None, "total": orig["total"],
                        "reverses_id": orig["id"], "reason": reason, "by": by}, swapped)
    cur.execute("UPDATE gl_postings SET status='REVERSED' WHERE id=%s", (orig["id"],))
    return rid


# v4.22+: checks other modules run inside the posting's own transaction, after its lock and before its lines are written
# (budget control: nobody spends what is not in the approved budget). fn(cur, event: dict) -> list of notes; raise to refuse.
GUARDS: list = []


def guard(fn):
    GUARDS.append(fn)
    return fn


def post_event(source: str, source_id: str, version: int, event_type: str, period: date, lines: list[dict], by: str,
               description: str | None = None, posting_date: date | None = None, reason: str | None = None,
               manual: bool = False, allow_controls: bool = False) -> dict:
    """Post one event. Idempotent on (source, source_id, version); a higher version reverses the standing one first.
    manual: lines typed by a person (a manual journal): control accounts are refused unless allow_controls."""
    period = periods.first_of(period)
    total, clean = _check(lines, manual, allow_controls)
    fp = fingerprint(clean)
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{source}:{source_id}",))
        cur.execute("SELECT * FROM gl_postings WHERE source=%s AND source_id=%s AND kind='ORIGINAL' ORDER BY version DESC", (source, source_id))
        prior = cur.fetchall()
        same = next((p for p in prior if p["version"] == version), None)
        if same:
            return {"id": same["id"], "version": version, "already": True, "status": same["status"]}
        if prior and prior[0]["version"] > version:
            raise HTTPException(409, f"Version {prior[0]['version']} of {source} {source_id} is already posted; version {version} is older")
        if period_status(period) == "CLOSED":
            raise HTTPException(409, f"{month_key(period)} is closed: ask finance to reopen it before posting")
        notes = []
        for g in GUARDS:
            notes += g(cur, {"source": source, "source_id": source_id, "version": version, "event_type": event_type, "period": period,
                             "posting_date": posting_date or periods.month_end(period), "lines": clean, "by": by, "prior": prior}) or []
        reversed_ids = [_reverse_in(cur, p, by, reason or f"replaced by version {version}") for p in prior if p["status"] == "POSTED"]
        pid = _insert(cur, {"source": source, "source_id": source_id, "version": version, "kind": "ORIGINAL", "event_type": event_type,
                            "period": period, "posting_date": posting_date or periods.month_end(period), "description": description,
                            "fingerprint": fp, "total": total, "reverses_id": None, "reason": reason, "by": by}, clean)
    out = {"id": pid, "version": version, "already": False, "reversed": reversed_ids, "lines": len(clean), "total": total}
    if notes:
        out["notes"] = notes
    return out


def reverse(posting_id: int, by: str, reason: str) -> dict:
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for the reversal")
    with db.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM gl_postings WHERE id=%s FOR UPDATE", (posting_id,))
        p = cur.fetchone()
        if not p:
            raise HTTPException(404, "Posting not found")
        if p["kind"] != "ORIGINAL" or p["status"] != "POSTED":
            raise HTTPException(409, "Only a standing posting can be reversed")
        rid = _reverse_in(cur, p, by, reason.strip())
    return {"id": rid, "reverses": posting_id}


def latest(source: str, source_id: str) -> dict | None:
    return db.fetch_one("""SELECT * FROM gl_postings WHERE source=%s AND source_id=%s AND kind='ORIGINAL'
                           ORDER BY version DESC LIMIT 1""", (source, source_id))


def standing(source: str) -> dict[str, dict]:
    """The latest original posting of every source_id of a source."""
    return {r["source_id"]: r for r in db.fetch_all("""
        SELECT DISTINCT ON (source_id) source_id, id, version, status, fingerprint, total, created_at, created_by
        FROM gl_postings WHERE source=%s AND kind='ORIGINAL' ORDER BY source_id, version DESC""", (source,))}


def standing_on_account(source: str, account_no: str) -> dict[date, Decimal]:
    """Per period, the credit balance the standing postings of a source leave on one account (e.g. suspense)."""
    return {r["period"]: r["amt"] for r in db.fetch_all("""
        SELECT p.period, sum(l.credit - l.debit) amt FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
        WHERE p.source=%s AND p.status='POSTED' AND p.kind='ORIGINAL' AND l.account_no=%s GROUP BY 1""", (source, account_no))}


def closed_periods() -> set[date]:
    return {r["period"] for r in db.fetch_all("SELECT period FROM gl_periods WHERE status='CLOSED'")}


def posting_accounts() -> list[dict]:
    return db.fetch_all("SELECT account_no, name, class, provisional FROM gl_accounts WHERE kind='POSTING' ORDER BY sort, account_no")


# ------------------------------------------------------------------------------------------------ reading the ledger
def journal(period: date | None = None, source: str | None = None, limit: int = 200) -> list[dict]:
    heads = db.fetch_all("""SELECT * FROM gl_postings WHERE (%(p)s::date IS NULL OR period=%(p)s) AND (%(s)s::text IS NULL OR source=%(s)s)
                            ORDER BY id DESC LIMIT %(n)s""", {"p": period, "s": source, "n": limit})
    return heads


def posting(posting_id: int) -> dict:
    h = db.fetch_one("SELECT * FROM gl_postings WHERE id=%s", (posting_id,))
    if not h:
        raise HTTPException(404, "Posting not found")
    h["lines"] = db.fetch_all("""SELECT l.*, a.name account_name FROM gl_posting_lines l JOIN gl_accounts a USING (account_no)
                                 WHERE posting_id=%s ORDER BY line""", (posting_id,))
    return h


def trial_balance(date_from: date, date_to: date, by: str | None = None) -> list[dict]:
    """Movement per account (debit +) over the months, from every posting and reversal; `by` adds one dimension."""
    dim = by if by in DIMS else None
    col = f", l.{dim}" if dim else ""
    return db.fetch_all(f"""
        SELECT l.account_no, a.name, a.class, a.provisional{col}, sum(l.debit) debit, sum(l.credit) credit, sum(l.debit - l.credit) net
        FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
        WHERE p.period BETWEEN %s AND %s
        GROUP BY l.account_no, a.name, a.class, a.provisional, a.sort{col} ORDER BY a.sort, l.account_no{col}""",
                        (periods.first_of(date_from), periods.first_of(date_to)))


def budget_line_actuals(d0: date, d1: date, codes: list[str] | None = None, cur=None, exclude: tuple[str, str] | None = None) -> dict:
    """{(budget line, first of month): debit − credit} from every standing posting dated in the range, through the accounts mapped
    to budget lines (v4.23: budget control). cur: read inside the caller's transaction. exclude: (source, source_id) left out."""
    sql = """SELECT a.budget_line code, date_trunc('month', p.posting_date)::date m, sum(l.debit - l.credit) s
             FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
             WHERE a.budget_line IS NOT NULL AND p.posting_date BETWEEN %s AND %s AND (%s::text[] IS NULL OR a.budget_line = ANY(%s))
               AND NOT (p.source = %s AND p.source_id = %s)
             GROUP BY 1, 2"""
    args = (d0, d1, codes, codes, (exclude or ("", ""))[0], (exclude or ("", ""))[1])
    if cur is not None:
        cur.execute(sql, args)
        rows = cur.fetchall()
        rows = [r if isinstance(r, dict) else {"code": r[0], "m": r[1], "s": r[2]} for r in rows]
    else:
        rows = db.fetch_all(sql, args)
    return {(r["code"], r["m"]): _d(r["s"]) for r in rows}


def budget_lines_of(accounts: list[str], cur=None) -> dict:
    """{account: budget line} for the accounts given (those mapped)."""
    sql = "SELECT account_no, budget_line FROM gl_accounts WHERE account_no = ANY(%s) AND budget_line IS NOT NULL"
    if cur is not None:
        cur.execute(sql, (accounts,))
        return {(r["account_no"] if isinstance(r, dict) else r[0]): (r["budget_line"] if isinstance(r, dict) else r[1]) for r in cur.fetchall()}
    return {r["account_no"]: r["budget_line"] for r in db.fetch_all(sql, (accounts,))}


def account_for_budget_line(code: str) -> str | None:
    """The open posting account mapped to a budget line (the lowest number), for spending charged to a vote (v4.24)."""
    r = db.fetch_one("""SELECT account_no FROM gl_accounts WHERE budget_line=%s AND kind='POSTING' AND NOT blocked AND direct_posting
                        ORDER BY provisional, account_no LIMIT 1""", (code,))
    return r["account_no"] if r else None


def account_balance(account_no: str, as_at: date | None = None) -> Decimal:
    """Debit-positive balance of one account from every posting and reversal dated up to the day (v4.22: cash tie-out)."""
    r = db.fetch_one("""SELECT coalesce(sum(l.debit - l.credit), 0) s FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                        WHERE l.account_no=%s AND (%s::date IS NULL OR p.posting_date <= %s)""", (account_no, as_at, as_at))
    return _d(r["s"])


def account_balances(accounts: list[str], as_at: date | None = None, by_dim: str | None = None) -> dict:
    """v4.26: debit-positive balances of several accounts up to a day; by_dim ('project', 'department' …) splits each account
    by that dimension: {account: Decimal} or {(account, value): Decimal}."""
    if by_dim and by_dim not in ("scheme", "zone", "department", "fund", "project"):
        raise ValueError(by_dim)
    dim = f"l.{by_dim}" if by_dim else "NULL"
    rows = db.fetch_all(f"""SELECT l.account_no, {dim} AS dimv, coalesce(sum(l.debit - l.credit), 0) s FROM gl_posting_lines l
                            JOIN gl_postings p ON p.id=l.posting_id
                            WHERE l.account_no = ANY(%s) AND (%s::date IS NULL OR p.posting_date <= %s) GROUP BY 1, 2""", (accounts, as_at, as_at))
    if by_dim:
        return {(r["account_no"], r["dimv"]): _d(r["s"]) for r in rows}
    return {r["account_no"]: _d(r["s"]) for r in rows}


def movements(accounts: list[str], d0: date, d1: date, by_dim: str | None = None) -> dict:
    """v4.30: debit-positive movement of accounts between two posting dates (inclusive), optionally split by a dimension
    (dim6 / dim7 too): {account: Decimal} or {(account, value): Decimal}."""
    if by_dim and by_dim not in ("scheme", "zone", "department", "fund", "project", "dim6", "dim7"):
        raise ValueError(by_dim)
    dim = f"l.{by_dim}" if by_dim else "NULL"
    rows = db.fetch_all(f"""SELECT l.account_no, {dim} AS dimv, coalesce(sum(l.debit - l.credit), 0) s FROM gl_posting_lines l
                            JOIN gl_postings p ON p.id=l.posting_id
                            WHERE l.account_no = ANY(%s) AND p.posting_date BETWEEN %s AND %s GROUP BY 1, 2""", (accounts, d0, d1))
    if by_dim:
        return {(r["account_no"], r["dimv"]): _d(r["s"]) for r in rows}
    return {r["account_no"]: _d(r["s"]) for r in rows}


def debit_lines(accounts: list[str], exclude_sources: tuple = (), since: date | None = None) -> list[dict]:
    """v4.26: debit lines of standing (not reversed) postings on these accounts, with their posting's source, date and
    dimensions — what other modules put on an account (the fixed asset register capitalises them)."""
    return db.fetch_all("""SELECT l.posting_id, l.line, l.account_no, l.debit AS amount, l.memo, l.scheme, l.zone, l.department, l.fund, l.project,
                                  p.source, p.source_id, p.posting_date, p.period, p.description, p.event_type
                           FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                           WHERE l.account_no = ANY(%s) AND l.debit > 0 AND p.kind='ORIGINAL' AND p.status='POSTED'
                             AND NOT (p.source = ANY(%s)) AND (%s::date IS NULL OR p.posting_date >= %s)
                           ORDER BY p.posting_date, l.posting_id, l.line""", (accounts, list(exclude_sources), since, since))


def compare_bc(fy: int, source: str = "billing") -> dict:
    """What the posting engine holds against Business Central's trial balance, per account and month of the year.
    Only accounts the source posts to (or the rules point at); both signed debit +."""
    months = periods.months(fy)
    posted = db.fetch_all("""
        SELECT l.account_no, p.period, sum(l.debit - l.credit) net FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
        WHERE p.source=%s AND p.period BETWEEN %s AND %s GROUP BY 1, 2""", (source, months[0], months[-1]))
    event = {"billing": "BILLING", "receipts": "RECEIPT", "adjustments": "ADJUSTMENT"}.get(source, source.upper())
    accts = {r["account_no"] for r in posted} | {r["credit_account"] for r in rules(event)} | {r["debit_account"] for r in rules(event)}
    bc = db.fetch_all("SELECT account_no, month, amount FROM gl_net WHERE fy=%s AND account_no = ANY(%s)", (fy, sorted(accts)))
    loaded = sorted({r["month"] for r in db.fetch_all("SELECT DISTINCT month FROM gl_net WHERE fy=%s", (fy,))})
    names = {a["account_no"]: a for a in db.fetch_all("SELECT account_no, name, class, provisional, sort FROM gl_accounts WHERE account_no = ANY(%s)",
                                                       (sorted(accts),))}
    grid = {a: {"erp": [None] * 12, "bc": [None] * 12} for a in accts}
    for r in posted:
        grid[r["account_no"]]["erp"][periods.month_index(r["period"])] = r["net"]
    for r in bc:
        grid[r["account_no"]]["bc"][r["month"]] = r["amount"]
    rows = []
    for a, g in grid.items():
        n = names.get(a, {})
        erp_t = sum((x or 0) for x in g["erp"])
        bc_t = sum((g["bc"][m] or 0) for m in loaded) if loaded else None
        rows.append({"account_no": a, "name": n.get("name"), "class": n.get("class"), "provisional": n.get("provisional"),
                     "erp": g["erp"], "bc": g["bc"], "erp_total": erp_t, "bc_total": bc_t,
                     "diff": (erp_t - bc_t) if bc_t is not None else None, "sort": n.get("sort", 0)})
    rows.sort(key=lambda r: (r["sort"], r["account_no"]))
    return {"fy": fy, "label": periods.fy_label(fy), "bc_months": loaded, "rows": rows}
