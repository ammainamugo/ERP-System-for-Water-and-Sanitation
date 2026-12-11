"""The approvals service: one two-person rule, approval levels and multi-level approval (v4.17).

  not_same(maker, by, what, kind, ref)   the approver must not be the person who asked; a refused attempt is logged
  levels(kind) / all_levels() / set_levels(values, by)
  gated(kind, ref, by, fn, note, maker, what, on_level)
      with 1 level fn() runs at once; with N levels the first N-1 approvals are recorded (approval_steps) and the N-th person
      carries the action out. No one gives two levels, and the maker gives none.

Tables (owned here): approval_levels (kind → number of approvers), approval_steps (levels given and used), approval_log
(level changes and refused self-approvals).
"""
from __future__ import annotations

import json

from fastapi import HTTPException

from .. import db
from . import chains, delegation, directory, stepup
from .registry import BY_KEY, LEVELS

MAX_LEVELS = 5


def _user(by: str | None) -> str:
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def log(kind: str, ref, action: str, by: str | None, detail: dict | None = None):
    db.execute("INSERT INTO approval_log (kind, ref, action, by_user, detail) VALUES (%s,%s,%s,%s,%s)",
               (kind, None if ref is None else str(ref), action, by, json.dumps(detail, default=str) if detail else None))


# ------------------------------------------------------------------------------------------------ the two-person rule
def same_person(a: str | None, b: str | None) -> bool:
    return bool(a and b and a.strip().lower() == b.strip().lower())


def not_same(maker: str | None, by: str, what: str, kind: str | None = None, ref=None):
    """Two-person rule: the approver must not be the person who asked ("You <what>: another person must approve it")."""
    if same_person(maker, by):
        if kind:
            log(kind, ref, "SELF_APPROVAL_REFUSED", by, {"what": what})
        raise HTTPException(403, f"You {what}: another person must approve it")


# ------------------------------------------------------------------------------------------------ levels
def all_levels() -> dict[str, int]:
    stored = {r["kind"]: r["levels"] for r in db.fetch_all("SELECT kind, levels FROM approval_levels")}
    return {k: _clamp(stored.get(k, d)) for k, (_, d) in LEVELS.items()}


def _clamp(v) -> int:
    try:
        return max(1, min(MAX_LEVELS, int(v)))
    except (TypeError, ValueError):
        return 1


def levels(kind: str, amount=None) -> int:
    """Approvers needed: the base number, raised by the amount band for this amount (v4.19)."""
    return chains.chain(kind.lower(), amount)["levels"]


def set_levels(values: dict, by: str | None) -> dict[str, int]:
    by = _user(by)
    unknown = [k for k in values if k not in LEVELS]
    if unknown:
        raise HTTPException(400, f"Unknown approval: {', '.join(unknown)}")
    cur = all_levels()
    for k, v in values.items():
        n = _clamp(v)
        if n != cur[k]:
            db.execute("""INSERT INTO approval_levels (kind, levels, updated_by) VALUES (%s,%s,%s)
                          ON CONFLICT (kind) DO UPDATE SET levels=EXCLUDED.levels, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                       (k, n, by))
            log(k, None, "LEVELS", by, {"before": cur[k], "after": n})
    return all_levels()


# ------------------------------------------------------------------------------------------------ who may give this level (v4.19)
def approval_of(kind: str):
    """The register entry for a levels kind (or a register key)."""
    return BY_KEY.get(kind) or next((a for a in BY_KEY.values() if a.levels == kind), None)


def _has(rights: dict | None, right: tuple[str, str] | None) -> bool:
    return bool(right) and right[1] in ((rights or {}).get(right[0]) or [])


def authorise(kind: str, ref, by: str | None, level: int, amount=None, maker: str | None = None, what: str | None = None,
              ch: dict | None = None) -> dict:
    """Checks for one level of one approval, the same for every flow:
      * the two-person rule: the maker never approves, nor a delegate acting for the maker
      * the chain's roles for this level (a delegate may give it for a delegator holding the role: on behalf of)
      * step-up: above the chain's amount the approver has confirmed their password in the last few minutes
    Returns {"on_behalf_of": user or None, "chain": …}."""
    by = _user(by)
    kind = (kind or "").lower()
    ch = ch or chains.chain(kind, amount)
    if maker is not None or what is not None:
        not_same(maker, by, what or "asked for this", kind, ref)
        if maker and delegation.from_to(maker, by, _key(kind)):
            log(kind, ref, "SELF_APPROVAL_REFUSED", by, {"what": what, "via_delegation_from": maker})
            raise HTTPException(403, f"{maker} asked for this and has delegated their approvals to you: another person must approve it")
    me = directory.user(by) or {}
    entry = approval_of(kind)
    on_behalf = None
    allowed = chains.roles_for(kind, level, ch)
    if allowed:
        if (me.get("profile") or "") not in allowed:
            dl = next((d for d in delegation.active_to(by) if delegation.covers(d, _key(kind))
                       and ((directory.user(d["from_user"]) or {}).get("profile") or "") in allowed
                       and (directory.user(d["from_user"]) or {}).get("active")), None)
            if not dl:
                log(kind, ref, "ROLE_REFUSED", by, {"level": level, "allowed": allowed, "profile": me.get("profile")})
                raise HTTPException(403, f"Level {level} of this approval is given by: {', '.join(allowed)}")
            on_behalf = dl["from_user"]
    if on_behalf is None and entry and me and not _has(me.get("rights"), entry.right):
        dl = next((d for d in delegation.active_to(by) if delegation.covers(d, entry.key)
                   and _has((directory.user(d["from_user"]) or {}).get("rights"), entry.right)), None)
        if dl:
            on_behalf = dl["from_user"]
    if ch.get("step_up"):
        stepup.require(by, (entry.label if entry else LEVELS.get(kind, (kind,))[0]), ch["amount"], ch["step_up_from"])
    return {"on_behalf_of": on_behalf, "chain": ch}


def _key(kind: str) -> str | None:
    a = approval_of(kind)
    return a.key if a else kind


# ------------------------------------------------------------------------------------------------ multi-level approval
def gated(kind: str, ref, by, fn, note: str | None = None, maker: str | None = None, what: str | None = None, on_level=None,
          amount=None):
    """Run fn() when this approval is the last level needed; otherwise record the level and say who is next.
    maker/what: the person who asked must not approve at any level. on_level(level, needed): called when a level is recorded
    (the owning module writes its own audit entry). amount: picks the amount band, and step-up (v4.19)."""
    by = _user(by)
    kind = (kind or "").lower()
    ch = chains.chain(kind, amount)
    need = ch["levels"]
    ref = str(ref)
    done = pending(kind, ref)
    if any(same_person(d["by_user"], by) for d in done):
        log(kind, ref, "SECOND_LEVEL_REFUSED", by)
        raise HTTPException(403, "You have already approved this: the next level needs another person")
    level = len(done) + 1
    ok = authorise(kind, ref, by, level, amount, maker, what, ch)
    if level < need:
        db.execute("""INSERT INTO approval_steps (kind, ref, level, status, by_user, note, on_behalf_of, amount)
                      VALUES (%s,%s,%s,'LEVEL',%s,%s,%s,%s)""", (kind, ref, level, by, note, ok["on_behalf_of"], ch["amount"]))
        if on_level:
            on_level(level, need)
        label = LEVELS.get(kind, (kind, 1))[0]
        return {"status": "AWAITING_APPROVAL", "level": level, "needed": need,
                "message": f"Level {level} of {need} approved: {label.lower()} needs another person's approval."}
    out = fn()       # the last level carries it out; the earlier levels are then closed
    with db.connect() as c:
        c.execute("UPDATE approval_steps SET status='USED' WHERE kind=%s AND ref=%s AND status='LEVEL'", (kind, ref))
        c.execute("""INSERT INTO approval_steps (kind, ref, level, status, by_user, note, on_behalf_of, amount)
                     VALUES (%s,%s,%s,'USED',%s,%s,%s,%s)""", (kind, ref, level, by, note, ok["on_behalf_of"], ch["amount"]))
    return out


def record(kind: str, ref, level: int, by: str, note: str | None = None, on_behalf_of: str | None = None, amount=None):
    """For flows that keep their own approval record (adjustments, requests, connections): the level in the common history."""
    db.execute("""INSERT INTO approval_steps (kind, ref, level, status, by_user, note, on_behalf_of, amount)
                  VALUES (%s,%s,%s,'USED',%s,%s,%s,%s)""", (kind, str(ref), level, by, note, on_behalf_of, amount))


def reset(kind: str, ref, by: str | None, why: str):
    """Levels given so far no longer count (the request was sent back and will be resubmitted)."""
    n = db.execute("UPDATE approval_steps SET status='USED', note=coalesce(note || '; ', '') || %s WHERE kind=%s AND ref=%s AND status='LEVEL'",
                   (f"reset: {why}", kind, str(ref)))
    if n:
        log(kind, ref, "LEVELS_RESET", by, {"why": why, "levels": n})


def pending(kind: str, ref) -> list[dict]:
    return db.fetch_all("SELECT level, by_user, at, on_behalf_of FROM approval_steps WHERE kind=%s AND ref=%s AND status='LEVEL' ORDER BY level",
                        (kind, str(ref)))


# ------------------------------------------------------------------------------------------------ the register, for the screen
def register() -> dict:
    lv = all_levels()
    meta = {r["kind"]: r for r in db.fetch_all("SELECT kind, updated_by, updated_at FROM approval_levels")}
    waiting = {r["kind"]: r["n"] for r in db.fetch_all(
        "SELECT kind, count(DISTINCT ref) n FROM approval_steps WHERE status='LEVEL' GROUP BY 1")}
    refused = {r["kind"]: r["n"] for r in db.fetch_all(
        "SELECT kind, count(*) n FROM approval_log WHERE action='SELF_APPROVAL_REFUSED' AND at > now() - interval '90 days' GROUP BY 1")}
    rows = []
    for a in BY_KEY.values():
        n = lv.get(a.levels) if a.levels else None
        rows.append({"key": a.key, "area": a.area, "label": a.label, "routes": list(a.routes), "right": list(a.right),
                     "maker": a.maker, "why": a.why, "extra": a.extra, "levels_key": a.levels, "levels": n,
                     "levels_label": LEVELS[a.levels][0] if a.levels else None,
                     "levels_set_by": (meta.get(a.levels) or {}).get("updated_by"), "levels_set_at": (meta.get(a.levels) or {}).get("updated_at"),
                     # one person can carry it out alone: no maker and a single level
                     "one_person": a.maker is None and (n or 1) <= 1 and not a.request_only,
                     "waiting": waiting.get(a.levels or a.key, 0),
                     "refused_90d": sum(refused.get(k, 0) for k in {a.key, a.levels} if k)})
    extra = [{"key": k, "label": lab, "levels": lv[k]} for k, (lab, _) in LEVELS.items()
             if k not in {a.levels for a in BY_KEY.values()}]
    return {"approvals": rows, "request_levels": extra, "max_levels": MAX_LEVELS}


def recent(limit: int = 50) -> list[dict]:
    return db.fetch_all("SELECT at, kind, ref, action, by_user, detail FROM approval_log ORDER BY at DESC LIMIT %s", (limit,))


def events(days: int, actions: tuple[str, ...]) -> list[dict]:
    """Approvals-log events of these kinds in the last days (the security dashboard)."""
    return db.fetch_all("""SELECT at, kind, ref, action, by_user, detail FROM approval_log
                           WHERE at > now() - make_interval(days => %s) AND action = ANY(%s) ORDER BY at DESC LIMIT 200""",
                        (int(days), list(actions)))
