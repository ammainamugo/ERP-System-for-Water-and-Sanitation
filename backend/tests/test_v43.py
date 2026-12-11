"""v4.3 Revenue Integrity Suite: pure rules (no database)."""
import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.cis import assurance as A
from app.cis import integrity as I

S = I.DEFAULTS


def test_masking():
    assert I.mask_name("JANE WANJIKU NJOROGE") == "J* W* N."
    assert I.mask_acc("10100276") == "10****76"


def test_levels_by_amount_and_escalation():
    assert [I.level_for(x, S["realloc_levels"]) for x in (1000, 50000, 50001, 600000)] == ["SUPERVISOR", "SUPERVISOR", "FINANCE", "FINANCE_AUDIT"]
    assert I.level_for(2_000_000, S["reversal_levels"]) == "MD"
    assert I._bump("SUPERVISOR") == "FINANCE" and I._bump("MD") == "MD"
    assert I.level_for(1000, S["refund_third_party_levels"]) == "FINANCE"     # a third-party refund never stops at the supervisor


def test_score_blocks_only_on_hard_rules():
    assert I._score([{"points": 40}, {"points": 35}, {"points": 30}]) == 99
    assert I._score([{"points": 100}, {"points": 5}]) == 100
    assert I._score([]) == 0


def test_every_reason_has_kind_label_and_evidence():
    for code, (kind, label, ev) in I.REASONS.items():
        assert re.match(r"^(RA|RV|RF|DA)-\d\d$", code) and kind and label and ev


def test_policy_validation():
    with pytest.raises(HTTPException):
        I.check_settings({"realloc_levels": [[500000, "FINANCE"], [50000, "SUPERVISOR"], [None, "MD"]]})
    with pytest.raises(HTTPException):
        I.check_settings({"reversal_levels": [[50000, "SUPERVISOR"], [100000, "BOSS"]]})
    with pytest.raises(HTTPException):
        I.check_settings({"cooling_hours": 2})
    I.check_settings({k: S[k] for k in ("realloc_levels", "reversal_levels", "refund_levels", "refund_third_party_levels", "cooling_hours")})


def test_segregation_of_duties_rules():
    assert A.sod_conflicts({"refunds": ["view", "add", "approve"]})
    assert A.sod_conflicts({"admin": ["view", "add", "edit"], "payments": ["view", "approve"]})
    assert A.sod_conflicts({"payments": ["view", "add"], "revenue_l2": ["view", "approve"]})
    assert not A.sod_conflicts({"payments": ["view", "add"], "refunds": ["view", "add"]})
    assert not A.sod_conflicts({"integrity": ["view", "approve"], "payments": ["view"]})


def test_statement_columns_are_recognised():
    mpesa = ["Receipt No.", "Completion Time", "Details", "Transaction Status", "Paid In", "Withdrawn", "Balance", "Other Party Info", "A/C No."]
    assert A._pick(mpesa, "txn") == 0 and A._pick(mpesa, "amount") == 4 and A._pick(mpesa, "ref") == 8 and A._pick(mpesa, "phone") == 7
    bank = ["Value Date", "Bank Reference", "Narrative", "Credit", "Debit"]
    assert A._pick(bank, "txn") == 1 and A._pick(bank, "amount") == 3
    assert A._when("2026-12-03 10:15:00").hour == 10 and A._when("03/12/2026").day == 3


def test_red_flag_catalogue_covers_the_blueprint_core():
    for r in ("R01", "R04", "R11", "R12", "R13", "R14", "R15", "R16", "R17", "R19", "R25", "R39", "R40"):
        assert r in I.RULES


def test_billing_reads_crm_only_through_crm_api():
    for f in ("integrity.py", "assurance.py"):
        src = (Path(__file__).resolve().parents[1] / "app" / "cis" / f).read_text()
        assert not re.search(r"\bcrm\.(ticket|category|outage|task)\b", src), f


def test_money_tables_are_protected_in_the_schema():
    sql = (Path(__file__).resolve().parents[1] / "app" / "schema.sql").read_text()
    assert "CREATE TRIGGER tg_payment_guard BEFORE UPDATE OR DELETE ON cis_payments" in sql
    assert "CREATE TRIGGER tg_receipt_chain BEFORE INSERT ON cis_payments" in sql
    assert "tg_no_delete_refunds" in sql and "tg_no_delete_invoices" in sql
