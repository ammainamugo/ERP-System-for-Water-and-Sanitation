"""v3.6: sign-in, rights map, audit redaction, phone numbers (no database needed)."""
from app.auth import core
from app.cis.messaging import phone254


def test_password_hash_round_trip():
    h = core.hash_password("Water2026x")
    assert h.startswith("pbkdf2_sha256$") and core.check_password("Water2026x", h) and not core.check_password("water2026x", h)
    assert core.hash_password("Water2026x") != h            # salted


def test_password_rules():
    assert core.password_problem("short1") and core.password_problem("lettersonly") and core.password_problem("alice2026x", "alice")
    assert core.password_problem("Naivasha2026") is None


def test_classify_requests():
    assert core.classify("GET", "/api/cis/readings") == ("cis_readings", "view")
    assert core.classify("POST", "/api/cis/billing/2026-12-01/approve") == ("cis_billing", "approve")
    assert core.classify("POST", "/api/cis/invoices/INV1/cancel/decide") == ("cis_invoices", "approve")
    assert core.classify("PUT", "/api/cis/meters/jobs/3/install") == ("meters", "edit")
    assert core.classify("DELETE", "/api/admin/users/3") == ("admin", "delete")
    assert core.classify("GET", "/api/admin/audit") == ("audit", "view")
    assert core.classify("POST", "/api/cis/disconnections/order/approve") == ("disconnections", "approve")
    assert core.classify("POST", "/api/cis/field/jobs/1/install") == ("field", "add")
    assert core.classify("GET", "/api/gl/statements") == ("gl", "view")


def test_profiles_cover_known_modules_only():
    for name, (_, rights) in core.BUILTIN_PROFILES.items():
        assert set(rights) <= set(core.MODULES), name
        for acts in rights.values():
            assert set(acts) <= set(core.ACTIONS)
    assert core.BUILTIN_PROFILES["Administrator"][1]["admin"] == core.ACTIONS
    assert "approve" not in core.BUILTIN_PROFILES["Billing officer"][1]["cis_billing"]


def test_audit_redacts_secrets():
    s = core.redact('{"username": "a", "password": "Secret123", "new": "X1yyyyyy"}')
    assert "Secret123" not in s and "X1yyyyyy" not in s and '"username": "a"' in s


def test_phone_numbers():
    assert phone254("0712 345 678") == "254712345678"
    assert phone254("+254 112 345 678") == "254112345678"
    assert phone254("712345678") == "254712345678"
    assert phone254("12345") is None and phone254(None) is None
