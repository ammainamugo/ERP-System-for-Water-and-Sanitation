"""v4.9 verified sign-up: human check and one-time codes (latest only, single use, bound to purpose, limited tries)."""
import hashlib

import pytest
from fastapi import HTTPException

from app import db
from app.portal import security as S


def _solve(ch):
    return next(n for n in range(ch["maxnumber"] + 1) if hashlib.sha256(f"{ch['salt']}{n}".encode()).hexdigest() == ch["challenge"])


def test_human_check_is_signed_and_single_use():
    ch = S.challenge()
    S.check_human({**ch, "number": _solve(ch)})
    with pytest.raises(HTTPException):
        S.check_human({**ch, "number": _solve(ch)})                       # replay
    ch2 = S.challenge()
    with pytest.raises(HTTPException):
        S.check_human({**ch2, "number": _solve(ch2), "challenge": "0" * 64})   # tampered
    with pytest.raises(HTTPException):
        S.check_human({**ch2, "number": _solve(ch2)}, honeypot="bot")


def _code_for(vid):
    r = db.fetch_one("SELECT o.phone, o.purpose, m.message FROM portal_otps o JOIN cis_sms_outbox m ON m.id=o.outbox_id WHERE o.vid=%s", (vid,))
    return r["message"][:6]


def test_only_the_latest_code_works_and_only_once(monkeypatch):
    monkeypatch.setattr(S, "COOLDOWN_S", 0)
    phone = "254799000123"
    db.execute("DELETE FROM portal_otps WHERE phone=%s", (phone,))
    db.execute("DELETE FROM portal_otp_failures WHERE phone=%s", (phone,))
    a = S.issue(phone, "REGISTER")
    code_a = _code_for(a["verification_id"])
    b = S.issue(phone, "REGISTER")
    code_b = _code_for(b["verification_id"])
    with pytest.raises(HTTPException, match="newer code"):
        S.verify(a["verification_id"], code_a, "REGISTER")
    with pytest.raises(HTTPException):
        S.verify(b["verification_id"], code_b, "LOGIN")                   # bound to its purpose
    with pytest.raises(HTTPException, match="Wrong code"):
        S.verify(b["verification_id"], "000000" if code_b != "000000" else "111111", "REGISTER")
    assert S.verify(b["verification_id"], code_b, "REGISTER")["phone"] == phone
    with pytest.raises(HTTPException, match="already used"):
        S.verify(b["verification_id"], code_b, "REGISTER")
    msg = db.fetch_one("SELECT m.message FROM portal_otps o JOIN cis_sms_outbox m ON m.id=o.outbox_id WHERE o.vid=%s", (b["verification_id"],))["message"]
    assert code_b not in msg                                                # masked once used


def test_code_locks_after_five_wrong_tries(monkeypatch):
    monkeypatch.setattr(S, "COOLDOWN_S", 0)
    phone = "254799000124"
    db.execute("DELETE FROM portal_otps WHERE phone=%s", (phone,))
    db.execute("DELETE FROM portal_otp_failures WHERE phone=%s", (phone,))
    a = S.issue(phone, "LOGIN")
    good = _code_for(a["verification_id"])
    bad = "123456" if good != "123456" else "654321"
    for _ in range(5):
        with pytest.raises(HTTPException):
            S.verify(a["verification_id"], bad, "LOGIN")
    with pytest.raises(HTTPException, match="Too many wrong"):
        S.verify(a["verification_id"], good, "LOGIN")
