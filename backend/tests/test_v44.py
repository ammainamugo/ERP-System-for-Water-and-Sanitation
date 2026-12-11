"""v4.4 route books, employee mobile app and the three front doors: pure rules (no database)."""
from app import mobile as M
from app.auth import core as auth
from app.cis import routebooks as RB


def test_streak_counts_unbroken_cycles_only():
    assert RB._streak(["mike", "mike", "mike"], "MIKE") == 3
    assert RB._streak(["mike", "rose", "mike"], "mike") == 1
    assert RB._streak(["rose", "mike"], "mike") == 0
    assert RB._streak([], "mike") == 0


def test_rotation_defaults():
    assert RB.DEFAULTS["rotate_after"] >= 2 and RB.DEFAULTS["max_meters"] > 0 and RB.DEFAULTS["enforce"] is True


def test_features_follow_rights():
    none = M.features_for({})
    assert not any(none.values())
    reader = M.features_for({"mobile_app": ["view"], "cis_readings": ["view", "add"], "field": ["view", "add"]})
    assert reader["read"] and not reader["approvals"] and not reader["orders"]
    # the app switched off for the profile: nothing, whatever the other rights
    assert not any(M.features_for({"cis_readings": ["view", "add"], "field": ["view", "add"]}).values())


def test_every_feature_names_real_rights():
    for key, (label, about, rights) in M.FEATURES.items():
        assert label and about and rights, key
        for mod, act in rights:
            assert mod in auth.MODULES, (key, mod)
            assert act in ("view", "add", "edit", "delete", "approve"), (key, act)


def test_new_modules_and_routes():
    assert "route_books" in auth.MODULES and "mobile_app" in auth.MODULES
    assert auth.classify("POST", "/api/cis/route-books/assign") == ("route_books", "add")
    assert auth.classify("GET", "/api/mobile/home") == ("mobile_app", "view")
    assert auth.classify("GET", "/api/admin/mobile/matrix")[0] == "admin"


def test_staff_port_allows_only_phone_apis():
    from app import staff_main as S
    for ok in ("/api/mobile/home", "/api/cis/readings", "/api/auth/login", "/api/health"):
        assert ok.startswith(S.ALLOWED), ok
    for no in ("/api/admin/users", "/api/cis/payments", "/api/cis/integrity/chain", "/api/gl/journals"):
        assert not no.startswith(S.ALLOWED), no


def test_customer_port_exposes_only_public_apis():
    from fastapi.testclient import TestClient
    from app import customer_main as C
    c = TestClient(C.app)
    for p in ("/api/cis/accounts", "/api/admin/users", "/api/auth/login", "/api/mobile/home"):
        r = c.get(p)
        assert r.status_code == 404, (p, r.status_code)
    paths = set(C.app.openapi()["paths"])
    assert any(p.startswith("/api/public/site") for p in paths)
    assert not any(p.startswith(("/api/cis/", "/api/admin/", "/api/auth/")) for p in paths)
