"""Sewer works (v3.13) and the sewer billing basis of accounts.

A paid connection with a sewer part gets a sewer job (SJ2026-00001). The sewer team assigns a crew (SMS to the crew),
the crew records the ground installation (connection point / manhole, pipe, inspection chamber, test, photos, GPS) and,
once every part of the connection is in (water meter and sewer), the account goes ON.

Sewer billing basis (how the sewer part of an account is billed):
  WATER_METER  water and sewer accounts: a percentage of the water meter volume (tariff sewer ratio)
  HOUSES       sewer only: number of houses / units x the per-house charge
  AVERAGE      sewer only: an average (assessed) monthly volume
  OWN_METER    sewer only: the customer's own sewer meter, read monthly (service SEWER_METERED)
  BOREHOLE     sewer only: a metered borehole or other water source, read monthly (service SEWER_METERED)
"""
from datetime import date

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, plain
from .connections import METERED_SEWER, SEWER_BASIS, write_sewer_method

STATUSES = ["PENDING", "ASSIGNED", "INSTALLED", "CANCELLED"]


def listing(status: str = "", q: str = "", crew: str = ""):
    w, a = ["TRUE"], []
    if status == "OPEN":
        w.append("j.status IN ('PENDING','ASSIGNED')")
    elif status:
        w.append("j.status=%s"); a.append(status)
    if crew:
        w.append("lower(j.crew)=lower(%s)"); a.append(crew)
    if q:
        w.append("(j.job_no ILIKE %s OR j.acc_no ILIKE %s OR ap.app_no ILIKE %s OR ap.name ILIKE %s OR ap.plot_no ILIKE %s)"); a += [f"%{q}%"] * 5
    rows = db.fetch_all(f"""SELECT j.*, ap.app_no, ap.name, ap.phone, ap.plot_no, ap.landmark, ap.zone, ap.route, ap.service, ap.sewer_basis,
                                   ap.latitude app_lat, ap.longitude app_lon, ap.sewer_job_id, ap.job_id meter_job_id,
                                   (SELECT status FROM cis_meter_jobs m WHERE m.id=ap.job_id) meter_status,
                                   (SELECT count(*) FROM cis_documents d WHERE d.owner_type='APPLICATION' AND d.owner_ref=ap.app_no AND d.kind='DRAWING') drawings,
                                   ap.survey->>'sewer_manhole_distance_m' manhole_distance, ap.survey->>'sewer_invert_depth_m' invert_depth
                            FROM cis_sewer_jobs j LEFT JOIN cis_applications ap ON ap.id=j.application_id
                            WHERE {' AND '.join(w)} ORDER BY (j.status IN ('PENDING','ASSIGNED')) DESC, j.id DESC LIMIT 500""", a)
    counts = {r["status"]: r["n"] for r in db.fetch_all("SELECT status, count(*) n FROM cis_sewer_jobs GROUP BY 1")}
    crews = db.fetch_all("""SELECT u.username, u.full_name, u.phone FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                            WHERE u.active AND (u.expires_at IS NULL OR u.expires_at > now()) AND (p.rights->'sewer_works') ? 'edit' ORDER BY 1""")
    return {"rows": plain(rows), "counts": counts, "crews": plain(crews)}


def _job(jid: int):
    j = db.fetch_one("SELECT * FROM cis_sewer_jobs WHERE id=%s", (jid,))
    if not j:
        raise HTTPException(404, "Sewer job not found")
    return j


def detail(jid: int):
    from . import docs
    j = _job(jid)
    ap = db.fetch_one("SELECT * FROM cis_applications WHERE id=%s", (j["application_id"],)) if j["application_id"] else None
    return {"job": plain(j), "application": plain(ap), "documents": docs.listing("APPLICATION", ap["app_no"]) if ap else [],
            "trail": plain(db.fetch_all("SELECT * FROM cis_audit WHERE entity='sewer_job' AND ref=%s ORDER BY at", (j["job_no"],)))}


def assign(jid: int, crew: str, due: str | None, by, send_message: bool = True):
    by = need_user(by)
    j = _job(jid)
    if j["status"] not in ("PENDING", "ASSIGNED"):
        raise HTTPException(400, "This sewer job is closed")
    from ..auth.workload import is_active
    u = db.fetch_one("SELECT username, phone FROM sys_users WHERE lower(username)=lower(%s) AND active", (crew or "",))
    if not u or not is_active(crew):
        raise HTTPException(400, "Choose an active crew leader")
    with db.connect() as c:
        c.execute("UPDATE cis_sewer_jobs SET status='ASSIGNED', crew=%s, assigned_by=%s, assigned_at=now(), due_date=%s WHERE id=%s",
                  (u["username"], by, due or None, jid))
        sent = False
        if send_message and u["phone"] and j["application_id"]:
            a = c.execute("SELECT name, phone, plot_no, landmark, zone, latitude, longitude FROM cis_applications WHERE id=%s",
                          (j["application_id"],)).fetchone()
            from .messaging import queue_sms
            gps = f" https://maps.google.com/?q={a[5]},{a[6]}" if a and a[5] is not None else ""
            queue_sms(c, u["phone"], f"Sewer job {j['job_no']} ({j['acc_no']}): {a[0]} {a[1] or ''}, {a[2] or ''} {a[3] or ''} {a[4] or ''}.{gps}"
                      + (f" Due {due}." if due else ""), j["acc_no"], "sewer_job", by)
            sent = True
        audit("sewer_job", j["job_no"], "ASSIGN", {"crew": u["username"], "due": due, "sms": sent}, by, c)
    return {"ok": True, "sms": sent}


def install(jid: int, body: dict, by):
    from .readings import _save_photo
    by = need_user(by)
    j = _job(jid)
    if j["status"] not in ("PENDING", "ASSIGNED"):
        raise HTTPException(400, "This sewer job is not open")
    if not str(body.get("connection_point") or body.get("manhole_no") or "").strip():
        raise HTTPException(400, "Enter the manhole number or the connection point on the public sewer")
    if body.get("pipe_length_m") in (None, ""):
        raise HTTPException(400, "Enter the length of the sewer pipe laid")
    if body.get("tested") is None:
        raise HTTPException(400, "Say whether the connection was tested (water / smoke test)")
    photos = [p for p in (_save_photo(x) for x in (body.get("photos") or [])[:4]) if p]
    if not photos and not body.get("no_photo_reason"):
        raise HTTPException(400, "Attach a photo of the connection (or say why there is none)")
    with db.connect() as c:
        c.execute("""UPDATE cis_sewer_jobs SET status='INSTALLED', installed_by=%s, installed_at=now(), connection_point=%s, manhole_no=%s,
                     pipe_size=%s, pipe_length_m=%s, inspection_chamber=%s, invert_depth_m=%s, tested=%s, notes=%s, photos=%s::jsonb,
                     latitude=%s, longitude=%s, crew=coalesce(crew, %s) WHERE id=%s""",
                  (by, body.get("connection_point"), body.get("manhole_no"), body.get("pipe_size"), float(body["pipe_length_m"]),
                   bool(body.get("inspection_chamber")), body.get("invert_depth_m") or None, bool(body.get("tested")),
                   body.get("notes") or body.get("no_photo_reason"), __import__("json").dumps(photos), body.get("latitude") or None,
                   body.get("longitude") or None, by, jid))
        audit("sewer_job", j["job_no"], "INSTALL", {k: body.get(k) for k in ("connection_point", "manhole_no", "pipe_length_m", "tested")}, by, c)
    if j["application_id"]:
        from .customers import activate_after_install
        activate_after_install(j["application_id"], None, by)
    return {"ok": True}


def cancel(jid: int, reason: str, by):
    by = need_user(by)
    j = _job(jid)
    if j["status"] not in ("PENDING", "ASSIGNED"):
        raise HTTPException(400, "Only an open sewer job can be cancelled")
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason")
    db.execute("UPDATE cis_sewer_jobs SET status='CANCELLED', notes=%s WHERE id=%s", (reason, jid))
    audit("sewer_job", j["job_no"], "CANCEL", {"reason": reason}, by)
    return {"ok": True}


# ------------------------------------------------------------------ sewer billing basis of an account
def basis(acc: str):
    a = db.fetch_one("SELECT acc_no, service, category, households, assessed_m3, sewer_basis, sewer_source_acc, meter_no FROM cis_accounts WHERE acc_no=%s", (acc,))
    if not a:
        raise HTTPException(404, "Account not found")
    sv = refdata.service(a["service"])
    m = db.fetch_one("SELECT billing_method, houses, updated_at FROM sewer_billing_method WHERE acc_no=%s", (acc,))
    cur = a["sewer_basis"]
    if not cur and sv.get("sewer"):     # accounts from before v3.13: work it out from the service and the method register
        cur = "WATER_METER" if sv.get("water") else {"HOUSES": "HOUSES", "ACTUAL": "OWN_METER"}.get(((m or {}).get("billing_method") or "").upper(), "AVERAGE")
    options = ["WATER_METER"] if sv.get("water") and sv.get("sewer") else (["HOUSES", "AVERAGE", "OWN_METER", "BOREHOLE"] if sv.get("sewer") else [])
    return {"acc_no": acc, "service": a["service"], "has_sewer": bool(sv.get("sewer")), "basis": cur, "options": {k: SEWER_BASIS[k] for k in options},
            "houses": a["households"], "assessed_m3": plain(a["assessed_m3"]), "source": a["sewer_source_acc"], "meter_no": a["meter_no"],
            "method_register": plain(m), "rates": sewer_rates()}


def sewer_rates() -> dict:
    from .. import tariff_store
    try:
        t, _ = tariff_store.for_period(date.today().replace(day=1))
        return {"sewer_percent": round(float(t.sewer_ratio) * 100, 1), "per_house": float(t.sewer_per_house)}
    except Exception:       # noqa: BLE001 - display only
        return {"sewer_percent": 75.0, "per_house": 350.0}


def set_basis(acc: str, body: dict, by):
    by = need_user(by)
    a = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc,))
    if not a:
        raise HTTPException(404, "Account not found")
    sv = refdata.service(a["service"])
    if not sv.get("sewer"):
        raise HTTPException(400, "This account has no sewer service")
    b = (body.get("basis") or "").upper()
    if sv.get("water"):
        if b != "WATER_METER":
            raise HTTPException(400, "Water and sewer accounts are billed on the water meter")
    elif b not in ("HOUSES", "AVERAGE", "OWN_METER", "BOREHOLE"):
        raise HTTPException(400, "Choose number of houses, average volume, own sewer meter or metered borehole")
    if not (body.get("reason") or "").strip():
        raise HTTPException(400, "Give the reason for the change")
    houses = int(body.get("houses") or 0)
    avg = float(body.get("assessed_m3") or 0)
    src = (body.get("source") or "").strip() or None
    if b == "HOUSES" and houses < 1:
        raise HTTPException(400, "Enter the number of houses / units")
    if b == "AVERAGE" and avg <= 0:
        raise HTTPException(400, "Enter the average monthly volume (m³)")
    if b == "BOREHOLE" and not src:
        raise HTTPException(400, "Enter the borehole permit number or the borehole meter account")
    new_service = a["service"]
    if not sv.get("water"):
        new_service = "SEWER_METERED" if b in METERED_SEWER else ("SEWER_ONLY" if a["service"] == "SEWER_METERED" else a["service"])
    changes = []
    with db.connect() as c:
        upd = {"sewer_basis": b, "sewer_source_acc": src if b in METERED_SEWER else None, "service": new_service}
        if b == "HOUSES":
            upd["households"] = houses
        if b == "AVERAGE":
            upd["assessed_m3"] = avg
        for k, v in upd.items():
            if str(a.get(k)) != str(v):
                changes.append((k, a.get(k), v))
                c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
                          (acc, k, None if a.get(k) is None else str(a.get(k)), None if v is None else str(v), body["reason"], by))
        c.execute(f"UPDATE cis_accounts SET {', '.join(f'{k}=%s' for k in upd)}, updated_by=%s, updated_at=now() WHERE acc_no=%s",
                  (*upd.values(), by, acc))
        if not sv.get("water"):
            write_sewer_method(c, acc, b, houses or a["households"], a["category"], new_service)
        audit("account", acc, "SEWER_BASIS", {"basis": b, "changes": [list(map(str, x)) for x in changes], "reason": body["reason"]}, by, c)
    return basis(acc)


def summary():
    """Counts for the sewer works page header."""
    by_basis = db.fetch_all("""SELECT coalesce(sewer_basis, CASE WHEN service = ANY(%s) THEN 'WATER_METER' ELSE 'UNSET' END) b, count(*) n
                               FROM cis_accounts WHERE service = ANY(%s) GROUP BY 1 ORDER BY 2 DESC""",
                            (refdata.service_codes("water"), refdata.service_codes("sewer")))
    return {"by_basis": plain(by_basis), "labels": SEWER_BASIS, "today": date.today().isoformat()}
