"""v4.14: the posting engine — idempotent events, versions that reverse, closed periods, balance and immutability; billing posts.

The engine tests post to a far-future month under source "pytest" with a unique id per run (posted lines can never be deleted,
so tests only ever add to the throwaway test database)."""
import secrets
from datetime import date

import psycopg
import pytest
from fastapi import HTTPException

from app import posting_sources as S
from app import db
from app.gl import posting as P

FAR = date(2099, 1, 1)


def _lines(amount, credit="P-9999"):
    return [{"account_no": "P-1200", "debit": amount, "credit": 0, "scheme": "CENTRAL", "zone": "CBD", "department": "WATER"},
            {"account_no": credit, "debit": 0, "credit": amount, "scheme": "CENTRAL", "zone": "CBD", "department": "WATER", "bill_type": "Test"}]


def _sid():
    return "t-" + secrets.token_hex(4)


def _net(sid, account):
    r = db.fetch_one("""SELECT coalesce(sum(l.debit - l.credit), 0) n FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                        WHERE p.source='pytest' AND p.source_id=%s AND l.account_no=%s""", (sid, account))
    return float(r["n"])


def test_same_version_posts_once():
    sid = _sid()
    a = P.post_event("pytest", sid, 1, "TEST", FAR, _lines(100), "pytest")
    b = P.post_event("pytest", sid, 1, "TEST", FAR, _lines(999), "pytest")
    assert not a["already"] and b["already"] and b["id"] == a["id"]
    assert _net(sid, "P-1200") == 100


def test_new_version_reverses_the_old():
    sid = _sid()
    v1 = P.post_event("pytest", sid, 1, "TEST", FAR, _lines(100), "pytest")
    v2 = P.post_event("pytest", sid, 2, "TEST", FAR, _lines(250), "pytest")
    assert v2["reversed"] and _net(sid, "P-1200") == 250 and _net(sid, "P-9999") == -250
    assert db.fetch_one("SELECT status FROM gl_postings WHERE id=%s", (v1["id"],))["status"] == "REVERSED"
    with pytest.raises(HTTPException) as e:
        P.post_event("pytest", sid, 0, "TEST", FAR, _lines(1), "pytest")              # older than the standing version
    assert e.value.status_code == 409


def test_unbalanced_and_heading_accounts_refused():
    bad = _lines(100)
    bad[1]["credit"] = 90
    with pytest.raises(HTTPException):
        P.post_event("pytest", _sid(), 1, "TEST", FAR, bad, "pytest")
    with pytest.raises(HTTPException) as e:
        P.post_event("pytest", _sid(), 1, "TEST", FAR, _lines(10, credit="1001000"), "pytest")   # a heading line
    assert "heading" in e.value.detail


def test_negative_amount_goes_to_the_other_side():
    sid = _sid()
    P.post_event("pytest", sid, 1, "TEST", FAR, _lines(-40), "pytest")          # a credit note
    assert _net(sid, "P-1200") == -40
    assert not db.fetch_one("""SELECT 1 FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                               WHERE p.source_id=%s AND (l.debit < 0 OR l.credit < 0)""", (sid,))


def test_closed_period_refuses_posting_and_replacing():
    sid, month = _sid(), date(2098, 6, 1)
    P.set_period(month, "OPEN", "pytest")
    P.post_event("pytest", sid, 1, "TEST", month, _lines(10), "pytest")
    P.set_period(month, "CLOSED", "pytest")
    try:
        with pytest.raises(HTTPException) as e:
            P.post_event("pytest", sid, 2, "TEST", month, _lines(20), "pytest")
        assert e.value.status_code == 409
        with pytest.raises(HTTPException):
            P.post_event("pytest", _sid(), 1, "TEST", month, _lines(5), "pytest")
    finally:
        P.set_period(month, "OPEN", "pytest")


def test_posted_lines_cannot_change():
    sid = _sid()
    r = P.post_event("pytest", sid, 1, "TEST", FAR, _lines(10), "pytest")
    for sql in ("UPDATE gl_posting_lines SET debit=debit+1 WHERE posting_id=%s", "DELETE FROM gl_posting_lines WHERE posting_id=%s",
                "DELETE FROM gl_postings WHERE id=%s", "UPDATE gl_postings SET total=1 WHERE id=%s"):
        with pytest.raises(psycopg.Error):
            db.execute(sql, (r["id"],))


def test_database_refuses_an_unbalanced_posting():
    with pytest.raises(psycopg.Error), db.connect() as c:
        pid = c.execute("""INSERT INTO gl_postings (source, source_id, version, event_type, period, posting_date, total)
                           VALUES ('pytest', %s, 1, 'TEST', %s, %s, 1) RETURNING id""", (_sid(), FAR, FAR)).fetchone()[0]
        c.execute("INSERT INTO gl_posting_lines (posting_id, line, account_no, debit) VALUES (%s, 1, 'P-1200', 1)", (pid,))


def test_reverse_needs_a_reason():
    sid = _sid()
    r = P.post_event("pytest", sid, 1, "TEST", FAR, _lines(10), "pytest")
    with pytest.raises(HTTPException):
        P.reverse(r["id"], "pytest", " ")
    P.reverse(r["id"], "pytest", "test reversal")
    assert _net(sid, "P-1200") == 0


def test_rules_resolve_most_specific_first():
    resolve, specific = P.resolver("BILLING")
    assert "10102120" in specific
    assert resolve("Water Bill", "COMMERCIAL/INDUSTRIAL", "10102120")["credit_account"] == "1001110"     # Keroche
    assert resolve("Water Bill", "WATER KIOSKS (prepaid )", None)["credit_account"] == "1001132"
    assert resolve("Water Bill", "BULK WATER ACCOUNT", None)["credit_account"] == "1001135"
    assert resolve("water bill", "RESIDENTIAL/DOMESTIC", None)["credit_account"] == "1001120"
    assert resolve("Deposit", "", None)["credit_account"] == "P-2300"
    assert resolve("Something new", "", None)["credit_account"] == "P-9999"


def test_billing_month_posts_balanced_and_matches_sales():
    m = db.fetch_one("SELECT max(period) p FROM sales")["p"]
    if not m:
        pytest.skip("no billing loaded")
    r = S.post_month("billing", m, "pytest")
    assert r["state"] in ("POSTED", "UP_TO_DATE")
    again = S.post_month("billing", m, "pytest")
    assert again["state"] == "UP_TO_DATE"
    billed = float(db.fetch_one("SELECT sum(amount) s FROM sales WHERE period=%s", (m,))["s"])
    std = P.standing("billing")[P.month_key(m)]
    assert abs(float(std["total"]) - billed) < 1 or billed < 0
    tb = P.trial_balance(m, m)
    assert abs(sum(float(x["net"]) for x in tb)) < 0.005


def test_billing_ties_to_business_central_where_mapped():
    """FY 2025/26 Business Central income is in the test data: the clean one-to-one accounts tie to the shilling."""
    if not db.fetch_one("SELECT 1 FROM gl_net WHERE fy=2025 LIMIT 1") or not db.fetch_one("SELECT 1 FROM sales WHERE period='2025-07-01' LIMIT 1"):
        pytest.skip("no FY 2025/26 data")
    S.post_pending("billing", "pytest", date(2025, 7, 1))
    rows = {r["account_no"]: r for r in P.compare_bc(2025)["rows"]}
    for acc in ("1001135", "1001140", "1001160", "1001171", "1001180", "1001240", "1001250", "1001260"):
        assert abs(float(rows[acc]["diff"])) < 1, acc


def test_seed_adds_only_missing_rules_and_respects_edits():
    P.seed_rules()
    assert P.seed_rules() == 0                                     # nothing missing the second time
    r = db.fetch_one("SELECT * FROM posting_rules WHERE event_type='BILLING' AND bill_type='Turn on fee' AND acc_no IS NULL")
    P.save_rule({**r, "credit_account": "P-9999", "active": False}, "pytest")    # finance changes and switches it off
    assert P.seed_rules() == 0
    assert db.fetch_one("SELECT count(*) n FROM posting_rules WHERE bill_type='Turn on fee'")["n"] == 1
    P.save_rule({**r}, "pytest")                                  # put it back for the other tests
