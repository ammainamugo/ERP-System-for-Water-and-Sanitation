"""The annual procurement plan (PPADA s.53): every line tied to a budget vote, with its method, quarter and whether it is reserved
for AGPO groups. Prepared, submitted and approved by another person (approval proc_plan); after approval new lines are an
amendment, approved the same way. No procurement starts without an approved line, and the tenders on a line never exceed it."""
from __future__ import annotations

import csv
import io
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..budgetctl import core as BC
from ..perf import periods
from . import common as C


def methods(active_only: bool = False) -> list[dict]:
    return db.fetch_all("SELECT * FROM proc_methods" + (" WHERE active" if active_only else "") + " ORDER BY coalesce(max_value, 1e18), code")


def method(code: str) -> dict:
    m = db.fetch_one("SELECT * FROM proc_methods WHERE code=%s", (code,))
    if not m:
        raise HTTPException(404, f"No procurement method {code}")
    return m


def save_method(code: str, body: dict, by) -> dict:
    by = C.user(by)
    method(code)
    sets = {}
    for k in ("min_value", "max_value"):
        if k in body:
            sets[k] = C.d(body[k]) if body[k] not in (None, "") else None
    for k in ("min_bidders", "advert_days", "standstill_days"):
        if k in body:
            sets[k] = int(body[k])
    for k in ("committee", "opinion", "open_call", "justification", "active"):
        if k in body:
            sets[k] = bool(body[k])
    if "note" in body:
        sets["note"] = body["note"]
    if sets:
        db.execute("UPDATE proc_methods SET " + ", ".join(f"{k}=%s" for k in sets) + ", updated_by=%s, updated_at=now() WHERE code=%s",
                   list(sets.values()) + [by, code])
        C.sign(f"METHOD:{code}", "PARAMETERS CHANGED", by, sets)
    return method(code)


def method_for(value) -> list[dict]:
    """The methods whose thresholds allow this value."""
    v = C.d(value)
    return [m for m in methods(True) if C.d(m["min_value"]) <= v and (m["max_value"] is None or v <= C.d(m["max_value"]))]


def get(fy: int, create_by: str | None = None) -> dict:
    p = db.fetch_one("SELECT * FROM proc_plans WHERE fy=%s", (fy,))
    if not p and create_by:
        db.execute("INSERT INTO proc_plans (fy, created_by) VALUES (%s,%s) ON CONFLICT (fy) DO NOTHING", (fy, create_by))
        p = db.fetch_one("SELECT * FROM proc_plans WHERE fy=%s", (fy,))
    if not p:
        return {"fy": fy, "status": None, "lines": [], "total": Decimal(0)}
    lines = db.fetch_all("""SELECT l.*, coalesce((SELECT sum(t.estimate) FROM proc_tenders t WHERE t.plan_line_id=l.id AND t.status <> 'CANCELLED'), 0) in_procurement,
                                   coalesce((SELECT sum(t.award_value) FROM proc_tenders t WHERE t.plan_line_id=l.id AND t.status IN ('AWARDED','CONTRACTED')), 0) awarded
                            FROM proc_plan_lines l WHERE l.plan_id=%s ORDER BY l.quarter, l.ref""", (p["id"],))
    votes = {v["code"]: v for v in BC.votes(fy, codes=sorted({ln["code"] for ln in lines}))} if lines else {}
    by_code: dict = {}
    for ln in lines:
        if ln["status"] != "DROPPED":
            by_code[ln["code"]] = by_code.get(ln["code"], Decimal(0)) + C.d(ln["estimate"])
    for ln in lines:
        v = votes.get(ln["code"])
        ln["vote"] = {"name": v["name"], "annual": v["annual"], "available": v["available"]} if v else None
        ln["over_budget"] = bool(v) and by_code.get(ln["code"], 0) > C.d(v["annual"])
        ln["unbudgeted"] = not v
        ln["left"] = C.d(ln["estimate"]) - C.d(ln["in_procurement"])
    live = [ln for ln in lines if ln["status"] != "DROPPED"]
    total = sum((C.d(ln["estimate"]) for ln in live), Decimal(0))
    agpo = sum((C.d(ln["estimate"]) for ln in live if ln["agpo"]), Decimal(0))
    return {**p, "lines": lines, "total": total, "agpo_reserved": agpo, "agpo_pct": round(float(agpo / total * 100), 1) if total else 0.0,
            "agpo_min_pct": C.setting("agpo_min_pct"), "levels_given": S.pending("proc_plan", f"PLAN-{fy}"), "trail": C.verify(f"PLAN:{fy}")}


def add_line(fy: int, body: dict, by) -> dict:
    by = C.user(by)
    p = get(fy, by)
    cat = (body.get("category") or "GOODS").upper()
    if cat not in C.CATEGORIES:
        raise HTTPException(400, f"Category: {', '.join(C.CATEGORIES)}")
    est = C.d(body.get("estimate"))
    if est <= 0 or not str(body.get("description") or "").strip():
        raise HTTPException(400, "Describe it and estimate its cost")
    m = method((body.get("method") or "").upper())
    if C.d(m["min_value"]) > est or (m["max_value"] is not None and est > C.d(m["max_value"])):
        raise HTTPException(400, f"{m['name']} is for {C.d(m['min_value']):,.0f}{' to ' + format(C.d(m['max_value']), ',.0f') if m['max_value'] is not None else ' and above'}: "
                                 f"choose {', '.join(x['code'] for x in method_for(est))}")
    code = str(body.get("code") or "").strip()
    if not any(v["code"] == code for v in BC.votes(fy, codes=[code])):
        raise HTTPException(400, f"{code or 'The vote'} is not a controlled budget line of FY {fy}/{str(fy + 1)[2:]}")
    agpo = bool(body.get("agpo"))
    grp = (body.get("agpo_group") or ("ANY" if agpo else "")).upper() or None
    if grp and grp not in C.AGPO:
        raise HTTPException(400, f"AGPO group: {', '.join(C.AGPO)}")
    q = int(body.get("quarter") or 1)
    with db.connect() as c:
        ref = C.number("PL", c)
        lid = c.execute("""INSERT INTO proc_plan_lines (plan_id, ref, description, category, code, dept, estimate, method, quarter, agpo, agpo_group, added_in, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (p["id"], ref, body["description"].strip()[:300], cat, code, body.get("dept"), est, m["code"], q, agpo, grp if agpo else None,
                         (p["version"] or 0) + 1, by)).fetchone()[0]
        C.sign(f"PLAN:{fy}", "LINE ADDED", by, {"ref": ref, "description": body["description"][:120], "estimate": est, "method": m["code"],
                                                 "code": code, "agpo": agpo}, conn=c)
    return db.fetch_one("SELECT * FROM proc_plan_lines WHERE id=%s", (lid,))


def drop_line(line_id: int, by, reason: str) -> dict:
    by = C.user(by)
    ln = db.fetch_one("SELECT l.*, p.fy FROM proc_plan_lines l JOIN proc_plans p ON p.id=l.plan_id WHERE l.id=%s", (line_id,))
    if not ln:
        raise HTTPException(404, "No such plan line")
    if db.fetch_one("SELECT 1 FROM proc_tenders WHERE plan_line_id=%s AND status <> 'CANCELLED'", (line_id,)):
        raise HTTPException(409, "A procurement is running on this line")
    if not (reason or "").strip():
        raise HTTPException(400, "Say why")
    db.execute("UPDATE proc_plan_lines SET status='DROPPED' WHERE id=%s", (line_id,))
    C.sign(f"PLAN:{ln['fy']}", "LINE DROPPED", by, {"ref": ln["ref"], "reason": reason})
    return db.fetch_one("SELECT * FROM proc_plan_lines WHERE id=%s", (line_id,))


def submit(fy: int, by) -> dict:
    by = C.user(by)
    p = get(fy)
    if not p["status"]:
        raise HTTPException(404, "No plan for that year")
    if not any(ln["status"] == "PROPOSED" for ln in p["lines"]):
        raise HTTPException(409, "Nothing new to approve")
    bad = [ln["ref"] for ln in p["lines"] if ln["status"] == "PROPOSED" and (ln["unbudgeted"] or ln["over_budget"])]
    if bad:
        raise HTTPException(409, f"Line(s) {', '.join(bad)}: the plan for a vote cannot exceed its budget")
    db.execute("UPDATE proc_plans SET status='SUBMITTED', submitted_by=%s, submitted_at=now() WHERE fy=%s", (by, fy))
    C.sign(f"PLAN:{fy}", "SUBMITTED", by, {"lines": sum(1 for ln in p["lines"] if ln["status"] == "PROPOSED"), "total": p["total"]})
    return get(fy)


def approve(fy: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    p = get(fy)
    if p["status"] != "SUBMITTED":
        raise HTTPException(409, "Only a submitted plan is approved")

    def do():
        with db.connect() as c:
            n = c.execute("UPDATE proc_plan_lines SET status='APPROVED' WHERE plan_id=%s AND status='PROPOSED'", (p["id"],)).rowcount
            c.execute("UPDATE proc_plans SET status='APPROVED', version=version+1, approved_by=%s, approved_at=now() WHERE id=%s", (by, p["id"]))
            C.sign(f"PLAN:{fy}", "APPROVED" if not p["version"] else f"AMENDMENT {p['version']} APPROVED", by, {"lines": n, "total": p["total"], "note": note}, conn=c)
        return get(fy)
    return S.gated("proc_plan", f"PLAN-{fy}", by, do, note, maker=p["submitted_by"], what="submitted the plan", amount=p["total"])


def line(line_id: int) -> dict:
    ln = db.fetch_one("SELECT l.*, p.fy, p.status plan_status FROM proc_plan_lines l JOIN proc_plans p ON p.id=l.plan_id WHERE l.id=%s", (line_id,))
    if not ln:
        raise HTTPException(404, "No such plan line")
    ln["in_procurement"] = db.fetch_one("SELECT coalesce(sum(estimate), 0) s FROM proc_tenders WHERE plan_line_id=%s AND status <> 'CANCELLED'", (line_id,))["s"]
    return ln


def export_csv(fy: int) -> bytes:
    """The plan for the e-GP portal and PPRA."""
    p = get(fy)
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\r\n")
    w.writerow(["Financial Year", "Plan Reference", "Description", "Category", "Procurement Method", "Budget Line", "Department", "Estimated Cost (KES)",
                "Quarter", "AGPO Reserved", "AGPO Group", "Status"])
    for ln in p["lines"]:
        if ln["status"] == "DROPPED":
            continue
        w.writerow([f"{fy}/{str(fy + 1)[2:]}", ln["ref"], ln["description"], ln["category"], ln["method"], ln["code"], ln["dept"] or "",
                    f"{C.d(ln['estimate']):.2f}", f"Q{ln['quarter']}", "Yes" if ln["agpo"] else "No", ln["agpo_group"] or "", ln["status"]])
    return b.getvalue().encode()


def current_fy() -> int:
    from datetime import date
    return periods.fy_of(date.today())
