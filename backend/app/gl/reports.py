"""Reading the ERP ledger (v4.18): account ledger, trial balance with opening and closing, drill-down to the source document,
the ERP ledger against Business Central for every account, and the catalogue of events that post.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..perf import periods
from . import coa
from . import posting as P

DIMS = coa.DIMENSIONS


def _dim_filter(dims: dict | None, alias: str = "l") -> tuple[str, dict]:
    sql, args = [], {}
    for d, v in (dims or {}).items():
        if d in DIMS and v:
            sql.append(f"{alias}.{d} = %(dim_{d})s")
            args[f"dim_{d}"] = v
    return (" AND " + " AND ".join(sql)) if sql else "", args


# ------------------------------------------------------------------------------------------------ drill to the source
def source_link(source: str, source_id: str) -> dict:
    """Where a posting came from, as a screen the user can open."""
    if source == "journal":
        no = source_id.split("/")[0]
        j = db.fetch_one("SELECT id FROM gl_manual_journals WHERE no=%s", (no,))
        return {"label": f"Journal {no}" + (" (automatic reversal)" if "/" in source_id else ""),
                "path": f"/finance/ledger?tab=journals&j={j['id']}" if j else None}
    if source in ("billing", "receipts", "adjustments"):
        names = {"billing": "Billing", "receipts": "Receipts", "adjustments": "Adjustments"}
        path = {"billing": f"/reports/sales?month={source_id}", "receipts": f"/reports/collections?month={source_id}",
                "adjustments": f"/reports/adjustments?month={source_id}"}[source]
        return {"label": f"{names[source]} {source_id}", "path": path,
                "posting_path": f"/budget/posting?tab=months&src={source}"}
    return {"label": f"{source} {source_id}", "path": None}


# ------------------------------------------------------------------------------------------------ account ledger
def account_ledger(account_no: str, date_from: date, date_to: date, dims: dict | None = None, limit: int = 3000) -> dict:
    a = coa.account(account_no)
    f, t = periods.first_of(date_from), periods.first_of(date_to)
    where, args = _dim_filter(dims)
    args.update({"a": account_no, "f": f, "t": t, "n": limit})
    opening = db.fetch_one(f"""SELECT coalesce(sum(l.debit - l.credit), 0) b FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                               WHERE l.account_no=%(a)s AND p.period < %(f)s{where}""", args)["b"]
    rows = db.fetch_all(f"""
        SELECT p.id posting_id, p.period, p.posting_date, p.source, p.source_id, p.kind, p.status, p.event_type, p.description, p.created_by,
               l.line, l.debit, l.credit, l.memo, {', '.join('l.' + d for d in DIMS)}, l.bill_type
        FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
        WHERE l.account_no=%(a)s AND p.period BETWEEN %(f)s AND %(t)s{where}
        ORDER BY p.posting_date, p.id, l.line LIMIT %(n)s""", args)
    bal = opening
    links = {}
    for r in rows:
        bal += r["debit"] - r["credit"]
        r["balance"] = bal
        key = (r["source"], r["source_id"])
        if key not in links:
            links[key] = source_link(*key)
        r["link"] = links[key]
    tot = db.fetch_one(f"""SELECT coalesce(sum(l.debit), 0) d, coalesce(sum(l.credit), 0) c, count(*) n FROM gl_posting_lines l
                           JOIN gl_postings p ON p.id=l.posting_id WHERE l.account_no=%(a)s AND p.period BETWEEN %(f)s AND %(t)s{where}""", args)
    return {"account": a, "from": f, "to": t, "opening": opening, "debit": tot["d"], "credit": tot["c"],
            "closing": opening + tot["d"] - tot["c"], "count": tot["n"], "truncated": tot["n"] > len(rows), "rows": rows}


# ------------------------------------------------------------------------------------------------ trial balance
def trial_balance(date_from: date, date_to: date, by: str | None = None, include_zero: bool = False) -> dict:
    """Opening (before the first month), debits, credits and closing per account (and per dimension value)."""
    f, t = periods.first_of(date_from), periods.first_of(date_to)
    dim = by if by in DIMS else None
    col = f", l.{dim}" if dim else ""
    rows = db.fetch_all(f"""
        SELECT l.account_no, a.name, a.class, a.provisional, a.sort{col},
               sum(CASE WHEN p.period < %(f)s THEN l.debit - l.credit ELSE 0 END) opening,
               sum(CASE WHEN p.period >= %(f)s THEN l.debit ELSE 0 END) debit,
               sum(CASE WHEN p.period >= %(f)s THEN l.credit ELSE 0 END) credit,
               sum(l.debit - l.credit) closing
        FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
        WHERE p.period <= %(t)s
        GROUP BY l.account_no, a.name, a.class, a.provisional, a.sort{col}
        ORDER BY a.sort, l.account_no{col}""", {"f": f, "t": t})
    if not include_zero:
        rows = [r for r in rows if any(round(r[k], 2) for k in ("opening", "debit", "credit", "closing"))]
    tot = {k: sum(r[k] for r in rows) for k in ("opening", "debit", "credit", "closing")}
    by_class = {}
    for r in rows:
        c = by_class.setdefault(r["class"], {"opening": 0, "debit": 0, "credit": 0, "closing": 0})
        for k in c:
            c[k] += r[k]
    return {"from": f, "to": t, "by": dim, "rows": rows, "totals": tot, "by_class": by_class,
            "balanced": round(tot["debit"] - tot["credit"], 2) == 0 and round(tot["closing"], 2) == 0}


# ------------------------------------------------------------------------------------------------ against Business Central
def compare_all(fy: int) -> dict:
    """Every account: what the ERP ledger holds (all sources) against Business Central's trial balance, month by month."""
    ms = periods.months(fy)
    posted = db.fetch_all("""SELECT l.account_no, p.period, sum(l.debit - l.credit) net FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                             WHERE p.period BETWEEN %s AND %s AND p.event_type <> 'OPENING_BALANCE' GROUP BY 1, 2""", (ms[0], ms[-1]))
    bc = db.fetch_all("SELECT account_no, month, amount FROM gl_net WHERE fy=%s", (fy,))
    loaded = sorted({r["month"] for r in bc})
    posted_months = sorted({periods.month_index(r["period"]) for r in posted})
    accts = {r["account_no"] for r in posted} | {r["account_no"] for r in bc}
    meta = {a["account_no"]: a for a in db.fetch_all(
        "SELECT account_no, name, class, provisional, replaced_by, sort FROM gl_accounts WHERE account_no = ANY(%s)", (sorted(accts),))}
    grid = {a: {"erp": [None] * 12, "bc": [None] * 12} for a in accts}
    for r in posted:
        grid[r["account_no"]]["erp"][periods.month_index(r["period"])] = r["net"]
    for r in bc:
        grid[r["account_no"]]["bc"][r["month"]] = r["amount"]
    both = [m for m in loaded if m in posted_months]
    rows = []
    for a, g in grid.items():
        n = meta.get(a, {})
        erp_t = sum((g["erp"][m] or 0) for m in both)
        bc_t = sum((g["bc"][m] or 0) for m in both)
        rows.append({"account_no": a, "name": n.get("name"), "class": n.get("class"), "provisional": n.get("provisional"),
                     "replaced_by": n.get("replaced_by"), "erp": g["erp"], "bc": g["bc"], "erp_total": erp_t, "bc_total": bc_t,
                     "diff": erp_t - bc_t, "sort": n.get("sort", 0),
                     "in": "both" if any(g["erp"]) and any(g["bc"]) else ("erp" if any(g["erp"]) else "bc")})
    rows.sort(key=lambda r: (r["sort"], r["account_no"]))
    tie = [r for r in rows if r["in"] == "both" and abs(r["diff"]) < 0.5]
    return {"fy": fy, "label": periods.fy_label(fy), "bc_months": loaded, "erp_months": posted_months, "compared_months": both,
            "rows": rows, "summary": {"accounts": len(rows), "tie": len(tie), "differ": sum(1 for r in rows if abs(r["diff"]) >= 0.5),
                                      "erp_only": sum(1 for r in rows if r["in"] == "erp"), "bc_only": sum(1 for r in rows if r["in"] == "bc")}}


# ------------------------------------------------------------------------------------------------ the event catalogue
# Every business event that posts, or will post as each module arrives. "rules": posting_rules carry its accounts;
# "journal": accounts come from the journal lines; status says whether the source module posts today.
CATALOGUE = [
    ("BILLING", "Bill issued (monthly bills, sundry bills)", "Billing", "billing file loads, bill run", "rules", "live",
     "Dr receivable, Cr income by bill type (deposits to customer deposits)", "scheme, zone, department", None),
    ("RECEIPT", "Payment received (M-Pesa, bank, counter)", "Billing / cash", "collections file loads", "rules", "live",
     "Dr M-Pesa or bank collections, Cr receivable", "scheme, zone, department", None),
    ("ADJUSTMENT", "Credit or debit note", "Billing", "adjustments file loads", "rules", "live",
     "Dr receivable, Cr billing adjustments (credit notes the other way)", "scheme, zone", "adjustment"),
    ("JOURNAL", "Manual journal", "General ledger", "approval of the journal", "journal", "live",
     "As entered; control accounts refused", "per account rules", "gl_journal"),
    ("ACCRUAL", "Accrual (and its automatic reversal next month)", "General ledger", "approval of the journal", "journal", "live",
     "As entered, reversed on the 1st of the next month", "per account rules", "gl_journal"),
    ("RECURRING_JOURNAL", "Recurring journal", "General ledger", "draft made monthly, then approved", "journal", "live",
     "From the template", "per account rules", "gl_journal"),
    ("OPENING_BALANCE", "Opening balances", "General ledger", "approval of the opening journal", "journal", "live",
     "Balance-sheet accounts from Business Central; difference to the opening difference account", "none", "gl_journal"),
    ("YEAR_END_CLOSE", "Year-end close", "General ledger", "approval of the year-end journal", "journal", "live",
     "Income and expense reversed, result to retained earnings", "as posted", "gl_journal"),
    ("REFUND", "Deposit or overpayment refund", "Billing / cash", "refund approved and paid", "rules", "planned",
     "Dr deposits or receivable, Cr bank / M-Pesa", "scheme, zone", "refund"),
    ("WRITE_OFF", "Debt write-off and bad-debt provision", "Debt management", "write-off approved; monthly provision", "rules", "planned",
     "Dr bad debts / provision, Cr receivable", "scheme, zone", None),
    ("PREPAID_TOKEN", "Prepaid token sold", "Smart meters", "token vended", "rules", "planned", "Dr M-Pesa, Cr prepaid liability", "scheme, zone", None),
    ("BANK_CHARGE", "Bank charges and interest", "Cash and bank", "statement line matched", "rules", "planned", "Dr bank charges, Cr bank", "fund", None),
    ("SUPPLIER_INVOICE", "Supplier invoice", "Payables", "invoice approved", "rules", "planned", "Dr expense / GRNI, Cr payables; VAT", "department, project", None),
    ("PAYMENT_VOUCHER", "Supplier payment", "Payables", "payment released", "rules", "planned", "Dr payables, Cr bank; withholding taxes", "fund", None),
    ("GRN", "Goods received", "Inventory", "GRN accepted", "rules", "planned", "Dr inventory, Cr goods received not invoiced", "department", None),
    ("STOCK_ISSUE", "Stores issue", "Inventory", "issue confirmed", "rules", "planned", "Dr job / project / expense, Cr inventory", "department, project", None),
    ("PAYROLL", "Payroll run", "Payroll", "payroll approved", "rules", "planned", "Dr salaries by department, Cr net pay, PAYE, SHIF, NSSF, levy", "department", None),
    ("DEPRECIATION", "Depreciation run", "Fixed assets", "monthly run", "rules", "planned", "Dr depreciation, Cr accumulated depreciation", "department", None),
    ("CAPITALISATION", "Project capitalised", "Projects / fixed assets", "asset commissioned", "rules", "planned", "Dr fixed assets, Cr work in progress", "project", None),
    ("CERTIFICATE", "Contractor certificate", "Projects", "certificate approved", "rules", "planned", "Dr work in progress, Cr payables and retention", "project", None),
]


def catalogue() -> list[dict]:
    rules = db.fetch_all("""SELECT r.event_type, count(*) n, count(*) FILTER (WHERE d.provisional OR c.provisional) provisional
                            FROM posting_rules r JOIN gl_accounts d ON d.account_no=r.debit_account JOIN gl_accounts c ON c.account_no=r.credit_account
                            WHERE r.active GROUP BY 1""")
    rmap = {r["event_type"]: r for r in rules}
    counts = {r["event_type"]: r for r in db.fetch_all("""SELECT event_type, count(*) postings, max(created_at) last FROM gl_postings
                                                          WHERE kind='ORIGINAL' GROUP BY 1""")}
    out = []
    for ev, label, module, trigger, how, status, effect, dims, approval in CATALOGUE:
        r, c = rmap.get(ev, {}), counts.get(ev, {})
        out.append({"event": ev, "label": label, "module": module, "trigger": trigger, "accounts_from": how, "status": status,
                    "effect": effect, "dimensions": dims, "approval": approval, "rules": r.get("n", 0),
                    "rules_on_provisional": r.get("provisional", 0), "postings": c.get("postings", 0), "last_posted": c.get("last")})
    return out


def lands_in(event: str) -> list[dict]:
    """The accounts an event has posted to, with the statement line each account reports on."""
    from . import mapping
    amap = {r["account_no"]: r["line_key"] for r in mapping.maps()}
    rows = db.fetch_all("""SELECT l.account_no, a.name, a.class, sum(l.debit) debit, sum(l.credit) credit FROM gl_posting_lines l
                           JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
                           WHERE p.event_type=%s AND p.kind='ORIGINAL' GROUP BY 1, 2, 3 ORDER BY 1""", (event,))
    for r in rows:
        r["line_key"] = amap.get(r["account_no"])
    return rows


def posting_with_links(pid: int) -> dict:
    h = P.posting(pid)
    h["link"] = source_link(h["source"], h["source_id"])
    if h.get("reverses_id"):
        h["reverses"] = db.fetch_one("SELECT id, source, source_id, version, created_at FROM gl_postings WHERE id=%s", (h["reverses_id"],))
    h["reversed_by"] = db.fetch_one("SELECT id, created_by, created_at, reason FROM gl_postings WHERE reverses_id=%s", (pid,))
    return h


def check_balanced() -> dict:
    """The whole ledger balances, and so does every posting (the database also enforces it at commit)."""
    tot = db.fetch_one("SELECT coalesce(sum(debit), 0) d, coalesce(sum(credit), 0) c FROM gl_posting_lines")
    bad = db.fetch_all("""SELECT posting_id, sum(debit) d, sum(credit) c FROM gl_posting_lines GROUP BY 1
                          HAVING round(sum(debit), 2) <> round(sum(credit), 2) LIMIT 20""")
    return {"debit": tot["d"], "credit": tot["c"], "balanced": round(tot["d"] - tot["c"], 2) == 0 and not bad, "unbalanced": bad}


def validate_month(month: str) -> date:
    try:
        return periods.parse_month(month)
    except Exception:
        raise HTTPException(400, f"{month} is not a month (YYYY-MM)")


# ------------------------------------------------------------------------------------------------ facts for closing and health
# (read here, inside the ledger package, so the close module in core never reads ledger tables itself)
def open_journals(period: date | None = None) -> dict[str, int]:
    """Journals not yet posted (draft, submitted, sent back), per status; of one month or all."""
    return {r["status"]: r["n"] for r in db.fetch_all(
        """SELECT status, count(*) n FROM gl_manual_journals WHERE status IN ('DRAFT','SUBMITTED','REJECTED')
           AND (%(p)s::date IS NULL OR period=%(p)s) GROUP BY 1""", {"p": period})}


def accruals_posted(period: date) -> int:
    return db.fetch_one("SELECT count(*) n FROM gl_manual_journals WHERE status='POSTED' AND auto_reverse AND period=%s", (period,))["n"]


def open_months_before(m: date) -> list[date]:
    """Months before m that have postings and are not closed."""
    return [r["period"] for r in db.fetch_all("""SELECT DISTINCT p.period FROM gl_postings p LEFT JOIN gl_periods g ON g.period=p.period
                                                 WHERE p.period < %s AND coalesce(g.status, 'OPEN') <> 'CLOSED' ORDER BY 1""", (m,))]


def balance(account_no: str, upto: date | None = None) -> Decimal:
    return db.fetch_one("""SELECT coalesce(sum(l.debit - l.credit), 0) b FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                           WHERE l.account_no=%s AND (%s::date IS NULL OR p.period <= %s)""", (account_no, upto, upto))["b"]


def year_facts(fy: int) -> dict:
    ms = periods.months(fy)
    post = {r["period"]: r for r in db.fetch_all("""
        SELECT period, count(*) postings, sum(total) FILTER (WHERE kind='ORIGINAL') total FROM gl_postings
        WHERE period BETWEEN %s AND %s GROUP BY 1""", (ms[0], ms[-1]))}
    js = {r["period"]: r for r in db.fetch_all("""
        SELECT period, count(*) FILTER (WHERE status IN ('DRAFT','SUBMITTED','REJECTED')) open, count(*) FILTER (WHERE status='POSTED') posted
        FROM gl_manual_journals WHERE period BETWEEN %s AND %s GROUP BY 1""", (ms[0], ms[-1]))}
    st = {r["period"]: r for r in db.fetch_all("SELECT * FROM gl_periods WHERE period BETWEEN %s AND %s", (ms[0], ms[-1]))}
    months = [{"period": m, "month": P.month_key(m), "status": (st.get(m) or {}).get("status", "OPEN"),
               "changed_by": (st.get(m) or {}).get("changed_by"), "changed_at": (st.get(m) or {}).get("changed_at"),
               "note": (st.get(m) or {}).get("note"), "postings": (post.get(m) or {}).get("postings", 0),
               "total": (post.get(m) or {}).get("total") or 0, "journals_open": (js.get(m) or {}).get("open", 0),
               "journals_posted": (js.get(m) or {}).get("posted", 0)} for m in ms]
    special = db.fetch_all("""SELECT id, no, kind, period, status, total, created_by, approved_by FROM gl_manual_journals
                              WHERE kind IN ('OPENING','YEAR_END') AND period BETWEEN %s AND %s ORDER BY id""", (ms[0], ms[-1]))
    bc = db.fetch_one("SELECT count(*) n FROM gl_opening WHERE fy=%s AND amount <> 0", (fy,))["n"]
    return {"months": months, "special": special, "bc_opening_loaded": bc}


def provisional_in_use() -> list[dict]:
    return db.fetch_all("""SELECT a.account_no, a.name FROM gl_accounts a WHERE a.provisional AND a.replaced_by IS NULL
                           AND EXISTS (SELECT 1 FROM posting_rules r WHERE r.active AND (r.debit_account=a.account_no OR r.credit_account=a.account_no))
                           ORDER BY a.account_no""")


def unmapped_with_postings() -> list[str]:
    from . import mapping
    mapped = {r["account_no"] for r in mapping.maps() if r["line_key"]}
    rows = db.fetch_all("""SELECT DISTINCT l.account_no FROM gl_posting_lines l JOIN gl_accounts a USING (account_no)
                           WHERE a.replaced_by IS NULL ORDER BY 1""")
    return [r["account_no"] for r in rows if r["account_no"] not in mapped]


def summary() -> dict:
    return db.fetch_one("""SELECT count(*) n, count(DISTINCT period) months, min(period) first, max(period) last,
                                  count(*) FILTER (WHERE kind='REVERSAL') reversals FROM gl_postings""")
