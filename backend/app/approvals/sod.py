"""Segregation of duties as data (v4.19).

A rule is two sides of rights ([module, action] pairs). Holding any right from side A and any right from side B is a toxic
combination. JUSTIFY: allowed with a recorded justification. BLOCK: refused. Checked when a profile is given to a user, when a
profile's rights change, and when a delegation would give a delegate approve rights (callers: auth.api and approvals.delegation).
"""
from __future__ import annotations

import json
import re

from fastapi import HTTPException

from .. import db

SEVERITIES = ("JUSTIFY", "BLOCK")
_CODE = {"v": "view", "a": "add", "e": "edit", "d": "delete", "p": "approve"}


def _pairs(v) -> list[tuple[str, str]]:
    if isinstance(v, str):
        v = json.loads(v)
    return [(str(m), str(a)) for m, a in (v or [])]


def have(rights: dict | None) -> set[tuple[str, str]]:
    return {(m, _CODE.get(x, x)) for m, acts in (rights or {}).items() for x in (acts or [])}


def rules(active_only: bool = False) -> list[dict]:
    out = []
    for r in db.fetch_all("SELECT * FROM sod_rules ORDER BY builtin DESC, id"):
        if active_only and not r["active"]:
            continue
        out.append({**r, "side_a": [list(p) for p in _pairs(r["side_a"])], "side_b": [list(p) for p in _pairs(r["side_b"])]})
    return out


def conflicts(rights: dict | None) -> list[dict]:
    """The active rules this set of rights breaks: [{code, name, severity, a: [...], b: [...]}]."""
    h = have(rights)
    out = []
    for r in rules(active_only=True):
        a = [p for p in map(tuple, r["side_a"]) if p in h]
        b = [p for p in map(tuple, r["side_b"]) if p in h]
        if a and b:
            out.append({"code": r["code"], "name": r["name"], "severity": r["severity"], "a": [list(x) for x in a], "b": [list(x) for x in b]})
    return out


def gate(rights: dict | None, justification: str | None, what: str, before: dict | None = None) -> list[dict]:
    """Refuse a BLOCK conflict; refuse a JUSTIFY conflict without a justification. before: rights already held (conflicts
    already there are not new and are not asked again). Returns the new conflicts (to be recorded by the caller)."""
    old = {c["code"] for c in conflicts(before)} if before is not None else set()
    new = [c for c in conflicts(rights) if c["code"] not in old]
    blocked = [c for c in new if c["severity"] == "BLOCK"]
    if blocked:
        raise HTTPException(409, {"code": "SOD_BLOCK", "message": f"Segregation of duties: {what} — " + "; ".join(c["name"] for c in blocked)
                                  + ". This combination is not allowed.", "conflicts": blocked})
    if new and not (justification or "").strip():
        raise HTTPException(409, {"code": "SOD_JUSTIFY", "message": f"Segregation of duties: {what} — " + "; ".join(c["name"] for c in new)
                                  + ". Give a justification (it is recorded) or choose otherwise.", "conflicts": new})
    return new


def save(body: dict, by: str, modules: set[str], actions: list[str], rid: int | None = None) -> dict:
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Describe the conflict")
    sides = {}
    for s in ("side_a", "side_b"):
        ps = _pairs(body.get(s) or [])
        if not ps:
            raise HTTPException(400, "Each side needs at least one right")
        bad = [f"{m}:{a}" for m, a in ps if m not in modules or a not in actions]
        if bad:
            raise HTTPException(400, f"Unknown right(s): {', '.join(bad)}")
        sides[s] = sorted(set(ps))
    if set(sides["side_a"]) & set(sides["side_b"]):
        raise HTTPException(400, "A right cannot be on both sides")
    sev = (body.get("severity") or "JUSTIFY").upper()
    if sev not in SEVERITIES:
        raise HTTPException(400, "Severity is JUSTIFY or BLOCK")
    active = bool(body.get("active", True))
    a, b = json.dumps([list(p) for p in sides["side_a"]]), json.dumps([list(p) for p in sides["side_b"]])
    if rid is None:
        code = (body.get("code") or re.sub(r"[^a-z0-9]+", "_", name.lower())[:40]).strip("_") or "rule"
        if db.fetch_one("SELECT 1 FROM sod_rules WHERE code=%s", (code,)):
            code = f"{code}_{db.fetch_one('SELECT coalesce(max(id),0)+1 n FROM sod_rules')['n']}"
        r = db.fetch_one("""INSERT INTO sod_rules (code, name, side_a, side_b, severity, active, updated_by) VALUES (%s,%s,%s,%s,%s,%s,%s)
                            RETURNING id""", (code, name, a, b, sev, active, by))
        rid = r["id"]
        action = "SOD_RULE_ADDED"
    else:
        if not db.fetch_one("SELECT 1 FROM sod_rules WHERE id=%s", (rid,)):
            raise HTTPException(404, "Rule not found")
        db.execute("""UPDATE sod_rules SET name=%s, side_a=%s, side_b=%s, severity=%s, active=%s, updated_by=%s, updated_at=now()
                      WHERE id=%s""", (name, a, b, sev, active, by, rid))
        action = "SOD_RULE_CHANGED"
    db.execute("INSERT INTO approval_log (kind, ref, action, by_user, detail) VALUES ('sod', %s, %s, %s, %s)",
               (str(rid), action, by, json.dumps({"name": name, "severity": sev, "active": active, "side_a": sides["side_a"], "side_b": sides["side_b"]})))
    return next(r for r in rules() if r["id"] == rid)


def delete(rid: int, by: str):
    r = db.fetch_one("SELECT * FROM sod_rules WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Rule not found")
    if r["builtin"]:
        raise HTTPException(400, "A built-in rule can be switched off, not deleted")
    db.execute("DELETE FROM sod_rules WHERE id=%s", (rid,))
    db.execute("INSERT INTO approval_log (kind, ref, action, by_user, detail) VALUES ('sod', %s, 'SOD_RULE_DELETED', %s, %s)",
               (str(rid), by, json.dumps({"name": r["name"]})))
