"""Billed but not paying.

Accounts that are still being billed but have made no payment for at least N months
(default 3), as at the end of a chosen month.

  months without payment  months from the account's last payment to the as-at month
                          (paid in March, as at June = 3). Accounts with no payment on
                          record count from their first listing month, plus one.
  billed                  the account had a bill above zero in the posted listing in at
                          least one of the last N months, so it is still being charged
  payment                 a receipt in the collections file, or a credit adjustment
                          whose particulars mention a payment (a transferred payment)

Dimensions (scheme, zone, route, category, status, service) are the account's values in
the as-at listing, so the report groups the same way as debt ageing.

Debt ageing (v4.11): what these accounts owe at the as-at month is aged in the same bands as
the Debt ageing report (current, 31-60 days ... over 5 years), payments clearing the oldest
debt first. Bill type (v4.11): grouping by bill type splits each account's unpaid debt by what
it was billed for (water, sewer, meter rent, levy, reconnection ...); an account owing several
types is listed under each, so the account counts of the rows add up to more than the total,
and the billed / balance columns, which are per account, are not split.
"""
from datetime import date
from io import BytesIO

import pandas as pd

from .. import db
from .aging import BUCKETS, CREDIT_TYPE, DIMENSIONS, KEYS, xlsx_col
from .dashboard import ACCOUNT, _where

BANDS = [("3-5 months", 3, 5), ("6-11 months", 6, 11), ("1-2 years", 12, 23), ("2 years +", 24, 10_000)]

DETAIL = ["acc_no", "customer_name", "scheme", "zone", "route", "category", "acc_status", "service", "mobile",
          "months_unpaid", "last_payment_date", "last_payment", "months_billed", "billed_window",
          "billed_since_payment", "last_bill", "balance", "debt"] + KEYS
LABELS = {"acc_no": "Account", "customer_name": "Customer name", "scheme": "Scheme", "zone": "Zone",
          "route": "Route", "category": "Category", "acc_status": "Status", "service": "Service",
          "mobile": "Mobile", "months_unpaid": "Months without payment", "last_payment_date": "Last payment date",
          "last_payment": "Last payment (KES)", "months_billed": "Months billed in window",
          "billed_window": "Billed in window (KES)", "billed_since_payment": "Billed since last payment (KES)",
          "last_bill": "Bill this month (KES)", "balance": "Closing balance (KES)", "accounts": "Accounts",
          "debt": "Debt owed (KES)", "bill_type": "Bill type", **{k: f"{BUCKETS[i][0]} (KES)" for i, k in enumerate(KEYS)}}

_cache: dict = {}


REPORT_WORK_MEM = "64MB"           # v4.11.1: the ageing window / grouping sorts in memory


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def accounts(asof: date, months: int, filters: dict, min_balance: float = 0.0) -> pd.DataFrame:
    from .aging import _data_version
    key = (asof, months, tuple(sorted((k, tuple(sorted(v))) for k, v in filters.items() if v)), min_balance,
           _data_version())
    if key not in _cache:
        if len(_cache) >= 8:
            _cache.pop(next(iter(_cache)))
        _cache[key] = _accounts(asof, months, filters, min_balance)
    return _cache[key].copy()


def _accounts(asof: date, months: int, filters: dict, min_balance: float) -> pd.DataFrame:
    months = max(1, int(months))
    p = {"p": asof, "w0": _add_months(asof, -(months - 1)), "n": months, "minb": float(min_balance)}
    fw = _where(filters, {k: v.replace("d.", "l.") for k, v in ACCOUNT.items()}, p, "f")
    sql = f"""
    WITH cur AS (
        SELECT l.acc_no, l.customer_name, l.zone, coalesce(z.scheme, 'UNMAPPED') scheme, l.route, l.category,
               l.acc_status, l.service, l.mobile, coalesce(l.closing_bal, 0)::float8 balance,
               coalesce(l.total_bill, 0)::float8 last_bill
        FROM billing_listing l LEFT JOIN zone_map z ON z.zone = l.zone
        WHERE l.stage='POSTED' AND l.period=%(p)s{fw}
    ),
    hist AS (   -- posted bills up to the as-at month
        SELECT l.acc_no, l.period, coalesce(l.total_bill, 0)::float8 bill
        FROM billing_listing l JOIN cur USING (acc_no)
        WHERE l.stage='POSTED' AND l.period <= %(p)s
    ),
    win AS (
        SELECT acc_no, count(*) FILTER (WHERE bill > 0) months_billed, sum(bill) billed_window
        FROM hist WHERE period >= %(w0)s GROUP BY 1
    ),
    pay AS (    -- receipts plus transferred payments (credit adjustments naming a payment)
        SELECT c.acc_no, c.period, coalesce(c.rcpt_date, c.period) d, c.amount::float8 amt
        FROM collections c JOIN cur USING (acc_no)
        WHERE c.period <= %(p)s
        UNION ALL
        SELECT a.acc_no, a.period, coalesce(a.adj_date, a.period), -a.amount::float8
        FROM adjustments a JOIN cur USING (acc_no)
        WHERE a.period <= %(p)s AND a.amount < 0 AND a.particulars ILIKE '%%payment%%'
    ),
    paym AS (   -- months with a net payment above zero
        SELECT acc_no, period, sum(amt) amt, max(d) d FROM pay GROUP BY 1, 2 HAVING sum(amt) > 0
    ),
    lastp AS (
        SELECT DISTINCT ON (acc_no) acc_no, period last_pay_period, d last_payment_date, amt last_payment
        FROM paym ORDER BY acc_no, period DESC
    ),
    first AS (SELECT acc_no, min(period) first_period FROM hist GROUP BY 1),
    since AS (
        SELECT h.acc_no, sum(h.bill) billed_since_payment
        FROM hist h LEFT JOIN lastp USING (acc_no)
        WHERE h.period > coalesce(lastp.last_pay_period, '1900-01-01') GROUP BY 1
    )
    SELECT cur.*, coalesce(win.months_billed, 0) months_billed, coalesce(win.billed_window, 0) billed_window,
           lastp.last_payment_date, lastp.last_payment, lastp.last_pay_period, first.first_period,
           coalesce(since.billed_since_payment, 0) billed_since_payment
    FROM cur
    JOIN win USING (acc_no)
    LEFT JOIN lastp USING (acc_no)
    LEFT JOIN first USING (acc_no)
    LEFT JOIN since USING (acc_no)
    WHERE win.months_billed > 0
      AND coalesce(lastp.last_pay_period, '1900-01-01') < %(w0)s
      AND cur.balance >= %(minb)s
    """
    df = db.query_df(sql, p, work_mem=REPORT_WORK_MEM)
    if df.empty:
        return df

    def gap(a: date, b: date) -> int:
        return (b.year - a.year) * 12 + b.month - a.month

    df["never_paid"] = df["last_pay_period"].isna()
    df["months_unpaid"] = [
        gap(lp, asof) if pd.notna(lp) else gap(fp, asof) + 1
        for lp, fp in zip(df["last_pay_period"], df["first_period"])]
    # a new account that has not yet been on the books for N months is not a defaulter yet
    df = df[df["months_unpaid"] >= months].copy()
    if df.empty:
        return df
    for c in ("balance", "last_bill", "billed_window", "billed_since_payment", "last_payment"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for i, (_, lo, hi) in enumerate(BANDS):
        df[f"m{i}"] = ((df["months_unpaid"] >= lo) & (df["months_unpaid"] <= hi)).astype(int)
    if months < BANDS[0][1]:     # a 1- or 2-month window: put the short gaps in the first band
        df["m0"] = (df["months_unpaid"] <= BANDS[0][2]).astype(int)
    # what they owe, aged exactly as in the Debt ageing report
    from . import aging
    ag = aging.accounts(asof, filters)
    ag = ag[["acc_no", "debt"] + KEYS] if not ag.empty else pd.DataFrame(columns=["acc_no", "debt"] + KEYS)
    df = df.merge(ag, on="acc_no", how="left")
    df[["debt"] + KEYS] = df[["debt"] + KEYS].astype(float).fillna(0.0)
    return df.sort_values(["months_unpaid", "balance"], ascending=[False, False]).reset_index(drop=True)


NUMS = ["accounts", "never", "billed_window", "billed_since_payment", "balance"] + [f"m{i}" for i in range(len(BANDS))] + ["debt"] + KEYS
SPLIT_NA = ["billed_window", "billed_since_payment", "balance"]      # per account: not split by bill type
NOTHING = "(nothing owed)"


def by_type(asof: date, months: int, filters: dict, min_balance: float = 0.0, df=None) -> pd.DataFrame:
    """One row per account and bill type it owes (aged debt split as in Debt ageing)."""
    from . import aging
    df = accounts(asof, months, filters, min_balance) if df is None else df
    if df.empty:
        return df.assign(bill_type=None)
    t = aging.by_type(asof, filters)
    t = t[(t["bill_type"] != CREDIT_TYPE) & (t["debt"] > 0.005) & t["acc_no"].isin(df["acc_no"])][["acc_no", "bill_type", "debt"] + KEYS]
    base = df.drop(columns=["debt"] + KEYS)
    out = base.merge(t, on="acc_no", how="inner")
    none = base[~base["acc_no"].isin(t["acc_no"])].assign(bill_type=NOTHING, debt=0.0, **{k: 0.0 for k in KEYS})
    return pd.concat([out, none], ignore_index=True)


def summary(asof: date, months: int, group: list[str], filters: dict, min_balance: float = 0.0, df=None):
    group = [g for g in group if g in DIMENSIONS and g != "account"]
    df = accounts(asof, months, filters, min_balance) if df is None else df
    split = "bill_type" in group
    meta = {"asof": asof.isoformat(), "months": months, "group": group,
            "group_labels": [DIMENSIONS[g][1] for g in group], "bands": [b[0] for b in BANDS],
            "aging_bands": [b[0] for b in BUCKETS], "split": split,
            "window_start": _add_months(asof, -(months - 1)).isoformat()}
    if df.empty:
        return {**meta, "columns": [], "rows": [], "totals": None, "row_count": 0, "notes": []}
    d = df.assign(accounts=1, never=df["never_paid"].astype(int))
    tot = {k: float(d[k].sum()) for k in NUMS}
    tot["avg_months"] = float(d["months_unpaid"].mean())
    if split:
        d = by_type(asof, months, filters, min_balance, df=df)
        d = d.assign(accounts=1, never=d["never_paid"].astype(int))
    cols = [DIMENSIONS[g][0] for g in group]
    if cols:
        for c in cols:
            d[c] = d[c].fillna("(blank)")
        out = d.groupby(cols, sort=False)[NUMS].sum().reset_index()
        out["avg_months"] = d.groupby(cols, sort=False)["months_unpaid"].mean().values
        out = out.sort_values(cols)          # A to Z by the first grouping, then the next
    else:
        out = pd.DataFrame([{**d[NUMS].sum().to_dict(), "avg_months": d["months_unpaid"].mean()}])
    if split:
        for k in SPLIT_NA:
            out[k] = None
    rows = out.astype(object).where(out.notna(), None).to_dict("records")
    for r in rows:
        for k in NUMS + ["avg_months"]:
            r[k] = None if r[k] is None else float(r[k])
    notes = ["By bill type: each account's unpaid debt is split by what it was billed for; an account owing several types is "
             "counted under each, so the rows' account counts add up to more than the total. Billed and balance columns are "
             "per account and are shown in the total only."] if split else []
    return {**meta, "columns": cols, "rows": rows, "totals": tot, "row_count": len(rows), "notes": notes}


def account_rows(asof, months, filters, keys: dict, min_balance=0.0, limit=5000):
    df = accounts(asof, months, filters, min_balance)
    if "bill_type" in keys:      # accounts owing that bill type; the amounts shown are that type's debt
        df = by_type(asof, months, filters, min_balance, df=df)
    for k, v in keys.items():
        col = DIMENSIONS[k][0]
        df = df[df[col].isna()] if v == "(blank)" else df[df[col] == v]
    n = len(df)
    out = df[DETAIL + (["bill_type"] if "bill_type" in keys else [])].head(limit).copy()
    out["last_payment_date"] = out["last_payment_date"].map(lambda x: x.isoformat() if pd.notna(x) else None)
    out = out.astype(object).where(out.notna(), None)
    return {"count": n, "balance": float(df["balance"].sum()) if n else 0.0, "debt": float(df["debt"].sum()) if n else 0.0,
            "billed_window": float(df["billed_window"].sum()) if n else 0.0, "aging_bands": [b[0] for b in BUCKETS],
            "bill_type": keys.get("bill_type"), "rows": out.to_dict("records")}


def workbook(asof: date, months: int, group: list[str], filters: dict, min_balance: float = 0.0) -> bytes:
    acc = accounts(asof, months, filters, min_balance)
    s = summary(asof, months, group, filters, min_balance, df=acc)
    buf = BytesIO()
    filt = ", ".join(f"{k}: {', '.join(v)}" for k, v in filters.items() if v) or "all accounts"
    head = (f"Accounts billed but not paying for {months}+ months, as at end of {asof:%B %Y} "
            f"(billed since {_add_months(asof, -(months - 1)):%b %Y}; {filt})")
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        wb = xw.book
        money = wb.add_format({"num_format": "#,##0.00"})
        intf = wb.add_format({"num_format": "#,##0"})
        dec1 = wb.add_format({"num_format": "0.0"})
        bold = wb.add_format({"bold": True, "num_format": "#,##0.00", "top": 1})
        boldi = wb.add_format({"bold": True, "num_format": "#,##0", "top": 1})
        title = wb.add_format({"bold": True, "font_size": 13})
        hdr = wb.add_format({"bold": True, "bg_color": "#17375E", "font_color": "white", "text_wrap": True,
                             "valign": "vcenter", "border": 1, "border_color": "#C5D3E2"})

        def put(df, name, n_keys, fmt):
            df.to_excel(xw, sheet_name=name, index=False, startrow=3, header=False)
            ws = xw.sheets[name]
            ws.write(0, 0, head, title)
            ws.write(1, 0, f"{len(acc):,} accounts · closing balance KES {acc['balance'].sum():,.2f}" if len(acc) else "No accounts")
            for i, c in enumerate(df.columns):
                ws.write(2, i, c, hdr)
                ws.set_column(i, i, fmt.get(c, (14, None))[0], fmt.get(c, (14, None))[1])
            ws.set_row(2, 32)
            last = len(df) + 3
            ws.write(last, 0, "Total", bold)
            for i, c in enumerate(df.columns):
                if i >= n_keys and pd.api.types.is_numeric_dtype(df[c]) and c != "Average months without payment" \
                        and c != "Months without payment":
                    col = xlsx_col(i)
                    f = boldi if fmt.get(c, (0, None))[1] is intf else bold
                    ws.write_formula(last, i, f"=SUBTOTAL(9,{col}4:{col}{last})", f, float(df[c].sum()))
            ws.autofilter(2, 0, last - 1, len(df.columns) - 1)
            ws.freeze_panes(3, n_keys)

        if s["rows"] and s["columns"]:
            sm = pd.DataFrame(s["rows"])
            ren = {**{DIMENSIONS[g][0]: DIMENSIONS[g][1] for g in s["group"]},
                   "accounts": "Accounts", "never": "Never paid on record",
                   **{f"m{i}": f"Unpaid {b[0]}" for i, b in enumerate(BANDS)},
                   "avg_months": "Average months without payment", "billed_window": "Billed in window (KES)",
                   "billed_since_payment": "Billed since last payment (KES)", "balance": "Closing balance (KES)",
                   "debt": "Debt owed (KES)", **{k: f"{BUCKETS[i][0]} (KES)" for i, k in enumerate(KEYS)}}
            order = s["columns"] + ["accounts", "never"] + [f"m{i}" for i in range(len(BANDS))] + \
                ["avg_months", "billed_window", "billed_since_payment", "balance", "debt"] + KEYS
            sm = sm[order].rename(columns=ren)
            if s["split"]:
                sm = sm.drop(columns=[ren[k] for k in SPLIT_NA])
            fmt = {c: (14, intf) for c in sm.columns if c.startswith(("Accounts", "Never", "Unpaid"))}
            fmt.update({c: (18, money) for c in sm.columns if "KES" in c})
            fmt["Average months without payment"] = (14, dec1)
            fmt.update({DIMENSIONS[g][1]: (20, None) for g in s["group"]})
            put(sm, "Summary", len(s["columns"]), fmt)
        if not acc.empty:
            a = acc[DETAIL].rename(columns=LABELS)
            fmt = {"Account": (11, None), "Customer name": (32, None), "Mobile": (14, None),
                   "Months without payment": (12, intf), "Months billed in window": (12, intf),
                   "Last payment date": (13, wb.add_format({"num_format": "dd mmm yyyy"}))}
            fmt.update({c: (17, money) for c in a.columns if "KES" in c})
            put(a, "Accounts", 2, fmt)
        notes = wb.add_worksheet("How it is worked out")
        for i, line in enumerate((__doc__ or "").strip().splitlines()):
            notes.write(i, 0, line)
        notes.set_column(0, 0, 110)
    return buf.getvalue()
