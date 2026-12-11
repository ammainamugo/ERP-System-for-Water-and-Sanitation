"""Goods received against an order, inspected and accepted before they enter the stores ledger.

  The storekeeper records the delivery against an approved order (lines charged to the inventory account, each one a stores
  item; meters with their serials) and names the inspection and acceptance committee (PPADA s.48: at least three, never the
  storekeeper). The goods wait in receiving.
  Each member signs: accept, accept part (the quantity per line) or reject, with a remark. When the last member has signed, what
  every member accepted (the least, line by line) is received in payables — the GRN posts Dr inventory, Cr goods received not
  invoiced — and enters the store as new layers at the order's cost; the meters enter the register under their item and store.
  What was refused is listed for the supplier to collect. The certificate is kept in the document library.
  Payables refuses stores lines received any other way; a GRN reversed in payables takes its stock back out (only while none of it
  has been issued).
"""
from __future__ import annotations

import io
import json
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..cis import ops as CO
from ..dms import core as dms
from ..payables import orders as PO
from . import common as C
from . import ledger as L

dms.record("INV_INSPECTION", "Inspection and acceptance", ("inventory", "view"), path=lambda r: f"/finance/inventory?tab=receiving&i={r}")


def due() -> list[dict]:
    """Orders with stores lines still to arrive."""
    return PO.stock_lines_due(C.setting("inventory_account"))


def create(body: dict, by) -> dict:
    by = C.user(by)
    st = C.store(body.get("store") or C.setting("default_store"))["code"]
    o = PO.get(int(body.get("po_id") or 0))
    if o["status"] not in ("APPROVED", "PARTLY_RECEIVED"):
        raise HTTPException(409, f"{o['po_no']} is {o['status'].lower()}: goods are received only against an approved order")
    inv = C.setting("inventory_account")
    by_n = {l["n"]: l for l in o["lines"]}
    waiting = {}                                            # quantities already in receiving for each line
    for i in db.fetch_all("SELECT lines FROM inv_inspections WHERE po_id=%s AND status='INSPECTION'", (o["id"],)):
        for l in i["lines"]:
            waiting[l["n"]] = waiting.get(l["n"], 0) + l["qty"]
    lines = []
    for x in body.get("lines") or []:
        n, qty = int(x.get("n") or 0), C.q(x.get("qty"))
        if qty <= 0:
            continue
        l = by_n.get(n)
        if not l:
            raise HTTPException(400, f"Line {n} is not on {o['po_no']}")
        if l.get("account_no") != inv:
            raise HTTPException(400, f"Line {n} ({l['description']}) is charged to {l['account_no']}, not the stores: receive it in Payables")
        code = (x.get("code") or l.get("item") or "").strip().upper()
        if not code:
            raise HTTPException(400, f"Line {n} ({l['description']}): which stores item is it?")
        m = C.item(code)
        left = C.q(l["qty"]) - C.q(l["received"]) - C.q(waiting.get(n, 0))
        if qty > left:
            raise HTTPException(400, f"Line {n} ({l['description']}): {left:g} still to come; {qty:g} is more than ordered")
        ser = [s.strip().upper() for s in (x.get("serials") or []) if s and s.strip()]
        if m["serialised"]:
            if len(ser) != qty or len(set(ser)) != len(ser):
                raise HTTPException(400, f"{m['code']} is counted by serial: enter the {qty:g} serial numbers delivered")
            taken = [s for s in ser if CO.serial(s)]
            if taken:
                raise HTTPException(409, f"Already in the meter register: {', '.join(taken[:5])}")
        elif ser:
            raise HTTPException(400, f"{m['code']} is not counted by serial")
        lines.append({"n": n, "code": m["code"], "name": m["name"], "description": l["description"], "unit": m["unit"], "qty": float(qty),
                      "unit_price": l["unit_price"], "serials": ser})
    if not lines:
        raise HTTPException(400, "Enter what arrived, line by line")
    committee = []
    for u in body.get("committee") or []:
        u = str(u).strip()
        if u and not any(S.same_person(u, x) for x in committee):
            committee.append(u)
    if len(committee) < int(C.setting("committee_min")):
        raise HTTPException(400, f"The inspection and acceptance committee needs at least {int(C.setting('committee_min'))} members")
    if any(S.same_person(u, by) for u in committee):
        raise HTTPException(400, "The storekeeper who received the goods does not sit on their inspection committee")
    with db.connect() as c:
        no = C.number("INS", c)
        iid = c.execute("""INSERT INTO inv_inspections (ins_no, po_id, po_no, supplier, store, delivery_note, received_on, lines, committee, received_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, o["id"], o["po_no"], o.get("supplier_name"), st, (body.get("delivery_note") or "").strip() or None,
                         C.as_date(body.get("received_on"), C.today()), json.dumps(lines), json.dumps(committee), by)).fetchone()[0]
    return get(iid)


def get(iid) -> dict:
    r = db.fetch_one("SELECT * FROM inv_inspections WHERE " + ("id=%s" if str(iid).isdigit() else "ins_no=%s"), (int(iid) if str(iid).isdigit() else iid,))
    if not r:
        raise HTTPException(404, "No such inspection")
    r["signoffs"] = db.fetch_all("SELECT * FROM inv_signoffs WHERE inspection_id=%s ORDER BY at", (r["id"],))
    signed = {s["member"].lower() for s in r["signoffs"]}
    r["waiting_for"] = [u for u in r["committee"] if u.lower() not in signed]
    r["documents"] = dms.count("INV_INSPECTION", r["ins_no"])
    return r


def listing(status: str = "", member: str = "") -> list[dict]:
    w, a = ["TRUE"], []
    if status:
        w.append("status=%s"); a.append(status.upper())
    if member:
        w.append("EXISTS (SELECT 1 FROM jsonb_array_elements_text(committee) u WHERE lower(u)=lower(%s))"); a.append(member)
    return db.fetch_all(f"SELECT * FROM inv_inspections WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT 300", a)


def sign(iid, body: dict, by) -> dict:
    """One committee member's verdict. The last one received completes the inspection."""
    by = C.user(by)
    r = get(iid)
    if r["status"] != "INSPECTION":
        raise HTTPException(409, f"The inspection is {r['status'].lower()}")
    if not any(S.same_person(u, by) for u in r["committee"]):
        raise HTTPException(403, "Only the members of this inspection committee sign it")
    if any(S.same_person(s["member"], by) for s in r["signoffs"]):
        raise HTTPException(409, "You have already signed this inspection")
    verdict = (body.get("verdict") or "").upper()
    if verdict not in ("ACCEPT", "PART", "REJECT"):
        raise HTTPException(400, "Accept, accept part, or reject")
    note = (body.get("note") or "").strip()
    if verdict != "ACCEPT" and len(note) < 5:
        raise HTTPException(400, "Say what is wrong with the goods")
    by_n = {l["n"]: l for l in r["lines"]}
    if verdict == "ACCEPT":
        acc = [{"n": l["n"], "qty": l["qty"]} for l in r["lines"]]
    elif verdict == "REJECT":
        acc = [{"n": l["n"], "qty": 0} for l in r["lines"]]
    else:
        got = {int(x["n"]): C.q(x.get("qty")) for x in body.get("lines") or []}
        acc = []
        for n, l in by_n.items():
            k = got.get(n, C.q(l["qty"]))
            if k < 0 or k > C.q(l["qty"]):
                raise HTTPException(400, f"Line {n}: between 0 and {l['qty']:g}")
            if l["serials"] and k not in (0, C.q(l["qty"])):
                raise HTTPException(400, f"Line {n} ({l['code']}): meters are accepted or rejected as a delivery; reject it and ask for a new one")
            acc.append({"n": n, "qty": float(k)})
    db.execute("INSERT INTO inv_signoffs (inspection_id, member, verdict, lines, note) VALUES (%s,%s,%s,%s,%s)",
               (r["id"], by, verdict, json.dumps(acc), note or None))
    r = get(r["id"])
    if r["waiting_for"]:
        return r
    return _complete(r)


def _complete(r: dict) -> dict:
    least = {l["n"]: C.q(l["qty"]) for l in r["lines"]}
    for s in r["signoffs"]:
        for x in s["lines"]:
            least[x["n"]] = min(least[x["n"]], C.q(x["qty"]))
    if not any(v > 0 for v in least.values()):
        db.execute("UPDATE inv_inspections SET status='REJECTED', decided_at=now(), accepted='[]' WHERE id=%s", (r["id"],))
        _certificate(r["id"])
        return get(r["id"])
    by = r["received_by"]
    token = PO.FOR_STORES.set(True)
    try:
        o = PO.receive(r["po_id"], {"lines": [{"n": n, "qty": float(v)} for n, v in least.items() if v > 0], "received_on": str(r["received_on"]),
                                    "delivery_note": r["delivery_note"]}, by)
    finally:
        PO.FOR_STORES.reset(token)
    g = PO.grn(o["grn"]["id"])
    value_of = {x["n"]: Decimal(str(x["value"])) for x in g["lines"]}
    by_n = {l["n"]: l for l in r["lines"]}
    accepted, total = [], Decimal(0)
    with db.connect() as c:
        L.guard_store(c, r["store"])
        for n, qty in least.items():
            if qty <= 0:
                continue
            l = by_n[n]
            v = C.d(value_of[n])
            mid = L.move(c, r["ins_no"], "RECEIPT", r["store"], l["code"], qty, v, r["received_on"], by, None, target_kind="PO", target=r["po_no"],
                         account_no=None, serial=",".join(l["serials"]) or None, posting_id=g["posting_id"], note=g["grn_no"])
            meth = L.put(c, r["store"], l["code"], qty, v, r["received_on"], mid)
            c.execute("UPDATE inv_moves SET method=%s WHERE id=%s", (meth, mid))
            if l["serials"]:
                CO.register_serials(l["serials"], l["code"], r["store"], r["ins_no"], by, conn=c)
            accepted.append({"n": n, "code": l["code"], "qty": float(qty), "value": float(v)})
            total += v
        c.execute("""UPDATE inv_inspections SET status='ACCEPTED', decided_at=now(), accepted=%s, value=%s, grn_id=%s, grn_no=%s WHERE id=%s""",
                  (json.dumps(accepted), total, g["id"], g["grn_no"], r["id"]))
    _certificate(r["id"])
    return get(r["id"])


def cancel(iid, by, reason: str) -> dict:
    by = C.user(by)
    r = get(iid)
    if r["status"] != "INSPECTION":
        raise HTTPException(409, f"The inspection is {r['status'].lower()}")
    if not S.same_person(r["received_by"], by):
        raise HTTPException(403, "Only the storekeeper who recorded the delivery cancels it")
    if len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why")
    db.execute("UPDATE inv_inspections SET status='CANCELLED', decided_at=now(), note=%s WHERE id=%s", (reason.strip(), r["id"]))
    return get(r["id"])


# ------------------------------------------------------------------------------------------------ payables hooks
@PO.RECEIVE_GATES.append
def _stores_lines_here_only(order: dict, got: list) -> None:
    inv = C.setting("inventory_account")
    if PO.FOR_STORES.get():
        return
    bad = [l["description"] for l, _ in got if l.get("account_no") == inv]
    if bad:
        raise HTTPException(409, f"Goods for the stores ({', '.join(bad[:3])}) are received in Inventory → Receiving, inspected and accepted by a committee")


@PO.REVERSE_HOOKS.append
def _reverse_stock(g: dict):
    r = db.fetch_one("SELECT * FROM inv_inspections WHERE grn_id=%s AND status='ACCEPTED'", (g["id"],))
    if not r:
        return None
    mv = db.fetch_all("SELECT id, store, code, qty, value, serial FROM inv_moves WHERE doc_no=%s AND kind='RECEIPT'", (r["ins_no"],))
    for m in mv:
        lay = db.fetch_one("SELECT qty_in, qty_left FROM inv_layers WHERE move_id=%s", (m["id"],))
        if not lay or Decimal(lay["qty_left"]) != Decimal(lay["qty_in"]):
            raise HTTPException(409, f"Some of {m['code']} from {r['ins_no']} has already been issued or moved: return it first, or count it")

    def apply(by: str) -> None:
        with db.connect() as c:
            for m in mv:
                cost, _, meth = L.take(c, m["store"], m["code"], Decimal(m["qty"]), r["received_on"])
                L.move(c, r["ins_no"], "GRN_REVERSAL", m["store"], m["code"], -Decimal(m["qty"]), -cost, r["received_on"], by, meth,
                       target_kind="PO", target=r["po_no"], posting_id=g["posting_id"], note=f"{g['grn_no']} reversed")
                if m["serial"]:
                    CO.drop_serials(m["serial"].split(","), by, r["ins_no"], conn=c)
            c.execute("UPDATE inv_inspections SET status='REVERSED' WHERE id=%s", (r["id"],))
    return apply


# ------------------------------------------------------------------------------------------------ certificate
def certificate_pdf(iid) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    r = get(iid)
    ss = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"Inspection and acceptance {r['ins_no']}")
    acc = {a["n"]: a for a in (r["accepted"] or [])}
    rows = [["Line", "Item", "Delivered", "Accepted", "Refused", "Value accepted"]]
    for l in r["lines"]:
        a = acc.get(l["n"], {})
        rows.append([str(l["n"]), Paragraph(f"{l['code']} {l['name']}" + (f"<br/><font size=7>{', '.join(l['serials'][:12])}</font>" if l["serials"] else ""), ss["BodyText"]),
                     f"{l['qty']:g}", f"{a.get('qty', 0):g}", f"{l['qty'] - a.get('qty', 0):g}", f"{a.get('value', 0):,.2f}"])
    t = Table(rows, colWidths=[12 * mm, 70 * mm, 20 * mm, 20 * mm, 20 * mm, 30 * mm], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
                           ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (2, 1), (-1, -1), "RIGHT")]))
    sig = [["Member", "Verdict", "Remarks", "Signed"]] + [[s["member"], s["verdict"].title(), Paragraph(s["note"] or "", ss["BodyText"]),
                                                           s["at"].strftime("%d %b %Y %H:%M")] for s in r["signoffs"]]
    t2 = Table(sig, colWidths=[35 * mm, 22 * mm, 85 * mm, 30 * mm])
    t2.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
                            ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story = [Paragraph(f"Inspection and acceptance certificate {r['ins_no']}", ss["Title"]),
             Paragraph(f"Order {r['po_no']} · {r['supplier'] or ''} · delivery note {r['delivery_note'] or '—'} · received {r['received_on']:%d %b %Y} "
                       f"into store {r['store']} by {r['received_by']}", ss["BodyText"]),
             Paragraph(f"Result: <b>{r['status'].title()}</b>" + (f" · GRN {r['grn_no']} · KES {Decimal(r['value'] or 0):,.2f}" if r["grn_no"] else ""), ss["BodyText"]),
             Spacer(1, 6 * mm), t, Spacer(1, 6 * mm), Paragraph("Inspection and acceptance committee (PPADA s.48)", ss["Heading3"]), t2]
    doc.build(story)
    return buf.getvalue()


def _certificate(iid: int) -> None:
    r = get(iid)
    try:
        dms.add(certificate_pdf(iid), f"{r['ins_no']}.pdf", "INV_INSPECTION", r["received_by"], title=f"Inspection and acceptance {r['ins_no']} ({r['po_no']})",
                links=[("INV_INSPECTION", r["ins_no"]), ("PURCHASE_ORDER", r["po_no"])], doc_date=r["received_on"])
    except HTTPException:
        pass
