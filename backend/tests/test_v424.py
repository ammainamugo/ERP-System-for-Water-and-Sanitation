"""v4.24: payables.

Roadmap acceptance tests: an invoice without a valid eTIMS number cannot be paid; withholding VAT is correct at the gazetted rate; a
voucher approved by its preparer is rejected. Also: payment details under the two-person rule; the three-way match with the goods
received accrual; orders taking over a requisition's budget and spending it; Friday's payment run (KRA checks, one approval, one bank
file, M-Pesa payouts, withholding certificates, remittance emails); statements and ageing; access."""
import base64
import csv
import io
import os
import secrets
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("HUB_MASTER_KEY", base64.b64encode(b"k" * 32).decode())

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.cash import accounts as CA  # noqa: E402
from app.gl import coa  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.hub import core as hub, email as mail, payouts  # noqa: E402
from app.main import app  # noqa: E402
from app.payables import common as C, invoices as I, orders as O, payments as PM, reports as R, suppliers as SUP  # noqa: E402

auth.seed()
TOUCHED = ["email_sim", "payouts_sim", "kra_gava"]


@pytest.fixture(autouse=True)
def clean():
    for k in TOUCHED:
        hub.configure(k, {"enabled": True, "mode": "SIMULATOR"}, "pytest")
    yield
    for k in TOUCHED:
        db.execute("DELETE FROM hub_connectors WHERE key=%s", (k,))
        db.execute("DELETE FROM hub_breakers WHERE connector=%s", (k,))
    db.execute("DELETE FROM ap_settings")
    db.execute("UPDATE hub_outbox SET status='CANCELLED' WHERE connector='email' AND status IN ('QUEUED','RETRYING')")


def _pin() -> str:
    return f"P0{secrets.randbelow(10**8):08d}{secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ')}"


def _supplier(method="BANK", wht="NONE", **kw) -> dict:
    body = {"name": f"Supplier {secrets.token_hex(3)} Ltd", "pin": _pin(), "wht_class": wht, "email": "ap@supplier.example", "tcc_no": "KRATCC" + secrets.token_hex(4).upper(),
            "method": method, **kw}
    if method == "BANK":
        body.setdefault("bank", {"bank": "Equity Bank", "bank_code": "68", "branch_code": "001", "account_no": f"01{secrets.randbelow(10**10):010d}", "account_name": body["name"]})
    elif method == "MPESA_B2C":
        body.setdefault("mpesa", {"phone": f"07{secrets.randbelow(10**8):08d}"})
    s = SUP.save(body, "ap_clerk")
    if s["pending_bank"]:
        s = SUP.approve_payment(s["id"], "fin_mgr")
    return s


def _exp() -> str:
    no = f"TA{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": no, "name": f"pytest expense {no}", "class": "EXPENSE", "kind": "POSTING"}, "pytest")
    return no


def _kra(s: dict, total, no: str | None = None) -> str:
    no = no or f"KRA{secrets.randbelow(10**9):09d}"
    db.execute("""INSERT INTO etims_purchases (supplier_pin, supplier_name, inv_no, sdc_id, doc_date, taxable, tax, total) VALUES (%s,%s,%s,'KRACU0100001',%s,%s,%s,%s)""",
               (s["pin"], s["name"], no, date.today(), Decimal(str(total)) / Decimal("1.16"), Decimal(str(total)) - Decimal(str(total)) / Decimal("1.16"), total))
    return no


def _invoice(s: dict, lines: list[dict], etims: str | None = None, by="ap_clerk", **kw) -> dict:
    return I.capture({"supplier_id": s["id"], "supplier_ref": f"INV-{secrets.token_hex(3)}", "etims_no": etims, "lines": lines, **kw}, by)


def _approved(s: dict, lines: list[dict], total) -> dict:
    i = _invoice(s, lines, _kra(s, total))
    I.submit(i["id"], "ap_clerk")
    return I.approve(i["id"], "fin_mgr")


def _bank_account() -> dict:
    gl = f"TB{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": gl, "name": "pytest bank", "class": "ASSET", "kind": "POSTING"}, "pytest")
    a = CA.save({"code": f"T-{secrets.token_hex(3).upper()}", "name": "pytest payments", "kind": "BANK", "bank": "KCB", "account_no": f"11{secrets.randbelow(10**8):08d}",
                 "gl_account_no": gl, "opening_balance": 5_000_000, "opening_date": date.today() - timedelta(days=5)}, "pytest")
    return a


# ------------------------------------------------------------------------------------------------ acceptance: eTIMS
def test_an_invoice_without_a_valid_etims_number_cannot_be_paid():
    s = _supplier()
    exp = _exp()
    line = [{"description": "Office chairs", "qty": 2, "unit_price": 5000, "account_no": exp}]
    i = _invoice(s, line, f"KRA{secrets.token_hex(5).upper()}")
    assert i["etims_status"] == "NOT_FOUND"
    I.submit(i["id"], "ap_clerk")
    with pytest.raises(HTTPException) as e:
        I.approve(i["id"], "fin_mgr")
    assert e.value.status_code == 409 and "eTIMS" in e.value.detail
    with pytest.raises(HTTPException):
        PM.prepare({"supplier_id": s["id"], "items": [{"invoice_id": i["id"]}]}, "ap_clerk")
    # KRA holds a different total: still refused
    no = _kra(s, 11000)
    j = _invoice(s, line, no)
    assert j["etims_status"] == "MISMATCH"
    I.cancel(j["id"], "ap_clerk", "wrong")
    db.execute("UPDATE etims_purchases SET total=11600 WHERE inv_no=%s", (no,))
    k = _invoice(s, line, no)
    assert k["etims_status"] == "VALID"
    with pytest.raises(HTTPException) as e:                     # the same eTIMS invoice twice
        _invoice(s, line, no)
    assert e.value.status_code == 409
    I.submit(k["id"], "ap_clerk")
    assert I.approve(k["id"], "fin_mgr")["status"] == "APPROVED"
    assert db.fetch_one("SELECT used_by FROM etims_purchases WHERE inv_no=%s", (no,))["used_by"] == k["inv_no"]
    v = PM.prepare({"supplier_id": s["id"], "items": [{"invoice_id": k["id"]}]}, "ap_clerk")
    assert C.d(v["gross"]) == Decimal("11600.00")
    # a hold stops payment again
    I.set_hold(k["id"], True, "disputed delivery", "fin_mgr")
    with pytest.raises(HTTPException):
        PM.vapprove(v["id"], "fin_mgr")


# ------------------------------------------------------------------------------------------------ acceptance: withholding VAT
def test_withholding_vat_at_the_gazetted_rate_and_withholding_tax_by_class():
    goods = _supplier()
    exp = _exp()
    i = _invoice(goods, [{"description": "Pipes", "qty": 1, "unit_price": 100000, "account_no": exp}], total=116000)
    assert (C.d(i["total"]), C.d(i["whvat"]), C.d(i["wht"])) == (Decimal("116000.00"), Decimal("2000.00"), Decimal("0.00"))
    cons = _supplier(wht="PROFESSIONAL")
    j = _invoice(cons, [{"description": "Audit of the NRW programme", "qty": 1, "unit_price": 50000, "account_no": exp}])
    assert (C.d(j["wht"]), C.d(j["whvat"])) == (Decimal("2500.00"), Decimal("1000.00"))
    small = _supplier(wht="PROFESSIONAL")
    k = _invoice(small, [{"description": "Training session", "qty": 1, "unit_price": 10000, "account_no": exp}])
    assert C.d(k["wht"]) == 0 and "threshold" in str(k["match"]["taxes"])
    novat = _supplier(vat_registered=False)
    n = _invoice(novat, [{"description": "Plumbing", "qty": 1, "unit_price": 30000, "vat_rate": 0, "account_no": exp}])
    assert C.d(n["whvat"]) == 0
    C.save_settings({"whvat_rate": 3}, "fin_mgr")                 # a new gazetted rate
    assert C.d(I.refresh(i["id"])["whvat"]) == Decimal("3000.00")


# ------------------------------------------------------------------------------------------------ acceptance: the preparer
def test_a_voucher_approved_by_its_preparer_is_rejected():
    s = _supplier()
    i = _approved(s, [{"description": "Toner", "qty": 4, "unit_price": 2500, "account_no": _exp()}], 11600)
    v = PM.prepare({"supplier_id": s["id"]}, "ap_clerk")
    with pytest.raises(HTTPException) as e:
        PM.vapprove(v["id"], "AP_CLERK")
    assert e.value.status_code == 403
    assert PM.vget(v["id"])["status"] == "SUBMITTED"
    assert PM.vapprove(v["id"], "fin_mgr")["status"] == "APPROVED"
    with pytest.raises(HTTPException):                            # held by that voucher: not twice
        PM.prepare({"supplier_id": s["id"], "items": [{"invoice_id": i["id"]}]}, "ap_clerk")


# ------------------------------------------------------------------------------------------------ suppliers
def test_payment_details_need_a_second_person():
    s = SUP.save({"name": "New Supplier Co", "pin": _pin(), "method": "BANK",
                  "bank": {"bank": "NCBA", "account_no": "1234567890", "account_name": "New Supplier Co"}}, "ap_clerk")
    assert s["pending_bank"] and SUP.payable(s) == "new payment details are waiting for approval"
    with pytest.raises(HTTPException):
        SUP.approve_payment(s["id"], "ap_clerk")
    s = SUP.approve_payment(s["id"], "fin_mgr")
    assert s["bank"]["account_no"] == "1234567890" and SUP.payable(s) is None
    s = SUP.propose_payment(s["id"], {"method": "BANK", "bank": {"bank": "NCBA", "account_no": "9999999999", "account_name": "Fraudster"}}, "ap_clerk")
    assert s["bank"]["account_no"] == "1234567890" and SUP.payable(s)          # the old details stand, payment stops until decided
    SUP.reject_payment(s["id"], "fin_mgr", "the supplier never asked for this")
    with pytest.raises(HTTPException) as e:
        SUP.save({"name": "Duplicate", "pin": s["pin"]}, "ap_clerk")
    assert e.value.status_code == 409


# ------------------------------------------------------------------------------------------------ orders, goods received, the three-way match
def test_three_way_match_and_the_goods_received_accrual():
    s = _supplier()
    exp = _exp()
    o = O.create({"supplier_id": s["id"], "lines": [{"description": "Gate valves 4\"", "qty": 10, "unit_price": 1000, "vat_rate": 16, "account_no": exp}]}, "buyer")
    O.submit(o["id"], "buyer")
    with pytest.raises(HTTPException):
        O.approve(o["id"], "buyer")
    o = O.approve(o["id"], "fin_mgr")
    o = O.receive(o["id"], {"lines": [{"n": 1, "qty": 6}]}, "storekeeper")
    assert o["status"] == "PARTLY_RECEIVED" and C.d(o["grn"]["value"]) == Decimal("6960.00")
    with pytest.raises(HTTPException):
        O.receive(o["id"], {"lines": [{"n": 1, "qty": 5}]}, "storekeeper")           # only 4 still to come
    over = _invoice(s, [{"po_line": 1, "qty": 8, "unit_price": 1000}], _kra(s, 9280), po_id=o["id"])
    assert over["match_status"] == "VARIANCE" and "received 6" in over["match"]["lines"][0]["result"]
    I.submit(over["id"], "ap_clerk")
    with pytest.raises(HTTPException):
        I.approve(over["id"], "fin_mgr")
    I.reject(over["id"], "fin_mgr", "only six delivered")
    ok = _invoice(s, [{"po_line": 1, "qty": 6, "unit_price": 1010}], _kra(s, 7029.6), po_id=o["id"])
    assert ok["match_status"] == "MATCHED"                                             # 1 % over the order price: within tolerance
    I.submit(ok["id"], "ap_clerk")
    ok = I.approve(ok["id"], "fin_mgr")
    lines = {(l["account_no"], float(l["debit"]), float(l["credit"])) for l in P.posting(ok["posting_id"])["lines"]}
    assert ("P-2120", 6960.0, 0.0) in lines and (exp, 69.6, 0.0) in lines and ("P-2110", 0.0, 7029.6) in lines
    o = O.get(o["id"])
    assert o["lines"][0]["invoiced"] == 6
    closed = O.cancel(o["id"], "buyer", "the other four are no longer needed")
    assert closed["status"] == "CLOSED"


def test_an_order_takes_over_its_requisition_and_spends_the_budget():
    from app.budgetctl import core as BC, requisitions as RQ
    from tests.test_v423 import _budget
    fy, codes = _budget({"Meters": 500000})
    code = codes["Meters"]
    exp = _exp()
    from app.gl import mapping
    mapping.set_budget_line(exp, code, "pytest")
    r = RQ.save({"fy": fy, "title": "Water meters for new connections", "lines": [{"description": "15 mm meters", "qty": 100, "unit_cost": 3000, "code": code}]}, "req1")
    RQ.approve(RQ.submit(r["id"], "req1")["id"], "hod1")
    s = _supplier()
    with pytest.raises(HTTPException):                                                # v4.28: above the direct-order limit it is procured first
        O.create({"supplier_id": s["id"], "req_no": r["req_no"]}, "buyer")
    db.execute("""INSERT INTO proc_settings (key, value) VALUES ('direct_po_limit', '0') ON CONFLICT (key) DO UPDATE SET value='0'""")
    try:
        o = O.create({"supplier_id": s["id"], "req_no": r["req_no"]}, "buyer")
    finally:
        db.execute("DELETE FROM proc_settings WHERE key='direct_po_limit'")
    assert o["lines"][0]["account_no"] == exp and o["fy"] == fy
    O.submit(o["id"], "buyer")
    O.approve(o["id"], "fin_mgr")
    assert RQ.get(r["id"])["status"] == "ORDERED"
    assert {c["source"] for c in BC.commitments(fy, code, "OPEN")} == {"PO"} and BC.votes(fy, codes=[code])[0]["committed"] == 300000
    O.receive(o["id"], {"lines": [{"n": 1, "qty": 40}]}, "storekeeper")
    c = BC.commitments_of("PO", o["po_no"])[0]
    assert C.d(c["consumed"]) == Decimal("120000.00")
    with pytest.raises(HTTPException):
        O.create({"supplier_id": s["id"], "req_no": r["req_no"]}, "buyer")               # one order per requisition


# ------------------------------------------------------------------------------------------------ Friday's payment run
def test_fridays_payment_run_one_approval_one_bank_file_remittances_and_certificates():
    acc = _bank_account()
    exp = _exp()
    sups = [_supplier(), _supplier(wht="PROFESSIONAL"), _supplier("MPESA_B2C", email="mpesa@supplier.example")]
    for k, s in enumerate(sups):
        _approved(s, [{"description": f"Service {k}", "qty": 1, "unit_price": 50000, "account_no": exp}], 58000)
        PM.vapprove(PM.prepare({"supplier_id": s["id"]}, "ap_clerk")["id"], "fin_mgr")
    bad = _supplier(tcc_no="KRATCC000")                                                   # KRA says: no compliance certificate
    _approved(bad, [{"description": "Bad", "qty": 1, "unit_price": 1000, "account_no": exp}], 1160)
    bad_v = PM.prepare({"supplier_id": bad["id"]}, "ap_clerk")
    PM.vapprove(bad_v["id"], "fin_mgr")
    ids = [v["id"] for v in PM.vlist("APPROVED") if v["supplier_id"] in {s["id"] for s in sups + [bad]}]
    run = PM.create_run({"cash_account": acc["id"], "voucher_ids": ids, "format": "PESALINK_CSV"}, "ap_clerk")
    assert run["count"] == 4
    with pytest.raises(HTTPException):
        PM.approve_run(run["id"], "fin_mgr")                                              # not checked at KRA yet
    run = PM.check_run(run["id"], "ap_clerk")
    assert run["checks"][str(bad["id"])]["ok"] is False and all(run["checks"][str(s["id"])]["ok"] for s in sups)
    with pytest.raises(HTTPException) as e:
        PM.approve_run(run["id"], "fin_mgr")
    assert bad["name"] in e.value.detail
    PM.remove_from_run(run["id"], bad_v["id"], "ap_clerk")
    PM.check_run(run["id"], "ap_clerk")
    with pytest.raises(HTTPException):
        PM.approve_run(run["id"], "ap_clerk")                                             # the one who made it up
    mail.SIM_SENT.clear()
    done = PM.approve_run(run["id"], "fin_mgr")
    assert done["status"] == "COMPLETED" and all(v["status"] == "PAID" for v in done["vouchers"])
    rows = list(csv.reader(io.StringIO(PM.bank_file(run["id"]).decode())))
    assert len(rows) == 3 and rows[0][0] == "Beneficiary Name"                           # two bank payments; M-Pesa paid separately
    assert done["file_sha"] and done["file_dms_id"]
    assert payouts.SIM_SENT[-1]["op"] == "B2C"
    pro = next(v for v in done["vouchers"] if v["supplier_id"] == sups[1]["id"])
    assert (C.d(pro["wht"]), C.d(pro["net"])) == (Decimal("2500.00"), Decimal("58000.00") - Decimal("2500.00") - Decimal("1000.00"))
    certs = PM.vget(pro["id"])["certs"]
    assert {c["kind"] for c in certs} == {"WHT", "WHVAT"} and all(c["dms_id"] for c in certs)
    hub.process("email")
    sent = [m for m in mail.SIM_SENT if m["subject"].startswith("Remittance advice")]
    assert len(sent) == 3 and any(len(m["attachment_names"]) == 3 for m in sent)
    lines = {e["ref"] for e in db.fetch_all("SELECT ref FROM cash_book WHERE account_id=%s AND kind='PAYMENT'", (acc["id"],))}
    assert len(lines) == 3                                                                # the bank statement will match these
    assert all(i["status"] == "PAID" for s in sups for i in I.listing("", s["id"]))
    assert R.wht_return(date.today())["total"] >= Decimal("2500.00")


def test_pain001_file_for_host_to_host():
    acc = _bank_account()
    s = _supplier()
    _approved(s, [{"description": "Chlorine", "qty": 1, "unit_price": 10000, "account_no": _exp()}], 11600)
    v = PM.prepare({"supplier_id": s["id"]}, "ap_clerk")
    PM.vapprove(v["id"], "fin_mgr")
    run = PM.create_run({"cash_account": acc["id"], "voucher_ids": [v["id"]], "format": "PAIN001"}, "ap_clerk")
    PM.check_run(run["id"], "ap_clerk")
    PM.approve_run(run["id"], "fin_mgr")
    xml = PM.bank_file(run["id"]).decode()
    assert "pain.001.001.03" in xml and f"<EndToEndId>{v['voucher_no']}</EndToEndId>" in xml and "<CtrlSum>11400.00</CtrlSum>" in xml


def test_failed_mpesa_payout_leaves_the_invoice_owed():
    acc = _bank_account()
    s = _supplier("MPESA_B2C", mpesa={"phone": "0712345999"})                             # the simulator fails numbers ending 999
    i = _approved(s, [{"description": "Casual labour", "qty": 1, "unit_price": 5000, "vat_rate": 0, "account_no": _exp()}], 5000)
    v = PM.prepare({"supplier_id": s["id"]}, "ap_clerk")
    PM.vapprove(v["id"], "fin_mgr")
    run = PM.create_run({"cash_account": acc["id"], "voucher_ids": [v["id"]]}, "ap_clerk")
    PM.check_run(run["id"], "ap_clerk")
    done = PM.approve_run(run["id"], "fin_mgr")
    assert done["vouchers"][0]["status"] == "FAILED" and I.get(i["id"])["status"] == "APPROVED"
    assert PM.retry_failed(v["id"], "ap_clerk")["status"] == "APPROVED"


# ------------------------------------------------------------------------------------------------ statements, ageing, access
def test_statement_ageing_and_access():
    s = _supplier()
    exp = _exp()
    old = _invoice(s, [{"description": "Old", "qty": 1, "unit_price": 1000, "account_no": exp}], _kra(s, 1160), inv_date=str(date.today() - timedelta(days=80)))
    I.submit(old["id"], "ap_clerk")
    I.approve(old["id"], "fin_mgr")
    _approved(s, [{"description": "New", "qty": 1, "unit_price": 2000, "account_no": exp}], 2320)
    ag = next(x for x in R.ageing()["suppliers"] if x["supplier_id"] == s["id"])
    assert ag["d60"] == Decimal("1160.00") and ag["not_due"] == Decimal("2320.00")
    st = R.statement(s["id"])
    assert st["closing"] == Decimal("3480.00")
    name, pw = f"ap{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": name, "profile": "Accounts payable", "password": pw, "must_change": False}, "pytest")
    c = TestClient(app)
    c.post("/api/auth/login", json={"username": name, "password": pw})
    assert c.get("/api/payables").status_code == 200
    j = c.post("/api/payables/invoices", json={"supplier_id": s["id"], "supplier_ref": "X-" + secrets.token_hex(3), "etims_no": _kra(s, 116),
                                               "lines": [{"description": "Pens", "qty": 1, "unit_price": 100, "account_no": exp}]}).json()
    assert c.post(f"/api/payables/invoices/{j['id']}/submit").status_code == 200
    assert c.post(f"/api/payables/invoices/{j['id']}/approve", json={}).status_code == 403
    assert c.post(f"/api/payables/suppliers/{s['id']}/payment-details/approve", json={}).status_code == 403
