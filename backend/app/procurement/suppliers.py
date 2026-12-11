"""Supplier prequalification, year by year. The supplier itself (name, PIN, bank details) is payables' register; here it applies
for categories for a financial year, is checked — KRA PIN and tax compliance certificate through GavaConnect, company registration
at the Business Registration Service, AGPO certificate (youth, women, persons with disabilities) with its expiry — and approved by
someone other than the person who entered it. RFQs and restricted tenders invite only prequalified suppliers."""
from __future__ import annotations

import json
import re
from datetime import date

from fastapi import HTTPException

from .. import db
from ..hub import core as hub
from ..hub.core import Connector, Rejected, Unavailable
from ..payables import suppliers as SUP
from . import common as C

BRS_NO = re.compile(r"^(PVT|CPR|BN|LLP|C|CPR/\d{4}/)[-A-Z0-9/]{3,20}$", re.I)


# ------------------------------------------------------------------------------------------------ BRS
def _brs_live(c: Connector, s: dict, p: dict, op: str):
    import urllib.error
    import urllib.request
    base = (s.get("base_url") or "").rstrip("/")
    if not base:
        raise Unavailable("the BRS API address is not set")
    req = urllib.request.Request(f"{base}/v1/business/search?regno={p['brs_no']}", headers={"Authorization": f"Bearer {s.get('token', '')}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"found": False}
        raise Unavailable(f"BRS answered {e.code}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise Unavailable(str(e)) from None


def _brs_sim(c: Connector, s: dict, p: dict, op: str):
    if s.get("simulate_down"):
        raise Unavailable("simulated outage")
    no = p["brs_no"].upper()
    if no.endswith("X"):
        return {"found": False}
    return {"found": True, "regno": no, "name": p.get("name") or "Registered business", "status": "Registered", "registered_on": "2015-03-02",
            "directors": [{"name": "A. Director", "id_last4": "1234"}]}


hub.register(Connector("brs", "Business Registration Service (company and business name search)", "TAX", "brs_checks",
                       secrets=("token",), settings={"base_url": "API address"}, send=_brs_live,
                       note="eCitizen BRS search API, where the utility has access; otherwise the officer records the search printout"))
hub.register(Connector("brs_sim", "BRS simulator", "TAX", "brs_checks", settings={"simulate_down": "Simulate an outage"}, defaults={"simulate_down": False},
                       send=_brs_sim, note="for tests and training: numbers ending in X are not found"))


def brs_check(brs_no: str, name: str | None = None) -> dict:
    no = (brs_no or "").strip().upper()
    if not BRS_NO.match(no):
        raise HTTPException(400, "A registration number looks like PVT-ABC1234, CPR/2015/123456 or BN-XYZ123")
    try:
        _, res = hub.dispatch("brs_checks", "SEARCH", {"brs_no": no, "name": name})
    except Unavailable as e:
        return {"ok": None, "at": date.today().isoformat(), "result": {"error": f"BRS could not be reached ({e}): attach the search printout"}}
    except Rejected as e:
        return {"ok": False, "at": date.today().isoformat(), "result": {"error": str(e)}}
    return {"ok": bool(res.get("found")), "at": date.today().isoformat(), "result": res}


# ------------------------------------------------------------------------------------------------ prequalification
def get(pid: int) -> dict:
    r = db.fetch_one("""SELECT q.*, s.name, s.code, s.pin, s.tcc_expiry, s.status supplier_status, s.email FROM proc_prequal q
                        JOIN ap_suppliers s ON s.id=q.supplier_id WHERE q.id=%s""", (pid,))
    if not r:
        raise HTTPException(404, "No such prequalification")
    r["agpo_valid"] = bool(r["agpo_group"]) and (r["agpo_expiry"] is None or r["agpo_expiry"] >= date.today())
    return r


def listing(fy: int, status: str = "", category: str = "", q: str = "") -> list[dict]:
    rows = db.fetch_all("""SELECT q.id FROM proc_prequal q JOIN ap_suppliers s ON s.id=q.supplier_id
                           WHERE q.fy=%s AND (%s='' OR q.status=%s) AND (%s='' OR %s = ANY(q.categories))
                             AND (%s='' OR s.name ILIKE %s OR s.pin ILIKE %s) ORDER BY s.name""",
                        (fy, status, status, category, category, q, f"%{q}%", f"%{q}%"))
    return [get(r["id"]) for r in rows]


def apply(body: dict, by) -> dict:
    """A supplier applies (or is entered) for categories in a year; the checks run at once."""
    by = C.user(by)
    s = SUP.get(int(body.get("supplier_id") or 0))
    fy = int(body.get("fy") or 0)
    cats = sorted({str(x).upper() for x in body.get("categories") or []})
    if not fy or not cats or any(c not in C.CATEGORIES for c in cats):
        raise HTTPException(400, f"The year and the categories ({', '.join(C.CATEGORIES)})")
    grp = (body.get("agpo_group") or "").upper() or None
    if grp and grp not in ("YOUTH", "WOMEN", "PWD"):
        raise HTTPException(400, "AGPO group: YOUTH, WOMEN or PWD")
    if grp and not (body.get("agpo_cert") and body.get("agpo_expiry")):
        raise HTTPException(400, "An AGPO group needs its certificate number and expiry date")
    checks = {}
    if s["pin"]:
        try:
            checks.update(SUP.kra_check(s["id"], by))
        except HTTPException as e:
            checks["KRA"] = {"ok": None, "result": {"error": e.detail}}
    if body.get("brs_no"):
        checks["BRS"] = brs_check(body["brs_no"], s["name"])
    try:
        r = db.fetch_one("""INSERT INTO proc_prequal (supplier_id, fy, categories, brs_no, agpo_group, agpo_cert, agpo_expiry, checks, note, created_by)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                         (s["id"], fy, cats, (body.get("brs_no") or "").upper() or None, grp, body.get("agpo_cert"), body.get("agpo_expiry") or None,
                          json.dumps(checks, default=str), body.get("note"), by))
    except Exception as e:  # noqa: BLE001
        if "unique" in str(e).lower():
            raise HTTPException(409, f"{s['name']} already applied for FY {fy}") from None
        raise
    C.sign(f"PREQUAL:{fy}", "APPLIED", by, {"supplier": s["name"], "categories": cats, "agpo": grp})
    return get(r["id"])


def decide(pid: int, approve: bool, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(pid)
    if r["status"] != "PENDING":
        raise HTTPException(409, f"Already {r['status'].lower()}")
    from ..approvals import service as S
    S.not_same(r["created_by"], by, "entered it", "proc_prequal", str(pid))
    if approve:
        bad = [k for k, v in (r["checks"] or {}).items() if v.get("ok") is False]
        if bad and not note:
            raise HTTPException(409, f"{', '.join(bad)} check(s) failed: say why it is still approved")
    db.execute("UPDATE proc_prequal SET status=%s, decided_by=%s, decided_at=now(), note=coalesce(%s, note) WHERE id=%s",
               ("APPROVED" if approve else "REJECTED", by, note, pid))
    C.sign(f"PREQUAL:{r['fy']}", "APPROVED" if approve else "REJECTED", by, {"supplier": r["name"], "note": note})
    return get(pid)


def qualified(fy: int, category: str, agpo_group: str | None = None) -> list[dict]:
    """Prequalified, active suppliers for a category (and AGPO group, for a reserved tender)."""
    out = []
    for r in listing(fy, "APPROVED", category):
        if r["supplier_status"] != "ACTIVE":
            continue
        if agpo_group and (not r["agpo_valid"] or (agpo_group != "ANY" and r["agpo_group"] != agpo_group)):
            continue
        out.append(r)
    return out


def agpo_of(supplier_id: int, fy: int, on: date | None = None) -> str | None:
    r = db.fetch_one("SELECT agpo_group, agpo_expiry FROM proc_prequal WHERE supplier_id=%s AND fy=%s AND status='APPROVED'", (supplier_id, fy))
    if not r or not r["agpo_group"]:
        return None
    return r["agpo_group"] if r["agpo_expiry"] is None or r["agpo_expiry"] >= (on or date.today()) else None
