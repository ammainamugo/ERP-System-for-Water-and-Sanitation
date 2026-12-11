"""v4.18: the general ledger module — chart and dimension rules, manual journals (maker-checker, accruals, recurring,
reversal, attachments), opening balances, year-end close, period close checklist, reports, statements from the ERP ledger.

Posted ledger lines can never be deleted, so every test works in its own far-future financial year (or month) and with
its own accounts, and only ever adds to the throwaway test database."""
import secrets
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app import db
from app import ledger_close as C
from app import posting_sources as S
from app.approvals import service as AS
from app.gl import coa, erp_ledger, journals as J, reports as R
from app.gl import posting as P
from app.perf import periods

ALICE, BOB, CAROL = "alice", "bob", "carol"


def _fy() -> int:
    """A far-future financial year nothing has posted to yet (postings are permanent, so earlier runs leave years used)."""
    for _ in range(200):
        fy = 2300 + secrets.randbelow(600)
        if not db.fetch_one("SELECT 1 FROM gl_postings WHERE period BETWEEN %s AND %s LIMIT 1", (date(fy, 7, 1), date(fy + 1, 6, 1))) \
                and not db.fetch_one("SELECT 1 FROM gl_manual_journals WHERE period BETWEEN %s AND %s LIMIT 1", (date(fy, 7, 1), date(fy + 1, 6, 1))):
            return fy
    return 2300 + secrets.randbelow(600)


def _acc(cls: str, **kw) -> str:
    no = f"T{cls[0]}{secrets.token_hex(3)}"
    coa.save_account({"account_no": no, "name": f"Test {cls.lower()} {no}", "class": cls, **kw}, ALICE)
    return no


@pytest.fixture
def acc():
    return {"bank": _acc("ASSET"), "exp": _acc("EXPENSE"), "inc": _acc("INCOME"), "liab": _acc("LIABILITY")}


def _jl(dr, cr, amt, **dims):
    return [{"account_no": dr, "debit": amt, **dims}, {"account_no": cr, "credit": amt, **dims}]


def _posted(jid):
    j = J.submit(jid, ALICE) if J.journal(jid)["status"] in ("DRAFT", "REJECTED") else J.journal(jid)
    return J.approve(j["id"], BOB)


def _net(account, f, t):
    return R.account_ledger(account, f, t)["closing"]


# ------------------------------------------------------------------------------------------------ chart and dimensions
def test_account_added_and_class_locked_once_posted(acc):
    a = coa.account(acc["exp"])
    assert a["origin"] == "ERP" and a["direct_posting"] and not a["provisional"]
    with pytest.raises(HTTPException):
        coa.save_account({"account_no": "P-123", "name": "x", "class": "ASSET"}, ALICE)        # P- numbers are the system's
    m = periods.months(_fy())[0]
    _posted(J.save({"period": m.isoformat(), "description": "test", "lines": _jl(acc["exp"], acc["bank"], 10)}, ALICE)["id"])
    with pytest.raises(HTTPException) as e:
        coa.save_account({"account_no": acc["exp"], "class": "INCOME"}, ALICE)
    assert e.value.status_code == 409
    coa.save_account({"account_no": acc["exp"], "name": "Renamed test expense"}, ALICE)       # a name may change
    assert coa.account(acc["exp"])["name"] == "Renamed test expense"


def test_required_and_blocked_dimensions_apply_to_every_posting(acc):
    coa.set_account_dims(acc["exp"], {"project": "REQUIRED", "zone": "BLOCKED"}, ALICE)
    m = periods.months(_fy())[0]
    with pytest.raises(HTTPException) as e:
        P.post_event("pytest", "d-" + secrets.token_hex(4), 1, "TEST", m, _jl(acc["exp"], acc["bank"], 5), "pytest")
    assert "needs a project" in e.value.detail
    with pytest.raises(HTTPException) as e:
        P.post_event("pytest", "d-" + secrets.token_hex(4), 1, "TEST", m,
                     [{"account_no": acc["exp"], "debit": 5, "project": "P1", "zone": "CBD"}, {"account_no": acc["bank"], "credit": 5}], "pytest")
    assert "takes no zone" in e.value.detail
    ok = P.post_event("pytest", "d-" + secrets.token_hex(4), 1, "TEST", m,
                      [{"account_no": acc["exp"], "debit": 5, "project": "P1"}, {"account_no": acc["bank"], "credit": 5}], "pytest")
    assert ok["lines"] == 2


def test_closed_list_and_switched_off_dimension(acc):
    before = next(d for d in coa.dimensions() if d["code"] == "dim7")
    m = periods.months(_fy())[0]
    try:
        coa.save_value("dim7", {"code": "DONOR-A", "name": "Donor A"}, ALICE)
        coa.save_dimension("dim7", {"label": "Donor", "active": True, "closed_list": True}, ALICE)
        with pytest.raises(HTTPException) as e:
            P.post_event("pytest", "c-" + secrets.token_hex(4), 1, "TEST", m,
                         [{"account_no": acc["exp"], "debit": 3, "dim7": "DONOR-Z"}, {"account_no": acc["bank"], "credit": 3}], "pytest")
        assert "not on the list" in e.value.detail
        P.post_event("pytest", "c-" + secrets.token_hex(4), 1, "TEST", m,
                     [{"account_no": acc["exp"], "debit": 3, "dim7": "DONOR-A"}, {"account_no": acc["bank"], "credit": 3}], "pytest")
        coa.save_dimension("dim7", {"active": False, "closed_list": False}, ALICE)
        with pytest.raises(HTTPException) as e:
            P.post_event("pytest", "c-" + secrets.token_hex(4), 1, "TEST", m,
                         [{"account_no": acc["exp"], "debit": 3, "dim7": "DONOR-A"}, {"account_no": acc["bank"], "credit": 3}], "pytest")
        assert "switched off" in e.value.detail
    finally:
        coa.save_dimension("dim7", {"label": before["label"], "active": before["active"], "closed_list": False}, ALICE)


def test_blocked_account_refused(acc):
    coa.save_account({"account_no": acc["liab"], "blocked": True}, ALICE)
    with pytest.raises(HTTPException) as e:
        J.save({"period": periods.months(_fy())[0].isoformat(), "description": "x", "lines": _jl(acc["bank"], acc["liab"], 1)}, ALICE)
    assert "blocked" in e.value.detail


def test_existing_months_keep_their_fingerprint():
    """dim6 / dim7 are new columns: months posted before v4.18 must not show as changed."""
    st = S.status("billing", date(2025, 7, 1))
    posted = [s for s in st if s["version"]]
    assert posted, "the test database has billing months posted by the v4.14 tests"
    assert not [s for s in posted if s["state"] == "CHANGED"]


def test_replace_provisional_moves_the_rules():
    tmp, real = "P-T" + secrets.token_hex(2).upper(), _acc("ASSET")
    db.execute("""INSERT INTO gl_accounts (account_no, name, kind, class, class_set, sort, provisional, origin)
                  VALUES (%s, 'temp provisional', 'POSTING', 'ASSET', TRUE, 9500, TRUE, 'ERP')""", (tmp,))
    rid = P.save_rule({"event_type": "PYTEST_EV", "debit_account": tmp, "credit_account": "P-9999"}, ALICE)["id"]
    out = coa.replace_provisional(tmp, real, ALICE)
    assert out["rules_changed"] == 1
    assert db.fetch_one("SELECT debit_account FROM posting_rules WHERE id=%s", (rid,))["debit_account"] == real
    assert coa.account(tmp)["replaced_by"] == real


# ------------------------------------------------------------------------------------------------ manual journals
def test_control_accounts_refused_in_manual_journals(acc):
    m = periods.months(_fy())[0].isoformat()
    with pytest.raises(HTTPException) as e:
        J.save({"period": m, "description": "x", "lines": _jl("P-1200", acc["inc"], 50)}, ALICE)
    assert "control account" in e.value.detail
    j = J.save({"kind": "OPENING", "period": m, "description": "opening", "lines": _jl("P-1200", acc["liab"], 50)}, ALICE)
    assert j["status"] == "DRAFT"           # opening balances reach control accounts


def test_preparer_and_submitter_cannot_approve(acc):
    m = periods.months(_fy())[0].isoformat()
    j = J.save({"period": m, "description": "maker checker", "lines": _jl(acc["exp"], acc["bank"], 75)}, ALICE)
    assert j["no"].startswith("JV-")
    J.submit(j["id"], CAROL)
    for who in (ALICE, CAROL):
        with pytest.raises(HTTPException) as e:
            J.approve(j["id"], who)
        assert e.value.status_code == 403
    out = J.approve(j["id"], BOB)
    assert out["status"] == "POSTED" and out["approved_by"] == BOB
    p = db.fetch_one("SELECT * FROM gl_postings WHERE id=%s", (out["posting_id"],))
    assert p["source"] == "journal" and p["source_id"] == j["no"] and p["event_type"] == "JOURNAL" and p["total"] == Decimal("75.00")
    with pytest.raises(HTTPException):
        J.save({"period": m, "description": "edit after posting", "lines": _jl(acc["exp"], acc["bank"], 1)}, ALICE, j["id"])


def test_unbalanced_and_one_sided_journals_refused(acc):
    m = periods.months(_fy())[0].isoformat()
    with pytest.raises(HTTPException) as e:
        J.save({"period": m, "description": "x", "lines": [{"account_no": acc["exp"], "debit": 10}, {"account_no": acc["bank"], "credit": 9}]}, ALICE)
    assert "difference" in e.value.detail
    with pytest.raises(HTTPException):
        J.save({"period": m, "description": "x", "lines": [{"account_no": acc["exp"], "debit": 10, "credit": 10}, {"account_no": acc["bank"], "credit": 0}]}, ALICE)
    with pytest.raises(HTTPException):
        J.save({"period": m, "description": " ", "lines": _jl(acc["exp"], acc["bank"], 1)}, ALICE)


def test_reject_then_resubmit(acc):
    m = periods.months(_fy())[0].isoformat()
    j = J.submit(J.save({"period": m, "description": "send back", "lines": _jl(acc["exp"], acc["bank"], 12)}, ALICE)["id"], ALICE)
    with pytest.raises(HTTPException):
        J.reject(j["id"], BOB, "")
    j = J.reject(j["id"], BOB, "attach the invoice")
    assert j["status"] == "REJECTED" and j["reject_reason"] == "attach the invoice"
    j = J.save({"period": m, "description": "send back (fixed)", "lines": _jl(acc["exp"], acc["bank"], 12)}, ALICE, j["id"])
    assert j["status"] == "DRAFT" and not j["reject_reason"]
    assert _posted(j["id"])["status"] == "POSTED"


def test_two_approvers_when_set(acc):
    before = AS.levels("gl_journal")
    try:
        AS.set_levels({"gl_journal": 2}, "pytest")
        j = J.submit(J.save({"period": periods.months(_fy())[0].isoformat(), "description": "two levels",
                             "lines": _jl(acc["exp"], acc["bank"], 20)}, ALICE)["id"], ALICE)
        first = J.approve(j["id"], BOB)
        assert first["status"] == "SUBMITTED" and "Level 1 of 2" in first["message"]
        with pytest.raises(HTTPException):
            J.approve(j["id"], BOB)                       # the same person cannot give the second level
        assert J.approve(j["id"], CAROL)["status"] == "POSTED"
    finally:
        AS.set_levels({"gl_journal": before}, "pytest")


def test_accrual_reverses_next_month(acc):
    ms = periods.months(_fy())
    j = _posted(J.save({"kind": "ACCRUAL", "period": ms[2].isoformat(), "description": "accrued electricity",
                        "lines": _jl(acc["exp"], acc["liab"], 300)}, ALICE)["id"])
    assert j["auto_reverse"] and j["reversal_posting_id"]
    r = db.fetch_one("SELECT period, posting_date, event_type FROM gl_postings WHERE id=%s", (j["reversal_posting_id"],))
    assert r["period"] == ms[3] and r["posting_date"] == ms[3] and r["event_type"] == "ACCRUAL_REVERSAL"
    assert _net(acc["exp"], ms[2], ms[2]) == 300 and _net(acc["exp"], ms[2], ms[3]) == 0


def test_accrual_cannot_reverse_into_a_closed_month(acc):
    ms = periods.months(_fy())
    P.set_period(ms[5], "CLOSED", "pytest")
    try:
        j = J.submit(J.save({"kind": "ACCRUAL", "period": ms[4].isoformat(), "description": "accrual",
                             "lines": _jl(acc["exp"], acc["liab"], 5)}, ALICE)["id"], ALICE)
        with pytest.raises(HTTPException) as e:
            J.approve(j["id"], BOB)
        assert e.value.status_code == 409 and "closed" in e.value.detail
        assert J.journal(j["id"])["status"] == "SUBMITTED"
    finally:
        P.set_period(ms[5], "OPEN", "pytest")


def test_reversing_a_posted_journal_nets_to_nothing(acc):
    ms = periods.months(_fy())
    j = _posted(J.save({"kind": "ACCRUAL", "period": ms[0].isoformat(), "description": "to undo",
                        "lines": _jl(acc["exp"], acc["liab"], 40)}, ALICE)["id"])
    with pytest.raises(HTTPException):
        J.reverse(j["id"], BOB, " ")
    J.reverse(j["id"], BOB, "posted to the wrong account")
    assert _net(acc["exp"], ms[0], ms[1]) == 0 and _net(acc["liab"], ms[0], ms[1]) == 0
    with pytest.raises(HTTPException):
        J.reverse(j["id"], BOB, "again")


def test_recurring_makes_each_month_once(acc):
    ms = periods.months(_fy())
    t = J.save_template({"name": f"rent {secrets.token_hex(2)}", "description": "Office rent", "start_period": ms[0].isoformat(),
                         "end_period": ms[2].isoformat(), "lines": _jl(acc["exp"], acc["liab"], 1000)}, ALICE)
    made = J.generate(ALICE, ms[5], t["id"])["made"]
    assert [m["period"] for m in made] == ms[:3]
    assert J.generate(ALICE, ms[5], t["id"])["made"] == []
    js = J.journals(kind="RECURRING", q=t["name"])
    assert len(js) == 3 and all(x["status"] == "DRAFT" for x in js)
    _posted(js[-1]["id"])
    assert db.fetch_one("SELECT last_period FROM gl_recurring WHERE id=%s", (t["id"],))["last_period"] == ms[0]


def test_attachments_kept_once_submitted(acc, tmp_path):
    m = periods.months(_fy())[0].isoformat()
    j = J.save({"period": m, "description": "with support", "lines": _jl(acc["exp"], acc["bank"], 9)}, ALICE)
    with pytest.raises(HTTPException):
        J.attach("journal", j["id"], "virus.exe", b"MZ", ALICE)
    a = J.attach("journal", j["id"], "invoice.pdf", b"%PDF-1.4 test", ALICE)
    name, mime, data = J.attachment_file(a["id"])
    assert name == "invoice.pdf" and data == b"%PDF-1.4 test" and mime == "application/pdf"
    b = J.attach("journal", j["id"], "schedule.csv", b"a,b\n1,2\n", ALICE)
    J.delete_attachment(b["id"], ALICE)                              # a draft's file may go
    J.submit(j["id"], ALICE)
    with pytest.raises(HTTPException):
        J.delete_attachment(a["id"], ALICE)                          # support of a submitted journal stays
    assert len(J.journal(j["id"])["files"]) == 1


# ------------------------------------------------------------------------------------------------ opening balances and year-end
def test_opening_balances_from_business_central(acc):
    fy = _fy()
    rows = [(acc["bank"], 1000), (acc["liab"], -600), (acc["inc"], -100)]       # 300 does not balance
    for no, amt in rows:
        db.execute("INSERT INTO gl_opening (fy, account_no, amount, source) VALUES (%s,%s,%s,'UPLOAD')", (fy, no, amt))
    j = J.prepare_opening(fy, ALICE)
    assert j["kind"] == "OPENING" and j["period"] == periods.months(fy)[0] and j["difference"] == Decimal("300.00")
    lines = {l["account_no"]: (l["debit"], l["credit"]) for l in j["lines"]}
    assert lines[coa.setting("retained_earnings")] == (0, Decimal("100.00"))
    assert lines[coa.setting("opening_difference")] == (0, Decimal("300.00"))
    with pytest.raises(HTTPException):
        J.prepare_opening(fy, ALICE)                                     # one opening journal per year
    _posted(j["id"])
    op, mv = erp_ledger.opening(fy), erp_ledger.month_amounts(fy, 11)
    assert op[acc["bank"]] == 1000 and acc["bank"] not in mv            # opening, not movement
    assert erp_ledger.closing(fy, 0)[acc["bank"]] == 1000


def test_year_end_closes_income_and_expense_to_retained_earnings(acc):
    fy = _fy()
    ms = periods.months(fy)
    _posted(J.save({"period": ms[1].isoformat(), "description": "costs", "lines": _jl(acc["exp"], acc["bank"], 500, project="X")}, ALICE)["id"])
    _posted(J.save({"period": ms[2].isoformat(), "description": "sales", "lines": _jl(acc["bank"], acc["inc"], 800)}, ALICE)["id"])
    re_acct = coa.setting("retained_earnings")
    re_before = _net(re_acct, ms[0], ms[-1])
    j = J.prepare_year_end(fy, ALICE)
    assert j["kind"] == "YEAR_END" and j["period"] == ms[-1] and j["result"] == Decimal("300.00")
    exp_line = next(l for l in j["lines"] if l["account_no"] == acc["exp"])
    assert exp_line["project"] == "X" and exp_line["credit"] == Decimal("500.00")        # closed by dimension
    with pytest.raises(HTTPException):
        J.prepare_year_end(fy, ALICE)                                    # the draft must be finished first
    _posted(j["id"])
    assert J.pl_balances(fy) == []
    assert _net(re_acct, ms[0], ms[-1]) - re_before == Decimal("-300.00")                # a surplus is a credit
    with pytest.raises(HTTPException):
        J.prepare_year_end(fy, ALICE)                                    # nothing left to close


# ------------------------------------------------------------------------------------------------ reports
def test_trial_balance_and_account_ledger(acc):
    fy = _fy()
    ms = periods.months(fy)
    _posted(J.save({"period": ms[0].isoformat(), "description": "a", "lines": _jl(acc["exp"], acc["bank"], 100)}, ALICE)["id"])
    _posted(J.save({"period": ms[1].isoformat(), "description": "b", "lines": _jl(acc["bank"], acc["inc"], 40)}, ALICE)["id"])
    tb = R.trial_balance(ms[1], ms[1])
    row = next(r for r in tb["rows"] if r["account_no"] == acc["bank"])
    assert row["opening"] == -100 and row["debit"] == 40 and row["closing"] == -60
    assert tb["balanced"]
    led = R.account_ledger(acc["bank"], ms[0], ms[1])
    assert led["opening"] == 0 and led["closing"] == -60 and led["rows"][-1]["balance"] == -60
    assert led["rows"][0]["link"]["label"].startswith("Journal JV-")
    by = R.trial_balance(ms[0], ms[1], by="project")
    assert by["by"] == "project"


def test_source_detail_adds_up_to_the_posting():
    """Drill-down: the bills behind a billing posting line add up to it."""
    st = [s for s in S.status("billing", date(2025, 7, 1)) if s["state"] == "UP_TO_DATE"]
    assert st
    period = st[-1]["period"]
    pid = P.latest("billing", P.month_key(period))["id"]
    line = db.fetch_one("""SELECT bill_type, sum(credit - debit) amt FROM gl_posting_lines WHERE posting_id=%s AND bill_type='Water Bill'
                           GROUP BY 1""", (pid,))
    d = S.detail("billing", period, "Water Bill")
    assert round(float(d["total"]), 2) == round(float(line["amt"]), 2)
    assert d["rows"] and d["rows"][0]["acc_no"]


def test_statements_from_the_erp_ledger():
    from app.gl import frameworks as F, ifrs
    F.seed_builtin()
    s = ifrs.statements(2025, None, None, None, "erp")
    assert s["upto"] is not None and "socf" in s
    with pytest.raises(HTTPException):
        ifrs.statements(2025, None, None, None, "nonsense")


def test_compare_with_business_central_and_catalogue():
    c = R.compare_all(2025)
    assert c["summary"]["accounts"] == len(c["rows"]) and c["compared_months"] is not None
    cat = {e["event"]: e for e in R.catalogue()}
    assert cat["BILLING"]["status"] == "live" and cat["BILLING"]["rules"] > 0 and cat["PAYROLL"]["status"] == "planned"
    assert R.check_balanced()["balanced"]


# ------------------------------------------------------------------------------------------------ closing a month
def test_close_checklist_blocks_until_cleared(acc):
    ms = periods.months(_fy())
    m = ms[6]
    j = J.submit(J.save({"period": m.isoformat(), "description": "waiting", "lines": _jl(acc["exp"], acc["bank"], 7)}, ALICE)["id"], ALICE)
    c = C.checklist(m)
    assert c["bad"] >= 1 and any(i["key"] == "journals:SUBMITTED" and i["level"] == "bad" for i in c["items"])
    with pytest.raises(HTTPException) as e:
        C.close(m, BOB)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException):
        C.close(m, BOB, force=True)                                      # forcing needs a reason
    J.approve(j["id"], BOB)
    assert C.checklist(m)["bad"] == 0
    out = C.close(m, BOB, "month end")
    assert out["status"] == "CLOSED"
    with pytest.raises(HTTPException):
        J.save({"period": m.isoformat(), "description": "late", "lines": _jl(acc["exp"], acc["bank"], 1)}, ALICE)
    with pytest.raises(HTTPException):
        C.reopen(m, BOB, "")
    assert C.reopen(m, BOB, "late invoice")["status"] == "OPEN"
    log = coa.change_log(f"period:{P.month_key(m)}")
    assert [x["action"] for x in log][:2] == ["PERIOD_REOPEN", "PERIOD_CLOSE"]


def test_year_view_and_health():
    fy = periods.fy_of(date.today())
    y = C.year(fy)
    assert len(y["months"]) == 12 and "settings" in y
    h = C.health()
    assert h["items"] and h["items"][0]["level"] in ("bad", "warn", "info", "ok")


def test_old_period_route_points_to_the_checklist():
    from fastapi.testclient import TestClient
    from app import main
    r = TestClient(main.app).put("/api/gl/posting/periods/2099-01", json={"status": "CLOSED"}, headers={"x-user": "pytest"})
    assert r.status_code in (401, 403, 409)
