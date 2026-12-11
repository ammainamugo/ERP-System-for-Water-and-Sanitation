"""Delegation of approvals with dates (v4.19).

A person going on leave hands their approvals to someone else from one date to another (Nairobi dates, both included: it stops
working at midnight at the end of the last day). The delegate receives the delegator's *approve* rights (and view, to open the
screens) for the approvals delegated, never add / edit / delete, so they cannot originate what they approve. Delegated rights
are added to the delegate's session rights by the auth package and so pass the same access rules as everyone's.

  * no chains: what is passed on is the delegator's own profile rights, not rights they hold by delegation
  * the delegator's own items: a delegate may not approve what the delegator asked for (they would act for the maker)
  * a level that must be given by certain profiles may be given by a delegate for a delegator holding that profile, and the
    step records "on behalf of"
  * segregation of duties is checked when the delegation is made (the delegate's own rights plus what they receive)
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db
from . import directory, sod
from .registry import APPROVALS, BY_KEY

TZ = ZoneInfo("Africa/Nairobi")
MAX_DAYS = 92

# approve rights a delegation of this approval passes on, besides the approval's own right module
EXTRA_MODULES = {
    "reading": ("reading_l1", "reading_l2", "reading_l3", "cis_readings"),
    "integrity_case": ("revenue_l2", "revenue_l3", "integrity", "payments"),
    "refund": ("revenue_l2", "revenue_l3"),
    "guarantee": ("revenue_l2",),
    "arrangement": ("collections_l2", "collections_l3", "debt"),
    "provision": ("collections_l2",),
    "connection": ("nc_water_1", "nc_water_2", "nc_sewer_1", "nc_sewer_2"),
    "gl_journal": ("gl",),
}
NEVER = {"admin", "audit"}


def delegable() -> dict[str, str]:
    """key -> label of the approvals that can be delegated (approve rights; not user administration; not request-only)."""
    return {a.key: a.label for a in APPROVALS
            if not a.request_only and a.right[0] not in NEVER and (a.right[1] == "approve" or a.right[0] == "my_approvals")}


def not_delegable() -> list[dict]:
    keys = delegable()
    return [{"key": a.key, "label": a.label, "why": "only asks; another approval carries it out" if a.request_only else
             f"needs the {a.right[1]} right in {a.right[0]}, which a delegation never passes on"}
            for a in APPROVALS if a.key not in keys]


def modules_for(kinds: list[str] | None) -> set[str]:
    keys = kinds or list(delegable())
    out = set()
    for k in keys:
        a = BY_KEY.get(k)
        if not a:
            continue
        if a.right[0] not in ("my_approvals", "nc_approval"):
            out.add(a.right[0])
        out.update(EXTRA_MODULES.get(k, ()))
    return out - NEVER


def today(at: datetime | None = None) -> date:
    return (at or datetime.now(timezone.utc)).astimezone(TZ).date()


def _active_sql(alias: str = "") -> str:
    p = f"{alias}." if alias else ""
    return f"{p}revoked_at IS NULL AND {p}starts <= %s AND {p}ends >= %s"


def active_to(username: str, at: datetime | None = None) -> list[dict]:
    d = today(at)
    return db.fetch_all(f"""SELECT * FROM approval_delegations WHERE lower(to_user)=lower(%s) AND {_active_sql()} ORDER BY id""",
                        (username, d, d))


def covers(dl: dict, kind: str | None) -> bool:
    return kind is None or not dl.get("kinds") or kind in dl["kinds"]


def from_to(from_user: str | None, to_user: str, kind: str | None, at: datetime | None = None) -> dict | None:
    """The active delegation from from_user to to_user covering this approval, if any."""
    if not from_user:
        return None
    for dl in active_to(to_user, at):
        if dl["from_user"].lower() == from_user.lower() and covers(dl, kind):
            return dl
    return None


def passed_on(dl: dict) -> dict:
    """The rights this delegation gives: the delegator's approve (and view) rights in the delegated approvals' modules."""
    u = directory.user(dl["from_user"])
    if not u or not u.get("active"):
        return {}
    own = u.get("rights") or {}
    out = {}
    for m in modules_for(dl.get("kinds")):
        acts = set(own.get(m) or [])
        if "approve" in acts:
            out[m] = ["view", "approve"]
    return out


def merge(rights: dict, extra: dict) -> dict:
    out = {m: list(a) for m, a in (rights or {}).items()}
    for m, acts in extra.items():
        cur = out.setdefault(m, [])
        for a in acts:
            if a not in cur:
                cur.append(a)
    return out


def effective(username: str, rights: dict, at: datetime | None = None) -> tuple[dict, list[dict]]:
    """Session rights plus what active delegations to this user pass on; and the delegations used (for the screen)."""
    try:
        dls = active_to(username, at)
    except Exception:  # noqa: BLE001 - before the v4.19 tables exist (first start), nothing is delegated
        return rights, []
    if not dls:
        return rights, []
    out, used = rights, []
    for dl in dls:
        extra = passed_on(dl)
        out = merge(out, extra)
        used.append({"id": dl["id"], "from_user": dl["from_user"], "kinds": dl["kinds"], "ends": dl["ends"].isoformat(), "modules": sorted(extra)})
    return out, used


# ------------------------------------------------------------------------------------------------ making and ending
def _log(ref, action, by, detail):
    import json
    db.execute("INSERT INTO approval_log (kind, ref, action, by_user, detail) VALUES ('delegation', %s, %s, %s, %s)",
               (str(ref), action, by, json.dumps(detail, default=str)))


def _date(v, what) -> date:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        raise HTTPException(400, f"Give the {what} date") from None


def create(body: dict, by: str, may_for_others: bool) -> dict:
    from_user = (body.get("from_user") or by).strip()
    to_user = (body.get("to_user") or "").strip()
    if from_user.lower() != by.lower() and not may_for_others:
        raise HTTPException(403, "You can delegate only your own approvals (an administrator can set one up for someone else)")
    if not to_user:
        raise HTTPException(400, "Choose who receives the approvals")
    if from_user.lower() == to_user.lower():
        raise HTTPException(400, "A person cannot delegate to themselves")
    src, dst = directory.user(from_user), directory.user(to_user)
    if not src:
        raise HTTPException(404, f"No user {from_user}")
    if not dst or not dst.get("active"):
        raise HTTPException(400, f"{to_user} is not an active user")
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(400, "Give the reason (for example: annual leave)")
    starts, ends = _date(body.get("starts") or today().isoformat(), "start"), _date(body.get("ends"), "end")
    if ends < starts:
        raise HTTPException(400, "The delegation ends before it starts")
    if starts < today():
        raise HTTPException(400, "A delegation cannot start in the past")
    if (ends - starts).days + 1 > MAX_DAYS:
        raise HTTPException(400, f"A delegation lasts at most {MAX_DAYS} days: make a new one when it ends")
    kinds = body.get("kinds") or None
    if kinds is not None:
        ok = delegable()
        bad = [k for k in kinds if k not in ok]
        if bad:
            raise HTTPException(400, f"Cannot be delegated: {', '.join(bad)}")
        kinds = sorted(set(kinds))
    dl = {"from_user": src["username"], "to_user": dst["username"], "kinds": kinds}
    extra = passed_on({**dl, "from_user": src["username"]})
    if not extra:
        raise HTTPException(400, f"{src['username']} has no approval rights to pass on for these approvals")
    before = dst.get("rights") or {}
    new = sod.gate(merge(before, extra), body.get("justification"), f"{dst['username']} would also hold {src['username']}'s approvals",
                   before=before)
    r = db.fetch_one("""INSERT INTO approval_delegations (from_user, to_user, kinds, starts, ends, reason, created_by)
                        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (src["username"], dst["username"], kinds, starts, ends, reason, by))
    _log(r["id"], "DELEGATED", by, {"from": src["username"], "to": dst["username"], "kinds": kinds, "starts": starts, "ends": ends,
                                     "reason": reason, "rights": extra, "sod": [c["code"] for c in new],
                                     "justification": body.get("justification") if new else None})
    return get(r["id"])


def revoke(did: int, by: str, may_for_others: bool, reason: str | None = None) -> dict:
    d = db.fetch_one("SELECT * FROM approval_delegations WHERE id=%s", (did,))
    if not d:
        raise HTTPException(404, "Delegation not found")
    mine = by.lower() in (d["from_user"].lower(), d["to_user"].lower(), d["created_by"].lower())
    if not mine and not may_for_others:
        raise HTTPException(403, "Only the delegator, the delegate or an administrator can end this delegation")
    if d["revoked_at"]:
        raise HTTPException(400, "This delegation has already been ended")
    db.execute("UPDATE approval_delegations SET revoked_by=%s, revoked_at=now() WHERE id=%s", (by, did))
    _log(did, "DELEGATION_ENDED", by, {"reason": reason})
    return get(did)


def get(did: int) -> dict:
    d = db.fetch_one("SELECT * FROM approval_delegations WHERE id=%s", (did,))
    if not d:
        raise HTTPException(404, "Delegation not found")
    return _view(d)


def _view(d: dict) -> dict:
    t = today()
    state = ("ENDED" if d["revoked_at"] else "EXPIRED" if d["ends"] < t else "SCHEDULED" if d["starts"] > t else "ACTIVE")
    labels = delegable()
    return {**d, "state": state, "kinds_label": [labels.get(k, k) for k in (d["kinds"] or [])] or ["Every approval they may give"]}


def listing(username: str | None = None, include_old: bool = False) -> list[dict]:
    where, args = [], []
    if username:
        where.append("(lower(from_user)=lower(%s) OR lower(to_user)=lower(%s))")
        args += [username, username]
    if not include_old:
        where.append("revoked_at IS NULL AND ends >= %s")
        args.append(today())
    sql = "SELECT * FROM approval_delegations" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY starts DESC, id DESC LIMIT 500"
    return [_view(d) for d in db.fetch_all(sql, tuple(args))]


def ending_soon(days: int = 2) -> list[dict]:
    t = today()
    return [_view(d) for d in db.fetch_all("""SELECT * FROM approval_delegations WHERE revoked_at IS NULL AND ends BETWEEN %s AND %s
                                               ORDER BY ends""", (t, t + timedelta(days=days)))]


def rights_of(username: str | None) -> dict:
    """A user's rights as the access rules see them: their profile's, plus approve rights delegated to them today. For flows
    that check rights in code (reading levels, integrity levels, arrangements, new connections)."""
    u = directory.user(username) if username else None
    if not u or not u.get("active"):
        return {}
    return effective(u["username"], u.get("rights") or {})[0]
