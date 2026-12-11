"""v3.2: locked system-worked indicators, budget preparation spreads and workflow (no database)."""
from app.perf import kpi, prep


def test_system_worked_indicators_are_locked():
    assert kpi.is_locked({"actual_source": "FORMULA:{A}/{B}"})
    assert kpi.is_locked({"actual_source": "AUTO:coll:total"})
    assert kpi.is_locked({"actual_source": "BUDGET:@expense"})
    assert not kpi.is_locked({"actual_source": None})
    assert not kpi.is_locked({"actual_source": ""})


def test_item_spreads_add_up_to_the_amount():
    for ph in ("even", "calendar", "quarterly"):
        m = prep.spread(1200.0, ph, 2027)
        assert len(m) == 12 and abs(sum(m) - 1200) < 1e-6
    once = prep.spread(500.0, "once", 2027, phase_month=3)
    assert once[3] == 500 and sum(once) == 500
    q = prep.spread(400.0, "quarterly", 2027)
    assert [i for i, v in enumerate(q) if v] == [0, 3, 6, 9]          # Jul, Oct, Jan, Apr
    shape = [0.1] * 10 + [0.0, 0.0]
    pat = prep.spread(1000.0, "pattern", 2027, shape=shape)
    assert abs(pat[0] - 100) < 1e-9 and pat[11] == 0
    assert prep.spread(1000.0, "pattern", 2027, shape=None) == [1000 / 12] * 12   # no shape: equal months


def test_workflow_steps():
    allowed = {a: (frm, to) for a, (frm, to, _) in prep.ACTIONS.items()}
    assert allowed["submit"] == ({"DRAFT", "RETURNED"}, "SUBMITTED")
    assert "DRAFT" not in allowed["approve"][0]                       # nothing skips Finance's review
    assert allowed["approve"][1] == "APPROVED" and allowed["review"][1] == "REVIEWED"
    assert prep.EDITABLE == {"DRAFT", "RETURNED"}


def test_statement_trees_add_up():
    from app.perf import drill
    ls = {
        "R-A": {"code": "R-A", "name": "Water", "section": "REV", "grp": "Water", "line_type": "INCOME", "sort": 1, "is_cash": True, "is_billing": True},
        "R-B": {"code": "R-B", "name": "Rent", "section": "OTHER", "grp": "Other", "line_type": "INCOME", "sort": 2, "is_cash": True, "is_billing": False},
        "E-A": {"code": "E-A", "name": "Salaries", "section": "EXP", "grp": "Staff", "line_type": "EXPENSE", "sort": 3, "is_cash": True, "is_billing": False},
        "C-A": {"code": "C-A", "name": "Pipes", "section": "CAPEX", "grp": "Capex", "line_type": "CAPEX", "sort": 4, "is_cash": True, "is_billing": False},
    }
    vals = {"R-A": [100.0, 110.0], "R-B": [5.0, 5.0], "E-A": [80.0, 90.0], "C-A": [20.0, 0.0]}
    n = 2
    inc, exp, cap = [105.0, 115.0], [80.0, 90.0], [20.0, 0.0]
    coll, principal = [90.0, 100.0], [1.0, 1.0]
    cf = []
    cash = 50.0
    for i in range(n):
        net = coll[i] + 5 - exp[i] - cap[i] - principal[i]
        cf.append({"opening_cash": cash, "closing_cash": cash + net}); cash += net
    parts = {"income": inc, "expense": exp, "net": [25.0, 25.0], "capex": cap, "billing": [100.0, 110.0], "noncash_inc": [0, 0],
             "cash_inc": [5.0, 5.0], "cash_exp": exp, "dep": [0, 0], "prov_bd": [0, 0], "prov_other": [0, 0],
             "collections": coll, "principal": principal, "cf": cf}
    model = {"current_rate": 0.95, "collections_current_part": [85.0, 95.0], "collections_arrears_part": [5.0, 5.0]}
    open_rows = [{"grp": "CASH", "name": "Bank", "amount": 50}, {"grp": "RECEIVABLES", "name": "Debtors", "amount": 200}]
    t = drill.build_trees("actual", ls, vals, n, parts, model, open_rows, [("CASH", "Cash", "A"), ("RECEIVABLES", "Receivables", "A")])
    rev = t["is"][0]
    assert rev["values"] == inc and sum(g["values"][1] for g in rev["children"]) == 115
    cash_node = t["bs"][0]
    assert abs(cash_node["values"][1] - cf[1]["closing_cash"]) < 1e-9           # opening + movements = cash flow closing
    recv = t["bs"][1]
    assert recv["values"][1] == 200 + 210 - 190                                    # opening + billing - collections
    assert t["cf"][-1]["values"] == [c["closing_cash"] for c in cf]
