"""Manual journals in the ERP ledger (v4.18, general ledger module).

A journal is prepared (DRAFT), submitted, and approved by another person; approval posts it through the posting engine
(source 'journal', source_id = its number), so it obeys every rule the engine applies: open period, balanced, posting
accounts, dimension rules, and no control account (those take postings only from their source module), except opening
balances and the year-end close, which must reach every account.

Kinds:
  GENERAL    an ordinary journal
  ACCRUAL    posted to its month and reversed automatically on the first day of the next month
  RECURRING  made each month as a draft from a template (gl_recurring); each still needs approval
  OPENING    opening balances, prepared from Business Central's trial balance for a financial year
  YEAR_END   closes the year's income and expense accounts to retained earnings

A posted journal is never edited or deleted; it is reversed (with a reason) by a person with ledger approve rights.
"""
from __future__ import annotations

import hashlib
import mimetypes
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import HTTPException

from .. import config, db
from ..approvals import service as approvals
from ..dms import core as dms
from ..perf import periods
from . import coa
from . import posting as P

KINDS = ("GENERAL", "ACCRUAL", "RECURRING", "OPENING", "YEAR_END")
EDITABLE = ("DRAFT", "REJECTED")
DIMS = coa.DIMENSIONS
APPROVAL = "gl_journal"
CENT = Decimal("0.01")
MAX_FILE = 15 * 1024 * 1024
FILE_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".xls", ".csv", ".docx", ".doc", ".txt"}


def _user(by: str | None) -> str:
    return coa._user(by)


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT)


# ------------------------------------------------------------------------------------------------ reading
def journals(period: date | None = None, status: str | None = None, kind: str | None = None, q: str | None = None,
             limit: int = 300) -> list[dict]:
    return db.fetch_all("""
        SELECT j.id, j.no, j.kind, j.period, j.posting_date, j.description, j.reference, j.status, j.auto_reverse, j.total,
               j.posting_id, j.reversal_posting_id, j.created_by, j.created_at, j.submitted_by, j.submitted_at, j.approved_by, j.approved_at,
               j.rejected_by, j.reject_reason, j.template_id,
               (SELECT count(*) FROM gl_manual_lines l WHERE l.journal_id=j.id) lines,
               (SELECT count(*) FROM gl_attachments a WHERE a.owner_kind='journal' AND a.owner_id=j.id::text) files,
               (SELECT status FROM gl_postings g WHERE g.id=j.posting_id) posting_status
        FROM gl_manual_journals j
        WHERE (%(p)s::date IS NULL OR j.period=%(p)s) AND (%(s)s::text IS NULL OR j.status=%(s)s) AND (%(k)s::text IS NULL OR j.kind=%(k)s)
          AND (%(q)s::text IS NULL OR j.no ILIKE %(qq)s OR j.description ILIKE %(qq)s OR j.reference ILIKE %(qq)s)
        ORDER BY j.id DESC LIMIT %(n)s""",
                        {"p": periods.first_of(period) if period else None, "s": status, "k": kind, "q": q or None, "qq": f"%{q or ''}%",
                         "n": limit})


def journal(jid: int) -> dict:
    j = db.fetch_one("SELECT * FROM gl_manual_journals WHERE id=%s", (jid,))
    if not j:
        raise HTTPException(404, "Journal not found")
    j["lines"] = db.fetch_all("""SELECT l.*, a.name account_name, a.class FROM gl_manual_lines l JOIN gl_accounts a USING (account_no)
                                 WHERE journal_id=%s ORDER BY line""", (jid,))
    j["files"] = attachments("journal", jid)
    j["approvals"] = approvals.pending(APPROVAL, jid)
    j["levels"] = approvals.levels(APPROVAL)
    for k in ("posting_id", "reversal_posting_id"):
        if j[k]:
            j[k.replace("_id", "")] = db.fetch_one("SELECT id, status, period, posting_date, total, created_by FROM gl_postings WHERE id=%s", (j[k],))
    j["history"] = coa.change_log(f"journal:{jid}", 50)
    return j


# ------------------------------------------------------------------------------------------------ preparing
def _clean_lines(lines: list[dict]) -> list[dict]:
    out = []
    for l in lines or []:
        no = (l.get("account_no") or "").strip()
        dr, cr = _d(l.get("debit")), _d(l.get("credit"))
        if not no and not dr and not cr:
            continue
        if not no:
            raise HTTPException(400, "Every line with an amount needs an account")
        if dr < 0 or cr < 0:
            raise HTTPException(400, "Amounts are positive: put a credit in the credit column")
        if dr and cr:
            raise HTTPException(400, f"A line has a debit or a credit, not both ({no})")
        if not dr and not cr:
            continue
        out.append({"account_no": no, "debit": dr, "credit": cr, "memo": (l.get("memo") or "").strip() or None,
                    **{d: ((l.get(d) or "").strip() or None) for d in DIMS}})
    return out


def _validate(kind: str, period: date, description: str, lines: list[dict]):
    if kind not in KINDS:
        raise HTTPException(400, f"Kind is one of {', '.join(KINDS)}")
    if not (description or "").strip():
        raise HTTPException(400, "Describe the journal")
    if len(lines) < 2:
        raise HTTPException(400, "A journal needs at least two lines")
    dr, cr = sum(l["debit"] for l in lines), sum(l["credit"] for l in lines)
    if dr != cr:
        raise HTTPException(400, f"Debits ({dr:,.2f}) and credits ({cr:,.2f}) must be equal: difference {dr - cr:,.2f}")
    if P.period_status(period) == "CLOSED":
        raise HTTPException(409, f"{P.month_key(period)} is closed: choose an open month or ask finance to reopen it")
    coa.check_lines(lines, manual=True, allow_controls=kind in ("OPENING", "YEAR_END"))
    return dr


def save(body: dict, by: str | None, jid: int | None = None) -> dict:
    by = _user(by)
    kind = (body.get("kind") or "GENERAL").upper()
    period = periods.parse_month(body.get("period")) if body.get("period") else None
    if not period:
        raise HTTPException(400, "Choose the month the journal posts to")
    pdate = date.fromisoformat(body["posting_date"]) if body.get("posting_date") else periods.month_end(period)
    if periods.first_of(pdate) != period:
        raise HTTPException(400, "The posting date must fall in the journal's month")
    lines = _clean_lines(body.get("lines"))
    total = _validate(kind, period, body.get("description"), lines)
    auto_rev = bool(body.get("auto_reverse")) or kind == "ACCRUAL"
    vals = {"kind": kind, "period": period, "pdate": pdate, "desc": body["description"].strip(), "ref": (body.get("reference") or "").strip() or None,
            "auto": auto_rev, "total": total, "by": by}
    with db.connect() as conn, conn.cursor() as cur:
        if jid:
            cur.execute("SELECT status, kind FROM gl_manual_journals WHERE id=%s FOR UPDATE", (jid,))
            r = cur.fetchone()
            if not r:
                raise HTTPException(404, "Journal not found")
            if r[0] not in EDITABLE:
                raise HTTPException(409, f"A {r[0].lower()} journal cannot be changed" + (": reverse it instead" if r[0] == "POSTED" else ""))
            cur.execute("""UPDATE gl_manual_journals SET kind=%(kind)s, period=%(period)s, posting_date=%(pdate)s, description=%(desc)s,
                           reference=%(ref)s, auto_reverse=%(auto)s, total=%(total)s, status='DRAFT', rejected_by=NULL, rejected_at=NULL,
                           reject_reason=NULL, updated_by=%(by)s, updated_at=now() WHERE id=%(id)s""", {**vals, "id": jid})
            cur.execute("DELETE FROM gl_manual_lines WHERE journal_id=%s", (jid,))
            action = "JOURNAL_EDIT"
        else:
            cur.execute("""INSERT INTO gl_manual_journals (kind, period, posting_date, description, reference, auto_reverse, total, template_id,
                                                          created_by, updated_by)
                           VALUES (%(kind)s,%(period)s,%(pdate)s,%(desc)s,%(ref)s,%(auto)s,%(total)s,%(tpl)s,%(by)s,%(by)s) RETURNING id""",
                        {**vals, "tpl": body.get("template_id")})
            jid = cur.fetchone()[0]
            cur.execute("UPDATE gl_manual_journals SET no=%s WHERE id=%s", (f"JV-{jid:06d}", jid))
            action = "JOURNAL_ADD"
        cur.executemany("""INSERT INTO gl_manual_lines (journal_id, line, account_no, debit, credit, memo, scheme, zone, department, fund, project, dim6, dim7)
                           VALUES (%(j)s,%(n)s,%(account_no)s,%(debit)s,%(credit)s,%(memo)s,%(scheme)s,%(zone)s,%(department)s,%(fund)s,%(project)s,
                                   %(dim6)s,%(dim7)s)""", [{**l, "j": jid, "n": i + 1} for i, l in enumerate(lines)])
    coa.log(by, action, f"journal:{jid}", {"total": total, "lines": len(lines), "period": period, "kind": kind})
    if body.get("submit"):
        return submit(jid, by)
    return journal(jid)


def submit(jid: int, by: str | None) -> dict:
    by = _user(by)
    j = journal(jid)
    if j["status"] not in EDITABLE:
        raise HTTPException(409, f"The journal is {j['status'].lower()}")
    _validate(j["kind"], j["period"], j["description"], [dict(l) for l in j["lines"]])
    db.execute("UPDATE gl_manual_journals SET status='SUBMITTED', submitted_by=%s, submitted_at=now(), updated_by=%s, updated_at=now() WHERE id=%s",
               (by, by, jid))
    coa.log(by, "JOURNAL_SUBMIT", f"journal:{jid}", {"total": j["total"]})
    return journal(jid)


def cancel(jid: int, by: str | None, reason: str | None = None) -> dict:
    by = _user(by)
    j = journal(jid)
    if j["status"] not in ("DRAFT", "REJECTED", "SUBMITTED"):
        raise HTTPException(409, f"A {j['status'].lower()} journal cannot be cancelled" + (": reverse it instead" if j["status"] == "POSTED" else ""))
    db.execute("UPDATE gl_manual_journals SET status='CANCELLED', updated_by=%s, updated_at=now() WHERE id=%s", (by, jid))
    coa.log(by, "JOURNAL_CANCEL", f"journal:{jid}", {"reason": reason, "was": j["status"]})
    return journal(jid)


def reject(jid: int, by: str | None, reason: str | None) -> dict:
    by = _user(by)
    if not (reason or "").strip():
        raise HTTPException(400, "Say why the journal is sent back")
    j = journal(jid)
    if j["status"] != "SUBMITTED":
        raise HTTPException(409, "Only a submitted journal can be sent back")
    approvals.not_same(j["submitted_by"], by, "submitted this journal", APPROVAL, jid)
    db.execute("""UPDATE gl_manual_journals SET status='REJECTED', rejected_by=%s, rejected_at=now(), reject_reason=%s, updated_by=%s,
                  updated_at=now() WHERE id=%s""", (by, reason.strip(), by, jid))
    approvals.reset(APPROVAL, jid, by, "sent back")     # levels given so far do not count for the resubmitted journal
    coa.log(by, "JOURNAL_REJECT", f"journal:{jid}", {"reason": reason.strip()})
    return journal(jid)


# ------------------------------------------------------------------------------------------------ approving = posting
def _event(kind: str) -> str:
    return {"GENERAL": "JOURNAL", "ACCRUAL": "ACCRUAL", "RECURRING": "RECURRING_JOURNAL", "OPENING": "OPENING_BALANCE",
            "YEAR_END": "YEAR_END_CLOSE"}[kind]


def approve(jid: int, by: str | None, note: str | None = None) -> dict:
    by = _user(by)
    j = journal(jid)
    if j["status"] != "SUBMITTED":
        raise HTTPException(409, f"Only a submitted journal can be approved (this one is {j['status'].lower()})")
    approvals.not_same(j["created_by"], by, "prepared this journal", APPROVAL, jid)
    lines = [{k: l[k] for k in ("account_no", "debit", "credit", "memo", *DIMS)} for l in j["lines"]]
    allow = j["kind"] in ("OPENING", "YEAR_END")
    nxt = _next_month(j["period"])
    if j["auto_reverse"] and P.period_status(nxt) == "CLOSED":
        raise HTTPException(409, f"This accrual reverses in {P.month_key(nxt)}, which is closed")

    def post():
        res = P.post_event("journal", j["no"], 1, _event(j["kind"]), j["period"], lines, by, description=f"{j['no']} {j['description']}",
                           posting_date=j["posting_date"], manual=True, allow_controls=allow)
        rid = None
        if j["auto_reverse"]:
            swapped = [{**l, "debit": l["credit"], "credit": l["debit"], "memo": f"reversal of {j['no']}"} for l in lines]
            rid = P.post_event("journal", f"{j['no']}/R", 1, "ACCRUAL_REVERSAL", nxt, swapped, by,
                               description=f"Automatic reversal of accrual {j['no']}", posting_date=nxt, manual=True, allow_controls=allow)["id"]
        db.execute("""UPDATE gl_manual_journals SET status='POSTED', approved_by=%s, approved_at=now(), posting_id=%s, reversal_posting_id=%s,
                      updated_by=%s, updated_at=now() WHERE id=%s""", (by, res["id"], rid, by, jid))
        coa.log(by, "JOURNAL_POST", f"journal:{jid}", {"posting_id": res["id"], "reversal_posting_id": rid, "note": note})
        dms.lock("GL_JOURNAL", str(jid))           # v4.20: the support of a posted journal is final
        if j["template_id"]:
            db.execute("UPDATE gl_recurring SET last_period=greatest(coalesce(last_period, %s), %s) WHERE id=%s",
                       (j["period"], j["period"], j["template_id"]))
        return journal(jid)

    out = approvals.gated(APPROVAL, jid, by, post, note=note, maker=j["submitted_by"], what="submitted this journal",
                          amount=float(j["total"] or 0))
    if isinstance(out, dict) and out.get("status") == "AWAITING_APPROVAL":
        coa.log(by, "JOURNAL_LEVEL", f"journal:{jid}", {"level": out["level"], "needed": out["needed"]})
        return {**journal(jid), "message": out["message"], "approval": {"level": out["level"], "needed": out["needed"]}}
    return out


def _next_month(p: date) -> date:
    return date(p.year + (p.month == 12), p.month % 12 + 1, 1)


def reverse(jid: int, by: str | None, reason: str | None) -> dict:
    """Reverse a posted journal (and its automatic accrual reversal, so the pair nets to nothing)."""
    by = _user(by)
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for the reversal")
    j = journal(jid)
    if j["status"] != "POSTED" or not j["posting_id"]:
        raise HTTPException(409, "Only a posted journal can be reversed")
    done = []
    for pid in (j["reversal_posting_id"], j["posting_id"]):
        if pid and db.fetch_one("SELECT status FROM gl_postings WHERE id=%s", (pid,))["status"] == "POSTED":
            done.append(P.reverse(pid, by, f"{j['no']}: {reason.strip()}")["id"])
    if not done:
        raise HTTPException(409, "The journal has already been reversed")
    coa.log(by, "JOURNAL_REVERSE", f"journal:{jid}", {"reason": reason.strip(), "reversals": done})
    return journal(jid)


# ------------------------------------------------------------------------------------------------ recurring journals
def templates() -> list[dict]:
    rows = db.fetch_all("SELECT * FROM gl_recurring ORDER BY active DESC, name")
    for r in rows:
        r["due"] = [p.isoformat() for p in _due(r, periods.first_of(date.today()))]
        r["files"] = attachments("recurring", r["id"])
    return rows


def save_template(body: dict, by: str | None, tid: int | None = None) -> dict:
    by = _user(by)
    lines = _clean_lines(body.get("lines"))
    if len(lines) < 2 or sum(l["debit"] for l in lines) != sum(l["credit"] for l in lines):
        raise HTTPException(400, "A recurring journal needs balanced lines (debits equal credits)")
    coa.check_lines(lines, manual=True)
    if not (body.get("name") or "").strip() or not (body.get("description") or "").strip():
        raise HTTPException(400, "Give the recurring journal a name and a description")
    start = periods.parse_month(body.get("start_period"))
    end = periods.parse_month(body["end_period"]) if body.get("end_period") else None
    if end and end < start:
        raise HTTPException(400, "The last month is before the first")
    import json
    vals = {"name": body["name"].strip(), "desc": body["description"].strip(), "start": start, "end": end,
            "lines": json.dumps(lines, default=str), "active": bool(body.get("active", True)), "by": by}
    if tid:
        n = db.execute("""UPDATE gl_recurring SET name=%(name)s, description=%(desc)s, start_period=%(start)s, end_period=%(end)s, lines=%(lines)s,
                          active=%(active)s, updated_by=%(by)s, updated_at=now() WHERE id=%(id)s""", {**vals, "id": tid})
        if not n:
            raise HTTPException(404, "Recurring journal not found")
    else:
        tid = db.fetch_one("""INSERT INTO gl_recurring (name, description, start_period, end_period, lines, active, created_by, updated_by)
                              VALUES (%(name)s,%(desc)s,%(start)s,%(end)s,%(lines)s,%(active)s,%(by)s,%(by)s) RETURNING id""", vals)["id"]
    coa.log(by, "RECURRING_SAVE", f"recurring:{tid}", {"name": vals["name"], "start": start, "end": end, "lines": len(lines)})
    return next(t for t in templates() if t["id"] == tid)


def _due(t: dict, upto: date) -> list[date]:
    if not t["active"]:
        return []
    have = {r["period"] for r in db.fetch_all(
        "SELECT period FROM gl_manual_journals WHERE template_id=%s AND status <> 'CANCELLED'", (t["id"],))}
    out, p = [], t["start_period"]
    last = min(upto, t["end_period"]) if t["end_period"] else upto
    while p <= last:
        if p not in have and P.period_status(p) != "CLOSED":
            out.append(p)
        p = _next_month(p)
    return out


def generate(by: str | None, upto: date | None = None, tid: int | None = None) -> dict:
    """Make the draft journals that are due (one per template and month, never twice)."""
    by = _user(by)
    upto = periods.first_of(upto or date.today())
    made = []
    for t in db.fetch_all("SELECT * FROM gl_recurring WHERE active AND (%s::int IS NULL OR id=%s)", (tid, tid)):
        for p in _due(t, upto):
            j = save({"kind": "RECURRING", "period": p.isoformat(), "description": f"{t['description']} ({P.month_key(p)})",
                      "reference": t["name"], "lines": t["lines"], "template_id": t["id"]}, by)
            made.append({"template": t["name"], "period": p, "id": j["id"], "no": j["no"]})
    return {"made": made}


# ------------------------------------------------------------------------------------------------ opening balances and year-end
def _existing(kind: str, period: date) -> dict | None:
    return db.fetch_one("""SELECT id, no, status FROM gl_manual_journals WHERE kind=%s AND period=%s AND status IN ('DRAFT','SUBMITTED','REJECTED','POSTED')
                           ORDER BY id DESC LIMIT 1""", (kind, period))


def prepare_opening(fy: int, by: str | None) -> dict:
    """A draft OPENING journal for the first month of the financial year from Business Central's balances at the start of
    the year (gl_opening, loaded with the trial balances). Balance-sheet accounts open with their balance; any income or
    expense balance goes to retained earnings; whatever does not balance goes to the opening balance difference account."""
    by = _user(by)
    first = periods.months(fy)[0]
    have = _existing("OPENING", first)
    if have:
        raise HTTPException(409, f"Opening balances for {periods.fy_label(fy)} are already in journal {have['no']} ({have['status'].lower()})")
    rows = db.fetch_all("""SELECT o.account_no, o.amount, a.class, a.kind, a.provisional FROM gl_opening o JOIN gl_accounts a USING (account_no)
                           WHERE o.fy=%s AND o.amount <> 0 ORDER BY a.sort, o.account_no""", (fy,))
    if not rows:
        raise HTTPException(400, f"No opening balances are loaded for {periods.fy_label(fy)}: upload Business Central's trial balance "
                                 "(with its balance-sheet accounts) on Ledger & PSASB first")
    re_acct, diff_acct = coa.setting("retained_earnings"), coa.setting("opening_difference")
    lines, to_re = [], Decimal(0)
    for r in rows:
        amt = _d(r["amount"])
        if r["kind"] != "POSTING":
            continue
        if r["class"] in ("INCOME", "EXPENSE"):
            to_re += amt
            continue
        lines.append({"account_no": r["account_no"], "debit": max(amt, 0), "credit": max(-amt, 0), "memo": "opening balance"})
    if to_re:
        lines.append({"account_no": re_acct, "debit": max(to_re, 0), "credit": max(-to_re, 0), "memo": "income and expense balances at the start of the year"})
    gap = sum(l["debit"] - l["credit"] for l in lines)
    if gap:
        lines.append({"account_no": diff_acct, "debit": max(-gap, 0), "credit": max(gap, 0), "memo": "opening balances do not balance: investigate"})
    j = save({"kind": "OPENING", "period": first.isoformat(), "posting_date": first.isoformat(),
              "description": f"Opening balances {periods.fy_label(fy)} from Business Central", "reference": f"OB-{fy}", "lines": lines}, by)
    j["difference"] = gap
    return j


def pl_balances(fy: int) -> list[dict]:
    """Income and expense balances of the financial year in the ERP ledger, by account and dimension (debit +)."""
    ms = periods.months(fy)
    return db.fetch_all(f"""
        SELECT l.account_no, {', '.join('l.' + d for d in DIMS)}, sum(l.debit - l.credit) net
        FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
        WHERE p.period BETWEEN %s AND %s AND a.class IN ('INCOME', 'EXPENSE')
        GROUP BY l.account_no, {', '.join('l.' + d for d in DIMS)} HAVING round(sum(l.debit - l.credit), 2) <> 0
        ORDER BY l.account_no""", (ms[0], ms[-1]))


def prepare_year_end(fy: int, by: str | None) -> dict:
    """A draft YEAR_END journal in the last month of the year: every income and expense balance (by dimension) reversed, the
    result to retained earnings. Run again after late postings, it closes only what is left."""
    by = _user(by)
    last = periods.months(fy)[-1]
    pending = db.fetch_one("""SELECT no, status FROM gl_manual_journals WHERE kind='YEAR_END' AND period=%s AND status IN ('DRAFT','SUBMITTED','REJECTED')""",
                           (last,))
    if pending:
        raise HTTPException(409, f"Year-end journal {pending['no']} is still {pending['status'].lower()}: finish or cancel it first")
    bals = pl_balances(fy)
    if not bals:
        raise HTTPException(400, f"Nothing to close: the income and expense accounts of {periods.fy_label(fy)} are at zero")
    re_acct = coa.setting("retained_earnings")
    lines, result = [], Decimal(0)
    for b in bals:
        net = _d(b["net"])
        result += net
        lines.append({"account_no": b["account_no"], "debit": max(-net, 0), "credit": max(net, 0), "memo": "year-end close",
                      **{d: b[d] for d in DIMS}})
    lines.append({"account_no": re_acct, "debit": max(result, 0), "credit": max(-result, 0),
                  "memo": "result for the year" + (" (surplus)" if result < 0 else " (deficit)")})
    j = save({"kind": "YEAR_END", "period": last.isoformat(), "description": f"Year-end close {periods.fy_label(fy)}: income and expense to retained earnings",
              "reference": f"YE-{fy}", "lines": lines}, by)
    j["result"] = -result
    return j


# ------------------------------------------------------------------------------------------------ attachments (v4.20: the documents service)
DMS_KIND = {"journal": "GL_JOURNAL", "recurring": "GL_RECURRING", "account": "GL_ACCOUNT"}
dms.record("GL_JOURNAL", "Ledger journal", ("gl", "view"), path=lambda r: f"/finance/ledger?tab=journals&j={r}")
dms.record("GL_RECURRING", "Recurring ledger journal", ("gl", "view"), path=lambda r: "/finance/ledger?tab=recurring")
dms.record("GL_ACCOUNT", "Ledger account", ("gl", "view"), path=lambda r: f"/finance/ledger?tab=ledger&account={r}")


def _store() -> Path:
    """Where files were kept before v4.20 (moved into the documents store by migrate_attachments)."""
    return Path(config.DATA_DIR) / "gl_attachments"


def attachments(kind: str, oid) -> list[dict]:
    return db.fetch_all("""SELECT id, filename, mime, size, uploaded_by, uploaded_at, dms_id FROM gl_attachments
                           WHERE owner_kind=%s AND owner_id=%s ORDER BY id""", (kind, str(oid)))


def attach(kind: str, oid, filename: str, content: bytes, by: str | None) -> dict:
    by = _user(by)
    if kind not in DMS_KIND:
        raise HTTPException(400, "Files attach to a journal, a recurring journal or an account")
    if kind == "journal":
        journal(int(oid))
    ext = Path(filename or "").suffix.lower()
    if ext not in FILE_TYPES:
        raise HTTPException(400, f"Attach {', '.join(sorted(FILE_TYPES))} files")
    if not content:
        raise HTTPException(400, "The file is empty")
    if len(content) > MAX_FILE:
        raise HTTPException(413, "Files up to 15 MB")
    doc = dms.add(content, filename, "JOURNAL_SUPPORT", by, title=f"{Path(filename).stem} — {kind} {oid}", links=[(DMS_KIND[kind], str(oid))])
    sha = hashlib.sha256(content).hexdigest()
    r = db.fetch_one("""INSERT INTO gl_attachments (owner_kind, owner_id, filename, mime, size, sha256, path, uploaded_by, dms_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                     (kind, str(oid), Path(filename).name[:200], mimetypes.guess_type(filename)[0], len(content), sha, f"dms:{doc['id']}", by, doc["id"]))
    coa.log(by, "ATTACH", f"{kind}:{oid}", {"file": filename, "size": len(content), "sha256": sha, "document": doc["doc_no"]})
    return {"id": r["id"], "document": doc["doc_no"], "dms_id": doc["id"]}


def attachment_file(aid: int, by: str | None = None) -> tuple[str, str, bytes]:
    a = db.fetch_one("SELECT * FROM gl_attachments WHERE id=%s", (aid,))
    if not a:
        raise HTTPException(404, "File not found")
    if a.get("dms_id"):
        f = dms.current_file(a["dms_id"])
        if by:
            dms.log(a["dms_id"], "DOWNLOAD", by, f["version"], f"{DMS_KIND.get(a['owner_kind'], a['owner_kind'])}:{a['owner_id']}")
        return a["filename"], a["mime"] or f["mime"], f["file"].read_bytes()
    p = _store() / a["path"]
    if not p.exists():
        raise HTTPException(410, "The file is missing from storage")
    data = p.read_bytes()
    if hashlib.sha256(data).hexdigest() != a["sha256"]:
        raise HTTPException(500, "The stored file does not match its fingerprint")
    return a["filename"], a["mime"] or "application/octet-stream", data


def delete_attachment(aid: int, by: str | None) -> dict:
    """A draft's file is taken off the journal; the document stays in the library until its retention ends."""
    by = _user(by)
    a = db.fetch_one("SELECT * FROM gl_attachments WHERE id=%s", (aid,))
    if not a:
        raise HTTPException(404, "File not found")
    if a["owner_kind"] == "journal":
        st = db.fetch_one("SELECT status FROM gl_manual_journals WHERE id=%s", (int(a["owner_id"]),))
        if st and st["status"] not in EDITABLE:
            raise HTTPException(409, "Support for a submitted or posted journal is kept: it cannot be removed")
    if a.get("dms_id"):
        try:
            dms.unlink(a["dms_id"], DMS_KIND[a["owner_kind"]], a["owner_id"], by, "removed from the draft journal")
        except HTTPException as e:
            if e.status_code != 404:
                raise
    db.execute("DELETE FROM gl_attachments WHERE id=%s", (aid,))
    coa.log(by, "DETACH", f"{a['owner_kind']}:{a['owner_id']}", {"file": a["filename"]})
    return {"deleted": aid}


def migrate_attachments() -> dict:
    """Move files kept before v4.20 into the documents store (once each)."""
    moved = 0
    for a in db.fetch_all("SELECT * FROM gl_attachments WHERE dms_id IS NULL ORDER BY id LIMIT 5000"):
        p = _store() / (a["path"] or "")
        if not a["path"] or not p.exists() or a["owner_kind"] not in DMS_KIND:
            continue
        try:
            doc = dms.add(p.read_bytes(), a["filename"], "JOURNAL_SUPPORT", a["uploaded_by"] or "migration",
                          title=f"{Path(a['filename']).stem} — {a['owner_kind']} {a['owner_id']}",
                          links=[(DMS_KIND[a["owner_kind"]], a["owner_id"])], note="moved into the documents store (v4.20)",
                          created_at=a["uploaded_at"])
        except HTTPException:
            continue
        db.execute("UPDATE gl_attachments SET dms_id=%s WHERE id=%s", (doc["id"], a["id"]))
        if a["owner_kind"] == "journal":
            st = db.fetch_one("SELECT status FROM gl_manual_journals WHERE id=%s", (int(a["owner_id"]),))
            if st and st["status"] == "POSTED":
                dms.lock("GL_JOURNAL", a["owner_id"])
        moved += 1
    return {"moved": moved}


# ------------------------------------------------------------------------------------------------ the approvals inbox (v4.19)
from ..approvals.inbox import provider as _inbox  # noqa: E402


@_inbox("gl_journal")
def _waiting(ctx):
    return [{"ref": j["id"], "title": f"{j['no']}: {j['description']}", "amount": float(j["total"] or 0),
             "maker": j["submitted_by"], "since": j["submitted_at"], "path": f"/finance/ledger?tab=journals&j={j['id']}",
             "detail": f"{j['kind'].lower().replace('_', ' ')} journal for {j['period']:%B %Y}; prepared by {j['created_by']}",
             "excluded": [j["created_by"]]}
            for j in db.fetch_all("""SELECT id, no, kind, period, description, total, created_by, submitted_by, submitted_at
                                     FROM gl_manual_journals WHERE status='SUBMITTED' ORDER BY submitted_at""")]
