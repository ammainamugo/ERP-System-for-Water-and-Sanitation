"""v3.7.1: the starting Settings reference data reproduces what the code used to hard-code (no database needed)."""
import pytest

from app import db, refdata as R


@pytest.fixture(autouse=True)
def seed_only(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no database in this test")
    monkeypatch.setattr(db, "fetch_all", boom)
    R.invalidate()
    yield
    R.invalidate()


def test_status_lists_match_old_constants():
    assert set(R.status_codes("billed")) == {"ON", "CONP"}
    assert set(R.status_codes("active_connection")) == {"ON", "CONP", "CHECK METER", "CHECK_METER", "CORT"}
    assert set(R.status_codes("active_connection", exclude_group="CHECK")) == {"ON", "CONP", "CORT"}
    assert set(R.status_codes(group="CHECK")) == {"CHECK METER", "CHECK_METER"}
    assert {"ON", "CONP", "CHECK METER", "PENDING_PAYMENT", "DISCONNECTED"} <= set(R.status_codes("pursue_debt"))


def test_service_lists_match_old_constants():
    assert set(R.service_codes("water")) == {"WATER_ONLY", "WATER_AND_SEWER", "WATER_AND_SEWE"}
    assert set(R.service_codes("sewer")) == {"WATER_AND_SEWER", "WATER_AND_SEWE", "SEWER_ONLY", "SEWER_METERED"}   # v3.13: metered sewer
    assert R.service_codes_exact(True, False) == ["WATER_ONLY"]
    assert set(R.service_codes_exact(True, True)) == {"WATER_AND_SEWER", "WATER_AND_SEWE"}
    assert set(R.service_codes_exact(False, True)) == {"SEWER_ONLY", "SEWER_METERED"}
    assert R.engine_service("SEWER_METERED") == "SEWER_ONLY" and not R.is_assessed("SEWER_METERED") and R.is_assessed("SEWER_ONLY")
    assert "EXHAUSTER" not in R.service_codes("billing_run")


def test_aliases_and_system_codes():
    assert R.canonical_service("water_and_sewe") == "WATER_AND_SEWER"
    assert R.canonical_status("check_meter") == "CHECK METER"
    assert R.status_for("ACTIVE", "X") == "ON"
    assert R.status_for("CLOSED", "X") == "TERMINATED"
    assert R.is_sewer_only("SEWER_ONLY") and not R.is_sewer_only("WATER_AND_SEWER")
    assert R.sql_in(["ON", "O'X"]) == "('ON','O''X')" and R.sql_in([]) == "(NULL)"


def test_survey_fee_and_approver_fee_changes(monkeypatch):
    from app.cis import connections as N
    fees = {"connection_fee": 2500, "sewer_connection": 5000, "deposit": {"_default": 2500}, "free_metres": 20, "per_metre": 350}
    monkeypatch.setattr(N, "settings", lambda: {"fees": fees, "approvals": 2, "finance_max_months": 6})
    a = {"service": "WATER_ONLY", "category": "Residential(individual)", "bom": [{"code": "PE-20", "amount": 2800}], "distance_m": 30,
         "finance_materials": False, "finance_months": None, "survey_fee": 500, "fee_overrides": None}
    q = N.quote(a)
    assert [l["bill_type"] for l in q["lines"]] == ["SURVEY_FEE", "NEW_CONNECTION_WATER", "DEPOSIT", "MATERIAL_FITTINGS"]
    assert q["total"] == 500 + 2500 + 2500 + 2800
    a["fee_overrides"] = {"deposit": 3000, "materials": 2000, "sewer_connection": 9999}   # sewer fee ignored: water only
    c = N.charges(a)
    assert (c["deposit"], c["materials"], c["sewer_connection"], c["standard"]["deposit"]) == (3000, 2000, None, 2500)
    assert N.quote(a)["total"] == 500 + 2500 + 3000 + 2000


def test_manual_reading_inputs():
    from fastapi import HTTPException
    from app.cis.readings import STATUS_GROUP, _inputs
    assert _inputs({"cur_rdg": "120"}) == (None, 120.0, "ACTUAL", "MONTHLY")
    assert _inputs({"exception_code": "gate_locked"}) == ("GATE_LOCKED", None, "ESTIMATE", "MONTHLY")
    assert _inputs({"method": "average"})[2] == "AVERAGE"
    for bad in ({"method": "ACTUAL"}, {"method": "ESTIMATE"}, {"method": "AVERAGE", "bill_type": "FINAL"}, {"cur_rdg": -1}, {"method": "X"}):
        with pytest.raises(HTTPException):
            _inputs(bad)
    assert {STATUS_GROUP[s] for s in ("OK", "ACCEPTED", "ESTIMATE")} == {"ACTIVE"}
    assert STATUS_GROUP["FLAGGED"] == "PENDING" and STATUS_GROUP["CANCELLED"] == "CANCELLED"


def test_addable_service_rules():
    from app.cis.requests import addable_service
    assert addable_service("WATER_ONLY")[0] == "SEWER"
    assert addable_service("SEWER_ONLY")[0] == "WATER"
    assert addable_service("WATER_AND_SEWER")[0] is None
    assert addable_service("WATER_AND_SEWE")[0] is None          # alias of water and sewer
    svc, why = addable_service("EXHAUSTER")
    assert svc is None and "cannot add" in why
