"""Debt ageing.

Each account's unpaid balance at the end of the chosen month (the posted listing's
closing balance) is aged by matching it to the charges that made it up, newest first:
payments are taken to clear the oldest debt first, so what is still owed is the most
recent billing. A balance of 5,000 on an account billed 1,200 a month is therefore
1,200 current, 1,200 at 31-60 days, 1,200 at 61-90 days, and so on back in time.

Charges for a month = the listing's total bill for that month plus any debit (DR)
adjustments. Part of a balance not covered by the charges on record was carried in
before the account's first listing month; it is placed in the age band of the month
before that first listing and reported separately as "brought forward before records".
Credit balances (customers in credit) are shown apart and not aged.

By bill type (v4.11): each month's charge is split over what it was billed for — the month's invoices by bill type
(water, sewer, meter rent, sanitation levy, reconnection fee …), or the listing's charge columns where no invoice
detail is on record — and debit adjustments are their own type. The aged amount from that month is shared out in the
same proportions, so the bill-type rows add up exactly to the account's aged debt.
"""
from datetime import date
from io import BytesIO

import pandas as pd

from .. import db
from .dashboard import ACCOUNT, _where  # same filter handling as the dashboard

# (label, first month age, last month age); age 0 = billed in the as-at month
BUCKETS = [
    ("Current", 0, 0),
    ("31-60 days", 1, 1),
    ("61-90 days", 2, 2),
    ("91-120 days", 3, 3),
    ("121-180 days", 4, 5),
    ("181-365 days", 6, 11),
    ("1-2 years", 12, 23),
    ("2-3 years", 24, 35),
    ("3-4 years", 36, 47),
    ("4-5 years", 48, 59),
    ("Over 5 years", 60, 10_000),
]
KEYS = [f"b{i}" for i in range(len(BUCKETS))]

DIMENSIONS = {          # group-by key -> (column in the result, label)
    "account": ("acc_no", "Account"),
    "scheme": ("scheme", "Scheme"),
    "zone": ("zone", "Zone"),
    "route": ("route", "Route"),
    "category": ("category", "Category"),
    "status": ("acc_status", "Status"),
    "service": ("service", "Service"),
    "bill_type": ("bill_type", "Bill type"),
}
BF_TYPE = "Brought forward (before records)"
CREDIT_TYPE = "(in credit — not split)"


REPORT_WORK_MEM = "64MB"           # v4.11.1: the ageing window / grouping sorts in memory


def _bucket_case(col="k"):
    parts = " ".join(f"WHEN {col} BETWEEN {lo} AND {hi} THEN {i}" for i, (_, lo, hi) in enumerate(BUCKETS))
    return f"CASE {parts} ELSE {len(BUCKETS) - 1} END"


def periods():
    return [r["period"].isoformat() for r in db.fetch_all(
        "SELECT DISTINCT period FROM billing_listing WHERE stage='POSTED' ORDER BY 1")]


_cache: dict = {}


_dv = {"at": -1e9, "v": None}
_DV_TTL = 2.0       # seconds: one report asks hundreds of times; a change shows in reports at most this much later


def _data_version():
    """Changes whenever a file is loaded or a record is added, edited or deleted."""
    import time
    now = time.monotonic()
    if now - _dv["at"] < _DV_TTL and _dv["v"] is not None:
        return _dv["v"]
    r = db.fetch_one("SELECT (SELECT coalesce(max(id), 0) FROM uploads) u, (SELECT coalesce(max(id), 0) FROM audit_log) a, "
                     "(SELECT count(*) FROM uploads WHERE status IN ('queued','processing')) q")
    _dv["v"], _dv["at"] = (r["u"], r["a"], r["q"]), now
    return _dv["v"]


def accounts(period: date, filters: dict) -> pd.DataFrame:
    """Aged accounts, cached until the data changes (grouping and sorting reuse it)."""
    key = (period, tuple(sorted((k, tuple(sorted(v))) for k, v in filters.items() if v)), _data_version())
    if key not in _cache:
        if len(_cache) >= 8:
            _cache.pop(next(iter(_cache)))
        _cache[key] = _accounts(period, filters)
    return _cache[key].copy()


def _accounts(period: date, filters: dict) -> pd.DataFrame:
    """One row per account with a balance: dimensions, aged buckets, credit, net."""
    p = {"p": period}
    # filters apply to the account as it stood in the as-at listing
    fw = _where(filters, {k: v.replace("d.", "l.") for k, v in ACCOUNT.items()}, p, "f")
    sql = f"""
    WITH bal AS (
        SELECT l.acc_no, l.customer_name, l.zone, l.route, l.category, l.acc_status, l.service,
               coalesce(l.closing_bal, 0)::float8 b
        FROM billing_listing l
        WHERE l.stage='POSTED' AND l.period=%(p)s AND coalesce(l.closing_bal, 0) <> 0{fw}
    ),
    dr AS (
        SELECT a.acc_no, a.period, sum(a.amount) amt FROM adjustments a
        JOIN bal ON bal.acc_no = a.acc_no AND bal.b > 0
        WHERE a.adj_type='DR' AND a.period <= %(p)s GROUP BY 1, 2
    ),
    ch AS (
        SELECT l.acc_no, l.period,
               (greatest(coalesce(l.total_bill, 0), 0) + greatest(coalesce(dr.amt, 0), 0))::float8 c,
               ((date_part('year', %(p)s::date) - date_part('year', l.period)) * 12
                 + date_part('month', %(p)s::date) - date_part('month', l.period))::int k
        FROM billing_listing l
        JOIN bal ON bal.acc_no = l.acc_no AND bal.b > 0
        LEFT JOIN dr ON dr.acc_no = l.acc_no AND dr.period = l.period
        WHERE l.stage='POSTED' AND l.period <= %(p)s
    ),
    w AS (
        SELECT ch.*, sum(c) OVER (PARTITION BY acc_no ORDER BY period DESC ROWS UNBOUNDED PRECEDING) cum
        FROM ch
    ),
    alloc AS (
        SELECT w.acc_no, {_bucket_case('w.k')} bk, greatest(0, least(w.c, bal.b - (w.cum - w.c))) amt, w.k
        FROM w JOIN bal USING (acc_no)
    ),
    per AS (
        SELECT acc_no, bk, sum(amt) amt, max(k) oldest_k FROM alloc GROUP BY acc_no, bk
    )
    SELECT acc_no, bk, amt, oldest_k FROM per
    """
    base = db.query_df(f"""
        SELECT l.acc_no, l.customer_name, l.zone, coalesce(z.scheme, 'UNMAPPED') scheme, l.route,
               l.category, l.acc_status, l.service, coalesce(l.closing_bal, 0)::float8 balance
        FROM billing_listing l LEFT JOIN zone_map z ON z.zone = l.zone
        WHERE l.stage='POSTED' AND l.period=%(p)s AND coalesce(l.closing_bal, 0) <> 0{fw}""", p)
    if base.empty:
        return base
    parts = db.query_df(sql, p, work_mem=REPORT_WORK_MEM)
    piv = (parts.pivot_table(index="acc_no", columns="bk", values="amt", aggfunc="sum", fill_value=0.0)
           .reindex(columns=range(len(KEYS)), fill_value=0.0))
    piv.columns = KEYS
    piv["aged"] = piv.sum(axis=1)
    piv["oldest_k"] = parts.groupby("acc_no")["oldest_k"].max()
    df = base.merge(piv, left_on="acc_no", right_index=True, how="left")
    df[KEYS + ["aged"]] = df[KEYS + ["aged"]].fillna(0.0)
    df["oldest_k"] = df["oldest_k"].fillna(-1)
    for c in KEYS + ["balance", "aged"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    debt = df["balance"].clip(lower=0)
    # balance carried in before the account's first listing month: one month older than that
    bf = (debt - df["aged"]).clip(lower=0).round(2)
    df["bf"] = bf
    bf_age = df["oldest_k"].astype(int) + 1
    df["bf_bk"] = -1
    for i, (_, lo, hi) in enumerate(BUCKETS):
        hit = (bf > 0) & (bf_age >= lo) & (bf_age <= hi)
        df.loc[hit, KEYS[i]] += bf[hit]
        df.loc[hit, "bf_bk"] = i
    df["debt"] = debt
    df["credit"] = df["balance"].clip(upper=0)
    df["net"] = df["balance"]
    df["debtor"] = (debt > 0).astype(int)
    df["in_credit"] = (df["balance"] < 0).astype(int)
    return df.drop(columns=["aged", "oldest_k"])


_tcache: dict = {}


def by_type(period: date, filters: dict) -> pd.DataFrame:
    """One row per account and bill type: the account's aged debt split by what it was billed for (cached)."""
    key = (period, tuple(sorted((k, tuple(sorted(v))) for k, v in filters.items() if v)), _data_version())
    if key not in _tcache:
        if len(_tcache) >= 4:
            _tcache.pop(next(iter(_tcache)))
        _tcache[key] = _by_type(period, filters)
    return _tcache[key].copy()


def _by_type(period: date, filters: dict) -> pd.DataFrame:
    acc = accounts(period, filters)
    if acc.empty:
        return acc.assign(bill_type=None)
    p = {"p": period}
    fw = _where(filters, {k: v.replace("d.", "l.") for k, v in ACCOUNT.items()}, p, "f")
    parts = db.query_df(f"""
    WITH bal AS (
        SELECT l.acc_no, coalesce(l.closing_bal, 0)::float8 b FROM billing_listing l
        WHERE l.stage='POSTED' AND l.period=%(p)s AND coalesce(l.closing_bal, 0) > 0{fw}
    ),
    dr AS (
        SELECT a.acc_no, a.period, sum(a.amount) amt FROM adjustments a JOIN bal USING (acc_no)
        WHERE a.adj_type='DR' AND a.period <= %(p)s GROUP BY 1, 2
    ),
    ch AS (
        SELECT l.acc_no, l.period, greatest(coalesce(l.total_bill, 0), 0)::float8 tb, greatest(coalesce(dr.amt, 0), 0)::float8 dra,
               ((date_part('year', %(p)s::date) - date_part('year', l.period)) * 12
                 + date_part('month', %(p)s::date) - date_part('month', l.period))::int k
        FROM billing_listing l JOIN bal USING (acc_no) LEFT JOIN dr ON dr.acc_no = l.acc_no AND dr.period = l.period
        WHERE l.stage='POSTED' AND l.period <= %(p)s
    ),
    w AS (SELECT ch.*, tb + dra c, sum(tb + dra) OVER (PARTITION BY acc_no ORDER BY period DESC ROWS UNBOUNDED PRECEDING) cum FROM ch),
    alloc AS (
        SELECT w.acc_no, w.period, {_bucket_case('w.k')} bk, greatest(0, least(w.c, bal.b - (w.cum - w.c))) amt, w.tb, w.dra, w.c
        FROM w JOIN bal USING (acc_no)
    ),
    used AS (SELECT DISTINCT acc_no, period FROM alloc WHERE amt > 0 AND tb > 0),
    sal AS (    -- invoices of the month by bill type (names as in Settings → Bill types where they match)
        SELECT s.acc_no, s.period, coalesce(nullif(trim(s.bill_type), ''), 'Other charges') btype, sum(s.amount)::float8 a
        FROM sales s JOIN used USING (acc_no, period)
        WHERE s.amount > 0 GROUP BY 1, 2, 3
    ),
    lst AS (    -- no invoice detail on record: the listing's charge columns
        SELECT l.acc_no, l.period, v.btype, v.a::float8 a
        FROM billing_listing l JOIN used USING (acc_no, period)
        CROSS JOIN LATERAL (VALUES ('Water Bill', l.water), ('Sewer Bill', l.sewer), ('Meter Rent', l.meter_rent),
                                   ('Sanitation Levy', l.sanitation_levy), ('Material / Fittings', l.fittings),
                                   ('New connection water', l.connection), ('Other charges', l.others)) v(btype, a)
        WHERE l.stage='POSTED' AND v.a > 0
          AND NOT EXISTS (SELECT 1 FROM sal WHERE sal.acc_no = l.acc_no AND sal.period = l.period)
    ),
    comp AS (SELECT * FROM sal UNION ALL SELECT * FROM lst),
    share AS (SELECT acc_no, period, btype, a / nullif(sum(a) OVER (PARTITION BY acc_no, period), 0) s FROM comp)
    SELECT a.acc_no, a.bk, coalesce(sh.btype, 'Billing (no breakdown)') bill_type, a.amt * a.tb / a.c * coalesce(sh.s, 1) amt
      FROM alloc a LEFT JOIN share sh USING (acc_no, period) WHERE a.amt > 0 AND a.tb > 0
    UNION ALL
    SELECT acc_no, bk, 'Debit adjustments', amt * dra / c FROM alloc WHERE amt > 0 AND dra > 0
    """, p, work_mem=REPORT_WORK_MEM)
    dims = ["acc_no", "customer_name", "scheme", "zone", "route", "category", "acc_status", "service", "balance"]
    rows = []
    if not parts.empty:          # one spelling per bill type: the name in Settings → Bill types where it matches
        names = {}
        for r in db.fetch_all("SELECT code, name FROM cis_bill_types"):
            names[r["code"].lower()] = r["name"]
            names[r["name"].strip().lower()] = r["name"]
        parts["bill_type"] = parts["bill_type"].map(lambda x: names.get(str(x).strip().lower(), x))
        piv = (parts.pivot_table(index=["acc_no", "bill_type"], columns="bk", values="amt", aggfunc="sum", fill_value=0.0)
               .reindex(columns=range(len(KEYS)), fill_value=0.0))
        piv.columns = KEYS
        rows.append(piv.reset_index())
    bf = acc[acc["bf"] > 0][["acc_no", "bf", "bf_bk"]]
    if not bf.empty:              # debt older than the first listing on record
        b = pd.DataFrame({"acc_no": bf["acc_no"], "bill_type": BF_TYPE, **{k: 0.0 for k in KEYS}})
        for i, k in enumerate(KEYS):
            b.loc[(bf["bf_bk"] == i).values, k] = bf.loc[bf["bf_bk"] == i, "bf"].values
        rows.append(b)
    cr = acc[acc["balance"] < 0][["acc_no"]].assign(bill_type=CREDIT_TYPE, **{k: 0.0 for k in KEYS})
    rows.append(cr)
    t = pd.concat(rows, ignore_index=True).merge(acc[dims], on="acc_no", how="left")
    t["debt"] = t[KEYS].sum(axis=1)
    t["credit"] = 0.0
    t.loc[t["bill_type"] == CREDIT_TYPE, "credit"] = t["balance"]
    t["net"] = t["debt"] + t["credit"]
    t["bf"] = 0.0
    t.loc[t["bill_type"] == BF_TYPE, "bf"] = t["debt"]
    t["debtor"] = (t["debt"] > 0.005).astype(int)
    t["in_credit"] = (t["credit"] < 0).astype(int)
    return t


def summary(period: date, group: list[str], filters: dict, limit: int | None = None, df=None):
    group = [g for g in group if g in DIMENSIONS] or []
    split = "bill_type" in group
    if split:
        acc_all = accounts(period, filters)
        df = by_type(period, filters)
    df = accounts(period, filters) if df is None else df
    meta = {"period": period.isoformat(), "buckets": [b[0] for b in BUCKETS], "group": group,
            "group_labels": [DIMENSIONS[g][1] for g in group]}
    if df.empty:
        return {**meta, "rows": [], "totals": None, "row_count": 0, "notes": []}
    nums = KEYS + ["debt", "credit", "net", "debtor", "in_credit", "bf"]
    cols = [DIMENSIONS[g][0] for g in group]
    if "account" in group:
        cols = cols + ["customer_name"]
    if cols:
        g = df.copy()
        for c in cols:
            g[c] = g[c].fillna("(blank)")
        out = g.groupby(cols, sort=False)[nums].sum().reset_index()
        out["accounts"] = g.groupby(cols, sort=False).size().values
        out = out.sort_values("debt", ascending=False)
    else:
        out = pd.DataFrame([{**df[nums].sum().to_dict(), "accounts": len(df)}])
    tot = {k: float(df[k].sum()) for k in nums}
    tot["accounts"] = int(len(df))
    if split:                     # an account billed for several types appears under each: count it once in the total
        tot["accounts"] = int(len(acc_all))
        tot["debtor"] = int((acc_all["debt"] > 0).sum())
    n = len(out)
    if limit and n > limit:
        out = out.head(limit)
    rows = [{k: (float(v) if isinstance(v, (int, float)) and k not in cols else v) for k, v in r.items()}
            for r in out.to_dict("records")]
    for r in rows:
        r["debtor"] = int(r["debtor"]); r["in_credit"] = int(r["in_credit"]); r["accounts"] = int(r["accounts"])
    notes = []
    if split:
        notes.append("By bill type: each month's unpaid charge is shared over what it was billed for (that month's invoices, "
                     "or the listing's charge columns where no invoice detail is on record). An account billed for several "
                     "types is counted under each, so the rows' account counts add up to more than the total. "
                     "Credit balances are not split by bill type.")
    if tot["bf"] > 0:
        notes.append(f"KES {tot['bf']:,.0f} of the debt was already owed when the account's first listing on record "
                     f"was produced; it is aged from the month before that listing, so its true age may be older.")
    return {**meta, "columns": cols, "rows": rows, "totals": tot, "row_count": n, "notes": notes}


def workbook(period: date, group: list[str], filters: dict) -> bytes:
    labels = [b[0] for b in BUCKETS]
    acc = accounts(period, filters)
    s = summary(period, group, filters, df=acc)
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        wb = xw.book
        money = wb.add_format({"num_format": "#,##0.00"})
        intf = wb.add_format({"num_format": "#,##0"})
        bold = wb.add_format({"bold": True, "num_format": "#,##0.00", "top": 1})
        title = wb.add_format({"bold": True, "font_size": 13})

        def sheet(df, name, key_cols, key_labels):
            ren = {**dict(zip(KEYS, labels)), **dict(zip(key_cols, key_labels)),
                   "debt": "Total debt", "credit": "Credit balances", "net": "Net balance",
                   "accounts": "Accounts", "debtor": "Accounts in debt", "in_credit": "Accounts in credit",
                   "bf": "Of which b/f before records", "customer_name": "Customer name", "balance": "Closing balance"}
            df = df.rename(columns=ren)
            df.to_excel(xw, sheet_name=name, index=False, startrow=2)
            ws = xw.sheets[name]
            filt = ", ".join(f"{k}: {', '.join(v)}" for k, v in filters.items() if v) or "all accounts"
            ws.write(0, 0, f"Debt ageing as at end of {period:%B %Y} ({filt})", title)
            for i, c in enumerate(df.columns):
                is_num = pd.api.types.is_numeric_dtype(df[c])
                ws.set_column(i, i, 16 if is_num else 22, (intf if c.startswith("Accounts") else money) if is_num else None)
            ws.freeze_panes(3, len(key_cols))
            last = len(df) + 3
            ws.write(last, 0, "Total", bold)
            for i, c in enumerate(df.columns):
                if pd.api.types.is_numeric_dtype(df[c]):
                    col = xlsx_col(i)
                    ws.write_formula(last, i, f"=SUBTOTAL(9,{col}4:{col}{last})", bold, float(df[c].sum()))
            ws.autofilter(2, 0, last - 1, len(df.columns) - 1)

        if s["rows"]:
            cols = s["columns"]
            df = pd.DataFrame(s["rows"])[cols + KEYS + ["debt", "credit", "net", "accounts", "debtor", "in_credit"]]
            sheet(df, "Ageing summary", cols, [DIMENSIONS[g][1] for g in s["group"]] + (["Customer name"] if "account" in s["group"] else []))
        if not acc.empty:
            a = acc[["acc_no", "customer_name", "scheme", "zone", "route", "category", "acc_status", "service",
                     "balance"] + KEYS + ["bf"]].sort_values("balance", ascending=False)
            sheet(a, "Accounts", ["acc_no", "customer_name", "scheme", "zone", "route", "category", "acc_status", "service"],
                  ["Account", "Customer name", "Scheme", "Zone", "Route", "Category", "Status", "Service"])
        notes = wb.add_worksheet("How it is aged")
        lines = [
            "Each account's closing balance in the posted listing is matched to its charges, newest first:",
            "payments are taken to clear the oldest debt first, so what is still owed is the most recent billing.",
            "Charges for a month = the listing's total bill plus debit (DR) adjustments for that month.",
            "Any part of the balance older than the account's first listing on record is placed in the band",
            "for the month before that listing (column 'Of which b/f before records' on the Accounts sheet).",
            "Credit balances are shown separately and not aged.",
            "Bands: " + ", ".join(labels),
        ] + s["notes"]
        for i, l in enumerate(lines):
            notes.write(i, 0, l)
        notes.set_column(0, 0, 110)
    return buf.getvalue()


# ---------------------------------------------------------------- accounts behind a cell

MEASURES = {**{k: BUCKETS[i][0] for i, k in enumerate(KEYS)},
            "debt": "Total debt", "credit": "Credit balances", "net": "Net balance", "debtor": "Accounts in debt"}
CELL_KEYS = {"scheme": "scheme", "zone": "zone", "route": "route", "category": "category",
             "status": "acc_status", "service": "service", "bill_type": "bill_type"}
DETAIL_COLS = ["acc_no", "customer_name", "scheme", "zone", "route", "category", "acc_status", "service"]


def cell_accounts(period: date, filters: dict, keys: dict, measure: str) -> tuple[pd.DataFrame, str]:
    """Accounts making up one cell of the ageing table: the row's group values plus a band or total."""
    if measure not in MEASURES:
        raise ValueError(f"Unknown column {measure}")
    df = by_type(period, filters) if "bill_type" in keys else accounts(period, filters)
    for k, v in keys.items():
        col = CELL_KEYS[k]
        df = df[df[col].isna()] if v == "(blank)" else df[df[col] == v]
    if measure == "credit":
        df = df[df["credit"] < 0].sort_values("credit")
    elif measure == "net":
        df = df[df["net"] != 0].sort_values("net", ascending=False)
    elif measure == "debtor":
        df = df[df["debt"] > 0].sort_values("debt", ascending=False)
    else:
        df = df[df[measure] > 0.005].sort_values(measure, ascending=False)
    where = " · ".join(str(v) for v in keys.values()) or "All accounts"
    return df, f"{where} · {MEASURES[measure]}"


def cell_json(period, filters, keys, measure):
    df, title = cell_accounts(period, filters, keys, measure)
    amount_col = "debt" if measure == "debtor" else measure
    rows = df[DETAIL_COLS + (["bill_type"] if "bill_type" in df.columns else []) + ["balance", "debt", "credit"] + KEYS + ["bf"]].copy()
    rows["amount"] = df[amount_col]
    rows = rows.astype(object).where(rows.notna(), None)
    return {"title": title, "measure": measure, "measure_label": MEASURES[measure], "period": period.isoformat(),
            "buckets": [b[0] for b in BUCKETS], "count": len(df), "amount": float(df[amount_col].sum()) if len(df) else 0.0,
            "rows": rows.to_dict("records")}


def cell_workbook(period, filters, keys, measure) -> bytes:
    df, title = cell_accounts(period, filters, keys, measure)
    amount_col = "debt" if measure == "debtor" else measure
    out = df[DETAIL_COLS].copy()
    if measure not in ("debt", "net", "credit", "debtor"):
        out[MEASURES[measure]] = df[measure]
    out["Closing balance"] = df["balance"]
    out["Total debt"] = df["debt"]
    for i, k in enumerate(KEYS):
        out[BUCKETS[i][0]] = df[k]
    out = out.rename(columns={"acc_no": "Account", "customer_name": "Customer name", "scheme": "Scheme", "zone": "Zone",
                              "route": "Route", "category": "Category", "acc_status": "Status", "service": "Service"})
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        out.to_excel(xw, sheet_name="Accounts", index=False, startrow=3)
        wb, ws = xw.book, xw.sheets["Accounts"]
        money = wb.add_format({"num_format": "#,##0.00"})
        bold = wb.add_format({"bold": True, "num_format": "#,##0.00", "top": 1})
        ws.write(0, 0, f"Debt ageing as at end of {period:%B %Y}: {title}", wb.add_format({"bold": True, "font_size": 13}))
        filt = ", ".join(f"{k}: {', '.join(v)}" for k, v in filters.items() if v)
        ws.write(1, 0, f"{len(df):,} account{'' if len(df) == 1 else 's'} · KES {df[amount_col].sum():,.2f}" + (f" · filters: {filt}" if filt else ""))
        ws.set_column(0, 0, 12); ws.set_column(1, 1, 34); ws.set_column(2, 7, 16)
        ws.set_column(8, len(out.columns) - 1, 15, money)
        last = len(out) + 4
        ws.write(last, 0, "Total", bold)
        for i in range(8, len(out.columns)):
            c = xlsx_col(i)
            ws.write_formula(last, i, f"=SUBTOTAL(9,{c}5:{c}{last})", bold, float(out.iloc[:, i].sum()))
        ws.autofilter(3, 0, last - 1, len(out.columns) - 1)
        ws.freeze_panes(4, 2)
    return buf.getvalue()


def xlsx_col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s
