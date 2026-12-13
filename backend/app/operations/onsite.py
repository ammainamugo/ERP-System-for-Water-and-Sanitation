"""On-site sanitation: exhauster service like ordering a ride. A request (office, web, USSD, WhatsApp, app) gets a quote from the
gazetted tariff by tank size (loads) and distance band; payment by M-Pesa (STK) or a receipt; an invoice (eTIMS-signed with the
other invoices); a scheduling board across the exhauster trucks; the driver's app records pickup and plant discharge with GPS and
photos; the septic / pit register reminds owners when their tank is due.

Rules the roadmap tests:
  * a trip without a discharge record cannot close;
  * the quote matches the tariff (cis.charges: EXH_COMPANY / EXH_COMPANY_INF per load, plus the distance band);
  * the owner is reminded 11 months after the tank was emptied.
"""
from __future__ import annotations

import base64
import math
from datetime import datetime, timedelta

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from . import common as C

CHANNELS = ("OFFICE", "WEB", "USSD", "WHATSAPP", "APP")


# ------------------------------------------------------------------------------------------------ the septic / pit register
def septic(q: str = "", due: bool = False) -> list[dict]:
    rows = db.fetch_all("""SELECT s.*, (SELECT count(*) FROM ops_exhauster_jobs j WHERE j.septic_id=s.id AND j.status='CLOSED') emptied_times
                           FROM ops_septic s WHERE (%s='' OR s.owner ILIKE %s OR s.phone LIKE %s OR s.acc_no=%s) ORDER BY s.last_emptied NULLS FIRST LIMIT 1000""",
                        (q, f"%{q}%", f"%{q}%", q))
    m = int(C.setting("reminder_months"))
    for r in rows:
        r["due_on"] = _add_months(r["last_emptied"], m) if r["last_emptied"] else None
    return [r for r in rows if not due or (r["due_on"] and r["due_on"] <= C.today())]


def _add_months(d, k: int):
    from ..tax import common as TC
    m = TC.add_months(d.replace(day=1), k)
    import calendar
    return m.replace(day=min(d.day, calendar.monthrange(m.year, m.month)[1]))


def save_septic(body: dict, by) -> dict:
    C.user(by)
    if not (body.get("owner") or "").strip():
        raise HTTPException(400, "Enter the owner's name")
    kind = (body.get("kind") or "SEPTIC").upper()
    vals = (kind, body["owner"].strip(), body.get("phone") or None, body.get("acc_no") or None, C.num(body.get("latitude")), C.num(body.get("longitude")),
            body.get("landmark"), C.num(body.get("volume_m3")), bool(body.get("informal")), C.as_date(body.get("last_emptied")))
    if body.get("id"):
        db.execute("""UPDATE ops_septic SET kind=%s, owner=%s, phone=%s, acc_no=%s, latitude=%s, longitude=%s, landmark=%s, volume_m3=%s, informal=%s,
                      last_emptied=COALESCE(%s, last_emptied) WHERE id=%s""", (*vals, int(body["id"])))
        return db.fetch_one("SELECT * FROM ops_septic WHERE id=%s", (int(body["id"]),))
    return db.fetch_one("""INSERT INTO ops_septic (kind, owner, phone, acc_no, latitude, longitude, landmark, volume_m3, informal, last_emptied)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""", vals)


def reminders(on=None, by: str = "system") -> dict:
    """Owners whose tank was emptied the reminder period ago (11 months) get one SMS, once per emptying."""
    on = C.as_date(on, C.today())
    m = int(C.setting("reminder_months"))
    sent = []
    from ..cis import messaging as M
    for s in db.fetch_all("""SELECT * FROM ops_septic WHERE last_emptied IS NOT NULL AND phone IS NOT NULL
                             AND (reminded_at IS NULL OR reminded_at < last_emptied)"""):
        if _add_months(s["last_emptied"], m) > on:
            continue
        with db.connect() as c:
            M.queue_sms(c, s["phone"], f"Your {s['kind'].lower()} tank was last emptied on {s['last_emptied']:%d %b %Y}. Book the exhauster before it overflows: "
                        "reply or call us, or book on the customer portal.", s["acc_no"], "EXHAUSTER_REMINDER", by)
            c.execute("UPDATE ops_septic SET reminded_at=%s WHERE id=%s", (on, s["id"]))
        sent.append(s["id"])
    return {"on": on, "sent": len(sent), "ids": sent}


# ------------------------------------------------------------------------------------------------ quote
def quote(tank_m3, distance_km=None, informal: bool = False, on=None) -> dict:
    """Loads = tank size ÷ truck size (rounded up); each load at the gazetted charge plus the distance band's addition."""
    from ..cis import charges as CH
    tank = C.num(tank_m3)
    if not tank or tank <= 0:
        raise HTTPException(400, "Enter the tank size in m³ (length × width × depth)")
    truck = float(C.setting("truck_m3"))
    loads = max(1, math.ceil(round(tank / truck, 6)))
    code = "EXH_COMPANY_INF" if informal else "EXH_COMPANY"
    ch = CH.charge(code, C.as_date(on, C.today()))
    if not ch:
        raise HTTPException(409, f"The tariff in force has no {code} charge (Settings → Tariff)")
    km = C.num(distance_km) or 0.0
    band = next(b for b in C.setting("distance_bands") if b["up_to_km"] is None or km <= float(b["up_to_km"]))
    per = C.d(ch["amount"]) + C.d(band["add"])
    total = C.d(per * loads)
    basis = (f"{loads} load(s) × KES {C.d(ch['amount']):,.0f} ({ch['name']})" + (f" + KES {C.d(band['add']):,.0f} a load for {km:g} km" if band["add"] else "")
             + f" = KES {total:,.0f}")
    return {"loads": loads, "truck_m3": truck, "charge_code": code, "charge": C.d(ch["amount"]), "band_add": C.d(band["add"]), "per_load": per, "total": total,
            "basis": basis, "bill_type": ch["bill_type"]}


# ------------------------------------------------------------------------------------------------ jobs
def get(ref) -> dict:
    s = str(ref).strip()
    j = db.fetch_one("""SELECT j.*, v.reg_no, s.kind septic_kind, s.last_emptied FROM ops_exhauster_jobs j LEFT JOIN fleet_vehicles v ON v.id=j.vehicle_id
                        LEFT JOIN ops_septic s ON s.id=j.septic_id WHERE """ + ("j.id=%s" if s.isdigit() else "j.no=%s"), (int(s) if s.isdigit() else s,))
    if not j:
        raise HTTPException(404, f"No exhauster job {s}")
    return j


def listing(status: str = "", day=None, driver: str = "") -> list[dict]:
    d = C.as_date(day)
    return db.fetch_all("""SELECT j.*, v.reg_no FROM ops_exhauster_jobs j LEFT JOIN fleet_vehicles v ON v.id=j.vehicle_id
                           WHERE (%s='' OR j.status=%s) AND (%s::date IS NULL OR (j.scheduled_at AT TIME ZONE 'Africa/Nairobi')::date=%s)
                             AND (%s='' OR lower(j.driver)=lower(%s)) ORDER BY j.scheduled_at NULLS LAST, j.created_at DESC LIMIT 500""",
                        (status, status, d, d, driver, driver))


def request(body: dict, by, channel: str = "OFFICE") -> dict:
    by = C.user(by)
    channel = (channel or "OFFICE").upper()
    if channel not in CHANNELS:
        raise HTTPException(400, f"Channel: {', '.join(CHANNELS)}")
    name, phone = (body.get("name") or "").strip(), (body.get("phone") or "").strip()
    if not name or not phone:
        raise HTTPException(400, "Enter the name and phone number")
    if channel != "OFFICE":
        n = db.fetch_one("SELECT count(*) n FROM ops_exhauster_jobs WHERE phone=%s AND status='QUOTED' AND created_at > now() - interval '1 day'", (phone,))["n"]
        if n >= 3:
            raise HTTPException(429, "There are already quotes waiting for this phone: pay one, or call us")
    sep = None
    if body.get("septic_id"):
        sep = db.fetch_one("SELECT * FROM ops_septic WHERE id=%s", (int(body["septic_id"]),))
    if not sep:
        sep = db.fetch_one("SELECT * FROM ops_septic WHERE phone=%s AND (acc_no IS NOT DISTINCT FROM %s) ORDER BY id DESC LIMIT 1", (phone, body.get("acc_no") or None))
    informal = bool(body.get("informal", sep["informal"] if sep else False))
    tank = C.num(body.get("tank_m3")) or (float(sep["volume_m3"]) if sep and sep["volume_m3"] else None)
    q = quote(tank, body.get("distance_km"), informal)
    if not sep:
        sep = save_septic({"owner": name, "phone": phone, "acc_no": body.get("acc_no"), "latitude": body.get("latitude"), "longitude": body.get("longitude"),
                           "landmark": body.get("landmark"), "volume_m3": tank, "informal": informal, "kind": body.get("kind") or "SEPTIC"}, by)
    with db.connect() as c:
        no = C.number("EXH", c)
        c.execute("""INSERT INTO ops_exhauster_jobs (no, channel, septic_id, name, phone, acc_no, latitude, longitude, landmark, access_notes, tank_m3, distance_km,
                                                     trips, quote, quote_basis, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (no, channel, sep["id"], name, phone, body.get("acc_no") or None, C.num(body.get("latitude")) or sep["latitude"],
                   C.num(body.get("longitude")) or sep["longitude"], body.get("landmark") or sep["landmark"], body.get("access_notes"), tank,
                   C.num(body.get("distance_km")), q["loads"], q["total"], q["basis"], by))
    _sms(phone, f"Exhauster quote {no}: {q['basis']}. Pay by M-Pesa (you will get a prompt) or at our office, then we schedule the truck.", body.get("acc_no"), by)
    return {**get(no), "quote_detail": q}


def _sms(phone, text, acc_no, by):
    from ..cis import messaging as M
    with db.connect() as c:
        M.queue_sms(c, phone, text, acc_no, "EXHAUSTER", by)


def pay(ref, body: dict, by) -> dict:
    """STK: the customer's phone is asked to pay (the M-Pesa callback, or the office, confirms). RECEIPT: paid — the invoice is raised."""
    by = C.user(by)
    j = get(ref)
    if j["status"] != "QUOTED":
        raise HTTPException(409, f"{j['no']} is {j['status'].lower()}")
    method = (body.get("method") or "RECEIPT").upper()
    if method == "STK":
        from ..cis import messaging as M
        if not M.mpesa_configured():
            raise HTTPException(409, "M-Pesa is not set up: take the payment at the office and record the receipt")
        res = M.stk_push(body.get("phone") or j["phone"], float(j["quote"]), j["acc_no"] or j["no"], "Exhauster")
        db.execute("UPDATE ops_exhauster_jobs SET payment_ref=%s WHERE id=%s", (f"STK:{res.get('CheckoutRequestID') or ''}", j["id"]))
        return {**get(j["id"]), "stk": {k: res.get(k) for k in ("CheckoutRequestID", "ResponseDescription", "errorMessage")}}
    ref_ = (body.get("ref") or "").strip()
    if not ref_:
        raise HTTPException(400, "Enter the receipt or M-Pesa reference")
    sep = db.fetch_one("SELECT informal FROM ops_septic WHERE id=%s", (j["septic_id"],)) or {}
    q = quote(j["tank_m3"], j["distance_km"], bool(sep.get("informal")))
    from ..cis import billing as B
    B.seed_bill_types()
    db.execute("""INSERT INTO cis_bill_types (code, name, series, cost_centre) VALUES (%s,'Exhauster services','INV','SEWER') ON CONFLICT DO NOTHING""",
               (q["bill_type"],))                            # the gazette's charge, where the old system never billed it
    line = {"bill_type": q["bill_type"], "charge_code": q["charge_code"], "qty": q["loads"], "rate": float(q["per_load"]),
            "description": f"Exhauster {j['no']}: {q['basis']}"}
    inv = B.create_manual({"acc_nos": [j["acc_no"]] if j["acc_no"] else [], "customer": None if j["acc_no"] else j["name"], "lines": [line],
                           "note": f"Exhauster job {j['no']}; paid {ref_}"}, by)
    db.execute("UPDATE ops_exhauster_jobs SET status='PAID', payment_ref=%s, invoice_no=%s WHERE id=%s", (ref_[:60], inv["invoices"][0], j["id"]))
    return get(j["id"])


def schedule(ref, body: dict, by) -> dict:
    by = C.user(by)
    j = get(ref)
    if j["status"] not in ("PAID", "SCHEDULED"):
        raise HTTPException(409, "A job is scheduled once it is paid")
    v = db.fetch_one("SELECT * FROM fleet_vehicles WHERE id=%s", (int(body.get("vehicle_id") or 0),))
    if not v or v["kind"] != "EXHAUSTER" or v["status"] != "ACTIVE":
        raise HTTPException(400, "Choose an exhauster truck that is in service")
    at = C.as_dt(body.get("scheduled_at"))
    driver = (body.get("driver") or "").strip()
    if not at or not driver:
        raise HTTPException(400, "Choose the time and the driver")
    from ..fleet import register as FR
    FR.can_drive(driver, at.astimezone(C.EAT).date())
    slot = timedelta(hours=float(C.setting("slot_hours")))
    clash = db.fetch_one("""SELECT no, scheduled_at FROM ops_exhauster_jobs WHERE vehicle_id=%s AND id<>%s AND status IN ('SCHEDULED','ON_SITE')
                            AND scheduled_at > %s AND scheduled_at < %s""", (v["id"], j["id"], at - slot, at + slot))
    if clash:
        raise HTTPException(409, f"{v['reg_no']} is booked for {clash['no']} at {clash['scheduled_at'].astimezone(C.EAT):%H:%M}: choose another time or truck")
    db.execute("UPDATE ops_exhauster_jobs SET status='SCHEDULED', vehicle_id=%s, driver=%s, scheduled_at=%s WHERE id=%s", (v["id"], driver, at, j["id"]))
    _sms(j["phone"], f"Exhauster {j['no']}: truck {v['reg_no']} will come on {at.astimezone(C.EAT):%a %d %b at %H:%M}. Keep the access clear.", j["acc_no"], by)
    return get(j["id"])


def _photo(j: dict, photo, stage: str, by: str) -> str | None:
    if not photo:
        return None
    raw = photo if isinstance(photo, bytes) else base64.b64decode(str(photo).split(",", 1)[-1])
    doc = dms.add(raw, f"{j['no']}-{stage}.jpg", "OPS_PHOTO", by, title=f"{j['no']} {stage}", links=[("EXHAUSTER_JOB", j["no"])])
    return doc["doc_no"]


def _driver(j: dict, by: str, for_driver: bool):
    if not for_driver and (j["driver"] or "").lower() != by.lower():
        raise HTTPException(403, f"{j['no']} is {j['driver']}'s job")


def pickup(ref, body: dict, by, for_driver: bool = False) -> dict:
    by = C.user(by)
    j = get(ref)
    if j["status"] != "SCHEDULED":
        raise HTTPException(409, f"{j['no']} is {j['status'].lower()}")
    _driver(j, by, for_driver)
    if body.get("latitude") in (None, "") or not body.get("photo"):
        raise HTTPException(400, "Pickup needs the GPS position and a photo of the tank")
    doc = _photo(j, body.get("photo"), "pickup", by)
    db.execute("""UPDATE ops_exhauster_jobs SET status='ON_SITE', pickup_at=%s, pickup_lat=%s, pickup_lon=%s, pickup_photo=%s WHERE id=%s""",
               (C.as_dt(body.get("at"), C.now()), C.num(body["latitude"]), C.num(body.get("longitude")), doc, j["id"]))
    return get(j["id"])


def discharge(ref, body: dict, by, for_driver: bool = False) -> dict:
    """At the treatment works (never anywhere else): the works, the volume, GPS and a photo."""
    by = C.user(by)
    j = get(ref)
    if j["status"] != "ON_SITE":
        raise HTTPException(409, "Discharge follows the pickup")
    _driver(j, by, for_driver)
    from . import production as PD
    w = PD.works_get(body.get("works"))
    if w["kind"] != "STP":
        raise HTTPException(400, f"{w['name']} is not a sewage treatment works: discharge only at the ponds or the treatment works")
    m3 = C.num(body.get("m3"))
    if not m3 or m3 <= 0 or body.get("latitude") in (None, "") or not body.get("photo"):
        raise HTTPException(400, "Discharge needs the volume, the GPS position and a photo at the plant")
    if w["latitude"] is not None:
        far = C.metres(body["latitude"], body.get("longitude"), w["latitude"], w["longitude"])
        if far > 500:
            raise HTTPException(409, f"The phone is {far:,.0f} m from {w['name']}: discharge is recorded at the plant")
    doc = _photo(j, body.get("photo"), "discharge", by)
    db.execute("""UPDATE ops_exhauster_jobs SET status='DISCHARGED', discharge_at=%s, discharge_works=%s, discharge_m3=%s, discharge_lat=%s, discharge_lon=%s,
                  discharge_photo=%s WHERE id=%s""", (C.as_dt(body.get("at"), C.now()), w["code"], m3, C.num(body["latitude"]), C.num(body.get("longitude")), doc, j["id"]))
    return get(j["id"])


def close(ref, by) -> dict:
    """Closed only with a discharge record; the tank's last emptying moves to the pickup day (the reminder clock restarts)."""
    by = C.user(by)
    j = get(ref)
    if j["status"] == "CLOSED":
        raise HTTPException(409, "Already closed")
    if not j["discharge_at"] or not j["discharge_works"]:
        raise HTTPException(409, f"{j['no']} has no discharge record: a trip without a discharge at the treatment works cannot close")
    with db.connect() as c:
        c.execute("UPDATE ops_exhauster_jobs SET status='CLOSED', closed_at=now() WHERE id=%s", (j["id"],))
        if j["septic_id"]:
            c.execute("UPDATE ops_septic SET last_emptied=%s, reminded_at=NULL WHERE id=%s", (j["pickup_at"].astimezone(C.EAT).date(), j["septic_id"]))
    _sms(j["phone"], f"Exhauster {j['no']} is done. Thank you. Reply 1–5 to rate the service.", j["acc_no"], by)
    return get(j["id"])


def cancel(ref, by, note: str) -> dict:
    by = C.user(by)
    j = get(ref)
    if j["status"] not in ("QUOTED", "PAID", "SCHEDULED"):
        raise HTTPException(409, f"{j['no']} is {j['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    if j["status"] != "QUOTED":
        raise HTTPException(409, "The job is paid: cancel its invoice (with approval) and refund, then cancel the job")
    db.execute("UPDATE ops_exhauster_jobs SET status='CANCELLED', comment=%s, closed_at=now() WHERE id=%s", (note, j["id"]))
    return get(j["id"])


def board(day=None) -> dict:
    """The day across the exhauster trucks: who goes where, when."""
    d = C.as_date(day, C.today())
    trucks = db.fetch_all("SELECT id, reg_no, make, model, status FROM fleet_vehicles WHERE kind='EXHAUSTER' AND status<>'DISPOSED' ORDER BY reg_no")
    jobs = listing("", d)
    waiting = listing("PAID")
    for t in trucks:
        t["jobs"] = [j for j in jobs if j["vehicle_id"] == t["id"]]
    return {"day": d, "trucks": trucks, "waiting": waiting, "quoted": listing("QUOTED")}
