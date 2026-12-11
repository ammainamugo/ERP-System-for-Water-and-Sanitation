"""The contract register: every contract from an award (works, consultancy, framework and long supply contracts), with its
milestones, performance security and variations. Variations are asked by one person and approved by another (approval
proc_variation), and together never exceed the cap of the contract value (25 % by default, PPADA s.139). A daily job warns before
a performance security expires, when a milestone is late and when a contract is ending."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..hub import core as hub
from ..payables import suppliers as SUP
from . import common as C
from . import tenders as T

dms.record("CONTRACT", "Contract", ("procurement", "view"), path=lambda r: f"/procurement?tab=contracts&c={r}")


def _k(cid) -> dict:
    k = db.fetch_one("SELECT * FROM proc_contracts WHERE " + ("id=%s" if str(cid).isdigit() else "contract_no=%s"), (int(cid) if str(cid).isdigit() else cid,))
    if not k:
        raise HTTPException(404, "No such contract")
    return k


def get(cid) -> dict:
    k = _k(cid)
    k["supplier"] = SUP.get(k["supplier_id"])["name"]
    k["milestones"] = db.fetch_all("SELECT * FROM proc_milestones WHERE contract_id=%s ORDER BY n", (k["id"],))
    k["variations"] = db.fetch_all("SELECT * FROM proc_variations WHERE contract_id=%s ORDER BY id", (k["id"],))
    approved = sum((C.d(v["amount"]) for v in k["variations"] if v["status"] == "APPROVED"), Decimal(0))
    k["varied"] = approved
    k["current_value"] = C.d(k["value"]) + approved
    k["varied_pct"] = round(float(approved / C.d(k["value"]) * 100), 2) if k["value"] else 0.0
    k["cap_pct"] = C.setting("variation_cap_pct")
    k["end_now"] = k["end_date"] + timedelta(days=sum(v["days"] for v in k["variations"] if v["status"] == "APPROVED"))
    k["tender_no"] = db.fetch_one("SELECT tender_no FROM proc_tenders WHERE id=%s", (k["tender_id"],))["tender_no"] if k["tender_id"] else None
    k["trail"] = C.trail(f"CONTRACT:{k['contract_no']}")
    k["trail_check"] = C.verify(f"CONTRACT:{k['contract_no']}")
    k["documents"] = dms.count("CONTRACT", k["contract_no"])
    return k


def listing(status: str = "", q: str = "") -> list[dict]:
    rows = db.fetch_all("""SELECT k.id FROM proc_contracts k JOIN ap_suppliers s ON s.id=k.supplier_id
                           WHERE (%s='' OR k.status=%s) AND (%s='' OR k.title ILIKE %s OR k.contract_no ILIKE %s OR s.name ILIKE %s) ORDER BY k.id DESC LIMIT 500""",
                        (status, status, q, f"%{q}%", f"%{q}%", f"%{q}%"))
    return [{x: g[x] for x in ("id", "contract_no", "title", "supplier", "value", "current_value", "varied_pct", "start_date", "end_now", "status",
                                "security_expiry", "tender_no", "po_no")} | {"milestones_done": sum(1 for m in g["milestones"] if m["done_on"]), "milestones": len(g["milestones"])}
            for g in (get(r["id"]) for r in rows)]


def create(body: dict, by) -> dict:
    """The signed contract, usually from an award (its supplier and value)."""
    by = C.user(by)
    t = None
    if body.get("tender_id"):
        t = T._t(body["tender_id"])
        if t["status"] not in ("AWARDED", "CONTRACTED"):
            raise HTTPException(409, f"{t['tender_no']} is not awarded")
        if t["contract_no"]:
            raise HTTPException(409, f"{t['tender_no']} already has contract {t['contract_no']}")
        if t["standstill_until"] and date.today() < t["standstill_until"]:
            raise HTTPException(409, f"The standstill period runs to {t['standstill_until']:%d %B %Y}: the contract is signed after")
        bid = db.fetch_one("SELECT * FROM proc_bids WHERE id=%s", (t["awarded_bid"],))
        sid, value = bid["supplier_id"], C.d(body.get("value") or t["award_value"])
        if value != C.d(t["award_value"]):
            raise HTTPException(409, "The contract is signed at the awarded price; a later change is a variation")
    else:
        sid, value = int(body.get("supplier_id") or 0), C.d(body.get("value"))
        SUP.get(sid)
    start = C_date(body.get("start_date"))
    end = C_date(body.get("end_date"))
    if not start or not end or end < start or value <= 0:
        raise HTTPException(400, "The value, start and end dates")
    with db.connect() as c:
        no = body.get("contract_no") or C.number("CT", c)
        kid = c.execute("""INSERT INTO proc_contracts (contract_no, tender_id, supplier_id, title, value, start_date, end_date, signed_on, po_no, security_amount,
                                                       security_kind, security_issuer, security_ref, security_expiry, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, t["id"] if t else None, sid, (body.get("title") or (t or {}).get("title") or "").strip()[:300], value, start, end,
                         C_date(body.get("signed_on")) or date.today(), (t or {}).get("po_no") or body.get("po_no"), C.d(body["security_amount"]) if body.get("security_amount") else None,
                         body.get("security_kind"), body.get("security_issuer"), body.get("security_ref"), C_date(body.get("security_expiry")), by)).fetchone()[0]
        for i, m in enumerate(body.get("milestones") or [], 1):
            c.execute("INSERT INTO proc_milestones (contract_id, n, description, due_date, amount) VALUES (%s,%s,%s,%s,%s)",
                      (kid, i, m["description"], C_date(m["due_date"]), C.d(m.get("amount") or 0)))
        if t:
            c.execute("UPDATE proc_tenders SET contract_no=%s, status='CONTRACTED' WHERE id=%s", (no, t["id"]))
            C.sign(T.subject(t), "CONTRACT SIGNED", by, {"contract_no": no, "value": value}, conn=c)
        C.sign(f"CONTRACT:{no}", "SIGNED", by, {"value": value, "start": start, "end": end, "security_expiry": body.get("security_expiry")}, conn=c)
    return get(kid)


def C_date(v):
    from datetime import date as _d
    return _d.fromisoformat(str(v)[:10]) if v else None


def milestone_done(cid, n: int, by) -> dict:
    by = C.user(by)
    k = _k(cid)
    m = db.fetch_one("SELECT * FROM proc_milestones WHERE contract_id=%s AND n=%s", (k["id"], n))
    if not m or m["done_on"]:
        raise HTTPException(409, "No such open milestone")
    db.execute("UPDATE proc_milestones SET done_on=current_date, done_by=%s WHERE id=%s", (by, m["id"]))
    C.sign(f"CONTRACT:{k['contract_no']}", f"MILESTONE {n} DONE", by, {"description": m["description"]})
    return get(k["id"])


def vary(cid, body: dict, by) -> dict:
    by = C.user(by)
    k = get(cid)
    if k["status"] != "ACTIVE":
        raise HTTPException(409, f"The contract is {k['status'].lower()}")
    amt = C.d(body.get("amount") or 0)
    days = int(body.get("days") or 0)
    if not amt and not days:
        raise HTTPException(400, "The change in value or time")
    if not str(body.get("reason") or "").strip():
        raise HTTPException(400, "The reason")
    pending = sum((C.d(v["amount"]) for v in k["variations"] if v["status"] == "SUBMITTED" and C.d(v["amount"]) > 0), Decimal(0))
    cap = C.d(k["value"]) * C.d(k["cap_pct"]) / 100
    if amt > 0 and k["varied"] + pending + amt > cap:
        raise HTTPException(409, f"Variations would reach KES {k['varied'] + pending + amt:,.2f}, above {k['cap_pct']}% of the contract (KES {cap:,.2f}): "
                                 "a new procurement is needed")
    with db.connect() as c:
        no = C.number("VAR", c)
        c.execute("INSERT INTO proc_variations (var_no, contract_id, amount, days, reason, created_by) VALUES (%s,%s,%s,%s,%s,%s)", (no, k["id"], amt, days, body["reason"], by))
        C.sign(f"CONTRACT:{k['contract_no']}", "VARIATION ASKED", by, {"var_no": no, "amount": amt, "days": days, "reason": body["reason"]}, conn=c)
    return get(k["id"])


def decide_variation(var_no: str, approve: bool, by, note: str | None = None) -> dict:
    by = C.user(by)
    v = db.fetch_one("SELECT * FROM proc_variations WHERE var_no=%s", (var_no,))
    if not v or v["status"] != "SUBMITTED":
        raise HTTPException(409, "No such variation waiting")
    k = get(v["contract_id"])
    if not approve:
        S.not_same(v["created_by"], by, "asked for it", "proc_variation", var_no)
        db.execute("UPDATE proc_variations SET status='REJECTED', decided_by=%s, decided_at=now() WHERE id=%s", (by, v["id"]))
        C.sign(f"CONTRACT:{k['contract_no']}", "VARIATION REJECTED", by, {"var_no": var_no, "note": note})
        return get(k["id"])

    def do():
        cap = C.d(k["value"]) * C.d(k["cap_pct"]) / 100
        if C.d(v["amount"]) > 0 and k["varied"] + C.d(v["amount"]) > cap:
            raise HTTPException(409, f"Above the {k['cap_pct']}% cap")
        with db.connect() as c:
            c.execute("UPDATE proc_variations SET status='APPROVED', decided_by=%s, decided_at=now() WHERE id=%s", (by, v["id"]))
            C.sign(f"CONTRACT:{k['contract_no']}", "VARIATION APPROVED", by, {"var_no": var_no, "amount": v["amount"], "days": v["days"], "note": note}, conn=c)
        return get(k["id"])
    return S.gated("proc_variation", var_no, by, do, note, maker=v["created_by"], what="asked for the variation", amount=abs(C.d(v["amount"])))


def close(cid, status: str, reason: str, by) -> dict:
    by = C.user(by)
    k = _k(cid)
    status = status.upper()
    if status not in ("COMPLETED", "TERMINATED") or k["status"] != "ACTIVE":
        raise HTTPException(409, "An active contract is completed or terminated")
    if status == "TERMINATED" and not (reason or "").strip():
        raise HTTPException(400, "The reason for termination")
    db.execute("UPDATE proc_contracts SET status=%s WHERE id=%s", (status, k["id"]))
    C.sign(f"CONTRACT:{k['contract_no']}", status, by, {"reason": reason})
    return get(k["id"])


@hub.job("proc_alerts", 86400, "Procurement: performance securities expiring, milestones late, contracts ending")
def alerts(today: date | None = None) -> dict:
    today = today or date.today()
    days = int(C.setting("security_alert_days"))
    sec = db.fetch_all("""SELECT contract_no, security_expiry FROM proc_contracts WHERE status='ACTIVE' AND security_expiry IS NOT NULL
                          AND security_expiry <= %s""", (today + timedelta(days=days),))
    late = db.fetch_all("""SELECT k.contract_no, m.n, m.due_date FROM proc_milestones m JOIN proc_contracts k ON k.id=m.contract_id
                           WHERE k.status='ACTIVE' AND m.done_on IS NULL AND m.due_date < %s""", (today,))
    ending = db.fetch_all("SELECT contract_no, end_date FROM proc_contracts WHERE status='ACTIVE' AND end_date BETWEEN %s AND %s", (today, today + timedelta(days=30)))
    if sec:
        hub.raise_alert("PROC_SECURITY_EXPIRY", None, "WARN", f"{len(sec)} performance security(ies) expire within {days} days: "
                        + ", ".join(f"{r['contract_no']} ({r['security_expiry']:%d %b})" for r in sec[:5]))
    else:
        hub.resolve_alert("PROC_SECURITY_EXPIRY", None, "system")
    if late:
        hub.raise_alert("PROC_MILESTONE_LATE", None, "WARN", f"{len(late)} contract milestone(s) late: " + ", ".join(f"{r['contract_no']} #{r['n']}" for r in late[:5]))
    else:
        hub.resolve_alert("PROC_MILESTONE_LATE", None, "system")
    return {"securities": len(sec), "late_milestones": len(late), "ending": len(ending)}
