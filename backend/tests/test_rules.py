"""Unit tests for the billing rules (no database needed).  Run: pytest backend/tests"""
import pandas as pd

from app.engine import rules
from app.engine.rules import EngineInputs, compute_water_bill


def row(**kw):
    base = {"ACCOUNT NO": "1", "ACCOUNT STATUS": "ON", "SERVICE": "WATER_ONLY",
            "CATEGORY": "Residential(individual)", "PREVIOUS READING": 0, "CURRENT READING": 0,
            "CONSUMPTION": 0, "WATER BILL": 0, "SEWER BILL": 0, "SANITATION LEVY": 0,
            "NUMBER OF HOUSES": 0, "OTHERS": 0, "READING": "ACTUAL", "EXEMPT TYPE": None}
    base.update(kw)
    return base


def run(rows, **inp):
    return rules.run(pd.DataFrame(rows), EngineInputs(**inp))


def test_domestic_graduated_tariff():
    # 6*110 + 14*120 + 5*130
    assert compute_water_bill("Residential(individual)", 25) == 660 + 1680 + 650


def test_commercial_and_flat_rates():
    assert compute_water_bill("GOVERNMENT", 60) == 50 * 130 + 10 * 140
    assert compute_water_bill("MULTI DWELLING UNITS", 10) == 1300
    assert compute_water_bill("WATER KIOSKS (prepaid )", 10) == 1000


def test_normal_water_and_sewer_with_levy():
    r = run([row(SERVICE="WATER_AND_SEWER", **{"PREVIOUS READING": 100, "CURRENT READING": 110,
                                               "CONSUMPTION": 10})]).iloc[0]
    assert r["Computed Water Bill"] == 660 + 4 * 120
    assert r["Computed Sewer Bill"] == compute_water_bill("Residential(individual)", 7.5)
    assert r["Computed Levy"] == round(r["Computed Water Bill"] * 0.05, 2)
    assert r["Billing Note"] == "NORMAL_CALC"


def test_inactive_has_no_bill():
    r = run([row(**{"ACCOUNT STATUS": "DORMANT", "CURRENT READING": 50})]).iloc[0]
    assert r["Billing Note"] == "INACTIVE_NO_VALUE" and r["Computed Water Bill"] == 0


def test_average_reading_uses_consumption_column():
    r = run([row(READING="AVERAGE", CONSUMPTION=13, **{"PREVIOUS READING": 5, "CURRENT READING": 5})]).iloc[0]
    assert r["Computed Water Bill"] == compute_water_bill("Residential(individual)", 13)
    assert r["Billing Note"].startswith("AVERAGE_READING_CONS")


def test_zero_consumption_ws_uses_history_and_switch():
    rows = [row(SERVICE="WATER_AND_SEWER", **{"ACCOUNT NO": "9"})]
    v5 = run(rows, history_lookup_6={"9": 10.0}, history_lookup_6_true={"9": 24.25}).iloc[0]
    v3 = run(rows, history_lookup_6={"9": 10.0}, history_lookup_6_true={"9": 24.25},
             use_true_actual=False).iloc[0]
    assert v5["Billing Note"] == "ZERO_REPORTED_CONS_AVG_6_TRUE_ACTUAL_24.25"
    assert v3["Billing Note"] == "ZERO_REPORTED_CONS_AVG_6_ACTUAL_10.00"
    assert v5["Computed Water Bill"] == 0 and v5["Computed Levy"] == 0


def test_gate_locked_not_billed():
    r = run([row(SERVICE="WATER_AND_SEWER", **{"EXEMPT TYPE": "Gate Locked"})]).iloc[0]
    assert r["Billing Note"] == "ON_GATE_LOCKED_NO_BILL"


def test_sewer_only_by_houses():
    r = run([row(SERVICE="SEWER_ONLY", **{"NUMBER OF HOUSES": 4, "ACCOUNT NO": "7"})],
            billing_lookup={"7": "HOUSES"}).iloc[0]
    assert r["Computed Sewer Bill"] == 1400


def test_tariff_versions_change_bills():
    import copy
    from app.engine.tariffs import DEFAULT_RATES, Tariff, validate_rates
    from app.engine import rules
    new = copy.deepcopy(DEFAULT_RATES)
    new["blocks"]["domestic"][0][1] = 125          # first 6 m3 at 125 instead of 110
    t2 = Tariff.from_rates(new, name="new")
    old = rules.compute_water_bill("Residential(individual)", 20)
    assert old == 6 * 110 + 14 * 120
    assert rules.compute_water_bill("Residential(individual)", 20, t2) == 6 * 125 + 14 * 120
    assert validate_rates(DEFAULT_RATES) == []
    bad = copy.deepcopy(DEFAULT_RATES)
    bad["blocks"]["school"][-1][0] = 100           # last block must be open-ended
    bad["categories"]["kiosk"].append("GOVERNMENT")  # a category in two groups
    errs = validate_rates(bad)
    assert any("last block" in e for e in errs) and any("GOVERNMENT" in e for e in errs)


def test_bill_month_uses_month_end():
    from datetime import date
    from app.tariff_store import bill_date, first_billing_month
    assert bill_date(date(2026, 11, 1)) == date(2026, 11, 30)
    assert first_billing_month(date(2026, 11, 15)) == date(2026, 11, 1)
    assert bill_date(date(2028, 2, 1)) == date(2028, 2, 29)


def test_weeks_friday_to_thursday_cut_at_fy():
    from datetime import date
    from app.analysis.weekly import weeks, week_in_month
    wk = weeks(2026)
    assert wk[0]["start"] == "2026-07-01" and wk[0]["end"] == "2026-07-02"           # Wed-Thu, cut at 1 July
    assert all(date.fromisoformat(w["start"]).weekday() == 4 for w in wk[1:])        # every later week starts Friday
    assert all(date.fromisoformat(w["end"]).weekday() == 3 for w in wk[:-1])         # and ends Thursday
    assert wk[-1]["end"] == "2027-06-30"
    assert sum(w["days"] for w in wk) == 365
    assert week_in_month(date(2026, 10, 1)) == 1 and week_in_month(date(2026, 10, 29)) == 5
