"""v4.6 customer self-service: every account endpoint is behind sign-in and the linked-account check."""
import inspect

from fastapi.testclient import TestClient

from app.portal import selfservice as S


def test_every_account_endpoint_checks_the_account_is_linked():
    for route in S.router.routes:
        fn = route.endpoint
        src = inspect.getsource(fn)
        params = inspect.signature(fn).parameters
        if "acc_no" in params:
            assert "_mine(u, acc_no" in src, route.path      # v4.10: _mine(u, acc_no, write=True) for changes
        elif "rid" in params or "no" in params:
            assert "_mine(u," in src, route.path        # receipts and payment status: checked against the account they belong to
        assert "u" in params, route.path               # signed-in customer required


def test_customer_port_requires_sign_in_for_self_service():
    from app import customer_main as C
    c = TestClient(C.app)
    for path in ("/api/portal/accounts/10100276/overview", "/api/portal/accounts/10100276/statement", "/api/portal/payments/1",
                 "/api/portal/receipts/RC2026-00001.pdf"):
        assert c.get(path).status_code == 401, path


def test_preferences_defaults_are_safe():
    assert S.DEFAULT_PREFS["paperless"] is False and S.DEFAULT_PREFS["reminders"] is True
    assert 20 <= S.DEFAULT_PREFS["high_usage_pct"] <= 300
