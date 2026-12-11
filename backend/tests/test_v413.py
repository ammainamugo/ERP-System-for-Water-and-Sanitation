"""v4.13: baseline quick wins — default-deny access rule, pay-tag rate limit, foreign-key indexes."""
import re
import secrets

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from app.auth import core
from app.auth.middleware import PUBLIC

OPEN = ("/api/public/", "/api/portal/", "/api/integration/")


def _walk(routes, pre=""):
    for r in routes:
        if type(r).__name__ == "_IncludedRouter":           # FastAPI 0.165 wraps included routers
            yield from _walk(r.original_router.routes, pre + (getattr(r.include_context, "prefix", "") or ""))
        elif hasattr(r, "original_router"):
            yield from _walk(r.original_router.routes, pre)
        else:
            yield r, pre + getattr(r, "path", "")


def _staff_routes(app: FastAPI):
    for r, p in _walk(app.routes):
        if p.startswith("/api/") and p not in PUBLIC and not p.startswith(OPEN):
            for m in getattr(r, "methods", None) or []:
                yield m, re.sub(r"\{[^}]+\}", "1", p)


def test_every_staff_route_has_an_access_rule():
    from app import main, staff_main
    missing = sorted({f"{m} {p}" for a in (main.app, staff_main.app) for m, p in _staff_routes(a)
                      if core.classify(m, p)[0] == core.UNMAPPED})
    assert not missing, "Add a rule to auth/core.py ROUTES for:\n" + "\n".join(missing)


def test_unknown_path_is_refused():
    assert core.classify("GET", "/api/something-new/list") == (core.UNMAPPED, "view")
    assert core.classify("GET", "/api/cis/staff") == ("cis_accounts", "view")
    assert core.classify("GET", "/api/health") == ("dashboard", "view")


def _signed_in_admin():
    from app.main import app
    name, pw = "pytest_admin413", "T" + secrets.token_hex(8) + "9"
    db.execute("DELETE FROM sys_sessions WHERE user_id IN (SELECT id FROM sys_users WHERE username=%s)", (name,))
    db.execute("DELETE FROM sys_users WHERE username=%s", (name,))
    core.create_user({"username": name, "full_name": "pytest", "profile": "Administrator", "password": pw, "must_change": False}, "pytest")
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
    return c, name


def test_middleware_denies_unmapped_even_for_administrator():
    c, name = _signed_in_admin()
    try:
        r = c.get("/api/something-new/list")
        assert r.status_code == 403 and "no access rule" in r.json()["detail"]
        assert c.get("/api/cis/staff").status_code not in (401, 403)      # passes the access check (422: needs a parameter)
        row = db.fetch_one("SELECT detail FROM sys_audit WHERE username=%s AND path='/api/something-new/list' ORDER BY id DESC LIMIT 1", (name,))
        assert row and row["detail"] == "no access rule"
    finally:
        db.execute("DELETE FROM sys_sessions WHERE user_id IN (SELECT id FROM sys_users WHERE username=%s)", (name,))
        db.execute("DELETE FROM sys_users WHERE username=%s", (name,))


def test_pay_tag_is_rate_limited():
    from app import ratelimit
    from app.main import app
    c = TestClient(app)
    ratelimit._hits.clear()
    codes = [c.get(f"/api/public/pay-tag/NC26{i:05d}").status_code for i in range(31)]
    assert 429 not in codes[:30] and codes[30] == 429
    ratelimit._hits.clear()


def test_foreign_keys_have_an_index():
    rows = db.fetch_all("""
        SELECT c.relname, a.attname FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=k.conkey[1]
        WHERE k.contype='f' AND array_length(k.conkey,1)=1
          AND NOT EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid=c.oid AND i.indkey[0]=k.conkey[1])""")
    assert not rows, f"foreign keys without an index: {[(r['relname'], r['attname']) for r in rows]}"
