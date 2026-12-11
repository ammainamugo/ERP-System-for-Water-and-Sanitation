"""Budget & performance: pure rules (no database)."""
from datetime import date

from app.perf import auto, kpi, periods, phasing


def test_fy_months_and_index():
    ms = periods.months(2026)
    assert ms[0] == date(2026, 7, 1) and ms[-1] == date(2027, 6, 1)
    assert periods.month_index(date(2026, 10, 15)) == 3
    assert periods.fy_of(date(2027, 6, 30)) == 2026 and periods.fy_of(date(2027, 7, 1)) == 2027


def test_traffic_lights_both_polarities():
    assert kpi.rag(100, 100, "H", 0.9) == "green"
    assert kpi.rag(92, 100, "H", 0.9) == "amber"
    assert kpi.rag(85, 100, "H", 0.9) == "red"
    # lower is better: amber up to target / tolerance (111 for 100 at 0.9)
    assert kpi.rag(95, 100, "L", 0.9) == "green"
    assert kpi.rag(110, 100, "L", 0.9) == "amber"
    assert kpi.rag(115, 100, "L", 0.9) == "red"
    assert kpi.rag(None, 100, "H", 0.9) is None
    assert kpi.perf_index(80, 100, "L") == 1.25          # under a cost target is good (>100%)


def test_daily_phasing_adds_up_to_month():
    m = date(2026, 11, 1)
    for ph in ("calendar", "workday", "month_end"):
        w = phasing.weights(ph, m)
        assert abs(sum(w.values()) - 1) < 1e-9
    w = phasing.weights("workday", m)
    assert w[date(2026, 11, 1)] == 0                     # a Sunday
    assert phasing.weights("month_end", m)[date(2026, 11, 30)] == 1


def test_formulas_monthly_and_cumulative():
    vals = {"A": [10, 20, 30], "B": [100, 100, 100]}
    get = lambda c, i: vals[c][i] if 0 <= i < 3 else (50 if i == -1 else None)  # noqa: E731
    assert kpi._formula("{A}/{B}", get, 1) == 0.2
    assert kpi._formula("{A}/{B@-1}", get, 0) == 10 / 50     # previous month (prior year June)
    assert kpi._formula("__import__('os')", get, 0) is None  # only arithmetic is evaluated

    def rng(c, lo, hi):
        xs = [get(c, j) for j in range(lo, hi + 1)]
        return sum(x for x in xs if x is not None)
    # cumulative collection efficiency: collections Jul..Sep over billing Jun..Aug
    assert kpi._formula_cum("{A}/{B@-1}", rng, 2) == (10 + 20 + 30) / (50 + 100 + 100)


def test_aggregation():
    assert kpi._agg([1, 2, None, 3], "SUM") == 6
    assert kpi._agg([1, 2, 3], "AVG") == 2
    assert kpi._agg([5, None, 7], "LAST") == 7
    assert kpi._cum([1, 2, 3], "SUM", 3)[:3] == [1, 3, 6]


def test_bill_type_classification():
    assert auto.classify("Water Bill", "BULK WATER ACCOUNT") == "bulk"
    assert auto.classify("Water Bill", "WATER KIOSKS (prepaid )") == "kiosk"
    assert auto.classify("Water Bill", "RESIDENTIAL/DOMESTIC") == "water"
    assert auto.classify("Illegal connection penalties (water related)", "") == "illegal"
    assert auto.classify("Sewer-connection", "") == "conn_s"
    assert auto.zone_name("Mai-Mahiu") == "MAI MAHIU" and auto.zone_name("site") == "SITE & SERVICE"


def test_adjustment_dates_read_month_first_are_put_back():
    p = date(2026, 6, 1)
    assert auto._adj_day(date(2026, 2, 6), p) == date(2026, 6, 2)     # "2/6/2026" read as 6 Feb
    assert auto._adj_day(date(2026, 6, 19), p) == date(2026, 6, 19)


def test_negative_targets_use_relative_gap():
    # budgeted deficit of 3.82M, actual deficit 3.85M: 0.8% worse -> amber, not red
    assert kpi.rag(-3_850_000, -3_820_000, "H", 0.9) == "amber"
    assert kpi.rag(-2_000_000, -3_820_000, "H", 0.9) == "green"
    assert kpi.rag(-5_000_000, -3_820_000, "H", 0.9) == "red"
    assert round(kpi.perf_index(-3_850_000, -3_820_000, "H"), 3) == 0.992
