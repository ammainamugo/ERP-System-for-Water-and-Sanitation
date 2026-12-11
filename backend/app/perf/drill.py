"""Drill-down for the financial statements.

Every figure on the statements is a node: a total (Revenue), a group (Operating revenue > Water sales),
a budget line (R-WATER) or a movement (Collections, Loan repayments). Totals and groups carry their
children, so a row can be expanded and a figure opened to see what it is made of. A budget line or a
movement is a leaf: `drill()` returns the original data behind it for one month - the budget line and
its logged changes (and the departmental items it was consolidated from), or the actual records:
invoices from the sales summary, receipts, account adjustments, figures entered by hand.
"""
from io import BytesIO

import pandas as pd
from fastapi import HTTPException

from .. import db
from . import auto, budget, periods

RECORD_LIMIT = 300


# ------------------------------------------------------------------ tree building
def node(nid, label, values, children=None, leaf=None, sign=1, note=None):
    n = {"id": nid, "label": label, "values": [float(v) if v is not None else None for v in values]}
    if children:
        n["children"] = children
    if leaf:
        n["leaf"] = leaf
    if sign != 1:
        n["sign"] = sign
    if note:
        n["note"] = note
    return n


def _scaled(values, sign):
    return [None if v is None else sign * v for v in values]


def _cum(values):
    out, t = [], 0.0
    for v in values:
        t += v or 0.0
        out.append(t)
    return out


def line_nodes(ls: dict, vals: dict, n: int, pred, prefix: str, sign=1, cumulative=False):
    """Lines grouped as 'section > group', in budget order."""
    groups: dict = {}
    for ln in sorted(ls.values(), key=lambda x: x["sort"]):
        if not pred(ln):
            continue
        series = [(vals[ln["code"]][i] or 0.0) for i in range(n)]
        if cumulative:
            series = _cum(series)
        series = _scaled(series, sign)
        g = f"{ln['section']} › {ln['grp']}"
        groups.setdefault(g, []).append(node(f"{prefix}:{ln['code']}", f"{ln['code']} · {ln['name']}", series,
                                             leaf={"type": "line", "code": ln["code"], "cumulative": cumulative,
                                                   "sign": sign}))
    out = []
    for g, kids in groups.items():
        tot = [sum((k["values"][i] or 0.0) for k in kids) for i in range(n)]
        out.append(node(f"{prefix}:g:{g}", g, tot, kids))
    return out


def _sum_nodes(nodes, n):
    return [sum((c["values"][i] or 0.0) for c in nodes) for i in range(n)]


def build_trees(kind, ls, vals, n, parts, model, open_rows, bs_classes):
    """parts: the monthly series the statements are computed from (income, expense, capex, billing, ...)."""
    P = parts
    inc_nodes = line_nodes(ls, vals, n, lambda ln: ln["line_type"] == "INCOME", f"{kind}:inc")
    exp_nodes = line_nodes(ls, vals, n, lambda ln: ln["line_type"] == "EXPENSE", f"{kind}:exp")
    rev = node(f"{kind}:rev", "Revenue", P["income"], inc_nodes)
    exp = node(f"{kind}:exp", "Expenditure", P["expense"], exp_nodes)
    capex = node(f"{kind}:capex", "Capital expenditure", P["capex"],
                 line_nodes(ls, vals, n, lambda ln: ln["line_type"] == "CAPEX", f"{kind}:cap"))
    net = node(f"{kind}:net", "Net result", P["net"],
               [rev, node(f"{kind}:expn", "Less: expenditure", _scaled(P["expense"], -1),
                          line_nodes(ls, vals, n, lambda ln: ln["line_type"] == "EXPENSE", f"{kind}:expn", -1))])

    # collections: the plan splits into the share of last month's bill and the arrears collected;
    # actuals are the receipts in the collections file
    if kind == "budget":
        coll = lambda sign, pid, cum=False: node(  # noqa: E731
            pid, "Collections from customers", _scaled(_cum(P["collections"]) if cum else P["collections"], sign), [
                node(f"{pid}:cur", f"{round(model['current_rate'] * 100)}% of the previous month's bill",
                     _scaled(_cum(model["collections_current_part"][:n]) if cum else model["collections_current_part"][:n], sign)),
                node(f"{pid}:arr", "Arrears collected",
                     _scaled(_cum(model["collections_arrears_part"][:n]) if cum else model["collections_arrears_part"][:n], sign)),
            ])
    else:
        coll = lambda sign, pid, cum=False: node(  # noqa: E731
            pid, "Collections from customers", _scaled(_cum(P["collections"]) if cum else P["collections"], sign),
            leaf={"type": "collections", "cumulative": cum, "sign": sign})
    loan = lambda sign, pid, cum=False: node(  # noqa: E731
        pid, "Loan repayments (principal)", _scaled(_cum(P["principal"]) if cum else P["principal"], sign),
        leaf={"type": "loan", "cumulative": cum, "sign": sign})

    def lines(pred, pid, sign=1, cum=False):
        return line_nodes(ls, vals, n, pred, pid, sign, cum)

    def flow(pid, label, series, sign, kids):
        return node(pid, label, _scaled(_cum(series), sign), kids)

    cash_inc = lambda ln: ln["line_type"] == "INCOME" and not ln["is_billing"] and ln["is_cash"]  # noqa: E731
    noncash_inc = lambda ln: ln["line_type"] == "INCOME" and not ln["is_billing"] and not ln["is_cash"]  # noqa: E731
    billing = lambda ln: ln["line_type"] == "INCOME" and ln["is_billing"]  # noqa: E731
    cash_exp = lambda ln: ln["line_type"] == "EXPENSE" and ln["is_cash"]  # noqa: E731
    other_noncash = lambda ln: (ln["line_type"] == "EXPENSE" and not ln["is_cash"]  # noqa: E731
                                and ln["code"] not in ("E-DEPREC", "E-PROV-BD"))
    is_capex = lambda ln: ln["line_type"] == "CAPEX"  # noqa: E731

    # ---- balance sheet: every class = opening balance + movements to date
    bs = []
    for c, lab, side in bs_classes:
        items = [r for r in open_rows if r["grp"] == c]
        op_total = sum(float(r["amount"]) for r in items)
        kids = [node(f"{kind}:bs:{c}:open", "Opening balance (30 June)", [op_total] * n,
                     [node(f"{kind}:bs:{c}:open:{j}", r["name"], [float(r["amount"])] * n, leaf={"type": "opening"})
                      for j, r in enumerate(items)] or None)]
        pid = f"{kind}:bs:{c}"
        if c == "NCA":
            kids += [flow(f"{pid}:capex", "Capital expenditure to date", P["capex"], 1, lines(is_capex, f"{pid}:capex", 1, True)),
                     flow(f"{pid}:dep", "Depreciation to date", P["dep"], -1, lines(lambda ln: ln["code"] == "E-DEPREC", f"{pid}:dep", -1, True))]
        elif c == "RECEIVABLES":
            kids += [flow(f"{pid}:bill", "Billing to date", P["billing"], 1, lines(billing, f"{pid}:bill", 1, True)),
                     flow(f"{pid}:nci", "Other income not yet received", P["noncash_inc"], 1, lines(noncash_inc, f"{pid}:nci", 1, True)),
                     coll(-1, f"{pid}:coll", True)]
        elif c == "CASH":
            kids += [coll(1, f"{pid}:coll", True),
                     flow(f"{pid}:oth", "Other receipts to date", P["cash_inc"], 1, lines(cash_inc, f"{pid}:oth", 1, True)),
                     flow(f"{pid}:pay", "Operating payments to date", P["cash_exp"], -1, lines(cash_exp, f"{pid}:pay", -1, True)),
                     flow(f"{pid}:cap", "Capital expenditure to date", P["capex"], -1, lines(is_capex, f"{pid}:cap", -1, True)),
                     loan(-1, f"{pid}:loan", True)]
        elif c == "PROV_BD":
            kids += [flow(f"{pid}:pbd", "Provision charged to date", P["prov_bd"], 1, lines(lambda ln: ln["code"] == "E-PROV-BD", f"{pid}:pbd", 1, True))]
        elif c == "PROV_OTHER":
            kids += [flow(f"{pid}:po", "Accrued (non-cash) expenses to date", P["prov_other"], 1, lines(other_noncash, f"{pid}:po", 1, True))]
        elif c == "BORROWING":
            kids += [loan(-1, f"{pid}:loan", True)]
        elif c == "RETAINED":
            kids += [flow(f"{pid}:net", "Net result to date", P["net"], 1, [
                flow(f"{pid}:rev", "Revenue to date", P["income"], 1, lines(lambda ln: ln["line_type"] == "INCOME", f"{pid}:rev", 1, True)),
                flow(f"{pid}:exp", "Less: expenditure to date", P["expense"], -1, lines(lambda ln: ln["line_type"] == "EXPENSE", f"{pid}:exp", -1, True))])]
        vals_c = [sum((k["values"][i] or 0.0) for k in kids) for i in range(n)]
        bs.append(node(pid, lab, vals_c, kids, note=side))

    # ---- cash flow (each month's movement)
    cf_coll = coll(1, f"{kind}:cf:coll")
    cf_oth = node(f"{kind}:cf:oth", "Other receipts", P["cash_inc"], lines(cash_inc, f"{kind}:cf:oth"))
    cf_pay = node(f"{kind}:cf:pay", "Operating payments", _scaled(P["cash_exp"], -1), lines(cash_exp, f"{kind}:cf:pay", -1))
    cf_op = node(f"{kind}:cf:op", "Net cash from operations", _sum_nodes([cf_coll, cf_oth, cf_pay], n), [cf_coll, cf_oth, cf_pay])
    cf_inv = node(f"{kind}:cf:inv", "Capital expenditure", _scaled(P["capex"], -1), lines(is_capex, f"{kind}:cf:inv", -1))
    cf_fin = loan(-1, f"{kind}:cf:fin")
    cf_net = node(f"{kind}:cf:net", "Net cash flow", _sum_nodes([cf_op, cf_inv, cf_fin], n), [cf_op, cf_inv, cf_fin])
    open_cash = [cf["opening_cash"] for cf in P["cf"]]
    cf_open = node(f"{kind}:cf:open", "Opening cash", open_cash)
    cf_close = node(f"{kind}:cf:close", "Closing cash", [cf["closing_cash"] for cf in P["cf"]], [cf_open, cf_net])
    cf = [cf_open, cf_op, cf_inv, cf_fin, cf_net, cf_close]
    bill = node(f"{kind}:billing", "Billing", P["billing"], lines(billing, f"{kind}:billing"))
    return {"is": [rev, exp, net, capex], "bs": bs, "cf": cf, "billing": bill,
            "collections": coll(1, f"{kind}:collections")}


# ------------------------------------------------------------------ leaf drill
def _line(vid, code):
    ln = db.fetch_one("SELECT * FROM budget_lines WHERE version_id=%s AND code=%s", (vid, code))
    if not ln:
        raise HTTPException(404, f"Line {code} is not in this budget")
    ln["months"] = [float(x) for x in ln["months"]]
    return ln


def _sales_records(fy, key, month):
    kind, item, flt = auto._parse(key)
    pick = auto._sales_items(item)
    df = db.query_df("SELECT invoice_code, invo_date, acc_no, account_name, bill_type, category, zone, route, amount "
                     "FROM sales WHERE period=%s", (month,))
    if not len(df):
        return df
    df["item"] = [auto.classify(b, c) for b, c in zip(df["bill_type"], df["category"])]
    df = df[df["item"].map(pick)].copy()
    df["zone"] = df["zone"].fillna("").map(auto.zone_name)
    if "zone" in flt:
        df = df[df["zone"] == flt["zone"]]
    if "region" in flt:
        zones = {r["zone"]: r["scheme"] for r in db.fetch_all("SELECT zone, scheme FROM zone_map")}
        df = df[df["zone"].map(lambda z: zones.get(z, "")) == flt["region"]]
    df["amount"] = df["amount"].astype(float)
    return df.drop(columns=["item"])


def _adj_records(key, month):
    _, item, _ = auto._parse(key)
    df = db.query_df("SELECT adj_date, acc_no, name, adj_type, amount, particulars, requested_by, approver_1, zone "
                     "FROM adjustments WHERE period=%s ORDER BY adj_date", (month,))
    if len(df):
        df["amount"] = df["amount"].astype(float)
        if item != "net_all":
            df = df[~df["particulars"].fillna("").str.contains("transfer", case=False)]
    return df


def _coll_records(month):
    df = db.query_df("SELECT rcpt_date, rcpt_code, reference, acc_no, account_name, bill_type, amount "
                     "FROM collections WHERE rcpt_date >= %s AND rcpt_date < (%s::date + interval '1 month')",
                     (month, month))
    if len(df):
        df["amount"] = df["amount"].astype(float)
        df = df[~df["bill_type"].map(lambda b: auto.classify(b, "") in auto.NOT_BILLED)]
    return df


def _summarise(df, by, total_col="amount"):
    if not len(df):
        return []
    g = df.groupby(by, dropna=False)[total_col].agg(["sum", "count"]).reset_index().sort_values("sum", ascending=False)
    return [{**{b: (r[b] if pd.notna(r[b]) else "") for b in by}, "amount": float(r["sum"]), "records": int(r["count"])}
            for _, r in g.head(40).iterrows()]


def _records(df, sort="amount"):
    if not len(df):
        return []
    d = df.reindex(df[sort].abs().sort_values(ascending=False).index).head(RECORD_LIMIT) if sort in df else df.head(RECORD_LIMIT)
    d = d.astype(object).where(d.notna(), None)
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in d.to_dict("records")]


def records_df(fy, vid, kind, leaf_type, code, month):
    """All the original records behind a leaf for one month (for the screen and the Excel download)."""
    if leaf_type == "collections":
        return _coll_records(month), "Receipts in the collections file (deposits and materials excluded)"
    if leaf_type == "line" and kind == "actual":
        ln = _line(vid, code)
        src = ln["auto_source"] or ""
        if src.startswith("sales:"):
            return _sales_records(fy, src, month), "Invoices in the sales summary for the billing month"
        if src.startswith("adj:"):
            return _adj_records(src, month), "Account adjustments of the month (payment transfers excluded)"
    return pd.DataFrame(), ""


def drill(fy: int, vid: int, kind: str, leaf_type: str, code: str | None, month_i: int):
    ms = periods.months(fy)
    month = ms[month_i]
    out = {"kind": kind, "type": leaf_type, "code": code, "month": month, "fy_label": periods.fy_label(fy)}
    if leaf_type == "loan":
        r = db.fetch_one("SELECT * FROM loan_schedule WHERE month=%s", (month,))
        out["entries"] = [{"label": "Principal", "amount": float(r["principal"]) if r else 0.0},
                          {"label": "Interest (in the income statement, line E-INTEREST)", "amount": float(r["interest"]) if r else 0.0}]
        out["source"] = "Loan repayment schedule (System › loan schedule, from the WIP budget's Loan Schedule sheet)"
        return out
    if leaf_type == "collections" and kind == "actual":
        df, src = records_df(fy, vid, kind, leaf_type, code, month)
        out.update(source=src, total=float(df["amount"].sum()) if len(df) else 0.0, count=int(len(df)),
                   summary=_summarise(df, ["bill_type"]), records=_records(df))
        return out
    if leaf_type != "line":
        raise HTTPException(400, "Nothing more to show for this figure.")
    ln = _line(vid, code)
    v = budget.version(vid)
    out["line"] = {k: ln[k] for k in ("code", "name", "section", "grp", "line_type", "dept", "phasing", "auto_source", "source")}
    if kind == "budget":
        out["version"] = {"id": v["id"], "name": v["name"], "status": v["status"]}
        out["value"] = ln["months"][month_i]
        out["year"] = sum(ln["months"])
        out["months"] = ln["months"]
        out["changes"] = budget.to_json(db.fetch_all(
            "SELECT month, old_value, new_value, reason, changed_by, changed_at FROM budget_line_changes "
            "WHERE version_id=%s AND code=%s ORDER BY changed_at DESC", (vid, code)))
        cyc = db.fetch_one("SELECT id, name FROM prep_cycles WHERE version_id=%s", (vid,))
        if cyc:
            rows = db.fetch_all(
                """SELECT s.dept, s.status, i.description, i.site, i.qty, i.unit, i.unit_cost, i.times, i.amount,
                          i.finance_amount, i.months[%s] m FROM prep_items i JOIN prep_submissions s ON s.id = i.submission_id
                   WHERE s.cycle_id=%s AND i.line_code=%s ORDER BY i.amount DESC""", (month_i + 1, cyc["id"], code))
            for r in rows:
                sc = (float(r["finance_amount"]) / float(r["amount"])) if r["finance_amount"] is not None and r["amount"] else 1.0
                r["month_amount"] = float(r["m"] or 0) * sc
            out["items"] = budget.to_json(rows)
            out["cycle"] = cyc["name"]
        out["source"] = ln["source"] or v.get("notes") or ""
        return out
    # actual
    manual = db.fetch_all("SELECT day, granularity, amount, source, note, entered_by, entered_at FROM line_actuals "
                          "WHERE code=%s AND day >= %s AND day < (%s::date + interval '1 month') ORDER BY granularity DESC, day",
                          (code, month, month))
    acts = budget.line_actuals(fy, {code: ln})[code]
    out["value"] = acts[month_i]
    out["entries"] = budget.to_json(manual)
    m_entry = [r for r in manual if r["granularity"] == "M"]
    if m_entry:
        out["basis"] = "Monthly figure typed in or imported (it takes precedence over days and the billing data)."
    elif manual:
        out["basis"] = "Sum of the daily figures typed in or imported."
    elif ln["auto_source"]:
        df, src = records_df(fy, vid, kind, "line", code, month)
        out["basis"] = f"From the billing data ({ln['auto_source']}): {src.lower()}."
        if len(df):
            by = ["bill_type", "category", "zone"] if "bill_type" in df else ["adj_type", "zone"]
            out.update(total=float(df["amount"].sum()), count=int(len(df)), summary=_summarise(df, by), records=_records(df))
        else:
            out.update(total=0.0, count=0, summary=[], records=[])
    else:
        out["basis"] = "No actual has been entered for this month."
    return out


def export(fy, vid, kind, leaf_type, code, month_i) -> bytes:
    month = periods.months(fy)[month_i]
    df, src = records_df(fy, vid, kind, leaf_type, code, month)
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        (df if len(df) else pd.DataFrame({"note": ["No records"]})).to_excel(xw, sheet_name="Records", index=False, startrow=2)
        ws = xw.sheets["Records"]
        ws.write(0, 0, f"{code or leaf_type} · {month:%B %Y} · {src}")
        if len(df):
            ws.write(1, 0, f"{len(df):,} records, total {df['amount'].sum():,.2f}")
        ws.set_column(0, len(df.columns), 16)
    return buf.getvalue()
