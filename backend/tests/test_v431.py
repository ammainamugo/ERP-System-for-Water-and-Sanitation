"""v4.31: people (module 12: HR, payroll, leave) and operations (module 13: production, sewer, exhausters, asset and maintenance).

Roadmap acceptance tests
  HR         a position cannot be filled twice; a leaver's system access ends on the exit date; bank-detail changes need HR approval
             and SMS the staff member; (demo) a new meter reader is hired and has the staff app on day one.
  Payroll    KRA golden examples; a mid-month rate change applies only from its effective date; a March payroll uses March's rates
             even if run in April; parallel-run differences are zero; the SHA file total equals payroll SHIF; a staff member
             without an SHA number blocks the file with a named list.
  Leave      public holidays are never counted; balances accrue monthly to the cent of a day; a relief officer cannot be on leave
             the same days.
  Production a missing daily log alerts by 10:00; a failed E. coli test opens an incident ticket; the water balance sums to 100 %.
  Sewer      an overflow ticket near a manhole links to it; an effluent exceedance alerts until closed with a corrective action.
  On-site    a trip without a discharge record cannot close; the quote matches the tariff; reminders 11 months after emptying.
  Assets     a spare issued to a job reduces stock and adds cost to that asset; a pump past its service hours opens a PM job itself.

Every test works in months and places of its own (the shared test database keeps earlier runs)."""
import csv
import io
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.cis import charges as CH  # noqa: E402
from app.hub import core as hub  # noqa: E402
from app.main import app  # noqa: E402
from app.operations import common as OC, network as N, onsite as O, production as PD  # noqa: E402
from app.people import common as C, hr as H, leave as LV, payroll as PR, rates as R  # noqa: E402

auth.seed()
D = Decimal
EAT = ZoneInfo("Africa/Nairobi")


def _month(lo=4000, hi=8999) -> date:
    for _ in range(200):
        m = date(lo + secrets.randbelow(hi - lo), 1 + secrets.randbelow(12), 1)
        if not db.fetch_one("SELECT 1 FROM pay_runs WHERE period=%s", (m,)) and not db.fetch_one(
                "SELECT 1 FROM hr_employees WHERE hire_date BETWEEN %s AND %s", (m, C.month_end(m))):
            return m
    raise AssertionError("no free month")


def _position(n=1, profile=None, dept=None) -> dict:
    return H.save_position({"code": f"P-{secrets.token_hex(3).upper()}", "title": "Test officer", "department": dept or f"D{secrets.token_hex(2).upper()}",
                            "grade": "G7", "approved": n, "profile": profile}, "hr_x")


def _hire(pos: dict, m: date, basic=50000, login=False, exit_end=True, **kw) -> dict:
    out = H.hire({"full_name": kw.pop("full_name", f"Test Person {secrets.token_hex(2)}"), "id_no": str(20000000 + secrets.randbelow(9999999)),
                  "position": pos["code"], "hire_date": str(kw.pop("hire_date", m)), "basic_pay": basic, "kra_pin": "A0" + secrets.token_hex(4).upper() + "Z",
                  "nssf_no": secrets.token_hex(4), "sha_no": kw.pop("sha_no", "SHA" + secrets.token_hex(4)), "phone": kw.pop("phone", "0722" + str(100000 + secrets.randbelow(899999))),
                  "bank": {"bank": "KCB", "bank_code": "01", "branch": "Naivasha", "account_no": str(1100000000 + secrets.randbelow(99999999))},
                  "create_login": login, **kw}, "hr_x")
    if exit_end:
        db.execute("UPDATE hr_employees SET exit_date=%s WHERE id=%s", (C.month_end(m), out["employee"]["id"]))
    return out


# ================================================================================================ HR
def test_a_position_cannot_be_filled_twice():
    m = _month()
    p = _position(1)
    _hire(p, m)
    with pytest.raises(HTTPException) as e:
        _hire(p, m)
    assert e.value.status_code == 409 and "cannot be filled twice" in e.value.detail
    with pytest.raises(HTTPException):
        H.open_vacancy({"position": p["code"]}, "hr_x")                       # nothing free to advertise either
    H.save_position({**p, "approved": 2}, "hr_x")
    v = H.open_vacancy({"position": p["code"]}, "hr_x")
    c = H.add_candidate(v["id"], {"full_name": "Jane Wanjiku", "phone": "0711000000"}, "hr_x")
    H.move_candidate(c["id"], {"stage": "OFFERED", "score": 82}, "hr_x")
    h = _hire(p, m, vacancy_id=v["id"], candidate_id=c["id"])
    assert db.fetch_one("SELECT status FROM hr_vacancies WHERE id=%s", (v["id"],))["status"] == "FILLED"
    assert db.fetch_one("SELECT stage, employee_id FROM hr_candidates WHERE id=%s", (c["id"],)) == {"stage": "HIRED", "employee_id": h["employee"]["id"]}
    with pytest.raises(HTTPException):
        H.save_position({**p, "approved": 1}, "hr_x")                         # the establishment cannot drop below who holds it


def test_a_new_meter_reader_is_hired_with_the_staff_app_on_day_one_and_a_leaver_loses_access_on_the_exit_date():
    p = _position(1, profile="Meter reader", dept="REVENUE")
    out = _hire(p, date.today(), basic=38000, login=True, exit_end=False)
    lg = out["login"]
    assert lg["profile"] == "Meter reader" and lg["temporary_password"]
    u = auth.directory_user(lg["username"]) if hasattr(auth, "directory_user") else None
    rights = (u or {}).get("rights") or db.fetch_one("SELECT p.rights FROM sys_users s JOIN sys_profiles p ON p.id=s.profile_id WHERE s.username=%s",
                                                     (lg["username"],))["rights"]
    assert "view" in rights.get("mobile_app", [])                           # the staff app, from the first day
    assert auth.login(lg["username"], lg["temporary_password"], False, "testclient", "pytest")
    assert db.fetch_one("SELECT 1 FROM cis_sms_outbox WHERE kind='HR_WELCOME' AND message LIKE %s", (f"%{lg['username']}%",))
    # the exit date: the login stops at midnight after it, open sessions too
    e = out["employee"]
    future = date.today() + timedelta(days=5)
    x = H.start_exit(e["id"], {"exit_date": str(future), "reason": "Resignation"}, "hr_x")
    exp = db.fetch_one("SELECT expires_at FROM sys_users WHERE username=%s", (lg["username"],))["expires_at"]
    assert exp == datetime.combine(future + timedelta(days=1), time(0, 0), EAT)
    assert [c["key"] for c in x["checklist"]] == ["STORES", "ICT", "FINANCE", "HR"]
    with pytest.raises(HTTPException):
        H.complete_exit(x["id"], "hr_x")                                     # not cleared yet
    db.execute("UPDATE hr_exits SET exit_date=%s WHERE id=%s", (date.today() - timedelta(days=1), x["id"]))
    db.execute("UPDATE hr_employees SET exit_date=%s WHERE id=%s", (date.today() - timedelta(days=1), e["id"]))
    H._end_access(lg["username"], date.today() - timedelta(days=1))          # the day has passed
    with pytest.raises(HTTPException) as err:
        auth.login(lg["username"], lg["temporary_password"], False, "testclient", "pytest")
    assert err.value.status_code == 401
    for k in ("STORES", "ICT", "FINANCE", "HR"):
        H.clear(x["id"], k, {"note": "ok"}, f"{k.lower()}_x")
    H.complete_exit(x["id"], "hr_x")
    H.close_leavers()
    assert H.employee(e["id"])["status"] == "EXITED" and not db.fetch_one("SELECT active FROM sys_users WHERE username=%s", (lg["username"],))["active"]


def test_bank_details_change_only_with_hr_approval_and_the_staff_member_gets_an_sms():
    m = _month()
    p = _position(1)
    out = _hire(p, m)
    e = out["employee"]
    db.execute("UPDATE hr_employees SET username=%s WHERE id=%s", (f"staff{e['id']}", e["id"]))
    r = H.request_change(e["id"], {"kind": "BANK", "bank": {"bank": "Equity", "bank_code": "68", "account_no": "0170299999999"}}, f"staff{e['id']}")
    assert H.employee(e["id"])["bank"]["bank"] == "KCB"                      # nothing changes until HR approves
    with pytest.raises(HTTPException):
        H.request_change(e["id"], {"kind": "BANK", "bank": {"bank": "Co-op", "account_no": "011"}}, f"staff{e['id']}")   # one at a time
    with pytest.raises(HTTPException) as err:
        H.approve_change(r["no"], f"staff{e['id']}")                       # not your own
    assert err.value.status_code == 403
    with pytest.raises(HTTPException):
        H.update(e["id"], {"bank": {"bank": "X", "account_no": "1"}}, "hr_x")    # HR cannot go round it either
    H.approve_change(r["no"], "hr_y")
    assert H.employee(e["id"])["bank"]["account_no"] == "0170299999999"
    sms = db.fetch_one("SELECT message FROM cis_sms_outbox WHERE kind='HR_BANK_CHANGE' AND message LIKE %s", (f"%{r['no']}%",))
    assert sms and "****9999" in sms["message"] and "call HR" in sms["message"]


# ================================================================================================ payroll
def test_kra_golden_examples():
    on = date(2026, 6, 1)                                                   # NSSF year 4 limits; SHIF and the levy deductible
    cases = {20000: (D("1200.00"), D("550.00"), D("300.00"), D("17950.00"), D("0.00")),
             50000: (D("3000.00"), D("1375.00"), D("750.00"), D("44875.00"), D("5845.85")),
             150000: (D("6480.00"), D("4125.00"), D("2250.00"), D("137145.00"), D("33526.85")),
             1000000: (D("6480.00"), D("27500.00"), D("15000.00"), D("951020.00"), D("292740.35"))}
    for gross, (nssf, shif, ahl, taxable, paye) in cases.items():
        g = PR.golden(gross, on=on)
        assert (g["nssf"], g["shif"], g["ahl"], g["taxable"], g["paye"]) == (nssf, shif, ahl, taxable, paye), gross
    assert PR.golden(5000, on=on)["shif"] == D("300.00")                    # the SHIF minimum
    old = PR.golden(50000, on=date(2025, 6, 1))                             # year 3 limits (8,000 / 72,000)
    assert old["nssf"] == D("3000.00")
    assert PR.golden(100000, on=date(2025, 6, 1))["nssf"] == D("4320.00")
    assert PR.golden(50000, on=date(2024, 11, 1))["taxable"] == D("47840.00")   # year 2 NSSF (2,160); before December 2024 only NSSF came off


def _payroll(m, n=2, **kw):
    p = _position(n)
    staff = [_hire(p, m, basic=50000 + 10000 * i, **kw)["employee"] for i in range(n)]
    return p, staff


def test_a_mid_month_rate_change_applies_from_its_day_and_march_uses_marchs_rates_even_if_run_in_april():
    y = 9000 + secrets.randbelow(999)
    m = date(y, 3, 1)
    p, staff = _payroll(m, 1)
    r2 = R.propose({"code": "SHIF", "effective_from": f"{y}-04-01", "value": {"rate": 0.0275, "min": 300}, "source": "Test gazette"}, "pay_x")
    R.approve(r2["id"], "fin_x")
    r1 = R.propose({"code": "SHIF", "effective_from": f"{y}-03-16", "value": {"rate": 0.03, "min": 300}, "source": "Test gazette",
                    "reference": "GN 1/T"}, "pay_x")
    with pytest.raises(HTTPException):
        R.approve(r1["id"], "pay_x")                                       # not the person who proposed it
    R.approve(r1["id"], "fin_x")
    run = PR.prepare(m, "pay_x")                                            # run "in April" or any time: March's own days decide
    s = run["slips"][0]
    expect = C.d(D(50000) * D("0.0275") * 15 / 31 + D(50000) * D("0.03") * 16 / 31)
    assert C.d(s["shif"]) == expect and [x["from"][:10] for x in run["rates"]] == [f"{y}-03-01", f"{y}-03-16"]
    april = date(y, 4, 1)
    db.execute("UPDATE hr_employees SET exit_date=%s WHERE id=%s", (C.month_end(april), staff[0]["id"]))
    assert C.d(PR.prepare(april, "pay_x")["slips"][0]["shif"]) == D("1375.00")
    PR.approve(run["id"], "fin_x")
    with pytest.raises(HTTPException):                                      # no rate back-dated into a locked month
        R.propose({"code": "AHL", "effective_from": f"{y}-03-20", "value": {"employee": 0.02, "employer": 0.02}, "source": "Test"}, "pay_x")
    with pytest.raises(HTTPException):
        PR.add_input({"period": str(m), "employee": staff[0]["staff_no"], "code": "OVERTIME", "amount": 1000}, "pay_x")


def test_payroll_order_floor_pro_rata_journal_and_loans():
    m = _month()
    p = _position(3)
    full = _hire(p, m, basic=60000)["employee"]
    joiner = _hire(p, m, basic=60000, hire_date=m + timedelta(days=15))["employee"]
    poor = _hire(p, m, basic=30000)["employee"]
    PR.add_recurring(full["id"], {"code": "HOUSE", "amount": 15000, "from_period": str(m)}, "pay_x")
    PR.add_recurring(poor["id"], {"code": "SACCO", "amount": 25000, "from_period": str(m)}, "pay_x")
    PR.add_input({"period": str(m), "employee": full["staff_no"], "code": "OVERTIME", "amount": 4000}, "pay_x")
    run = PR.prepare(m, "pay_x")
    by = {s["employee_id"]: s for s in run["slips"]}
    dim = C.days_in(m)
    assert C.d(by[joiner["id"]]["gross"]) == C.d(D(60000) * (dim - 15) / dim) and by[joiner["id"]]["days"] == dim - 15
    f = by[full["id"]]
    assert C.d(f["gross"]) == D("79000.00")
    g = PR.golden(79000, on=date(2026, 6, 1)) if m >= date(2026, 2, 1) else None
    assert g and C.d(f["paye"]) == g["paye"] and C.d(f["net"]) == D("79000") - g["nssf"] - g["shif"] - g["ahl"] - g["paye"]
    pz = by[poor["id"]]
    assert C.d(pz["net"]) >= C.d(D(30000) * D("0.3333")) and any(x["code"] == "DEDUCTION_CUT" for x in pz["flags"])
    jl = PR.journal(PR.run(run["id"]))
    assert sum(C.d(x["debit"]) for x in jl) == sum(C.d(x["credit"]) for x in jl)
    assert {x.get("department") for x in jl if x["account_no"] == C.setting("salary_account")} == {p["department"]}
    with pytest.raises(HTTPException):
        PR.approve(run["id"], "pay_x")                                     # the preparer does not approve
    done = PR.approve(run["id"], "fin_x")
    assert done["status"] == "APPROVED" and done["posting_id"]
    pst = db.fetch_one("SELECT sum(debit) d, sum(credit) c FROM gl_posting_lines WHERE posting_id=%s", (done["posting_id"],))
    assert pst["d"] == pst["c"] == sum(C.d(x["debit"]) for x in jl)
    st = PR.statutory_totals(m)
    assert st["PAYE"] == done["totals"]["paye"] and st["NITA"] == D("150.00")


def _bc_csv(run) -> str:
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(["staff_no", "code", "amount"])
    for s in run["slips"]:
        for k, v in PR.ours(s).items():
            if k in PR.BC_CODES:
                w.writerow([s["staff_no"], k, f"{v:.2f}"])
    return b.getvalue()


def test_parallel_run_shows_zero_differences_and_names_any():
    m = _month()
    _payroll(m, 3)
    run = PR.prepare(m, "pay_x")
    PR.import_bc(m, _bc_csv(run), "pay_x")
    cmp = PR.compare(m)
    assert cmp["zero"] and cmp["matched"] == 3 and cmp["differences"] == []
    text = _bc_csv(run).replace(f"{run['slips'][0]['staff_no']},PAYE,{C.d(run['slips'][0]['paye']):.2f}",
                                f"{run['slips'][0]['staff_no']},PAYE,{C.d(run['slips'][0]['paye']) + 1:.2f}")
    PR.import_bc(m, text, "pay_x")
    d = PR.compare(m)["differences"]
    assert len(d) == 1 and d[0]["code"] == "PAYE" and d[0]["diff"] == D("-1.00")


def test_the_sha_file_total_equals_payroll_shif_and_a_missing_number_blocks_it_by_name():
    m = _month()
    p = _position(3)
    a = _hire(p, m, basic=45000)["employee"]
    b = _hire(p, m, basic=85000, sha_no=None, full_name="Wairimu Nosha")["employee"]
    run = PR.prepare(m, "pay_x")
    assert any(f["code"] == "NO_SHA_NO" for s in run["slips"] if s["employee_id"] == b["id"] for f in s["flags"])
    PR.approve(run["id"], "fin_x")
    with pytest.raises(HTTPException) as e:
        PR.sha_file(m)
    assert e.value.status_code == 409 and "Wairimu Nosha" in e.value.detail["message"] and b["staff_no"] in e.value.detail["staff"][0]
    db.execute("UPDATE hr_employees SET sha_no='SHA-FIXED-1' WHERE id=%s", (b["id"],))
    rows = list(csv.DictReader(io.StringIO(PR.sha_file(m))))
    assert len(rows) == 2 and sum(D(r["SHIF amount"]) for r in rows) == PR.run(run["id"])["totals"]["shif"]
    nssf = list(csv.DictReader(io.StringIO(PR.nssf_file(m))))
    assert sum(D(r["Employee total"]) for r in nssf) == PR.run(run["id"])["totals"]["nssf"]
    assert D(nssf[0]["Tier I (employee)"]) == D("540.00")
    p10 = list(csv.DictReader(io.StringIO(PR.p10(m))))
    assert sum(D(r["PAYE tax"]) for r in p10) == PR.run(run["id"])["totals"]["paye"]
    bank = list(csv.DictReader(io.StringIO(PR.bank_file(m))))
    assert sum(D(r["Amount"]) for r in bank) == PR.run(run["id"])["totals"]["net"]
    p9 = PR.p9(a["id"], m.year)
    assert p9["totals"]["paye"] == C.d(next(s["paye"] for s in PR.run(run["id"])["slips"] if s["employee_id"] == a["id"]))


# ================================================================================================ leave
def test_leave_never_counts_public_holidays_and_accrues_monthly_to_the_cent():
    y = 4000 + secrets.randbelow(4000)
    m = date(y, 3, 1)
    p = _position(2)
    e = _hire(p, m, hire_date=date(y, 3, 11), exit_end=False)["employee"]
    db.execute("UPDATE hr_employees SET exit_date=%s WHERE id=%s", (date(y, 12, 31), e["id"]))
    LV.accrue(m, "hr_x")
    LV.accrue(m, "hr_x")                                                     # once per month
    assert LV.balance(e["id"], "ANNUAL", date(y, 3, 31))["earned"] == 1.19   # 1.75 × 21/31
    LV.accrue(date(y, 4, 1), "hr_x")
    assert LV.balance(e["id"], "ANNUAL", date(y, 4, 30))["balance"] == 2.94
    LV.adjust(e["id"], {"type": "ANNUAL", "days": 20, "reason": "transferred from the old system", "opening": True, "on": str(date(y, 4, 30))}, "hr_x")
    a, b = date(y, 12, 21), date(y, 12, 31)
    hol = {date(y, 12, 12), date(y, 12, 25), date(y, 12, 26)}
    for h in list(hol):
        if h.weekday() == 6:
            hol.add(h + timedelta(days=1))
    expect = sum(1 for k in range((b - a).days + 1) if (a + timedelta(days=k)).weekday() < 5 and (a + timedelta(days=k)) not in hol)
    r = LV.request(e["id"], {"type": "ANNUAL", "starts_on": str(a), "ends_on": str(b)}, "staff_x")
    assert r["days"] == expect and expect < 9
    assert LV.count_days(LV.ltype("ANNUAL"), date(y, 5, 1), date(y, 5, 1)) == 0      # Labour Day
    from app.tax import common as TC
    easter = TC._easter(y)
    assert LV.count_days(LV.ltype("ANNUAL"), easter - timedelta(days=2), easter + timedelta(days=1)) == 0   # Good Friday to Easter Monday
    assert LV.count_days(LV.ltype("MATERNITY"), date(y, 12, 21), date(y, 12, 31)) == 11   # calendar days


def test_a_relief_officer_cannot_be_on_leave_the_same_days_and_staffing_is_warned():
    y = 4000 + secrets.randbelow(4000)
    m = date(y, 6, 1)
    dept = f"DL{secrets.token_hex(2).upper()}"
    p = _position(3, dept=dept)
    a, b, c = (_hire(p, m, exit_end=False)["employee"] for _ in range(3))
    for e in (a, b, c):
        db.execute("UPDATE hr_employees SET exit_date=%s WHERE id=%s", (date(y, 12, 31), e["id"]))
        LV.adjust(e["id"], {"type": "ANNUAL", "days": 15, "reason": "opening", "opening": True, "on": str(m)}, "hr_x")
    db.execute("UPDATE hr_employees SET username=%s WHERE id=%s", (f"lv{a['id']}", a["id"]))
    mon = date(y, 6, 3) + timedelta(days=(7 - date(y, 6, 3).weekday()) % 7)      # the first Monday after Madaraka Day
    day = lambda k: str(mon + timedelta(days=k))                               # noqa: E731
    la = LV.request(a["id"], {"type": "ANNUAL", "starts_on": day(0), "ends_on": day(4), "relief": b["staff_no"]}, f"lv{a['id']}")
    with pytest.raises(HTTPException) as e:                                 # b relieves a those days: b cannot go
        LV.request(b["id"], {"type": "ANNUAL", "starts_on": day(2), "ends_on": day(3), "relief": c["staff_no"]}, "staff_x")
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:                                 # a is away: a cannot relieve c
        LV.request(c["id"], {"type": "ANNUAL", "starts_on": day(3), "ends_on": day(7), "relief": a["staff_no"]}, "staff_x")
    assert e.value.status_code == 409 and "on leave" in e.value.detail
    with pytest.raises(HTTPException):
        LV.request(c["id"], {"type": "ANNUAL", "starts_on": day(14), "ends_on": day(15), "relief": c["staff_no"]}, "staff_x")
    lc = LV.request(c["id"], {"type": "ANNUAL", "starts_on": day(3), "ends_on": day(7), "relief": b["staff_no"]}, "staff_x")
    assert lc["warning"] and "33.3%" in lc["warning"]                       # two of three away on the Thursday and Friday
    with pytest.raises(HTTPException):
        LV.approve(la["id"], f"lv{a['id']}")                               # not your own
    LV.approve(la["id"], "hod_x")
    assert LV.balance(a["id"], "ANNUAL", date(y, 6, 30))["balance"] == 10
    LV.cancel(la["id"], "hr_x", "recalled")
    assert LV.balance(a["id"], "ANNUAL", date(y, 6, 30))["balance"] == 15
    # unpaid leave reaches payroll
    u = LV.request(b["id"], {"type": "UNPAID", "starts_on": day(14), "ends_on": day(15)}, "staff_x")
    LV.approve(u["id"], "hod_x")
    i = db.fetch_one("SELECT amount FROM pay_inputs WHERE source=%s", (f"LEAVE:{u['no']}",))
    assert C.d(i["amount"]) == C.d(C.d(D(50000) / 22) * 2)


# ================================================================================================ production
def _works(kind="BOREHOLE", **kw) -> dict:
    return PD.save_works({"code": f"W{secrets.token_hex(3).upper()}", "name": f"Test works {secrets.token_hex(2)}", "kind": kind, "zone": kw.pop("zone", None),
                          "latitude": -0.72 + secrets.randbelow(1000) / 100000, "longitude": 36.43, "design_m3_day": 5000, **kw}, "ops_x")


def test_a_missing_daily_log_alerts_by_ten():
    w = _works()
    today = datetime.now(EAT).date()
    early = PD.check_logs(datetime.combine(today, time(9, 59), EAT))
    assert any(x["code"] == w["code"] for x in early["missing"]) and not early["alerted"]
    late = PD.check_logs(datetime.combine(today, time(10, 1), EAT))
    assert late["alerted"] and db.fetch_one("SELECT message FROM hub_alerts WHERE code='OPS_LOG_MISSING' AND resolved_at IS NULL")
    PD.log_day({"works": w["code"], "meter_start": 1000, "meter_end": 1850, "kwh": 420, "supply_hours": 20,
                "chemicals": [{"code": "HTH", "name": "HTH chlorine", "qty": 3, "unit": "kg", "cost": 1200}]}, "operator_x")
    assert not any(x["code"] == w["code"] for x in PD.missing_logs(today))
    lg = PD.logs(w["code"])[0]
    assert float(lg["volume_m3"]) == 850 and float(lg["chemical_cost"]) == 1200
    with pytest.raises(HTTPException):
        PD.log_day({"works": w["code"], "meter_start": 5000, "meter_end": 4000}, "operator_x")


def test_a_failed_e_coli_test_opens_an_incident_ticket():
    w = _works(kind="TREATMENT")
    ok = PD.record_test({"works": w["code"], "param": "RCL", "value": 0.4}, "lab_x")
    assert ok["passed"] and not ok["ticket_ref"] and not ok["compliance_id"]
    low = PD.record_test({"works": w["code"], "param": "RCL", "value": 0.05}, "lab_x")
    assert not low["passed"] and low["compliance_id"] and not low["ticket_ref"]
    bad = PD.record_test({"works": w["code"], "param": "ECOLI", "value": 3, "point": "reservoir outlet"}, "lab_x")
    t = db.fetch_one("""SELECT t.*, s.code sub FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id WHERE t.ref=%s""", (bad["ticket_ref"],))
    assert t and t["sub"] == "TEC-QUALITY" and t["priority"] == "P1" and "E. coli" in t["short_message"]
    assert db.fetch_one("SELECT severity FROM hub_alerts WHERE code=%s AND resolved_at IS NULL", (f"OPS_QUALITY_{bad['compliance_id']}",))["severity"] == "CRITICAL"
    with pytest.raises(HTTPException):
        PD.record_test({"works": w["code"], "param": "BOD", "value": 10}, "lab_x")    # an effluent parameter at a water works


def _account(zone: str) -> str:
    acc = f"T{secrets.token_hex(4).upper()}"
    db.execute("INSERT INTO cis_accounts (acc_no, name, zone, status) VALUES (%s,%s,%s,'ON')", (acc, f"Test {acc}", zone))
    return acc


def test_the_water_balance_sums_to_100_and_shows_where_nrw_jumped():
    zone = f"Z{secrets.token_hex(3).upper()}"
    w = _works(zone=zone)
    this = (datetime.now(EAT).date().replace(day=1) - timedelta(days=1)).replace(day=1)
    prev = (this - timedelta(days=1)).replace(day=1)
    for m, vol in ((prev, 900), (this, 1000)):
        for k in range(10):
            PD.log_day({"works": w["code"], "log_date": str(m + timedelta(days=k)), "volume_m3": vol}, "operator_x")
    accs = [_account(zone) for _ in range(4)]
    for m, used in ((prev, 1600), (this, 1250)):
        for i, a in enumerate(accs):
            db.execute("INSERT INTO cis_readings (period, acc_no, consumption, billed_m3, status) VALUES (%s,%s,%s,%s,%s)",
                       (m, a, used, used, "ESTIMATE" if i == 3 else "OK"))
    PD.save_dma_input({"zone": zone, "month": str(this), "unbilled_m3": 300}, "ops_x")
    wb = PD.water_balance(zone, this)
    assert wb["system_input_m3"] == 10000
    assert sum(D(str(c["pct"])) for c in wb["components"]) == D(100)
    comp = {c["key"]: c for c in wb["components"]}
    assert comp["billed_metered"]["m3"] == 3750 and comp["billed_unmetered"]["m3"] == 1250 and comp["unbilled_authorised"]["m3"] == 300
    assert comp["apparent_losses"]["m3"] + comp["real_losses"]["m3"] == pytest.approx(10000 - 5300, abs=0.2)
    assert wb["nrw_pct"] == 50.0
    j = next(x for x in PD.nrw_by_zone(this) if x["zone"] == zone)
    assert j["prev_nrw_pct"] == round(100 * (9000 - 6400) / 9000, 1) and j["jump"] > 20


# ================================================================================================ sewer
def test_an_effluent_exceedance_alerts_until_closed_with_a_corrective_action():
    stp = _works(kind="STP")
    r = PD.record_test({"works": stp["code"], "param": "BOD", "value": 85}, "lab_x")
    assert not r["passed"]
    code = f"OPS_QUALITY_{r['compliance_id']}"
    assert db.fetch_one("SELECT severity FROM hub_alerts WHERE code=%s AND resolved_at IS NULL", (code,))["severity"] == "CRITICAL"
    with pytest.raises(HTTPException):
        PD.close_compliance(r["compliance_id"], {"action": "fixed"}, "eng_x")
    assert db.fetch_one("SELECT 1 FROM hub_alerts WHERE code=%s AND resolved_at IS NULL", (code,))
    PD.close_compliance(r["compliance_id"], {"action": "Desludged the facultative pond; re-sampled 3 days later at 24 mg/L"}, "eng_x")
    assert not db.fetch_one("SELECT 1 FROM hub_alerts WHERE code=%s AND resolved_at IS NULL", (code,))
    PD.add_sludge({"works": stp["code"], "volume_m3": 40, "destination": "Drying beds"}, "ops_x")
    with pytest.raises(HTTPException):
        PD.add_sludge({"works": _works()["code"], "volume_m3": 4, "destination": "x"}, "ops_x")


def _png() -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (8, 8), tuple(secrets.randbelow(256) for _ in range(3))).save(b, "PNG")
    return b.getvalue()


def test_an_overflow_ticket_near_a_manhole_is_linked_to_it_and_the_jetting_card_needs_photos():
    from app.crm import tickets as T
    lat, lon = -0.60 - secrets.randbelow(20000) / 100000, 36.30 + secrets.randbelow(20000) / 100000
    mh = N.save_asset({"code": f"MH-{secrets.token_hex(3).upper()}", "kind": "MANHOLE", "name": "Manhole on Moi Avenue", "latitude": lat, "longitude": lon,
                       "zone": "TOWN"}, "ops_x")
    N.save_asset({"code": f"MH-{secrets.token_hex(3).upper()}", "kind": "MANHOLE", "name": "Manhole further down", "latitude": lat + 0.0009, "longitude": lon}, "ops_x")
    near = T.create({"subcategory": "SEW-OVERFLOW", "short_message": "Sewage overflowing on the road", "contact_phone": "0722000111",
                     "latitude": lat + 0.00018, "longitude": lon}, "agent_x", channel="CALL", strict=False, internal=True)   # about 20 m
    far = T.create({"subcategory": "SEW-OVERFLOW", "short_message": "Overflow somewhere else", "contact_phone": "0722000112",
                    "latitude": lat + 0.02, "longitude": lon + 0.02}, "agent_x", channel="CALL", strict=False, internal=True)
    opened = N.sync_tickets()
    w = db.fetch_one("SELECT * FROM ops_work_orders WHERE ticket_ref=%s", (near["ref"],))
    assert w["no"] in opened and w["asset_id"] == mh["id"] and w["kind"] == "OVERFLOW" and w["source"] == "CRM"
    assert db.fetch_one("SELECT asset_id FROM ops_work_orders WHERE ticket_ref=%s", (far["ref"],))["asset_id"] is None
    assert N.sync_tickets() == [] or w["no"] not in N.sync_tickets()       # once
    N.assign(w["no"], {"assigned_to": "jetter_x"}, "ops_x")
    with pytest.raises(HTTPException):
        N.complete(w["no"], {"findings": "Rags and fat cleared by jetting"}, "jetter_x")
    N.add_photo(w["no"], _png(), "before.png", "BEFORE", "jetter_x")
    N.add_photo(w["no"], _png(), "after.png", "AFTER", "jetter_x")
    N.complete(w["no"], {"findings": "Rags and fat cleared by jetting"}, "jetter_x")
    with pytest.raises(HTTPException):
        N.close(w["no"], "jetter_x")
    assert N.close(w["no"], "eng_x")["status"] == "CLOSED"
    line = N.save_asset({"code": f"SL-{secrets.token_hex(3).upper()}", "kind": "SEWER_LINE", "name": "225 mm sewer", "size_mm": 225,
                         "geometry": [[lat - 0.01, lon - 0.01], [lat - 0.01, lon + 0.01]]}, "ops_x")
    assert line["length_m"] > 2000 and N.nearest(lat - 0.0102, lon, ("SEWER_LINE",))["id"] == line["id"]


# ================================================================================================ assets and maintenance
def test_a_spare_issued_to_a_job_reduces_stock_and_adds_its_cost_to_the_asset():
    from app.inventory import ledger as L, reports as RP
    store, item = f"T{secrets.token_hex(3).upper()}", f"TI-{secrets.token_hex(3).upper()}"
    RP.save_store({"code": store, "name": f"Test store {store}", "kind": "SUB"}, "inv_admin")
    RP.save_item({"code": item, "name": "Mechanical seal 40 mm", "unit": "pc", "unit_price": 250}, "inv_admin")
    L.receive_direct({"store": store, "on": str(date.today()), "reason": "pytest", "lines": [{"code": item, "qty": 10, "unit_cost": 250}]}, "inv_keeper")
    pump = N.save_asset({"code": f"PU-{secrets.token_hex(3).upper()}", "kind": "PUMP", "name": "Borehole pump 2", "criticality": 5, "condition": 3,
                         "replacement_cost": 850000}, "ops_x")
    w = N.open_wo({"asset": pump["code"], "kind": "CORRECTIVE", "title": "Pump leaking at the seal", "assigned_to": "tech_x"}, "ops_x")
    N.issue_spares(w["no"], {"store": store, "lines": [{"code": item, "qty": 2}], "issued_to": "tech_x"}, "inv_keeper")
    assert float(db.fetch_one("SELECT qty FROM inv_balances WHERE store=%s AND code=%s", (store, item))["qty"]) == 8
    N.add_labour(w["no"], {"who": "tech_x", "hours": 3}, "tech_x")
    c = N.get(w["no"])["costs"]
    assert c["spares"] == D("500.00") and c["labour"] == C.d(3 * float(OC.setting("labour_rate")))
    N.complete(w["no"], {"findings": "Seal replaced; no leak at pressure", "contractor_cost": 0}, "tech_x")
    with pytest.raises(HTTPException):
        N.close(w["no"], "tech_x")                                          # not by who did it
    N.close(w["no"], "eng_x")
    h = N.history(pump["code"])
    assert h["total_cost"] == D("500.00") + c["labour"] and h["jobs"][0]["cost"] == D("500.00") + c["labour"]
    assert N.scada_alarm({"asset": pump["code"], "alarm": "Low suction pressure"}, "scada")["source"] == "SCADA"
    assert N.scada_alarm({"asset": pump["code"], "alarm": "Low suction pressure again"}, "scada")["description"].count("Low suction") == 2


def test_a_pump_past_its_service_hours_opens_a_pm_job_by_itself():
    w = _works()
    pump = N.save_asset({"code": f"PU-{secrets.token_hex(3).upper()}", "kind": "PUMP", "name": "Duty pump", "works": w["code"]}, "ops_x")
    plan = N.save_plan({"asset": pump["code"], "name": "100-hour service", "every_hours": 100, "tasks": "Grease bearings; check the gland",
                        "last_hours": 0}, "ops_x")
    assert not plan["due"]
    base = datetime.now(EAT).date() - timedelta(days=10)
    for k in range(4):
        out = PD.log_day({"works": w["code"], "log_date": str(base + timedelta(days=k)), "volume_m3": 900, "pumps": [{"asset": pump["code"], "hours": 22}]}, "op_x")
        assert out["pm_opened"] == []
    out = PD.log_day({"works": w["code"], "log_date": str(base + timedelta(days=4)), "volume_m3": 900, "pumps": [{"asset": pump["code"], "hours": 22}]}, "op_x")
    assert len(out["pm_opened"]) == 1
    wo = N.get(out["pm_opened"][0])
    assert wo["kind"] == "PREVENTIVE" and wo["source"] == "PM" and wo["pm_plan_id"] == plan["id"] and "110 run hours" in wo["description"]
    assert N.check_pm(pump["id"]) == []                                      # one open job per plan
    PD.log_day({"works": w["code"], "log_date": str(base + timedelta(days=4)), "volume_m3": 900, "pumps": [{"asset": pump["code"], "hours": 20}]}, "op_x")
    assert float(N.asset(pump["code"])["run_hours"]) == 108                  # a corrected log adjusts, not adds
    N.assign(wo["no"], {"assigned_to": "tech_x"}, "ops_x")
    N.complete(wo["no"], {"findings": "Serviced"}, "tech_x")
    N.close(wo["no"], "eng_x")
    assert not next(p for p in N.plans(pump["id"]))["due"]


# ================================================================================================ on-site sanitation
def test_the_exhauster_quote_matches_the_tariff_and_a_trip_without_discharge_cannot_close():
    from app.fleet import register as FR
    ch, inf = CH.charge("EXH_COMPANY"), CH.charge("EXH_COMPANY_INF")
    assert ch and inf
    q = O.quote(15, 4)
    assert q["loads"] == 2 and q["total"] == C.d(2 * D(str(ch["amount"]))) and q["charge_code"] == "EXH_COMPANY"
    assert O.quote(10, 4, informal=True)["total"] == C.d(D(str(inf["amount"])))
    j = O.request({"name": "Mary Akinyi", "phone": "0722" + str(100000 + secrets.randbelow(899999)), "tank_m3": 15, "distance_km": 4,
                   "latitude": -0.71, "longitude": 36.42, "landmark": "Behind Kabati market"}, "sanit_x")
    assert j["quote"] == q["total"] and j["status"] == "QUOTED" and j["septic_id"]
    with pytest.raises(HTTPException):
        O.schedule(j["no"], {}, "sanit_x")                                  # paid first
    paid = O.pay(j["no"], {"method": "RECEIPT", "ref": "QJK" + secrets.token_hex(3).upper()}, "cashier_x")
    inv = db.fetch_one("SELECT amount FROM cis_invoices WHERE invoice_no=%s", (paid["invoice_no"],))
    assert paid["status"] == "PAID" and D(str(inv["amount"])) == q["total"]
    reg = f"KX{secrets.token_hex(2).upper()} E"
    v = FR.save_vehicle({"reg_no": reg, "kind": "EXHAUSTER", "make": "Isuzu", "model": "FVZ", "tank_litres": 200, "odometer": 1000}, "transport")
    drv = f"exd{secrets.token_hex(3)}"
    FR.save_driver({"username": drv, "full_name": "Exhauster driver", "licence_no": "DL1", "licence_expiry": str(date.today() + timedelta(days=300))}, "transport")
    at = datetime.now(EAT).replace(microsecond=0) + timedelta(days=3 + secrets.randbelow(60), hours=secrets.randbelow(2000))
    O.schedule(j["no"], {"vehicle_id": v["id"], "driver": drv, "scheduled_at": at.isoformat()}, "sanit_x")
    j2 = O.request({"name": "Peter K", "phone": "0733" + str(100000 + secrets.randbelow(899999)), "tank_m3": 8}, "sanit_x")
    O.pay(j2["no"], {"method": "RECEIPT", "ref": "QJX" + secrets.token_hex(3)}, "cashier_x")
    with pytest.raises(HTTPException):                                     # the same truck an hour later
        O.schedule(j2["no"], {"vehicle_id": v["id"], "driver": drv, "scheduled_at": (at + timedelta(hours=1)).isoformat()}, "sanit_x")
    with pytest.raises(HTTPException):
        O.pickup(j["no"], {"latitude": -0.71, "longitude": 36.42, "photo": _png()}, "someone_else")
    O.pickup(j["no"], {"latitude": -0.71, "longitude": 36.42, "photo": _png()}, drv)
    with pytest.raises(HTTPException) as e:
        O.close(j["no"], "sanit_x")
    assert e.value.status_code == 409 and "discharge" in e.value.detail
    stp = _works(kind="STP")
    with pytest.raises(HTTPException):
        O.discharge(j["no"], {"works": _works()["code"], "m3": 15, "latitude": -0.72, "longitude": 36.43, "photo": _png()}, drv)   # not a treatment works
    with pytest.raises(HTTPException):
        O.discharge(j["no"], {"works": stp["code"], "m3": 15, "latitude": -0.80, "longitude": 36.50, "photo": _png()}, drv)       # not at the plant
    O.discharge(j["no"], {"works": stp["code"], "m3": 15, "latitude": float(stp["latitude"]), "longitude": float(stp["longitude"]), "photo": _png()}, drv)
    done = O.close(j["no"], "sanit_x")
    assert done["status"] == "CLOSED" and db.fetch_one("SELECT last_emptied FROM ops_septic WHERE id=%s", (j["septic_id"],))["last_emptied"] == datetime.now(EAT).date()
    assert dms_count("EXHAUSTER_JOB", j["no"]) == 2


def dms_count(kind, ref):
    from app.dms import core as dms
    n = dms.count(kind, ref)
    return n if isinstance(n, int) else n.get("total", n.get("n"))


def test_owners_are_reminded_eleven_months_after_emptying():
    today = datetime.now(EAT).date()
    due = O.save_septic({"owner": "Due owner", "phone": "0711" + str(100000 + secrets.randbelow(899999)), "last_emptied": str(O._add_months(today, -11))}, "sanit_x")
    early = O.save_septic({"owner": "Early owner", "phone": "0711" + str(100000 + secrets.randbelow(899999)), "last_emptied": str(O._add_months(today, -10))}, "sanit_x")
    r = O.reminders(today)
    assert due["id"] in r["ids"] and early["id"] not in r["ids"]
    assert due["id"] not in O.reminders(today)["ids"]                        # once per emptying
    assert db.fetch_one("SELECT 1 FROM cis_sms_outbox WHERE kind='EXHAUSTER_REMINDER' AND to_phone LIKE %s", ("%" + due["phone"][-9:],))
    assert any(s["id"] == due["id"] for s in O.septic(due=True))


# ================================================================================================ access, phone, tax
def test_access_profiles_phone_and_the_tax_returns_take_payroll_figures():
    assert auth.classify("POST", "/api/people/payroll/runs/1/approve") == ("payroll", "approve")
    assert auth.classify("POST", "/api/people/leave/1/approve") == ("hr", "approve")
    assert auth.classify("POST", "/api/people/my/leave") == ("requisitions", "add")
    assert auth.classify("POST", "/api/people/my/leave/1/call-off") == ("requisitions", "add")
    assert auth.classify("POST", "/api/ops/logs") == ("operations", "add")
    assert auth.classify("POST", "/api/ops/my/exhauster/1/pickup") == ("requisitions", "add")
    from app import mobile
    assert {"myhr", "plant", "work"} <= set(mobile.FEATURES)

    def mk(profile):
        name, pw = f"pp{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
        auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
        cl = TestClient(app)
        assert cl.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        return cl, name
    op, _ = mk("Plant operator")
    assert op.get("/api/ops/works").status_code == 200 and op.get("/api/people/payroll/runs").status_code == 403
    hr, _ = mk("HR officer")
    assert hr.get("/api/people").status_code == 200 and hr.post("/api/people/payroll/runs", json={"period": "2026-01-01"}).status_code == 403
    me_cl, me = mk("Driver")
    assert me_cl.get("/api/people/my/me").status_code == 404                # no staff record linked yet
    m = _month()
    p = _position(1)
    e = _hire(p, m)["employee"]
    db.execute("UPDATE hr_employees SET username=%s WHERE id=%s", (me, e["id"]))
    assert me_cl.get("/api/people/my/me").json()["staff_no"] == e["staff_no"]
    assert "bank" not in me_cl.get("/api/people/my/me").json()
    run = PR.prepare(m, "pay_x")
    PR.approve(run["id"], "fin_x")
    assert me_cl.get("/api/people/my/payslips").json() == []                # not released yet
    PR.release(run["id"], "pay_x")
    slips = me_cl.get("/api/people/my/payslips").json()
    assert len(slips) == 1 and me_cl.get(f"/api/people/my/payslips/{slips[0]['id']}/pdf").content[:4] == b"%PDF"
    other = PR.run(run["id"])["slips"][0]["id"]
    assert other == slips[0]["id"]
    pay = mk("Payroll officer")[0]
    assert pay.get(f"/api/people/payroll/files/sha?period={m}").status_code == 200
    from app.tax import returns as TR
    rid = db.fetch_one("""INSERT INTO tax_returns (obligation, period, due_date, status) VALUES ('PAYE', %s, %s, 'OPEN')
                          ON CONFLICT DO NOTHING RETURNING id""", (m, m + timedelta(days=40)))
    rid = rid["id"] if rid else db.fetch_one("SELECT id FROM tax_returns WHERE obligation='PAYE' AND period=%s", (m,))["id"]
    out = TR.prepare(rid, {}, "tax_x")
    assert out["amount"] == PR.run(run["id"])["totals"]["paye"] and out["figures"]["source"] == "payroll"
