"""v3.7: connection quotation with materials instalments, document checks, request kinds (no database needed)."""
import base64

import pytest
from fastapi import HTTPException

from app.cis import connections as N
from app.cis import docs
from app.cis import requests as RQ

FEES = {"connection_fee": 2500, "sewer_connection": 5000, "deposit": {"Residential(individual)": 2500, "_default": 2500}, "free_metres": 20, "per_metre": 350}


@pytest.fixture(autouse=True)
def fixed_settings(monkeypatch):
    monkeypatch.setattr(N, "settings", lambda: {"fees": FEES, "approvals": 2, "finance_max_months": 6, "require_ownership_doc": True, "outlets": N.OUTLETS})


def app(**kw):
    a = {"service": "WATER_ONLY", "category": "Residential(individual)", "bom": [{"code": "PE-20", "amount": 2800}, {"code": "GV-20", "amount": 650}],
         "distance_m": 30, "finance_materials": False, "finance_months": None}
    a.update(kw)
    return a


def test_quote_all_at_once():
    q = N.quote(app())
    assert q["total"] == 2500 + 2500 + 3450 and q["upfront"] == q["total"] and q["instalment"] is None


def test_quote_materials_in_instalments():
    q = N.quote(app(finance_materials=True, finance_months=6))
    assert q["instalment"] == 575.0 and q["upfront"] == 2500 + 2500 + 575 and q["later"] == 3450 - 575


def test_quote_sewer_and_no_bom_uses_distance():
    q = N.quote(app(service="WATER_AND_SEWER", bom=[], distance_m=30))
    codes = [l["bill_type"] for l in q["lines"]]
    assert "SEWER_CONNECTION" in codes and q["materials"] == 10 * 350


def test_documents_must_be_pdf_or_image():
    pdf = "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.4 test").decode()
    assert docs._decode(pdf)[1] == "pdf"
    with pytest.raises(HTTPException):
        docs._decode("data:text/plain;base64," + base64.b64encode(b"hello").decode())


def test_request_kinds_and_sla():
    assert set(RQ.SLA_HOURS) == set(RQ.KINDS)
    assert "METER_THEFT" in RQ.INCIDENT_CATS and "mobile" in RQ.UPDATABLE
