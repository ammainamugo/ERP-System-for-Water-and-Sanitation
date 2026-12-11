"""v4.25: receivables (non-water).

Roadmap acceptance tests: a staff advance is recovered across the agreed months and stops at zero; county invoices age correctly
across financial years. Also: invoices and credit notes under two people and signed by eTIMS; receipts used oldest first, never
twice, reversed by another person; interest only where the contract allows it, once a month; an imprest not surrendered becomes a
staff debt; the finance manager's one-click view of what the county owes; access."""
import secrets
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.cash import accounts as CA  # noqa: E402
from app.gl import coa  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.main import app  # noqa: E402
from app.receivables import advances as AD, common as C, debtors as D, interest as IN, invoices as I, receipts as R, reports as RP  # noqa: E402

auth.seed()


def _year() -> int:
    for _ in range(300):
        y = 3000 + secrets.randbelow(5000)
        if not db.fetch_one("SELECT 1 FROM gl_postings WHERE period BETWEEN %s AND %s LIMIT 1", (date(y, 1, 1), date(y + 3, 1, 1))):
            return y
    raise RuntimeError("no free years")


def _bank() -> dict:
    gl = f"TR{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": gl, "name": "pytest bank", "class": "ASSET", "kind": "POSTING"}, "pytest")
    a = CA.save({"code": f"T-{secrets.token_hex(3).upper()}", "name": "pytest receipts", "kind": "BANK", "account_no": f"11{secrets.randbelow(10**8):08d}", "gl_account_no": gl,
                 "opening_balance": 1_000_000, "opening_date": date(2000, 1, 1)}, "pytest")
    db.execute("UPDATE cash_accounts SET active=FALSE WHERE id=%s", (a["id"],))      # kept out of the live cash view; still usable here
    return a


def _debtor(kind="COUNTY", **kw) -> dict:
    return D.save({"name": f"{kind.title()} {secrets.token_hex(3)}", "kind": kind, "terms_days": 30, **kw}, "ar_clerk")


def _inv(x, amount, on: date, by="ar_clerk", item="BULK_WATER", **kw) -> dict:
    i = I.create({"debtor_id": x["id"], "inv_date": str(on), "lines": [{"item": item, "qty": 1, "unit_price": amount}], **kw}, by)
    I.submit(i["id"], by)
    return I.approve(i["id"], "fin_mgr")


def _staff() -> str:
    name, pw = f"st{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": f"Staff {name}", "profile": "Customer service", "password": pw, "must_change": False}, "pytest")
    return name


# ------------------------------------------------------------------------------------------------ acceptance: staff advances
def test_a_staff_advance_is_recovered_across_the_agreed_months_and_stops_at_zero():
    bank = _bank()
    staff = _staff()
    m = C.month1(date.today())
    a = AD.request({"staff_username": staff, "principal": 50000, "months": 3, "first_month": str(m), "purpose": "School fees advance"}, "hr_clerk")
    assert [s["principal"] for s in a["schedule"]] == [16666.67, 16666.67, 16666.66]
    with pytest.raises(HTTPException) as e:
        AD.approve(a["id"], {"paid_from": bank["id"]}, staff)                       # never to oneself
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        AD.approve(a["id"], {"paid_from": bank["id"]}, "hr_clerk")                  # nor by the one who asked
    a = AD.approve(a["id"], {"paid_from": bank["id"]}, "fin_mgr")
    assert a["status"] == "RECOVERING" and a["balance"] == Decimal("50000.00")
    mine = lambda month: [x for x in AD.deductions(month) if x["advance_id"] == a["id"]]          # noqa: E731
    assert mine(C.add_months(m, -1)) == []                                            # nothing before the first month
    for k, want in enumerate((Decimal("16666.67"), Decimal("16666.67"), Decimal("16666.66"))):
        month = C.add_months(m, k)
        assert mine(month)[0]["amount"] == want
        AD.payroll(month, "payroll", only=[a["id"]])
        assert mine(month) == []                                                      # never twice for a month
        AD.payroll(month, "payroll", only=[a["id"]])
    a = AD.get(a["id"])
    assert a["status"] == "CLEARED" and a["balance"] == 0 and len(a["recoveries"]) == 3
    assert mine(C.add_months(m, 3)) == [] and mine(C.add_months(m, 6)) == []          # stops at zero
    lines = {(l["account_no"], float(l["debit"]), float(l["credit"])) for l in P.posting(a["recoveries"][2]["posting_id"])["lines"]}
    assert ("P-2240", 16666.66, 0.0) in lines and ("P-1230", 0.0, 16666.66) in lines


def test_a_missed_payroll_is_caught_up_a_loan_carries_interest_and_cash_cannot_overpay():
    bank = _bank()
    staff = _staff()
    m = C.month1(date.today())
    a = AD.approve(AD.request({"staff_username": staff, "principal": 30000, "months": 3, "first_month": str(m), "purpose": "Emergency"}, "hr_clerk")["id"],
                   {"paid_from": bank["id"]}, "fin_mgr")
    later = [x for x in AD.deductions(C.add_months(m, 1)) if x["advance_id"] == a["id"]][0]
    assert later["amount"] == Decimal("20000.00")                                     # this month's and last month's
    loan = AD.request({"staff_username": staff, "kind": "LOAN", "principal": 120000, "months": 12, "interest_rate": 12, "first_month": str(m), "purpose": "Car loan"}, "hr_clerk")
    assert loan["schedule"][0]["interest"] == 1200.0 and loan["schedule"][11]["interest"] == 100.0
    with pytest.raises(HTTPException):
        AD.repay(a["id"], {"cash_account": bank["id"], "amount": 30001}, "cashier")
    assert AD.repay(a["id"], {"cash_account": bank["id"], "amount": 30000, "ref": "CASH1"}, "cashier")["status"] == "CLEARED"
    assert [x for x in AD.deductions(C.add_months(m, 1)) if x["advance_id"] == a["id"]] == []


def test_an_imprest_not_surrendered_becomes_a_staff_debt():
    from app.cash import imprest as IMP
    bank = _bank()
    db.execute("UPDATE cash_accounts SET active=TRUE WHERE id=%s", (bank["id"],))
    staff = _staff()
    i = IMP.request({"purpose": "Field trip to the Ndakaini intake works", "amount": 9000, "due_on": str(date.today() + timedelta(days=1))}, staff)
    IMP.approve(i["id"], "mgr")
    IMP.issue(i["id"], {"paid_from": bank["id"]}, "cashier")
    with pytest.raises(HTTPException):
        AD.from_imprest(i["imprest_no"], {}, "fin_mgr")                                # not yet overdue
    db.execute("UPDATE cash_imprests SET due_on=%s WHERE id=%s", (date.today() - timedelta(days=10), i["id"]))
    a = AD.from_imprest(i["imprest_no"], {"months": 2}, "fin_mgr")
    assert a["kind"] == "IMPREST" and a["status"] == "RECOVERING" and a["balance"] == 9000
    assert IMP.get(i["id"])["status"] == "CLOSED"
    lines = {(l["account_no"], float(l["debit"]), float(l["credit"])) for l in P.posting(a["posting_id"])["lines"]}
    assert lines == {("P-1230", 9000.0, 0.0), ("P-1250", 0.0, 9000.0)}
    db.execute("UPDATE cash_accounts SET active=FALSE WHERE id=%s", (bank["id"],))


# ------------------------------------------------------------------------------------------------ acceptance: ageing across years
def test_county_invoices_age_correctly_across_financial_years():
    y = _year()
    bank = _bank()
    county = _debtor("COUNTY", contact="County Treasury")
    a = _inv(county, 300000, date(y, 3, 15))           # FY y-1/y,  due y-04-14
    b = _inv(county, 200000, date(y, 9, 1))            # FY y/y+1,  due y-10-01
    c = _inv(county, 100000, date(y + 1, 8, 1))        # FY y+1/y+2, due y+1-08-31
    R.receive({"debtor_id": county["id"], "amount": 120000, "method": "BANK", "ref": f"EFT{secrets.token_hex(4)}", "cash_account": bank["id"],
               "receipt_date": str(date(y + 1, 1, 10))}, "ar_clerk")
    # at the end of FY y-1/y: only the March invoice, 77 days late, nothing received yet
    g = RP.ageing(date(y, 6, 30), debtor_id=county["id"])
    r = g["debtors"][0]
    assert r["d90"] == 300000 and r["total"] == 300000 and set(r["by_fy"]) == {y - 1}
    # at the end of FY y/y+1: the receipt (oldest first) has reduced the March invoice; ages and years are kept apart
    g = RP.ageing(date(y + 1, 6, 30), debtor_id=county["id"])
    r = g["debtors"][0]
    assert r["over1y"] == 180000 and r["d365"] == 200000 and r["total"] == 380000
    assert r["by_fy"] == {y - 1: Decimal("180000.00"), y: Decimal("200000.00")}
    # the day before the receipt it was not yet received
    assert RP.ageing(date(y + 1, 1, 9), debtor_id=county["id"])["debtors"][0]["total"] == 500000
    # a year later every invoice is there, in its own financial year
    g = RP.ageing(date(y + 2, 6, 30), debtor_id=county["id"])
    r = g["debtors"][0]
    assert r["by_fy"] == {y - 1: Decimal("180000.00"), y: Decimal("200000.00"), y + 1: Decimal("100000.00")} and r["total"] == 480000
    assert r["d365"] == 100000 and r["over1y"] == 380000
    # the finance manager's one click: every invoice with its age and year
    pos = RP.position(county["id"], date(y + 1, 6, 30))
    assert [(i["inv_no"], i["bucket"], i["fy"]) for i in pos["items"]] == [(a["inv_no"], "over1y", y - 1), (b["inv_no"], "d365", y)]
    assert pos["statement"]["closing"] == Decimal("380000.00")
    assert RP.statement_pdf(county["id"], date(y + 1, 6, 30))[:4] == b"%PDF"
    assert c["status"] == "APPROVED"


# ------------------------------------------------------------------------------------------------ invoices, credit notes, eTIMS
def test_invoices_and_credit_notes_two_people_and_etims():
    y = _year()
    x = _debtor("INSTITUTION", pin="P051234567Q")
    i = I.create({"debtor_id": x["id"], "inv_date": str(date(y, 5, 2)), "lines": [{"item": "LAB_TESTS", "qty": 4, "unit_price": 2500}]}, "ar_clerk")
    assert (C.d(i["subtotal"]), C.d(i["vat"]), C.d(i["total"])) == (Decimal("10000.00"), Decimal("1600.00"), Decimal("11600.00"))
    I.submit(i["id"], "ar_clerk")
    with pytest.raises(HTTPException) as e:
        I.approve(i["id"], "AR_CLERK")
    assert e.value.status_code == 403
    i = I.approve(i["id"], "fin_mgr")
    lines = {(l["account_no"], float(l["debit"]), float(l["credit"])) for l in P.posting(i["posting_id"])["lines"]}
    assert ("P-1220", 11600.0, 0.0) in lines and ("P-2230", 0.0, 1600.0) in lines
    feed, _ = I._feed_invoices(None, date(y, 1, 1), 10000)
    mine = next(d for d in feed if d["ref"] == i["inv_no"])
    assert mine["cust_pin"] == "P051234567Q" and mine["lines"][0]["item_key"] == "AR:LAB_TESTS" and mine["lines"][0]["amount"] == 11600.0
    with pytest.raises(HTTPException):
        I.create({"debtor_id": x["id"], "kind": "CREDIT_NOTE", "original_id": i["id"], "description": "one test not done",
                  "lines": [{"item": "LAB_TESTS", "qty": 5, "unit_price": 2500}]}, "ar_clerk", kind="CREDIT_NOTE")             # more than the invoice
    cn = I.create({"debtor_id": x["id"], "original_id": i["id"], "inv_date": str(date(y, 5, 20)), "description": "One test was not done",
                   "lines": [{"item": "LAB_TESTS", "qty": 1, "unit_price": 2500}]}, "ar_clerk", kind="CREDIT_NOTE")
    I.submit(cn["id"], "ar_clerk")
    I.approve(cn["id"], "fin_mgr")
    i = I.get(i["id"])
    assert i["outstanding"] == Decimal("8700.00") and i["status"] == "PARTLY_PAID"
    notes, _ = I._feed_notes(None, date(y, 1, 1), 10000)
    assert next(d for d in notes if d["ref"] == cn["inv_no"])["original"] == ("AR_INVOICE", i["inv_no"])
    assert RP.ageing(date(y, 5, 10), debtor_id=x["id"])["debtors"][0]["total"] == 11600        # before the credit note


# ------------------------------------------------------------------------------------------------ receipts
def test_receipts_oldest_first_never_twice_and_reversed_by_another():
    y = _year()
    bank = _bank()
    x = _debtor("CONTRACTOR")
    a = _inv(x, 1000, date(y, 1, 5), item="DAMAGE")
    b = _inv(x, 2000, date(y, 2, 5), item="DAMAGE")
    ref = f"CHQ{secrets.token_hex(3)}"
    r = R.receive({"debtor_id": x["id"], "amount": 3500, "method": "CHEQUE", "ref": ref, "cash_account": bank["id"], "receipt_date": str(date(y, 3, 1))}, "ar_clerk")
    assert [(al["inv_no"], C.d(al["amount"])) for al in r["allocations"]] == [(a["inv_no"], Decimal("1000.00")), (b["inv_no"], Decimal("2000.00"))]
    assert r["unallocated"] == Decimal("500.00") and I.get(a["id"])["status"] == "PAID"
    with pytest.raises(HTTPException) as e:
        R.receive({"debtor_id": x["id"], "amount": 10, "method": "CHEQUE", "ref": ref.lower(), "cash_account": bank["id"]}, "ar_clerk")
    assert e.value.status_code == 409
    c = _inv(x, 400, date(y, 3, 10), item="DAMAGE")
    assert R.allocate(r["id"], {}, "ar_clerk")["unallocated"] == Decimal("100.00") and I.get(c["id"])["status"] == "PAID"
    with pytest.raises(HTTPException):
        R.reverse(r["id"], "ar_clerk", "cheque bounced")
    rv = R.reverse(r["id"], "fin_mgr", "cheque bounced")
    assert rv["status"] == "REVERSED" and all(I.get(k["id"])["status"] == "APPROVED" for k in (a, b, c))
    ents = db.fetch_all("SELECT amount FROM cash_book WHERE account_id=%s AND source='RECEIVABLES' ORDER BY id", (bank["id"],))
    assert [C.d(e["amount"]) for e in ents] == [Decimal("3500.00"), Decimal("-3500.00")]


# ------------------------------------------------------------------------------------------------ interest
def test_interest_only_where_the_contract_allows_and_once_a_month():
    y = _year()
    x = _debtor("CONTRACTOR", interest_rate=12, interest_grace=0, interest_basis="Clause 9.3 of the exhauster hire contract")
    with pytest.raises(HTTPException):
        _debtor("CONTRACTOR", interest_rate=12)                                       # no clause: no interest
    _inv(x, 100000, date(y, 7, 1), item="DAMAGE")                                     # due y-07-31
    total, det = IN.compute(x, date(y, 8, 1))
    assert total == Decimal("1019.18") and det[0]["days"] == 31                       # 100,000 × 12 % × 31 / 365
    plain = _debtor("CONTRACTOR")
    _inv(plain, 100000, date(y, 7, 1), item="DAMAGE")
    assert IN.compute(plain, date(y, 8, 1))[0] == 0
    # the run itself, for last month, once
    m = C.add_months(C.month1(date.today()), -1)
    z = _debtor("INSURER", interest_rate=10, interest_basis="Settlement agreement, clause 4")
    _inv(z, 50000, m - timedelta(days=60), item="INSURANCE_CLAIM")
    IN.run(m, "fin_mgr")                       # (the hourly hub job may have charged it first: either way, once)
    IN.run(m, "fin_mgr")
    runs = db.fetch_all("SELECT * FROM ar_interest_runs WHERE debtor_id=%s AND month=%s", (z["id"], m))
    assert len(runs) == 1 and runs[0]["amount"] > 0
    assert I.get(runs[0]["invoice_id"])["kind"] == "INTEREST"
    with pytest.raises(HTTPException):
        IN.run(date.today(), "fin_mgr")                                               # a month not yet over


# ------------------------------------------------------------------------------------------------ access
def test_access_receivables_and_my_debts():
    name, pw = f"ar{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": name, "profile": "Accounts receivable", "password": pw, "must_change": False}, "pytest")
    c = TestClient(app)
    c.post("/api/auth/login", json={"username": name, "password": pw})
    x = c.post("/api/receivables/debtors", json={"name": "Kiambu County Government", "kind": "COUNTY"}).json()
    i = c.post("/api/receivables/invoices", json={"debtor_id": x["id"], "lines": [{"item": "BULK_WATER", "qty": 1000, "unit_price": 100}]}).json()
    assert c.post(f"/api/receivables/invoices/{i['id']}/submit").status_code == 200
    assert c.post(f"/api/receivables/invoices/{i['id']}/approve", json={}).status_code == 403
    assert c.get(f"/api/receivables/debtors/{x['id']}").status_code == 200
    pw2 = "T" + secrets.token_hex(8) + "9"
    other = f"st{secrets.token_hex(3)}"
    auth.create_user({"username": other, "full_name": "Staff Other", "profile": "Customer service", "password": pw2, "must_change": False}, "pytest")
    s = TestClient(app)
    s.post("/api/auth/login", json={"username": other, "password": pw2})
    assert s.get("/api/receivables/debtors").status_code == 403
    r = s.post("/api/receivables/my/advances", json={"principal": 10000, "months": 2, "purpose": "Medical emergency"}).json()
    assert r["status"] == "REQUESTED" and r["staff_username"] == other
    assert s.get("/api/receivables/my").json()["advances"][0]["adv_no"] == r["adv_no"]
