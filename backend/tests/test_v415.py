"""v4.15: receipts and adjustments post to the ledger through the same engine as billing."""
from datetime import date

import pytest
from fastapi import HTTPException

from app import db
from app import posting_sources as S
from app.gl import posting as P


def test_receipt_rules_route_by_channel():
    resolve, _ = P.resolver("RECEIPT")
    assert resolve("Water Bill", "RESIDENTIAL/DOMESTIC", None, "MPESA")["debit_account"] == "P-1110"
    assert resolve("Water Bill", "RESIDENTIAL/DOMESTIC", None, "BANK")["debit_account"] == "P-1120"
    assert resolve(None, None, None, None)["credit_account"] == "P-1200"
    adj, _ = P.resolver("ADJUSTMENT")
    assert adj(None, "GOVERNMENT", None, "CR")["credit_account"] == "1001282"


def test_unknown_source_refused():
    with pytest.raises(HTTPException) as e:
        S.post_month("payroll", date(2026, 1, 1), "pytest")
    assert e.value.status_code == 404


def test_receipts_month_posts_every_shilling():
    m = db.fetch_one("SELECT max(period) p FROM collections")["p"]
    if not m:
        pytest.skip("no receipts loaded")
    S.post_month("receipts", m, "pytest")
    assert S.post_month("receipts", m, "pytest")["state"] == "UP_TO_DATE"
    total = float(db.fetch_one("SELECT sum(amount) s FROM collections WHERE period=%s", (m,))["s"])
    mpesa = float(db.fetch_one(f"SELECT coalesce(sum(amount),0) s FROM collections WHERE period=%s AND reference ~ '{S.MPESA_RE}'", (m,))["s"])
    tb = {r["account_no"]: float(r["net"]) for r in P.trial_balance(m, m)}
    rows = db.fetch_all("""SELECT l.account_no, sum(l.debit - l.credit) net FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                           WHERE p.source='receipts' AND p.period=%s GROUP BY 1""", (m,))
    net = {r["account_no"]: float(r["net"]) for r in rows}       # a month may have no M-Pesa (or no bank) receipts at all
    mp, bank, recv = net.get("P-1110", 0.0), net.get("P-1120", 0.0), net.get("P-1200", 0.0)
    assert abs(mp - mpesa) < 0.01 and abs(mp + bank - total) < 0.01
    assert abs(recv + total) < 0.01
    assert abs(sum(tb.values())) < 0.01


def test_adjustments_tie_to_business_central_every_month():
    if not db.fetch_one("SELECT 1 FROM gl_net WHERE fy=2025 AND account_no='1001282' LIMIT 1"):
        pytest.skip("no FY 2025/26 Business Central data")
    S.post_pending("adjustments", "pytest", date(2025, 7, 1))
    row = next(r for r in P.compare_bc(2025, "adjustments")["rows"] if r["account_no"] == "1001282")
    for i in range(12):
        assert abs(float(row["erp"][i] or 0) - float(row["bc"][i] or 0)) < 1, f"month {i}"


def test_sources_list_and_status_shape():
    st = S.status("adjustments", date(2026, 1, 1))
    assert all({"period", "amount", "rows", "state", "suspense"} <= set(x) for x in st)
