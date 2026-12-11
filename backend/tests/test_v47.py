"""v4.7 four front doors on their own ports, one system."""
from fastapi.testclient import TestClient

from app import access


def test_ports_and_public_overrides(monkeypatch):
    assert [access.port(k) for k in ("main", "portal", "staff", "customer_app")] == [8000, 8001, 8002, 8003]
    monkeypatch.setenv("PUBLIC_CUSTOMER_APP_PORT", "9003")
    assert access.port("customer_app") == 9003
    monkeypatch.setenv("PORTAL_URL", "https://www.example.co.ke/")
    assert access.url("portal") == "https://www.example.co.ke"


def test_customer_app_is_the_customer_server_with_its_own_page():
    from app import customer_main as C
    paths = set(C.customer_app.openapi()["paths"])
    assert any(p.startswith("/api/portal/accounts/") for p in paths)
    assert not any(p.startswith(("/api/cis/", "/api/admin/", "/api/auth/")) for p in paths)
    assert TestClient(C.customer_app).get("/api/cis/accounts").status_code == 404
