"""v4.5 one ledger and statement reconciliation: pure rules (no database)."""
import io

import pandas as pd

from app.cis import ledger as L
from app.cis import recon as R
from app.ingest import loaders


def test_data_templates_are_recognised_by_the_loader():
    for kind in ("sales", "collections", "adjustments", "listing"):
        data, name = L.template(kind)
        df = pd.read_excel(io.BytesIO(data), sheet_name="Data")
        cols = [str(c).strip().upper() for c in df.columns]
        assert loaders.detect(cols) == kind, (kind, cols)


def test_statement_templates_parse():
    for ch, fmt in (("MPESA", "MPESA_PORTAL"), ("BANK", "TEMPLATE_BANK")):
        p = R.parse(*R.template(ch))
        assert p["format"] == fmt and len(p["lines"]) >= 3


def _csv(text: str) -> dict:
    return R.parse(text.encode(), "s.csv")


def test_finacle_bank_export_with_title_rows():
    p = _csv("EQUITY BANK STATEMENT\nAccount: 0123\n\nTran Date,Value Date,Tran Particulars,Instrument Id,Debit,Credit,Balance\n"
             "07-05-2025,07-05-2025,AGENCY DEP 10100276 JANE,FT1,,\"2,500.00\",\"2,501.73\"\n"
             "08-05-2025,08-05-2025,LEDGER FEE,CH1,28.51,,\"2,473.22\"\n")
    assert p["format"] == "FINACLE"
    a, b = p["lines"]
    assert a["credit"] == 2500 and a["date"].isoformat() == "2025-05-07" and b["debit"] == 28.51
    assert R._classify(a, "BANK") is None and R._classify(b, "BANK") == "debit / charge"


def test_kcb_money_in_and_signed_amounts():
    p = _csv("TXN DATE,DESCRIPTION,VALUE DATE,MONEY OUT,MONEY IN,LEDGER BALANCE\n20 JUL 2023,DEPOSIT 10102128,20 JUL 2023,,1000.00,5000\n")
    assert p["format"] == "KCB" and p["lines"][0]["credit"] == 1000
    p = _csv("Date,Reference,Narrative,Amount\n2026-11-02,X1,EFT 10100276,1500\n2026-11-02,X2,CHARGES,-35\n")
    assert p["format"] == "SIGNED_AMOUNT" and p["lines"][0]["credit"] == 1500 and p["lines"][1]["debit"] == 35


def test_settlements_and_failed_lines_are_not_customer_money():
    base = {"credit": 100.0, "status": "COMPLETED", "reason": "", "details": ""}
    assert R._classify({**base, "details": "Organization Settlement to bank"}, "MPESA")
    assert R._classify({**base, "details": "MPESA C2B SETTLEMENT PAYBILL 641771"}, "BANK").startswith("M-Pesa settlement")
    assert R._classify({**base, "status": "FAILED"}, "MPESA")
    assert R._classify({**base, "details": "Pay Bill from 2547 - JANE Acc. 10100276"}, "MPESA") is None


def test_mpesa_codes_found_in_narratives():
    assert R.MPESA_CODE.findall("MPESA REF: RI67453U55 5585456712") == ["RI67453U55"]
    assert R.MPESA_CODE.findall("PAYMENT FOR WATER BILL") == []


def test_amount_text_forms():
    assert R._num("1,234.50") == 1234.5 and R._num("(35.00)") == -35 and R._num("KES 2,000") == 2000 and R._num("") == 0
