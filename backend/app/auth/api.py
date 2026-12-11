"""Sign-in endpoints (/api/auth) and the administration window (/api/admin)."""
import io
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import db
from ..cis.common import plain
from . import core

router = APIRouter(tags=["sign-in & administration"])


def _ip(req: Request):
    from ..ratelimit import client_ip
    return client_ip(req)


def _me(req: Request) -> dict:
    u = req.scope.get("state", {}).get("user")
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _cookie(resp: Response, req: Request, token: str | None, days: int = 0):
    secure = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"
    if token:
        resp.set_cookie(core.COOKIE, token, max_age=days * 86400, httponly=True, samesite="lax", secure=secure, path="/")
    else:
        resp.delete_cookie(core.COOKIE, path="/")


# ------------------------------------------------------------------ sign-in
@router.get("/api/auth/status")
def status():
    return {"setup_needed": core.setup_needed()}


@router.post("/api/auth/setup")
def setup(req: Request, body: dict):
    """First run only: create the first administrator."""
    if not core.setup_needed():
        raise HTTPException(400, "The system already has users")
    if not body.get("password"):
        raise HTTPException(400, "Choose a password")
    core.create_user({**body, "profile": "Administrator", "must_change": False}, "setup")
    core.audit_write(None, body.get("username"), "SETUP", "admin", ip=_ip(req), detail="first administrator created")
    return login(req, {"username": body["username"], "password": body["password"]})


@router.post("/api/auth/login")
def login(req: Request, body: dict):
    token, days = core.login(body.get("username", ""), body.get("password", ""), bool(body.get("remember")),
                             _ip(req), req.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True})
    _cookie(resp, req, token, days)
    return resp


@router.post("/api/auth/logout")
def logout(req: Request):
    u = req.scope.get("state", {}).get("user")
    core.logout(req.cookies.get(core.COOKIE))
    if u:
        core.audit_write(u["id"], u["username"], "LOGOUT", "auth", ip=_ip(req))
    resp = JSONResponse({"ok": True})
    _cookie(resp, req, None)
    return resp


@router.get("/api/auth/me")
def me(req: Request):
    u = _me(req)
    return {**{k: v for k, v in u.items() if k != "sid"}, "modules": core.MODULES, "actions": core.ACTIONS}


@router.post("/api/auth/password")
def change_password(req: Request, body: dict):
    u = _me(req)
    row = db.fetch_one("SELECT pw_hash FROM sys_users WHERE id=%s", (u["id"],))
    if not core.check_password(body.get("old", ""), row["pw_hash"]):
        raise HTTPException(400, "The current password is wrong")
    new = body.get("new", "")
    prob = core.password_problem(new, u["username"])
    if prob:
        raise HTTPException(400, prob)
    if core.check_password(new, row["pw_hash"]):
        raise HTTPException(400, "Choose a password different from the current one")
    db.execute("UPDATE sys_users SET pw_hash=%s, must_change=FALSE, pw_changed=now() WHERE id=%s", (core.hash_password(new), u["id"]))
    # other devices are signed out
    db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=%s AND id <> %s", (u["id"], u["sid"]))
    core.audit_write(u["id"], u["username"], "PASSWORD", "auth", ip=_ip(req))
    return {"ok": True}


@router.post("/api/auth/step-up")
def step_up(req: Request, body: dict):
    """v4.19: confirm your password to approve high-value items for a few minutes (the approval chain's step-up amount)."""
    from ..approvals import stepup
    me = _me(req)
    row = db.fetch_one("SELECT pw_hash FROM sys_users WHERE id=%s", (me["id"],))
    if not row or not core.check_password(body.get("password") or "", row["pw_hash"]):
        core.audit_write(me["id"], me["username"], "STEP_UP_FAILED", "auth", ip=_ip(req), ua=req.headers.get("user-agent"))
        raise HTTPException(401, "Wrong password")
    stepup.grant(me["username"])
    core.audit_write(me["id"], me["username"], "STEP_UP", "auth", ip=_ip(req), ua=req.headers.get("user-agent"))
    return {"ok": True, "minutes": stepup.MINUTES}


@router.post("/api/auth/track")
def track(req: Request, body: dict):
    """Page opened in the app (the audit trail records what each user looked at)."""
    u = _me(req)
    core.audit_write(u["id"], u["username"], "PAGE", body.get("module"), "GET", str(body.get("page", ""))[:300],
                     ip=_ip(req), ua=req.headers.get("user-agent"))
    return {"ok": True}


# ------------------------------------------------------------------ administration: users
def _by(req):
    return _me(req)["username"]


@router.get("/api/admin/security")
def security(days: int = 30):
    """v4.19: the security dashboard."""
    from .security import dashboard
    return plain(dashboard(days))


@router.get("/api/admin/modules")
def modules():
    return {"modules": [{"key": k, "label": v[0], "group": v[1]} for k, v in core.MODULES.items()], "actions": core.ACTIONS}


@router.get("/api/admin/users")
def users():
    return plain(db.fetch_all("""SELECT u.id, u.username, u.full_name, u.email, u.phone, u.staff_no, u.profile_id, p.name profile,
                                        u.zones, u.active, u.must_change, u.failed, u.locked_until, u.last_login, u.created_at,
                                        u.created_by, u.pw_changed,
                                        (SELECT count(*) FROM sys_sessions s WHERE s.user_id=u.id AND NOT s.revoked AND s.expires_at > now()) sessions
                                 FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id ORDER BY u.active DESC, u.full_name"""))


def _sod_gate(profile_id, body: dict, username: str, me: dict):
    """v4.3, v4.19: a profile with toxic combinations (Settings → Segregation of duties) is given to someone only with a
    recorded justification; a BLOCK rule refuses it."""
    from ..approvals import sod
    p = db.fetch_one("SELECT name, rights FROM sys_profiles WHERE id=%s", (profile_id,))
    if not p or p["name"] == "Administrator":
        return
    rights = p["rights"] if isinstance(p["rights"], dict) else json.loads(p["rights"] or "{}")
    new = sod.gate(rights, body.get("sod_override"), f"{username or 'this user'} -> {p['name']}")
    if new:
        core.audit_write(me.get("id"), me.get("username"), "SOD_OVERRIDE", "admin",
                         detail=f"{username} -> {p['name']}: {'; '.join(c['name'] for c in new)}. Justification: {body['sod_override']}")


@router.post("/api/admin/users")
def add_user(req: Request, body: dict):
    prof = body.get("profile_id") or (db.fetch_one("SELECT id FROM sys_profiles WHERE name=%s", (body.get("profile"),)) or {}).get("id")
    if prof:
        _sod_gate(prof, body, body.get("username") or "", _me(req))
    r = core.create_user(body, _by(req))
    if body.get("expires_at") or body.get("vendor"):
        db.execute("UPDATE sys_users SET expires_at=%s, vendor=%s WHERE username=%s", (body.get("expires_at") or None, bool(body.get("vendor")), r["username"]))
    return r


@router.patch("/api/admin/users/{uid}")
def edit_user(req: Request, uid: int, body: dict):
    me = _me(req)
    cur = db.fetch_one("SELECT * FROM sys_users WHERE id=%s", (uid,))
    if not cur:
        raise HTTPException(404, "User not found")
    fields = {k: body[k] for k in ("full_name", "email", "phone", "staff_no", "profile_id", "zones", "active", "expires_at", "vendor") if k in body}
    if "profile_id" in fields and fields["profile_id"] != cur["profile_id"]:
        _sod_gate(fields["profile_id"], body, cur["username"], me)
    if uid == me["id"] and (fields.get("active") is False or ("profile_id" in fields and fields["profile_id"] != cur["profile_id"])):
        raise HTTPException(400, "You cannot disable yourself or change your own profile — ask another administrator")
    if fields.get("active") is False or "profile_id" in fields:
        admin_id = db.fetch_one("SELECT id FROM sys_profiles WHERE name='Administrator'")["id"]
        left = db.fetch_one("SELECT count(*) n FROM sys_users WHERE active AND profile_id=%s AND id<>%s", (admin_id, uid))["n"]
        if cur["profile_id"] == admin_id and left == 0 and (fields.get("active") is False or fields.get("profile_id", admin_id) != admin_id):
            raise HTTPException(400, "This is the last active administrator")
    if fields.get("active") is False and cur["active"]:
        from .workload import guard_disable          # v4.12: hand the open work over first
        guard_disable(cur["username"])
    if not fields:
        return {"ok": True}
    sets = ", ".join(f"{k}=%s" for k in fields)
    db.execute(f"UPDATE sys_users SET {sets} WHERE id=%s", (*fields.values(), uid))
    if fields.get("active") is False or "profile_id" in fields:
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=%s", (uid,))
    return {"ok": True}


@router.get("/api/admin/users/{uid}/workload")
def user_workload(uid: int):
    from .workload import workload
    u = db.fetch_one("SELECT username FROM sys_users WHERE id=%s", (uid,))
    if not u:
        raise HTTPException(404, "User not found")
    return workload(u["username"])


@router.post("/api/admin/users/{uid}/transfer")
def user_transfer(req: Request, uid: int, body: dict):
    """Hand a user's open work to others: {to} for everything, or {per: {kind: user}}; optionally {disable: true} afterwards."""
    from .workload import transfer, guard_disable
    u = db.fetch_one("SELECT id, username, active, profile_id FROM sys_users WHERE id=%s", (uid,))
    if not u:
        raise HTTPException(404, "User not found")
    disabling = bool(body.get("disable")) and u["active"]
    if disabling:                                   # refuse before anything moves
        if uid == _me(req)["id"]:
            raise HTTPException(400, "You cannot disable yourself")
        admin_id = db.fetch_one("SELECT id FROM sys_profiles WHERE name='Administrator'")["id"]
        if u["profile_id"] == admin_id and not db.fetch_one(
                "SELECT 1 FROM sys_users WHERE active AND profile_id=%s AND id<>%s", (admin_id, uid)):
            raise HTTPException(400, "This is the last active administrator")
    by = _by(req)
    out = transfer(u["username"], body, by)
    if disabling and not out["remaining"]["total"]:
        guard_disable(u["username"])
        db.execute("UPDATE sys_users SET active=FALSE WHERE id=%s", (uid,))
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=%s", (uid,))
        core.audit_write(_me(req).get("id"), by, "USER_DISABLED", "admin", detail=f"{u['username']} after handing over {out['moved_total']} item(s)")
        out["disabled"] = True
    return out


@router.post("/api/admin/users/{uid}/reset")
def reset_password(req: Request, uid: int):
    if not db.fetch_one("SELECT 1 FROM sys_users WHERE id=%s", (uid,)):
        raise HTTPException(404, "User not found")
    pw = core.temp_password()
    db.execute("UPDATE sys_users SET pw_hash=%s, must_change=TRUE, failed=0, locked_until=NULL WHERE id=%s", (core.hash_password(pw), uid))
    db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=%s", (uid,))
    return {"temporary_password": pw}


@router.post("/api/admin/users/{uid}/unlock")
def unlock(uid: int):
    db.execute("UPDATE sys_users SET failed=0, locked_until=NULL WHERE id=%s", (uid,))
    return {"ok": True}


@router.delete("/api/admin/users/{uid}")
def delete_user(req: Request, uid: int):
    """Users who have done anything are disabled, not deleted, so the audit trail keeps their name."""
    if uid == _me(req)["id"]:
        raise HTTPException(400, "You cannot delete yourself")
    u = db.fetch_one("SELECT username FROM sys_users WHERE id=%s", (uid,))
    if not u:
        raise HTTPException(404, "User not found")
    from .workload import guard_disable                  # v4.12: hand the open work over first
    guard_disable(u["username"])
    used = db.fetch_one("SELECT 1 FROM sys_audit WHERE user_id=%s AND action NOT IN ('LOGIN_FAILED') LIMIT 1", (uid,))
    if used:
        db.execute("UPDATE sys_users SET active=FALSE WHERE id=%s", (uid,))
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=%s", (uid,))
        return {"disabled": True, "message": f"{u['username']} has activity in the audit trail, so the user was disabled instead of deleted"}
    db.execute("DELETE FROM sys_users WHERE id=%s", (uid,))
    return {"deleted": True}


# ------------------------------------------------------------------ profiles and rights
@router.get("/api/admin/profiles")
def profiles():
    from ..approvals import sod
    rows = db.fetch_all("""SELECT p.*, (SELECT count(*) FROM sys_users u WHERE u.profile_id=p.id AND u.active) users
                           FROM sys_profiles p ORDER BY p.builtin DESC, p.name""")
    for r in rows:
        rr = r["rights"] if isinstance(r["rights"], dict) else json.loads(r["rights"] or "{}")
        r["sod"] = [] if r["name"] == "Administrator" else sod.conflicts(rr)
    return plain(rows)


def _clean_rights(r: dict) -> dict:
    return {m: [a for a in core.ACTIONS if a in (r.get(m) or [])] for m in core.MODULES if r.get(m)}


@router.post("/api/admin/profiles")
def add_profile(req: Request, body: dict):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name the profile")
    if db.fetch_one("SELECT 1 FROM sys_profiles WHERE lower(name)=lower(%s)", (name,)):
        raise HTTPException(400, "A profile with this name exists")
    rights = body.get("rights")
    if body.get("copy_from"):
        src = db.fetch_one("SELECT rights FROM sys_profiles WHERE id=%s", (body["copy_from"],))
        rights = src["rights"] if src else {}
    r = db.fetch_one("INSERT INTO sys_profiles (name, description, rights, updated_by) VALUES (%s,%s,%s,%s) RETURNING id",
                     (name, body.get("description"), json.dumps(_clean_rights(rights or {})), _by(req)))
    return {"id": r["id"]}


@router.put("/api/admin/profiles/{pid}")
def edit_profile(req: Request, pid: int, body: dict):
    p = db.fetch_one("SELECT * FROM sys_profiles WHERE id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Profile not found")
    if p["name"] == "Administrator" and "rights" in body:
        raise HTTPException(400, "The Administrator profile always has every right")
    new_name = (body.get("name") or p["name"]).strip()
    if p["name"] == "Administrator" and new_name != "Administrator":
        raise HTTPException(400, "The Administrator profile cannot be renamed")
    if p["builtin"] and new_name != p["name"]:
        raise HTTPException(400, "Built-in profiles keep their names (copy the profile to make one with another name)")
    if new_name.lower() != p["name"].lower() and db.fetch_one("SELECT 1 FROM sys_profiles WHERE lower(name)=lower(%s)", (new_name,)):
        raise HTTPException(400, "A profile with this name exists")
    rights = _clean_rights(body["rights"]) if "rights" in body else p["rights"]
    if "rights" in body and p["name"] != "Administrator":
        # v4.19: a change of rights that creates a toxic combination is checked now, for everyone who holds the profile
        from ..approvals import sod
        held = db.fetch_one("SELECT count(*) n FROM sys_users WHERE profile_id=%s AND active", (pid,))["n"]
        before = p["rights"] if isinstance(p["rights"], dict) else json.loads(p["rights"] or "{}")
        new = sod.gate(rights, body.get("sod_override") if held else "no user holds this profile yet",
                       f"{new_name} ({held} user(s))", before=before)
        if new:
            me = _me(req)
            core.audit_write(me.get("id"), me.get("username"), "SOD_OVERRIDE", "admin",
                             detail=f"profile {new_name} ({held} user(s)): {'; '.join(c['name'] for c in new)}. Justification: {body.get('sod_override') or 'no user holds it yet'}")
    db.execute("UPDATE sys_profiles SET name=%s, description=%s, rights=%s, updated_by=%s, updated_at=now() WHERE id=%s",
               (new_name, body.get("description", p["description"]), json.dumps(rights), _by(req), pid))
    return {"ok": True}


@router.delete("/api/admin/profiles/{pid}")
def delete_profile(pid: int):
    p = db.fetch_one("SELECT * FROM sys_profiles WHERE id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Profile not found")
    if p["name"] == "Administrator":
        raise HTTPException(400, "The Administrator profile cannot be deleted")
    if db.fetch_one("SELECT 1 FROM sys_users WHERE profile_id=%s", (pid,)):
        raise HTTPException(400, "Users still have this profile: move them to another profile first")
    db.execute("DELETE FROM sys_profiles WHERE id=%s", (pid,))
    return {"ok": True}


# ------------------------------------------------------------------ sessions
@router.get("/api/admin/sessions")
def sessions():
    return plain(db.fetch_all("""SELECT s.id, u.username, u.full_name, s.created_at, s.last_seen, s.expires_at, s.ip, s.user_agent
                                 FROM sys_sessions s JOIN sys_users u ON u.id=s.user_id
                                 WHERE NOT s.revoked AND s.expires_at > now() ORDER BY s.last_seen DESC"""))


@router.delete("/api/admin/sessions/{sid}")
def end_session(sid: int):
    db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE id=%s", (sid,))
    return {"ok": True}


# ------------------------------------------------------------------ audit trail
def _audit_where(user, module, action, start, end, q):
    w, a = ["TRUE"], []
    if user:
        w.append("username=%s"); a.append(user)
    if module:
        w.append("module=%s"); a.append(module)
    if action:
        w.append("action=%s"); a.append(action)
    try:
        if start:
            w.append("at >= %s"); a.append(date.fromisoformat(start))
        if end:
            w.append("at < %s"); a.append(date.fromisoformat(end) + timedelta(days=1))
    except ValueError:
        raise HTTPException(400, "Dates are YYYY-MM-DD") from None
    if q:
        w.append("(path ILIKE %s OR detail ILIKE %s OR query ILIKE %s)"); a += [f"%{q}%"] * 3
    return " AND ".join(w), a


@router.get("/api/admin/audit")
def audit(user: str = "", module: str = "", action: str = "", start: str = "", end: str = "", q: str = "", limit: int = 500):
    w, a = _audit_where(user, module, action, start, end, q)
    rows = db.fetch_all(f"SELECT * FROM sys_audit WHERE {w} ORDER BY at DESC LIMIT %s", (*a, max(1, min(limit, 5000))))
    summary = db.fetch_all(f"""SELECT username, count(*) n, count(*) FILTER (WHERE action NOT IN ('VIEW','PAGE','EXPORT')) changes,
                                      count(*) FILTER (WHERE action IN ('DENIED','LOGIN_FAILED')) refused, max(at) last
                               FROM sys_audit WHERE {w} GROUP BY 1 ORDER BY 2 DESC LIMIT 50""", a)
    users_ = [r["username"] for r in db.fetch_all("SELECT DISTINCT username FROM sys_audit WHERE username IS NOT NULL ORDER BY 1")]
    return {"rows": plain(rows), "summary": plain(summary), "users": users_,
            "modules": {k: v[0] for k, v in core.MODULES.items()}}


@router.get("/api/admin/audit/export")
def audit_export(user: str = "", module: str = "", action: str = "", start: str = "", end: str = "", q: str = ""):
    import xlsxwriter
    w, a = _audit_where(user, module, action, start, end, q)
    rows = db.fetch_all(f"SELECT * FROM sys_audit WHERE {w} ORDER BY at DESC LIMIT 100000", a)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "remove_timezone": True})
    ws = wb.add_worksheet("Audit trail")
    hd = wb.add_format({"bold": True, "bg_color": "#17375E", "font_color": "white"})
    dt = wb.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"})
    cols = ["at", "username", "action", "module", "method", "path", "query", "status", "ms", "ip", "detail"]
    ws.write_row(0, 0, ["When", "User", "Action", "Module", "Method", "Path", "Query", "Status", "ms", "IP", "Detail"], hd)
    for i, r in enumerate(rows, 1):
        for j, c in enumerate(cols):
            v = r[c]
            if isinstance(v, datetime):
                ws.write_datetime(i, j, v.replace(tzinfo=None), dt)
            elif v is not None:
                ws.write(i, j, v)
    ws.set_column(0, 0, 19); ws.set_column(1, 4, 12); ws.set_column(5, 5, 40); ws.set_column(10, 10, 80)
    ws.autofilter(0, 0, len(rows), len(cols) - 1); ws.freeze_panes(1, 0)
    wb.close()
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="audit_trail.xlsx"'})
