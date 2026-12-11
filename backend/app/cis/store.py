"""Store: materials and fittings catalogue and stock, requisitions raised automatically for paid connections and
replacements, issuing (meter serial + materials) and meter serial swaps after installation errors.

v4.29: quantities and their cost live in the stores ledger (app/inventory): receiving here is a receipt without an order into the
default store, and issuing a requisition takes each material (and a meter bought into the stores under an item) out of it at cost,
charged to the job. Quantities counted before v4.29 wait in legacy_qty until they are taken on (Inventory → Overview)."""
from fastapi import HTTPException

from .. import db
from .common import audit, need_user, next_ref, plain

# Typical new-connection items (prices are placeholders to be set by the store)
DEFAULT_MATERIALS = [
    ("SADDLE-63-20", "Saddle clamp 63 x 20 mm (1/2\")", "pc", 450), ("SADDLE-90-25", "Saddle clamp 90 x 25 mm (3/4\")", "pc", 650),
    ("FERRULE-20", "Ferrule / tapping 1/2\"", "pc", 350), ("PE-20", "HDPE pipe 20 mm (1/2\") PN12.5", "m", 95), ("PE-25", "HDPE pipe 25 mm (3/4\") PN12.5", "m", 140),
    ("PE-32", "HDPE pipe 32 mm (1\") PN12.5", "m", 210), ("GV-20", "Gate valve 1/2\" brass", "pc", 650), ("GV-25", "Gate valve 3/4\" brass", "pc", 950),
    ("GV-32", "Gate valve 1\" brass", "pc", 1500), ("NRV-20", "Non-return valve 1/2\"", "pc", 700), ("ADPT-M-20", "Male adaptor 20 mm x 1/2\"", "pc", 120),
    ("ADPT-F-20", "Female adaptor 20 mm x 1/2\"", "pc", 130), ("ELBOW-20", "Elbow 20 mm compression", "pc", 180), ("TEE-20", "Tee 20 mm compression", "pc", 220),
    ("NIPPLE-20", "Hex nipple 1/2\" GI", "pc", 80), ("UNION-20", "Union 1/2\" GI", "pc", 250), ("SOCKET-20", "Socket 1/2\" GI", "pc", 60),
    ("METER-BOX", "Meter chamber / box with lid", "pc", 2500), ("SLEEVE-50", "PVC sleeve 50 mm (road crossing)", "m", 220), ("TAPE", "PTFE thread tape", "pc", 50),
]


def seed():
    if db.fetch_one("SELECT 1 FROM cis_materials LIMIT 1"):
        return
    for code, name, unit, price in DEFAULT_MATERIALS:
        db.execute("INSERT INTO cis_materials (code, name, unit, unit_price) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (code, name, unit, price))


def materials(active_only: bool = False):
    seed()
    rows = db.fetch_all("SELECT * FROM cis_materials" + (" WHERE active" if active_only else "") + " ORDER BY code")
    for r in rows:
        r["ledger_qty"], r["stock_qty"] = r["stock_qty"], (r["stock_qty"] or 0) + (r["legacy_qty"] or 0)
    return plain(rows)


def save_material(body: dict, by):
    by = need_user(by)
    code = str(body.get("code") or "").strip().upper()
    if not code or not (body.get("name") or "").strip():
        raise HTTPException(400, "Enter the item code and name")
    db.execute("""INSERT INTO cis_materials (code, name, unit, unit_price, reorder_level, active) VALUES (%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, unit=EXCLUDED.unit, unit_price=EXCLUDED.unit_price,
                  reorder_level=EXCLUDED.reorder_level, active=EXCLUDED.active""",
               (code, body["name"], body.get("unit") or "pc", float(body.get("unit_price") or 0), float(body.get("reorder_level") or 0), body.get("active", True)))
    audit("material", code, "SAVE", body, by)
    return {"code": code}


def receive_stock(body: dict, by):
    """Stock received at the store without an order (an order's goods are received in Inventory, with inspection)."""
    from ..inventory import ledger as INV
    by = need_user(by)
    lines = [{"code": l["code"], "qty": l.get("qty"), "unit_cost": l.get("unit_cost")} for l in body.get("lines") or [] if float(l.get("qty") or 0) > 0]
    out = INV.receive_direct({"lines": lines, "reason": f"Received at the store{(': ' + body['ref']) if body.get('ref') else ' (no order)'}"}, by)
    audit("store", body.get("ref") or out["doc_no"], "RECEIVE", {"lines": lines, "doc_no": out["doc_no"]}, by)
    return {"ok": True, "doc_no": out["doc_no"]}


def raise_requisition(c, job_id, application_id, acc_no, outlet_size, bom: list, by) -> int:
    no = next_ref(c, "SRQ")
    rid = c.execute("INSERT INTO cis_store_requisitions (req_no, job_id, application_id, acc_no, raised_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (no, job_id, application_id, acc_no, by)).fetchone()[0]
    c.execute("INSERT INTO cis_store_lines (req_id, line, item, description, unit, qty) VALUES (%s,1,'METER',%s,'pc',1)",
              (rid, f"Water meter {outlet_size or ''}\"".strip()))
    for i, b in enumerate(bom, 2):
        c.execute("INSERT INTO cis_store_lines (req_id, line, item, description, unit, qty) VALUES (%s,%s,%s,%s,%s,%s)",
                  (rid, i, b["code"], b.get("name"), b.get("unit"), b["qty"]))
    audit("store", no, "RAISE", {"job_id": job_id, "acc_no": acc_no, "lines": len(bom) + 1}, by, c)
    return rid


def requisitions(status: str = ""):
    w, a = ("r.status=%s", [status]) if status else ("TRUE", [])
    rows = db.fetch_all(f"""SELECT r.*, j.job_no, j.kind, j.status job_status, c.name, c.zone, c.route, ap.app_no,
                                   (SELECT count(*) FROM cis_store_lines l WHERE l.req_id=r.id) lines
                            FROM cis_store_requisitions r LEFT JOIN cis_meter_jobs j ON j.id=r.job_id
                            LEFT JOIN cis_accounts c ON c.acc_no=r.acc_no LEFT JOIN cis_applications ap ON ap.id=r.application_id
                            WHERE {w} ORDER BY r.id DESC LIMIT 300""", a)
    return plain(rows)


def requisition(rid: int):
    r = db.fetch_one("SELECT * FROM cis_store_requisitions WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Requisition not found")
    lines = db.fetch_all("""SELECT l.*, m.stock_qty, m.unit_price FROM cis_store_lines l LEFT JOIN cis_materials m ON m.code=l.item
                            WHERE l.req_id=%s ORDER BY line""", (rid,))
    return {"requisition": plain(r), "lines": plain(lines)}


def issue(rid: int, serial: str, technician: str | None, by):
    """Issue the meter (by serial, from the meter stock) and every material; the job moves to the technician."""
    from .ops import issue as issue_meter
    by = need_user(by)
    d = requisition(rid)
    r = d["requisition"]
    if r["status"] != "RAISED":
        raise HTTPException(400, "This requisition has been issued or cancelled")
    from ..inventory import common as IC
    from ..inventory import issues as INV
    from ..inventory import ledger as INVL
    from .ops import job_no_of, serial as serial_info
    store = IC.setting("default_store")
    mats = [{"code": l["item"], "qty": l["qty"]} for l in d["lines"] if l["item"] != "METER"]
    short = [(l, INVL.on_hand(l["code"], store)) for l in mats]
    short = [(l, h) for l, h in short if float(h) < float(l["qty"])]
    if short:
        raise HTTPException(400, f"Not enough in store {store}: " + ", ".join(f"{l['code']} ({float(h):g} of {float(l['qty']):g})" for l, h in short)
                            + ". Stock counted before the stores ledger is taken on first (Inventory → Overview).")
    m = serial_info(serial) if serial else None
    if m and m.get("item"):                                 # a meter bought into the stores: it leaves at its cost too
        if (m.get("store") or store) != store or m["status"] != "IN_STORE":
            raise HTTPException(409, f"Meter {serial} is not in store {store}")
    if r["job_id"]:
        issue_meter(int(r["job_id"]), serial, technician, by, from_store=True)
    job_no = job_no_of(r["job_id"])
    if m and m.get("item"):
        mats.append({"code": m["item"], "qty": 1, "serials": [serial.upper()]})
    with db.connect() as c:
        if mats:
            INV.book_issue(c, store, "JOB" if job_no else "WORK", job_no or r["req_no"], {}, mats, by, IC.today(), technician,
                           note=r["req_no"], serials_done=True)
        for l in d["lines"]:
            if l["item"] == "METER":
                c.execute("UPDATE cis_store_lines SET issued_qty=1, serial=%s WHERE req_id=%s AND line=%s", (serial.upper(), rid, l["line"]))
                continue
            c.execute("INSERT INTO cis_store_moves (code, qty, kind, ref, by_user) VALUES (%s,%s,'ISSUE',%s,%s)", (l["item"], -float(l["qty"]), r["req_no"], by))
            c.execute("UPDATE cis_store_lines SET issued_qty=qty WHERE req_id=%s AND line=%s", (rid, l["line"]))
        c.execute("UPDATE cis_store_requisitions SET status='ISSUED', issued_by=%s, issued_at=now(), issued_to=%s WHERE id=%s", (by, technician, rid))
        if r["application_id"]:
            c.execute("UPDATE cis_applications SET status='INSTALLING' WHERE id=%s AND status='PAID'", (r["application_id"],))
        audit("store", r["req_no"], "ISSUE", {"serial": serial, "technician": technician}, by, c)
    return {"ok": True}


def swap_serial(jid: int, new_serial: str, reason: str, by):
    """Correct the meter serial recorded at installation (wrong meter captured, or meters swapped on the ground)."""
    by = need_user(by)
    j = db.fetch_one("SELECT * FROM cis_meter_jobs WHERE id=%s", (jid,))
    if not j or j["status"] not in ("ISSUED", "ASSIGNED", "INSTALLED"):
        raise HTTPException(400, "Only an issued or installed meter can be swapped")
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for the swap")
    new_serial = (new_serial or "").strip().upper()
    m = db.fetch_one("SELECT * FROM cis_meter_stock WHERE serial=%s", (new_serial,))
    if not m:
        raise HTTPException(400, f"{new_serial} is not in the meter register")
    if m["status"] not in ("IN_STORE", "ISSUED") or (m["status"] == "ISSUED" and m["job_id"] not in (None, jid)):
        raise HTTPException(400, f"{new_serial} is {m['status'].lower().replace('_', ' ')} on another job")
    old = j["new_meter_no"]
    with db.connect() as c:
        if old:
            c.execute("UPDATE cis_meter_stock SET status='IN_STORE', job_id=NULL, acc_no=NULL, note=%s, updated_at=now() WHERE serial=%s",
                      (f"returned: serial swap on {j['job_no']}", old))
        c.execute("UPDATE cis_meter_stock SET status=%s, job_id=%s, acc_no=%s, note=NULL, updated_at=now() WHERE serial=%s",
                  ("INSTALLED" if j["status"] == "INSTALLED" else "ISSUED", jid, j["acc_no"], new_serial))
        c.execute("UPDATE cis_meter_jobs SET new_meter_no=%s WHERE id=%s", (new_serial, jid))
        c.execute("UPDATE cis_store_lines SET serial=%s WHERE item='METER' AND req_id IN (SELECT id FROM cis_store_requisitions WHERE job_id=%s)", (new_serial, jid))
        if j["status"] == "INSTALLED" and j["acc_no"]:
            c.execute("UPDATE cis_accounts SET meter_no=%s, updated_by=%s, updated_at=now() WHERE acc_no=%s", (new_serial, by, j["acc_no"]))
            c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,'meter_no',%s,%s,%s,%s)",
                      (j["acc_no"], old, new_serial, f"serial swap on {j['job_no']}: {reason}", by))
        audit("meter_job", j["job_no"], "SWAP_SERIAL", {"from": old, "to": new_serial, "reason": reason}, by, c)
    return {"ok": True, "from": old, "to": new_serial}

