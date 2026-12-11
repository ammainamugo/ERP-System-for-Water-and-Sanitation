"""v4.1 meter to cash: risk score routing, hard blocks, evidence rules and the approval levels (no database needed)."""
from datetime import date

from app.cis import screening as SC

S = {**SC.DEFAULTS, "points": dict(SC.DEFAULTS["points"])}
ACC = {"acc_no": "1", "meter_no": "M1", "meter_size": "0.5", "category": "DOMESTIC", "service": "WATER", "latitude": -0.7167, "longitude": 36.4333}
R = {"abs_tolerance_m3": 5}


def ev(flags, cons=10.0, exp=None, large=False, k=1):
    return {"consumption": cons, "expected": exp, "flags": flags, "large": large, "months_spanned": k, "status": "OK"}


def run(e, body=None, source="OFFICE", hist=None):
    return SC.screen(ACC, e, hist or [], date(2026, 12, 1), {"cur_rdg": 100, **(body or {})}, source, R, S)


def test_clean_reading_auto_passes():
    x = run(ev([]))
    assert x["score"] == 0 and x["level"] == 0 and not x["blocked"]


def test_bands_route_to_levels():
    assert run(ev(["LOW"]))["level"] == 1                                  # 30 → L1
    assert run(ev(["VERY_HIGH"]))["level"] == 2                            # 70 → L2
    x = run(ev(["VERY_HIGH", "STUCK"]))                                    # 105 capped at 99 → L3, not blocked
    assert x["score"] == 99 and x["level"] == 3 and not x["blocked"]


def test_hard_rules_block():
    x = run(ev(["NEGATIVE"], cons=-5))
    assert x["blocked"] and x["score"] == 100 and x["level"] == 4
    y = run(ev([]), {"scanned_serial": "OTHER9"})
    assert y["level"] == 4 and y["hits"][0]["rule"] == "SERIAL_MISMATCH"
    z = run(ev([], cons=5000))                                             # ½" meter cannot pass 5,000 m³ in 30 days
    assert any(h["rule"] == "OVER_CAPACITY" for h in z["hits"]) and z["level"] == 4


def test_evidence_rules_only_for_field_readings():
    body = {"ocr_value": 90, "latitude": -0.7067, "longitude": 36.4333}
    f = {h["rule"] for h in run(ev([]), {**body, "photo": None}, "AMI")["hits"]}
    assert "NO_PHOTO" not in f and "GEOFENCE" not in f and "OCR_MISMATCH" in f
    g = {h["rule"] for h in run(ev([]), body, "FIELD")["hits"]}
    assert {"NO_PHOTO", "GEOFENCE", "OCR_MISMATCH"} <= g
    h = {h["rule"] for h in run(ev([]), {**body, "photo": "x", "gps_reason": "meter moved", "ocr_value": 100}, "FIELD")["hits"]}
    assert not ({"NO_PHOTO", "GEOFENCE", "OCR_MISMATCH"} & h)


def test_zero_needs_consecutive_cycles_and_estimate_cap():
    once = run(ev(["ZERO"], cons=0), hist=[{"kind": "ACTUAL", "consumption": 8, "period": date(2026, 11, 1)}])
    assert once["score"] == 0
    twice = run(ev(["ZERO"], cons=0), hist=[{"kind": "ACTUAL", "consumption": 0, "period": date(2026, 11, 1)}])
    assert twice["hits"][0]["rule"] == "ZERO"
    est = [{"kind": "ESTIMATE", "consumption": 9, "period": date(2026, m, 1)} for m in (10, 11)]
    x = run(ev(["NO_READING"], cons=None), {"cur_rdg": None, "exception_code": "GATE_LOCKED"}, hist=est)
    assert any(h["rule"] == "ESTIMATE_STREAK" for h in x["hits"]) and x["level"] >= 2


def test_large_customer_and_sla_escalation():
    from datetime import datetime, timedelta, timezone
    x = run(ev(["LOW"], large=True))
    assert x["level"] == 3
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    assert SC.effective_level({"level": 1, "sla_due": past}) == 2 and SC.effective_level({"level": 3, "sla_due": past}) == 3
    assert SC.meter_capacity("1", 30) == 6.3 * 24 * 30
    assert round(SC._dist_m(-0.7167, 36.4333, -0.7067, 36.4333)) == 1112


def test_failure_codes_are_not_anomalies():
    assert {v[1] for v in SC.FAILURE_CODES.values()} <= {"REREAD", "VERIFY", "SERVICE", "ESTIMATE"}
