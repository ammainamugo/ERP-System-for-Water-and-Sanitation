"""v4.8 verification-code desk: its own right, codes masked everywhere else."""
from app.auth import core as auth
from app.cis import assurance as A


def test_code_desk_is_its_own_right():
    assert "otp_desk" in auth.MODULES
    assert auth.classify("GET", "/api/cis/integrity/comms/codes")[0] == "otp_desk"
    assert auth.BUILTIN_PROFILES["Customer care agent"][1].get("otp_desk") == ["view"]
    assert not auth.BUILTIN_PROFILES["Meter reader"][1].get("otp_desk")


def test_codes_are_masked_in_the_outbox_pattern():
    assert A._CODE.sub("••••••", "Your code is 123456. It expires") == "Your code is ••••••. It expires"
