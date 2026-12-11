"""Repairs at a customer's premises and the materials used.

A plumber records the repair on the phone app (against a complaint / incident assigned to them, or directly against
an account): work done, materials from the store catalogue with quantities, photos and the GPS position. Stock is
reduced at once (the materials were used). The office then decides:
  CHARGE      the repair was on the customer's side: a material invoice (bill type REPAIR_MATERIALS, one line per
              material at the catalogue price) is issued to the account
  NO_CHARGE   utility-side repair (e.g. the main or a communication pipe): no invoice, the materials are a cost
  REJECT      entered in error: the stock is put back
The decision is made by someone other than the plumber (the meters / store approve right).
Material invoices are therefore only: materials for a connection (from the survey bill of materials) and materials
for a repair (from here). Connection fees, reconnection fees, penalties etc. are other invoices.
"""
from fastapi import HTTPException

from .. import db
from .common import audit, need_user, next_ref, not_same, plain
from .readings import _save_photo

DECISIONS = {"CHARGE": "CHARGED", "NO_CHARGE": "NOT_CHARGED", "REJECT": "REJECTED"}


def _ensure_type():
    db.execute("""INSERT INTO cis_bill_types (code, name, series, periodic, default_amount) VALUES ('REPAIR_MATERIALS','Repair materials','INV',FALSE,NULL)
                  ON CONFLICT (code) DO NOTHING""")


def my_work(username: str):
    """Complaints / incidents assigned to this plumber that are still open, and their recent repairs."""
    reqs = plain(db.fetch_all("""SELECT r.ref, r.kind, r.category, r.subject, r.description, r.acc_no, r.priority, r.due_at, r.status,
                                        a.name, a.plot_no, a.landmark, a.zone, a.route, a.mobile, a.latitude, a.longitude, a.meter_no
                                 FROM cis_requests r LEFT JOIN cis_accounts a USING (acc_no)
                                 WHERE lower(r.assigned_to)=lower(%s) AND r.status IN ('OPEN','IN_PROGRESS') AND r.kind IN ('COMPLAINT','INCIDENT')
                                 ORDER BY (r.priority='HIGH') DESC, r.due_at""", (username,)))
    mine = plain(db.fetch_all("""SELECT repair_no, acc_no, request_ref, total, status, created_at, chargeable FROM cis_repairs
                                 WHERE lower(plumber)=lower(%s) ORDER BY id DESC LIMIT 30""", (username,)))
    mats = plain(db.fetch_all("SELECT code, name, unit, unit_price, stock_qty FROM cis_materials WHERE active ORDER BY name"))
    return {"requests": reqs, "repairs": mine, "materials": mats}


def submit(body: dict, by):
    by = need_user(by)
    acc = str(body.get("acc_no") or "").strip()
    ref = (body.get("request_ref") or "").strip() or None
    if ref:
        r = db.fetch_one("SELECT acc_no, status FROM cis_requests WHERE ref=%s", (ref,))
        if not r:
            raise HTTPException(404, f"Request {ref} not found")
        acc = acc or r["acc_no"]
    if not acc or not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (acc,)):
        raise HTTPException(400, "Enter the account repaired")
    if not (body.get("work_done") or "").strip():
        raise HTTPException(400, "Describe the work done")
    cat = {m["code"]: m for m in db.fetch_all("SELECT code, name, unit, unit_price FROM cis_materials WHERE active")}
    lines = []
    for x in body.get("materials") or []:
        q = float(x.get("qty") or 0)
        if q <= 0:
            continue
        m = cat.get(x.get("code"))
        if not m:
            raise HTTPException(400, f"Unknown material {x.get('code')}")
        lines.append({"code": m["code"], "name": m["name"], "unit": m["unit"], "qty": q, "unit_price": float(m["unit_price"]),
                      "amount": round(q * float(m["unit_price"]), 2)})
    if not lines and body.get("chargeable", True):
        raise HTTPException(400, "Add the materials used (or untick 'charge the customer' for labour-only work)")
    photos = [p for p in (_save_photo(ph) for ph in (body.get("photos") or [])[:4]) if p]
    if not photos:
        raise HTTPException(400, "Take at least one photo of the repair")
    import json
    with db.connect() as c:
        no = next_ref(c, "RP")
        c.execute("""INSERT INTO cis_repairs (repair_no, acc_no, request_ref, plumber, work_done, chargeable, lines, total, photos, latitude, longitude, gps_accuracy)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, acc, ref, by, body["work_done"].strip(), bool(body.get("chargeable", True)), json.dumps(lines),
                   round(sum(x["amount"] for x in lines), 2), json.dumps(photos), body.get("latitude"), body.get("longitude"), body.get("gps_accuracy")))
        for x in lines:
            c.execute("UPDATE cis_materials SET stock_qty = stock_qty - %s WHERE code=%s", (x["qty"], x["code"]))
            c.execute("INSERT INTO cis_store_moves (code, qty, kind, ref, by_user) VALUES (%s,%s,'REPAIR',%s,%s)", (x["code"], -x["qty"], no, by))
        if ref:
            c.execute("""INSERT INTO cis_request_notes (request_id, by_user, note, internal)
                         SELECT id, %s, %s, TRUE FROM cis_requests WHERE ref=%s""",
                      (by, f"Repair {no}: {body['work_done'].strip()} — {len(lines)} material line(s), KES {sum(x['amount'] for x in lines):,.0f}", ref))
        audit("repair", no, "SUBMIT", {"acc_no": acc, "request": ref, "total": sum(x["amount"] for x in lines), "lines": len(lines)}, by, c)
    return {"repair_no": no}


def listing(status: str = "SUBMITTED", acc_no: str = ""):
    w, a = ["TRUE"], []
    if status:
        w.append("r.status=%s"); a.append(status)
    if acc_no:
        w.append("r.acc_no=%s"); a.append(acc_no)
    return plain(db.fetch_all(f"""SELECT r.*, c.name FROM cis_repairs r LEFT JOIN cis_accounts c USING (acc_no)
                                  WHERE {' AND '.join(w)} ORDER BY r.id DESC LIMIT 500""", a))


def decide(no: str, decision: str, note: str | None, by):
    from .billing import create_manual
    by = need_user(by)
    decision = (decision or "").upper()
    if decision not in DECISIONS:
        raise HTTPException(400, "Choose charge, no charge or reject")
    r = db.fetch_one("SELECT * FROM cis_repairs WHERE repair_no=%s", (no,))
    if not r:
        raise HTTPException(404, "Repair not found")
    if r["status"] != "SUBMITTED":
        raise HTTPException(400, "This repair has been decided already")
    not_same(r["plumber"], by, "recorded this repair")
    if decision != "CHARGE" and not (note or "").strip():
        raise HTTPException(400, "Give the reason")
    inv = None
    if decision == "CHARGE":
        if not r["lines"]:
            raise HTTPException(400, "No materials to charge")
        _ensure_type()
        inv = create_manual({"acc_nos": [r["acc_no"]], "lines": [{"bill_type": "REPAIR_MATERIALS", "qty": x["qty"], "rate": x["unit_price"],
                                                                  "description": f"{x['name']} ({x['unit']}) — repair {no}"} for x in r["lines"]]}, by)["invoices"][0]
    with db.connect() as c:
        if decision == "REJECT":
            for x in r["lines"]:
                c.execute("UPDATE cis_materials SET stock_qty = stock_qty + %s WHERE code=%s", (x["qty"], x["code"]))
                c.execute("INSERT INTO cis_store_moves (code, qty, kind, ref, by_user) VALUES (%s,%s,'REPAIR_REVERSED',%s,%s)", (x["code"], x["qty"], no, by))
        c.execute("UPDATE cis_repairs SET status=%s, decided_by=%s, decided_at=now(), decision_note=%s, invoice_no=%s WHERE id=%s",
                  (DECISIONS[decision], by, note, inv, r["id"]))
        audit("repair", no, decision, {"acc_no": r["acc_no"], "invoice": inv, "note": note}, by, c)
    return {"status": DECISIONS[decision], "invoice": inv}
