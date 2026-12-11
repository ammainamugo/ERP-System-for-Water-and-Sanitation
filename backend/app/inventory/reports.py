"""What the stores hold and how it moved: the overview, reorder suggestions (and the requisitions they raise), the movement summary,
ageing, slow-moving stock, meters by serial, the catalogue, labels and exports."""
from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..cis import ops as CO
from ..payables import orders as PO
from . import common as C
from . import ledger as L
from . import policy as POL


# ------------------------------------------------------------------------------------------------ catalogue
def items(q: str = "", category: str = "", active_only: bool = False) -> list[dict]:
    w, a = ["TRUE"], []
    if q:
        w.append("(m.code ILIKE %s OR m.name ILIKE %s OR m.barcode=%s)"); a += [f"%{q}%", f"%{q}%", q]
    if category:
        w.append("m.category=%s"); a.append(category)
    if active_only:
        w.append("m.active")
    return db.fetch_all(f"""SELECT m.*, coalesce(b.qty, 0) on_hand, coalesce(b.value, 0) value, coalesce(b.stores, 0) stores
                            FROM cis_materials m LEFT JOIN (SELECT code, sum(qty) qty, sum(value) value, count(*) FILTER (WHERE qty > 0) stores
                                                            FROM inv_balances GROUP BY 1) b ON b.code=m.code
                            WHERE {' AND '.join(w)} ORDER BY m.code""", a)


def save_item(body: dict, by) -> dict:
    by = C.user(by)
    code = str(body.get("code") or "").strip().upper()
    name = str(body.get("name") or "").strip()
    if not code or not name:
        raise HTTPException(400, "Enter the item code and name")
    cur = db.fetch_one("SELECT * FROM cis_materials WHERE code=%s", (code,))
    serialised = bool(body.get("serialised", cur["serialised"] if cur else False))
    if cur and serialised != cur["serialised"] and L.on_hand(code) > 0:
        raise HTTPException(409, f"{code} is in stock: whether it is counted by serial changes only when none is held")
    acc = (body.get("issue_account") or "").strip() or None
    if acc:
        from ..gl import coa
        if coa.account(acc)["kind"] != "POSTING":
            raise HTTPException(400, f"{acc} is not a posting account")
    bc = (body.get("barcode") or "").strip() or None
    if bc and db.fetch_one("SELECT code FROM cis_materials WHERE barcode=%s AND code<>%s", (bc, code)):
        raise HTTPException(409, f"Barcode {bc} is already on another item")
    db.execute("""INSERT INTO cis_materials (code, name, unit, unit_price, reorder_level, active, category, barcode, reorder_qty, max_level, serialised, issue_account)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, unit=EXCLUDED.unit, unit_price=EXCLUDED.unit_price, reorder_level=EXCLUDED.reorder_level,
                  active=EXCLUDED.active, category=EXCLUDED.category, barcode=EXCLUDED.barcode, reorder_qty=EXCLUDED.reorder_qty, max_level=EXCLUDED.max_level,
                  serialised=EXCLUDED.serialised, issue_account=EXCLUDED.issue_account""",
               (code, name[:120], (body.get("unit") or "pc")[:12], float(body.get("unit_price") or 0), float(body.get("reorder_level") or 0),
                bool(body.get("active", True)), (body.get("category") or "").strip() or None, bc, float(body.get("reorder_qty") or 0),
                float(body.get("max_level") or 0), serialised, acc))
    return C.item(code)


def save_store(body: dict, by) -> dict:
    C.user(by)
    code = str(body.get("code") or "").strip().upper()
    if not code or not (body.get("name") or "").strip():
        raise HTTPException(400, "Enter the store code and name")
    kind = (body.get("kind") or "STORE").upper()
    if kind not in ("STORE", "SUB", "VAN", "SITE"):
        raise HTTPException(400, "A store, sub-store, van or site store")
    if body.get("active") is False and L.balances(code, only_stock=True):
        raise HTTPException(409, f"{code} still holds stock: transfer it out first")
    db.execute("""INSERT INTO inv_stores (code, name, kind, location, keeper, department, active) VALUES (%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, kind=EXCLUDED.kind, location=EXCLUDED.location, keeper=EXCLUDED.keeper,
                  department=EXCLUDED.department, active=EXCLUDED.active""",
               (code, body["name"].strip(), kind, body.get("location") or None, body.get("keeper") or None, body.get("department") or None,
                body.get("active", True)))
    return C.store(code)


def stores() -> list[dict]:
    return db.fetch_all("""SELECT s.*, coalesce(b.items, 0) items, coalesce(b.value, 0) value FROM inv_stores s
                           LEFT JOIN (SELECT store, count(*) FILTER (WHERE qty > 0) items, sum(value) value FROM inv_balances GROUP BY 1) b ON b.store=s.code
                           ORDER BY s.code""")


def scan(code: str, store: str = "") -> dict:
    """A scanned label: an item (its code, its barcode or the QR "INV:<code>") or a meter serial."""
    s = (code or "").strip()
    if s.upper().startswith("INV:"):
        s = s[4:]
    m = db.fetch_one("SELECT * FROM cis_materials WHERE code=upper(%s) OR barcode=%s", (s, s))
    if m:
        bal = L.balances(store, m["code"]) if store else []
        return {"kind": "ITEM", "item": m, "in_store": float(next((b["qty"] for b in bal if b["code"] == m["code"]), 0))}
    x = CO.serial(s)
    if x:
        return {"kind": "SERIAL", "serial": x, "item": C.item(x["item"]) if x.get("item") else None}
    raise HTTPException(404, f"{s} is not an item or a meter serial we know")


# ------------------------------------------------------------------------------------------------ overview
def overview() -> dict:
    t = L.tie_out()
    pol = POL.current()
    return {
        "tie_out": {k: t[k] for k in ("stores", "in_transit", "ledger", "difference", "agrees")}, "out_of_line": len(t["items_out_of_line"]),
        "method": pol["method"], "method_label": pol["label"], "fy": pol["fy"],
        "stores": stores(),
        "requests": db.fetch_one("SELECT count(*) n FROM inv_requests WHERE status='REQUESTED'")["n"],
        "inspections": db.fetch_one("SELECT count(*) n FROM inv_inspections WHERE status='INSPECTION'")["n"],
        "transit": db.fetch_one("SELECT count(*) n FROM inv_transfers WHERE status='IN_TRANSIT'")["n"],
        "counts": db.fetch_one("SELECT count(*) n FROM inv_counts WHERE status IN ('COUNTING','SUBMITTED')")["n"],
        "reorder": len(reorder()),
        "legacy": db.fetch_one("SELECT count(*) n, coalesce(sum(legacy_qty * coalesce(last_cost, unit_price)), 0) v FROM cis_materials WHERE legacy_qty > 0"),
        "month": db.fetch_one("""SELECT coalesce(sum(value) FILTER (WHERE kind IN ('RECEIPT','DIRECT','TAKE_ON')), 0) received,
                                        coalesce(-sum(value) FILTER (WHERE kind IN ('ISSUE','RETURN')), 0) issued,
                                        coalesce(sum(value) FILTER (WHERE kind='COUNT'), 0) counted
                                 FROM inv_moves WHERE on_date >= date_trunc('month', current_date) AND on_date <= current_date"""),
        "top": db.fetch_all("""SELECT b.code, m.name, sum(b.qty) qty, sum(b.value) value FROM inv_balances b JOIN cis_materials m ON m.code=b.code
                               GROUP BY 1, 2 HAVING sum(b.value) > 0 ORDER BY 4 DESC LIMIT 8"""),
    }


# ------------------------------------------------------------------------------------------------ reorder
def reorder(store: str = "") -> list[dict]:
    """Items at or under their reorder level, counting what is on order: the quantity to bring them back up."""
    oo = PO.on_order(C.setting("inventory_account"))
    held = defaultdict(Decimal)
    for b in db.fetch_all("SELECT code, qty FROM inv_balances" + (" WHERE store=%s" if store else ""), (store.upper(),) if store else ()):
        held[b["code"]] += Decimal(b["qty"])
    out = []
    for m in db.fetch_all("SELECT * FROM cis_materials WHERE active AND reorder_level > 0 ORDER BY code"):
        on_hand, on_order = held[m["code"]] + Decimal(m["legacy_qty"] or 0), Decimal(str(oo.get(m["code"], 0)))
        pos = on_hand + on_order
        if pos > Decimal(m["reorder_level"]):
            continue
        top = Decimal(m["max_level"] or 0)
        qty = max(Decimal(m["reorder_qty"] or 0), top - pos if top else Decimal(0), Decimal(m["reorder_level"]) - pos + 1)
        cost = Decimal(str(m["last_cost"] or m["unit_price"] or 0))
        out.append({"code": m["code"], "name": m["name"], "unit": m["unit"], "on_hand": float(on_hand), "on_order": float(on_order),
                    "reorder_level": float(m["reorder_level"]), "suggest": float(qty), "unit_cost": float(cost), "value": float(C.d(qty * cost))})
    return out


def raise_requisition(body: dict, by) -> dict:
    """The suggestions chosen, as a draft purchase requisition on the stores vote (the requester sends it on for approval)."""
    by = C.user(by)
    vote = C.setting("stock_vote")
    if not vote:
        raise HTTPException(400, "Set the vote store purchases are charged to (Inventory → Settings → budget line for store purchases)")
    pick = {str(x.get("code")).upper(): x for x in body.get("lines") or []}
    sug = {s["code"]: s for s in reorder()}
    lines = []
    for code, x in pick.items():
        s = sug.get(code)
        m = C.item(code)
        qty = float(x.get("qty") or (s["suggest"] if s else 0))
        cost = float(x.get("unit_cost") or (s["unit_cost"] if s else (m["last_cost"] or m["unit_price"] or 0)))
        if qty <= 0 or cost <= 0:
            raise HTTPException(400, f"{code}: give the quantity and the expected unit cost")
        lines.append({"description": f"{m['code']} {m['name']}"[:200], "qty": qty, "unit": m["unit"], "unit_cost": cost, "code": vote,
                      "account_no": C.setting("inventory_account"), "item": m["code"]})
    if not lines:
        raise HTTPException(400, "Choose the items to order")
    from ..budgetctl import requisitions as RQ
    return RQ.save({"title": body.get("title") or f"Stores replenishment {date.today():%d %b %Y}",
                    "justification": body.get("justification") or "Items at or under their reorder level (Inventory → Reorder).",
                    "dept": body.get("dept") or None, "lines": lines}, by)


# ------------------------------------------------------------------------------------------------ reports
def movement(d0: date, d1: date, store: str = "") -> list[dict]:
    """Opening, in, out and closing per item over a period, in quantity and value."""
    rows = db.fetch_all("""SELECT m.code, i.name, i.unit,
                              coalesce(sum(m.qty) FILTER (WHERE m.on_date < %(d0)s), 0) oq, coalesce(sum(m.value) FILTER (WHERE m.on_date < %(d0)s), 0) ov,
                              coalesce(sum(m.qty) FILTER (WHERE m.on_date BETWEEN %(d0)s AND %(d1)s AND m.qty > 0), 0) iq,
                              coalesce(sum(m.value) FILTER (WHERE m.on_date BETWEEN %(d0)s AND %(d1)s AND m.value > 0), 0) iv,
                              coalesce(sum(m.qty) FILTER (WHERE m.on_date <= %(d1)s), 0) cq, coalesce(sum(m.value) FILTER (WHERE m.on_date <= %(d1)s), 0) cv
                           FROM inv_moves m JOIN cis_materials i ON i.code=m.code
                           WHERE (%(store)s = '' OR m.store = %(store)s) GROUP BY 1, 2, 3 ORDER BY 1""", {"d0": d0, "d1": d1, "store": store.upper()})
    out = []
    for r in rows:
        oq, ov, iq, iv, cq, cv = (Decimal(r[k]) for k in ("oq", "ov", "iq", "iv", "cq", "cv"))
        if not (oq or ov or iq or iv or cq or cv):
            continue
        out.append({"code": r["code"], "name": r["name"], "unit": r["unit"], "open_qty": float(oq), "open_value": float(ov), "in_qty": float(iq),
                    "in_value": float(iv), "out_qty": float(oq + iq - cq), "out_value": float(ov + iv - cv), "close_qty": float(cq), "close_value": float(cv)})
    return out


def ageing(store: str = "") -> list[dict]:
    """What is held, by how long ago it was received (from the open layers), and items with no issue for 180 days."""
    t = C.today()
    rows = db.fetch_all("""SELECT l.code, m.name, m.unit, l.received_on, l.qty_left, l.value_left FROM inv_layers l JOIN cis_materials m ON m.code=l.code
                           WHERE l.qty_left > 0""" + (" AND l.store=%s" if store else ""), (store.upper(),) if store else ())
    last = {r["code"]: r["d"] for r in db.fetch_all("SELECT code, max(on_date) d FROM inv_moves WHERE kind='ISSUE' GROUP BY 1")}
    agg: dict = {}
    for r in rows:
        a = agg.setdefault(r["code"], {"code": r["code"], "name": r["name"], "unit": r["unit"], "b0": 0.0, "b90": 0.0, "b180": 0.0, "b365": 0.0,
                                       "qty": 0.0, "value": 0.0, "last_issue": last.get(r["code"])})
        days = (t - r["received_on"]).days
        k = "b0" if days < 90 else "b90" if days < 180 else "b180" if days < 365 else "b365"
        a[k] += float(r["value_left"]); a["qty"] += float(r["qty_left"]); a["value"] += float(r["value_left"])
    for a in agg.values():
        a["slow"] = (a["b180"] + a["b365"]) > 0 and (not a["last_issue"] or (t - a["last_issue"]).days > 180)   # held over 180 days, none issued since
    return sorted(agg.values(), key=lambda a: -a["value"])


def meters() -> dict:
    """Meters by serial: by item, store and status, against the quantities the stores ledger holds."""
    counts = CO.serial_counts()
    held = {(b["code"], b["store"]): float(b["qty"]) for b in db.fetch_all(
        "SELECT b.code, b.store, b.qty FROM inv_balances b JOIN cis_materials m ON m.code=b.code WHERE m.serialised")}
    in_store = defaultdict(float)
    for c in counts:
        if c["status"] == "IN_STORE" and c["item"]:
            in_store[(c["item"], c["store"])] += c["n"]
    check = [{"code": k[0], "store": k[1], "ledger": v, "serials": in_store.get(k, 0), "agrees": v == in_store.get(k, 0)}
             for k, v in sorted(set(held.items()) | {(k, 0.0) for k in in_store if k not in held})]
    return {"counts": counts, "check": check, "unvalued": sum(c["n"] for c in counts if not c["item"] and c["status"] == "IN_STORE")}


def export_xlsx(kind: str, d0: date | None = None, d1: date | None = None) -> bytes:
    import xlsxwriter
    b = io.BytesIO()
    wb = xlsxwriter.Workbook(b, {"in_memory": True})
    bold = wb.add_format({"bold": True, "bg_color": "#E8EEF4", "border": 1})
    money = wb.add_format({"num_format": "#,##0.00"})
    if kind == "valuation":
        rows = L.balances(only_stock=True)
        head, keys = ["Store", "Item", "Name", "Unit", "Quantity", "Unit cost", "Value"], ["store", "code", "name", "unit", "qty", "unit_cost", "value"]
    elif kind == "movement":
        d1 = d1 or C.today(); d0 = d0 or d1.replace(day=1)
        rows = movement(d0, d1)
        head = ["Item", "Name", "Unit", "Opening qty", "Opening value", "In qty", "In value", "Out qty", "Out value", "Closing qty", "Closing value"]
        keys = ["code", "name", "unit", "open_qty", "open_value", "in_qty", "in_value", "out_qty", "out_value", "close_qty", "close_value"]
    elif kind == "moves":
        rows = L.moves(since=str(d0 or ""), until=str(d1 or ""), limit=5000)
        head = ["Date", "Document", "Kind", "Store", "Item", "Name", "Quantity", "Value", "Method", "To", "Reference", "Serials", "By", "Posting"]
        keys = ["on_date", "doc_no", "kind", "store", "code", "name", "qty", "value", "method", "target_kind", "target", "serial", "by_user", "posting_id"]
    else:
        raise HTTPException(400, "valuation, movement or moves")
    ws = wb.add_worksheet(kind.title())
    ws.write_row(0, 0, head, bold)
    for i, r in enumerate(rows, 1):
        for j, k in enumerate(keys):
            v = r.get(k)
            if v is None:
                continue
            if isinstance(v, Decimal) or isinstance(v, float):
                ws.write_number(i, j, float(v), money if "value" in k or "cost" in k else None)
            elif isinstance(v, (date, datetime)):
                ws.write(i, j, str(v)[:10])
            else:
                ws.write(i, j, v)
    ws.set_column(0, len(head), 14)
    wb.close()
    return b.getvalue()


def labels_pdf(codes: list[str], store: str = "") -> bytes:
    """A4 sheet of 3 × 8 bin labels: QR "INV:<code>", the code, the name, the unit (and the store's bin)."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    if not codes:
        raise HTTPException(400, "Choose the items to label")
    rows = db.fetch_all("SELECT code, name, unit, barcode FROM cis_materials WHERE code = ANY(%s) ORDER BY code", ([c.upper() for c in codes],))
    bins = {b["code"]: b["bin"] for b in L.balances(store)} if store else {}
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.setTitle("Bin labels")
    W, H = A4
    lw, lh, cols, per = 70 * mm, 37 * mm, 3, 24
    for i, r in enumerate(rows):
        if i and i % per == 0:
            pdf.showPage()
        k = i % per
        x, y = (k % cols) * lw, H - (k // cols + 1) * lh - 4.5 * mm
        w = QrCodeWidget(f"INV:{r['code']}")
        bb = w.getBounds()
        s = 30 * mm
        dr = Drawing(s, s, transform=[s / (bb[2] - bb[0]), 0, 0, s / (bb[3] - bb[1]), 0, 0])
        dr.add(w)
        renderPDF.draw(dr, pdf, x + 3 * mm, y + 3.5 * mm)
        tx = x + 35 * mm
        pdf.setFont("Helvetica-Bold", 10.5)
        pdf.drawString(tx, y + 27 * mm, r["code"][:16])
        pdf.setFont("Helvetica", 7.5)
        for j, part in enumerate([r["name"][:24], r["name"][24:48]]):
            if part:
                pdf.drawString(tx, y + (22 - j * 3.6) * mm, part)
        pdf.setFont("Helvetica", 7)
        pdf.drawString(tx, y + 11 * mm, f"Unit: {r['unit']}" + (f" · bin {bins[r['code']]}" if bins.get(r["code"]) else ""))
        if r["barcode"]:
            pdf.setFont("Helvetica", 6)
            pdf.drawString(tx, y + 6 * mm, r["barcode"][:24])
    pdf.save()
    return buf.getvalue()


def recent_days(n: int = 30) -> date:
    return C.today() - timedelta(days=n)
