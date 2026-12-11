"""Meter stock, meter replacement / installation jobs and the meter location map.

Job flow: REQUESTED (requisition, e.g. from the servicing queue when a meter cannot be repaired) -> APPROVED by a
second person (or REJECTED) -> ISSUED (a meter serial leaves the store) -> ASSIGNED (technician and date) ->
INSTALLED in the field with the old meter's final reading, the new meter's initial reading, GPS position and two
photos: the installation on the ground, and the account number marked at the premises. Installing updates the
customer account (meter, GPS, starting reading) and closes the servicing request.
"""
from datetime import date, datetime

from fastapi import HTTPException

from .. import db
from .common import audit, need_user, next_ref, not_same, plain
from .readings import _save_photo

OPEN = ("REQUESTED", "APPROVED", "ISSUED", "ASSIGNED")
KENYA = "latitude BETWEEN -5 AND 5.5 AND longitude BETWEEN 33.5 AND 42 AND latitude <> 0"


# ------------------------------------------------------------------ stock
def stock(status: str = "", q: str = ""):
    w, a = ["TRUE"], []
    if status:
        w.append("status=%s"); a.append(status)
    if q:
        w.append("(serial ILIKE %s OR acc_no ILIKE %s OR batch ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"SELECT * FROM cis_meter_stock WHERE {' AND '.join(w)} ORDER BY updated_at DESC LIMIT 500", a)
    counts = db.fetch_all("SELECT status, size, count(*) n FROM cis_meter_stock GROUP BY 1, 2 ORDER BY 1, 2")
    return {"rows": plain(rows), "counts": plain(counts)}


def receive(body: dict, by: str | None):
    """Receive meters into the store: serials one per line (or a range)."""
    by = need_user(by)
    serials = [s.strip().upper() for s in str(body.get("serials") or "").replace(",", "\n").splitlines() if s.strip()]
    if body.get("from") and body.get("to"):
        f, t = str(body["from"]).strip(), str(body["to"]).strip()
        pre = f.rstrip("0123456789")
        nf, nt = int(f[len(pre):]), int(t[len(pre):])
        if nt < nf or nt - nf > 5000:
            raise HTTPException(400, "Check the serial range (at most 5,000 meters at a time)")
        w = len(f) - len(pre)
        serials += [f"{pre}{i:0{w}d}" for i in range(nf, nt + 1)]
    if not serials:
        raise HTTPException(400, "Enter the meter serial numbers")
    added = 0
    with db.connect() as conn:
        for s in dict.fromkeys(serials):
            r = conn.execute("""INSERT INTO cis_meter_stock (serial, make, model, size, dials, batch, received_on, received_by)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (serial) DO NOTHING""",
                             (s, body.get("make"), body.get("model"), body.get("size"), body.get("dials"), body.get("batch"),
                              body.get("received_on") or date.today(), by))
            added += r.rowcount
        audit("meter_stock", body.get("batch") or "-", "RECEIVE", {"count": added, "size": body.get("size")}, by, conn)
    return {"received": added, "duplicates": len(set(serials)) - added}


def set_stock_status(serial: str, status: str, note: str | None, by: str | None):
    by = need_user(by)
    if status not in ("IN_STORE", "FAULTY", "RETIRED"):
        raise HTTPException(400, "A meter can be returned to the store, marked faulty or retired here")
    db.execute("UPDATE cis_meter_stock SET status=%s, note=%s, updated_at=now() WHERE serial=%s", (status, note, serial))
    audit("meter_stock", serial, status, {"note": note}, by)
    return {"ok": True}


# ------------------------------------------------------------------ jobs
def jobs(status: str = "", kind: str = "", q: str = "", technician: str = "", limit: int = 300):
    w, a = ["TRUE"], []
    if status == "OPEN":
        w.append("j.status = ANY(%s)"); a.append(list(OPEN))
    elif status:
        w.append("j.status=%s"); a.append(status)
    if kind:
        w.append("j.kind=%s"); a.append(kind)
    if technician:
        w.append("lower(j.technician)=lower(%s)"); a.append(technician)
    if q:
        w.append("(j.job_no ILIKE %s OR j.acc_no ILIKE %s OR c.name ILIKE %s OR j.new_meter_no ILIKE %s)"); a += [f"%{q}%"] * 4
    rows = db.fetch_all(f"""SELECT j.*, coalesce(c.name, ap.name) name, coalesce(c.zone, ap.zone) zone, coalesce(c.route, ap.route) route,
                                   coalesce(c.plot_no, ap.plot_no) plot_no, coalesce(c.landmark, ap.landmark) landmark,
                                   coalesce(c.latitude, ap.latitude) acc_lat, coalesce(c.longitude, ap.longitude) acc_lon, c.mobile
                            FROM cis_meter_jobs j LEFT JOIN cis_accounts c ON c.acc_no=j.acc_no
                            LEFT JOIN cis_applications ap ON ap.id=j.application_id
                            WHERE {' AND '.join(w)} ORDER BY j.id DESC LIMIT %s""", (*a, limit))
    counts = db.fetch_all("SELECT status, count(*) n FROM cis_meter_jobs GROUP BY 1")
    return {"rows": plain(rows), "counts": {r["status"]: r["n"] for r in counts}}


def job(jid: int):
    r = db.fetch_one("SELECT * FROM cis_meter_jobs WHERE id=%s", (jid,))
    if not r:
        raise HTTPException(404, "Job not found")
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (r["acc_no"],)) if r["acc_no"] else None
    app = db.fetch_one("SELECT * FROM cis_applications WHERE id=%s", (r["application_id"],)) if r["application_id"] else None
    trail = db.fetch_all("SELECT * FROM cis_audit WHERE entity='meter_job' AND ref=%s ORDER BY at", (r["job_no"],))
    return {"job": plain(r), "account": plain(acc), "application": plain(app), "trail": plain(trail)}


def _get(jid):
    r = db.fetch_one("SELECT * FROM cis_meter_jobs WHERE id=%s", (jid,))
    if not r:
        raise HTTPException(404, "Job not found")
    return r


def requisition(body: dict, by: str | None, conn=None):
    """Request a meter replacement (or a meter for a new connection)."""
    by = need_user(by)
    kind = body.get("kind") or "REPLACEMENT"
    acc = None
    if body.get("acc_no"):
        acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (body["acc_no"],))
        if not acc:
            raise HTTPException(404, "Account not found")
        if db.fetch_one("SELECT job_no FROM cis_meter_jobs WHERE acc_no=%s AND status = ANY(%s)", (acc["acc_no"], list(OPEN))):
            raise HTTPException(400, "This account already has an open meter job")
    elif kind != "NEW_CONNECTION":
        raise HTTPException(400, "Choose the account")
    if not (body.get("reason") or "").strip():
        raise HTTPException(400, "Give the reason")

    def go(c):
        no = next_ref(c, "MRQ")
        jid = c.execute("""INSERT INTO cis_meter_jobs (job_no, kind, acc_no, application_id, service_request_id, reason, priority,
                               old_meter_no, old_last_reading, requested_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, kind, acc["acc_no"] if acc else None, body.get("application_id"), body.get("service_request_id"),
                         body["reason"], body.get("priority") or "NORMAL", acc["meter_no"] if acc else None,
                         acc["last_reading"] if acc else None, by)).fetchone()[0]
        if body.get("service_request_id"):
            c.execute("UPDATE cis_service_requests SET status='REPLACE', outcome=coalesce(outcome, %s), closed_at=now(), closed_by=%s "
                      "WHERE id=%s", (f"replacement {no}", by, body["service_request_id"]))
        audit("meter_job", no, "REQUEST", {"kind": kind, "acc_no": body.get("acc_no"), "reason": body["reason"]}, by, c)
        return {"id": jid, "job_no": no}
    if conn is not None:
        return go(conn)
    with db.connect() as c:
        return go(c)


def decide(jid: int, approve: bool, note: str | None, by: str | None):
    by = need_user(by)
    j = _get(jid)
    if j["status"] != "REQUESTED":
        raise HTTPException(400, "Only a requested job can be approved or rejected")
    not_same(j["requested_by"], by, "requested this meter")
    st = "APPROVED" if approve else "REJECTED"
    db.execute("UPDATE cis_meter_jobs SET status=%s, approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s", (st, by, note, jid))
    audit("meter_job", j["job_no"], st, {"note": note}, by)
    return {"ok": True}


def issue(jid: int, serial: str, technician: str | None, by: str | None, from_store: bool = False):
    """Store issues a meter from stock to the job (and, optionally, to the technician)."""
    by = need_user(by)
    from ..auth.workload import require_active
    require_active(technician, "technician")
    j = _get(jid)
    if not from_store and db.fetch_one("SELECT req_no FROM cis_store_requisitions WHERE job_id=%s AND status='RAISED'", (jid,)):
        raise HTTPException(400, "This job has a store requisition (meter and materials): issue it from the store")
    if j["status"] != "APPROVED":
        raise HTTPException(400, "The requisition must be approved before a meter is issued")
    serial = (serial or "").strip().upper()
    m = db.fetch_one("SELECT * FROM cis_meter_stock WHERE serial=%s", (serial,))
    if not m:
        raise HTTPException(400, f"Meter {serial} is not in the stock register: receive it first")
    if m["status"] != "IN_STORE":
        raise HTTPException(400, f"Meter {serial} is {m['status'].lower().replace('_', ' ')}")
    with db.connect() as c:
        c.execute("UPDATE cis_meter_stock SET status='ISSUED', job_id=%s, acc_no=%s, updated_at=now() WHERE serial=%s", (jid, j["acc_no"], serial))
        c.execute("""UPDATE cis_meter_jobs SET status=%s, new_meter_no=%s, issued_by=%s, issued_at=now(),
                     technician=coalesce(%s, technician), assigned_by=%s, assigned_at=%s WHERE id=%s""",
                  ("ASSIGNED" if technician else "ISSUED", serial, by, technician, by if technician else None,
                   datetime.now() if technician else None, jid))
        audit("meter_job", j["job_no"], "ISSUE", {"serial": serial, "technician": technician}, by, c)
    return {"ok": True}


def assign(jid: int, technician: str, scheduled_for: str | None, by: str | None):
    by = need_user(by)
    j = _get(jid)
    if j["status"] not in ("ISSUED", "ASSIGNED"):
        raise HTTPException(400, "Issue the meter before assigning the installation")
    from ..auth.workload import require_active
    if not technician:
        raise HTTPException(400, "Choose the technician")
    require_active(technician, "technician")
    db.execute("UPDATE cis_meter_jobs SET status='ASSIGNED', technician=%s, scheduled_for=%s, assigned_by=%s, assigned_at=now() WHERE id=%s",
               (technician, scheduled_for or None, by, jid))
    db.execute("UPDATE cis_meter_stock SET updated_at=now(), note=%s WHERE serial=%s", (f"with {technician}", j["new_meter_no"]))
    audit("meter_job", j["job_no"], "ASSIGN", {"technician": technician, "scheduled_for": scheduled_for}, by)
    return {"ok": True}


def install(jid: int, body: dict, by: str | None):
    """Field installation: readings, GPS and the two proof photos are required."""
    by = need_user(by)
    j = _get(jid)
    if j["status"] != "ASSIGNED":
        raise HTTPException(400, "This job is not waiting for installation")
    if j["technician"] and j["technician"].lower() != by.lower() and not body.get("on_behalf"):
        raise HTTPException(403, f"This job is assigned to {j['technician']}")
    lat, lon = body.get("latitude"), body.get("longitude")
    if lat in (None, "") or lon in (None, ""):
        raise HTTPException(400, "The GPS position of the meter is required: turn on location and try again")
    if not body.get("photo_install") or not body.get("photo_marking"):
        raise HTTPException(400, "Two photos are required: the installed meter on the ground, and the account number marked at the premises")
    if body.get("initial_reading") in (None, ""):
        raise HTTPException(400, "Enter the new meter's starting reading")
    if j["kind"] == "REPLACEMENT" and body.get("old_final_reading") in (None, "") and not body.get("old_unreadable"):
        raise HTTPException(400, "Enter the old meter's final reading, or tick that it could not be read")
    if (body.get("serial") or j["new_meter_no"] or "").strip().upper() != (j["new_meter_no"] or "").upper():
        raise HTTPException(400, f"The meter installed must be the one issued: {j['new_meter_no']}")
    p_inst, p_mark, p_old = _save_photo(body["photo_install"]), _save_photo(body["photo_marking"]), _save_photo(body.get("photo_old"))
    init = float(body["initial_reading"])
    old_final = None if body.get("old_final_reading") in (None, "") else float(body["old_final_reading"])
    carry = None
    with db.connect() as c:
        c.execute("""UPDATE cis_meter_jobs SET status='INSTALLED', old_final_reading=%s, initial_reading=%s, latitude=%s, longitude=%s,
                     gps_accuracy=%s, photo_install=%s, photo_marking=%s, photo_old=%s, installed_by=%s, installed_at=now(),
                     install_note=%s WHERE id=%s""",
                  (old_final, init, lat, lon, body.get("gps_accuracy"), p_inst, p_mark, p_old, by, body.get("note"), jid))
        c.execute("UPDATE cis_meter_stock SET status='INSTALLED', acc_no=%s, note=NULL, updated_at=now() WHERE serial=%s",
                  (j["acc_no"], j["new_meter_no"]))
        if j["old_meter_no"]:
            c.execute("UPDATE cis_meter_stock SET status='RETIRED', note=%s, updated_at=now() WHERE serial=%s",
                      (f"removed by {j['job_no']}", j["old_meter_no"]))
        if j["acc_no"]:
            acc = c.execute("SELECT last_reading, meter_no FROM cis_accounts WHERE acc_no=%s", (j["acc_no"],)).fetchone()
            last = acc[0]
            if old_final is not None and last is not None and old_final >= float(last):
                carry = round(old_final - float(last), 3)       # water used on the old meter since its last billed reading
            c.execute("""UPDATE cis_accounts SET meter_no=%s, meter_status='WORKING', meter_installed_on=current_date, last_reading=%s,
                         last_reading_date=current_date, carry_m3=coalesce(carry_m3,0) + %s, latitude=%s, longitude=%s,
                         updated_by=%s, updated_at=now() WHERE acc_no=%s""",
                      (j["new_meter_no"], init, carry or 0, lat, lon, by, j["acc_no"]))
            for field, old, new in (("meter_no", acc[1], j["new_meter_no"]), ("last_reading", last, init)):
                c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
                          (j["acc_no"], field, None if old is None else str(old), str(new), f"meter job {j['job_no']}", by))
            c.execute("UPDATE cis_service_requests SET status='DONE', outcome=coalesce(outcome,'') || ' meter replaced', closed_at=now(), "
                      "closed_by=%s WHERE acc_no=%s AND status IN ('QUEUED','ASSIGNED','REPLACE')", (by, j["acc_no"]))
        audit("meter_job", j["job_no"], "INSTALL", {"serial": j["new_meter_no"], "initial": init, "old_final": old_final,
                                                    "carry_m3": carry, "gps": [lat, lon, body.get("gps_accuracy")]}, by, c)
    if j["application_id"]:
        from .customers import activate_after_install
        activate_after_install(j["application_id"], jid, by)
    return {"ok": True, "carry_m3": carry}


def cancel(jid: int, reason: str, by: str | None):
    by = need_user(by)
    j = _get(jid)
    if j["status"] not in OPEN:
        raise HTTPException(400, "Only an open job can be cancelled")
    with db.connect() as c:
        c.execute("UPDATE cis_meter_jobs SET status='CANCELLED', decision_note=%s WHERE id=%s", (reason, jid))
        if j["new_meter_no"]:
            c.execute("UPDATE cis_meter_stock SET status='IN_STORE', job_id=NULL, acc_no=NULL, note='returned', updated_at=now() WHERE serial=%s",
                      (j["new_meter_no"],))
        audit("meter_job", j["job_no"], "CANCEL", {"reason": reason}, by, c)
    return {"ok": True}


def technicians():
    return plain(db.fetch_all("""SELECT u.username, u.full_name, p.name profile FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                                 WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND (p.rights ? 'meters' AND p.rights->'meters' ? 'edit') ORDER BY u.full_name"""))


# ------------------------------------------------------------------ map
def map_points(layer: str = "status", zone: str = "", route: str = "", q: str = ""):
    """Every account with a GPS position, with what each map layer needs (kept small: 10,000+ points)."""
    w, a = [KENYA.replace("latitude", "c.latitude").replace("longitude", "c.longitude")], []
    if zone:
        w.append("c.zone=%s"); a.append(zone)
    if route:
        w.append("c.route=%s"); a.append(route)
    if q:
        w.append("(c.acc_no ILIKE %s OR c.name ILIKE %s OR c.meter_no ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"""SELECT c.acc_no a, c.name n, c.meter_no m, c.status s, c.meter_role r, c.zone z, c.route rt,
                                   round(c.latitude::numeric, 6)::float y, round(c.longitude::numeric, 6)::float x
                            FROM cis_accounts c WHERE {' AND '.join(w)}""", a)
    extra = {}
    if layer == "debt":
        from .common import balances
        bal = balances([r["a"] for r in rows])
        extra = {k: float(v["balance"]) for k, v in bal.items()}
    elif layer == "work":
        for r in db.fetch_all("SELECT acc_no, 'meter job' w FROM cis_meter_jobs WHERE status = ANY(%s)", (list(OPEN),)):
            extra[r["acc_no"]] = r["w"]
        for r in db.fetch_all("SELECT acc_no, 'servicing' w FROM cis_service_requests WHERE status IN ('QUEUED','ASSIGNED')"):
            extra.setdefault(r["acc_no"], r["w"])
        for r in db.fetch_all("SELECT acc_no, 'disconnection' w FROM cis_disconnections WHERE status IN ('NOTICE','ORDERED')"):
            extra.setdefault(r["acc_no"], r["w"])
        for r in db.fetch_all("SELECT acc_no, 'reconnection' w FROM cis_disconnections WHERE status='RECONNECT'"):
            extra[r["acc_no"]] = r["w"]
    elif layer == "readings":
        cyc = db.fetch_one("SELECT period FROM cis_cycles ORDER BY period DESC LIMIT 1")
        if cyc:
            for r in db.fetch_all("""SELECT DISTINCT ON (acc_no) acc_no, status FROM cis_readings WHERE period=%s AND status NOT IN ('SUPERSEDED','CANCELLED')
                                     ORDER BY acc_no, id DESC""", (cyc["period"],)):
                extra[r["acc_no"]] = r["status"]
    for r in rows:
        if r["a"] in extra:
            r["v"] = extra[r["a"]]
    total = db.fetch_one("SELECT count(*) n FROM cis_accounts")["n"]
    return {"points": rows, "with_gps": len(rows), "accounts": total}


def locate(q: str):
    """Trace one meter: by account, meter serial or name."""
    r = db.fetch_one("""SELECT acc_no, name, meter_no, status, zone, route, plot_no, landmark, latitude, longitude, mobile
                         FROM cis_accounts WHERE (acc_no=%s OR upper(meter_no)=upper(%s) OR name ILIKE %s) ORDER BY (acc_no=%s) DESC LIMIT 1""",
                     (q, q, f"%{q}%", q))
    if not r:
        raise HTTPException(404, "No account or meter matches")
    return plain(r)


# ------------------------------------------------------------------ services for the stores ledger (v4.29)
def job_by_no(job_no: str) -> dict | None:
    r = db.fetch_one("""SELECT j.id, j.job_no, j.kind, j.status, j.acc_no, j.technician, c.name FROM cis_meter_jobs j
                        LEFT JOIN cis_accounts c ON c.acc_no=j.acc_no WHERE j.job_no=%s""", ((job_no or "").strip().upper(),))
    return plain(r) if r else None


def job_no_of(jid: int | None) -> str | None:
    r = db.fetch_one("SELECT job_no FROM cis_meter_jobs WHERE id=%s", (jid,)) if jid else None
    return r["job_no"] if r else None


def my_jobs(user: str) -> list[dict]:
    """Open meter jobs assigned to a technician (the phone offers them when asking the store for materials)."""
    return plain(db.fetch_all("""SELECT j.id, j.job_no, j.kind, j.status, j.acc_no, c.name, c.zone FROM cis_meter_jobs j
                                 LEFT JOIN cis_accounts c ON c.acc_no=j.acc_no
                                 WHERE lower(j.technician)=lower(%s) AND j.status IN ('APPROVED','ISSUED','ASSIGNED') ORDER BY j.id DESC LIMIT 50""", (user,)))


def serial(serial_no: str) -> dict | None:
    r = db.fetch_one("SELECT * FROM cis_meter_stock WHERE serial=%s", ((serial_no or "").strip().upper(),))
    return plain(r) if r else None


def serials(item: str | None = None, store: str | None = None, status: str | None = None) -> list[dict]:
    w, a = ["TRUE"], []
    for k, v in (("item", item), ("store", store), ("status", status)):
        if v:
            w.append(f"{k}=%s"); a.append(v)
    return plain(db.fetch_all(f"SELECT * FROM cis_meter_stock WHERE {' AND '.join(w)} ORDER BY serial LIMIT 2000", a))


def serial_counts() -> list[dict]:
    return plain(db.fetch_all("""SELECT coalesce(item,'') item, coalesce(store,'') store, status, count(*) n FROM cis_meter_stock
                                 GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"""))


def register_serials(serial_nos: list[str], item: str, store: str, ref: str, by: str, size: str | None = None, conn=None) -> int:
    """Meters bought into the stores (an accepted delivery): each serial in the register, in its store, under its item."""
    new = [x.strip().upper() for x in serial_nos if x and x.strip()]
    have = {r["serial"] for r in db.fetch_all("SELECT serial FROM cis_meter_stock WHERE serial = ANY(%s)", (new,))}
    if have:
        raise HTTPException(409, f"Already in the meter register: {', '.join(sorted(have)[:5])}")
    def run(c):
        for x in new:
            c.execute("""INSERT INTO cis_meter_stock (serial, size, status, received_on, received_by, item, store, ref, batch)
                         VALUES (%s,%s,'IN_STORE',%s,%s,%s,%s,%s,%s)""", (x, size, date.today(), by, item, store, ref, ref))
        audit("meter_stock", ref, "RECEIVE", {"count": len(new), "item": item, "store": store}, by, c)
    if conn is not None:
        run(conn)
    else:
        with db.connect() as c:
            run(c)
    return len(new)


def move_serials(serial_nos: list[str], status: str, by: str, ref: str | None = None, store: str | None = None, conn=None,
                 expect: tuple = ()) -> None:
    """The stores ledger moves meters by serial: issued to a job, back in a store, to another store, or out of the register."""
    def run(c):
        for x in serial_nos:
            x = x.strip().upper()
            cur = c.execute("SELECT status FROM cis_meter_stock WHERE serial=%s FOR UPDATE", (x,)).fetchone()
            if not cur:
                raise HTTPException(404, f"Meter {x} is not in the register")
            if expect and cur[0] not in expect:
                raise HTTPException(409, f"Meter {x} is {cur[0].lower().replace('_', ' ')}")
            c.execute("UPDATE cis_meter_stock SET status=%s, ref=coalesce(%s, ref), store=coalesce(%s, store), updated_at=now() WHERE serial=%s",
                      (status, ref, store, x))
        audit("meter_stock", ref or "-", status, {"serials": serial_nos[:50]}, by, c)
    if conn is not None:
        run(conn)
    else:
        with db.connect() as c:
            run(c)


def drop_serials(serial_nos: list[str], by: str, ref: str, conn=None) -> None:
    """A delivery reversed: its meters leave the register (only while still in the store)."""
    def run(c):
        for x in serial_nos:
            n = c.execute("DELETE FROM cis_meter_stock WHERE serial=%s AND status='IN_STORE'", (x,)).rowcount
            if not n:
                raise HTTPException(409, f"Meter {x} has left the store: the delivery cannot be reversed")
        audit("meter_stock", ref, "REVERSED", {"serials": serial_nos[:50]}, by, c)
    if conn is not None:
        run(conn)
    else:
        with db.connect() as c:
            run(c)
