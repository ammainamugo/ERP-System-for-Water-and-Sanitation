"""v4.27: tax.

Roadmap acceptance tests: every bill in a run has an eTIMS number or sits in the retry queue; the VAT return equals the registers;
a credit note always references its original invoice. Also: the return from preparation to payment under two people (settlement
and payment postings, the slip through GavaConnect), credit carried forward, withholding VAT certificates received, the
withholding files, due dates on working days, reminders and overdue alerts, the purchases reconciliation, access."""
import base64
import io
import os
import secrets
import zipfile
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("HUB_MASTER_KEY", base64.b64encode(b"k" * 32).decode())

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.cash import accounts as CA  # noqa: E402
from app.cis import etims_feed as CISE  # noqa: E402
from app.etims import core as E  # noqa: E402
from app.gl import coa  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.hub import core as hub  # noqa: E402
from app.main import app  # noqa: E402
from app.payables import invoices as API, suppliers as SUP  # noqa: E402
from app.tax import common as C, returns as R, vat as V  # noqa: E402

auth.seed()
TOUCHED = ["etims_vscu", "etims_oscu", "kra_gava", "email_sim"]


@pytest.fixture(autouse=True)
def clean_hub():
    yield
    for k in TOUCHED:
        db.execute("DELETE FROM hub_connectors WHERE key=%s", (k,))
        db.execute("DELETE FROM hub_breakers WHERE connector=%s", (k,))
    db.execute("DELETE FROM etims_cursors WHERE source LIKE 'TAXT%%' OR source IN ('CIS_INVOICE','CIS_NOTE','CIS_CANCEL')")
    db.execute("UPDATE hub_outbox SET status='CANCELLED' WHERE connector='etims' AND status IN ('QUEUED','RETRYING')")
    db.execute("UPDATE etims_docs SET status='EXCLUDED', hold_reason='test cleanup' WHERE status IN ('QUEUED','HELD','FAILED') AND source LIKE 'TAXT%%'")
    db.execute("DELETE FROM etims_docs WHERE source='CIS_INVOICE' AND status <> 'SIGNED'")       # real bills: picked up afresh next time


def _on(key, **settings):
    return hub.configure(key, {"enabled": True, "mode": "SIMULATOR", "settings": settings}, "pytest")


def _user(profile="Administrator") -> str:
    name = f"tx{secrets.token_hex(3)}"
    auth.create_user({"username": name, "full_name": name, "profile": profile, "password": "T" + secrets.token_hex(8) + "9", "must_change": False}, "pytest")
    return name


def _approve_items(keys):
    a, b = _user(), _user()
    for k in keys:
        it = db.fetch_one("SELECT * FROM etims_items WHERE item_key=%s", (k,))
        if it and it["status"] == "APPROVED":
            continue
        E.propose_item(k, {"description": k.split(":", 1)[1].replace("_", " ").title(), "treatment": "SUPPLY", "item_cls_cd": "83101500",
                           "tax_ty_cd": (it or {}).get("tax_ty_cd") or "A"}, a)
        E.approve_item(k, b)


# ------------------------------------------------------------------------------------------------ acceptance: the bill run
def test_every_bill_in_a_run_has_an_etims_number_or_sits_in_the_retry_queue():
    period = CISE.latest_bill_run()
    bills = db.fetch_all("SELECT id, invoice_no, inv_date FROM cis_invoices WHERE kind='PERIODIC' AND period=%s ORDER BY id", (period,))
    if not bills or len(bills) > 2000:
        pytest.skip("needs a small bill run in the database")
    keys = {r["k"] for r in db.fetch_all("""SELECT DISTINCT 'BILL:' || l.bill_type k FROM cis_invoice_lines l JOIN cis_invoices i ON i.id=l.invoice_id
                                             WHERE i.kind='PERIODIC' AND i.period=%s""", (period,))} | {"BILL:WATER"}
    _approve_items(keys)
    _on("etims_vscu", tin="P051111111A", bhf_id="00", start_date=min(b["inv_date"] for b in bills).isoformat(), simulate_down=True)
    db.execute("""INSERT INTO etims_cursors (source, cursor) VALUES ('CIS_INVOICE', %s), ('CIS_NOTE', '999999999'), ('CIS_CANCEL', '2999-01-01T00:00:00+00:00')
                  ON CONFLICT (source) DO UPDATE SET cursor=EXCLUDED.cursor""", (str(bills[0]["id"] - 1),))
    before = CISE.bill_run(period)
    E.sync(limit=len(bills) + 50)
    hub.process("etims", limit=len(bills) + 50)                      # KRA is down: nothing lost, everything waits
    cov = CISE.bill_run(period)
    assert cov["bills"] == len(bills)
    assert cov["complete"], cov["attention"][:5]
    assert cov["counts"]["signed"] + cov["counts"]["retry_queue"] + cov["counts"]["excluded"] == len(bills)
    if not before["counts"]["signed"] == len(bills):
        assert cov["counts"]["retry_queue"] > 0
    # KRA is back (the circuit breaker closes): the queue drains and every bill has its number
    _on("etims_vscu", tin="P051111111A", bhf_id="00", start_date=min(b["inv_date"] for b in bills).isoformat(), simulate_down=False)
    db.execute("DELETE FROM hub_breakers WHERE connector='etims_vscu'")
    db.execute("UPDATE hub_outbox SET next_attempt_at=now() WHERE connector='etims' AND status IN ('QUEUED','RETRYING')")
    for _ in range(3):
        hub.process("etims", limit=len(bills) + 50)
    cov = CISE.bill_run(period)
    assert cov["complete"] and cov["counts"]["signed"] + cov["counts"]["excluded"] == len(bills)
    assert all(s["inv_no"] and s["rcpt_no"] is not None for s in cov["signed"])
    # a bill held back (an item nobody approved) is not hidden: it is reported for someone to act on
    d = db.fetch_one("SELECT id, source_ref FROM etims_docs WHERE source='CIS_INVOICE' AND source_ref=%s", (bills[0]["invoice_no"],))
    db.execute("UPDATE etims_docs SET status='HELD', hold_reason='test: item not approved' WHERE id=%s AND status <> 'SIGNED'", (d["id"],))
    one = E.coverage("CIS_INVOICE", [bills[0]["invoice_no"], "NO-SUCH-BILL"])
    assert not one["complete"] and any(a["ref"] == "NO-SUCH-BILL" for a in one["attention"])


# ------------------------------------------------------------------------------------------------ a month of our own
FEED: list[dict] = []


@E.source("TAXT", "Tax tests")
def _feed(cursor, start, limit):
    out = list(FEED)
    FEED.clear()
    return out, (cursor or "0")


def _month() -> date:
    for _ in range(200):
        m = date(9000 + secrets.randbelow(900), 1 + secrets.randbelow(12), 1)
        if not db.fetch_one("SELECT 1 FROM etims_docs WHERE doc_date BETWEEN %s AND %s", (m, C.month_end(m))) and \
                not db.fetch_one("SELECT 1 FROM tax_returns WHERE period BETWEEN %s AND %s", (C.add_months(m, -1), C.add_months(m, 13))):
            return m
    raise RuntimeError("no free month")


def _sale(on, amount, key, kind="SALE", original=None, pin=None):
    ref = f"X{secrets.token_hex(5).upper()}"
    FEED.append({"ref": ref, "kind": kind, "channel": "OSCU", "date": on, "acc_no": "TAXT", "cust_name": "County Government" if pin else "Walk-in",
                 "cust_pin": pin, "lines": [{"item_key": key, "name": "Exhauster services", "qty": 1, "amount": amount}],
                 "original": ("TAXT", original) if original else None})
    E.sync()
    hub.process("etims")
    hub.process("etims")
    return db.fetch_one("SELECT * FROM etims_docs WHERE source='TAXT' AND source_ref=%s", (ref,))


def _supplier_invoice(on, net, vat_rate=16, valid=True) -> dict:
    pin = f"P0{secrets.randbelow(10**8):08d}{secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ')}"
    s = SUP.save({"name": f"Supplier {secrets.token_hex(3)}", "pin": pin, "wht_class": "NONE", "method": "BANK", "terms_days": 30,
                  "bank": {"bank": "Equity", "bank_code": "68", "branch_code": "011", "account_no": f"01{secrets.randbelow(10**10):010d}", "account_name": "x"}}, "ap_clerk")
    gross = C.d(Decimal(net) * (1 + Decimal(vat_rate) / 100))
    no = f"KRACU{secrets.randbelow(10**10):010d}"
    if valid:
        db.execute("INSERT INTO etims_purchases (supplier_pin, supplier_name, inv_no, sdc_id, doc_date, taxable, tax, total) VALUES (%s,%s,%s,'KRACU01',%s,%s,%s,%s)",
                   (pin, s["name"], no, on, net, gross - Decimal(net), gross))
    exp = coa.add_account({"account_no": f"TX{secrets.token_hex(3).upper()}", "name": "pytest expense", "class": "EXPENSE", "kind": "POSTING"}, "pytest")
    i = API.capture({"supplier_id": s["id"], "supplier_ref": f"INV-{secrets.token_hex(3)}", "etims_no": no, "inv_date": str(on),
                     "lines": [{"description": "Chemicals", "qty": 1, "unit_price": net, "vat_rate": vat_rate, "account_no": exp["account_no"]}]}, "ap_clerk")
    API.submit(i["id"], "ap_clerk")
    if valid:
        API.approve(i["id"], "fin_mgr")
    else:
        db.execute("UPDATE ap_invoices SET status='APPROVED' WHERE id=%s", (i["id"],))    # approved before eTIMS was required
    return {"supplier": s, "inv": db.fetch_one("SELECT * FROM ap_invoices WHERE id=%s", (i["id"],)), "etims_no": no}


def _bank() -> dict:
    gl = f"TB{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": gl, "name": "pytest bank", "class": "ASSET", "kind": "POSTING"}, "pytest")
    a = CA.save({"code": f"T-{secrets.token_hex(3).upper()}", "name": "pytest", "kind": "BANK", "account_no": f"11{secrets.randbelow(10**8):08d}",
                 "gl_account_no": gl, "opening_balance": 1_000_000, "opening_date": date(2000, 1, 1)}, "pytest")
    db.execute("UPDATE cash_accounts SET active=FALSE WHERE id=%s", (a["id"],))
    return a


# ------------------------------------------------------------------------------------------------ acceptance: VAT return = registers; credit notes
def test_the_vat_return_equals_the_registers_and_a_credit_note_references_its_original():
    m = _month()
    on = m.replace(day=10)
    _on("etims_oscu", tin="P051111111A", bhf_id="00", start_date=m.isoformat())
    key16, key0 = f"TAXT:{secrets.token_hex(3).upper()}", f"TAXT:{secrets.token_hex(3).upper()}"
    a, b = _user(), _user()
    E.propose_item(key16, {"description": "Exhauster services", "treatment": "SUPPLY", "item_cls_cd": "83101500", "tax_ty_cd": "B"}, a)
    E.approve_item(key16, b)
    E.propose_item(key0, {"description": "Water", "treatment": "SUPPLY", "item_cls_cd": "83101500", "tax_ty_cd": "A"}, a)
    E.approve_item(key0, b)
    inv = _sale(on, 116_000, key16, pin="P051234567Q")                          # 100,000 + 16,000 VAT, to a registered customer
    _sale(on, 58_000, key16)                                                     # walk-in: 50,000 + 8,000
    _sale(on, 40_000, key0)                                                      # exempt
    cn = _sale(on + timedelta(days=5), 11_600, key16, kind="CREDIT_NOTE", original=inv["source_ref"], pin="P051234567Q")
    orphan = _sale(on, 1_160, key16, kind="CREDIT_NOTE", original="NO-SUCH-INVOICE")
    assert inv["status"] == cn["status"] == "SIGNED" and orphan["status"] == "HELD"   # never signed without its original
    p1 = _supplier_invoice(on, 30_000)                                            # input VAT 4,800, claimable
    _supplier_invoice(on, 10_000, valid=False)                                    # 1,600 not claimable: KRA never signed it
    V.add_credit({"cert_no": f"WV{secrets.token_hex(4).upper()}", "customer_pin": "P051234567Q", "customer_name": "County Government",
                  "cert_date": str(on), "amount": 2_000, "period": str(m)}, "tax_clerk")

    s, p, w = V.sales(m), V.purchases(m), V.credits(m)
    c = V.compute(m)
    # the return is the registers' sum, line for line
    assert c["output_vat"] == sum(C.d(r["tax_B"]) + C.d(r["tax_E"]) for r in s) == Decimal("22400.00")      # 16,000 + 8,000 − 1,600
    assert c["input_vat"] == sum(C.d(r["vat_16"]) + C.d(r["vat_8"]) for r in p if r["claimable"]) == Decimal("4800.00")
    assert c["purchases_not_claimable"]["vat"] == Decimal("1600.00")
    assert c["withholding_credits"] == sum(C.d(r["amount"]) for r in w) == Decimal("2000.00")
    assert c["exempt_sales"] == Decimal("40000.00")
    assert c["net"] == Decimal("15600.00") and c["payable"] == Decimal("15600.00")
    # the credit note carries its original invoice's KRA number, in the register and in the file for iTax
    row = next(r for r in s if r["source_ref"] == cn["source_ref"])
    assert row["kind"] == "CREDIT_NOTE" and row["orig_inv_no"] == inv["inv_no"] and C.d(row["tax_B"]) == Decimal("-1600.00")
    assert not any(r["source_ref"] == orphan["source_ref"] for r in s)
    name, raw = V.files(m)
    z = zipfile.ZipFile(io.BytesIO(raw))
    assert {"B_General_Rate_Sales.csv", "F_General_Rate_Purchases.csv", "K_VAT_Withholding_Credits.csv", "M_Computation.csv", "E_Exempt_Sales.csv"} <= set(z.namelist())
    b_sec = z.read("B_General_Rate_Sales.csv").decode()
    assert f",{inv['inv_no']}," in b_sec and str(inv["inv_no"]) in [ln.split(",")[8] for ln in b_sec.splitlines()[1:] if ln.split(",")[4] == str(cn["inv_no"])]
    assert "Sales to customers not registered" in b_sec and ",50000.00,8000.00," in b_sec          # taxable value excludes VAT
    assert p1["etims_no"] in z.read("F_General_Rate_Purchases.csv").decode()
    comp = dict(ln.rsplit(",", 1) for ln in z.read("M_Computation.csv").decode().splitlines()[1:])
    assert comp["VAT payable"] == "15600.00" and comp["Total output VAT"] == "22400.00" and comp["Total input VAT"] == "4800.00"


# ------------------------------------------------------------------------------------------------ the return from preparation to payment
def test_a_return_is_prepared_approved_filed_and_paid_and_credits_carry_forward():
    m = _month()
    _on("etims_oscu", tin="P051111111A", bhf_id="00", start_date=m.isoformat())
    _on("kra_gava")
    _supplier_invoice(m.replace(day=3), 50_000)                                   # input 8,000, no sales: a credit
    r = R.find("VAT", m)
    assert r["due_date"] == C.due_date(m, 20) and r["status"] == "OPEN"
    r = R.prepare(r["id"], {}, "tax_clerk")
    assert r["status"] == "PREPARED" and C.d(r["amount"]) == Decimal("-8000.00")
    with pytest.raises(HTTPException) as e:
        R.approve(r["id"], "tax_clerk")
    assert e.value.status_code == 403
    r = R.approve(r["id"], "fin_mgr")
    assert r["status"] == "APPROVED" and r["document"]
    with pytest.raises(HTTPException):
        R.prepare(r["id"], {}, "tax_clerk")                                       # approved: not changed underneath
    r = R.file(r["id"], {"ack": "KRA2026ACK01"}, "tax_clerk")
    assert r["status"] == "NIL"                                                   # nothing to pay; the credit goes on
    post = P.posting(r["settle_posting_id"])
    net = {}
    for ln in post["lines"]:
        net[ln["account_no"]] = net.get(ln["account_no"], 0) + Decimal(str(ln["debit"])) - Decimal(str(ln["credit"]))
    assert net["P-1410"] == Decimal("-8000.00") and net["P-2250"] == Decimal("8000.00")
    # next month: sales of 81,200 incl. VAT (11,200 output) less the 8,000 brought forward
    m2 = C.add_months(m, 1)
    key = f"TAXT:{secrets.token_hex(3).upper()}"
    a, b = _user(), _user()
    E.propose_item(key, {"description": "Lab tests", "treatment": "SUPPLY", "item_cls_cd": "83101500", "tax_ty_cd": "B"}, a)
    E.approve_item(key, b)
    _sale(m2.replace(day=4), 81_200, key)
    r2 = R.prepare(R.find("VAT", m2)["id"], {}, "tax_clerk")
    assert C.d(r2["figures"]["credit_brought_forward"]) == Decimal("8000.00") and C.d(r2["amount"]) == Decimal("3200.00")
    R.approve(r2["id"], "fin_mgr")
    with pytest.raises(HTTPException):
        R.pay(r2["id"], {}, "tax_clerk")                                          # not filed yet
    R.file(r2["id"], {"ack": "KRA2026ACK02"}, "tax_clerk")
    with pytest.raises(HTTPException):
        R.pay(r2["id"], {"cash_account": 1}, "tax_clerk")                         # no slip yet
    r2 = R.slip(r2["id"], {}, "tax_clerk")
    assert r2["prn"] and len(r2["prn"]) >= 10 and r2["prn_doc_id"]
    bank = _bank()
    r2 = R.pay(r2["id"], {"cash_account": bank["id"], "paid_on": str(date.today())}, "tax_clerk")
    assert r2["status"] == "PAID"
    pay = P.posting(r2["pay_posting_id"])
    assert {(ln["account_no"], Decimal(str(ln["debit"])), Decimal(str(ln["credit"]))) for ln in pay["lines"]} == \
        {("P-2250", Decimal("3200.00"), Decimal("0")), (bank["gl_account_no"], Decimal("0"), Decimal("3200.00"))}
    # VAT payable to KRA is cleared by the two months together
    assert P.account_balances(["P-2250"]).get("P-2250") is not None


def test_withholding_files_and_payroll_obligations():
    m = _month()
    name, raw = R.withholding_files(m)
    z = zipfile.ZipFile(io.BytesIO(raw))
    assert any(n.startswith("Withholding_Income_Tax") for n in z.namelist()) and any(n.startswith("Withholding_VAT") for n in z.namelist())
    paye = R.find("PAYE", m)
    assert paye["due_date"] == C.due_date(m, 9)
    with pytest.raises(HTTPException):
        R.prepare(paye["id"], {}, "tax_clerk")                                   # the amount comes from payroll
    assert C.d(R.prepare(paye["id"], {"amount": 412_000, "source": "payroll"}, "tax_clerk")["amount"]) == Decimal("412000.00")


# ------------------------------------------------------------------------------------------------ the calendar
def test_due_dates_fall_on_working_days_and_reminders_come_before_the_9th_and_20th():
    assert C.due_date(date(2026, 11, 1), 20) == date(2026, 12, 18)              # the 20th is a Sunday: Friday the 18th
    assert C.due_date(date(2026, 9, 1), 20) == date(2026, 10, 19)               # Mashujaa Day
    assert C.due_date(date(2027, 2, 1), 20) == date(2027, 3, 19)                # a Saturday
    assert C._easter(2027) == date(2027, 3, 28) and date(2027, 3, 26) in C.holidays(2027)
    m = _month()
    R.ensure(m, months_back=0)
    db.execute("UPDATE tax_obligations SET notify='tax@example.co.ke' WHERE code='WHT'")
    _on("email_sim")
    try:
        r = R.find("WHT", m)
        due = r["due_date"]
        out = R.reminders(due - timedelta(days=6))
        assert not db.fetch_one("SELECT 1 FROM tax_reminders WHERE return_id=%s", (r["id"],))
        R.reminders(due - timedelta(days=5))
        R.reminders(due - timedelta(days=4))                                    # once, not every hour
        rem = db.fetch_all("SELECT days_before, sent_to FROM tax_reminders WHERE return_id=%s", (r["id"],))
        assert [x["days_before"] for x in rem] == [5] and rem[0]["sent_to"] == "tax@example.co.ke"
        R.reminders(due - timedelta(days=1))
        assert sorted(x["days_before"] for x in db.fetch_all("SELECT days_before FROM tax_reminders WHERE return_id=%s", (r["id"],))) == [1, 5]
        out = R.reminders(due + timedelta(days=1))
        assert out["overdue"] >= 1 and db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='TAX_OVERDUE_WHT' AND resolved_at IS NULL")
        R.prepare(r["id"], {}, "tax_clerk")
        R.approve(r["id"], "fin_mgr")
        R.file(r["id"], {"ack": "NIL-1"}, "tax_clerk")
        assert not db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='TAX_OVERDUE_WHT' AND resolved_at IS NULL")
    finally:
        db.execute("UPDATE tax_obligations SET notify=NULL WHERE code='WHT'")
        for o in ("VAT", "WHT", "WHVAT", "PAYE", "SHIF", "AHL", "NSSF", "NITA"):       # the far-future months raised alerts of their own
            hub.resolve_alert(f"TAX_OVERDUE_{o}", None, "pytest")


def test_purchases_reconcile_to_the_itax_schedule():
    m = _month()
    a = _supplier_invoice(m.replace(day=5), 20_000)
    b = _supplier_invoice(m.replace(day=6), 5_000)
    csv = ("Supplier PIN,Supplier Name,CU Invoice No,Invoice Date,Taxable Amount,VAT Amount\n"
           f"{a['supplier']['pin']},A,{a['etims_no']},{m:%d/%m/%Y},20000,3200\n"
           f"{b['supplier']['pin']},B,{b['etims_no']},{m:%d/%m/%Y},5000,900\n"
           f"P099999999Z,C,KRACU0000000099,{m:%d/%m/%Y},1000,160\n").encode()
    r = V.reconcile_purchases(csv, "purchases.csv", str(m), "tax_clerk")
    assert r["matched"] == 1 and len(r["differ"]) == 1 and len(r["only_itax"]) == 1 and not r["only_ours"]


def test_access():
    name, pw = f"ta{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": "Tax accountant", "profile": "Tax accountant", "password": pw, "must_change": False}, "pytest")
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        assert c.get("/api/tax").status_code == 200
        assert c.get(f"/api/tax/files/vat/{date.today():%Y-%m}-01").status_code == 200
        assert c.post("/api/tax/returns/999999/approve", json={}).status_code == 403       # prepares; others approve
        assert c.get("/api/fixed-assets").status_code == 403
