"""v4.2 Collections & Disconnection Management: pure rules (no database)."""
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.cis import collections as C

S = C.DEFAULTS


def _facts(**kw):
    f = {"acc_no": "100", "acc": {"zone": "Z1", "category": "Residential(individual)", "grp": "ACTIVE", "status": "ON"},
         "balance": 8000.0, "overdue": 6000.0, "dpd": 45, "ageing": {}, "avg_bill": 2000.0, "months": 4.0, "last_paid": date.today() - timedelta(days=60),
         "paid_months": 2, "broken": 0, "disconnections": 0, "has_phone": True, "new_customer": False, "plan": None, "ptp": None, "order": None,
         "disputes": [], "outage": None, "holds": [], "vulnerable": None, "last_sms": None, "attempts": 0}
    f.update(kw)
    return f


def test_buckets_and_stages():
    assert C.bucket_of(0) == "CURRENT" and C.bucket_of(1) == "1-30" and C.bucket_of(61) == "61-90" and C.bucket_of(400) == "365+"
    assert [C.stage_of(d, S) for d in (0, 1, 11, 31, 61, 181)] == ["PREVENT", "EARLY", "ENGAGE", "ENFORCE", "RECOVER", "RESOLVE"]


def test_scorecard_is_explainable_and_bounded():
    sc, factors = C.score(_facts(dpd=400, months=12, paid_months=0, broken=3, disconnections=2, has_phone=False, new_customer=True), S)
    assert sc == 100 and sum(f["points"] for f in factors) >= 100
    sc, factors = C.score(_facts(dpd=5, months=0.5, paid_months=6), S)
    assert sc == 0 and all("label" in f for f in factors)
    assert C.band_of(20, S) == "LOW" and C.band_of(40, S) == "MEDIUM" and C.band_of(70, S) == "HIGH"


def test_segments():
    assert C.segment_of("MULTI DWELLING UNITS") == "LANDLORD"
    assert C.segment_of("SCHOOLS < 600 M3 PER") == "GOVERNMENT"
    assert C.segment_of("COMMERCIAL/INDUSTRIAL") == "COMMERCIAL"
    assert C.segment_of("Residential(individual)") == "DOMESTIC"
    assert C.provision_segment("Residential", "DISCONNECTED") == "INACTIVE"


def test_strategy_and_next_action():
    d = C.decide(_facts(), S, (50000, 5000))
    assert d["stage"] == "ENFORCE" and d["tier"] == "MEDIUM" and d["next_action"] == "FINAL_NOTICE"
    # below the disconnection threshold: never a notice, keep reminding
    d = C.decide(_facts(overdue=500.0, avg_bill=300.0), S, (50000, 5000))
    assert d["next_action"] == "SMS_OVERDUE"
    # a dispute from CRM holds enforcement
    d = C.decide(_facts(disputes=[{"ref": "TK1", "category_name": "High bill"}]), S, (50000, 5000))
    assert d["next_action"] == "HOLD" and d["holds"][0]["kind"] == "DISPUTE"
    # an outage in the zone holds enforcement too
    d = C.decide(_facts(outage={"ref": "OUT1", "zones": ["Z1"]}), S, (50000, 5000))
    assert d["next_action"] == "HOLD"
    # arrangement and promise are monitored
    assert C.decide(_facts(plan={"plan_no": "PP1", "status": "ACTIVE"}), S, (50000, 5000))["next_action"] in ("MONITOR_PLAN", "HOLD")
    # no phone: small debts get the number collected, larger ones a visit
    assert C.decide(_facts(dpd=15, has_phone=False, overdue=1500.0), S, (50000, 5000))["next_action"] == "COLLECT_CONTACT"
    assert C.decide(_facts(dpd=15, has_phone=False, overdue=9000.0), S, (50000, 5000))["next_action"] == "VISIT"


def test_protected_customer_needs_approval_not_block():
    hs = C.holds_of(_facts(vulnerable="MEDICAL"), S)
    assert hs[0]["kind"] == "PROTECTED" and hs[0]["scope"] == "APPROVAL"
    assert C.protected_kind("SCHOOLS < 600 M3 PER", S) == "SCHOOL"


def test_control_group_is_stable():
    a = [C.control_group(str(10000 + i), 10) for i in range(2000)]
    assert a == [C.control_group(str(10000 + i), 10) for i in range(2000)]
    assert 120 < sum(a) < 280


def test_windows_and_moratorium():
    thu_10 = datetime(2026, 12, 3, 10, 0)
    assert C._in_window(thu_10, [0, 1, 2, 3], 8, 16)
    assert not C._in_window(datetime(2026, 12, 4, 10, 0), [0, 1, 2, 3], 8, 16)      # Friday
    assert not C._in_window(datetime(2026, 12, 3, 17, 0), [0, 1, 2, 3], 8, 16)
    assert not C._in_window(datetime(2026, 12, 25, 10, 0), [0, 1, 2, 3, 4], 8, 16, ["2026-12-25"])
    s = {**S, "moratoria": [{"from": "2026-12-20", "to": "2027-01-05", "reason": "festive", "zones": []}]}
    assert C._moratorium("Z1", s, date(2026, 12, 24)) and not C._moratorium("Z1", s, date(2026, 12, 10))


def test_approval_level_by_amount():
    assert [C._level_for(x, S) for x in (15000, 80000, 300000, 2_000_000)] == ["AUTO", "SUPERVISOR", "MANAGER", "MD"]


def test_policy_validation():
    with pytest.raises(HTTPException):
        C.check_settings({"eligibility": {"notice_days": 3}})
    with pytest.raises(HTTPException):
        C.check_settings({"stages": {"EARLY": 1, "ENGAGE": 40, "ENFORCE": 31, "RECOVER": 61, "RESOLVE": 181}})
    with pytest.raises(HTTPException):
        C.check_settings({"provision": {"DOMESTIC": [1, 2, 3]}})
    with pytest.raises(HTTPException):
        C.check_settings({"matrix": {"LOW": {"LOW": "NOPE"}}})
    C.check_settings({"stages": S["stages"], "bands": S["bands"], "provision": S["provision"], "matrix": S["matrix"]})


def test_geofence_distance():
    assert C._dist_m(-0.7, 36.4, -0.7, 36.4) == 0
    assert 100 < C._dist_m(-0.7, 36.4, -0.701, 36.4) < 120


def test_billing_reads_crm_only_through_crm_api():
    """The mirror of test_boundaries: Billing's collections code reads CRM through crm_api views only."""
    src = (Path(__file__).resolve().parents[1] / "app" / "cis" / "collections.py").read_text()
    assert not re.search(r"\bcrm\.(ticket|category|outage|task)\b", src)
    assert "from ..crm" not in src and "crm_api.open_disputes" in src
