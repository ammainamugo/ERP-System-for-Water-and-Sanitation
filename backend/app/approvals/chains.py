"""Approval chains as data (v4.19).

For each approval kind in LEVELS:
  * the base number of approvers (approval_levels, since v4.17)
  * amount bands (approval_bands): from min_amount up, at least this many approvers. Bands can only raise the base
  * roles per level (approval_chains.roles): the profiles that may give level 1, level 2 … An empty list means anyone with
    the approval right. A delegate may give a level for a delegator whose profile is listed
  * an SLA in hours: items waiting longer are shown as overdue in the inbox
  * a step-up amount: from this amount the approver confirms their password before approving

chain(kind, amount) is what the service and the inbox read.
"""
from __future__ import annotations

import json

from fastapi import HTTPException

from .. import db
from .registry import LEVELS

MAX_LEVELS = 5


def _user(by: str | None) -> str:
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def _clamp(v) -> int:
    try:
        return max(1, min(MAX_LEVELS, int(v)))
    except (TypeError, ValueError):
        return 1


def _num(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def base_levels(kind: str) -> int:
    r = db.fetch_one("SELECT levels FROM approval_levels WHERE kind=%s", (kind,))
    return _clamp(r["levels"] if r else LEVELS.get(kind, ("", 1))[1])


def bands(kind: str) -> list[dict]:
    return [{"min_amount": float(r["min_amount"]), "levels": r["levels"], "updated_by": r["updated_by"], "updated_at": r["updated_at"]}
            for r in db.fetch_all("SELECT min_amount, levels, updated_by, updated_at FROM approval_bands WHERE kind=%s ORDER BY min_amount", (kind,))]


def _row(kind: str) -> dict:
    r = db.fetch_one("SELECT roles, sla_hours, step_up_from, updated_by, updated_at FROM approval_chains WHERE kind=%s", (kind,))
    roles = (r or {}).get("roles") or []
    if isinstance(roles, str):
        roles = json.loads(roles)
    return {"roles": [list(x or []) for x in roles], "sla_hours": (r or {}).get("sla_hours"),
            "step_up_from": _num((r or {}).get("step_up_from")), "updated_by": (r or {}).get("updated_by"),
            "updated_at": (r or {}).get("updated_at")}


def chain(kind: str, amount=None, cache: dict | None = None) -> dict:
    """What this approval needs for this amount: levels, the band that applied, roles per level, SLA and step-up.
    cache: a dict kept by the caller for many items (the inbox), so each kind is read once."""
    kind = (kind or "").lower()
    if cache is not None and kind in cache:
        base, bs, row = cache[kind]
    else:
        base, bs, row = base_levels(kind), bands(kind), _row(kind)
        if cache is not None:
            cache[kind] = (base, bs, row)
    amt = _num(amount)
    band = None
    need = base
    if amt is not None:
        for b in bs:
            if amt >= b["min_amount"] and b["levels"] > need:
                need, band = b["levels"], b["min_amount"]
    step = row["step_up_from"]
    return {"kind": kind, "amount": amt, "base": base, "levels": need, "band": band, "roles": row["roles"],
            "sla_hours": row["sla_hours"], "step_up_from": step,
            "step_up": step is not None and amt is not None and amt >= step}


def roles_for(kind: str, level: int, ch: dict | None = None) -> list[str]:
    ch = ch or chain(kind)
    r = ch["roles"]
    return list(r[level - 1]) if 0 < level <= len(r) else []


def all_chains() -> dict:
    out = {}
    for k, (label, _) in LEVELS.items():
        row = _row(k)
        out[k] = {"label": label, "base": base_levels(k), "bands": bands(k), **row}
    return out


def save(kind: str, body: dict, by: str | None, profiles: set[str]) -> dict:
    """{roles: [[..], ..], sla_hours, step_up_from, bands: [{min_amount, levels}]} for one kind. profiles: the names that exist."""
    by = _user(by)
    kind = (kind or "").lower()
    if kind not in LEVELS:
        raise HTTPException(404, f"Unknown approval: {kind}")
    before = {**_row(kind), "bands": bands(kind)}
    roles = body.get("roles", before["roles"]) or []
    if not isinstance(roles, list) or len(roles) > MAX_LEVELS:
        raise HTTPException(400, f"Roles: one list per level, at most {MAX_LEVELS}")
    clean = []
    for i, lv in enumerate(roles, 1):
        names = [str(x).strip() for x in (lv or []) if str(x).strip()]
        unknown = [n for n in names if n not in profiles]
        if unknown:
            raise HTTPException(400, f"Level {i}: no profile called {', '.join(unknown)}")
        clean.append(sorted(set(names)))
    while clean and not clean[-1]:
        clean.pop()
    sla = body.get("sla_hours", before["sla_hours"])
    sla = None if sla in (None, "", 0, "0") else int(sla)
    if sla is not None and not 1 <= sla <= 2160:
        raise HTTPException(400, "The SLA is between 1 hour and 90 days")
    step = _num(body.get("step_up_from", before["step_up_from"]))
    if step is not None and step < 0:
        raise HTTPException(400, "The step-up amount cannot be negative")
    new_bands = body.get("bands")
    with db.connect() as c:
        c.execute("""INSERT INTO approval_chains (kind, roles, sla_hours, step_up_from, updated_by) VALUES (%s,%s,%s,%s,%s)
                     ON CONFLICT (kind) DO UPDATE SET roles=EXCLUDED.roles, sla_hours=EXCLUDED.sla_hours, step_up_from=EXCLUDED.step_up_from,
                                                     updated_by=EXCLUDED.updated_by, updated_at=now()""",
                  (kind, json.dumps(clean), sla, step, by))
        if new_bands is not None:
            seen = set()
            rows = []
            for b in new_bands:
                m = _num(b.get("min_amount"))
                if m is None or m <= 0:
                    raise HTTPException(400, "Each band starts at an amount above zero")
                if m in seen:
                    raise HTTPException(400, f"Two bands start at {m:,.2f}")
                seen.add(m)
                rows.append((m, _clamp(b.get("levels"))))
            c.execute("DELETE FROM approval_bands WHERE kind=%s", (kind,))
            for m, lv in rows:
                c.execute("INSERT INTO approval_bands (kind, min_amount, levels, updated_by) VALUES (%s,%s,%s,%s)", (kind, m, lv, by))
        after = {"roles": clean, "sla_hours": sla, "step_up_from": step,
                 "bands": [{"min_amount": m, "levels": lv} for m, lv in sorted(rows)] if new_bands is not None else
                 [{"min_amount": b["min_amount"], "levels": b["levels"]} for b in before["bands"]]}
        c.execute("INSERT INTO approval_log (kind, ref, action, by_user, detail) VALUES (%s,NULL,'CHAIN',%s,%s)",
                  (kind, by, json.dumps({"before": {"roles": before["roles"], "sla_hours": before["sla_hours"], "step_up_from": before["step_up_from"],
                                                    "bands": [{"min_amount": b["min_amount"], "levels": b["levels"]} for b in before["bands"]]},
                                         "after": after}, default=str)))
    return {"kind": kind, "label": LEVELS[kind][0], "base": base_levels(kind), "bands": bands(kind), **_row(kind)}
