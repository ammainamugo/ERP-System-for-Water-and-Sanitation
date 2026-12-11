"""PSASB statements from the general ledger.

Profit or loss: the year-to-date movement of the accounts mapped to each line.

Financial position: each line = the audited figure at the end of last year + this year's movement of
the accounts mapped to it. ERP trial balances are often exported with 'Net Change <> 0', which drops the
accounts that did not move, and year-end audit adjustments are not always posted in the ERP - so the
ledger's own balances do not add up to the audited statements. Movements are complete in any case
(debits equal credits), so anchoring on the audited figures gives a balance sheet that balances and
agrees with the last audit. Without audited figures the ledger balances are used and the gap is shown.

Retained earnings = audited retained earnings + profit for the period (+ movements of accounts mapped
to retained earnings, e.g. prior-year adjustments).
"""
import io
import re
from collections import defaultdict

from fastapi import HTTPException

from .. import db
from ..perf import budget, periods
from . import frameworks as F
from . import erp_ledger, ledger, mapping

SIGN = {"INCOME": -1.0, "EXPENSE": 1.0, "ASSET": 1.0, "LIABILITY": -1.0, "EQUITY": -1.0}


def _nature(line, by_key):
    """Nature of a line from its statement section."""
    if line.get("nature"):
        return line["nature"]
    if line["statement"] == "NOTE" and line.get("parent_key") in by_key:
        return _nature(by_key[line["parent_key"]], by_key)
    sec = line["key"].split(".")[1] if "." in line["key"] else ""
    return F.NATURE.get(sec)


def pick_framework(fy: int, kind: str | None, fid: int | None = None):
    if fid:
        return F.framework(fid)
    f = F.active(kind or "QUARTERLY", fy) or F.active("ANNUAL" if (kind or "QUARTERLY") == "QUARTERLY" else "QUARTERLY", fy)
    if not f:
        raise HTTPException(400, "No PSASB reporting template is active. Load one under Reporting templates.")
    return F.framework(f["id"])


def _eval(formula, val):
    total, sign = 0.0, 1.0
    for tok in re.findall(r"[+-]|[A-Z][A-Z0-9_.]*", formula or ""):
        if tok in "+-":
            sign = 1.0 if tok == "+" else -1.0
        else:
            total += sign * (val.get(tok) or 0.0)
    return total


def _resolve(key, keys, by_key_all):
    """Line of this framework an account mapped to `key` counts in (a note line missing from this template
    rolls up to its statement line)."""
    if key in keys:
        return key
    if key.startswith("N."):
        parent = key[2:].rsplit(".", 1)[0]
        if parent in keys:
            return parent
    return None


def _fallback(key, lines):
    """A line this template dropped (e.g. 'Taxation' under current liabilities): the 'other' line of the same
    statement section, else its first line, so the statements still balance; reported as a check."""
    k = key[2:].rsplit(".", 1)[0] if key.startswith("N.") else key
    parts = k.split(".")
    if len(parts) < 3:
        return None
    sec = f"{parts[0]}.{parts[1]}."
    cands = [l["key"] for l in lines if l["kind"] == "LINE" and l["statement"] in ("SOPL", "SOFP") and l["key"].startswith(sec)]
    return next((c for c in cands if "OTHER" in c), cands[0] if cands else None)


SOURCES = ("bc", "erp")


def _src(source: str | None):
    """bc: Business Central trial balances (uploaded); erp: the ERP's own ledger (posting engine and journals, v4.18)."""
    if (source or "bc") not in SOURCES:
        raise HTTPException(400, "Source is bc (Business Central uploads) or erp (the ERP ledger)")
    return erp_ledger if source == "erp" else ledger


def compute(fy: int, upto: int | None = None, kind: str | None = None, fid: int | None = None, source: str | None = None):
    L = _src(source)
    have = L.months_loaded(fy)
    if not have:
        raise HTTPException(400, f"No trial balance has been loaded for {periods.fy_label(fy)}." if L is ledger else
                            f"Nothing is posted to the ERP ledger for {periods.fy_label(fy)} yet.")
    upto = max(have) if upto is None else upto
    fw = pick_framework(fy, kind, fid)
    lines = fw["lines"]
    by_key = {l["key"]: l for l in lines}
    keys = set(by_key)
    fm = F.formulas(fw["id"])
    accts = {a["account_no"]: a for a in L.accounts()}
    amap = {r["account_no"]: r["line_key"] for r in mapping.maps()}
    # a provisional account that has its real number reports where the real account reports
    for a in accts.values():
        if a.get("replaced_by") and a["account_no"] not in amap and a["replaced_by"] in amap:
            amap[a["account_no"]] = amap[a["replaced_by"]]
    amounts = L.month_amounts(fy, upto)
    move = {no: sum(v[m] or 0.0 for m in range(upto + 1)) for no, v in amounts.items()}
    bal = L.closing(fy, upto)
    # the ERP ledger carries its own opening balances (OPENING journal): it is never anchored on audited figures
    anchor = mapping.audited(fy - 1) if L is ledger else {}
    own_audit = mapping.audited(fy) if upto == 11 and L is ledger else {}
    sofp_anchored = any(by_key.get(k, {}).get("statement") == "SOFP" for k in anchor)

    val = defaultdict(float)          # line key -> presented value
    drill = defaultdict(list)          # line key -> accounts
    unmapped = []
    re_key = next((k for k in keys if k.endswith("RETAINED_EARNINGS") and by_key[k]["statement"] == "SOFP"), None)
    fell_back = []
    for no in set(move) | set(bal):
        a = accts.get(no)
        if not a or a["kind"] != "POSTING":
            continue
        k = amap.get(no)
        line_key = _resolve(k, keys, by_key) if k else None
        mv, cl = move.get(no, 0.0), bal.get(no, 0.0)
        if k and not line_key:
            line_key = _fallback(k, lines)
            if line_key and (abs(mv) > 0.005 or abs(cl) > 0.005):
                fell_back.append(f"{no} {a['name']} -> {by_key[line_key]['label']}")
        if not line_key:
            if abs(mv) > 0.005 or abs(cl) > 0.005:
                unmapped.append({"account_no": no, "name": a["name"], "class": a["class"], "movement": mv, "balance": cl,
                                 "mapped_to": k})
            continue
        line = by_key[line_key]
        stmt_key = line["parent_key"] if line["statement"] == "NOTE" else line_key
        stmt = by_key.get(stmt_key, line)
        nat = _nature(stmt, by_key) or ("INCOME" if a["class"] == "INCOME" else "EXPENSE")
        s = SIGN.get(nat, 1.0)
        if stmt["statement"] == "SOPL":
            amt = s * mv
            for kk in {line_key, stmt_key}:
                val[kk] += amt
            entry = {"account_no": no, "name": a["name"], "amount": amt, "movement": mv}
        else:
            amt_move, amt_bal = s * mv, s * cl
            if line_key != stmt_key:
                val[line_key] += amt_bal
            val[stmt_key] += amt_move if sofp_anchored else amt_bal
            entry = {"account_no": no, "name": a["name"], "amount": amt_move if sofp_anchored else amt_bal,
                     "movement": amt_move, "balance": amt_bal}
        drill[line_key].append(entry)
        if line_key != stmt_key:
            drill[stmt_key].append({**entry, "via": line["label"]})

    # profit or loss totals
    for l in lines:
        if l["statement"] == "SOPL" and l["kind"] == "TOTAL":
            val[l["key"]] = _eval(fm.get(l["key"]), val)
    pat = next((val[k] for k in (l["key"] for l in lines if l["statement"] == "SOPL" and "AFTER_TAX" in l["key"])), None)
    if pat is None:
        pat = next((val[l["key"]] for l in lines if l["statement"] == "SOPL" and "BEFORE_TAX" in l["key"]), 0.0)
    # retained earnings: P&L accounts are not closed off in the ERP during the year
    if re_key:
        if sofp_anchored:
            val[re_key] += pat
        else:
            unclosed = sum(-bal.get(no, 0.0) for no, a in accts.items() if a["kind"] == "POSTING" and a["class"] in ("INCOME", "EXPENSE"))
            val[re_key] += unclosed
        drill[re_key].append({"account_no": "", "name": "Profit/(loss) for the period", "amount": pat})
    if sofp_anchored:
        for k, v in anchor.items():
            if k in keys and by_key[k]["statement"] == "SOFP":
                val[k] += v
                drill[k].insert(0, {"account_no": "", "name": f"Audited balance at 30 June {fy}", "amount": v})
    for l in lines:
        if l["statement"] == "SOFP" and l["kind"] == "TOTAL":
            val[l["key"]] = _eval(fm.get(l["key"]), val)

    # notes: a reconciling line where the statement figure carries the audited anchor
    notes = defaultdict(list)
    for l in lines:
        if l["statement"] == "NOTE" and l["parent_key"] in keys:
            notes[l["parent_key"]].append(l)
    note_out = {}
    for parent, ls in notes.items():
        rows = [{"key": l["key"], "label": l["label"], "value": val.get(l["key"], 0.0), "entity": l["change"] == "ENTITY"}
                for l in ls]
        direct = sum(e["amount"] for e in drill.get(parent, []) if not e.get("via") and e.get("account_no"))
        total = val.get(parent, 0.0)
        noted = sum(r["value"] for r in rows)
        p = by_key[parent]
        other = total - noted
        if p["statement"] == "SOFP" and sofp_anchored and abs(other) > 0.5:
            rows.append({"key": parent + ".RECON", "label": "Opening balances and audit adjustments not in the ERP ledger",
                         "value": other, "entity": True, "reconciling": True})
        elif abs(direct) > 0.5:
            rows.append({"key": parent + ".OTHER", "label": "Other (accounts mapped to the line only)", "value": direct, "entity": True})
        if any(abs(r["value"]) > 0.005 for r in rows) or p["statement"] in ("SOPL", "SOFP"):
            note_out[parent] = {"key": parent, "label": p["label"], "note_ref": p["note_ref"], "rows": rows, "total": total}

    # comparatives
    prev_have = L.months_loaded(fy - 1)
    prev = {}
    if prev_have and upto < 11:
        pm = L.month_amounts(fy - 1, upto)
        pmove = {no: sum(v[m] or 0.0 for m in range(upto + 1)) for no, v in pm.items()}
        for no, mv in pmove.items():
            k = amap.get(no)
            lk = (_resolve(k, keys, by_key) or _fallback(k, lines)) if k else None
            if not lk:
                continue
            ln = by_key[lk]
            sk = ln["parent_key"] if ln["statement"] == "NOTE" else lk
            if by_key[sk]["statement"] == "SOPL":
                prev[sk] = prev.get(sk, 0.0) + SIGN.get(_nature(by_key[sk], by_key) or "EXPENSE", 1.0) * mv
        est_prev = any(prev_have.get(m) == "estimated" for m in range(upto + 1))
        prev_basis = f"{periods.fy_label(fy - 1)} same period (ledger{', months estimated' if est_prev else ''})"
    else:
        prev = {k: v for k, v in anchor.items() if k in keys and by_key[k]["statement"] == "SOPL"}
        prev_basis = f"{periods.fy_label(fy - 1)} audited (full year)"
    for l in lines:
        if l["statement"] == "SOPL" and l["kind"] == "TOTAL":
            prev[l["key"]] = _eval(fm.get(l["key"]), prev)
    prev_sofp = {k: v for k, v in anchor.items() if k in keys}
    for l in lines:
        if l["statement"] == "SOFP" and l["kind"] == "TOTAL":
            prev_sofp[l["key"]] = _eval(fm.get(l["key"]), prev_sofp)

    def table(st, comp):
        out = []
        for l in lines:
            if l["statement"] != st:
                continue
            out.append({"key": l["key"], "label": l["label"], "kind": l["kind"], "note_ref": l["note_ref"],
                        "value": None if l["kind"] == "HEADING" else round(val.get(l["key"], 0.0), 2),
                        "prior": None if l["kind"] == "HEADING" else round(comp.get(l["key"], 0.0), 2),
                        "audited": own_audit.get(l["key"]), "entity": l["change"] == "ENTITY",
                        "has_note": l["key"] in note_out, "accounts": len(drill.get(l["key"], []))})
        return out

    sopl, sofp = table("SOPL", prev), table("SOFP", prev_sofp)
    ta = next((r["value"] for r in sofp if r["key"].endswith("TOTAL_ASSETS")), 0.0)
    tel = next((r["value"] for r in sofp if r["key"].endswith("TOTAL_EQUITY_AND_LIABILITIES")), 0.0)
    month_end = periods.month_end(periods.months(fy)[upto])
    checks = []
    est = [periods.MONTH_LABELS[m] for m in range(upto + 1) if have.get(m) == "estimated"]
    missing = [periods.MONTH_LABELS[m] for m in range(upto + 1) if m not in have]
    if missing:
        checks.append({"level": "warn", "text": f"No trial balance for {', '.join(missing)}: treated as no movement."})
    if est:
        checks.append({"level": "warn", "text": f"Months {', '.join(est)} are an even split of a year-to-date trial balance - "
                                                "upload monthly trial balances for exact monthly and quarterly figures."})
    if abs(ta - tel) > 1:
        checks.append({"level": "error", "text": f"The statement of financial position does not balance: assets {ta:,.0f} vs "
                                                 f"equity and liabilities {tel:,.0f} (difference {ta - tel:,.0f}). "
                                                 "Map the accounts listed as unmapped, or check the audited figures."})
    else:
        checks.append({"level": "ok", "text": "Assets equal equity and liabilities."})
    neg = [r["label"] for r in sofp if r["kind"] == "LINE" and (r["value"] or 0) < -1 and "RETAINED" not in r["key"]]
    if neg:
        checks.append({"level": "warn", "text": "Negative balance on " + ", ".join(neg) + ": check the classification "
                                                "(e.g. move the current portion of borrowings with an adjusting journal)."})
    if fell_back:
        checks.append({"level": "warn", "text": f"{len(fell_back)} account(s) are mapped to a line this template does not have and "
                                                "are shown under the nearest line - remap them under Chart of accounts: " + "; ".join(fell_back)})
    if unmapped:
        checks.append({"level": "warn", "text": f"{len(unmapped)} account(s) with figures are not mapped to a line of this template."})
    if not sofp_anchored:
        checks.append({"level": "warn", "text": f"No audited figures at 30 June {fy}: the financial position uses the ledger "
                                                "balances, which miss accounts the ERP export left out. Enter the audited "
                                                "statement of financial position under Audited figures."})
    if own_audit:
        diffs = [r for r in sofp + sopl if r["audited"] is not None and abs(r["audited"] - (r["value"] or 0)) > 1]
        if diffs:
            checks.append({"level": "info", "text": f"{len(diffs)} line(s) differ from the audited statements of "
                                                    f"{periods.fy_label(fy)} - year-end and audit adjustments not posted in the ERP. "
                                                    "Post them as adjusting journals to reconcile."})
    return {
        "fy": fy, "fy_label": periods.fy_label(fy), "upto": upto, "period_end": month_end,
        "period_label": f"{'Year' if upto == 11 else 'Period'} ended {month_end:%d %B %Y}",
        "quarter": (upto // 3 + 1) if upto % 3 == 2 else None,
        "framework": {k: fw[k] for k in ("id", "code", "name", "kind", "from_fy")},
        "basis": "anchored" if sofp_anchored else "ledger", "prior_basis": prev_basis,
        "months": {periods.MONTH_LABELS[m]: have[m] for m in sorted(have)},
        "sopl": sopl, "sofp": sofp, "notes": list(note_out.values()), "drill": {k: v for k, v in drill.items()},
        "unmapped": sorted(unmapped, key=lambda r: r["account_no"]), "checks": checks,
        "_val": val, "_lines": lines, "_anchor": anchor, "_prev_sofp": prev_sofp,
    }


# ------------------------------------------------------------------ cash flows
def _find(rows_or_val, *words, statement=None, lines=None):
    for l in lines:
        if statement and l["statement"] != statement:
            continue
        if all(w in l["key"] for w in words):
            return l["key"]
    return None


def cash_flow(c):
    """Statement of cash flows in the template's (direct) layout, derived from the statements:
    receipts = income adjusted for the change in receivables and deposits; payments = cash expenses
    adjusted for the change in payables and prepayments; investing = change in PPE plus depreciation;
    financing = change in borrowings and capital grants. The indirect reconciliation is given too."""
    lines, val, prev = c["_lines"], c["_val"], c["_prev_sofp"]
    k = lambda *w, st="SOFP": _find(None, *w, statement=st, lines=lines)
    d = lambda key: (val.get(key, 0.0) - prev.get(key, 0.0)) if key else 0.0
    g = lambda key: val.get(key, 0.0) if key else 0.0
    rec_k, pay_k = k("TRADE", "RECEIVABLE"), k("TRADE_AND_OTHER_PAYABLES")
    dep_k, pre_k = k("REFUNDABLE_DEPOSITS"), k("CA.PREPAYMENTS")
    ppe_k, int_k = k("PROPERTY_PLANT"), k("INTANGIBLE")
    cash_k = k("BANK_AND_CASH")
    grants_k = k("CAPITAL_GRANTS")
    borrow = [l["key"] for l in lines if l["statement"] == "SOFP" and "BORROWINGS" in l["key"]]
    dep_exp = g(k("DEPRECIATION", st="SOPL"))
    provisions = sum(e["amount"] for key, es in c["drill"].items() for e in es
                     if key.startswith("SOPL.EXP.GENERAL") and str(e.get("account_no", "")).startswith("43") and not e.get("via"))
    d_rec, d_pay, d_dep, d_pre = d(rec_k), d(pay_k), d(dep_k), d(pre_k)
    capex = d(ppe_k) + dep_exp
    capex_int = d(int_k)
    d_borrow = sum(d(b) for b in borrow)
    d_grants = d(grants_k)
    sopl = {r["key"]: r["value"] or 0.0 for r in c["sopl"]}
    sp = lambda *w: next((v for kk, v in sopl.items() if all(x in kk for x in w)), 0.0)
    op_rev, oth, fin, grants = sp("OPERATING_REVENUE"), sp("OTHER_INCOME") + sp("OTHER_GAINS"), sp("FINANCE_INCOME"), sp("GRANTS_INCOME")
    staff, board, maint, fcost = sp("STAFF_COSTS"), sp("BOARD_EXPENSES"), sp("MAINTENANCE"), sp("FINANCE_COSTS")
    gen = sp("GENERAL_AND_OPERATION") - provisions
    # provisions for bad debts reduce receivables: add them back to the receivables movement
    rec_cash = op_rev - (d_rec + provisions)
    pay_gen = gen - d_pay + d_pre
    values = {   # first match wins: longer phrases first
        "REFUND_OF_CUSTOMER_DEPOSITS": max(-d_dep, 0.0), "OPERATING_RECEIPTS": rec_cash, "OTHER_INCOME": oth, "FINANCE_INCOME": fin, "GRANTS_INCOME": grants,
        "CUSTOMER_DEPOSITS": max(d_dep, 0.0),
        "STAFF_COSTS": staff, "BOARD_EXPENSES": board, "GENERAL_AND_OPERATION": pay_gen, "MAINTENANCE": maint, "FINANCE_COSTS": fcost,
        "PURCHASE_OF_PROPERTY_PLANT": -capex, "PURCHASE_OF_INTANGIBLE": -capex_int,
        "PROCEEDS_FROM_BORROWINGS": max(d_borrow, 0.0), "REPAYMENT_OF_BORROWINGS": min(d_borrow, 0.0),
        "CAPITAL_GRANTS_RECEIVED": d_grants,
    }
    opening_cash = prev.get(cash_k, 0.0)
    closing_cash = g(cash_k)
    out = []
    receipts = payments = inv = finc = 0.0
    for l in lines:
        if l["statement"] != "SOCF":
            continue
        key, sec = l["key"], l["key"].split(".")[1]
        v = None
        if l["kind"] == "LINE":
            v = next((x for w, x in values.items() if w in key), 0.0)
            if "BEGINNING" in key:
                v = opening_cash
            if sec == "REC":
                receipts += v
            elif sec == "PAY":
                payments += v
            elif sec == "INV":
                inv += v
            elif sec == "FIN" and "CASH_AND_CASH" not in key and "EFFECTS" not in key:
                finc += v
        elif l["kind"] == "TOTAL":
            if "TOTAL_RECEIPTS" in key:
                v = receipts
            elif "TOTAL_PAYMENTS" in key:
                v = payments
            elif "OPERATING" in key:
                v = receipts - payments
            elif "INVESTING" in key:
                v = inv
            elif "FINANCING" in key:
                v = finc
            elif "INCREASE" in key:
                v = receipts - payments + inv + finc
            elif "END" in key:
                v = opening_cash + receipts - payments + inv + finc
        out.append({"key": key, "label": l["label"], "kind": l["kind"], "value": None if v is None else round(v, 2),
                    "entity": l["change"] == "ENTITY"})
    computed_end = opening_cash + receipts - payments + inv + finc
    diff = closing_cash - computed_end
    pbt = next((r["value"] for r in c["sopl"] if "BEFORE_TAX" in r["key"]), 0.0) or 0.0
    indirect = [
        ("Profit/(loss) for the period", pbt), ("Depreciation and amortisation", dep_exp),
        ("Provisions (bad debts, unrecoverable VAT)", provisions),
        ("(Increase)/decrease in receivables", -(d_rec + provisions)), ("(Increase)/decrease in prepayments", -d_pre),
        ("Increase/(decrease) in trade and other payables", d_pay), ("Increase/(decrease) in refundable deposits", d_dep),
    ]
    ops = sum(v for _, v in indirect)
    indirect.append(("Net cash from operating activities", ops))
    indirect = [(a, b if abs(b) >= 0.005 else 0.0) for a, b in indirect]
    indirect += [("Purchase of property, plant and equipment", -capex), ("Capital grants received", d_grants),
                 ("Net change in borrowings", d_borrow), ("Increase/(decrease) in cash", ops - capex - capex_int + d_grants + d_borrow),
                 ("Cash and cash equivalents at the beginning", opening_cash),
                 ("Cash and cash equivalents at the end (per statement of financial position)", closing_cash)]
    other = closing_cash - (opening_cash + ops - capex - capex_int + d_grants + d_borrow)
    return {"rows": out, "indirect": [{"label": a, "value": round(b, 2)} for a, b in indirect],
            "opening_cash": opening_cash, "closing_cash": closing_cash, "difference": round(diff, 2),
            "unclassified": round(other, 2),
            "note": "Derived from the movement in the statement of financial position (PSASB direct layout). "
                    "Movements in balance-sheet lines not listed (tax, short-term deposits, other reserves) are shown "
                    "as the difference; classify them with adjusting journals or map the accounts."}


# ------------------------------------------------------------------ changes in equity
def changes_in_equity(c):
    """One column per equity line of the financial position: balance at 1 July (audited), profit for the
    period, other movements (capital grants received, transfers), balance at the period end."""
    lines, val, prev = c["_lines"], c["_val"], c["_prev_sofp"]
    eq = [l for l in lines if l["statement"] == "SOFP" and l["kind"] == "LINE" and l["key"].split(".")[1] == "EQ"]
    eq = [l for l in eq if abs(val.get(l["key"], 0)) > 0.005 or abs(prev.get(l["key"], 0)) > 0.005] or eq
    pat = next((r["value"] for r in c["sopl"] if "AFTER_TAX" in r["key"]), None)
    if pat is None:
        pat = next((r["value"] for r in c["sopl"] if "BEFORE_TAX" in r["key"]), 0.0)
    cols = [{"key": l["key"], "label": l["label"]} for l in eq]
    rows = []
    open_ = {l["key"]: prev.get(l["key"], 0.0) for l in eq}
    profit = {l["key"]: (pat or 0.0) if "RETAINED" in l["key"] else 0.0 for l in eq}
    close = {l["key"]: val.get(l["key"], 0.0) for l in eq}
    other = {k: close[k] - open_[k] - profit[k] for k in close}
    for label, d in ((f"Balance as at 1 July {c['fy']}", open_), ("Profit/(loss) for the period", profit),
                     ("Capital grants received and other movements", other), (f"Balance as at {c['period_end']:%d %B %Y}", close)):
        rows.append({"label": label, "values": [round(d[k], 2) for k in close], "total": round(sum(d.values()), 2)})
    return {"columns": cols, "rows": rows}


# ------------------------------------------------------------------ budget comparison
BUDGET_GROUPS = [  # budget line code prefix -> words in the PSASB budget statement key
    (("O-GRANTS",), "GRANTS"), (("O-INTEREST",), "FINANCE_INCOME"), (("R-",), "OPERATING_REVENUE"),
    (("O-",), "NON_OPERATING|OTHER_GAINS|OPERATING_REVENUE"),
    (("E-SAL", "E-ALLOW", "E-OT", "E-LEAVE", "E-PENSION", "E-NSSF", "E-HOUSING", "E-BONUS", "E-CASUAL", "E-GRATUITY", "E-INTERN"), "STAFF"),
    (("E-BOARD", "E-AGM"), "BOARD"), (("E-RM", "E-SEWERLINES", "E-COMPUTER"), "MAINTENANCE"),
    (("E-INTEREST", "E-BANK"), "FINANCE_COSTS"), (("E-DEPREC",), "DEPRECIATION"), (("E-PROV",), None),
    (("E-",), "GENERAL_AND_OPERATIONS"), (("C-",), "CAPITAL_EXPENDITURE"),
]


def _bkey(code, lines):
    for pres, words in BUDGET_GROUPS:
        if code.startswith(pres):
            if words is None:
                return None
            for w in words.split("|"):
                k = next((l["key"] for l in lines if l["statement"] == "BUDGET" and l["kind"] == "LINE" and w in l["key"]), None)
                if k:
                    return k
            return None
    return None


def budget_statement(c):
    fy, upto, lines = c["fy"], c["upto"], c["_lines"]
    cur, orig = budget.current(fy), budget.original(fy)
    if not cur:
        return {"rows": [], "note": "No approved budget for this year."}
    cl = {ln["code"]: ln for ln in budget.lines(cur["id"])}
    ol = {ln["code"]: ln for ln in budget.lines(orig["id"])} if orig else cl
    acts = budget.line_actuals(fy, cl)
    agg = defaultdict(lambda: {"original": 0.0, "final": 0.0, "ytd_budget": 0.0, "actual": 0.0, "lines": []})
    for code, ln in cl.items():
        k = _bkey(code, lines)
        if not k:
            continue
        mo = [float(x or 0) for x in (ln["months"] or [])] + [0.0] * 12
        oo = [float(x or 0) for x in (ol.get(code, {}).get("months") or [])] + [0.0] * 12
        a = sum(x or 0.0 for x in acts.get(code, [])[:upto + 1])
        g = agg[k]
        g["original"] += sum(oo[:12])
        g["final"] += sum(mo[:12])
        g["ytd_budget"] += sum(mo[:upto + 1])
        g["actual"] += a
        g["lines"].append({"code": code, "name": ln["name"], "final": sum(mo[:12]), "ytd_budget": sum(mo[:upto + 1]), "actual": a})
    F4 = ("original", "final", "ytd_budget", "actual")
    zero = {f: 0.0 for f in F4}
    income, recurrent, capital = dict(zero), dict(zero), dict(zero)
    side = "income"
    for l in lines:   # the template's headings say which side a line is on (keys may keep an older section)
        if l["statement"] != "BUDGET":
            continue
        if l["kind"] == "HEADING":
            side = "expense" if re.search(r"EXP|PAY", l["key"].split(".")[1]) else "income"
        elif l["kind"] == "LINE" and l["key"] in agg:
            tgt = capital if "CAPITAL" in l["key"] else (income if side == "income" else recurrent)
            for f in F4:
                tgt[f] += agg[l["key"]][f]
    rows = []
    for l in lines:
        if l["statement"] != "BUDGET":
            continue
        k = l["key"]
        if l["kind"] == "HEADING":
            rows.append({"key": k, "label": l["label"], "kind": l["kind"]})
            continue
        if l["kind"] == "LINE":
            g = agg.get(k, {**zero, "lines": []})
        elif re.search(r"TOTAL_(REVENUE|RECEIPTS)", k):
            g = income
        elif "RECURRENT" in k:
            g = recurrent
        elif re.search(r"PROFIT|SURPLUS", k):
            g = {f: income[f] - recurrent[f] - (capital[f] if "SURPLUS" in k else 0) for f in F4}
        elif re.search(r"TOTAL_(EXPENDITURE|PAYMENTS)", k):
            g = {f: recurrent[f] + capital[f] for f in F4}
        else:
            g = zero
        rows.append(_brow(l, {**g, "lines": g.get("lines", [])}))
    return {"rows": rows, "version": cur["name"], "original_version": (orig or cur)["name"],
            "note": "Actual = the year-to-date figure on the budget monitoring page (from the trial balance where loaded). "
                    "Provisions are left out; depreciation is shown where the template has a line for it."}


def _brow(l, g):
    adj = g["final"] - g["original"]
    diff = g["final"] - g["actual"]
    return {"key": l["key"], "label": l["label"], "kind": l["kind"], "original": round(g["original"], 2), "adjustments": round(adj, 2),
            "final": round(g["final"], 2), "ytd_budget": round(g["ytd_budget"], 2), "actual": round(g["actual"], 2),
            "difference": round(diff, 2), "utilisation": (g["actual"] / g["final"]) if g["final"] else None,
            "lines": g.get("lines", [])}


# ------------------------------------------------------------------ public
def statements(fy: int, upto: int | None = None, kind: str | None = None, fid: int | None = None, source: str | None = None):
    c = compute(fy, upto, kind, fid, source)
    socf = cash_flow(c)
    bud = budget_statement(c)
    if abs(socf["unclassified"]) > 1:
        c["checks"].append({"level": "info", "text": f"Cash flow: {socf['unclassified']:,.0f} of the change in cash comes from "
                                                     "balance-sheet lines without a cash-flow line (see the indirect reconciliation)."})
    return {k: v for k, v in c.items() if not k.startswith("_")} | {"socf": socf, "budget": bud, "soce": changes_in_equity(c)}


def linking_tb(fy: int, upto: int | None = None, kind: str | None = None, source: str | None = None):
    c = compute(fy, upto, kind, None, source)
    L = _src(source)
    by_key = {l["key"]: l for l in c["_lines"]}
    amap = {r["account_no"]: r["line_key"] for r in mapping.maps()}
    upto = c["upto"]
    amounts = L.month_amounts(fy, upto)
    bal = L.closing(fy, upto)
    opening = (L.opening(fy) if L is erp_ledger else
               {r["account_no"]: float(r["amount"]) for r in db.fetch_all("SELECT * FROM gl_opening WHERE fy=%s", (fy,))})
    out = []
    for a in L.accounts():
        if a["kind"] != "POSTING":
            continue
        no = a["account_no"]
        mv = sum(v or 0.0 for v in amounts.get(no, [])[:upto + 1])
        k = amap.get(no)
        lk = (_resolve(k, set(by_key), by_key) or _fallback(k, c["_lines"])) if k else None
        ln = by_key.get(lk) if lk else None
        st = by_key.get(ln["parent_key"]) if ln and ln["statement"] == "NOTE" else ln
        out.append({"account_no": no, "name": a["name"], "class": a["class"], "opening": opening.get(no, 0.0),
                    "movement": mv, "closing": bal.get(no, 0.0), "statement": (st or {}).get("statement"),
                    "line": (st or {}).get("label"), "note_line": ln["label"] if ln and ln["statement"] == "NOTE" else None,
                    "line_key": k, "budget_line": a["budget_line"]})
    return out


def export_xlsx(fy: int, upto: int | None = None, kind: str | None = None, source: str | None = None) -> bytes:
    import xlsxwriter
    s = statements(fy, upto, kind, None, source)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    h1 = wb.add_format({"bold": True, "font_size": 13, "font_color": "#1F3A5F"})
    h2 = wb.add_format({"italic": True, "font_color": "#555555"})
    hd = wb.add_format({"bold": True, "bg_color": "#1F3A5F", "font_color": "white", "border": 1, "text_wrap": True, "valign": "top"})
    sec = wb.add_format({"bold": True})
    num = wb.add_format({"num_format": "#,##0;(#,##0);-"})
    tot = wb.add_format({"num_format": "#,##0;(#,##0);-", "bold": True, "top": 1, "bottom": 6})
    pct = wb.add_format({"num_format": "0%"})
    ent = wb.add_format({"italic": True, "font_color": "#7A4F00"})
    title = f"Naivasha Water & Sanitation Co. Ltd - {s['period_label']}"

    def sheet(name, heading, cols, rows, widths):
        ws = wb.add_worksheet(name)
        ws.write(0, 0, title, h1)
        ws.write(1, 0, heading, h2)
        ws.write(2, 0, f"Template: {s['framework']['name']} ({s['framework']['code']})", h2)
        for i, cname in enumerate(cols):
            ws.write(4, i, cname, hd)
        for i, w in enumerate(widths):
            ws.set_column(i, i, w)
        ws.freeze_panes(5, 1)
        return ws

    for code, nm, label in (("sopl", "Profit or loss", "Statement of profit or loss and other comprehensive income"),
                            ("sofp", "Financial position", "Statement of financial position")):
        prior = s["prior_basis"] if code == "sopl" else f"Audited 30 June {fy}"
        ws = sheet(nm, label, ["", "Note", s["period_label"], prior, "Audited (if any)"], [], [52, 8, 20, 20, 18])
        r = 5
        for row in s[code]:
            f = tot if row["kind"] == "TOTAL" else num
            ws.write(r, 0, row["label"], sec if row["kind"] != "LINE" else (ent if row["entity"] else None))
            ws.write(r, 1, row["note_ref"] or "")
            if row["kind"] != "HEADING":
                ws.write_number(r, 2, row["value"] or 0, f)
                ws.write_number(r, 3, row["prior"] or 0, f)
                if row["audited"] is not None:
                    ws.write_number(r, 4, row["audited"], f)
            r += 1
    ws = sheet("Cash flows", "Statement of cash flows", ["", s["period_label"]], [], [60, 20])
    r = 5
    for row in s["socf"]["rows"]:
        ws.write(r, 0, row["label"], sec if row["kind"] != "LINE" else None)
        if row["value"] is not None:
            ws.write_number(r, 1, row["value"], tot if row["kind"] == "TOTAL" else num)
        r += 1
    r += 1
    ws.write(r, 0, "Indirect method reconciliation", sec)
    r += 1
    for row in s["socf"]["indirect"]:
        ws.write(r, 0, row["label"])
        ws.write_number(r, 1, row["value"], num)
        r += 1
    ws.write(r + 1, 0, s["socf"]["note"], h2)
    ce = s["soce"]
    ws = sheet("Changes in equity", "Statement of changes in equity", [""] + [x["label"] for x in ce["columns"]] + ["Total"], [],
               [44] + [20] * (len(ce["columns"]) + 1))
    for i, row in enumerate(ce["rows"]):
        f = tot if i == len(ce["rows"]) - 1 else num
        ws.write(5 + i, 0, row["label"], sec if i in (0, len(ce["rows"]) - 1) else None)
        for j, v in enumerate(row["values"] + [row["total"]]):
            ws.write_number(5 + i, 1 + j, v, f)
    bs = s["budget"]
    ws = sheet("Budget vs actual", f"Statement of comparison of budget and actual amounts - {bs.get('version', '')}",
               ["", "Original budget", "Adjustments", "Final budget", "Budget to date", "Actual to date", "Performance difference",
                "% utilisation"], [], [44, 16, 16, 16, 16, 16, 18, 12])
    r = 5
    for row in bs["rows"]:
        ws.write(r, 0, row["label"], sec if row["kind"] != "LINE" else None)
        if "final" in row:
            f = tot if row["kind"] == "TOTAL" else num
            for i, kk in enumerate(("original", "adjustments", "final", "ytd_budget", "actual", "difference")):
                ws.write_number(r, i + 1, row[kk], f)
            if row["utilisation"] is not None:
                ws.write_number(r, 7, row["utilisation"], pct)
        r += 1
    ws = sheet("Notes", "Notes to the financial statements (line items)", ["Note", "Line", s["period_label"]], [], [8, 60, 20])
    r = 5
    for n in s["notes"]:
        if not any(abs(x["value"]) > 0.005 for x in n["rows"]):
            continue
        ws.write(r, 0, n["note_ref"] or "", sec)
        ws.write(r, 1, n["label"], sec)
        r += 1
        for x in n["rows"]:
            ws.write(r, 1, x["label"], ent if x.get("entity") else None)
            ws.write_number(r, 2, x["value"], num)
            r += 1
        ws.write(r, 1, "Total", sec)
        ws.write_number(r, 2, n["total"], tot)
        r += 2
    ws = sheet("Linking TB", "Trial balance linked to the statement lines",
               ["Account", "Name", "Class", "Opening", "Movement", "Closing", "Statement", "Line", "Note line", "Budget line"],
               [], [10, 36, 10, 16, 16, 16, 10, 34, 34, 12])
    for i, row in enumerate(linking_tb(fy, upto, kind, source)):
        vals = [row["account_no"], row["name"], row["class"], row["opening"], row["movement"], row["closing"],
                row["statement"] or "NOT MAPPED", row["line"] or "", row["note_line"] or "", row["budget_line"] or ""]
        for j, v in enumerate(vals):
            if isinstance(v, float):
                ws.write_number(5 + i, j, v, num)
            else:
                ws.write(5 + i, j, v)
    ws = sheet("Checks", "Checks", ["Level", "Check"], [], [10, 120])
    for i, ch in enumerate(s["checks"]):
        ws.write(5 + i, 0, ch["level"])
        ws.write(5 + i, 1, ch["text"])
    wb.close()
    return buf.getvalue()
