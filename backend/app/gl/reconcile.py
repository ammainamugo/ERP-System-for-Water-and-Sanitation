"""Reconciliation of a trial-balance upload: every check worked out again from the data as it stands now, with
the figures behind it and what can be done about it on the spot.

Sections (code):
  READ      what was read from the file: accounts, totals, headings, rows with figures that were not read
  DRCR      debits against credits per period column, and rows whose amount equals the difference
  BALANCE   closing balances by class at the upload's period end; accounts missing from the file
  OPENING   opening balances against last year's closing balances (balance-sheet accounts)
  NEW       accounts first seen in this upload and whether they are mapped
  ESTIMATED months that are an even split of a year-to-date figure
"""
import json
from collections import defaultdict

from fastapi import HTTPException

from .. import db
from ..perf import periods
from . import ledger, tb

PL = ("INCOME", "EXPENSE")


def _upload(uid):
    u = db.fetch_one("SELECT * FROM gl_uploads WHERE id=%s", (uid,))
    if not u:
        raise HTTPException(404, "Upload not found")
    return u


def _parsed(u):
    info = u.get("parse_info")
    if isinstance(info, str):
        info = json.loads(info)
    return tb.from_json(info) if info else None


def _col_label(fy, k):
    if k == "net":
        return "Net change for the period"
    if k == "bal":
        return "Balance at the period end"
    if k == "open":
        return "Opening balance"
    return f"{periods.MONTH_LABELS[k]} {periods.months(fy)[k].year}"


def reconcile(uid: int, light: bool = False):
    u = _upload(uid)
    fy = u["fy"]
    p = _parsed(u)
    last = periods.month_index(u["period_to"])
    accts = {a["account_no"]: a for a in ledger.accounts()}
    out = []

    # ---------------------------------------------------------------- READ
    if p:
        kinds = defaultdict(int)
        for r in p.rows:
            kinds[r.kind] += 1
        level = "warn" if p.skipped else "ok"
        text = (f"{kinds['POSTING']} accounts, {kinds['TOTAL']} total lines and {kinds['HEADING']} headings or accounts without figures read."
                + (f" {len(p.skipped)} row(s) with figures were not read as accounts - check them below." if p.skipped else ""))
        sec = {"code": "READ", "level": level, "title": "What was read from the file", "text": text,
               "short": f"{len(p.skipped)} rows not read"}
        if not light:
            keys = ["net", "bal"] if p.format == "BC_TB" else (["open"] if p.has_balance else []) + p.months
            sec["columns"] = [{"key": str(k), "label": _col_label(fy, k)} for k in keys]
            sec["rows"] = [{"no": r.no, "name": r.name, "indent": r.indent, "kind": r.kind,
                            "values": {str(k): r.values.get(k) for k in keys}} for r in p.rows]
            sec["skipped"] = p.skipped
        out.append(sec)

    # ---------------------------------------------------------------- EXPORT (filters of the ERP report)
    if p:
        f = p.filters or {}
        probs, fixes = [], []
        if f.get("indentation"):
            probs.append(f"Indentation Level = {f['indentation']}: accounts indented deeper than level {f['indentation']} "
                         "(e.g. staff costs, administration, depreciation, finance costs) are left out of the file")
            fixes.append("clear the Indentation Level filter")
        if f.get("income_balance"):
            probs.append(f"Income/Balance = {f['income_balance']}: only {f['income_balance'].lower()} accounts are in the file, "
                         "so debits cannot equal credits and balances cannot add up to zero")
            fixes.append("clear the Income/Balance filter")
        if f.get("net_change"):
            probs.append("Net Change <> 0: accounts that did not move are left out")
            fixes.append("clear the Net Change filter")
        if f.get("accounts"):
            probs.append(f"No. = {f['accounts']}: only these account numbers are in the file")
            fixes.append("clear the No. filter")
        dropped = [f"{periods.MONTH_LABELS[d['month']]} ({d['reason']})" for d in (p.dropped or [])]
        lvl = "error" if f.get("indentation") or f.get("accounts") else ("warn" if probs else "ok")
        sec = {"code": "EXPORT", "level": lvl, "title": "Filters on the ERP report", "short": "export filters",
               "text": ("No filters that leave accounts out." if not probs else
                        "The report was exported with filters that leave accounts out: " + "; ".join(probs) + ". In Business Central, "
                        + ", ".join(fixes) + ", keep the date filter 1 July to the last closed month end, and export again.")
               + (f" Columns left out: {', '.join(dropped)}." if dropped else "")}
        if not light:
            sec["filters"] = f
            sec["dropped"] = dropped
        out.append(sec)

    # ---------------------------------------------------------------- CONTROL (the report's own total line)
    if p:
        tots = [r for r in p.rows if r.kind == "TOTAL" and (r.no.startswith(("49", "99")) or
                                                              any(w in r.name.lower() for w in ("income statement", "balance sheet")))]
        if tots:
            tline = tots[-1]
            posting = [r for r in p.rows if r.kind == "POSTING"]
            groups = {"all accounts": posting,
                      "income accounts": [r for r in posting if (accts.get(r.no) or {}).get("class", tb.class_of(r.no)) == "INCOME"],
                      "expense accounts": [r for r in posting if (accts.get(r.no) or {}).get("class", tb.class_of(r.no)) == "EXPENSE"]}
            keys = (["net", "bal"] if p.format == "BC_TB" else (["open"] if p.has_balance else []) + p.months)
            keys = [k for k in keys if tline.values.get(k) is not None]

            def gap(g):
                return sum(abs((tline.values.get(k) or 0) - sum(r.values.get(k, 0.0) for r in groups[g])) for k in keys)
            best = min(groups, key=gap) if keys else "all accounts"
            cols = []
            for k in keys:
                rep_ = tline.values.get(k) or 0.0
                read = sum(r.values.get(k, 0.0) for r in groups[best])
                cols.append({"key": str(k), "label": _col_label(fy, k), "report": round(rep_, 2), "read": round(read, 2),
                             "missing": round(rep_ - read, 2)})
            bad = [c for c in cols if abs(c["missing"]) >= 1 and c["key"] != "open"]
            sec = {"code": "CONTROL", "level": "error" if bad else "ok", "title": f"Report total '{tline.name}' against the accounts read",
                   "short": "accounts missing" if bad else "totals agree",
                   "text": (f"The report's total line agrees with the {best} read." if not bad else
                            f"The report's total line ({tline.no} {tline.name}) matches the {best} only after adding amounts the file "
                            f"does not list: {', '.join(c['label'] + ' ' + format(c['missing'], ',.0f') for c in bad[:6])}"
                            f"{' ...' if len(bad) > 6 else ''}. These are accounts the export left out"
                            f"{' (see the filters above)' if (p.filters or {}).get('indentation') else ''}; the statements and budget "
                            "monitoring miss them for these months until the report is exported without the filter.")}
            if not light:
                sec["columns"] = cols
                sec["compared_with"] = best
            out.append(sec)

    # ---------------------------------------------------------------- DRCR
    if p:
        posting = [r for r in p.rows if r.kind == "POSTING"]
        keys = ["net"] if p.format == "BC_TB" else p.months
        cols, bad = [], []
        pl_only = (p.filters or {}).get("income_balance") == "Income Statement"
        for k in keys:
            dr = sum(r.values.get(k, 0.0) for r in posting if r.values.get(k, 0.0) > 0)
            cr = -sum(r.values.get(k, 0.0) for r in posting if r.values.get(k, 0.0) < 0)
            diff = dr - cr
            hints = []
            if abs(diff) >= 1:
                bad.append(_col_label(fy, k))
                for r in ([] if pl_only else p.rows):
                    v = r.values.get(k)
                    if v is None:
                        continue
                    if abs(abs(v) - abs(diff)) < 1:
                        hints.append(f"{r.no} {r.name} ({'read as a ' + r.kind.lower()}) = {v:,.2f}: equal to the difference")
                    elif r.kind == "POSTING" and abs(abs(2 * v) - abs(diff)) < 1:
                        hints.append(f"{r.no} {r.name} = {v:,.2f}: half the difference - is its sign reversed?")
                for sk in ([] if pl_only else p.skipped):
                    if any(abs(abs(x) - abs(diff)) < 1 for x in sk["figures"]):
                        hints.append(f"Row {sk['row']} '{sk['text']}' (not read) has a figure equal to the difference")
            cols.append({"key": str(k), "label": _col_label(fy, k), "debits": round(dr, 2), "credits": round(cr, 2),
                         "difference": round(diff, 2), "hints": hints[:8]})
        pl_only = (p.filters or {}).get("income_balance") == "Income Statement"
        sec = {"code": "DRCR", "level": ("info" if pl_only and bad else "error" if bad else "ok"), "title": "Debits and credits",
               "short": "debits ≠ credits: " + ", ".join(b.split(" ")[0] for b in bad[:4]) + ("…" if len(bad) > 4 else "") if bad else "debits = credits",
               "text": ("Debits equal credits in every period column." if not bad else
                        "This file holds only profit-or-loss accounts, so each month's difference is its profit or loss, not an "
                        "error. Debits and credits can only be checked on a file with every account." if pl_only else
                        f"Debits and credits differ in {', '.join(bad)}. Usually a row read as a total that is an account "
                        "(or the other way round), or a row that was not read: see the hints, correct the row's kind under "
                        "'What was read' and re-apply, or export the report again with all accounts.")}
        if not light:
            sec["columns"] = cols
        out.append(sec)

    # ---------------------------------------------------------------- BALANCE
    bal = ledger.closing(fy, last)
    by_class = defaultdict(float)
    for no, v in bal.items():
        by_class[(accts.get(no) or {}).get("class") or tb.class_of(no)] += v
    total = sum(bal.values())
    prev = ledger.closing(fy - 1, 11) if db.fetch_one("SELECT 1 FROM gl_opening WHERE fy=%s LIMIT 1", (fy - 1,)) else {}
    in_file = {r.no for r in p.rows} if p else set()
    carried = [r["account_no"] for r in db.fetch_all("SELECT account_no FROM gl_opening WHERE fy=%s AND source='CARRIED'", (fy,))]
    anchored = bool(db.fetch_one("SELECT 1 FROM rf_audited WHERE fy=%s LIMIT 1", (fy - 1,)))
    pl_file = p is not None and (p.filters or {}).get("income_balance") == "Income Statement"
    sec = {"code": "BALANCE", "level": "ok" if abs(total) < 1 else ("info" if pl_file else "warn"), "short": "balances ≠ 0",
           "title": f"Balances at {periods.month_end(periods.months(fy)[last]):%d %b %Y}",
           "text": ("The balances add up to zero: the trial balance is complete." if abs(total) < 1 else
                    f"The balances add up to {total:,.2f}, not zero: accounts are missing (most often equity, retained earnings "
                    "and fixed assets that did not move, left out by the 'Net Change <> 0' filter) or the opening balances "
                    "are incomplete." + (" The PSASB statements are not affected: they start from the audited figures."
                                         if anchored else " Enter the audited figures so the PSASB statements still balance."))
           + (" This file itself has no balance-sheet accounts (Income Statement only); the balances come from your other uploads."
              if pl_file else "")}
    if not light:
        sec["classes"] = [{"class": c, "amount": round(by_class.get(c, 0.0), 2)} for c in ("ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE")]
        sec["total"] = round(total, 2)
        sec["carried"] = [{"account_no": no, "name": (accts.get(no) or {}).get("name"), "balance": round(bal.get(no, 0.0), 2)} for no in carried]
        sec["not_in_file"] = [{"account_no": no, "name": (accts.get(no) or {}).get("name"), "last_year": round(v, 2)}
                              for no, v in sorted(prev.items()) if abs(v) > 0.5 and no not in in_file and no not in carried][:300]
        sec["anchored"] = anchored
    out.append(sec)

    # ---------------------------------------------------------------- OPENING
    if prev:
        rows = []
        for r in db.fetch_all("SELECT account_no, amount, source FROM gl_opening WHERE fy=%s", (fy,)):
            no = r["account_no"]
            cls = (accts.get(no) or {}).get("class") or tb.class_of(no)
            if cls in PL:
                continue
            pv = prev.get(no, 0.0)
            d = float(r["amount"]) - pv
            if abs(d) > 1:
                rows.append({"account_no": no, "name": (accts.get(no) or {}).get("name"), "class": cls, "opening": float(r["amount"]),
                             "last_year_closing": round(pv, 2), "difference": round(d, 2), "source": r["source"]})
        sec = {"code": "OPENING", "level": "warn" if rows else "ok", "title": "Opening balances against last year's closing",
               "short": f"opening differs ({len(rows)})",
               "text": ("Opening balances agree with last year's closing balances." if not rows else
                        f"{len(rows)} balance-sheet account(s) open differently from last year's closing balance. The ERP has "
                        "entries dated in last year that came after last year's trial balance was loaded (late or audit "
                        "entries). Either load last year's trial balance again, or use last year's closing balance as the "
                        "opening for the accounts you select.")}
        if not light:
            sec["rows"] = rows
        out.append(sec)

    # ---------------------------------------------------------------- NEW
    new = db.fetch_all("""SELECT a.account_no, a.name, a.class, a.budget_line, m.line_key FROM gl_accounts a
                          LEFT JOIN rf_map m USING (account_no) WHERE a.first_seen=%s AND a.kind='POSTING' ORDER BY 1""", (uid,))
    if new:
        open_ = [r for r in new if not r["line_key"] or (r["class"] in PL and not r["budget_line"])]
        sec = {"code": "NEW", "level": "warn" if open_ else "ok", "title": "Accounts first seen in this file",
               "short": f"{len(open_)} accounts to map",
               "text": (f"{len(new)} new account(s), all mapped." if not open_ else
                        f"{len(open_)} of {len(new)} new account(s) still need a PSASB line or a budget line.")}
        if not light:
            sec["rows"] = new
        out.append(sec)

    # ---------------------------------------------------------------- ESTIMATED
    est = [r["month"] for r in db.fetch_all("SELECT DISTINCT month FROM gl_net WHERE upload_id=%s AND estimated ORDER BY 1", (uid,))]
    if est:
        names = ", ".join(periods.MONTH_LABELS[m] for m in est)
        out.append({"code": "ESTIMATED", "level": "warn", "title": "Estimated months", "short": f"estimated: {names}",
                    "text": f"{names}: this file gives a year-to-date figure, spread evenly over months with no file of their own. "
                            "Upload 'Trial Balance by Period' for the year (or one file per month) to replace the estimates."})
    return {"upload": {k: u[k] for k in ("id", "filename", "format", "fy", "period_from", "period_to", "basis", "accounts", "uploaded_at", "uploaded_by")},
            "fy_label": periods.fy_label(fy), "sections": out, "can_reapply": p is not None}


def summary(uid: int):
    """Badges for the uploads list: the live state of each check."""
    try:
        return [{"code": s["code"], "level": s["level"], "text": s["text"], "short": s.get("short")}
                for s in reconcile(uid, light=True)["sections"]]
    except Exception:  # pragma: no cover - an upload from before v3.4.2 without stored rows
        return None


# ------------------------------------------------------------------ fixes
def set_kinds(uid: int, changes: dict, by: str | None):
    """Correct how rows were read (account / total / heading) and load the file again from the stored rows."""
    u = _upload(uid)
    p = _parsed(u)
    if not p:
        raise HTTPException(400, "This upload was made before rows were kept; upload the file again.")
    for r in p.rows:
        if r.no in changes and changes[r.no] in ("POSTING", "TOTAL", "HEADING"):
            r.kind = changes[r.no]
    return reapply(uid, by, p)


def reapply(uid: int, by: str | None, p=None):
    u = _upload(uid)
    p = p or _parsed(u)
    if not p:
        raise HTTPException(400, "This upload was made before rows were kept; upload the file again.")
    db.execute("DELETE FROM gl_net WHERE upload_id=%s", (uid,))
    db.execute("DELETE FROM gl_opening WHERE upload_id=%s", (uid,))
    db.execute("UPDATE gl_accounts SET first_seen=NULL WHERE first_seen=%s", (uid,))
    db.execute("DELETE FROM gl_uploads WHERE id=%s", (uid,))
    r = ledger.apply(p, u["filename"], by or u["uploaded_by"])
    return {"id": r["id"], "accounts": r["accounts"]}


def use_last_year(uid: int, accounts: list, by: str | None):
    """Opening balance = last year's closing balance for the accounts given."""
    u = _upload(uid)
    fy = u["fy"]
    prev = ledger.closing(fy - 1, 11)
    n = 0
    for no in accounts:
        db.execute("INSERT INTO gl_opening (fy, account_no, amount, source, upload_id) VALUES (%s,%s,%s,'CARRIED',NULL) "
                   "ON CONFLICT (fy, account_no) DO UPDATE SET amount=EXCLUDED.amount, source='CARRIED', upload_id=NULL",
                   (fy, no, prev.get(no, 0.0)))
        n += 1
    return {"accounts": n}
