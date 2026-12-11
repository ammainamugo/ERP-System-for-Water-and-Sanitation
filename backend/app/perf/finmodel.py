"""Collection, receivables and adjustment targets, and the financial statements
(income statement, balance sheet, cash flow) for budget and actual."""
from .. import db
from . import auto, budget, periods, settings

BS_CLASSES = [  # code, label, side
    ("NCA", "Non-current assets (net book value)", "A"),
    ("RECEIVABLES", "Trade receivables", "A"),
    ("OCA", "Other current assets", "A"),
    ("CASH", "Cash and bank", "A"),
    ("EQUITY", "Capital and reserves", "E"),
    ("RETAINED", "Retained earnings", "E"),
    ("BORROWING", "Long-term borrowing", "L"),
    ("CL", "Current liabilities", "L"),
    ("PROV_BD", "Provision for bad debts", "L"),
    ("PROV_OTHER", "Other provisions (VAT)", "L"),
    ("PAYROLL", "Payroll liabilities", "L"),
]


def _sum(ls: dict, pred, i):
    return sum(ln["months"][i] for ln in ls.values() if pred(ln))


def opening_receivables(fy: int):
    s = settings.get(fy)["collection"]
    r, b = s.get("opening_receivables"), s.get("opening_billing")
    if r is None:
        row = db.fetch_one("SELECT sum(closing_bal) v FROM billing_listing WHERE stage='POSTED' AND period=%s",
                           (periods.months(fy - 1)[-1],))
        r = float(row["v"]) if row and row["v"] else 0.0
    if b is None:
        prev = auto.monthly(fy - 1, "sales:billed")[-1]
        b = prev or 0.0
    return float(r), float(b)


def collection_model(fy: int, vid: int | None = None):
    """Collections, arrears and receivables targets.

    collections(t) = current_rate x billing(t-1) + arrears collected(t)
    arrears(t)     = arrears(t-1) + (1 - current_rate) x billing(t-1) - arrears collected(t)
    receivables(t) = arrears(t) + billing(t)             (the month's bill is collected next month)
    arrears collected = arrears_rate x opening arrears / 12 (annual basis) or arrears_rate x arrears(t-1) (monthly)
    """
    s = settings.get(fy)
    cs = s["collection"]
    cr, ar, basis = float(cs["current_rate"]), float(cs["arrears_rate"]), cs.get("arrears_basis", "annual")
    v = budget.version(vid) if vid else budget.current(fy)
    ls = budget.line_months(v["id"]) if v else {}
    bbud = [_sum(ls, lambda ln: ln["is_billing"], i) for i in range(12)]
    bact = auto.monthly(fy, "sales:billed")
    r0, b0 = opening_receivables(fy)
    a0 = r0 - b0
    per_month = ar * a0 / 12.0

    # budget path (plan)
    prev_b, arr = b0, a0
    coll_b, arr_b, rec_b, cur_b, arrc_b = [], [], [], [], []
    for i in range(12):
        arrc = per_month if basis == "annual" else ar * arr
        cur = cr * prev_b
        arr = arr + (1 - cr) * prev_b - arrc
        coll_b.append(cur + arrc); cur_b.append(cur); arrc_b.append(arrc)
        arr_b.append(arr); rec_b.append(arr + bbud[i])
        prev_b = bbud[i]

    # operational collection target: on the actual billing of the previous month once known
    coll_t, cur_t = [], []
    for i in range(12):
        if cs.get("billing_basis", "actual") == "actual":
            pb = b0 if i == 0 else (bact[i - 1] if bact[i - 1] is not None else bbud[i - 1])
        else:
            pb = b0 if i == 0 else bbud[i - 1]
        cur_t.append(cr * pb)
        coll_t.append(cr * pb + arrc_b[i])
    adj_pct = float(s["adjustments"]["target_pct"])
    return {
        "opening_receivables": r0, "opening_billing": b0, "opening_arrears": a0,
        "current_rate": cr, "arrears_rate": ar, "arrears_basis": basis,
        "billing_budget": bbud, "billing_actual": bact,
        "collections_target": coll_t, "collections_current_part": cur_t, "collections_arrears_part": arrc_b,
        "collections_budget": coll_b, "arrears_budget": arr_b, "receivables_target": rec_b,
        "adjustments_target": [adj_pct * b for b in bbud], "adjustments_pct": adj_pct,
    }


# ------------------------------------------------------------------ statements
def _opening_bs(fy: int):
    rows = db.fetch_all("SELECT * FROM bs_opening WHERE fy=%s ORDER BY sort", (fy,))
    if not rows:
        rows = db.fetch_all("SELECT * FROM bs_opening WHERE fy=(SELECT max(fy) FROM bs_opening WHERE fy < %s) ORDER BY sort", (fy,))
    return rows


def statements(fy: int, vid: int | None = None):
    v = budget.version(vid) if vid else budget.current(fy)
    if not v:
        return None
    ls = budget.line_months(v["id"])
    acts = budget.line_actuals(fy, ls)
    rep = settings.reporting_month(fy)
    upto = periods.month_index(rep) if periods.fy_of(rep) == fy else (11 if rep > periods.fy_end(fy) else -1)
    model = collection_model(fy, v["id"])
    loan = {r["month"]: r for r in db.fetch_all("SELECT * FROM loan_schedule")}
    ms = periods.months(fy)
    coll_act = auto.monthly(fy, "coll:total")

    def series(kind):
        vals = {}
        for code, ln in ls.items():
            if kind == "budget":
                vals[code] = ln["months"]
            else:
                vals[code] = [(acts[code][i] or 0.0) if i <= upto else None for i in range(12)]
        return vals

    out = {"version": budget.to_json(v), "reporting_month": rep, "months": ms, "upto": upto}
    for kind in ("budget", "actual"):
        vals = series(kind)
        n = 12 if kind == "budget" else upto + 1

        def tot(pred, i):
            return sum((vals[c][i] or 0.0) for c, ln in ls.items() if pred(ln))
        inc = [tot(lambda ln: ln["line_type"] == "INCOME", i) for i in range(n)]
        exp = [tot(lambda ln: ln["line_type"] == "EXPENSE", i) for i in range(n)]
        capex = [tot(lambda ln: ln["line_type"] == "CAPEX", i) for i in range(n)]
        billing = [tot(lambda ln: ln["line_type"] == "INCOME" and ln["is_billing"], i) for i in range(n)]
        noncash_inc = [tot(lambda ln: ln["line_type"] == "INCOME" and not ln["is_billing"] and not ln["is_cash"], i) for i in range(n)]
        cash_inc = [tot(lambda ln: ln["line_type"] == "INCOME" and not ln["is_billing"] and ln["is_cash"], i) for i in range(n)]
        cash_exp = [tot(lambda ln: ln["line_type"] == "EXPENSE" and ln["is_cash"], i) for i in range(n)]
        dep = [(vals.get("E-DEPREC") or [0] * 12)[i] or 0.0 for i in range(n)]
        prov_bd = [(vals.get("E-PROV-BD") or [0] * 12)[i] or 0.0 for i in range(n)]
        noncash_exp = [exp[i] - cash_exp[i] for i in range(n)]
        prov_other = [noncash_exp[i] - dep[i] - prov_bd[i] for i in range(n)]
        if kind == "budget":
            coll = model["collections_budget"][:n]
        else:
            coll = [(coll_act[i] or 0.0) for i in range(n)]
        principal = [float(loan.get(ms[i], {}).get("principal", 0) or 0) for i in range(n)]

        # balance sheet roll-forward
        open_rows = _opening_bs(fy)
        bal = {c: 0.0 for c, _, _ in BS_CLASSES}
        for r in open_rows:
            bal[r["grp"]] = bal.get(r["grp"], 0.0) + float(r["amount"])
        opening = dict(bal)
        bs = []
        for i in range(n):
            bal["NCA"] += capex[i] - dep[i]
            bal["RECEIVABLES"] += billing[i] + noncash_inc[i] - coll[i]
            bal["CASH"] += coll[i] + cash_inc[i] - cash_exp[i] - capex[i] - principal[i]
            bal["PROV_BD"] += prov_bd[i]
            bal["PROV_OTHER"] += prov_other[i]
            bal["BORROWING"] -= principal[i]
            bal["RETAINED"] += inc[i] - exp[i]
            bs.append(dict(bal))
        cf = [{"collections": coll[i], "other_receipts": cash_inc[i], "payments": cash_exp[i],
               "operating": coll[i] + cash_inc[i] - cash_exp[i], "investing": -capex[i], "financing": -principal[i],
               "net": coll[i] + cash_inc[i] - cash_exp[i] - capex[i] - principal[i]} for i in range(n)]
        cash_open = opening["CASH"]
        for i in range(n):
            cf[i]["opening_cash"] = cash_open
            cash_open += cf[i]["net"]
            cf[i]["closing_cash"] = cash_open
        out[kind] = {"income": inc, "expense": exp, "net": [inc[i] - exp[i] for i in range(n)], "capex": capex,
                     "billing": billing, "collections": coll, "bs": bs, "cf": cf, "opening": opening,
                     "lines": vals}
        from . import drill
        parts = {"income": inc, "expense": exp, "net": out[kind]["net"], "capex": capex, "billing": billing,
                 "noncash_inc": noncash_inc, "cash_inc": cash_inc, "cash_exp": cash_exp, "dep": dep, "prov_bd": prov_bd,
                 "prov_other": prov_other, "collections": coll, "principal": principal, "cf": cf}
        out[kind]["trees"] = drill.build_trees(kind, ls, vals, n, parts, model, open_rows, BS_CLASSES)
    out["bs_classes"] = BS_CLASSES
    out["opening_rows"] = budget.to_json(_opening_bs(fy))
    out["lines"] = [{k: ln[k] for k in ("code", "name", "section", "grp", "line_type", "dept", "sort", "is_cash", "is_billing")}
                    for ln in sorted(ls.values(), key=lambda x: x["sort"])]
    return out
