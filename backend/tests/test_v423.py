"""v4.23: budget control.

Roadmap acceptance tests: two requisitions racing for the last KES 50,000 cannot both pass; a cancelled order releases its
commitment; revised budgets keep the original for comparison. Also: 80 % warns and 100 % stops, an override approved by another
person lifts the stop once; the posting guard (journals, petty cash) warns or refuses and never counts a commitment twice; the
statement of comparison of budget and actual amounts (and its Excel); access for heads of department and staff."""
import io
import secrets
import threading
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.budgetctl import core as C, requisitions as RQ, statement as ST  # noqa: E402
from app.gl import coa, mapping  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.main import app  # noqa: E402
from app.perf import budget as PB  # noqa: E402

auth.seed()


@pytest.fixture(autouse=True)
def reset_settings():
    yield
    db.execute("DELETE FROM bc_settings")


def _fy() -> int:
    """A far-future financial year with no budget and no postings. The shared test database keeps every earlier run, so the search
    covers 2400–3999 in a random order rather than a few random tries (v4.30: 2400–2899 had filled up)."""
    years = list(range(2400, 4000))
    secrets.SystemRandom().shuffle(years)
    for fy in years:
        if not db.fetch_one("SELECT 1 FROM budget_versions WHERE fy=%s", (fy,)) and not db.fetch_one(
                "SELECT 1 FROM gl_postings WHERE period BETWEEN %s AND %s LIMIT 1", (date(fy, 7, 1), date(fy + 1, 6, 1))):
            return fy
    raise RuntimeError("no free year")


def _budget(lines: dict[str, float], kind="EXPENSE") -> tuple[int, dict]:
    """An approved budget for a fresh year: {name: annual amount} → codes, spread evenly."""
    fy = _fy()
    vid = db.fetch_one("INSERT INTO budget_versions (fy, name, created_by) VALUES (%s,'Original','maker') RETURNING id", (fy,))["id"]
    codes = {}
    for i, (name, amt) in enumerate(lines.items()):
        code = f"T-{secrets.token_hex(3).upper()}"
        db.execute("""INSERT INTO budget_lines (version_id, code, name, section, grp, line_type, dept, sort, months)
                      VALUES (%s,%s,%s,'EXPENSES','Test group',%s,'FIN',%s,%s)""", (vid, code, name, kind, i, [amt / 12] * 12))
        codes[name] = code
    PB.approve(vid, "boss", "test")
    return fy, codes


def _exp_account(code: str) -> str:
    no = f"TX{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": no, "name": f"pytest expense {no}", "class": "EXPENSE", "kind": "POSTING"}, "pytest")
    mapping.set_budget_line(no, code, "pytest")
    return no


def _req(fy, code, amount, by="req1", title="Laboratory reagents for the quarter") -> dict:
    return RQ.save({"fy": fy, "title": title, "lines": [{"description": "Reagents", "qty": 1, "unit_cost": amount, "code": code}]}, by)


def _user(profile: str) -> tuple[str, str]:
    name, pw = f"bc{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
    return name, pw


def _client(name, pw) -> TestClient:
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
    return c


# ------------------------------------------------------------------------------------------------ acceptance: the race
def test_two_requisitions_racing_for_the_last_50000_cannot_both_pass():
    fy, codes = _budget({"Chemicals": 120000})
    code = codes["Chemicals"]
    first = RQ.submit(_req(fy, code, 70000)["id"], "req1")
    RQ.approve(first["id"], "hod1")                                           # 50,000 left
    a, b = (RQ.submit(_req(fy, code, 30000, f"req{k}")["id"], f"req{k}") for k in (2, 3))
    out: dict = {}

    def go(r, who):
        try:
            out[r["id"]] = RQ.approve(r["id"], who)["status"]
        except HTTPException as e:
            out[r["id"]] = e.status_code
    ts = [threading.Thread(target=go, args=(a, "hod2")), threading.Thread(target=go, args=(b, "hod3"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(map(str, out.values())) == ["409", "APPROVED"]
    v = C.votes(fy, codes=[code])[0]
    assert v["committed"] == Decimal("100000.00") and v["available"] == Decimal("20000.00")
    loser = a if out[a["id"]] == 409 else b
    assert RQ.get(loser["id"])["status"] == "SUBMITTED" and not RQ.get(loser["id"])["commitments"]


# ------------------------------------------------------------------------------------------------ acceptance: releasing
def test_a_cancelled_order_releases_its_commitment():
    fy, codes = _budget({"Pipes": 100000})
    code = codes["Pipes"]
    po = f"PO-{secrets.token_hex(3)}"
    r = RQ.approve(RQ.submit(_req(fy, code, 40000)["id"], "req1")["id"], "hod1")
    assert C.votes(fy, codes=[code])[0]["committed"] == 40000
    C.transfer(RQ.SOURCE, r["req_no"], "PO", po, fy, {code: 45000}, "buyer")     # the order costs 5,000 more
    assert db.fetch_one("SELECT status FROM bc_commitments WHERE source='REQ' AND source_ref=%s", (r["req_no"],))["status"] == "CLOSED"
    assert C.votes(fy, codes=[code])[0]["committed"] == 45000
    assert C.release("PO", po, "buyer", "supplier could not deliver") == 1
    v = C.votes(fy, codes=[code])[0]
    assert v["committed"] == 0 and v["available"] == 100000
    # a requisition cancelled after approval gives its budget back too
    r2 = RQ.approve(RQ.submit(_req(fy, code, 25000)["id"], "req1")["id"], "hod1")
    with pytest.raises(HTTPException):
        RQ.cancel(r2["id"], "someone", "no longer needed")                    # not the requester, not an approver
    out = RQ.cancel(r2["id"], "req1", "no longer needed")
    assert out["released"] == 1 and C.votes(fy, codes=[code])[0]["committed"] == 0
    assert [e["action"] for e in C.events(fy, code)][:2] == ["RELEASE", "RESERVE"]


# ------------------------------------------------------------------------------------------------ acceptance: revisions
def test_revised_budgets_keep_the_original_for_comparison():
    fy, codes = _budget({"Fuel": 120000, "Repairs": 60000})
    v = PB.current(fy)
    rev = PB.create_revision(v["id"], "Mid-year review", date(fy + 1, 1, 1), "fuel prices", "maker")
    fuel = next(l for l in PB.lines(rev["id"]) if l["code"] == codes["Fuel"])
    PB.update_line(fuel["id"], {str(i): 15000 for i in range(6, 12)}, "fuel prices", "maker")      # Jan–Jun: 10,000 → 15,000
    PB.approve(rev["id"], "boss", "board minute 12")
    assert C.original_lines(fy)[codes["Fuel"]]["months"][11] == 10000
    assert C.budget_lines(fy)[codes["Fuel"]]["total"] == 150000
    st = ST.build(fy)
    row = next(r for s in st["sections"] for g in s["groups"] for r in g["rows"] if r["code"] == codes["Fuel"])
    assert (row["original"], row["adjustments"], row["final"]) == (120000, 30000, 150000) and st["revised"]
    data = ST.xlsx(fy)
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(data)).active
    assert ws["B4"].value.startswith("Original budget") and any(c.value == 30000 for r in ws.iter_rows() for c in r)


# ------------------------------------------------------------------------------------------------ warnings, stops and overrides
def test_eighty_percent_warns_a_hundred_stops_and_an_override_lifts_it_once():
    fy, codes = _budget({"Travel": 100000})
    code = codes["Travel"]
    r = RQ.approve(RQ.submit(_req(fy, code, 85000)["id"], "req1")["id"], "hod1")
    assert "85.0% used" in r["warning"]
    big = _req(fy, code, 30000)
    assert big["budget"][0]["status"] == "OVER" and big["budget"][0]["over_by"] == Decimal("15000.00")
    with pytest.raises(HTTPException) as e:
        RQ.submit(big["id"], "req1")
    assert e.value.status_code == 409 and "override" in e.value.detail
    o = C.override_request({"code": code, "source": "REQ", "source_ref": big["req_no"], "fy": fy, "amount": 15000,
                            "reason": "Emergency trip to repair the burst trunk main at Gatanga", "funding": "reallocate from Repairs in the revision"}, "req1")
    with pytest.raises(HTTPException) as e:
        C.override_approve(o["id"], "REQ1")                                    # never the person who asked
    assert e.value.status_code == 403
    C.override_approve(o["id"], "finmgr")
    RQ.submit(big["id"], "req1")
    done = RQ.approve(big["id"], "hod1")
    assert done["status"] == "APPROVED" and C.override_get(o["id"])["status"] == "USED"
    assert C.votes(fy, codes=[code])[0]["status"] == "OVER"
    again = _req(fy, code, 100)
    with pytest.raises(HTTPException):
        RQ.submit(again["id"], "req1")                                         # the override was for that requisition only


# ------------------------------------------------------------------------------------------------ the posting guard
def test_journals_warn_or_stop_and_commitments_are_not_counted_twice():
    fy, codes = _budget({"Stationery": 12000})
    code = codes["Stationery"]
    acc = _exp_account(code)
    on = date(fy, 9, 15)

    def post(ref, amt, src="journal"):
        return P.post_event(src, ref, 1, "MANUAL_JOURNAL", on, [{"account_no": acc, "debit": amt, "credit": 0},
                                                                {"account_no": "P-9999", "debit": 0, "credit": amt}], "poster", posting_date=on)
    r = post(f"J-{secrets.token_hex(3)}", 10000)                               # WARN mode (the default): posts, with a note
    assert any("83.3%" in n for n in r["notes"])
    C.save_settings({"posting_mode": "ENFORCE"}, "finmgr")
    with pytest.raises(HTTPException) as e:
        post(f"J-{secrets.token_hex(3)}", 5000)
    assert e.value.status_code == 409 and code in e.value.detail
    assert C.check_lines([{"account_no": acc, "debit": 5000}], on)[0]["status"] == "OVER"
    # a commitment that names the posting that will spend it is not counted again when that posting comes
    inv, po = f"INV-{secrets.token_hex(3)}", f"PO-{secrets.token_hex(3)}"
    C.reserve("PO", po, fy, {code: 2000}, "buyer", consume=("payables", inv), enforce=True)
    assert C.votes(fy, codes=[code])[0]["available"] == 0
    r = post(inv, 2000, "payables")
    assert r["id"] and C.votes(fy, codes=[code])[0]["actual"] == 12000
    C.consume("PO", po, code, 2000, "clerk")
    assert C.votes(fy, codes=[code])[0]["committed"] == 0
    # sources that do not spend (billing) are never stopped
    assert P.post_event("billing", f"B-{secrets.token_hex(3)}", 1, "BILL", on, [{"account_no": acc, "debit": 50000, "credit": 0},
                                                                              {"account_no": "P-9999", "debit": 0, "credit": 50000}], "system", posting_date=on)["id"]


def test_petty_cash_vouchers_go_through_the_guard():
    from app.cash import accounts as CA, petty as PC
    from app.dms import core as dms
    fy, codes = _budget({"Refreshments": 1000})
    acc = _exp_account(codes["Refreshments"])
    gl_no = f"TP{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": gl_no, "name": "pytest petty", "class": "ASSET", "kind": "POSTING"}, "pytest")
    box = CA.save({"code": f"T-{secrets.token_hex(3).upper()}", "name": "box", "kind": "PETTY_CASH", "custodian": "kim", "float_limit": 5000,
                   "gl_account_no": gl_no, "opening_balance": 5000, "opening_date": date.today()}, "pytest")
    try:
        v = PC.submit({"account_id": box["id"], "payee": "Cafe", "lines": [{"account_no": acc, "amount": 900}]}, "kim")
        dms.add(b"%PDF-1.4 r " + secrets.token_bytes(6), "r.pdf", "EXPENSE_RECEIPT", "kim", links=[("CASH_PETTY", v["voucher_no"])])
        notes = C.check_lines([{"account_no": acc, "debit": 900}], date(fy, 8, 1))
        assert notes[0]["status"] == "WARN"
        assert PC.approve(v["id"], "lee")["status"] == "PAID"                   # posting control WARN (the default): noted, not stopped
        assert db.fetch_one("SELECT 1 FROM bc_events WHERE source='cash' AND code=%s", (codes["Refreshments"],))
    finally:
        db.execute("UPDATE cash_accounts SET active=FALSE WHERE id=%s", (box["id"],))


# ------------------------------------------------------------------------------------------------ access
def test_heads_of_department_and_staff():
    fy, codes = _budget({"Uniforms": 50000})
    code = codes["Uniforms"]
    clerk, pw = _user("Customer service")
    c = _client(clerk, pw)
    votes = c.get(f"/api/budget/requisitions/votes?fy={fy}").json()
    assert any(v["code"] == code and v["available"] == 50000 for v in votes)
    chk = c.post("/api/budget/requisitions/check", json={"fy": fy, "lines": [{"code": code, "qty": 10, "unit_cost": 4500}]}).json()
    assert chk[0]["status"] == "WARN" and chk[0]["available_after"] == 5000
    r = c.post("/api/budget/requisitions", json={"fy": fy, "title": "Uniforms for meter readers", "lines": [{"description": "Overalls", "qty": 10,
                                                                                                         "unit_cost": 4500, "code": code}]}).json()
    assert c.post(f"/api/budget/requisitions/{r['id']}/submit").json()["status"] == "SUBMITTED"
    assert c.post(f"/api/budget/requisitions/{r['id']}/approve", json={}).status_code == 403
    assert c.get(f"/api/budget/control?fy={fy}").status_code == 403                # the whole budget is not for everyone
    hod, pw2 = _user("Head of department")
    h = _client(hod, pw2)
    inbox = h.get("/api/approvals/inbox").json()
    assert any(x["key"] == "requisition" and x["ref"] == r["req_no"] for x in inbox["items"])
    assert h.post(f"/api/budget/requisitions/{r['id']}/approve", json={}).json()["status"] == "APPROVED"
    v = h.get(f"/api/budget/control?fy={fy}").json()
    assert next(x for x in v["votes"] if x["code"] == code)["committed"] == 45000
    assert h.get(f"/api/budget/control/statement.xlsx?fy={fy}").status_code == 200
    assert h.put("/api/budget/control/settings", json={"posting_mode": "ENFORCE"}).status_code == 403
