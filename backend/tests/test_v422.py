"""v4.22: cash and bank.

Roadmap acceptance tests: the same statement imported twice creates no duplicates; a matched receipt cannot be matched again; a
reconciliation shows zero difference or lists every item. Also: MT940 / camt.053 / CSV read the same; automatic matching only
takes a clear best; exceptions are explained (charges, suspense, customers) and posted; a signed-off reconciliation locks its
matches and is filed; transfers, petty cash and imprests keep the two-person rule; bank API lines are never doubled; the
13-week forecast; access (cash office vs my imprests)."""
import base64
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
from app.cash import accounts as A, banks, book as B, forecast as F, imprest as I, matching as M  # noqa: E402
from app.cash import petty as PC, recon as R, statements as ST, transfers as T  # noqa: E402
from app.cash.api import SAMPLES  # noqa: E402
from app.dms import core as dms  # noqa: E402
from app.gl import coa  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.hub import core as hub  # noqa: E402
from app.main import app  # noqa: E402

auth.seed()                       # the built-in profiles pick up the new modules (cash, imprest), as at start-up
TODAY = date.today()
MADE: list[int] = []


@pytest.fixture(autouse=True)
def cleanup():
    yield
    for aid in MADE:
        db.execute("UPDATE cash_accounts SET active=FALSE, receipts_channel=NULL, connector=NULL WHERE id=%s", (aid,))
    MADE.clear()
    db.execute("DELETE FROM hub_connectors WHERE key='bank_sim'")
    db.execute("DELETE FROM cash_settings")


def _gl(cls="ASSET") -> str:
    no = f"T{secrets.token_hex(4).upper()}"
    coa.add_account({"account_no": no, "name": f"pytest {cls.lower()} {no}", "class": cls, "kind": "POSTING"}, "pytest")
    return no


def _acc(kind="BANK", **kw) -> dict:
    a = A.save({"code": f"T-{secrets.token_hex(3).upper()}", "name": "pytest account", "kind": kind, "gl_account_no": kw.pop("gl", None) or _gl(),
                "account_no": kw.pop("account_no", f"01{secrets.randbelow(10**8):08d}"), "opening_balance": kw.pop("opening", 100000),
                "opening_date": kw.pop("opening_date", TODAY - timedelta(days=40)), **kw}, "pytest")
    MADE.append(a["id"])
    return a


def _mt940(acct: str, lines: list[tuple], opening: float, d0: date) -> bytes:
    out = [":20:STMT" + secrets.token_hex(3), f":25:{acct}", ":28C:1/1", f":60F:C{d0:%y%m%d}KES{opening:.2f}".replace(".", ",")]
    bal = opening
    for d, amt, ref, text in lines:
        out.append(f":61:{d:%y%m%d}{d:%m%d}{'C' if amt > 0 else 'D'}{abs(amt):.2f}".replace(".", ",") + f"NTRFNONREF//{ref}")
        out.append(f":86:{text}")
        bal += amt
    out.append(f":62F:C{lines[-1][0]:%y%m%d}KES{bal:.2f}".replace(".", ","))
    return ("\n".join(out) + "\n-").encode()


def _user(profile: str) -> tuple[str, str]:
    name, pw = f"pc{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
    return name, pw


def _client(name, pw) -> TestClient:
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
    return c


# ------------------------------------------------------------------------------------------------ readers
def test_mt940_camt_and_csv_read_the_same():
    m = ST.read(SAMPLES["mt940"][2].encode(), "s.sta")
    c = ST.read(SAMPLES["camt"][2].encode(), "s.xml")
    v = ST.read(SAMPLES["csv"][2].encode(), "s.csv")
    assert (m["format"], c["format"]) == ("MT940", "CAMT053") and v["format"] in ("GENERIC", "KCB")
    for p in (m, c, v):
        assert [x["amount"] for x in p["lines"]] == [2500.0, -150.0]
        assert p["lines"][0]["date"] == date(2026, 1, 2)
    assert m["opening"] == c["opening"] == 100000 and m["closing"] == c["closing"] == 102350
    assert m["account"] == c["account"] == "0123456789"
    assert c["lines"][0]["payer"] == "JANE WANJIKU" and "JANE WANJIKU" in m["lines"][0]["payer"]
    assert c["lines"][0]["ref"] == m["lines"][0]["ref"] == "FT26002001"


def test_the_revenue_reconciliation_still_reads_bank_exports():
    from app.cis import recon
    p = recon.parse(SAMPLES["csv"][2].encode(), "s.csv")
    assert [x["credit"] for x in p["lines"]] == [2500.0, 0.0] and p["lines"][1]["debit"] == 150.0


# ------------------------------------------------------------------------------------------------ acceptance: no duplicates
def test_same_statement_twice_creates_no_duplicates():
    a = _acc()
    d = TODAY - timedelta(days=10)
    f = _mt940(a["account_no"], [(d, 5000, "FT1", "DEPOSIT A"), (d, 5000, "FT1", "DEPOSIT A"), (d + timedelta(days=1), -300, "CHG1", "LEDGER FEE")],
               100000, d)
    r = ST.import_file(a["id"], f, "a.sta", "pytest")
    assert r["new_lines"] == 3 and r["warnings"] == []           # two identical lines in one statement are both kept
    with pytest.raises(HTTPException) as e:
        ST.import_file(a["id"], f, "a-again.sta", "pytest")
    assert e.value.status_code == 409
    # an overlapping statement (re-downloaded with one more day) adds only the new line
    f2 = _mt940(a["account_no"], [(d, 5000, "FT1", "DEPOSIT A"), (d, 5000, "FT1", "DEPOSIT A"), (d + timedelta(days=1), -300, "CHG1", "LEDGER FEE"),
                                  (d + timedelta(days=2), 1200, "FT2", "DEPOSIT B")], 100000, d)
    r2 = ST.import_file(a["id"], f2, "b.sta", "pytest")
    assert (r2["new_lines"], r2["duplicates"]) == (1, 3)
    assert db.fetch_one("SELECT count(*) n FROM cash_lines WHERE account_id=%s", (a["id"],))["n"] == 4
    assert A.statement_balance(a["id"])["balance"] == Decimal("110900.00")
    assert A.statement_balance(a["id"])["gap"] in (None, 0)


def test_wrong_account_and_continuity_warnings():
    a = _acc()
    d = TODAY - timedelta(days=12)
    with pytest.raises(HTTPException) as e:
        ST.import_file(a["id"], _mt940("99999999999", [(d, 100, "X1", "X")], 100000, d), "x.sta", "pytest")
    assert "not " + a["code"] in e.value.detail
    ST.import_file(a["id"], _mt940(a["account_no"], [(d, 100, "X1", "X")], 100000, d), "1.sta", "pytest")
    r = ST.import_file(a["id"], _mt940(a["account_no"], [(d + timedelta(days=3), 50, "X2", "Y")], 100500, d + timedelta(days=3)), "2.sta", "pytest")
    assert any("missing" in w for w in r["warnings"])        # opens at 100,500 but 100,100 is held: a statement is missing


# ------------------------------------------------------------------------------------------------ acceptance: no double matching
def test_auto_match_takes_only_a_clear_best_and_never_matches_twice():
    a = _acc()
    d = TODAY - timedelta(days=5)
    e1 = B.insert(a["id"], d, 7000, "OTHER_IN", "MANUAL", "e1", "pytest", ref="EFT778812", counterparty="ACME LTD")
    e2 = B.insert(a["id"], d, 900, "OTHER_IN", "MANUAL", "e2", "pytest")
    e3 = B.insert(a["id"], d, 900, "OTHER_IN", "MANUAL", "e3", "pytest")
    r = ST.import_file(a["id"], _mt940(a["account_no"], [(d, 7000, "EFT778812", "ACME LTD PAYMENT"), (d, 900, "N1", "CASH DEPOSIT")], 100000, d),
                       "m.sta", "pytest")
    assert r["matched"] == 1                                  # the 900 has two equal candidates: a person decides
    l1 = db.fetch_one("SELECT * FROM cash_lines WHERE account_id=%s AND ref='EFT778812'", (a["id"],))
    l2 = db.fetch_one("SELECT * FROM cash_lines WHERE account_id=%s AND ref='N1'", (a["id"],))
    assert l1["status"] == "MATCHED" and B.entry(e1["id"])["matched"]
    g = db.fetch_one("SELECT method, score FROM cash_matches WHERE line_id=%s", (l1["id"],))
    assert g["method"] == "AUTO" and g["score"] >= 90
    ex = M.exceptions(a["id"])
    c = next(x for x in ex["lines"] if x["id"] == l2["id"])["candidates"]
    assert {x["entry_id"] for x in c} == {e2["id"], e3["id"]}
    M.match(a["id"], [l2["id"]], [e2["id"]], "pytest")
    for lines, ents in (([l2["id"]], [e3["id"]]), ([l1["id"]], [e3["id"]])):
        with pytest.raises(HTTPException) as e:                # a matched line is never matched again
            M.match(a["id"], lines, ents, "pytest")
        assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:                    # nor a matched entry
        M.match(a["id"], [], [e1["id"]], "pytest")
    assert e.value.status_code == 400
    with pytest.raises(Exception) as e:                        # the database refuses a second live pair too
        db.execute("INSERT INTO cash_matches (account_id, grp, line_id, entry_id, method, matched_by) VALUES (%s, 1, %s, %s, 'MANUAL', 'x')",
                   (a["id"], l2["id"], e2["id"]))
    assert "ux_cash_match_pair" in str(e.value)


def test_one_deposit_of_many_receipts_and_exact_totals():
    a = _acc()
    d = TODAY - timedelta(days=4)
    es = [B.insert(a["id"], d, amt, "OTHER_IN", "MANUAL", f"g{i}", "pytest") for i, amt in enumerate((1000, 2500, 650))]
    ST.import_file(a["id"], _mt940(a["account_no"], [(d, 4150, "DEP1", "CASH DEPOSIT BRANCH")], 100000, d), "g.sta", "pytest")
    line = db.fetch_one("SELECT * FROM cash_lines WHERE account_id=%s", (a["id"],))
    grp = next(x for x in M.exceptions(a["id"])["lines"] if x["id"] == line["id"])["groups"]
    assert grp and set(grp[0]["entries"]) == {e["id"] for e in es}
    with pytest.raises(HTTPException) as e:
        M.match(a["id"], [line["id"]], [es[0]["id"], es[1]["id"]], "pytest")
    assert "exact" in e.value.detail
    g = M.match(a["id"], [line["id"]], [x["id"] for x in es], "pytest")
    assert len(g["entries"]) == 3
    M.undo(g["grp"], "pytest", "wrong day")
    assert db.fetch_one("SELECT status FROM cash_lines WHERE id=%s", (line["id"],))["status"] == "UNMATCHED"


# ------------------------------------------------------------------------------------------------ exceptions
def test_exceptions_charge_interest_suspense_and_clearing():
    a = _acc()
    d = TODAY - timedelta(days=3)
    ST.import_file(a["id"], _mt940(a["account_no"], [(d, -250, "C1", "LEDGER FEE"), (d, 75, "I1", "CREDIT INTEREST"), (d, 3300, "U1", "UNKNOWN DEPOSIT")],
                                   100000, d), "x.sta", "pytest")
    ls = {l["ref"]: l for l in M.exceptions(a["id"])["lines"]}
    assert ls["C1"]["hint"] == "CHARGE" and ls["I1"]["hint"] == "INTEREST"
    M.resolve(ls["C1"]["id"], {"action": "CHARGE"}, "pytest")
    M.resolve(ls["I1"]["id"], {"action": "INTEREST"}, "pytest")
    with pytest.raises(HTTPException):
        M.resolve(ls["C1"]["id"], {"action": "CHARGE"}, "pytest")        # explained once
    s = M.resolve(ls["U1"]["id"], {"action": "SUSPENSE"}, "pytest")
    sus = s["entry"]
    assert sus["gl_account_no"] == "P-2390"
    p = P.posting(sus["posting_id"])
    assert {(l["account_no"], float(l["debit"]), float(l["credit"])) for l in p["lines"]} == {(a["gl_account_no"], 3300, 0), ("P-2390", 0, 3300)}
    assert A.book_balance(a["id"]) == A.statement_balance(a["id"])["balance"] == Decimal("103125.00")
    other = _gl("INCOME")
    B.clear_suspense(sus["id"], {"gl_account_no": other, "note": "grant from county"}, "pytest")
    with pytest.raises(HTTPException) as e:
        B.clear_suspense(sus["id"], {"gl_account_no": other}, "pytest")
    assert e.value.status_code == 409
    assert P.account_balance("P-2390") is not None and P.account_balance(other) <= Decimal("-3300")
    with pytest.raises(HTTPException) as e:                    # matched entries are not reversed
        B.reverse(sus["id"], "pytest", "oops")
    assert e.value.status_code == 409


def test_customer_receipts_flow_into_the_cash_book_and_match():
    acc = db.fetch_one("SELECT acc_no FROM cis_accounts WHERE status='ON' ORDER BY acc_no LIMIT 1")["acc_no"]
    from app.cis import integrity
    db.execute("UPDATE cash_accounts SET active=FALSE WHERE receipts_channel='MPESA' OR gl_account_no='P-1110'")
    a = _acc("MPESA_PAYBILL", gl="P-1110", receipts_channel="MPESA", account_no=None)
    code = "T" + secrets.token_hex(5).upper()[:8] + "9"
    res = integrity.ingest("MPESA", code, 1234, None, "JOHN DOE", acc, None, {"pytest": True})
    assert res["status"] == "POSTED"
    d = TODAY
    csv = f"Receipt No.,Completion Time,Details,Paid In,Withdrawn,Balance\n{code},{d:%d/%m/%Y} 10:00:00,Pay Bill from 2547******12 - JOHN DOE Acc. {acc},1234,,\n"
    r = ST.import_file(a["id"], csv.encode(), "mpesa.csv", "pytest")
    assert r["matched"] == 1
    e = db.fetch_one("SELECT * FROM cash_book WHERE account_id=%s AND source='CIS_RECEIPT' AND upper(source_ref)=%s", (a["id"], code))
    assert e and e["matched"] and e["posting_id"] is None          # the customer system posts its own receipts
    # money on the statement that is a customer's: receipted from here, then matched
    code2 = "T" + secrets.token_hex(5).upper()[:8] + "8"
    csv2 = f"Receipt No.,Completion Time,Details,Paid In,Withdrawn,Balance\n{code2},{d:%d/%m/%Y} 11:00:00,Pay Bill from JANE - Acc. WRONG,800,,\n"
    ST.import_file(a["id"], csv2.encode(), "mpesa2.csv", "pytest")
    line = db.fetch_one("SELECT * FROM cash_lines WHERE account_id=%s AND ref=%s", (a["id"], code2))
    with pytest.raises(HTTPException):
        M.resolve(line["id"], {"action": "CUSTOMER", "acc_no": "NO-SUCH-ACC"}, "pytest")
    assert not db.fetch_one("SELECT 1 FROM cis_payment_inbox WHERE channel_txn=%s", (code2,))   # nothing left behind in the customer system
    out = M.resolve(line["id"], {"action": "CUSTOMER", "acc_no": acc}, "pytest")
    assert out["receipt_no"] and out.get("grp")
    assert db.fetch_one("SELECT status FROM cash_lines WHERE id=%s", (line["id"],))["status"] == "MATCHED"


# ------------------------------------------------------------------------------------------------ acceptance: the reconciliation
def test_reconciliation_shows_zero_difference_or_lists_every_item():
    a = _acc()
    d = TODAY - timedelta(days=6)
    B.insert(a["id"], d, 2000, "OTHER_IN", "MANUAL", "r1", "pytest", ref="REF000111")
    B.insert(a["id"], d + timedelta(days=1), 450, "OTHER_IN", "MANUAL", "r2", "pytest", ref="DEPOSIT-IN-TRANSIT")
    B.insert(a["id"], d + timedelta(days=1), -1200, "OTHER_OUT", "MANUAL", "r3", "pytest", ref="CHQ000123")
    ST.import_file(a["id"], _mt940(a["account_no"], [(d, 2000, "REF000111", "PAYMENT"), (d + timedelta(days=2), -80, "FEE9", "SMS ALERT FEE"),
                                                     (d + timedelta(days=2), 500, "UNK9", "UNKNOWN")], 100000, d), "r.sta", "pytest")
    st = R.statement(a["id"], TODAY)
    assert st["difference"] == 0
    assert st["statement_balance"] == Decimal("102420.00") and st["book_balance"] == Decimal("101250.00")
    assert {e["ref"] for e in st["open_entries"]} == {"DEPOSIT-IN-TRANSIT", "CHQ000123"}
    assert {l["ref"] for l in st["open_lines"]} == {"FEE9", "UNK9"}
    assert st["deposits_in_transit"] == 450 and st["unpresented"] == -1200 and st["lines_in"] == 500 and st["lines_out"] == -80
    # an item matched only after the date stays on the list at that date
    as_at = d + timedelta(days=1)
    assert R.statement(a["id"], as_at)["difference"] == 0
    rec = R.submit(a["id"], TODAY, None, "prep1")
    with pytest.raises(HTTPException) as e:
        R.approve(rec["id"], "PREP1")                          # the preparer never signs off
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        R.submit(a["id"], TODAY, None, "prep1")                 # one waiting at a time
    done = R.approve(rec["id"], "boss1")
    assert done["status"] == "APPROVED" and done["documents"] == 1
    assert dms.for_record("CASH_RECON", str(rec["id"]))[0]["locked"]
    grp = db.fetch_one("SELECT grp FROM cash_matches WHERE account_id=%s AND undone_at IS NULL LIMIT 1", (a["id"],))["grp"]
    with pytest.raises(HTTPException) as e:
        M.undo(grp, "pytest", "change of mind")
    assert e.value.status_code == 409 and "signed off" in e.value.detail
    assert R.render(rec["id"])[:4] == b"%PDF"


def test_a_difference_must_be_explained_and_a_stale_reconciliation_is_refused():
    a = _acc(opening=5000)
    d = TODAY - timedelta(days=3)
    db.execute("UPDATE cash_accounts SET opening_balance=5000 WHERE id=%s", (a["id"],))
    ST.import_file(a["id"], _mt940(a["account_no"], [(d, 100, "A1", "X")], 5000, d), "d.sta", "pytest")
    rec = R.submit(a["id"], TODAY - timedelta(days=1), None, "prep2")
    B.insert(a["id"], d, 100, "OTHER_IN", "MANUAL", "late", "pytest", ref="A1")   # the book changed after it was prepared
    with pytest.raises(HTTPException) as e:
        R.approve(rec["id"], "boss2")
    assert e.value.status_code == 409
    R.reject(rec["id"], "boss2", "prepare again")
    db.execute("UPDATE cash_accounts SET statement_opening=6000 WHERE id=%s", (a["id"],))    # the bank held 1,000 more at go-live
    st = R.statement(a["id"], TODAY)
    assert st["difference"] == -1000
    with pytest.raises(HTTPException) as e:
        R.submit(a["id"], TODAY, "", "prep2")
    assert "unexplained difference" in e.value.detail
    assert R.submit(a["id"], TODAY, "Cheque 0041 outstanding at go-live, to be entered", "prep2")["difference"] == -1000


# ------------------------------------------------------------------------------------------------ transfers, petty cash, imprests
def test_transfer_needs_a_second_person_and_posts_both_sides():
    f, t = _acc(), _acc()
    tr = T.request({"from_account": f["id"], "to_account": t["id"], "amount": 25000, "reason": "sweep to the operations account"}, "ann")
    with pytest.raises(HTTPException) as e:
        T.approve(tr["id"], "Ann")
    assert e.value.status_code == 403
    done = T.approve(tr["id"], "ben")
    assert done["status"] == "DONE" and done["posting_id"]
    assert A.book_balance(f["id"]) == Decimal("75000.00") and A.book_balance(t["id"]) == Decimal("125000.00")
    p = P.posting(done["posting_id"])
    assert {(l["account_no"], float(l["debit"]), float(l["credit"])) for l in p["lines"]} == {(t["gl_account_no"], 25000, 0), (f["gl_account_no"], 0, 25000)}
    with pytest.raises(HTTPException):
        T.approve(tr["id"], "cat")


def test_petty_cash_limits_receipts_custodian_and_top_up():
    bank = _acc()
    box = _acc("PETTY_CASH", custodian="kim", float_limit=20000, expense_limit=5000, opening=20000)
    exp = _gl("EXPENSE")
    with pytest.raises(HTTPException) as e:
        PC.submit({"account_id": box["id"], "payee": "Fuel station", "lines": [{"account_no": exp, "amount": 6000}]}, "kim")
    assert "at most" in e.value.detail
    v = PC.submit({"account_id": box["id"], "payee": "Stationery shop", "lines": [{"account_no": exp, "amount": 1800, "memo": "toner"}]}, "kim")
    with pytest.raises(HTTPException) as e:
        PC.approve(v["id"], "lee")
    assert "receipt" in e.value.detail
    dms.add(b"%PDF-1.4 receipt " + secrets.token_bytes(8), "receipt.pdf", "EXPENSE_RECEIPT", "kim", links=[("CASH_PETTY", v["voucher_no"])])
    with pytest.raises(HTTPException) as e:
        PC.approve(v["id"], "kim")                               # the custodian raised it (and keeps the box)
    assert e.value.status_code == 403
    v2 = PC.submit({"account_id": box["id"], "payee": "Courier", "lines": [{"account_no": exp, "amount": 200}]}, "lee")
    dms.add(b"%PDF-1.4 courier " + secrets.token_bytes(8), "c.pdf", "EXPENSE_RECEIPT", "lee", links=[("CASH_PETTY", v2["voucher_no"])])
    with pytest.raises(HTTPException) as e:
        PC.approve(v2["id"], "KIM")                              # the custodian never approves
    assert e.value.status_code == 403
    paid = PC.approve(v["id"], "lee")
    assert paid["status"] == "PAID" and A.book_balance(box["id"]) == Decimal("18200.00")
    assert dms.for_record("CASH_PETTY", v["voucher_no"])[0]["locked"]
    tr = PC.top_up(box["id"], bank["id"], "kim")
    assert Decimal(str(tr["amount"])) == Decimal("1800.00")
    with pytest.raises(HTTPException):
        PC.top_up(box["id"], bank["id"], "kim")                  # one waiting at a time
    T.approve(tr["id"], "lee")
    assert A.book_balance(box["id"]) == Decimal("20000.00")
    cnt = R.count(box["id"], {"notes": {"1000": 19, "500": 1, "coins": 450}, "witness": "lee"}, "kim")
    assert cnt["total"] == Decimal("19950") and cnt["difference"] == Decimal("-50.00")
    assert R.statement(box["id"])["difference"] == Decimal("-50.00")


def test_imprest_one_at_a_time_two_people_and_a_balanced_surrender():
    bank = _acc()
    exp = _gl("EXPENSE")
    holder = f"hold{secrets.token_hex(2)}"
    i = I.request({"purpose": "Field trip to Kiambu treatment works, 3 days", "amount": 15000, "due_on": str(TODAY + timedelta(days=7))}, holder)
    with pytest.raises(HTTPException) as e:
        I.request({"purpose": "Another workshop somewhere far", "amount": 1000, "due_on": str(TODAY + timedelta(days=7))}, holder)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException):
        I.approve(i["id"], holder.upper())
    I.approve(i["id"], "mgr")
    with pytest.raises(HTTPException) as e:
        I.issue(i["id"], {"paid_from": bank["id"]}, holder)
    assert e.value.status_code == 403
    I.issue(i["id"], {"paid_from": bank["id"]}, "cashier")
    imp_before = P.account_balance("P-1250")
    with pytest.raises(HTTPException):
        I.surrender(i["id"], {"lines": [{"account_no": exp, "amount": 12000}], "cash_returned": 2000}, holder)     # 14,000 ≠ 15,000
    with pytest.raises(HTTPException) as e:
        I.surrender(i["id"], {"lines": [{"account_no": exp, "amount": 12000}], "cash_returned": 3000}, holder)
    assert "receipts" in e.value.detail
    dms.add(b"%PDF-1.4 hotel " + secrets.token_bytes(8), "hotel.pdf", "EXPENSE_RECEIPT", holder, links=[("CASH_IMPREST", i["imprest_no"])])
    I.surrender(i["id"], {"lines": [{"account_no": exp, "amount": 12000, "memo": "hotel and meals"}], "cash_returned": 3000}, holder)
    with pytest.raises(HTTPException):
        I.accept(i["id"], holder)
    done = I.accept(i["id"], "mgr2")
    assert done["status"] == "CLOSED"
    assert P.account_balance("P-1250") == imp_before - Decimal("15000.00")
    assert A.book_balance(bank["id"]) == Decimal("88000.00")          # 100,000 − 15,000 issued + 3,000 returned
    assert I.request({"purpose": "Next trip to the Thika intake works", "amount": 500, "due_on": str(TODAY + timedelta(days=3))}, holder)["status"] == "REQUESTED"
    db.execute("UPDATE cash_imprests SET status='CANCELLED' WHERE lower(holder)=lower(%s) AND status='REQUESTED'", (holder,))


# ------------------------------------------------------------------------------------------------ bank APIs and the forecast
def test_bank_api_lines_through_the_hub_are_never_doubled():
    a = _acc(connector="bank_sim")
    hub.configure("bank_sim", {"enabled": True, "mode": "SIMULATOR"}, "pytest")
    d = TODAY - timedelta(days=2)
    banks.SIM_LINES[a["account_no"]] = [{"date": str(d), "amount": 900, "ref": "API1", "details": "RTGS IN"},
                                        {"date": str(d), "amount": -45, "ref": "API2", "details": "CHARGES"}]
    r = banks.pull(a["id"], "pytest", d - timedelta(days=1), TODAY)
    assert r["new_lines"] == 2
    banks.SIM_LINES[a["account_no"]].append({"date": str(TODAY - timedelta(days=1)), "amount": 60, "ref": "API3", "details": "INTEREST"})
    r2 = banks.pull(a["id"], "pytest", d - timedelta(days=1), TODAY)
    assert (r2["new_lines"], r2["duplicates"]) == (1, 2)
    hub.configure("bank_sim", {"settings": {"simulate_down": True}}, "pytest")
    assert "error" in banks.pull(a["id"], "pytest", d, TODAY)


def test_thirteen_week_forecast():
    a = _acc(opening=50000)
    tag = secrets.token_hex(3)
    ids = [F.save_item({"label": f"Payroll {tag}", "direction": "OUT", "amount": 30000, "schedule": "MONTHLY", "on_date": str(TODAY.replace(day=25)),
                        "category": "PAYROLL"}, "pytest")["id"],
           F.save_item({"label": f"Grant {tag}", "direction": "IN", "amount": 10000, "schedule": "ONCE", "on_date": str(TODAY + timedelta(days=14)),
                        "category": "OTHER"}, "pytest")["id"],
           F.save_item({"label": f"Fuel {tag}", "direction": "OUT", "amount": 1000, "schedule": "WEEKLY", "on_date": str(TODAY), "category": "OTHER"}, "pytest")["id"]]
    try:
        f = F.forecast(13)
        assert len(f["weeks"]) == 13 and f["weeks"][0]["opening"] == f["opening"]
        assert all(abs(w["opening"] + w["net"] - w["closing"]) < 0.01 for w in f["weeks"])
        assert all(f["weeks"][k]["closing"] == f["weeks"][k + 1]["opening"] for k in range(12))
        mine = lambda label: [x for w in f["weeks"] for x in w["items"] if x["label"] == label]   # noqa: E731  (other items may exist)
        assert len(mine(f"Payroll {tag}")) in (2, 3, 4) and all(x["amount"] == -30000 for x in mine(f"Payroll {tag}"))  # once a month
        assert sum(x["amount"] for x in mine(f"Grant {tag}")) == 10000
        assert len(mine(f"Fuel {tag}")) in (12, 13) and {(x["date"] - TODAY).days % 7 for x in mine(f"Fuel {tag}")} == {0}
        stress = F.forecast(13, collections_pct=50)
        base_in = sum(w["in"].get("COLLECTIONS", 0) for w in f["weeks"])
        assert abs(sum(w["in"].get("COLLECTIONS", 0) for w in stress["weeks"]) - base_in / 2) < 1
        assert f["lowest"]["closing"] == min(w["closing"] for w in f["weeks"]) and not f["errors"]
    finally:
        for i in ids:
            F.delete_item(i)
    assert a


# ------------------------------------------------------------------------------------------------ access and the inbox
def test_cash_office_and_my_imprests_access():
    clerk, pw = _user("Customer service")
    c = _client(clerk, pw)
    assert c.get("/api/cash/accounts").status_code == 403
    assert c.get("/api/cash/my/imprests").status_code == 200
    r = c.post("/api/cash/my/imprests", json={"purpose": "Customer outreach in Ruiru for two days", "amount": 2500,
                                               "due_on": str(TODAY + timedelta(days=5))})
    assert r.status_code == 200 and r.json()["holder"] == clerk
    iid = r.json()["id"]
    assert c.post(f"/api/cash/imprests/{iid}/approve", json={}).status_code == 403
    tre, pw2 = _user("Treasury / cash office")
    c2 = _client(tre, pw2)
    assert c2.get("/api/cash").status_code == 200
    assert c2.get(f"/api/cash/my/imprests/{iid}").status_code == 404          # someone else's imprest
    assert c2.post(f"/api/cash/imprests/{iid}/approve", json={}).status_code == 403   # the cash office asks; finance approves
    fm, pw3 = _user("Finance manager")
    c3 = _client(fm, pw3)
    inbox = c3.get("/api/approvals/inbox").json()
    assert any(x["key"] == "imprest" and x["ref"] == r.json()["imprest_no"] for x in inbox["items"])
    assert c3.post(f"/api/cash/imprests/{iid}/approve", json={}).json()["status"] == "APPROVED"
    assert c.post(f"/api/cash/my/imprests/{iid}/cancel").json()["status"] == "CANCELLED"
    assert c2.get("/api/cash/template?format=mt940").status_code == 200
