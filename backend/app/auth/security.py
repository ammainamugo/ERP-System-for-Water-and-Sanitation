"""The security dashboard (v4.19): sign-in failures and lockouts, privilege changes, segregation-of-duties overrides,
delegations, refused self-approvals, step-up confirmations, sessions and dormant or expiring accounts. Read-only; the
figures come from the audit trail (sys_audit) and the approvals log."""
from __future__ import annotations

import json

from .. import db
from ..approvals import delegation, sod
from ..approvals import service as S

PRIV_PATHS = r"^/api/admin/(users|profiles)"


def dashboard(days: int = 30) -> dict:
    days = max(1, min(365, int(days)))
    since = f"{days} days"
    failed = db.fetch_one("""SELECT count(*) n, count(DISTINCT lower(username)) users, count(DISTINCT ip) ips,
                                    count(*) FILTER (WHERE at > now() - interval '1 day') today_n
                             FROM sys_audit WHERE action='LOGIN_FAILED' AND at > now() - %s::interval""", (since,))
    logins = db.fetch_one("SELECT count(*) n, count(DISTINCT user_id) users FROM sys_audit WHERE action='LOGIN' AND at > now() - %s::interval", (since,))
    by_user = db.fetch_all("""SELECT lower(username) username, count(*) n, max(at) last, string_agg(DISTINCT detail, '; ') why
                              FROM sys_audit WHERE action='LOGIN_FAILED' AND at > now() - %s::interval GROUP BY 1 ORDER BY 2 DESC, 3 DESC LIMIT 50""", (since,))
    by_ip = db.fetch_all("""SELECT ip, count(*) n, count(DISTINCT lower(username)) users, max(at) last
                            FROM sys_audit WHERE action='LOGIN_FAILED' AND at > now() - %s::interval AND ip IS NOT NULL
                            GROUP BY 1 ORDER BY 2 DESC, 3 DESC LIMIT 50""", (since,))
    locked = db.fetch_all("SELECT username, full_name, locked_until, failed FROM sys_users WHERE locked_until > now() ORDER BY locked_until DESC")
    per_day = db.fetch_all("""SELECT (at AT TIME ZONE 'Africa/Nairobi')::date d, count(*) FILTER (WHERE action='LOGIN') ok,
                                     count(*) FILTER (WHERE action='LOGIN_FAILED') failed, count(*) FILTER (WHERE action='DENIED') denied
                              FROM sys_audit WHERE action IN ('LOGIN','LOGIN_FAILED','DENIED') AND at > now() - %s::interval GROUP BY 1 ORDER BY 1""", (since,))
    priv = db.fetch_all(f"""SELECT at, username, action, method, path, status, detail FROM sys_audit
                            WHERE at > now() - %s::interval AND (
                                  (path ~ '{PRIV_PATHS}' AND method IN ('POST','PUT','PATCH','DELETE'))
                               OR action IN ('SOD_OVERRIDE','USER_DISABLED','STEP_UP_FAILED','SETUP'))
                            ORDER BY at DESC LIMIT 200""", (since,))
    denied = db.fetch_all("""SELECT lower(username) username, module, count(*) n, max(at) last FROM sys_audit
                             WHERE action='DENIED' AND at > now() - %s::interval GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 15""", (since,))
    approvals = S.events(days, ("SELF_APPROVAL_REFUSED", "SECOND_LEVEL_REFUSED", "ROLE_REFUSED", "DELEGATED", "DELEGATION_ENDED",
                                "LEVELS", "CHAIN", "SOD_RULE_ADDED", "SOD_RULE_CHANGED", "SOD_RULE_DELETED", "STEP_UP"))
    counts = {}
    for a in approvals:
        counts[a["action"]] = counts.get(a["action"], 0) + 1
    sessions = db.fetch_one("""SELECT count(*) n, count(DISTINCT user_id) users FROM sys_sessions WHERE NOT revoked AND expires_at > now()
                               AND last_seen > now() - make_interval(hours => idle_hours)""")
    accounts = db.fetch_one("""SELECT count(*) FILTER (WHERE active) active,
                                      count(*) FILTER (WHERE active AND (last_login IS NULL OR last_login < now() - interval '90 days')) dormant,
                                      count(*) FILTER (WHERE active AND last_login IS NULL) never,
                                      count(*) FILTER (WHERE active AND expires_at IS NOT NULL AND expires_at < now() + interval '14 days') expiring,
                                      count(*) FILTER (WHERE active AND vendor) vendors,
                                      count(*) FILTER (WHERE active AND must_change) must_change
                               FROM sys_users""")
    dormant = db.fetch_all("""SELECT u.username, u.full_name, p.name profile, u.last_login, u.created_at FROM sys_users u
                              LEFT JOIN sys_profiles p ON p.id=u.profile_id
                              WHERE u.active AND (u.last_login IS NULL OR u.last_login < now() - interval '90 days') ORDER BY u.last_login NULLS FIRST LIMIT 50""")
    admins = db.fetch_all("""SELECT u.username, u.full_name, u.last_login FROM sys_users u JOIN sys_profiles p ON p.id=u.profile_id
                             WHERE u.active AND p.name='Administrator' ORDER BY u.username""")
    conflicts = []
    for p in db.fetch_all("""SELECT p.name, p.rights, (SELECT count(*) FROM sys_users u WHERE u.profile_id=p.id AND u.active) users
                             FROM sys_profiles p WHERE p.name <> 'Administrator'"""):
        r = p["rights"] if isinstance(p["rights"], dict) else json.loads(p["rights"] or "{}")
        c = sod.conflicts(r)
        if c:
            conflicts.append({"profile": p["name"], "users": p["users"], "conflicts": c})
    dl = delegation.listing(None)
    return {
        "days": days,
        "kpis": {"failed_logins": failed["n"], "failed_today": failed["today_n"], "failed_users": failed["users"], "failed_ips": failed["ips"],
                 "logins": logins["n"], "locked_now": len(locked), "privilege_changes": len(priv), "sod_overrides": sum(1 for x in priv if x["action"] == "SOD_OVERRIDE"),
                 "self_approvals_refused": counts.get("SELF_APPROVAL_REFUSED", 0) + counts.get("SECOND_LEVEL_REFUSED", 0),
                 "role_refused": counts.get("ROLE_REFUSED", 0), "delegations_active": sum(1 for d in dl if d["state"] == "ACTIVE"),
                 "sessions": sessions["n"], "session_users": sessions["users"], "administrators": len(admins),
                 "profiles_with_conflicts": len(conflicts), "users_in_conflict": sum(c["users"] for c in conflicts), **accounts},
        "failed_by_user": by_user, "failed_by_ip": by_ip, "locked": locked, "per_day": per_day, "privilege": priv, "denied": denied,
        "approvals": approvals, "delegations": dl, "dormant": dormant, "administrators": admins, "sod": conflicts,
    }
