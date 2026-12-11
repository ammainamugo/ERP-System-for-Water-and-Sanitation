"""The stores ledger: balances per store and item, receipt layers, every movement at cost, and the GL inventory account kept equal.

Every change runs in one transaction that locks the balance rows it touches, writes the movements and the new layers, and posts the
GL event before it commits (a refused posting rolls the stock back). Each movement carries its value, so for every store and item
  quantity = Σ movement quantities = Σ open layer quantities,  value = Σ movement values = Σ open layer values,
and across the stores  Σ values + stock in transit = the GL inventory account. tie_out() checks all of it.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..gl import posting as P
from . import common as C
from . import valuation as V


# ------------------------------------------------------------------------------------------------ inside a transaction
def guard_store(c, store: str) -> None:
    r = c.execute("SELECT active, counting_id FROM inv_stores WHERE code=%s FOR SHARE", (store,)).fetchone()
    if not r:
        raise HTTPException(404, f"No store {store}")
    if not r[0]:
        raise HTTPException(409, f"Store {store} is closed")
    if r[1]:
        raise HTTPException(409, f"Store {store} is being counted: nothing moves in or out until the stock take is decided")


def _balance(c, store: str, code: str) -> tuple[Decimal, Decimal]:
    c.execute("INSERT INTO inv_balances (store, code) VALUES (%s,%s) ON CONFLICT DO NOTHING", (store, code))
    r = c.execute("SELECT qty, value FROM inv_balances WHERE store=%s AND code=%s FOR UPDATE", (store, code)).fetchone()
    return Decimal(r[0]), Decimal(r[1])


def _layers(c, store: str, code: str) -> list[dict]:
    rows = c.execute("""SELECT id, qty_left, value_left FROM inv_layers WHERE store=%s AND code=%s AND qty_left > 0 ORDER BY id FOR UPDATE""",
                     (store, code)).fetchall()
    return [{"id": r[0], "qty_left": Decimal(r[1]), "value_left": Decimal(r[2])} for r in rows]


def _save_layers(c, layers: list[dict]) -> None:
    for l in layers:
        uc = (l["value_left"] / l["qty_left"]) if l["qty_left"] > 0 else Decimal(0)
        c.execute("UPDATE inv_layers SET qty_left=%s, value_left=%s, unit_cost=CASE WHEN %s > 0 THEN %s ELSE unit_cost END WHERE id=%s",
                  (l["qty_left"], l["value_left"], l["qty_left"], uc, l["id"]))


def _sync_item(c, code: str, last_cost: Decimal | None = None) -> None:
    c.execute("""UPDATE cis_materials SET stock_qty=(SELECT coalesce(sum(qty), 0) FROM inv_balances WHERE code=%s),
                 last_cost=coalesce(%s, last_cost) WHERE code=%s""", (code, last_cost, code))


def take(c, store: str, code: str, qty: Decimal, on: date) -> tuple[Decimal, list[dict], str]:
    """Take qty out of a store at cost under the method in force on the date. Returns (cost, layer slices taken, method)."""
    qty = C.q(qty)
    if qty <= 0:
        raise HTTPException(400, f"{code}: the quantity must be more than nothing")
    have, value = _balance(c, store, code)
    if qty > have:
        raise HTTPException(409, f"{code}: only {have:g} in {store}, {qty:g} asked for")
    method = C.method_for(on)
    layers = _layers(c, store, code)
    if method == "FIFO":
        cost, slices = V.take_fifo(layers, qty)
    else:
        cost = V.take_wac(have, value, qty)
        _, slices = V.take_fifo(layers, qty)
        V.spread([l for l in layers if l["qty_left"] > 0], value - cost)
    _save_layers(c, layers)
    c.execute("UPDATE inv_balances SET qty=qty-%s, value=value-%s WHERE store=%s AND code=%s", (qty, cost, store, code))
    _sync_item(c, code)
    return cost, slices, method


def put(c, store: str, code: str, qty: Decimal, value: Decimal, on: date, move_id: int | None = None,
        slices: list[dict] | None = None) -> str:
    """Put qty worth value into a store: a new layer (or one per slice, for a transfer keeping its receipt costs and ages)."""
    qty, value = C.q(qty), C.d(value)
    if qty <= 0 or value < 0:
        raise HTTPException(400, f"{code}: give the quantity and its cost")
    have, cur = _balance(c, store, code)
    for s in (slices or [{"qty": qty, "value": value}]):
        sq, sv = C.q(s["qty"]), C.d(s["value"])
        c.execute("""INSERT INTO inv_layers (store, code, received_on, qty_in, qty_left, value_left, unit_cost, move_id)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (store, code, on, sq, sq, sv, (sv / sq) if sq else 0, move_id))
    method = C.method_for(on)
    if method == "WAC":
        layers = _layers(c, store, code)
        V.spread(layers, cur + value)
        _save_layers(c, layers)
    c.execute("UPDATE inv_balances SET qty=qty+%s, value=value+%s WHERE store=%s AND code=%s", (qty, value, store, code))
    _sync_item(c, code, (value / qty) if qty else None)
    return method


def move(c, doc_no: str, kind: str, store: str, code: str, qty, value, on: date, by: str, method: str | None = None, **kw) -> int:
    cols = ["doc_no", "kind", "store", "code", "qty", "value", "on_date", "method", "by_user"] + list(kw)
    vals = [doc_no, kind, store, code, C.q(qty), C.d(value), on, method, by] + list(kw.values())
    return c.execute(f"INSERT INTO inv_moves ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id", vals).fetchone()[0]


def post(c, doc_no: str, event_type: str, on: date, lines: list[dict], by: str, description: str) -> int | None:
    """Post the document's GL event (still inside the stock transaction: a refusal rolls the stock back) and tag its movements."""
    lines = [l for l in lines if C.d(l.get("debit")) or C.d(l.get("credit"))]
    if not lines:
        return None
    p = P.post_event(C.SOURCE, doc_no, 1, event_type, on, lines, by, description=description[:300], posting_date=on)
    c.execute("UPDATE inv_moves SET posting_id=%s WHERE doc_no=%s AND posting_id IS NULL", (p["id"], doc_no))
    return p["id"]


# ------------------------------------------------------------------------------------------------ receipts without an order
def receive_direct(body: dict, by, kind: str = "DIRECT") -> dict:
    """Stock that enters without an order: taken on at a count (opening balances), or received free (a donation, a contractor's
    surplus). Dr inventory, Cr the take-on account. Goods bought are received against their order, with inspection."""
    by = C.user(by)
    st = C.store(body.get("store") or C.setting("default_store"))["code"]
    on = C.as_date(body.get("on"), C.today())
    reason = (body.get("reason") or "").strip()
    if kind == "DIRECT" and len(reason) < 5:
        raise HTTPException(400, "Say where the stock came from (a receipt without an order needs the reason)")
    lines = [l for l in body.get("lines") or [] if C.q(l.get("qty")) > 0]
    if not lines:
        raise HTTPException(400, "Enter the items and quantities")
    inv, other = C.setting("inventory_account"), C.setting("takeon_account")
    total = Decimal(0)
    with db.connect() as c:
        guard_store(c, st)
        doc = C.number("TKO" if kind == "TAKE_ON" else "DRC", c, on)
        for l in lines:
            m = C.item(l["code"])
            if m["serialised"]:
                raise HTTPException(400, f"{m['code']} is counted by serial: receive meters against their order (or take them on by serial)")
            qty = C.q(l["qty"])
            unit = Decimal(str(l.get("unit_cost") if l.get("unit_cost") not in (None, "") else (m["last_cost"] or m["unit_price"] or 0)))
            value = C.d(qty * unit)
            if value <= 0:
                raise HTTPException(400, f"{m['code']}: give its unit cost")
            mid = move(c, doc, kind, st, m["code"], qty, value, on, by, note=reason or None)
            meth = put(c, st, m["code"], qty, value, on, mid)
            c.execute("UPDATE inv_moves SET method=%s WHERE id=%s", (meth, mid))
            total += value
        if kind == "TAKE_ON":
            for l in lines:
                c.execute("UPDATE cis_materials SET legacy_qty=greatest(legacy_qty - %s, 0) WHERE code=%s", (C.q(l["qty"]), l["code"].upper()))
        pid = post(c, doc, "STOCK_TAKE_ON" if kind == "TAKE_ON" else "STOCK_RECEIPT", on,
                   [{"account_no": inv, "debit": total, "credit": 0, "memo": f"{doc} into {st}"},
                    {"account_no": other, "debit": 0, "credit": total, "memo": (reason or "stores take-on")[:200]}], by,
                   f"{doc}: {'stores take-on' if kind == 'TAKE_ON' else 'stock received without an order'} ({st})")
    return {"doc_no": doc, "value": total, "posting_id": pid}


def take_on_legacy(store: str | None, codes: list[str] | None, by) -> dict:
    """Bring the quantities counted before the stores ledger existed onto it, at each item's catalogue price."""
    rows = db.fetch_all("SELECT code, legacy_qty, coalesce(last_cost, unit_price) cost FROM cis_materials WHERE legacy_qty > 0"
                        + (" AND code = ANY(%s)" if codes else "") + " ORDER BY code", ([c.upper() for c in codes],) if codes else ())
    rows = [r for r in rows if Decimal(r["cost"] or 0) > 0]
    if not rows:
        raise HTTPException(400, "Nothing waiting to be taken on (or the items have no price yet: set them in the catalogue)")
    return receive_direct({"store": store, "reason": "Stock counted before the stores ledger (v4.29 take-on)",
                           "lines": [{"code": r["code"], "qty": r["legacy_qty"], "unit_cost": r["cost"]} for r in rows]}, by, kind="TAKE_ON")


# ------------------------------------------------------------------------------------------------ reading
def balances(store: str = "", q: str = "", only_stock: bool = False) -> list[dict]:
    w, a = ["TRUE"], []
    if store:
        w.append("b.store=%s"); a.append(store.upper())
    if q:
        w.append("(m.code ILIKE %s OR m.name ILIKE %s OR m.barcode=%s)"); a += [f"%{q}%", f"%{q}%", q]
    if only_stock:
        w.append("b.qty > 0")
    return db.fetch_all(f"""SELECT b.store, b.code, b.qty, b.value, b.bin, m.name, m.unit, m.category, m.reorder_level, m.serialised,
                                   CASE WHEN b.qty > 0 THEN round(b.value / b.qty, 2) END unit_cost
                            FROM inv_balances b JOIN cis_materials m ON m.code=b.code WHERE {' AND '.join(w)} ORDER BY b.store, b.code""", a)


def on_hand(code: str, store: str | None = None) -> Decimal:
    r = db.fetch_one("SELECT coalesce(sum(qty), 0) n FROM inv_balances WHERE code=%s" + (" AND store=%s" if store else ""),
                     (code, store) if store else (code,))
    return Decimal(r["n"])


def moves(store: str = "", code: str = "", kind: str = "", doc: str = "", target: str = "", since: str = "", until: str = "",
          limit: int = 500) -> list[dict]:
    w, a = ["TRUE"], []
    for col, v in (("m.store", store), ("m.code", code), ("m.kind", kind), ("m.doc_no", doc)):
        if v:
            w.append(f"{col}=%s"); a.append(v.upper())
    if target:
        w.append("m.target ILIKE %s"); a.append(f"%{target}%")
    if since:
        w.append("m.on_date >= %s"); a.append(since)
    if until:
        w.append("m.on_date <= %s"); a.append(until)
    return db.fetch_all(f"""SELECT m.*, i.name, i.unit FROM inv_moves m JOIN cis_materials i ON i.code=m.code WHERE {' AND '.join(w)}
                            ORDER BY m.id DESC LIMIT %s""", a + [min(int(limit), 5000)])


def in_transit() -> Decimal:
    return Decimal(db.fetch_one("SELECT coalesce(sum(value), 0) v FROM inv_transfers WHERE status='IN_TRANSIT'")["v"])


def tie_out() -> dict:
    """The stores ledger against the GL inventory account, and each store-item against its movements and layers."""
    stores = Decimal(db.fetch_one("SELECT coalesce(sum(value), 0) v FROM inv_balances")["v"])
    transit = in_transit()
    gl = P.account_balance(C.setting("inventory_account"))
    bad = db.fetch_all("""SELECT b.store, b.code, b.qty, b.value, coalesce(m.q, 0) moves_qty, coalesce(m.v, 0) moves_value,
                                 coalesce(l.q, 0) layers_qty, coalesce(l.v, 0) layers_value
                          FROM inv_balances b
                          LEFT JOIN (SELECT store, code, sum(qty) q, sum(value) v FROM inv_moves GROUP BY 1, 2) m ON m.store=b.store AND m.code=b.code
                          LEFT JOIN (SELECT store, code, sum(qty_left) q, sum(value_left) v FROM inv_layers WHERE qty_left > 0 GROUP BY 1, 2) l
                               ON l.store=b.store AND l.code=b.code
                          WHERE b.qty <> coalesce(m.q, 0) OR b.value <> coalesce(m.v, 0) OR b.qty <> coalesce(l.q, 0) OR b.value <> coalesce(l.v, 0)""")
    return {"stores": stores, "in_transit": transit, "ledger": gl, "difference": gl - stores - transit,
            "agrees": gl == stores + transit and not bad, "items_out_of_line": bad}


def job_cost(kind: str, ref: str) -> dict:
    """What the stores have put into a job, project, asset or department, at cost (issues less returns)."""
    rows = db.fetch_all("""SELECT m.code, i.name, i.unit, -sum(m.qty) qty, -sum(m.value) value FROM inv_moves m JOIN cis_materials i ON i.code=m.code
                           WHERE m.target_kind=%s AND m.target=%s AND m.kind IN ('ISSUE','RETURN') GROUP BY 1, 2, 3 ORDER BY 1""",
                        (kind.upper(), ref.strip().upper()))
    return {"kind": kind.upper(), "ref": ref.strip().upper(), "lines": rows, "total": sum((Decimal(r["value"]) for r in rows), Decimal(0))}
