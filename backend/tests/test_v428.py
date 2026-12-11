"""v4.28: procurement.

Roadmap acceptance tests: a requisition over budget cannot be approved; an evaluator who declared a conflict cannot score that
tender; AGPO reservation totals are reported against the legal minimum. Also: the whole journey from the approved requisition to
the signed LPO (plan, prequalification, RFQ, opening, evaluation, opinion, award, notification, order) with a tamper-evident trail;
method thresholds; orders outside procurement; contracts and the variation cap; access."""
import base64
import os
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("HUB_MASTER_KEY", base64.b64encode(b"k" * 32).decode())

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.budgetctl import requisitions as RQ  # noqa: E402
from app.hub import core as hub  # noqa: E402
from app.main import app  # noqa: E402
from app.payables import orders as OR, suppliers as SUP  # noqa: E402
from app.procurement import common as C, contracts as K, plan as PL, reports as RP, suppliers as PQ, tenders as T  # noqa: E402
from tests.test_v423 import _budget, _exp_account  # noqa: E402

ACC: dict = {}

auth.seed()


@pytest.fixture(autouse=True)
def sims():
    for k in ("kra_gava", "brs_sim"):
        hub.configure(k, {"enabled": True, "mode": "SIMULATOR", "settings": {}}, "pytest")
    yield
    for k in ("kra_gava", "brs_sim"):
        db.execute("DELETE FROM hub_connectors WHERE key=%s", (k,))


def _supplier(name=None) -> dict:
    pin = f"P0{secrets.randbelow(10**8):08d}{secrets.choice('ABCDEFGHJKLMN')}"
    return SUP.save({"name": name or f"Supplier {secrets.token_hex(3)}", "pin": pin, "wht_class": "NONE", "method": "BANK", "terms_days": 30, "email": f"{secrets.token_hex(3)}@example.com",
                     "bank": {"bank": "Equity", "bank_code": "68", "branch_code": "011", "account_no": f"01{secrets.randbelow(10**10):010d}", "account_name": "x"}}, "ap_clerk")


def _prequal(s, fy, cats=("GOODS",), agpo=None) -> dict:
    body = {"supplier_id": s["id"], "fy": fy, "categories": list(cats), "brs_no": f"PVT-{secrets.token_hex(3).upper()}"}
    if agpo:
        body.update({"agpo_group": agpo, "agpo_cert": f"AGPO/{secrets.token_hex(3)}", "agpo_expiry": f"{fy + 2}-06-30"})
    p = PQ.apply(body, "proc1")
    return PQ.decide(p["id"], True, "proc_head", "TCC seen on the original certificate")


def dms_count(no):
    from app.dms import core as dms
    c = dms.count("TENDER", no)
    return c if isinstance(c, int) else (c.get("count") or c.get("n") or sum(c.values()) if isinstance(c, dict) else 0)


def _req(fy, code, amount, title="HDPE pipes and fittings") -> dict:
    acc = ACC.setdefault(code, _exp_account(code))
    r = RQ.save({"fy": fy, "title": title, "lines": [{"description": "HDPE pipe 110 mm", "qty": 100, "unit_cost": amount / 100, "code": code, "account_no": acc}]}, "eng1")
    r = RQ.submit(r["id"], "eng1")
    return RQ.approve(r["id"], "hod1")


def _plan(fy, code, estimate, method="RFQ", agpo=False) -> dict:
    ln = PL.add_line(fy, {"description": "Pipes and fittings for the Karagita extension", "category": "GOODS", "code": code, "estimate": estimate,
                          "method": method, "quarter": 2, "agpo": agpo}, "proc1")
    PL.submit(fy, "proc1")
    PL.approve(fy, "ao1")
    return ln


# ------------------------------------------------------------------------------------------------ acceptance: budget
def test_a_requisition_over_budget_cannot_be_approved():
    fy, codes = _budget({"Pipes": 1_200_000})                                 # 100,000 a month
    code = codes["Pipes"]
    with pytest.raises(HTTPException) as e:                                    # over the budget: not even sent
        RQ.submit(RQ.save({"fy": fy, "title": "Pipes for the whole county", "lines": [{"description": "x", "qty": 1, "unit_cost": 5_000_000, "code": code}]}, "eng1")["id"], "eng1")
    assert e.value.status_code == 409
    # two that each fit; once the first is approved the second is over budget and its approval is refused
    a = RQ.submit(RQ.save({"fy": fy, "title": "Chlorine, first quarter", "lines": [{"description": "x", "qty": 1, "unit_cost": 900_000, "code": code}]}, "eng1")["id"], "eng1")
    b = RQ.submit(RQ.save({"fy": fy, "title": "Chlorine, second quarter", "lines": [{"description": "x", "qty": 1, "unit_cost": 600_000, "code": code}]}, "eng2")["id"], "eng2")
    RQ.approve(a["id"], "hod1")
    with pytest.raises(HTTPException) as e:
        RQ.approve(b["id"], "hod1")
    assert e.value.status_code == 409
    assert RQ.get(b["id"])["status"] == "SUBMITTED"
    # nor can a plan line exceed its vote
    with pytest.raises(HTTPException):
        PL.add_line(fy, {"description": "x", "category": "GOODS", "code": "NO-SUCH-VOTE", "estimate": 1000, "method": "LOW_VALUE", "quarter": 1}, "proc1")
    PL.add_line(fy, {"description": "Everything", "category": "GOODS", "code": code, "estimate": 2_000_000, "method": "OPEN", "quarter": 1}, "proc1")
    with pytest.raises(HTTPException) as e:
        PL.submit(fy, "proc1")
    assert "exceed its budget" in e.value.detail


# ------------------------------------------------------------------------------------------------ the journey, and conflicts of interest
def test_from_approved_requisition_to_signed_lpo_and_an_evaluator_with_a_conflict_cannot_score():
    fy, codes = _budget({"Pipes": 12_000_000})
    code = codes["Pipes"]
    ln = _plan(fy, code, 900_000)
    sups = [_supplier(n) for n in ("Pipeline Supplies Ltd", "Hydro Fittings Ltd", "Aqua Trade Co", "Not Prequalified Ltd")]
    for s in sups[:3]:
        _prequal(s, fy)
    r = _req(fy, code, 800_000)
    with pytest.raises(HTTPException):
        T.create({"req_nos": [r["req_no"]], "method": "LOW_VALUE", "plan_line_id": ln["id"]}, "proc1")      # 800,000 is not low value
    t = T.create({"req_nos": [r["req_no"]], "method": "RFQ", "plan_line_id": ln["id"], "category": "GOODS"}, "proc1")
    with pytest.raises(HTTPException):
        T.create({"req_nos": [r["req_no"]], "method": "RFQ", "plan_line_id": ln["id"]}, "proc1")            # one procurement per requisition
    with pytest.raises(HTTPException):
        OR.create({"supplier_id": sups[0]["id"], "req_no": r["req_no"]}, "buyer")                           # no order around the procurement
    T.set_criteria(t["id"], [{"stage": "PRELIMINARY", "text": "Valid tax compliance certificate"}, {"stage": "PRELIMINARY", "text": "Signed form of tender"},
                             {"stage": "TECHNICAL", "text": "Pipes to KS ISO 4427", "max_score": 60}, {"stage": "TECHNICAL", "text": "Delivery within 30 days", "max_score": 40}], "proc1")
    with pytest.raises(HTTPException):
        T.invite(t["id"], [sups[3]["id"]], "proc1")                                                         # RFQ: prequalified only
    T.invite(t["id"], [s["id"] for s in sups[:3]], "proc1")
    T.publish(t["id"], {"closing_at": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()}, "proc1")
    T.note(t["id"], {"kind": "CLARIFICATION", "question": "Is PN10 acceptable?", "answer": "PN12.5 minimum."}, "proc1")
    bids = [T.receive_bid(t["id"], {"supplier_id": s["id"]}, "registry") for s in sups[:3]]
    db.execute("UPDATE proc_tenders SET closing_at=now() - interval '1 minute' WHERE id=%s", (t["id"],))       # time passes: the RFQ closes
    late = T.receive_bid(t["id"], {"supplier_id": sups[0]["id"]}, "registry") if False else None
    T.appoint(t["id"], "OPENING", [{"username": "o1", "role": "CHAIR"}, {"username": "o2"}, {"username": "o3"}], "ao1")
    ev = [f"ev{secrets.token_hex(2)}" for _ in range(3)]
    T.appoint(t["id"], "EVALUATION", [{"username": ev[0], "role": "CHAIR"}, {"username": ev[1], "role": "SECRETARY"}, {"username": ev[2]}], "ao1")
    with pytest.raises(HTTPException):
        T.open_bids(t["id"], {"present": ["o1", "o2"], "amounts": {}}, "proc1")                             # three members present
    prices = {bids[0]["bid_id"]: 790_000, bids[1]["bid_id"]: 745_000, bids[2]["bid_id"]: 700_000}
    t = T.open_bids(t["id"], {"present": ["o1", "o2", "o3"], "amounts": prices}, "proc1")
    assert t["status"] == "CLOSED"
    T.declare(t["id"], {"conflict": False}, ev[0])
    T.declare(t["id"], {"conflict": False}, ev[1])
    T.declare(t["id"], {"conflict": True, "detail": "My brother is a director of Aqua Trade Co"}, ev[2])
    crit = {(c["stage"], c["n"]): c["id"] for c in T.get(t["id"])["criteria"]}
    # acceptance: the evaluator who declared a conflict cannot score this tender, any bid
    with pytest.raises(HTTPException) as e:
        T.score(t["id"], {"bid_id": bids[0]["bid_id"], "criterion_id": crit[("TECHNICAL", 1)], "score": 50}, ev[2])
    assert e.value.status_code == 403 and "conflict" in e.value.detail
    with pytest.raises(HTTPException):
        T.score(t["id"], {"bid_id": bids[0]["bid_id"], "criterion_id": crit[("TECHNICAL", 1)], "score": 50}, "o1")    # not on the committee
    # the cheapest (Aqua Trade) fails a preliminary criterion; Hydro Fittings is the lowest responsive bid
    for who in ev[:2]:
        for i, b in enumerate(bids):
            T.score(t["id"], {"bid_id": b["bid_id"], "criterion_id": crit[("PRELIMINARY", 1)], "passed": True}, who)
            T.score(t["id"], {"bid_id": b["bid_id"], "criterion_id": crit[("PRELIMINARY", 2)], "passed": i != 2}, who)
            T.score(t["id"], {"bid_id": b["bid_id"], "criterion_id": crit[("TECHNICAL", 1)], "score": 50}, who)
            T.score(t["id"], {"bid_id": b["bid_id"], "criterion_id": crit[("TECHNICAL", 2)], "score": 30}, who)
    with pytest.raises(HTTPException):
        T.evaluate(t["id"], ev[2])                                                                          # not the chair or secretary
    t = T.evaluate(t["id"], ev[0])
    res = t["evaluation"]
    assert res["recommended"]["supplier"] == "Hydro Fittings Ltd" and ev[2] in res["excluded_conflict"]
    assert any(b["supplier"] == "Aqua Trade Co" and b["fails"] for b in res["bids"])
    with pytest.raises(HTTPException):
        T.opinion(t["id"], {"text": "The process followed the Act; I concur with the recommendation."}, ev[1])   # from outside the committee
    T.opinion(t["id"], {"text": "The process followed the Act and the regulations; I concur with the committee's recommendation.", "concurs": True}, "hop")
    with pytest.raises(HTTPException):
        T.award(t["id"], "hop")                                                                             # not the one who gave the opinion
    t = T.award(t["id"], "ao1")
    assert t["status"] == "AWARDED" and C.d(t["award_value"]) == Decimal("745000.00")
    assert dms_count(t["tender_no"]) >= 3                                                                # award and regret letters kept
    out = T.order(t["id"], "proc1")                                                                         # RFQ: no standstill
    o = out["order"]
    assert o["tender_no"] == t["tender_no"] and o["req_no"] == r["req_no"] and o["order_kind"] == "LPO" and C.d(o["total"]) == Decimal("745000.00")
    OR.approve(o["id"], "fin_mgr")
    lpo = T.lpo_pdf(t["id"], "proc1")
    assert lpo["doc_no"]
    # the journey on one screen: requisition to signed LPO, every step dated and signed, in order
    j = T.journey(t["id"])
    names = [s["step"] for s in j["steps"]]
    assert names[0].startswith(f"Requisition {r['req_no']} raised") and any("LPO raised" in n for n in names)
    assert names[-1].endswith("approved and signed") and all(s["at"] and s["by"] for s in j["steps"])
    assert [s["at"] for s in j["steps"]] == sorted(s["at"] for s in j["steps"])
    assert j["trail"]["intact"]
    # the trail cannot be changed afterwards without showing it
    row = db.fetch_one("SELECT id, detail FROM proc_trail WHERE subject=%s AND step='AWARDED'", (T.subject(t),))
    db.execute("UPDATE proc_trail SET detail=jsonb_set(detail, '{amount}', '\"1\"') WHERE id=%s", (row["id"],))
    assert not C.verify(T.subject(t))["intact"]
    db.execute("UPDATE proc_trail SET detail=%s WHERE id=%s", (__import__("json").dumps(row["detail"]), row["id"]))
    assert C.verify(T.subject(t))["intact"]


# ------------------------------------------------------------------------------------------------ acceptance: AGPO
def test_agpo_reservation_totals_are_reported_against_the_legal_minimum():
    fy, codes = _budget({"Works": 24_000_000})
    code = codes["Works"]
    PL.add_line(fy, {"description": "Office cleaning", "category": "SERVICES", "code": code, "estimate": 600_000, "method": "RFQ", "quarter": 1, "agpo": True,
                     "agpo_group": "YOUTH"}, "proc1")
    PL.add_line(fy, {"description": "Valves", "category": "GOODS", "code": code, "estimate": 900_000, "method": "RFQ", "quarter": 1}, "proc1")
    PL.add_line(fy, {"description": "Pump station civil works", "category": "WORKS", "code": code, "estimate": 2_500_000, "method": "OPEN", "quarter": 2}, "proc1")
    PL.submit(fy, "proc1")
    PL.approve(fy, "ao1")
    rep = RP.agpo(fy)
    assert rep["plan_total"] == Decimal("4000000.00") and rep["plan_reserved"] == Decimal("600000.00")
    assert rep["plan_reserved_pct"] == Decimal("15.00") and rep["min_pct"] == Decimal("30") and not rep["plan_meets_minimum"]
    assert rep["shortfall"] == Decimal("1200000.00")                                                    # 30 % of 4,000,000, nothing awarded yet
    # a reserved RFQ, awarded to a youth-owned firm, counts towards the minimum
    line = next(ln for ln in PL.get(fy)["lines"] if ln["agpo"])
    youth = [_supplier(f"Youth Cleaners {i}") for i in range(3)]
    for s in youth:
        _prequal(s, fy, ("SERVICES",), agpo="YOUTH")
    other = _supplier("Big Cleaning Co")
    _prequal(other, fy, ("SERVICES",))
    r = _req(fy, code, 580_000, "Office cleaning, 12 months")
    t = T.create({"req_nos": [r["req_no"]], "method": "RFQ", "plan_line_id": line["id"], "category": "SERVICES"}, "proc1")
    assert t["agpo"]
    with pytest.raises(HTTPException):
        T.invite(t["id"], [other["id"]], "proc1")                                                           # reserved: AGPO-certified only
    T.invite(t["id"], [s["id"] for s in youth], "proc1")
    T.set_criteria(t["id"], [{"stage": "PRELIMINARY", "text": "Valid AGPO certificate"}], "proc1")
    T.publish(t["id"], {"closing_at": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()}, "proc1")
    bids = [T.receive_bid(t["id"], {"supplier_id": s["id"]}, "registry") for s in youth]
    db.execute("UPDATE proc_tenders SET closing_at=now() - interval '1 minute' WHERE id=%s", (t["id"],))
    T.appoint(t["id"], "OPENING", [{"username": "o1", "role": "CHAIR"}, {"username": "o2"}, {"username": "o3"}], "ao1")
    ev = [f"ev{secrets.token_hex(2)}" for _ in range(3)]
    T.appoint(t["id"], "EVALUATION", [{"username": ev[0], "role": "CHAIR"}, {"username": ev[1]}, {"username": ev[2]}], "ao1")
    T.open_bids(t["id"], {"present": ["o1", "o2", "o3"], "amounts": {b["bid_id"]: 560_000 + i * 10_000 for i, b in enumerate(bids)}}, "proc1")
    cid = T.get(t["id"])["criteria"][0]["id"]
    for who in ev:
        T.declare(t["id"], {"conflict": False}, who)
        for b in bids:
            T.score(t["id"], {"bid_id": b["bid_id"], "criterion_id": cid, "passed": True}, who)
    T.evaluate(t["id"], ev[0])
    T.opinion(t["id"], {"text": "Reserved procurement done as the Act requires; concur.", "concurs": True}, "hop")
    T.award(t["id"], "ao1")
    rep = RP.agpo(fy)
    assert rep["awarded_reserved"] == Decimal("560000.00") and rep["awarded_to_agpo"] == Decimal("560000.00") and rep["by_group"]["YOUTH"] == Decimal("560000.00")
    assert rep["shortfall"] == Decimal("640000.00")
    assert "Youth Cleaners 0" in RP.awards_csv(fy).decode()


# ------------------------------------------------------------------------------------------------ contracts
def test_contract_variations_never_pass_the_cap():
    s = _supplier()
    k = K.create({"supplier_id": s["id"], "title": "Supervision of the Mirera reservoir works", "value": 1_000_000, "start_date": "2026-07-01", "end_date": "2027-06-30",
                  "security_amount": 100_000, "security_issuer": "KCB", "security_expiry": (datetime.now() + timedelta(days=10)).date().isoformat(),
                  "milestones": [{"description": "Inception report", "due_date": "2026-08-01", "amount": 100_000}]}, "proc1")
    K.vary(k["id"], {"amount": 200_000, "days": 30, "reason": "Additional site visits"}, "proc1")
    v = K.get(k["id"])["variations"][0]
    with pytest.raises(HTTPException):
        K.decide_variation(v["var_no"], True, "proc1")                                                      # the maker never approves
    k = K.decide_variation(v["var_no"], True, "ao1")
    assert k["current_value"] == Decimal("1200000.00") and k["end_now"].isoformat() == "2027-07-30"
    with pytest.raises(HTTPException) as e:
        K.vary(k["id"], {"amount": 100_000, "reason": "More"}, "proc1")                                     # 300,000 > 25 % of 1,000,000
    assert "cap" in e.value.detail or "25" in e.value.detail
    out = K.alerts()
    assert out["securities"] >= 1 and out["late_milestones"] >= 1
    hub.resolve_alert("PROC_SECURITY_EXPIRY", None, "pytest")
    hub.resolve_alert("PROC_MILESTONE_LATE", None, "pytest")


def test_access():
    def mk(profile):
        name, pw = f"pr{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
        auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
        c = TestClient(app)
        assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        return c
    po = mk("Procurement officer")
    assert po.get("/api/procurement").status_code == 200
    assert po.post("/api/procurement/tenders/999999/approve", json={}).status_code == 403            # the accounting officer awards
    assert po.post("/api/procurement/tenders/999999/committee", json={}).status_code == 403
    staff = mk("Customer service")
    assert staff.get("/api/procurement/my-committees").status_code == 200                           # any member of staff on a committee
    assert staff.get("/api/procurement/tenders").status_code == 403
    assert auth.classify("POST", "/api/procurement/tenders/5/scores") == ("requisitions", "add")
