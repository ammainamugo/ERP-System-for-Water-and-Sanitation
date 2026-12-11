"""/api/approvals: the register, levels, chains (v4.17, v4.19), the inbox, delegations and segregation-of-duties rules.

Access rules (auth.core.ROUTES): /api/approvals/inbox and /delegations are open to every signed-in user (what each sees follows
their own rights); /sod needs admin; the rest needs config.
"""
from fastapi import APIRouter, Body, Header, HTTPException, Request

from . import chains, delegation, directory, inbox, sod
from . import service as S

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None) if hasattr(req, "state") else None
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _can(u: dict, module: str, action: str) -> bool:
    return action in ((u.get("rights") or {}).get(module) or [])


@router.get("")
def register():
    return S.register()


@router.put("/levels")
def set_levels(body: dict = Body(...), x_user: str = Header(None)):
    S.set_levels(body, x_user)
    return S.register()


@router.get("/log")
def log(limit: int = 50):
    return S.recent(max(1, min(500, limit)))


# ------------------------------------------------------------------------------------------------ chains (v4.19)
@router.get("/chains")
def get_chains():
    return {"chains": chains.all_chains(), "profiles": sorted(directory.profiles()), "max_levels": chains.MAX_LEVELS}


@router.put("/chains/{kind}")
def put_chain(kind: str, body: dict = Body(...), x_user: str = Header(None)):
    return chains.save(kind, body, x_user, directory.profiles())


@router.get("/chains/{kind}/preview")
def preview(kind: str, amount: float | None = None):
    return chains.chain(kind, amount)


# ------------------------------------------------------------------------------------------------ inbox (v4.19)
@router.get("/inbox")
def my_inbox(req: Request, key: str = ""):
    u = _me(req)
    return inbox.collect(u["username"], u.get("rights"), u.get("profile"), only=key or None)


@router.get("/inbox/count")
def my_count(req: Request):
    u = _me(req)
    return inbox.count(u["username"], u.get("rights"), u.get("profile"))


# ------------------------------------------------------------------------------------------------ delegations (v4.19)
@router.get("/delegations")
def delegations(req: Request, all: bool = False, old: bool = False):
    u = _me(req)
    admin = _can(u, "admin", "edit")
    return {"delegations": delegation.listing(None if (all and admin) else u["username"], include_old=old),
            "delegable": delegation.delegable(), "not_delegable": delegation.not_delegable(), "admin": admin,
            "max_days": delegation.MAX_DAYS, "today": delegation.today().isoformat(), "delegated_to_me": u.get("delegated") or []}


@router.post("/delegations")
def add_delegation(req: Request, body: dict = Body(...)):
    u = _me(req)
    return delegation.create(body, u["username"], _can(u, "admin", "edit"))


@router.post("/delegations/{did}/end")
def end_delegation(req: Request, did: int, body: dict = Body(default={})):
    u = _me(req)
    return delegation.revoke(did, u["username"], _can(u, "admin", "edit"), body.get("reason"))


@router.get("/delegations/users")
def delegation_users(req: Request, q: str = ""):
    """Active users to delegate to (name and profile only)."""
    _me(req)
    return {"users": directory.users(q)}


# ------------------------------------------------------------------------------------------------ segregation of duties (v4.19)
@router.get("/sod")
def sod_rules():
    return {"rules": sod.rules(), "severities": sod.SEVERITIES}


@router.post("/sod")
def add_sod(req: Request, body: dict = Body(...)):
    mods, acts = directory.catalogue()
    return sod.save(body, _me(req)["username"], mods, acts)


@router.put("/sod/{rid}")
def edit_sod(req: Request, rid: int, body: dict = Body(...)):
    mods, acts = directory.catalogue()
    return sod.save(body, _me(req)["username"], mods, acts, rid)


@router.delete("/sod/{rid}")
def delete_sod(req: Request, rid: int):
    sod.delete(rid, _me(req)["username"])
    return {"ok": True}


@router.post("/sod/check")
def check(body: dict = Body(...)):
    """The conflicts a set of rights would have (used by the profile editor before saving)."""
    return {"conflicts": sod.conflicts(body.get("rights") or {})}
