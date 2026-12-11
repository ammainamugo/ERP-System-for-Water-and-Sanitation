"""Revenue reconciliation: what the billing system invoiced (sales report by bill type, plus account adjustments)
against the income posted in the ERP general ledger (trial balance), month by month.

Each group pairs bill types with the income accounts they are posted to. For every month the variance is
GL - billing; a status and a likely cause are given, and Finance chooses per group which figures budget
monitoring uses for the year (the ledger by default, or the billing system), with a note per variance.
"""
from collections import defaultdict

from fastapi import HTTPException

from .. import db
from ..perf import kpi, periods
from . import ledger

# key, label, bill types (lower case), income accounts (prefixes)
GROUPS = [
    ("WATER", "Water sales", ["water bill"], ["1001110", "1001120", "1001132", "1001133", "1001135", "1001150"]),
    ("SEWER", "Sewer charges", ["sewer bill"], ["1001200", "1001205"]),
    ("LEVY", "Sanitation levy", ["sanitation levy"], ["1001260"]),
    ("CONN_W", "New connections - water", ["new connection water"], ["1001180"]),
    ("CONN_S", "Sewer connections", ["sewer-connection", "sewer connection"], ["1001220"]),
    ("RECON_W", "Reconnection fees - water", ["reconnection fee water", "reconnection request", "reconnection fee"], ["1001171"]),
    ("RECON_S", "Reconnection fees - sewer", ["reconnection fee sewer"], ["1001172"]),
    ("PEN_W", "Illegal connection penalties - water", ["illegal connection penalties (water related)", "illegal connection penalties",
                                                         "illegal connection"], ["1001160"]),
    ("PEN_S", "Illegal connection penalties - sewer", ["illegal connection penalties(sewer related)"], ["1001230"]),
    ("PEN_O", "Other penalties", ["other penalties"], ["1001235"]),
    ("EXH", "Exhauster services", ["exhauster", "exhauster services"], ["1001240"]),
    ("UNBLOCK", "Sewer unblocking", ["sewer unblocking"], ["1001210"]),
    ("MAT", "Materials and fittings", ["material / fittings", "material/fittings"], ["1001250"]),
    ("METERS", "Stolen / replaced meters", ["stolen meters"], ["1001277"]),
    ("METERTEST", "Meter testing", ["meter test", "lab-testing"], ["1001140"]),
    ("KIOSK_RENEW", "Water kiosk renewal fees", ["water kiosk renewal fee"], ["1001270"]),
    ("SURCH", "Mainline interference / surcharges", ["mainline interference"], ["1001245"]),
    ("MISC", "Miscellaneous billing", ["miscellaneous"], ["1001266"]),
    ("CLOSURE", "Turn-off / account closure fees", ["turn off fee"], ["1001279"]),
    ("TENDER", "Tender application fees", ["tender application fee"], ["1002000"]),
]
ADJ = ("ADJ", "Billing adjustments (debit/credit notes)", ["1001282"])
NOT_INCOME = {"deposit": "Customer deposits are a liability (refundable deposits), not income"}


def _sign_income(v):
    return -v   # credits are income


def _months(fy):
    return periods.months(fy)


def sources(fy: int) -> dict:
    return {r["grp"]: r for r in db.fetch_all("SELECT * FROM rev_source WHERE fy=%s", (fy,))}


def notes(fy: int) -> dict:
    return {(r["grp"], r["month"]): r for r in db.fetch_all("SELECT * FROM rev_notes WHERE fy=%s", (fy,))}


def reconcile(fy: int):
    ms = _months(fy)
    have = ledger.months_loaded(fy)
    detail_m = ledger.months_detail(fy)
    pl_state = {m: d.get("income", "actual") for m, d in detail_m.items()}
    sales = defaultdict(float)          # (bill_type, month) -> amount
    sales_n = defaultdict(int)
    for r in db.fetch_all("""SELECT lower(trim(bill_type)) bt, period, sum(amount) a, count(*) n FROM sales
                             WHERE period BETWEEN %s AND %s GROUP BY 1, 2""", (ms[0], ms[-1])):
        m = periods.month_index(r["period"])
        sales[(r["bt"], m)] += float(r["a"] or 0)
        sales_n[(r["bt"], m)] += r["n"]
    sales_months = sorted({m for (_, m) in sales})
    adj = defaultdict(float)
    for r in db.fetch_all("SELECT period, sum(amount) a FROM adjustments WHERE period BETWEEN %s AND %s GROUP BY 1", (ms[0], ms[-1])):
        adj[periods.month_index(r["period"])] += float(r["a"] or 0)
    adj_months = sorted(adj)
    amounts = ledger.month_amounts(fy)
    names = {a["account_no"]: a["name"] for a in ledger.accounts()}
    src, nts = sources(fy), notes(fy)

    def gl_of(prefixes, m):
        if m not in have:
            return None
        return sum(_sign_income((v[m] or 0.0)) for no, v in amounts.items() if no.startswith(tuple(prefixes)))

    mapped_bt, mapped_acc = set(), set()
    rows = []

    def build(key, label, bts, prefixes, billed):
        months = []
        for m in range(12):
            b = billed(m)
            g = gl_of(prefixes, m)
            months.append(_cell(m, b, g, pl_state.get(m), m in sales_months or key == "ADJ" and m in adj_months))
        _timing(months)
        for c in months:
            n = nts.get((key, c["month"]))
            c["note"] = n and n["note"]
        tb = sum(c["billing"] or 0 for c in months)
        tg = sum(c["gl"] or 0 for c in months if c["gl"] is not None)
        both = [c for c in months if c["billing"] is not None and c["gl"] is not None]
        accts = sorted({no for no in amounts if no.startswith(tuple(prefixes))} | {p for p in prefixes if len(p) == 7})
        rows.append({"key": key, "label": label, "bill_types": bts, "accounts": [{"no": a, "name": names.get(a)} for a in accts],
                     "months": months, "billing": round(tb, 2), "gl": round(tg, 2),
                     "variance": round(sum(c["variance"] for c in both), 2),
                     "open": sum(1 for c in both if c["status"] not in ("matched", "explained")),
                     "source": (src.get(key) or {}).get("source", "GL"), "source_note": (src.get(key) or {}).get("note")})

    for key, label, bts, prefixes in GROUPS:
        mapped_bt.update(bts)
        mapped_acc.update(prefixes)
        build(key, label, bts, prefixes,
              lambda m, bts=bts: (sum(sales.get((bt, m), 0.0) for bt in bts) if m in sales_months else None))
    build(ADJ[0], ADJ[1], ["adjustments report"], ADJ[2], lambda m: adj[m] if m in adj_months else None)
    mapped_acc.update(ADJ[2])

    # bill types not paired with an account, and billing-system income accounts with no bill type
    unmapped_bt = []
    for bt in sorted({bt for (bt, _) in sales}):
        if bt in mapped_bt:
            continue
        tot = sum(v for (b, _), v in sales.items() if b == bt)
        unmapped_bt.append({"bill_type": bt, "amount": round(tot, 2), "note": NOT_INCOME.get(bt),
                            "count": sum(v for (b, _), v in sales_n.items() if b == bt)})
    other_income = []
    for no, v in sorted(amounts.items()):
        if not no.startswith("1") or no.startswith(tuple(mapped_acc)):
            continue
        tot = sum(_sign_income(x or 0) for x in v)
        if abs(tot) > 0.5:
            other_income.append({"account_no": no, "name": names.get(no), "amount": round(tot, 2)})

    totals = []
    for m in range(12):
        b = [r["months"][m]["billing"] for r in rows if r["months"][m]["billing"] is not None]
        g = [r["months"][m]["gl"] for r in rows if r["months"][m]["gl"] is not None]
        totals.append({"month": m, "billing": round(sum(b), 2) if b else None, "gl": round(sum(g), 2) if g else None,
                       "variance": round(sum(g) - sum(b), 2) if b and g else None})
    return {"fy": fy, "fy_label": periods.fy_label(fy), "months": [d.isoformat() for d in ms], "month_labels": periods.MONTH_LABELS,
            "gl_months": {periods.MONTH_LABELS[m]: pl_state.get(m, s) for m, s in sorted(have.items())},
            "sales_months": [periods.MONTH_LABELS[m] for m in sales_months],
            "rows": rows, "totals": totals, "unmapped_bill_types": unmapped_bt, "other_income": other_income,
            "tolerance": 1.0}


def _cell(m, billing, gl, gl_state, has_billing):
    c = {"month": m, "billing": None if billing is None else round(billing, 2), "gl": None if gl is None else round(gl, 2),
         "variance": 0.0, "status": "", "cause": ""}
    if billing is None and gl is None:
        c["status"] = "no data"
        return c
    if gl is None:
        c["status"], c["cause"] = "no TB", "No trial balance loaded for this month"
        return c
    if billing is None:
        c["status"], c["cause"] = "no billing", "The sales / adjustments report for this month is not uploaded"
        return c
    v = gl - billing
    c["variance"] = round(v, 2)
    if abs(v) <= 1:
        c["status"] = "matched"
    else:
        rel = abs(v) / max(abs(billing), 1)
        c["status"] = "minor" if rel < 0.005 else "variance"
        if gl_state == "estimated":
            c["cause"] = "TB month is an even split of a year-to-date figure - upload Trial Balance by Period"
        elif abs(gl + billing) <= 1 and abs(billing) > 1:
            c["cause"] = "Same amount with the opposite sign in the ledger - posted as a debit instead of a credit (or reversed)"
        elif abs(gl) <= 1:
            c["cause"] = "Nothing posted in the ledger for this month"
    return c


def _timing(months):
    """A variance that the next month cancels is a timing difference (posted in the other month)."""
    for a, b in zip(months, months[1:]):
        if a["status"] in ("variance", "minor") and b["status"] in ("variance", "minor") and abs(a["variance"] + b["variance"]) <= 1 \
                and not a["cause"]:
            a["cause"] = b["cause"] = "Timing: the next/previous month has the opposite variance - posted in the other month"
            a["status"] = b["status"] = "timing"


def detail(fy: int, key: str, month: int):
    """What makes up the billing and the ledger figure of one group in one month."""
    grp = next((g for g in GROUPS if g[0] == key), None)
    m0 = _months(fy)[month]
    out = {"group": key, "month": m0.isoformat()}
    if key == ADJ[0]:
        out["label"], prefixes = ADJ[1], ADJ[2]
        out["billing_by"] = db.fetch_all("""SELECT adj_type k, count(*) n, sum(amount) amount FROM adjustments WHERE period=%s
                                            GROUP BY 1 ORDER BY 1""", (m0,))
        out["items"] = db.fetch_all("""SELECT acc_no, name, adj_date d, adj_type t, amount, particulars FROM adjustments
                                       WHERE period=%s ORDER BY abs(amount) DESC LIMIT 300""", (m0,))
    elif grp:
        out["label"], bts, prefixes = grp[1], grp[2], grp[3]
        out["billing_by"] = db.fetch_all("""SELECT coalesce(zone,'(blank)') k, count(*) n, sum(amount) amount FROM sales
                                            WHERE period=%s AND lower(trim(bill_type)) = ANY(%s) GROUP BY 1 ORDER BY 3 DESC""", (m0, bts))
        out["items"] = db.fetch_all("""SELECT acc_no, account_name name, invo_date d, bill_type t, amount, invoice_code particulars FROM sales
                                       WHERE period=%s AND lower(trim(bill_type)) = ANY(%s) ORDER BY abs(amount) DESC LIMIT 300""", (m0, bts))
    else:
        raise HTTPException(404, "Unknown group")
    amounts = ledger.month_amounts(fy)
    names = {a["account_no"]: a["name"] for a in ledger.accounts()}
    est = ledger.months_detail(fy).get(month, {}).get("income")
    out["gl"] = [{"account_no": no, "name": names.get(no), "amount": round(_sign_income(v[month] or 0), 2)}
                 for no, v in sorted(amounts.items()) if no.startswith(tuple(prefixes)) and v[month] is not None]
    out["gl_state"] = est
    for k in ("billing_by", "items"):
        out[k] = [{kk: (float(vv) if kk == "amount" and vv is not None else (vv.isoformat() if hasattr(vv, "isoformat") else vv))
                   for kk, vv in r.items()} for r in out[k]]
    return out


def set_source(fy: int, key: str, source: str, note: str | None, by: str | None):
    if source not in ("GL", "BILLING"):
        raise HTTPException(400, "Choose GL or BILLING")
    db.execute("""INSERT INTO rev_source (fy, grp, source, note, updated_by) VALUES (%s,%s,%s,%s,%s)
                  ON CONFLICT (fy, grp) DO UPDATE SET source=EXCLUDED.source, note=EXCLUDED.note, updated_by=EXCLUDED.updated_by,
                  updated_at=now()""", (fy, key, source, note, by))
    r = ledger.push_to_budget(fy, by, None)
    kpi.bump()
    return r


def set_note(fy: int, key: str, month: int, note: str | None, by: str | None):
    if note:
        db.execute("""INSERT INTO rev_notes (fy, grp, month, note, updated_by) VALUES (%s,%s,%s,%s,%s)
                      ON CONFLICT (fy, grp, month) DO UPDATE SET note=EXCLUDED.note, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                   (fy, key, month, note, by))
    else:
        db.execute("DELETE FROM rev_notes WHERE fy=%s AND grp=%s AND month=%s", (fy, key, month))
    return {"ok": True}


def billing_accounts(fy: int) -> set:
    """Income accounts whose budget-monitoring actual should come from the billing system (source BILLING)."""
    keys = {k for k, r in sources(fy).items() if r["source"] == "BILLING"}
    out = set()
    for key, _l, _b, prefixes in GROUPS + [(ADJ[0], ADJ[1], [], ADJ[2])]:
        if key in keys:
            out.update(prefixes)
    return out


def export_xlsx(fy: int) -> bytes:
    import io

    import xlsxwriter
    d = reconcile(fy)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    hd = wb.add_format({"bold": True, "bg_color": "#1F3A5F", "font_color": "white", "border": 1, "text_wrap": True})
    num = wb.add_format({"num_format": "#,##0;(#,##0);-"})
    bad = wb.add_format({"num_format": "#,##0;(#,##0);-", "bg_color": "#FDECEA"})
    b = wb.add_format({"bold": True})
    ws = wb.add_worksheet("Variance by month")
    ws.write(0, 0, f"Revenue reconciliation - billing system vs general ledger, FY {d['fy_label']}", wb.add_format({"bold": True, "font_size": 13}))
    ws.write(1, 0, "Variance = GL - billing. Source = the figures budget monitoring uses.")
    head = ["Group", "Bill types", "GL accounts", "Source"]
    for lab in d["month_labels"]:
        head += [f"{lab} billing", f"{lab} GL", f"{lab} variance"]
    head += ["Total billing", "Total GL", "Total variance"]
    for c, h in enumerate(head):
        ws.write(3, c, h, hd)
    r = 4
    for g in d["rows"]:
        ws.write(r, 0, g["label"], b)
        ws.write(r, 1, ", ".join(g["bill_types"]))
        ws.write(r, 2, ", ".join(a["no"] for a in g["accounts"]))
        ws.write(r, 3, g["source"])
        c = 4
        for cell in g["months"]:
            for k in ("billing", "gl", "variance"):
                v = cell[k]
                if v is not None:
                    ws.write_number(r, c, v, bad if k == "variance" and cell["status"] in ("variance",) else num)
                c += 1
        ws.write_number(r, c, g["billing"], num)
        ws.write_number(r, c + 1, g["gl"], num)
        ws.write_number(r, c + 2, g["variance"], num)
        r += 1
    ws.set_column(0, 0, 34)
    ws.set_column(1, 2, 22)
    ws.set_column(4, len(head), 13)
    ws.freeze_panes(4, 1)
    ws2 = wb.add_worksheet("Variances to explain")
    for c, h in enumerate(["Group", "Month", "Billing", "GL", "Variance", "Status", "Likely cause", "Note"]):
        ws2.write(0, c, h, hd)
    r = 1
    for g in d["rows"]:
        for cell in g["months"]:
            if cell["status"] in ("variance", "minor", "timing", "no TB", "no billing"):
                ws2.write_row(r, 0, [g["label"], d["month_labels"][cell["month"]]])
                for c, k in enumerate(("billing", "gl", "variance"), 2):
                    if cell[k] is not None:
                        ws2.write_number(r, c, cell[k], num)
                ws2.write_row(r, 5, [cell["status"], cell["cause"], cell.get("note") or ""])
                r += 1
    ws2.set_column(0, 0, 34)
    ws2.set_column(6, 7, 60)
    ws3 = wb.add_worksheet("Not paired")
    ws3.write(0, 0, "Bill types with no income account", b)
    for i, x in enumerate(d["unmapped_bill_types"], 1):
        ws3.write_row(i, 0, [x["bill_type"], x["amount"], x["note"] or ""])
    k = len(d["unmapped_bill_types"]) + 3
    ws3.write(k, 0, "Income in the ledger not billed through the billing system", b)
    for i, x in enumerate(d["other_income"], k + 1):
        ws3.write_row(i, 0, [x["account_no"], x["name"], x["amount"]])
    ws3.set_column(0, 1, 34)
    wb.close()
    return buf.getvalue()
