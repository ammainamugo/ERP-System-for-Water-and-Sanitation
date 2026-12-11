"""Reconciliations: the statement and the cash book agree, or every item that makes them differ is listed. Signed off by a second
person; the signed statement is filed in the document library and the matches inside it are locked.

    balance per statement
  + money in the cash book not yet on the statement        (deposits in transit)
  − money out of the cash book not yet on the statement    (unpresented payments)
  − money in on the statement not yet in the cash book     (to be receipted / explained)
  + money out on the statement not yet in the cash book    (charges and the like, to be explained)
  = balance per cash book                                   difference: zero, or the reconciliation cannot be signed off silently

An item is open at a date when it is dated on or before it and is not matched, or is matched only by something dated after it.
Petty cash is reconciled against a cash count (notes and coins, with a witness) instead of a statement.
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from ..approvals import service as S
from . import accounts as A

ZERO = A._d(0)


def _open_lines(aid: int, as_at: date, since: date) -> list[dict]:
    return db.fetch_all("""
        SELECT l.id, l.book_date, l.amount, l.ref, l.details, l.payer, l.status FROM cash_lines l
        WHERE l.account_id=%(a)s AND l.book_date BETWEEN %(s)s AND %(d)s AND l.status <> 'IGNORED'
          AND (l.status='UNMATCHED' OR NOT EXISTS (
                SELECT 1 FROM cash_matches m JOIN cash_book b ON b.id=m.entry_id
                WHERE m.line_id=l.id AND m.undone_at IS NULL AND b.entry_date <= %(d)s))
        ORDER BY l.book_date, l.id""", {"a": aid, "s": since, "d": as_at})


def _open_entries(aid: int, as_at: date, since: date) -> list[dict]:
    return db.fetch_all("""
        SELECT b.id, b.entry_no, b.entry_date, b.amount, b.kind, b.ref, b.description, b.counterparty FROM cash_book b
        WHERE b.account_id=%(a)s AND b.entry_date BETWEEN %(s)s AND %(d)s AND b.status='ACTIVE'
          AND (NOT b.matched OR NOT EXISTS (
                SELECT 1 FROM cash_matches m WHERE m.entry_id=b.id AND m.undone_at IS NULL AND (
                    (m.line_id IS NOT NULL AND (SELECT book_date FROM cash_lines WHERE id=m.line_id) <= %(d)s)
                 OR (m.line_id IS NULL AND NOT EXISTS (SELECT 1 FROM cash_matches m2 JOIN cash_book b2 ON b2.id=m2.entry_id
                                                       WHERE m2.grp=m.grp AND m2.entry_id <> b.id AND b2.entry_date > %(d)s)))))
        ORDER BY b.entry_date, b.id""", {"a": aid, "s": since, "d": as_at})


def statement(aid: int, as_at: date | None = None) -> dict:
    """The reconciliation of one account at a date, worked out now."""
    a = A.get(aid)
    as_at = as_at or date.today()
    book = A.book_balance(aid, as_at)
    since = a["opening_date"]
    entries = _open_entries(aid, as_at, since)
    ein = [e for e in entries if e["amount"] > 0]
    eout = [e for e in entries if e["amount"] < 0]
    out = {"account": {k: a[k] for k in ("id", "code", "name", "kind", "bank", "account_no", "gl_account_no", "currency")}, "as_at": as_at,
           "book_balance": book}
    g = A.gl_check(aid, as_at)
    out.update(gl_balance=g["gl_balance"], gl_movement=g["gl_movement"], book_movement=g["book_movement"], gl_difference=g["difference"])
    if a["kind"] == "PETTY_CASH":
        cnt = db.fetch_one("""SELECT * FROM cash_counts WHERE account_id=%s AND counted_at::date <= %s ORDER BY counted_at DESC LIMIT 1""", (aid, as_at))
        counted = A._d(cnt["total"]) if cnt else None
        out.update(kind="COUNT", count=cnt, statement_balance=counted, open_lines=[], lines_in=ZERO, lines_out=ZERO,
                   deposits_in_transit=sum((A._d(e["amount"]) for e in ein), ZERO), unpresented=sum((A._d(e["amount"]) for e in eout), ZERO),
                   open_entries=entries, bank_reported=None, statement_gap=None)
        out["difference"] = (counted - book) if counted is not None else None
        out["warnings"] = [] if cnt else ["No cash count on or before this date: count the cash first"]
        return out
    sb = A.statement_balance(aid, as_at)
    lines = _open_lines(aid, as_at, since)
    lin = sum((A._d(l["amount"]) for l in lines if l["amount"] > 0), ZERO)
    lout = sum((A._d(l["amount"]) for l in lines if l["amount"] < 0), ZERO)
    dit = sum((A._d(e["amount"]) for e in ein), ZERO)
    unp = sum((A._d(e["amount"]) for e in eout), ZERO)
    adjusted = sb["balance"] + dit + unp - lin - lout
    out.update(kind="STATEMENT", statement_balance=sb["balance"], bank_reported=sb["bank_reported"], statement_gap=sb["gap"], last_line=sb["last_line"],
               deposits_in_transit=dit, unpresented=unp, lines_in=lin, lines_out=lout, adjusted=adjusted, difference=book - adjusted,
               open_entries=entries, open_lines=lines)
    w = []
    if sb["gap"]:
        w.append(f"The bank's own balance on the last line ({sb['bank_reported']:,.2f}) differs from the lines imported by {sb['gap']:,.2f}: "
                 "a statement may be missing")
    if not sb["last_line"] or sb["last_line"] < as_at:
        w.append(f"Statement lines are held only to {sb['last_line'] or 'no date'}: import the statement up to {as_at}")
    if out["gl_difference"]:
        w.append(f"Since {a['opening_date']:%d %b %Y} the ledger account {a['gl_account_no']} moved {out['gl_movement']:,.2f} and the cash book "
                 f"{out['book_movement']:,.2f}: something reached one without the other (a journal straight to the bank account?)")
    out["warnings"] = w
    return out


def count(aid: int, body: dict, by) -> dict:
    """Count the petty cash: notes and coins, with a witness."""
    by = A.user(by)
    a = A.get(aid)
    if a["kind"] != "PETTY_CASH":
        raise HTTPException(400, "Only petty cash is counted")
    notes = {str(k): v for k, v in (body.get("notes") or {}).items() if v not in (None, "", 0)}
    total = ZERO
    for k, v in notes.items():
        if k == "coins":
            total += A._d(v)
        else:
            try:
                total += A._d(k) * int(v)
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k}: give the number of notes") from None
    witness = (body.get("witness") or "").strip() or None
    if witness and S.same_person(witness, by):
        raise HTTPException(400, "The witness is someone other than the person counting")
    bb = A.book_balance(aid)
    r = db.fetch_one("""INSERT INTO cash_counts (account_id, notes, total, book_balance, counted_by, witness) VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
                     (aid, json.dumps(notes), total, bb, by, witness))
    r["difference"] = total - bb
    return r


def counts(aid: int) -> list[dict]:
    return db.fetch_all("SELECT *, total - book_balance difference FROM cash_counts WHERE account_id=%s ORDER BY counted_at DESC LIMIT 50", (aid,))


# ------------------------------------------------------------------------------------------------ submit and sign off
def _j(x):
    return json.loads(json.dumps(x, default=str))


def submit(aid: int, as_at: date, note: str | None, by) -> dict:
    by = A.user(by)
    if as_at > date.today():
        raise HTTPException(400, "A reconciliation is at a date that has passed")
    if db.fetch_one("SELECT 1 FROM cash_recons WHERE account_id=%s AND status='SUBMITTED'", (aid,)):
        raise HTTPException(409, "A reconciliation of this account is waiting for sign-off: decide it first")
    last = db.fetch_one("SELECT max(as_at) d FROM cash_recons WHERE account_id=%s AND status='APPROVED'", (aid,))
    if last and last["d"] and as_at <= last["d"]:
        raise HTTPException(409, f"The account is reconciled and signed off to {last['d']:%d %b %Y}: choose a later date")
    st = statement(aid, as_at)
    if st["statement_balance"] is None:
        raise HTTPException(400, "; ".join(st["warnings"]) or "Nothing to reconcile")
    note = (note or "").strip()
    if st["difference"] and len(note) < 10:
        raise HTTPException(400, f"There is an unexplained difference of {st['difference']:,.2f}: explain it in the note (or fix it first)")
    rid = db.fetch_one("""INSERT INTO cash_recons (account_id, as_at, statement_balance, book_balance, unmatched_lines, unmatched_entries, difference, detail,
                          note, prepared_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                       (aid, as_at, st["statement_balance"], st["book_balance"], st["lines_in"] + st["lines_out"],
                        st["deposits_in_transit"] + st["unpresented"], st["difference"] or 0, json.dumps(_j(st)), note or None, by))["id"]
    S.log("cash_recon", rid, "SUBMITTED", by, {"account": st["account"]["code"], "as_at": str(as_at), "difference": str(st["difference"])})
    return get(rid)


def get(rid: int) -> dict:
    r = db.fetch_one("SELECT r.*, a.code account_code, a.name account_name, a.kind FROM cash_recons r JOIN cash_accounts a ON a.id=r.account_id WHERE r.id=%s",
                     (rid,))
    if not r:
        raise HTTPException(404, "Reconciliation not found")
    r["levels_given"] = S.pending("cash_recon", rid)
    r["documents"] = dms.count("CASH_RECON", str(rid))
    return r


def listing(aid: int | None = None, status: str = "") -> list[dict]:
    return db.fetch_all("""SELECT r.id, r.account_id, a.code account_code, r.as_at, r.statement_balance, r.book_balance, r.difference, r.status,
                                  r.prepared_by, r.prepared_at, r.decided_by, r.decided_at FROM cash_recons r JOIN cash_accounts a ON a.id=r.account_id
                           WHERE (%s::int IS NULL OR r.account_id=%s) AND (%s='' OR r.status=%s) ORDER BY r.as_at DESC, r.id DESC LIMIT 200""",
                        (aid, aid, status, status))


def approve(rid: int, by, note: str | None = None) -> dict:
    by = A.user(by)
    r = get(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The reconciliation is {r['status'].lower()}")
    fresh = statement(r["account_id"], r["as_at"])
    if A._d(fresh["difference"] or 0) != A._d(r["difference"]) or A._d(fresh["book_balance"]) != A._d(r["book_balance"]):
        raise HTTPException(409, "The cash book or statement changed since this was prepared: reject it and prepare it again")

    def do():
        db.execute("UPDATE cash_recons SET status='APPROVED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, rid))
        try:
            pdf = render(rid)
            dms.add(pdf, f"reconciliation-{r['account_code']}-{r['as_at']}.pdf", "BANK_RECON", by,
                    title=f"Reconciliation {r['account_code']} at {r['as_at']:%d %b %Y}", links=[("CASH_RECON", str(rid)), ("CASH_ACCOUNT", str(r["account_id"]))],
                    doc_date=r["as_at"])
            dms.lock("CASH_RECON", str(rid))
        except HTTPException:
            pass
        S.log("cash_recon", rid, "APPROVED", by, {"account": r["account_code"], "as_at": str(r["as_at"])})
        return get(rid)
    return S.gated("cash_recon", rid, by, do, note, maker=r["prepared_by"], what="prepared the reconciliation", amount=abs(A._d(r["difference"])))


def reject(rid: int, by, note: str) -> dict:
    by = A.user(by)
    r = get(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The reconciliation is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say what is wrong")
    S.not_same(r["prepared_by"], by, "prepared the reconciliation", "cash_recon", rid)
    db.execute("UPDATE cash_recons SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), rid))
    S.reset("cash_recon", rid, by, "rejected")
    return get(rid)


# ------------------------------------------------------------------------------------------------ the signed statement
def render(rid: int) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    r = get(rid)
    d = r["detail"] if isinstance(r["detail"], dict) else json.loads(r["detail"])
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"Reconciliation {r['account_code']} {r['as_at']}", invariant=1)

    def m(x):
        return f"{float(x or 0):,.2f}"
    acc = d["account"]
    story = [Paragraph(f"{'Cash count' if d['kind'] == 'COUNT' else 'Bank reconciliation'}: {acc['code']} — {acc['name']}", st["Title"]),
             Paragraph(f"{acc.get('bank') or ''} {acc.get('account_no') or ''} · ledger account {acc['gl_account_no']} · as at {r['as_at']:%d %B %Y}",
                       st["Normal"]), Spacer(1, 6 * mm)]
    if d["kind"] == "COUNT":
        rows = [["Cash counted", m(d["statement_balance"])], ["Balance per cash book", m(d["book_balance"])],
                ["Difference (over + / short −)", m(d["difference"])]]
    else:
        rows = [["Balance per statement", m(d["statement_balance"])],
                ["Add: money in, in the cash book, not yet on the statement", m(d["deposits_in_transit"])],
                ["Less: money out, in the cash book, not yet on the statement", m(d["unpresented"])],
                ["Less: money in on the statement, not yet in the cash book", m(-float(d["lines_in"]))],
                ["Add: money out on the statement, not yet in the cash book", m(-float(d["lines_out"]))],
                ["Adjusted balance", m(d["adjusted"])], ["Balance per cash book", m(d["book_balance"])], ["Difference", m(d["difference"])]]
    t = Table(rows, colWidths=[125 * mm, 45 * mm])
    t.setStyle(TableStyle([("ALIGN", (1, 0), (1, -1), "RIGHT"), ("LINEBELOW", (0, -2), (-1, -2), 0.5, colors.grey),
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [t, Spacer(1, 6 * mm)]
    for title, items, key in (("Cash book items not on the statement", d.get("open_entries") or [], "entry"),
                              ("Statement items not in the cash book", d.get("open_lines") or [], "line")):
        if not items:
            continue
        story.append(Paragraph(f"{title} ({len(items)})", st["Heading3"]))
        body = [["Date", "Reference", "Details", "Amount"]]
        for x in items[:400]:
            body.append([str(x.get("entry_date") or x.get("book_date")), (x.get("ref") or x.get("entry_no") or "")[:24],
                         Paragraph(str(x.get("description") or x.get("details") or x.get("counterparty") or "")[:120], st["BodyText"]), m(x["amount"])])
        if len(items) > 400:
            body.append(["", "", f"… and {len(items) - 400} more (on the screen)", ""])
        tb = Table(body, colWidths=[22 * mm, 34 * mm, 84 * mm, 30 * mm], repeatRows=1)
        tb.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("ALIGN", (3, 0), (3, -1), "RIGHT"), ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                                ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [tb, Spacer(1, 4 * mm)]
    if r.get("note"):
        story.append(Paragraph(f"Note: {r['note']}", st["Normal"]))
    story += [Spacer(1, 8 * mm), Paragraph(f"Prepared by {r['prepared_by']} on {r['prepared_at']:%d %b %Y %H:%M}", st["Normal"]),
              Paragraph(f"Signed off by {r['decided_by'] or '—'} on {(r['decided_at'] or datetime.now()):%d %b %Y %H:%M}", st["Normal"])]
    doc.build(story)
    return buf.getvalue()
