"""Ageing at any date (by days past due and by financial year), statements, and one debtor's whole position."""
from __future__ import annotations

import io
from datetime import date, timedelta

from .. import config, db
from ..perf import periods
from . import common as C
from . import debtors as D

BUCKETS = (("current", "Not yet due"), ("d30", "1–30 days"), ("d60", "31–60"), ("d90", "61–90"), ("d180", "91–180"), ("d365", "181–365"), ("over1y", "Over a year"))


def _bucket(days: int) -> str:
    return ("current" if days <= 0 else "d30" if days <= 30 else "d60" if days <= 60 else "d90" if days <= 90 else "d180" if days <= 180
            else "d365" if days <= 365 else "over1y")


def open_items(as_at: date, debtor_id: int | None = None, kind: str = "") -> list[dict]:
    """Every invoice as it stood on the day: issued on or before it, less what was received or credited on or before it."""
    return db.fetch_all("""
        SELECT i.id, i.inv_no, i.kind, i.inv_date, i.due_date, i.fy, i.reference, i.description, i.total, x.id debtor_id, x.code, x.name, x.kind debtor_kind,
               i.total - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.invoice_id=i.id AND a.status='ACTIVE' AND a.alloc_date <= %(d)s), 0) owed
        FROM ar_invoices i JOIN ar_debtors x ON x.id=i.debtor_id
        WHERE i.kind <> 'CREDIT_NOTE' AND i.status IN ('APPROVED','PARTLY_PAID','PAID') AND i.inv_date <= %(d)s
          AND (%(x)s::int IS NULL OR i.debtor_id=%(x)s) AND (%(k)s='' OR x.kind=%(k)s)
          AND i.total - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.invoice_id=i.id AND a.status='ACTIVE' AND a.alloc_date <= %(d)s), 0) > 0.004
        ORDER BY i.due_date, i.id""", {"d": as_at, "x": debtor_id, "k": kind})


def on_account(as_at: date, debtor_id: int | None = None) -> dict:
    """Receipts and credit notes not yet used against an invoice, per debtor, at the date."""
    rows = db.fetch_all("""
        SELECT debtor_id, sum(remaining) s FROM (
          SELECT r.debtor_id, r.amount - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.receipt_id=r.id AND a.status='ACTIVE' AND a.alloc_date <= %(d)s),0) remaining
          FROM ar_receipts r WHERE r.status='POSTED' AND r.receipt_date <= %(d)s
          UNION ALL
          SELECT c.debtor_id, c.total - coalesce((SELECT sum(amount) FROM ar_allocations a WHERE a.credit_id=c.id AND a.status='ACTIVE' AND a.alloc_date <= %(d)s),0)
          FROM ar_invoices c WHERE c.kind='CREDIT_NOTE' AND c.status IN ('APPROVED','PAID','PARTLY_PAID') AND c.inv_date <= %(d)s) z
        WHERE (%(x)s::int IS NULL OR debtor_id=%(x)s) GROUP BY debtor_id""", {"d": as_at, "x": debtor_id})
    return {r["debtor_id"]: C.d(r["s"]) for r in rows if C.d(r["s"])}


def advances_at(as_at: date, debtor_id: int | None = None) -> dict:
    rows = db.fetch_all("""SELECT a.debtor_id, sum(a.principal - coalesce((SELECT sum(principal) FROM ar_recoveries r WHERE r.advance_id=a.id AND r.created_at::date <= %(d)s),0)) s
                           FROM ar_advances a WHERE a.status IN ('RECOVERING','CLEARED') AND a.decided_at::date <= %(d)s AND (%(x)s::int IS NULL OR a.debtor_id=%(x)s)
                           GROUP BY a.debtor_id""", {"d": as_at, "x": debtor_id})
    return {r["debtor_id"]: C.d(r["s"]) for r in rows if C.d(r["s"])}


def ageing(as_at: date | None = None, kind: str = "", debtor_id: int | None = None) -> dict:
    as_at = as_at or date.today()
    items = open_items(as_at, debtor_id, kind)
    acct = on_account(as_at, debtor_id)
    adv = advances_at(as_at, debtor_id)
    fys = sorted({i["fy"] for i in items})
    rows: dict = {}
    for i in items:
        days = (as_at - i["due_date"]).days
        b = _bucket(days)
        r = rows.setdefault(i["debtor_id"], {"debtor_id": i["debtor_id"], "code": i["code"], "name": i["name"], "kind": i["debtor_kind"],
                                             **{k: C.d(0) for k, _ in BUCKETS}, "by_fy": {}, "invoices": 0, "advances": C.d(0), "on_account": C.d(0)})
        r[b] += C.d(i["owed"])
        r["by_fy"][i["fy"]] = r["by_fy"].get(i["fy"], C.d(0)) + C.d(i["owed"])
        r["invoices"] += 1
    for did, v in list(acct.items()) + [(k, None) for k in adv]:
        if did not in rows:
            x = D.get(did)
            if kind and x["kind"] != kind:
                continue
            rows[did] = {"debtor_id": did, "code": x["code"], "name": x["name"], "kind": x["kind"], **{k: C.d(0) for k, _ in BUCKETS}, "by_fy": {}, "invoices": 0,
                         "advances": C.d(0), "on_account": C.d(0)}
    for did, v in acct.items():
        if did in rows:
            rows[did]["on_account"] = -v
    for did, v in adv.items():
        if did in rows:
            rows[did]["advances"] = v
    for r in rows.values():
        r["total"] = sum((r[k] for k, _ in BUCKETS), C.d(0)) + r["on_account"] + r["advances"]
        r["overdue"] = sum((r[k] for k, _ in BUCKETS if k != "current"), C.d(0))
    out = sorted(rows.values(), key=lambda r: -r["total"])
    tot = {k: sum((r[k] for r in out), C.d(0)) for k, _ in BUCKETS + (("on_account", ""), ("advances", ""), ("total", ""), ("overdue", ""))}
    tot["by_fy"] = {fy: sum((r["by_fy"].get(fy, C.d(0)) for r in out), C.d(0)) for fy in fys}
    return {"as_at": as_at, "buckets": BUCKETS, "fys": fys, "fy_labels": {fy: periods.fy_label(fy) for fy in fys}, "debtors": out, "total": tot}


def position(did: int, as_at: date | None = None) -> dict:
    """One debtor in one click: what is owed, invoice by invoice, by age and by financial year."""
    as_at = as_at or date.today()
    x = D.get(did)
    items = open_items(as_at, did)
    for i in items:
        i["days"] = (as_at - i["due_date"]).days
        i["bucket"] = _bucket(i["days"])
        i["fy_label"] = periods.fy_label(i["fy"])
    a = ageing(as_at, debtor_id=did)
    from . import advances as AD
    return {"debtor": x, "as_at": as_at, "items": items, "ageing": a["debtors"][0] if a["debtors"] else None, "buckets": a["buckets"],
            "fy_labels": a["fy_labels"], "advances": AD.listing("", did) if x["kind"] == "STAFF" else [], "statement": statement(did, None, as_at)}


def statement(did: int, d0: date | None = None, d1: date | None = None) -> dict:
    d1 = d1 or date.today()
    d0 = d0 or d1 - timedelta(days=365)
    rows = db.fetch_all("""
        SELECT inv_date d, CASE kind WHEN 'INVOICE' THEN 'Invoice' WHEN 'INTEREST' THEN 'Interest' ELSE 'Credit note' END what, inv_no ref, coalesce(reference, description) detail,
               CASE kind WHEN 'CREDIT_NOTE' THEN -total ELSE total END amount FROM ar_invoices WHERE debtor_id=%(x)s AND status IN ('APPROVED','PARTLY_PAID','PAID') AND inv_date <= %(d1)s
        UNION ALL SELECT receipt_date, 'Receipt', receipt_no, ref, -amount FROM ar_receipts WHERE debtor_id=%(x)s AND receipt_date <= %(d1)s AND (status='POSTED' OR reversed_at::date > %(d1)s)
        UNION ALL SELECT reversed_at::date, 'Receipt reversed', receipt_no, reverse_reason, amount FROM ar_receipts WHERE debtor_id=%(x)s AND status='REVERSED' AND reversed_at::date <= %(d1)s
        UNION ALL SELECT decided_at::date, initcap(kind::text), adv_no, purpose, principal FROM ar_advances WHERE debtor_id=%(x)s AND status IN ('RECOVERING','CLEARED') AND decided_at::date <= %(d1)s
        UNION ALL SELECT r.created_at::date, 'Recovered (' || lower(r.source) || ')', a.adv_no, to_char(r.month, 'Mon YYYY'), -r.principal FROM ar_recoveries r
                  JOIN ar_advances a ON a.id=r.advance_id WHERE a.debtor_id=%(x)s AND r.created_at::date <= %(d1)s
        ORDER BY 1, 3""", {"x": did, "d1": d1})
    opening = sum((C.d(r["amount"]) for r in rows if r["d"] < d0), C.d(0))
    bal, out = opening, []
    for r in rows:
        if r["d"] < d0:
            continue
        bal += C.d(r["amount"])
        out.append({**r, "balance": bal})
    return {"from": d0, "to": d1, "opening": opening, "lines": out, "closing": bal}


def statement_pdf(did: int, as_at: date | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    p = position(did, as_at)
    x, st = p["debtor"], p["statement"]
    ss = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm, title=f"Statement {x['code']}", invariant=1)
    co = config.COMPANY
    rows = [["Date", "", "Reference", "Details", "Amount", "Balance"], ["", "Opening balance", "", "", "", f"{st['opening']:,.2f}"]]
    rows += [[str(r["d"]), r["what"], r["ref"], (r["detail"] or "")[:40], f"{C.d(r['amount']):,.2f}", f"{r['balance']:,.2f}"] for r in st["lines"]]
    t = Table(rows, colWidths=[20 * mm, 28 * mm, 30 * mm, 50 * mm, 25 * mm, 25 * mm], repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("ALIGN", (4, 0), (5, -1), "RIGHT"), ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]))
    ag = p["ageing"] or {}
    age = Table([[l for _, l in p["buckets"]], [f"{C.d(ag.get(k, 0)):,.0f}" for k, _ in p["buckets"]]])
    age.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("ALIGN", (0, 0), (-1, -1), "RIGHT"), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey)]))
    story = [Paragraph(co.get("name") or "", ss["Title"]), Paragraph(f"Statement of account — {x['name']} ({x['code']})", ss["Heading2"]),
             Paragraph(f"{st['from']:%d %b %Y} to {st['to']:%d %b %Y}", ss["Normal"]), Spacer(1, 4 * mm), t, Spacer(1, 4 * mm),
             Paragraph(f"<b>Balance due: KES {st['closing']:,.2f}</b>", ss["Normal"]), Spacer(1, 3 * mm), age]
    doc.build(story)
    return buf.getvalue()
