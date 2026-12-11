"""One ledger (v4.5): uploaded history and the system's own transactions, seen as one.

Where the data lives
  analytical tables  billing_listing (readings & monthly bills), sales (invoices), collections (receipts), adjustments
                     hold BOTH what came by file (origin FILE / adjustments.source NULL) and what the system did (origin SYSTEM /
                     source CIS). Triggers mirror every receipt and invoice the moment it is made (schema.sql v4.5); the bill run
                     writes the month's listing (system_listing). Every report, analysis, WASREB return and dashboard therefore sees
                     both without knowing where a row came from.
  operational tables cis_payments, cis_invoices, cis_readings, cis_adjustments stay the record of what the system did.
Rules
  * a file never replaces system rows: re-loading a month replaces only that month's FILE rows (loaders.py);
  * the same receipt (M-Pesa / bank reference) or invoice number is never counted twice: whichever arrived first stands;
  * account balance = opening balance + invoices − receipts + adjustments after the opening date, from both origins (common.BALANCE_SQL),
    and the statement, ledger, portal and collections engine all use the same rows (transactions()).
"""
from __future__ import annotations

import io
from datetime import date

from .. import db
from .common import plain

MPESA_RE = r"^[A-Z][A-Z0-9]{9}$"        # Safaricom transaction codes: 10 characters, starting with a letter


# ------------------------------------------------------------------------------------------------ mirroring and history
def backfill() -> dict:
    """Mirror every receipt and invoice made in the system before v4.5 (idempotent)."""
    with db.connect() as c:
        p = c.execute("SELECT count(*) FROM cis_payments p WHERE acc_no IS NOT NULL AND NOT EXISTS (SELECT 1 FROM collections x WHERE x.origin='SYSTEM' AND x.src_id=p.id)").fetchone()[0]
        # direct SQL equivalent of the trigger for existing rows (POSTED first, then reversals)
        c.execute("""
            INSERT INTO collections (rcpt_code, reference, acc_no, account_name, bill_type, amount, rcpt_date, period, category, origin, src_id)
            SELECT p.receipt_no, p.reference, p.acc_no, a.name,
                   CASE p.method WHEN 'DEPOSIT' THEN 'Deposit applied' WHEN 'REFUND' THEN 'Refund' ELSE 'Water Bill' END,
                   p.amount, p.paid_at::date, date_trunc('month', p.paid_at)::date, a.category, 'SYSTEM', p.id
            FROM cis_payments p LEFT JOIN cis_accounts a USING (acc_no)
            WHERE p.status IN ('POSTED','REVERSED') AND p.acc_no IS NOT NULL AND p.amount <> 0
              AND NOT EXISTS (SELECT 1 FROM collections x WHERE x.origin='SYSTEM' AND x.src_id=p.id)
              AND NOT (p.reference IS NOT NULL AND EXISTS (SELECT 1 FROM collections f WHERE f.origin='FILE' AND f.reference=p.reference AND f.acc_no=p.acc_no))""")
        c.execute("""
            INSERT INTO collections (rcpt_code, reference, acc_no, account_name, bill_type, amount, rcpt_date, period, category, origin, src_id)
            SELECT x.rcpt_code || '/REV', x.reference, x.acc_no, x.account_name, x.bill_type, -x.amount, coalesce(p.paid_at::date, current_date),
                   date_trunc('month', coalesce(p.paid_at, now()))::date, x.category, 'SYSTEM', x.src_id
            FROM collections x JOIN cis_payments p ON p.id = x.src_id
            WHERE x.origin='SYSTEM' AND p.status='REVERSED' AND x.amount > 0
              AND NOT EXISTS (SELECT 1 FROM collections y WHERE y.origin='SYSTEM' AND y.src_id=x.src_id AND y.amount < 0)""")
        inv = c.execute("""SELECT id FROM cis_invoices i WHERE status IN ('ISSUED','CANCEL_PENDING')
                           AND NOT EXISTS (SELECT 1 FROM sales s WHERE s.origin='SYSTEM' AND s.src_id=i.id)""").fetchall()
        for (iid,) in inv:
            c.execute("SELECT ledger_mirror_invoice(%s)", (iid,))
    billed = [r["period"] for r in db.fetch_all("SELECT period FROM cis_cycles WHERE status='BILLED' ORDER BY period")]
    for per in billed:
        system_listing(per)
    return {"receipts": p, "invoices": len(inv), "listing_months": [str(b) for b in billed]}


def system_listing(period: date) -> int:
    """Write the month's billing listing from the system's own bills (stage POSTED, origin SYSTEM), so volume, billing and
    WASREB analysis carry on past go-live. Balances chain from the previous month's listing."""
    with db.connect() as c:
        n = c.execute("""
            WITH inv AS (
                SELECT i.acc_no, i.id, i.amount FROM cis_invoices i
                WHERE i.period = %(p)s AND i.kind = 'PERIODIC' AND i.status IN ('ISSUED','CANCEL_PENDING')),
            lines AS (
                SELECT inv.acc_no,
                       sum(l.amount) FILTER (WHERE l.bill_type = 'WATER') water, sum(l.amount) FILTER (WHERE l.bill_type = 'SEWER') sewer,
                       sum(l.amount) FILTER (WHERE l.bill_type = 'LEVY') levy, sum(l.amount) FILTER (WHERE l.bill_type = 'METER_RENT') rent,
                       sum(l.amount) FILTER (WHERE l.bill_type NOT IN ('WATER','SEWER','LEVY','METER_RENT')) others, sum(l.amount) total
                FROM inv JOIN cis_invoice_lines l ON l.invoice_id = inv.id GROUP BY 1),
            prev AS (SELECT DISTINCT ON (acc_no) acc_no, closing_bal FROM billing_listing
                     WHERE stage='POSTED' AND period = (%(p)s::date - interval '1 month')::date ORDER BY acc_no),
            paid AS (SELECT acc_no, sum(amount) s FROM collections WHERE period = %(p)s GROUP BY 1),
            adj AS (SELECT acc_no, sum(amount) s FROM adjustments WHERE period = %(p)s GROUP BY 1)
            INSERT INTO billing_listing (period, stage, acc_no, customer_name, zone, route, category, sub_category, acc_status, service, meter_no,
                   mobile, cur_rdg, prev_rdg, consp, opening_bal, water, meter_rent, sewer, sanitation_levy, others, total_bill, closing_bal,
                   latitude, longitude, households, closing_rdg, reading, water_billed, origin)
            SELECT %(p)s, 'POSTED', a.acc_no, a.name, a.zone, a.route, a.category, a.sub_category, a.status, a.service, a.meter_no, a.mobile,
                   h.cur_rdg, h.prev_rdg, h.consumption,
                   coalesce(prev.closing_bal, CASE WHEN a.opening_date <= %(p)s THEN a.opening_balance END, 0),
                   coalesce(lines.water,0), coalesce(lines.rent,0), coalesce(lines.sewer,0), coalesce(lines.levy,0), coalesce(lines.others,0),
                   coalesce(lines.total,0),
                   coalesce(prev.closing_bal, CASE WHEN a.opening_date <= %(p)s THEN a.opening_balance END, 0) + coalesce(lines.total,0)
                       + coalesce(adj.s,0) - coalesce(paid.s,0),
                   a.latitude, a.longitude, a.households, h.cur_rdg, h.kind, h.consumption, 'SYSTEM'
            FROM lines JOIN cis_accounts a USING (acc_no)
            LEFT JOIN cis_history h ON h.acc_no = a.acc_no AND h.period = %(p)s
            LEFT JOIN prev ON prev.acc_no = a.acc_no LEFT JOIN paid ON paid.acc_no = a.acc_no LEFT JOIN adj ON adj.acc_no = a.acc_no
            ON CONFLICT (period, stage, acc_no) DO UPDATE SET customer_name=EXCLUDED.customer_name, zone=EXCLUDED.zone, route=EXCLUDED.route,
                category=EXCLUDED.category, acc_status=EXCLUDED.acc_status, service=EXCLUDED.service, meter_no=EXCLUDED.meter_no,
                cur_rdg=EXCLUDED.cur_rdg, prev_rdg=EXCLUDED.prev_rdg, consp=EXCLUDED.consp, opening_bal=EXCLUDED.opening_bal, water=EXCLUDED.water,
                meter_rent=EXCLUDED.meter_rent, sewer=EXCLUDED.sewer, sanitation_levy=EXCLUDED.sanitation_levy, others=EXCLUDED.others,
                total_bill=EXCLUDED.total_bill, closing_bal=EXCLUDED.closing_bal, closing_rdg=EXCLUDED.closing_rdg, reading=EXCLUDED.reading,
                water_billed=EXCLUDED.water_billed, origin='SYSTEM'""", {"p": period}).rowcount
        tot = c.execute("SELECT coalesce(sum(water),0) FROM billing_listing WHERE stage='POSTED' AND period=%s AND origin='SYSTEM'", (period,)).fetchone()[0]
        c.execute("""INSERT INTO monthly_loads (dataset, period, rows_loaded, amount_total, status, notes) VALUES ('listing', %s, %s, %s, 'SYSTEM',
                     'written by the bill run') ON CONFLICT (dataset, period) DO UPDATE SET rows_loaded=EXCLUDED.rows_loaded,
                     amount_total=EXCLUDED.amount_total, status=CASE WHEN monthly_loads.upload_id IS NULL THEN 'SYSTEM' ELSE monthly_loads.status END,
                     loaded_at=now()""", (period, n, tot))
    return n


def refresh_history(periods: list) -> int:
    """After a billing-listing file: its readings become the accounts' reading history (the system's own months stay)."""
    if not periods:
        return 0
    return db.execute("""
        INSERT INTO cis_history (acc_no, period, prev_rdg, cur_rdg, consumption, kind, source)
        SELECT DISTINCT ON (acc_no, period) acc_no, period, prev_rdg, cur_rdg, coalesce(water_billed, consp),
               CASE WHEN upper(trim(reading)) = 'ACTUAL' THEN 'ACTUAL'
                    WHEN upper(trim(reading)) IN ('ESTIMATE', 'AVERAGE') THEN 'ESTIMATE'
                    WHEN coalesce(water_billed, consp, 0) = 0 THEN 'NONE' ELSE 'ESTIMATE' END, 'LISTING'
        FROM billing_listing WHERE stage='POSTED' AND origin='FILE' AND period = ANY(%s)
        ORDER BY acc_no, period
        ON CONFLICT (acc_no, period) DO UPDATE SET prev_rdg=EXCLUDED.prev_rdg, cur_rdg=EXCLUDED.cur_rdg, consumption=EXCLUDED.consumption,
            kind=EXCLUDED.kind, source='LISTING' WHERE cis_history.source <> 'CIS'""", (list(periods),))


def after_load(ftype: str, upload_id: int, periods: list) -> list[str]:
    """Everything a loaded file feeds, beyond its own table. Returns notes for the upload's message."""
    notes = []
    if ftype == "listing":
        n = refresh_history(periods)
        notes.append(f"{n:,} account-month(s) added to reading history")
        unknown = db.fetch_one("""SELECT count(DISTINCT acc_no) n FROM billing_listing l WHERE upload_id=%s
                                  AND NOT EXISTS (SELECT 1 FROM cis_accounts a WHERE a.acc_no=l.acc_no)""", (upload_id,))["n"]
        if unknown:
            notes.append(f"{unknown:,} account(s) in the file are not in the customer register yet")
    if ftype in ("collections", "sales", "adjustments"):
        table = {"collections": "collections", "sales": "sales", "adjustments": "adjustments"}[ftype]
        unknown = db.fetch_one(f"""SELECT count(DISTINCT acc_no) n FROM {table} t WHERE upload_id=%s AND acc_no IS NOT NULL
                                   AND NOT EXISTS (SELECT 1 FROM cis_accounts a WHERE a.acc_no=t.acc_no)""", (upload_id,))["n"]
        if unknown:
            notes.append(f"{unknown:,} account(s) not in the customer register (kept for analysis)")
    if ftype == "collections":
        try:                                   # the collections engine re-scores accounts whose payments arrived by file
            from . import collections as CO
            accs = [r["acc_no"] for r in db.fetch_all("""SELECT DISTINCT c.acc_no FROM collections c JOIN cis_accounts a USING (acc_no)
                                                         WHERE c.upload_id=%s""", (upload_id,))]
            if accs:
                CO.refresh(accs)
                notes.append(f"collections cases refreshed for {len(accs):,} account(s)")
        except Exception:  # noqa: BLE001
            pass
    return notes


# ------------------------------------------------------------------------------------------------ unified lists
def receipts(q: str = "", acc_no: str = "", date_from: str = "", date_to: str = "", origin: str = "", limit: int = 300) -> list:
    """Receipts from both origins, newest first: system receipts as recorded, uploaded receipts one row per receipt number."""
    out = []
    if not (q or acc_no or date_from or date_to):      # unfiltered: the latest month of uploaded receipts, not the whole history
        last = db.fetch_one("SELECT max(rcpt_date) d FROM collections WHERE origin='FILE'")["d"]
        if last:
            date_from = (last.replace(day=1)).isoformat()
    w, a = ["TRUE"], []
    if acc_no:
        w.append("acc_no=%s"); a.append(acc_no)
    if date_from:
        w.append("{d} >= %s"); a.append(date.fromisoformat(date_from))
    if date_to:
        w.append("{d} <= %s"); a.append(date.fromisoformat(date_to))
    if q:
        w.append("({code} ILIKE %s OR reference ILIKE %s OR acc_no ILIKE %s)"); a += [f"%{q}%"] * 3
    where = " AND ".join(w)
    if origin in ("", "SYSTEM"):
        out += plain(db.fetch_all(f"""SELECT 'SYSTEM' origin, receipt_no ref, reference, acc_no, paid_at::date date, amount, method, status,
                                             received_by, NULL::int upload_id FROM cis_payments
                                      WHERE {where.format(d='paid_at::date', code='receipt_no')} ORDER BY paid_at DESC LIMIT %s""", (*a, limit)))
    if origin in ("", "FILE"):
        out += plain(db.fetch_all(f"""SELECT 'FILE' origin, rcpt_code ref, max(reference) reference, acc_no, max(rcpt_date) date, sum(amount) amount,
                                             CASE WHEN max(reference) ~ '{MPESA_RE}' THEN 'MPESA' WHEN max(reference) ~ '^[0-9]{{6,}}$' THEN 'BANK' ELSE 'OTHER' END method,
                                             'POSTED' status, NULL received_by, max(upload_id) upload_id,
                                             string_agg(bill_type || ' ' || amount::text, ', ' ORDER BY bill_type) split
                                      FROM collections WHERE origin='FILE' AND {where.format(d='rcpt_date', code='rcpt_code')}
                                      GROUP BY rcpt_code, acc_no ORDER BY max(rcpt_date) DESC LIMIT %s""", (*a, limit)))
    out.sort(key=lambda r: str(r["date"] or ""), reverse=True)
    return out[:limit]


def invoices(q: str = "", acc_no: str = "", period: str = "", origin: str = "", limit: int = 300) -> list:
    """Invoices from both origins. Uploaded invoices are the sales report's lines, one row per invoice number."""
    out = []
    if not (q or acc_no or period) and origin == "FILE":
        last = db.fetch_one("SELECT max(period) p FROM sales WHERE origin='FILE'")["p"]
        period = last.isoformat() if last else ""
    w, a = ["TRUE"], []
    if acc_no:
        w.append("acc_no=%s"); a.append(acc_no)
    if period:
        w.append("period=%s"); a.append(date.fromisoformat(period[:10]))
    if q:
        w.append("({code} ILIKE %s OR acc_no ILIKE %s)"); a += [f"%{q}%"] * 2
    where = " AND ".join(w)
    if origin in ("", "SYSTEM"):
        out += plain(db.fetch_all(f"""SELECT 'SYSTEM' origin, invoice_no ref, acc_no, inv_date date, period, amount, status, kind, NULL::int upload_id
                                      FROM cis_invoices WHERE {where.format(code='invoice_no')} ORDER BY inv_date DESC, id DESC LIMIT %s""", (*a, limit)))
    if origin in ("", "FILE"):
        out += plain(db.fetch_all(f"""SELECT 'FILE' origin, invoice_code ref, acc_no, max(invo_date) date, max(period) period, sum(amount) amount,
                                             'ISSUED' status, NULL kind, max(upload_id) upload_id,
                                             string_agg(bill_type || ' ' || amount::text, ', ' ORDER BY bill_type) items, max(account_name) name
                                      FROM sales WHERE origin='FILE' AND {where.format(code='invoice_code')}
                                      GROUP BY invoice_code, acc_no ORDER BY max(invo_date) DESC NULLS LAST LIMIT %s""", (*a, limit)))
    out.sort(key=lambda r: str(r["date"] or ""), reverse=True)
    return out[:limit]


def transactions(acc_no: str) -> dict:
    """Every money movement on the account since its opening date, both origins, with a running balance. The closing balance equals
    common.balances() — the statement, the ledger, the portal and the collections engine all read the same rows."""
    a = db.fetch_one("SELECT opening_balance, opening_date FROM cis_accounts WHERE acc_no=%s", (acc_no,)) or {}
    od = a.get("opening_date") or date(1900, 1, 1)
    rows = []
    for r in db.fetch_all("""SELECT inv_date d, invoice_no ref, kind, period, amount, status FROM cis_invoices
                             WHERE acc_no=%s AND status <> 'CANCELLED'""", (acc_no,)):
        rows.append({"date": r["d"], "kind": "INVOICE", "ref": r["ref"], "origin": "SYSTEM", "debit": float(r["amount"]), "credit": 0.0,
                     "text": f"Bill {r['period']:%b %Y}" if r["kind"] == "PERIODIC" and r["period"] else "Invoice"})
    for r in db.fetch_all("""SELECT invoice_code ref, max(invo_date) d, max(period) p, sum(amount) amt, string_agg(DISTINCT bill_type, ', ') bt FROM sales
                             WHERE acc_no=%s AND origin='FILE' AND period >= date_trunc('month', %s::date)
                               AND invoice_code NOT IN (SELECT invoice_no FROM cis_invoices) GROUP BY 1""", (acc_no, od)):
        rows.append({"date": r["d"] or r["p"], "kind": "INVOICE", "ref": r["ref"], "origin": "FILE", "debit": float(r["amt"] or 0), "credit": 0.0,
                     "text": f"Invoice ({r['bt']}) · uploaded"})
    for r in db.fetch_all("""SELECT paid_at::date d, receipt_no ref, amount, method, status, reversal_reason FROM cis_payments
                             WHERE acc_no=%s AND status IN ('POSTED','REVERSED')""", (acc_no,)):
        rows.append({"date": r["d"], "kind": "RECEIPT", "ref": r["ref"], "origin": "SYSTEM", "debit": 0.0, "credit": float(r["amount"]),
                     "text": f"Payment ({(r['method'] or '').lower()})"})
        if r["status"] == "REVERSED":
            rows.append({"date": r["d"], "kind": "REVERSAL", "ref": r["ref"], "origin": "SYSTEM", "debit": float(r["amount"]), "credit": 0.0,
                         "text": f"Receipt reversed{': ' + r['reversal_reason'] if r['reversal_reason'] else ''}"})
    for r in db.fetch_all("""SELECT rcpt_code ref, min(rcpt_date) d, sum(amount) amt, max(reference) reference FROM collections c
                             WHERE acc_no=%s AND origin='FILE' AND rcpt_date >= %s
                               AND coalesce(reference,'') NOT IN (SELECT reference FROM cis_payments WHERE status='POSTED' AND reference IS NOT NULL)
                               AND coalesce(rcpt_code,'') NOT IN (SELECT reference FROM cis_payments WHERE status='POSTED' AND reference IS NOT NULL)
                             GROUP BY 1""", (acc_no, od)):
        rows.append({"date": r["d"], "kind": "RECEIPT", "ref": r["ref"], "origin": "FILE", "debit": 0.0, "credit": float(r["amt"] or 0),
                     "text": f"Payment {r['reference'] or ''} · uploaded".strip()})
    for r in db.fetch_all("""SELECT coalesce(adj_date, period) d, coalesce(adj_no, 'ADJ-' || id) ref, adj_type, amount, particulars, source
                             FROM adjustments WHERE acc_no=%s AND period >= date_trunc('month', %s::date)""", (acc_no, od)):
        amt = float(r["amount"] or 0)
        rows.append({"date": r["d"], "kind": "ADJUSTMENT", "ref": r["ref"], "origin": "SYSTEM" if r["source"] == "CIS" else "FILE",
                     "debit": max(amt, 0.0), "credit": max(-amt, 0.0), "text": f"{(r['adj_type'] or 'Adjustment').title()}: {r['particulars'] or ''}".strip(": ")})
    rows.sort(key=lambda x: (str(x["date"] or ""), {"INVOICE": 0, "ADJUSTMENT": 1, "RECEIPT": 2, "REVERSAL": 3}[x["kind"]]))
    run = float(a.get("opening_balance") or 0)
    for x in rows:
        run += x["debit"] - x["credit"]
        x["balance"] = round(run, 2)
    return plain({"opening_balance": float(a.get("opening_balance") or 0), "opening_date": od, "rows": rows, "closing_balance": round(run, 2)})


# ------------------------------------------------------------------------------------------------ where the data comes from
def coverage(months: int = 18) -> list:
    """Per month: rows from files and from the system, for readings/listing, invoices, receipts and adjustments."""
    q = """SELECT period, {o} origin, count(*) n, sum({amt}) amt FROM {t} WHERE period >= (date_trunc('month', current_date) - %s * interval '1 month')
           {extra} GROUP BY 1, 2"""
    out: dict = {}
    for key, t, o, amt, extra in (("listing", "billing_listing", "origin", "total_bill", "AND stage='POSTED'"),
                                  ("invoices", "sales", "origin", "amount", ""),
                                  ("receipts", "collections", "origin", "amount", ""),
                                  ("adjustments", "adjustments", "CASE WHEN source='CIS' THEN 'SYSTEM' ELSE 'FILE' END", "amount", "")):
        for r in db.fetch_all(q.format(o=o, amt=amt, t=t, extra=extra), (months,)):
            m = out.setdefault(r["period"], {"period": r["period"]})
            m[f"{key}_{r['origin'].lower()}"] = int(r["n"])
            m[f"{key}_{r['origin'].lower()}_amt"] = float(r["amt"] or 0)
    for r in db.fetch_all("""SELECT period, count(*) n FROM cis_readings WHERE period >= (date_trunc('month', current_date) - %s * interval '1 month')
                             AND status <> 'SUPERSEDED' GROUP BY 1""", (months,)):
        out.setdefault(r["period"], {"period": r["period"]})["readings_system"] = int(r["n"])
    return plain(sorted(out.values(), key=lambda m: m["period"], reverse=True))


# ------------------------------------------------------------------------------------------------ templates
TEMPLATES = {
    "listing": ("Billing listing (history of readings and monthly bills)",
                ["MONTH", "ACC NO", "CUSTOMER NAME", "ZONE", "ROUTE", "CATEGORY", "ACC STATUS", "SERVICE", "METER NO", "MOBILE", "PREV RDG",
                 "CUR RDG", "CONSP", "READING", "DATE", "OPENING BAL", "WATER", "METER RENT", "SEWER", "SANITATION LEVY", "OTHERS", "TOTAL BILL",
                 "CLOSING BAL"],
                [["2026-09-01", "10100276", "JANE WANJIKU", "LAKEVIEW", "LV01", "DOMESTIC", "ON", "WATER_AND_SEWER", "M123456", "0722000111",
                  1203, 1215, 12, "ACTUAL", "2026-09-24", 450, 1020, 0, 765, 51, 0, 1836, 2286]],
                "One row per account per month. MONTH is the billing month (any day of it). READING is ACTUAL or ESTIMATE."),
    "sales": ("Invoices (sales report)",
              ["INVO CODE", "INVO DATE", "ACCOUNT NUMBER", "ACCOUNT NAME", "BILL TYPE", "INVO AMOUNT", "INVO BALANCE", "STATUS", "CATEGORY", "ZONE",
               "ROUTE", "SCHEME", "SERVICE TYPE", "USERNAME"],
              [["BILL204511", "2026-09-30", "10100276", "JANE WANJIKU", "Water Bill", 1020, 0, "ON", "DOMESTIC", "LAKEVIEW", "LV01", "NAIVASHA",
                "WATER_AND_SEWER", "billing"],
               ["BILL204511", "2026-09-30", "10100276", "JANE WANJIKU", "Sewer Bill", 765, 0, "ON", "DOMESTIC", "LAKEVIEW", "LV01", "NAIVASHA",
                "WATER_AND_SEWER", "billing"]],
              "One row per invoice and bill type (Water Bill, Sewer Bill, Sanitation Levy, Meter Rent, Deposit ...). The month is the invoice date's."),
    "collections": ("Receipts (collections report)",
                    ["RCPT CODE", "RCPT DATE", "REFERENCE", "ACCOUNT", "ACCOUNT NAME", "BILL TYPE", "AMOUNT", "CATEGORY"],
                    [["RCPT801624", "2026-09-27", "UDRIC2E565", "10100276", "JANE WANJIKU", "Water Bill", 1500, "DOMESTIC"],
                     ["RCPT801624", "2026-09-27", "UDRIC2E565", "10100276", "JANE WANJIKU", "Sewer Bill", 786, "DOMESTIC"]],
                    "One row per receipt and bill type it paid. REFERENCE is the M-Pesa code or bank reference: it is how the receipt is matched "
                    "to the bank / M-Pesa statement and to receipts taken in the system."),
    "adjustments": ("Adjustments (credit and debit notes)",
                    ["ACC #", "OLD ACC#", "NAME", "DATE", "TYP", "AMOUNT", "PARTICULARS", "REQUESTED", "APPROVER 1", "APPROVER 2", "DATE (2ND)",
                     "ZONE", "ROUTE", "CATEGORY", "SCHEME", "SERVICE TYPE", "MONTH"],
                    [["10100276", "", "JANE WANJIKU", "2026-09-12", "CREDIT", -500, "Leak allowance", "alice", "carol", "faith", "2026-09-13",
                      "LAKEVIEW", "LV01", "DOMESTIC", "NAIVASHA", "WATER_AND_SEWER", "2026-09-01"]],
                    "Credit notes are negative amounts, debit notes positive."),
}


def template(kind: str) -> tuple[bytes, str]:
    import xlsxwriter
    if kind not in TEMPLATES:
        raise ValueError(kind)
    title, cols, sample, note = TEMPLATES[kind]
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    hd = wb.add_format({"bold": True, "bg_color": "#13294B", "font_color": "#FFFFFF", "border": 1})
    ws = wb.add_worksheet("Data")
    for i, c in enumerate(cols):
        ws.write(0, i, c, hd)
        ws.set_column(i, i, max(12, len(c) + 2))
    for r, row in enumerate(sample, 1):
        for i, v in enumerate(row):
            ws.write(r, i, v)
    ws.freeze_panes(1, 0)
    info = wb.add_worksheet("How to fill")
    info.set_column(0, 0, 110)
    for i, line in enumerate([title, "", note, "", "Keep the column headings exactly as they are; extra columns are ignored.",
                              "Delete the example row(s) before uploading. Dates as YYYY-MM-DD (or the date format of your old system).",
                              "Upload from the screen the data belongs to, or from Data → Upload data. Loading a month again replaces that month's",
                              "uploaded rows only; receipts, invoices and readings recorded in the system are never overwritten."]):
        info.write(i, 0, line, wb.add_format({"bold": True}) if i == 0 else None)
    wb.close()
    return buf.getvalue(), f"template_{kind}.xlsx"
