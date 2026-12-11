"""v3.5: reading validation rules (no database needed)."""
from datetime import date

from app.cis.common import DEFAULT_RULES as R
from app.cis.readings import _billed, estimate, evaluate, limits


def hist(values, kind="ACTUAL", start=(2026, 1)):
    y, m = start
    out, rdg = [], 1000.0
    for v in values:
        out.append({"period": date(y, m, 1), "kind": kind, "consumption": v, "prev_rdg": rdg, "cur_rdg": rdg + v})
        rdg += v
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


ACC = {"status": "ON", "meter_role": "NORMAL"}


def test_limits_use_factor_and_tolerance():
    assert limits(20, R) == (8.0, 40.0)          # 20 x 0.4 .. 20 x 2
    assert limits(2, R) == (0.0, 7.0)            # small users: +-5 m3 tolerance


def test_within_range_bills_as_read():
    h = hist([20, 22, 18, 21, 19, 20])
    ev = evaluate(ACC, h, h[-1]["cur_rdg"] + 24, h[-1]["cur_rdg"], None, R)
    assert ev["status"] == "OK" and ev["flags"] == [] and _billed(ev) == 24


def test_high_and_very_high():
    h = hist([20] * 6)
    last = h[-1]["cur_rdg"]
    assert "HIGH" in evaluate(ACC, h, last + 45, last, None, R)["flags"]
    ev = evaluate(ACC, h, last + 70, last, None, R)
    assert "VERY_HIGH" in ev["flags"] and ev["status"] == "FLAGGED" and _billed(ev) is None


def test_negative_and_rollover():
    h = hist([20] * 6)
    assert "NEGATIVE" in evaluate(ACC, h, h[-1]["cur_rdg"] - 5, h[-1]["cur_rdg"], None, R)["flags"]
    ev = evaluate({**ACC, "meter_dials": 4}, h, 15, 9990, None, R)
    assert "ROLLOVER" in ev["flags"] and ev["consumption"] == 25 and ev["status"] == "FLAGGED"  # reviewed: could be a meter change


def test_no_reading_is_estimated_unless_large():
    h = hist([20, 30, 40, 10, 20, 30])
    ev = evaluate(ACC, h, None, h[-1]["cur_rdg"], "GATE_LOCKED", R)
    assert ev["status"] == "ESTIMATE" and _billed(ev) == 20.0       # mean of the last 3 actual
    big = hist([300] * 6)
    assert evaluate(ACC, big, None, big[-1]["cur_rdg"], "GATE_LOCKED", R)["status"] == "FLAGGED"


def test_estimate_ignores_stale_actuals():
    old = hist([50, 50, 50], start=(2024, 1)) + [{"period": date(2026, 10, 1), "kind": "NONE", "consumption": 0,
                                                    "prev_rdg": None, "cur_rdg": None}]
    assert estimate(old, R) == 0.0
    recent = hist([10, 20, 30], start=(2026, 6))
    assert estimate(recent, R) == 20.0


def test_new_account_uses_category_median():
    ev = evaluate(ACC, hist([5]), 1005 + 80, 1005, None, R, category_median=12)
    assert ev["basis_n"] == 1 and "NEW_HIGH" in ev["flags"]


def test_check_meter_is_marked():
    h = hist([20] * 6)
    ev = evaluate({"status": "CHECK METER", "meter_role": "CHECK"}, h, h[-1]["cur_rdg"] + 20, h[-1]["cur_rdg"], None, R)
    assert "CHECK_METER" in ev["flags"]
