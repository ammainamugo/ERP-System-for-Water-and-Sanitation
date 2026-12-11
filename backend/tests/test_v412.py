"""v4.12: meter-reading exception policy, reason mapping, date parsing, history range."""
from datetime import date

from app.cis import readings as R
from app.cis.common import rules

P = date(2026, 12, 1)
WS, WO = "WATER_AND_SEWER", "WATER_ONLY"


def _hist(vals, kind="ACTUAL", start=date(2025, 12, 1)):
    out, rd = [], 1000.0
    for i, v in enumerate(vals):
        p = R._add_months(start, i)
        out.append({"period": p, "prev_rdg": rd, "cur_rdg": rd + v, "consumption": v, "kind": kind})
        rd += v
    return out


def _acc(status="ON", service=WO):
    return {"acc_no": "T1", "status": status, "service": service, "meter_role": "NORMAL", "meter_dials": 6, "category": "DOMESTIC"}


def _prior(codes):
    """codes for the months before P, most recent last."""
    return {R._add_months(P, -(len(codes) - i)): c for i, c in enumerate(codes)}


def test_reason_words():
    assert R.reason_code("Gate Locked") == "GATE_LOCKED"
    assert R.reason_code("Meter box locked") == "METER_BOX_LOCKED"
    assert R.reason_code("No Meter") == "NO_METER"
    assert R.reason_code("Not Using") == "NOT_IN_USE"
    assert R.reason_code("Not Seen") == "NOT_SEEN"
    assert R.reason_code("UNDER-CONSUMPTION") is None and R.reason_code("") is None


def test_dates_either_way_round():
    assert R._date_in("12/5/26 12:00 AM", P) == date(2026, 12, 5)        # month/day/year
    assert R._date_in("05/12/2026", P) == date(2026, 12, 5)              # day/month/year
    assert R._date_in("2026-12-04", P) == date(2026, 12, 4)


def test_repeat_run_first_quiet_escalate():
    r = rules()
    acc = _acc()
    assert R.exception_policy(acc, "GATE_LOCKED", _prior(["", ""]), P, r)["ticket"] == "INVESTIGATE"
    p2 = R.exception_policy(acc, "GATE_LOCKED", _prior(["", "GATE_LOCKED"]), P, r)
    assert p2["n"] == 2 and not p2["flag"] and not p2["ticket"]
    p4 = R.exception_policy(acc, "METER_COVERED", _prior(["GATE_LOCKED", "NOT_SEEN", "GATE_LOCKED"]), P, r)
    assert p4["n"] == 4 and p4["flag"] == "EXC_PERSIST" and p4["ticket"] == "DISCONNECT"
    p6 = R.exception_policy(acc, "GATE_LOCKED", _prior(["GATE_LOCKED"] * 5), P, r)
    assert p6["flag"] is None and p6["ticket"] == "DISCONNECT"


def test_no_meter_first_then_only_connected():
    r = rules()
    assert R.exception_policy(_acc("CONP"), "NO_METER", _prior([""]), P, r)["flag"] == "NO_METER"
    assert R.exception_policy(_acc("CONP"), "NO_METER", _prior(["NO_METER"]), P, r)["flag"] is None
    assert R.exception_policy(_acc("ON"), "NO_METER", _prior(["NO_METER"]), P, r)["flag"] == "NO_METER"


def test_zero_rules_by_status_and_service():
    r = rules()
    h = _hist([10] * 12)
    prev = h[-1]["cur_rdg"]
    assert "ZERO" in R.evaluate(_acc("ON", WO), h, prev, prev, None, r)["flags"]          # water only, connected
    assert "ZERO" not in R.evaluate(_acc("ON", WS), h, prev, prev, None, r)["flags"]      # water & sewer at zero
    ev = R.evaluate(_acc("CONP", WO), h, prev + 2, prev, None, r)                         # cut off: low use not flagged ...
    assert "LOW" not in ev["flags"] and "ZERO" not in ev["flags"]


def test_cut_off_use_first_month_only():
    r = rules()
    h = _hist([10] * 6 + [0] * 3)
    prev = h[-1]["cur_rdg"]
    ev = R.evaluate(_acc("CONP"), h, prev + 8, prev, None, r)
    assert "CUTOFF_USE" in ev["flags"] and ev["policy"]["ticket"] == "CUTOFF_USE"
    h2 = _hist([10] * 9)
    assert "CUTOFF_USE" not in R.evaluate(_acc("CONP"), h2, h2[-1]["cur_rdg"] + 8, h2[-1]["cur_rdg"], None, r)["flags"]


def test_high_needs_to_leave_own_range():
    r = rules()
    h = _hist([5, 5, 5, 40, 5, 5, 5, 5, 5, 5, 5, 5])            # once used 40 m³ in the year
    prev = h[-1]["cur_rdg"]
    ev = R.evaluate(_acc(), h, prev + 30, prev, None, r)          # 30 m³: 6x the average but inside its own range
    assert not {"HIGH", "VERY_HIGH"} & set(ev["flags"])
    ev = R.evaluate(_acc(), h, prev + 60, prev, None, r)
    assert "VERY_HIGH" in ev["flags"]


def test_months_spanned_kept():
    r = rules()
    h = _hist([10] * 6) + _hist([0, 0], kind="ESTIMATE", start=date(2026, 6, 1))
    prev = h[5]["cur_rdg"]
    assert R.evaluate(_acc(), h, prev + 30, prev, None, r)["months_spanned"] == 3


# ------------------------------------------------------------------ v4.12: active users only; hand over work before disabling
def _user(name, active=True, expired=False):
    import secrets
    from app import db
    from app.auth import core
    db.execute("DELETE FROM sys_sessions WHERE user_id IN (SELECT id FROM sys_users WHERE username=%s)", (name,))
    db.execute("DELETE FROM sys_users WHERE username=%s", (name,))
    core.create_user({"username": name, "full_name": name, "profile": "Meter reader", "password": "T" + secrets.token_hex(8) + "9",
                      "must_change": False}, "pytest")
    db.execute("UPDATE sys_users SET active=%s, expires_at=CASE WHEN %s THEN now() - interval '1 day' END WHERE username=%s",
               (active, expired, name))
    return db.fetch_one("SELECT id FROM sys_users WHERE username=%s", (name,))["id"]


def test_only_active_users_can_be_given_work():
    import pytest
    from fastapi import HTTPException
    from app.auth import workload as W
    _user("pytest_off", active=False)
    _user("pytest_exp", expired=True)
    _user("pytest_on")
    W.require_active("pytest_on")
    W.require_active(None)                       # unassigning is allowed
    for who in ("pytest_off", "pytest_exp", "nobody_here"):
        with pytest.raises(HTTPException):
            W.require_active(who)


def test_work_must_be_handed_over_before_disabling():
    import pytest
    from fastapi import HTTPException
    from app import db
    from app.auth import workload as W
    uid = _user("pytest_holder")
    _user("pytest_taker")
    _user("pytest_off2", active=False)
    lead = db.fetch_one("SELECT lead_no, assigned_to FROM cis_leads WHERE status IN ('NEW','CONTACTED') ORDER BY lead_no LIMIT 1")
    if not lead:
        pytest.skip("no open lead to hand over")
    try:
        db.execute("UPDATE cis_leads SET assigned_to='pytest_holder' WHERE lead_no=%s", (lead["lead_no"],))
        w = W.workload("pytest_holder")
        assert w["total"] >= 1 and any(i["key"] == "lead" for i in w["items"])
        with pytest.raises(HTTPException) as e:
            W.guard_disable("pytest_holder")
        assert e.value.status_code == 409 and e.value.detail["workload"]["total"] == w["total"]
        for bad in ({"to": "pytest_off2"}, {"to": "pytest_holder"}):          # disabled target, or the same person
            with pytest.raises(HTTPException):
                W.transfer("pytest_holder", bad, "pytest")
        r = W.transfer("pytest_holder", {"per": {"lead": "pytest_taker"}}, "pytest")
        assert r["moved"].get("lead", 0) >= 1 and not any(i["key"] == "lead" for i in r["remaining"]["items"])
        assert db.fetch_one("SELECT assigned_to FROM cis_leads WHERE lead_no=%s", (lead["lead_no"],))["assigned_to"] == "pytest_taker"
        assert uid
    finally:
        db.execute("UPDATE cis_leads SET assigned_to=%s WHERE lead_no=%s", (lead["assigned_to"], lead["lead_no"]))


def test_every_workload_source_query_runs():
    from app import db
    from app.auth import workload as W
    for key, (label, table, col, cond, ref) in W.SOURCES.items():
        db.fetch_one(f"SELECT count(*) n, min({ref}) r FROM {table} WHERE lower({col})=lower(%s) AND {cond}", ("x",))


# ------------------------------------------------------------------ v4.12: where the customer is
def test_lookup_location_filter_partitions_accounts():
    from app.cis import accounts as A
    every, yes, no = A.search()["total"], A.search(gps="YES"), A.search(gps="NO")
    assert yes["total"] + no["total"] == every
    assert all(r["latitude"] for r in yes["rows"]) and not any(r["latitude"] for r in no["rows"])
    assert all(r["loc_src"] in ("ACCOUNT", "READING", "LISTING", "UPLOAD") for r in yes["rows"])


def test_zero_position_is_not_a_position():
    from app import db
    from app.cis import account360 as L
    a = db.fetch_one("SELECT acc_no FROM cis_accounts WHERE latitude = 0 LIMIT 1")
    if a:
        assert all(p["lat"] and p["lon"] for p in L.location(a["acc_no"])["points"])
