"""Settings: schemes/zones/routes, account statuses and service types (reference data used by every module)."""
from fastapi import APIRouter, Header, HTTPException

from . import db, refdata
from .cis import schemes as SC
from .cis.common import audit, plain

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _unmapped():
    st = {r["code"] for r in refdata.statuses()} | {a for r in refdata.statuses() for a in (r["aliases"] or [])}
    sv = {r["code"] for r in refdata.services()} | {a for r in refdata.services() for a in (r["aliases"] or [])}
    raw_st = db.fetch_all("""SELECT v, sum(n) n FROM (
                               SELECT upper(trim(acc_status)) v, count(*) n FROM billing_listing WHERE acc_status IS NOT NULL GROUP BY 1
                               UNION ALL SELECT upper(trim(status)), count(*) FROM cis_accounts WHERE status IS NOT NULL GROUP BY 1) x
                             WHERE v <> '' GROUP BY 1""")
    raw_sv = db.fetch_all("""SELECT v, sum(n) n FROM (
                               SELECT upper(trim(service)) v, count(*) n FROM billing_listing WHERE service IS NOT NULL GROUP BY 1
                               UNION ALL SELECT upper(trim(service)), count(*) FROM cis_accounts WHERE service IS NOT NULL GROUP BY 1) x
                             WHERE v <> '' GROUP BY 1""")
    return {"statuses": [plain(r) for r in raw_st if r["v"] not in st], "services": [plain(r) for r in raw_sv if r["v"] not in sv],
            "zones": plain(db.fetch_all("SELECT zone FROM zone_map WHERE scheme='UNMAPPED' ORDER BY 1"))}


@router.get("/reference")
def reference():
    """Everything a screen needs for drop-downs (readable by every signed-in user)."""
    st_count = {r["status"]: r["n"] for r in db.fetch_all("SELECT status, count(*) n FROM cis_accounts GROUP BY 1")}
    sv_count = {r["service"]: r["n"] for r in db.fetch_all("SELECT service, count(*) n FROM cis_accounts GROUP BY 1")}
    t = SC.tree()
    return {"statuses": [{**plain(r), "accounts": st_count.get(r["code"], 0)} for r in refdata.statuses()],
            "services": [{**plain(r), "accounts": sv_count.get(r["code"], 0)} for r in refdata.services()],
            "groups": refdata.GROUPS, "status_flags": refdata.STATUS_FLAGS, "service_flags": refdata.SERVICE_FLAGS,
            "schemes": t["schemes"], "zones": t["zones"], "routes": t["rows"], "unmapped": _unmapped()}


def _aliases(v):
    if isinstance(v, str):
        v = v.split(",")
    return sorted({str(a).strip().upper() for a in (v or []) if str(a).strip()})


@router.put("/statuses/{code}")
def save_status(code: str, body: dict, x_user: str = Header(None)):
    code = code.strip().upper()
    if body.get("grp") not in refdata.GROUPS:
        raise HTTPException(400, "Choose the group")
    if not (body.get("label") or "").strip():
        raise HTTPException(400, "Enter the label")
    al = [a for a in _aliases(body.get("aliases")) if a != code]
    clash = db.fetch_one("SELECT code FROM cfg_statuses WHERE code<>%s AND (code = ANY(%s) OR aliases && %s)", (code, al, al)) if al else None
    if clash:
        raise HTTPException(400, f"An alias is already used by {clash['code']}")
    old = db.fetch_one("SELECT * FROM cfg_statuses WHERE code=%s", (code,))
    db.execute("""INSERT INTO cfg_statuses (code, label, grp, aliases, active_connection, billed, read_meter, pursue_debt, sort, note)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET label=EXCLUDED.label, grp=EXCLUDED.grp, aliases=EXCLUDED.aliases,
                    active_connection=EXCLUDED.active_connection, billed=EXCLUDED.billed, read_meter=EXCLUDED.read_meter,
                    pursue_debt=EXCLUDED.pursue_debt, sort=EXCLUDED.sort, note=EXCLUDED.note""",
               (code, body["label"].strip(), body["grp"], al, *[bool(body.get(f)) for f in refdata.STATUS_FLAGS], int(body.get("sort") or 100), body.get("note")))
    if al:      # accounts set up with an alias take the standard code
        db.execute("UPDATE cis_accounts SET status=%s WHERE upper(status) = ANY(%s)", (code, al))
    refdata.invalidate()
    audit("settings", f"status:{code}", "SAVE", {"from": plain(old) if old else None, "to": body}, x_user)
    return {"ok": True}


@router.delete("/statuses/{code}")
def delete_status(code: str, x_user: str = Header(None)):
    if db.fetch_one("SELECT 1 FROM cis_accounts WHERE status=%s LIMIT 1", (code,)):
        raise HTTPException(400, "Accounts have this status: change them first, or keep it")
    db.execute("DELETE FROM cfg_statuses WHERE code=%s", (code,))
    refdata.invalidate()
    audit("settings", f"status:{code}", "DELETE", None, x_user)
    return {"ok": True}


@router.put("/services/{code}")
def save_service(code: str, body: dict, x_user: str = Header(None)):
    code = code.strip().upper()
    if not (body.get("label") or "").strip():
        raise HTTPException(400, "Enter the label")
    al = [a for a in _aliases(body.get("aliases")) if a != code]
    clash = db.fetch_one("SELECT code FROM cfg_services WHERE code<>%s AND (code = ANY(%s) OR aliases && %s)", (code, al, al)) if al else None
    if clash:
        raise HTTPException(400, f"An alias is already used by {clash['code']}")
    old = db.fetch_one("SELECT * FROM cfg_services WHERE code=%s", (code,))
    db.execute("""INSERT INTO cfg_services (code, label, aliases, water, sewer, metered, billing_run, sort, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET label=EXCLUDED.label, aliases=EXCLUDED.aliases, water=EXCLUDED.water, sewer=EXCLUDED.sewer,
                    metered=EXCLUDED.metered, billing_run=EXCLUDED.billing_run, sort=EXCLUDED.sort, note=EXCLUDED.note""",
               (code, body["label"].strip(), al, *[bool(body.get(f)) for f in refdata.SERVICE_FLAGS], int(body.get("sort") or 100), body.get("note")))
    if al:
        db.execute("UPDATE cis_accounts SET service=%s WHERE upper(service) = ANY(%s)", (code, al))
    refdata.invalidate()
    audit("settings", f"service:{code}", "SAVE", {"from": plain(old) if old else None, "to": body}, x_user)
    return {"ok": True}


@router.delete("/services/{code}")
def delete_service(code: str, x_user: str = Header(None)):
    if db.fetch_one("SELECT 1 FROM cis_accounts WHERE service=%s LIMIT 1", (code,)):
        raise HTTPException(400, "Accounts have this service: change them first, or keep it")
    db.execute("DELETE FROM cfg_services WHERE code=%s", (code,))
    refdata.invalidate()
    audit("settings", f"service:{code}", "DELETE", None, x_user)
    return {"ok": True}


@router.put("/zone/{zone}")
def save_zone(zone: str, body: dict, x_user: str = Header(None)):
    return SC.save_zone({**body, "zone": zone}, x_user)


@router.post("/routes")
def add_route(body: dict, x_user: str = Header(None)):
    return SC.save(body, x_user)


@router.put("/routes/{rid}")
def edit_route(rid: int, body: dict, x_user: str = Header(None)):
    return SC.save({**body, "id": rid}, x_user)
