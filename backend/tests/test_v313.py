"""v3.13: new connection documents by applicant type, sewer billing basis, stages, water / sewer approval rights, CRM routes."""
import pytest
from fastapi import HTTPException

from app.auth import core
from app.cis import connections as N


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(N, "settings", lambda: {"require_ownership_doc": True, "approvals": 2, "docs_at_registration": True})


def test_required_documents_owner_tenant_sewer():
    owner = {"applicant_type": "OWNER", "service": "WATER_ONLY"}
    assert [k for k, _ in N.required_docs(owner)] == ["ID", "OWNERSHIP"]
    assert N.docs_missing(owner, {"ID", "LEASE"}) == ["OWNERSHIP"]          # a lease is not proof of ownership
    assert N.docs_missing(owner, {"ID", "SALE_AGREEMENT"}) == []
    tenant = {"applicant_type": "TENANT", "service": "WATER_AND_SEWER"}
    assert N.docs_missing(tenant, {"ID", "TITLE_DEED"}) == ["CONSENT", "LEASE", "LANDLORD_ID", "DRAWING"]
    assert N.docs_missing(tenant, {"ID", "ALLOTMENT_LETTER", "CONSENT", "LEASE", "LANDLORD_ID", "DRAWING"}) == []
    bh = {"applicant_type": "OWNER", "service": "SEWER_ONLY", "sewer_basis": "BOREHOLE"}
    assert N.docs_missing(bh, {"ID", "TITLE_DEED", "DRAWING"}) == ["BOREHOLE_PERMIT"]


def test_sewer_basis_rules():
    assert N.check_sewer_basis("WATER_ONLY", "HOUSES", 3, None, None) is None
    assert N.check_sewer_basis("WATER_AND_SEWER", None, None, None, None) == "WATER_METER"
    with pytest.raises(HTTPException):
        N.check_sewer_basis("WATER_AND_SEWER", "HOUSES", 3, None, None)
    with pytest.raises(HTTPException):
        N.check_sewer_basis("SEWER_ONLY", "WATER_METER", None, None, None)
    with pytest.raises(HTTPException):
        N.check_sewer_basis("SEWER_ONLY", "HOUSES", 0, None, None)
    assert N.check_sewer_basis("SEWER_ONLY", "HOUSES", 4, None, None) == "HOUSES"
    assert N.check_sewer_basis("SEWER_ONLY", "AVERAGE", None, 12.5, None) == "AVERAGE"
    with pytest.raises(HTTPException):
        N.check_sewer_basis("SEWER_ONLY", "BOREHOLE", None, None, "")
    assert N.account_service({"service": "SEWER_ONLY", "sewer_basis": "OWN_METER"}) == "SEWER_METERED"
    assert N.account_service({"service": "SEWER_ONLY", "sewer_basis": "HOUSES"}) == "SEWER_ONLY"


def test_stages():
    base = {"service": "WATER_AND_SEWER"}
    assert N.stage({**base, "status": "SUBMITTED"}) == "INITIATED"
    assert N.stage({**base, "status": "SURVEY"}) == "PENDING_SURVEY"
    assert N.stage({**base, "status": "SURVEYED", "appr": {"WATER": 1}}) == "PENDING_APPROVAL_1"      # sewer not approved yet
    assert N.stage({**base, "status": "SURVEYED", "appr": {"WATER": 1, "SEWER": 1}}) == "PENDING_APPROVAL_2"
    assert N.stage({**base, "status": "APPROVED"}) == "PENDING_PAYMENT"
    assert N.stage({**base, "status": "PAID", "rq_status": "RAISED", "mj_status": "APPROVED"}) == "STORE_ISSUING"
    assert N.stage({**base, "status": "INSTALLING", "rq_status": "ISSUED", "mj_status": "ASSIGNED", "sj_status": "PENDING"}) == "GROUND_INSTALLATION"
    assert N.stage({**base, "status": "INSTALLING", "rq_status": "ISSUED", "mj_status": "INSTALLED", "sj_status": "ASSIGNED"}) == "SEWER_INSTALLATION"
    assert N.stage({**base, "status": "ACTIVE", "job_id": 4}) == "METERED"
    assert N.stage({"service": "SEWER_ONLY", "status": "ACTIVE", "job_id": None}) == "CONNECTED"
    # approvals from before v3.13 (no part) count for the first part
    assert N.approvals_done({"service": "WATER_AND_SEWER"}, {"*": 1, "SEWER": 2}) == {"WATER": 1, "SEWER": 2}


def test_approval_rights_and_routes():
    assert N.components({"service": "WATER_AND_SEWER"}) == ["WATER", "SEWER"]
    assert N.components({"service": "SEWER_ONLY"}) == ["SEWER"]
    assert N.approval_module("WATER", 1) == "nc_water_1" and N.approval_module("SEWER", 3) == "nc_sewer_2"
    for m in ("nc_water_1", "nc_water_2", "nc_sewer_1", "nc_sewer_2", "marketing", "sewer_works"):
        assert m in core.MODULES and m in core.NEW_MODULES
    assert core.classify("POST", "/api/cis/connections/12/approve") == ("nc_approval", "approve")
    assert core.classify("GET", "/api/cis/connections/approvals") == ("nc_approval", "view")
    assert core.classify("GET", "/api/cis/connections/12") == ("customers", "view")
    assert core.classify("PUT", "/api/cis/accounts/10102128/sewer-basis") == ("recurring", "edit")
    assert core.classify("PUT", "/api/cis/sewer-works/3/install") == ("sewer_works", "edit")
    assert core.classify("POST", "/api/cis/marketing/crm/key/approve") == ("marketing", "approve")
    sewer_eng = core.BUILTIN_PROFILES["Sewer engineer"][1]
    assert "approve" in sewer_eng["nc_sewer_1"] and "nc_water_1" not in sewer_eng


def test_linked_purposes_and_ownership_parts(monkeypatch):
    monkeypatch.setattr(N, "setting", lambda k, d=None: {})
    assert N.purpose_of("Additional connection on the same plot") == "ADDITIONAL"
    assert N.purpose_of("Change of ownership (new account)") == "OWNERSHIP"
    assert N.purpose_of("Re-opening a closed account") == "REOPEN" and N.purpose_of("New connection") == "NEW"
    monkeypatch.setattr(N, "setting", lambda k, d=None: {"reason_purpose": {"Transfer": "OWNERSHIP"}})
    assert N.purpose_of("Transfer") == "OWNERSHIP"
    # a change of ownership that adds sewer to a water account only approves / charges the sewer part
    assert N.components({"service": "WATER_AND_SEWER", "purpose": "OWNERSHIP", "existing_service": "WATER_ONLY"}) == ["SEWER"]
    assert N.components({"service": "WATER_AND_SEWER", "purpose": "REOPEN", "existing_service": "WATER_ONLY"}) == ["WATER", "SEWER"]


def test_every_approval_has_levels():
    from app.cis.levels import GATES
    assert {"billing", "invoice_cancel", "refund", "payment_exception", "termination", "meter_job", "repair"} <= set(GATES)
    # v4.17: receipt transfers / reversals (integrity cases since v4.3) and payment plans (collections policy since v4.2)
    # no longer read a level setting, so they are no longer offered
    assert not {"receipt_transfer", "receipt_reversal", "payment_plan"} & set(GATES)
