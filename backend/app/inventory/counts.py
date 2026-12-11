"""Stock takes with variance approval.

  Start     a count of one store: every item it holds (and any added) with the system quantity kept back from the counters (blind).
            Nothing moves in or out of the store until the count is decided.
  Count     on paper (the count sheet) or on the phone, scanning each bin; an item found that the system does not know is added.
  Submit    every line counted; the variance is valued — a shortage at the cost it would leave at (the method in force), a surplus at
            the last cost — and goes for approval to someone other than the person who submitted it (amount bands apply).
  Approve   the variance is booked: Dr stock count gains and losses, Cr inventory (shortage) or the reverse (surplus); the store opens.
            Sent back, the store is recounted; cancelled, it opens with nothing booked.
"""
from __future__ import annotations

import io
import json
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from . import common as C
from . import ledger as L
from . import valuation as V


def start(body: dict, by) -> dict:
    by = C.user(by)
    st = C.store(body.get("store"))
    if st["counting_id"]:
        raise HTTPException(409, f"{st['code']} is already being counted")
    extra = [str(x).upper() for x in body.get("codes") or []]
    rows = db.fetch_all("""SELECT b.code, b.qty, m.name, m.unit, b.bin FROM inv_balances b JOIN cis_materials m ON m.code=b.code
                           WHERE b.store=%s AND (b.qty > 0 OR b.code = ANY(%s)) ORDER BY b.bin NULLS LAST, b.code""", (st["code"], extra))
    have = {r["code"] for r in rows}
    for code in extra:
        if code not in have:
            m = C.item(code)
            rows.append({"code": m["code"], "qty": 0, "name": m["name"], "unit": m["unit"], "bin": None})
    if not rows:
        raise HTTPException(400, f"{st['code']} holds nothing: add the items to count")
    lines = [{"code": r["code"], "name": r["name"], "unit": r["unit"], "bin": r["bin"], "system": float(r["qty"]), "counted": None} for r in rows]
    with db.connect() as c:
        if c.execute("SELECT counting_id FROM inv_stores WHERE code=%s FOR UPDATE", (st["code"],)).fetchone()[0]:
            raise HTTPException(409, f"{st['code']} is already being counted")
        no = C.number("CNT", c)
        cid = c.execute("INSERT INTO inv_counts (count_no, store, blind, lines, started_by, note) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                        (no, st["code"], bool(body.get("blind", True)), json.dumps(lines), by, (body.get("note") or "").strip() or None)).fetchone()[0]
        c.execute("UPDATE inv_stores SET counting_id=%s WHERE code=%s", (cid, st["code"]))
    return get(cid)


def get(cid, reveal: bool = True) -> dict:
    r = db.fetch_one("SELECT * FROM inv_counts WHERE " + ("id=%s" if str(cid).isdigit() else "count_no=%s"), (int(cid) if str(cid).isdigit() else cid,))
    if not r:
        raise HTTPException(404, "No such stock take")
    if r["blind"] and not reveal and r["status"] == "COUNTING":
        for l in r["lines"]:
            l["system"] = None
    r["counted"] = sum(1 for l in r["lines"] if l["counted"] is not None)
    return r


def counts(status: str = "") -> list[dict]:
    rows = db.fetch_all("SELECT * FROM inv_counts" + (" WHERE status=%s" if status else "") + " ORDER BY id DESC LIMIT 200",
                        (status.upper(),) if status else ())
    for r in rows:
        r["counted"] = sum(1 for l in r["lines"] if l["counted"] is not None)
        r["items"] = len(r["lines"])
        r.pop("lines")
    return rows


def record(cid, body: dict, by) -> dict:
    """Counted quantities: [{code, counted}] (a scan adds 1 with add=true). An item not on the sheet is added (found in the store)."""
    by = C.user(by)
    with db.connect() as c:
        row = c.execute("SELECT status, lines FROM inv_counts WHERE id=%s FOR UPDATE", (int(cid),)).fetchone()
        if not row:
            raise HTTPException(404, "No such stock take")
        if row[0] != "COUNTING":
            raise HTTPException(409, "The count has been submitted")
        lines = row[1]
        idx = {l["code"]: l for l in lines}
        for e in body.get("lines") or []:
            code = str(e.get("code") or "").strip().upper()
            m = C.item(code)
            l = idx.get(m["code"])
            if not l:
                l = {"code": m["code"], "name": m["name"], "unit": m["unit"], "bin": None, "system": 0.0, "counted": None}
                lines.append(l); idx[m["code"]] = l
            n = C.q(e.get("counted") if not e.get("add") else (l["counted"] or 0) + float(e.get("counted") or 1))
            if n < 0:
                raise HTTPException(400, f"{code}: a count is not negative")
            l["counted"], l["by"] = float(n), by
        c.execute("UPDATE inv_counts SET lines=%s WHERE id=%s", (json.dumps(lines), int(cid)))
    return get(cid, reveal=False)


def _value(store: str, lines: list[dict]) -> tuple[list[dict], Decimal, Decimal]:
    """Value the variance as it would be booked now (without booking it)."""
    out, gain, loss = [], Decimal(0), Decimal(0)
    for l in lines:
        b = db.fetch_one("SELECT qty, value FROM inv_balances WHERE store=%s AND code=%s", (store, l["code"])) or {"qty": 0, "value": 0}
        diff = C.q(l["counted"]) - C.q(b["qty"])
        if not diff:
            continue
        if diff < 0:
            if C.method_for(C.today()) == "FIFO":
                lay = [dict(x) for x in db.fetch_all("SELECT qty_left, value_left FROM inv_layers WHERE store=%s AND code=%s AND qty_left > 0 ORDER BY id",
                                                     (store, l["code"]))]
                v, _ = V.take_fifo(lay, -diff)
            else:
                v = V.take_wac(Decimal(b["qty"]), Decimal(b["value"]), -diff)
            loss += v
            out.append({"code": l["code"], "name": l["name"], "system": float(b["qty"]), "counted": l["counted"], "qty": float(diff), "value": float(-v)})
        else:
            m = C.item(l["code"])
            last = db.fetch_one("SELECT unit_cost FROM inv_layers WHERE store=%s AND code=%s ORDER BY id DESC LIMIT 1", (store, l["code"]))
            unit = Decimal(last["unit_cost"]) if last else Decimal(str(m["last_cost"] or m["unit_price"] or 0))
            v = C.d(diff * unit)
            gain += v
            out.append({"code": l["code"], "name": l["name"], "system": float(b["qty"]), "counted": l["counted"], "qty": float(diff), "value": float(v)})
    return out, gain, loss


def submit(cid, body: dict, by) -> dict:
    by = C.user(by)
    r = get(cid)
    if r["status"] != "COUNTING":
        raise HTTPException(409, f"The count is {r['status'].lower()}")
    left = [l["code"] for l in r["lines"] if l["counted"] is None]
    if left:
        raise HTTPException(400, f"{len(left)} line(s) not counted yet: {', '.join(left[:8])}")
    var, gain, loss = _value(r["store"], r["lines"])
    db.execute("""UPDATE inv_counts SET status='SUBMITTED', variance=%s, gain=%s, loss=%s, submitted_by=%s, submitted_at=now(),
                  note=coalesce(%s, note) WHERE id=%s""", (json.dumps(var), gain, loss, by, (body.get("note") or "").strip() or None, r["id"]))
    return get(r["id"])


def approve(cid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(cid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The count is {r['status'].lower()}")

    def do():
        on = C.today()
        inv, var_acc = C.setting("inventory_account"), C.setting("variance_account")
        gain = loss = Decimal(0)
        with db.connect() as c:
            if c.execute("SELECT status FROM inv_counts WHERE id=%s FOR UPDATE", (r["id"],)).fetchone()[0] != "SUBMITTED":
                raise HTTPException(409, "Already decided")
            for l in r["lines"]:
                have, _ = L._balance(c, r["store"], l["code"])
                diff = C.q(l["counted"]) - have
                if diff < 0:
                    cost, _, meth = L.take(c, r["store"], l["code"], -diff, on)
                    L.move(c, r["count_no"], "COUNT", r["store"], l["code"], diff, -cost, on, by, meth, account_no=var_acc, note="count shortage")
                    loss += cost
                elif diff > 0:
                    v = next(Decimal(str(x["value"])) for x in r["variance"] if x["code"] == l["code"])
                    mid = L.move(c, r["count_no"], "COUNT", r["store"], l["code"], diff, v, on, by, None, account_no=var_acc, note="count surplus")
                    meth = L.put(c, r["store"], l["code"], diff, v, on, mid)
                    c.execute("UPDATE inv_moves SET method=%s WHERE id=%s", (meth, mid))
                    gain += v
            pid = L.post(c, r["count_no"], "STOCK_COUNT", on,
                         [{"account_no": var_acc, "debit": loss, "credit": gain, "memo": f"{r['count_no']} stock take {r['store']}"},
                          {"account_no": inv, "debit": gain, "credit": loss, "memo": f"{r['count_no']} variance"}], by,
                         f"{r['count_no']}: stock take of {r['store']} (surplus {gain:,.2f}, shortage {loss:,.2f})")
            c.execute("""UPDATE inv_counts SET status='APPROVED', gain=%s, loss=%s, posting_id=%s, decided_by=%s, decided_at=now() WHERE id=%s""",
                      (gain, loss, pid, by, r["id"]))
            c.execute("UPDATE inv_stores SET counting_id=NULL WHERE code=%s", (r["store"],))
        return get(r["id"])
    amount = Decimal(r["gain"] or 0) + Decimal(r["loss"] or 0)
    return S.gated("inv_count", r["count_no"], by, do, note, maker=r["submitted_by"], what="submitted the count", amount=amount)


def reject(cid, by, note: str) -> dict:
    """Sent back: counted again (the counts are kept for reference; the store stays closed)."""
    by = C.user(by)
    r = get(cid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The count is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say what to recount")
    S.not_same(r["submitted_by"], by, "submitted the count", "inv_count", r["count_no"])
    S.reset("inv_count", r["count_no"], by, "sent back for a recount")
    db.execute("UPDATE inv_counts SET status='COUNTING', variance=NULL, gain=NULL, loss=NULL, note=%s WHERE id=%s",
               (f"Recount asked by {by}: {note.strip()}"[:500], r["id"]))
    return get(r["id"])


def cancel(cid, by, reason: str) -> dict:
    by = C.user(by)
    r = get(cid)
    if r["status"] not in ("COUNTING", "SUBMITTED"):
        raise HTTPException(409, f"The count is {r['status'].lower()}")
    if len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why the count is cancelled")
    with db.connect() as c:
        c.execute("UPDATE inv_counts SET status='CANCELLED', decided_by=%s, decided_at=now(), note=%s WHERE id=%s", (by, reason.strip()[:500], r["id"]))
        c.execute("UPDATE inv_stores SET counting_id=NULL WHERE code=%s AND counting_id=%s", (r["store"], r["id"]))
    return get(r["id"])


def sheet_pdf(cid) -> bytes:
    """The count sheet (blind: no system quantities) or, once submitted, the variance report."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    r = get(cid)
    ss = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm, title=r["count_no"])
    if r["status"] == "COUNTING":
        rows = [["Bin", "Item", "Description", "Unit", "Counted", "By"]] + [[l.get("bin") or "", l["code"], l["name"][:45], l["unit"], "", ""] for l in r["lines"]]
        widths = [18 * mm, 30 * mm, 70 * mm, 14 * mm, 22 * mm, 26 * mm]
        title = f"Stock take {r['count_no']} — count sheet ({r['store']})"
    else:
        rows = [["Item", "Description", "System", "Counted", "Variance", "Value"]] + [
            [v["code"], v["name"][:45], f"{v['system']:g}", f"{v['counted']:g}", f"{v['qty']:+g}", f"{v['value']:,.2f}"] for v in (r["variance"] or [])]
        widths = [30 * mm, 70 * mm, 18 * mm, 18 * mm, 20 * mm, 24 * mm]
        title = f"Stock take {r['count_no']} — variance ({r['store']})"
    t = Table(rows, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
                           ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")])]))
    story = [Paragraph(title, ss["Title"]), Paragraph(f"Started {r['started_at']:%d %b %Y %H:%M} by {r['started_by']}"
                                                     + (f" · surplus KES {Decimal(r['gain'] or 0):,.2f}, shortage KES {Decimal(r['loss'] or 0):,.2f}" if r["variance"] is not None else ""),
                                                     ss["BodyText"]), Spacer(1, 5 * mm), t]
    doc.build(story)
    return buf.getvalue()
