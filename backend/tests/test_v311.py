"""v3.11: signed document links (no database: APP_SECRET set)."""
import time

import pytest
from fastapi import HTTPException

from app.cis import outbound as O


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("APP_SECRET", "test-secret-123")


def test_link_round_trip_and_tamper():
    t = O.make_token("BILL", "10102128", {"period": "2026-11-01"})
    d = O.read_token(t)
    assert (d["k"], d["a"], d["p"]) == ("BILL", "10102128", {"period": "2026-11-01"})
    body, sig = t.split(".")
    forged = O._b64(O._unb64(body).replace(b"10102128", b"10102129")) + "." + sig
    with pytest.raises(HTTPException) as e:
        O.read_token(forged)
    assert e.value.status_code == 404


def test_link_expiry(monkeypatch):
    t = O.make_token("STATEMENT", "1", {"start": "2026-01-01", "end": "2026-12-01"}, days=1)
    monkeypatch.setattr(time, "time", lambda: 10 ** 12)
    with pytest.raises(HTTPException) as e:
        O.read_token(t)
    assert e.value.status_code == 410


def test_other_secret_rejects(monkeypatch):
    t = O.make_token("BILL", "1", {})
    monkeypatch.setenv("APP_SECRET", "another")
    with pytest.raises(HTTPException):
        O.read_token(t)
