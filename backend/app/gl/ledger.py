"""The general ledger as uploaded: accounts, monthly movements, opening balances, adjusting journals.

Conventions: amounts are signed, debit positive and credit negative, as in Business Central.
A month's movement for an account comes from (in this order of preference):
  - a "Trial Balance by Period" or template upload (one column per month), or
  - a "Trial Balance" for that single month, or
  - a year-to-date "Trial Balance": its movement less the months already loaded; where earlier
    months are missing the remainder is spread evenly over them and marked as estimated.
The balance at the start of the year is the closing balance less the year's movement (or the opening
column); accounts the ERP left out because they did not move are carried from the year before.
"""
import json
from collections import defaultdict

from fastapi import HTTPException

from .. import db
from ..perf import budget, kpi, periods
from . import tb

PL = ("INCOME", "EXPENSE")


def accounts():
    return db.fetch_all("SELECT * FROM gl_accounts ORDER BY sort, account_no")


def _upsert_accounts(rows, upload_id):
    known = {a["account_no"]: a for a in accounts()}
    added = 0
    for i, r in enumerate(rows):
        if r.no in known:
            a = known[r.no]
            kind = r.kind
            if a["kind"] == "POSTING" and kind == "HEADING":
                kind = "POSTING"          # no figures in this file does not make an account a heading
            db.execute("UPDATE gl_accounts SET name=%s, indent=%s, kind=%s, sort=%s, "
                       "class = CASE WHEN class_set THEN class ELSE %s END WHERE account_no=%s",
                       (r.name, r.indent, kind, i, tb.class_of(r.no), r.no))
        else:
            db.execute("INSERT INTO gl_accounts (account_no, name, indent, kind, class, sort, first_seen) "
                       "VALUES (%s,%s,%s,%s,%s,%s,%s)", (r.no, r.name, r.indent, r.kind, tb.class_of(r.no), i, upload_id))
            added += 1
    return added


def months_loaded(fy: int) -> dict:
    """{month index: 'actual' | 'estimated'} for months with movements."""
    out = {}
    for r in db.fetch_all("SELECT month, bool_or(estimated) e FROM gl_net WHERE fy=%s GROUP BY 1", (fy,)):
        out[r["month"]] = "estimated" if r["e"] else "actual"
    return out


def months_detail(fy: int) -> dict:
    """{month index: {'income': state, 'expense': state, 'bs': state}} - income, expense and balance-sheet accounts
    separately (a by-period Income Statement file makes income exact while other accounts may stay estimated)."""
    out = defaultdict(dict)
    for r in db.fetch_all("""SELECT n.month, CASE coalesce(a.class, 'EXPENSE') WHEN 'INCOME' THEN 'income' WHEN 'EXPENSE' THEN 'expense'
                                    ELSE 'bs' END g, bool_or(n.estimated) e
                             FROM gl_net n LEFT JOIN gl_accounts a USING (account_no) WHERE n.fy=%s GROUP BY 1, 2""", (fy,)):
        out[r["month"]][r["g"]] = "estimated" if r["e"] else "actual"
    return dict(out)


def import_tb(content: bytes, filename: str, by: str | None, push_budget: bool = True):
    try:
        p = tb.parse(content, filename)
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from ex
    return apply(p, filename, by, push_budget)


def _filters_text(f: dict) -> str:
    out = []
    if f.get("income_balance"):
        out.append(f"Income/Balance = {f['income_balance']}")
    if f.get("indentation"):
        out.append(f"Indentation Level = {f['indentation']}")
    if f.get("net_change"):
        out.append("Net Change <> 0")
    if f.get("accounts"):
        out.append(f"No. = {f['accounts']}")
    return ", ".join(out)


def apply(p, filename: str, by: str | None, push_budget: bool = True):
    """Load a parsed trial balance (also used to re-apply a stored upload after rows were corrected)."""
    fy = periods.fy_of(p.period_from)
    if periods.fy_of(p.period_to) != fy:
        raise HTTPException(400, f"The trial balance runs from {p.period_from} to {p.period_to}, across two financial years. "
                                 "Export one financial year at a time (1 July to a month end).")
    i0, i1 = periods.month_index(p.period_from), periods.month_index(p.period_to)
    if p.period_from.day != 1 or p.period_to != periods.month_end(p.period_to):
        raise HTTPException(400, "The period must run from the 1st of a month to the end of a month.")
    posting = [r for r in p.rows if r.kind == "POSTING"]
    checks = []

    with db.connect() as conn:
        uid = conn.execute(
            "INSERT INTO gl_uploads (filename, format, fy, period_from, period_to, months, basis, accounts, uploaded_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (filename, p.format, fy, p.period_from, p.period_to, list(range(i0, i1 + 1)), "MONTHLY", len(posting), by)).fetchone()[0]
    added = _upsert_accounts(p.rows, uid)
    if added:
        checks.append({"level": "warn", "text": f"{added} account(s) not seen before - map them under Chart of accounts."})

    basis = "MONTHLY"
    if p.format in ("BC_TB_PERIOD", "TEMPLATE"):
        for r in posting:
            for m in p.months:
                _set_net(fy, m, r.no, r.values.get(m, 0.0), False, uid)
        # months in the file replace what was there, including accounts that dropped to zero. A file filtered
        # to part of the chart (Income Statement only, an indentation level) replaces only the accounts it lists.
        if p.filters.get("income_balance") or p.filters.get("indentation") or p.filters.get("accounts"):
            listed = [r.no for r in p.rows if r.kind != "TOTAL"]
            db.execute("DELETE FROM gl_net WHERE fy=%s AND month = ANY(%s) AND upload_id <> %s AND account_no = ANY(%s)",
                       (fy, p.months, uid, listed))
            checks.append({"code": "SCOPE", "level": "warn",
                           "text": f"The file was filtered ({_filters_text(p.filters)}): only the {len(listed)} accounts it lists "
                                   "were replaced for its months; other accounts keep their earlier figures."})
        else:
            db.execute("DELETE FROM gl_net WHERE fy=%s AND month = ANY(%s) AND upload_id <> %s", (fy, p.months, uid))
        if p.has_balance:
            for r in posting:
                _set_opening(fy, r.no, r.values.get("open", 0.0), "UPLOAD", uid)
    else:
        covered = list(range(i0, i1 + 1))
        have = months_loaded(fy)
        earlier = [m for m in covered[:-1] if have.get(m) == "actual"]
        missing = [m for m in covered[:-1] if have.get(m) != "actual"]
        prev = defaultdict(float)
        if earlier:
            for row in db.fetch_all("SELECT account_no, sum(amount) s FROM gl_net WHERE fy=%s AND month = ANY(%s) GROUP BY 1",
                                    (fy, earlier)):
                prev[row["account_no"]] = float(row["s"])
        target = missing + [i1]
        basis = "MONTHLY" if len(covered) == 1 else ("YTD_DIFF" if not missing else "YTD_SPLIT")
        seen = set()
        for r in posting:
            rest = r.values.get("net", 0.0) - prev.get(r.no, 0.0)
            for m in target:
                _set_net(fy, m, r.no, rest / len(target), bool(missing), uid)
            seen.add(r.no)
        # accounts that moved in earlier months but are absent now (their YTD movement went back to zero)
        for no, s in prev.items():
            if no not in seen and abs(s) > 0.005:
                for m in target:
                    _set_net(fy, m, no, -s / len(target), bool(missing), uid)
        if missing:
            names = ", ".join(periods.MONTH_LABELS[m] for m in missing)
            checks.append({"level": "warn", "text": f"Months {names} had no trial balance yet: the year-to-date movement less the "
                                                    f"months already loaded was spread evenly over {names} and "
                                                    f"{periods.MONTH_LABELS[i1]} (marked estimated). Upload a trial balance for each "
                                                    "month, or the 'Trial Balance by Period' report, for exact months."})
        if p.has_balance and i0 == 0:
            for r in posting:
                if "bal" in r.values:
                    _set_opening(fy, r.no, r.values["bal"] - r.values.get("net", 0.0), "UPLOAD", uid)
    db.execute("UPDATE gl_uploads SET basis=%s WHERE id=%s", (basis, uid))

    carried = carry_forward(fy)
    if carried:
        checks.append({"level": "info", "text": f"{carried} account(s) that did not move this year (left out by the ERP's "
                                                "'Net Change <> 0' filter) were carried at their closing balance of the year before."})
    if p.filtered and not carried and not db.fetch_one("SELECT 1 FROM gl_opening WHERE fy=%s - 1 LIMIT 1", (fy,)):
        checks.append({"level": "warn", "text": "The ERP report was filtered 'Net Change <> 0', so accounts that did not move are "
                                                "missing and no earlier year is loaded to carry them from. Export without that filter "
                                                "(or load last year's closing trial balance first) so the balance sheet is complete."})
    checks += validate(fy, p, posting)
    db.execute("UPDATE gl_uploads SET checks=%s, parse_info=%s WHERE id=%s",
               (json.dumps(checks), json.dumps(tb.to_json(p)), uid))
    pushed = push_to_budget(fy, by, uid) if push_budget else None
    return {"id": uid, "format": p.format, "fy": fy, "period_from": p.period_from, "period_to": p.period_to,
            "basis": basis, "accounts": len(posting), "totals": sum(1 for r in p.rows if r.kind == "TOTAL"),
            "new_accounts": added, "checks": checks, "budget": pushed}


def _set_net(fy, m, no, amount, estimated, uid):
    db.execute("INSERT INTO gl_net (fy, month, account_no, amount, estimated, upload_id) VALUES (%s,%s,%s,%s,%s,%s) "
               "ON CONFLICT (fy, month, account_no) DO UPDATE SET amount=EXCLUDED.amount, estimated=EXCLUDED.estimated, "
               "upload_id=EXCLUDED.upload_id", (fy, m, no, round(float(amount), 2), estimated, uid))


def _set_opening(fy, no, amount, source, uid):
    db.execute("INSERT INTO gl_opening (fy, account_no, amount, source, upload_id) VALUES (%s,%s,%s,%s,%s) "
               "ON CONFLICT (fy, account_no) DO UPDATE SET amount=EXCLUDED.amount, source=EXCLUDED.source, "
               "upload_id=EXCLUDED.upload_id", (fy, no, round(float(amount), 2), source, uid))


def closing(fy: int, upto: int = 11) -> dict:
    """{account: balance at the end of month `upto`} = opening + movements (+ posted journals)."""
    bal = defaultdict(float)
    for r in db.fetch_all("SELECT account_no, amount FROM gl_opening WHERE fy=%s", (fy,)):
        bal[r["account_no"]] += float(r["amount"])
    for r in db.fetch_all("SELECT account_no, sum(amount) s FROM gl_net WHERE fy=%s AND month <= %s GROUP BY 1", (fy, upto)):
        bal[r["account_no"]] += float(r["s"])
    for no, v in journal_net(fy, upto).items():
        bal[no] += v
    return dict(bal)


def carry_forward(fy: int) -> int:
    """Accounts with no opening balance this year take last year's closing balance."""
    if not db.fetch_one("SELECT 1 FROM gl_opening WHERE fy=%s LIMIT 1", (fy - 1,)):
        return 0
    prev = closing(fy - 1, 11)
    have = {r["account_no"] for r in db.fetch_all("SELECT account_no FROM gl_opening WHERE fy=%s", (fy,))}
    n = 0
    for no, v in prev.items():
        if no not in have and abs(v) > 0.005:
            _set_opening(fy, no, v, "CARRIED", None)
            n += 1
    return n


def validate(fy: int, p, posting) -> list:
    out = []
    if p.format == "BC_TB":
        net = sum(r.values.get("net", 0.0) for r in posting)
        out.append({"level": "ok" if abs(net) < 1 else "error",
                    "text": "Debits equal credits for the period" if abs(net) < 1 else f"Debits and credits differ by {net:,.2f} for the period"})
    else:
        bad = [periods.MONTH_LABELS[m] for m in p.months if abs(sum(r.values.get(m, 0.0) for r in posting)) >= 1]
        out.append({"level": "ok" if not bad else "error",
                    "text": "Debits equal credits in every month" if not bad else f"Debits and credits differ in {', '.join(bad)}"})
    last = periods.month_index(p.period_to)
    bal = closing(fy, last)
    s = sum(bal.values())
    out.append({"level": "ok" if abs(s) < 1 else "warn",
                "text": "The balances add up to zero (complete trial balance)" if abs(s) < 1 else
                f"The balances do not add up to zero (difference {s:,.2f}): some balance-sheet accounts are missing - "
                "load last year's closing trial balance or export without the 'Net Change <> 0' filter."})
    if db.fetch_one("SELECT 1 FROM gl_opening WHERE fy=%s - 1 LIMIT 1", (fy,)):
        prev = closing(fy - 1, 11)
        diffs = []
        for r in db.fetch_all("SELECT account_no, amount FROM gl_opening WHERE fy=%s AND source='UPLOAD'", (fy,)):
            pv = prev.get(r["account_no"], 0.0)
            if abs(float(r["amount"]) - pv) > 1 and tb.class_of(r["account_no"]) not in PL:
                diffs.append(f"{r['account_no']} ({float(r['amount']) - pv:,.0f})")
        out.append({"level": "ok" if not diffs else "warn",
                    "text": "Opening balances agree with last year's closing balances" if not diffs else
                    f"Opening balances differ from last year's closing for {len(diffs)} account(s) (audit or late entries?): "
                    + ", ".join(diffs[:8]) + (" ..." if len(diffs) > 8 else "")})
    return out


# ------------------------------------------------------------------ journals
def journal_net(fy: int, upto: int = 11, include_draft: bool = False) -> dict:
    rows = db.fetch_all(
        f"""SELECT l.account_no, sum(l.debit - l.credit) s FROM gl_journal_lines l JOIN gl_journals j ON j.id = l.journal_id
            WHERE j.fy=%s AND j.month <= %s {'' if include_draft else "AND j.status='POSTED'"} GROUP BY 1""", (fy, upto))
    return {r["account_no"]: float(r["s"]) for r in rows}


def journals(fy: int):
    js = db.fetch_all("SELECT * FROM gl_journals WHERE fy=%s ORDER BY month, id", (fy,))
    lines = defaultdict(list)
    for r in db.fetch_all("SELECT l.* FROM gl_journal_lines l JOIN gl_journals j ON j.id = l.journal_id WHERE j.fy=%s "
                          "ORDER BY l.journal_id, l.line", (fy,)):
        lines[r["journal_id"]].append(r)
    for j in js:
        j["lines"] = lines[j["id"]]
    return js


def save_journal(data: dict, by: str | None, jid: int | None = None):
    lines = [l for l in data.get("lines", []) if l.get("account_no")]
    dr = sum(float(l.get("debit") or 0) for l in lines)
    cr = sum(float(l.get("credit") or 0) for l in lines)
    if not lines:
        raise HTTPException(400, "A journal needs at least two lines.")
    if abs(dr - cr) > 0.005:
        raise HTTPException(400, f"Debits ({dr:,.2f}) and credits ({cr:,.2f}) must be equal.")
    known = {a["account_no"] for a in accounts()}
    unknown = [l["account_no"] for l in lines if l["account_no"] not in known]
    if unknown:
        raise HTTPException(400, f"Unknown account(s): {', '.join(unknown)}")
    if not (data.get("description") or "").strip():
        raise HTTPException(400, "Describe the journal.")
    fy, month = int(data["fy"]), int(data["month"])
    with db.connect() as conn:
        if jid:
            st = conn.execute("SELECT status FROM gl_journals WHERE id=%s", (jid,)).fetchone()
            if not st:
                raise HTTPException(404, "Journal not found")
            if st[0] == "POSTED":
                raise HTTPException(400, "A posted journal cannot be changed - reverse it with a new journal.")
            conn.execute("UPDATE gl_journals SET fy=%s, month=%s, reference=%s, description=%s, kind=%s WHERE id=%s",
                         (fy, month, data.get("reference"), data["description"], data.get("kind", "ADJUSTMENT"), jid))
            conn.execute("DELETE FROM gl_journal_lines WHERE journal_id=%s", (jid,))
        else:
            jid = conn.execute("INSERT INTO gl_journals (fy, month, reference, description, kind, created_by) "
                               "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                               (fy, month, data.get("reference"), data["description"], data.get("kind", "ADJUSTMENT"), by)).fetchone()[0]
        for i, l in enumerate(lines, 1):
            conn.execute("INSERT INTO gl_journal_lines (journal_id, line, account_no, debit, credit, memo) VALUES (%s,%s,%s,%s,%s,%s)",
                         (jid, i, l["account_no"], float(l.get("debit") or 0), float(l.get("credit") or 0), l.get("memo")))
    return jid


def post_journal(jid: int, by: str | None):
    j = db.fetch_one("SELECT * FROM gl_journals WHERE id=%s", (jid,))
    if not j:
        raise HTTPException(404, "Journal not found")
    db.execute("UPDATE gl_journals SET status='POSTED' WHERE id=%s", (jid,))
    push_to_budget(j["fy"], by, None)


def delete_journal(jid: int):
    j = db.fetch_one("SELECT * FROM gl_journals WHERE id=%s", (jid,))
    if j and j["status"] == "POSTED":
        raise HTTPException(400, "A posted journal cannot be deleted - reverse it with a new journal.")
    db.execute("DELETE FROM gl_journals WHERE id=%s", (jid,))


# ------------------------------------------------------------------ budget monitoring
def month_amounts(fy: int, upto: int = 11) -> dict:
    """{account: [12 monthly movements incl. posted journals, None for months not loaded]}."""
    have = months_loaded(fy)
    out = defaultdict(lambda: [None] * 12)
    for r in db.fetch_all("SELECT account_no, month, amount FROM gl_net WHERE fy=%s AND month <= %s", (fy, upto)):
        out[r["account_no"]][r["month"]] = float(r["amount"])
    for r in db.fetch_all("""SELECT l.account_no, j.month, sum(l.debit - l.credit) s FROM gl_journal_lines l
                             JOIN gl_journals j ON j.id = l.journal_id WHERE j.fy=%s AND j.month <= %s AND j.status='POSTED' GROUP BY 1, 2""", (fy, upto)):
        v = out[r["account_no"]]
        v[r["month"]] = (v[r["month"]] or 0.0) + float(r["s"])
    for v in out.values():
        for m in have:
            if v[m] is None:
                v[m] = 0.0
    return out


def push_to_budget(fy: int, by: str | None, uid: int | None):
    """Write each budget line's actual for every loaded month from its mapped accounts (source GL).
    Income lines take credits as positive; expense and capital lines take debits."""
    v = budget.current(fy)
    if not v:
        return {"lines": 0, "note": "no budget for this year"}
    lines = {ln["code"]: ln for ln in budget.lines(v["id"])}
    from . import revenue
    from_billing = tuple(revenue.billing_accounts(fy))       # revenue groups Finance set to use the billing system
    acc = {a["account_no"]: a for a in accounts() if a["budget_line"] and not (from_billing and a["account_no"].startswith(from_billing))}
    if from_billing:
        # their budget lines go back to the billing-system figures: drop the GL figures written before
        codes = {a["budget_line"] for a in accounts() if a["budget_line"] and a["account_no"].startswith(from_billing)}
        codes -= {a["budget_line"] for a in acc.values()}
        if codes:
            db.execute("DELETE FROM line_actuals WHERE source='GL' AND code = ANY(%s) AND day BETWEEN %s AND %s",
                       (list(codes), periods.fy_start(fy), periods.fy_end(fy)))
    amounts = month_amounts(fy)
    have = months_loaded(fy)
    per = defaultdict(lambda: defaultdict(float))
    for no, a in acc.items():
        code = a["budget_line"]
        if code not in lines:
            continue
        sign = -1.0 if lines[code]["line_type"] == "INCOME" else 1.0
        for m in have:
            per[code][m] += sign * (amounts.get(no, [0.0] * 12)[m] or 0.0)
    manual = {(r["code"], periods.month_index(r["day"])) for r in db.fetch_all(
        "SELECT code, day FROM line_actuals WHERE granularity='M' AND source='MANUAL' AND day BETWEEN %s AND %s",
        (periods.fy_start(fy), periods.fy_end(fy)))}
    ms = periods.months(fy)
    n, kept = 0, 0
    for code in lines:
        if code not in per:
            continue
        for m in have:
            if (code, m) in manual:
                kept += 1
                continue
            budget.save_line_actual(code, ms[m], round(per[code][m], 2), "M",
                                    f"trial balance{' (estimated month)' if have[m] == 'estimated' else ''}", by, "GL")
            n += 1
    kpi.bump()
    return {"lines": len(per), "figures": n, "kept_typed": kept}
