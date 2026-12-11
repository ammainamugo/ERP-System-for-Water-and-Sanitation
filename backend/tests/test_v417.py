"""v4.17: one approvals service (baseline fix 2, stage 1) — the register, the two-person rule, levels, tariffs and budgets."""
import re
import secrets

import pytest
from fastapi import HTTPException

from app import db, tariff_store
from app.approvals import registry as R
from app.approvals import service as S
from app.auth import core
from app.cis import levels as L

from test_v413 import _walk

APPROVAL_LIKE = re.compile(r"/(approve|reject|decide|verify|release|reverse|sign-?off|close)(/|$)")


def _routes():
    from app import main, staff_main
    out = set()
    for app in (main.app, staff_main.app):
        for r, p in _walk(app.routes):
            for m in (getattr(r, "methods", None) or set()) - {"GET", "HEAD"}:
                out.add(f"{m} {p}")
    return out


def test_every_approval_route_is_in_the_register():
    listed = {r for a in R.APPROVALS for r in a.routes} | set(R.NOT_APPROVALS)
    missing = sorted(r for r in _routes() if APPROVAL_LIKE.search(r.split(" ", 1)[1]) and r not in listed)
    assert not missing, "List these in app/approvals/registry.py (who may not approve, which right):\n" + "\n".join(missing)


def test_register_routes_exist_and_rights_match_the_access_rules():
    have = _routes()
    gone = sorted(r for a in R.APPROVALS for r in a.routes if r not in have)
    assert not gone, f"Listed but no longer in the app: {gone}"
    for a in R.APPROVALS:
        m, p = a.routes[0].split(" ", 1)
        assert core.classify(m, re.sub(r"\{[^}]+\}", "1", p)) == a.right, a.key
        assert a.maker or a.why, f"{a.key}: say who may not approve it, or why one person may"
        assert a.area in R.AREAS and (a.levels is None or a.levels in R.LEVELS)


def test_levels_and_two_person_rule(monkeypatch):
    ref = f"pytest-{secrets.token_hex(4)}"
    S.set_levels({"meter_swap": 2}, "pytest")
    try:
        ran = []
        assert S.gated("meter_swap", ref, "alice", lambda: ran.append(1))["status"] == "AWAITING_APPROVAL"
        with pytest.raises(HTTPException) as e:
            S.gated("meter_swap", ref, "ALICE", lambda: ran.append(1))          # no one gives two levels
        assert e.value.status_code == 403 and not ran
        S.gated("meter_swap", ref, "bob", lambda: ran.append(1))
        assert ran == [1] and S.pending("meter_swap", ref) == []
        with pytest.raises(HTTPException) as e:                                  # the maker gives no level at all
            S.gated("meter_swap", ref + "b", "carol", lambda: ran.append(2), maker="Carol", what="asked for it")
        assert e.value.status_code == 403 and ran == [1]
        assert db.fetch_one("SELECT 1 FROM approval_log WHERE kind='meter_swap' AND ref=%s AND action='SELF_APPROVAL_REFUSED'", (ref + "b",))
    finally:
        S.set_levels({"meter_swap": 1}, "pytest")


def test_maker_checked_at_the_first_level_too():
    """Before v4.17 the requester's check sat inside the final action, so with 2 levels the requester could give level 1."""
    rid = db.fetch_one("INSERT INTO cis_meter_jobs (job_no, requested_by) VALUES (%s,'dora') RETURNING id",
                       (f"PYT-{secrets.token_hex(4)}",))["id"]
    S.set_levels({"meter_job": 2}, "pytest")
    try:
        with pytest.raises(HTTPException) as e:
            L.gated("meter_job", rid, "Dora", lambda: 1 / 0)
        assert e.value.status_code == 403 and "requested this meter" in e.value.detail
        assert S.pending("meter_job", rid) == []
        assert L.gated("meter_job", rid, "erin", lambda: 1 / 0)["status"] == "AWAITING_APPROVAL"
    finally:
        S.set_levels({"meter_job": 1}, "pytest")
        db.execute("DELETE FROM approval_steps WHERE kind='meter_job' AND ref=%s", (str(rid),))
        db.execute("DELETE FROM cis_meter_jobs WHERE id=%s", (rid,))


def test_tariff_drafter_cannot_approve():
    t = tariff_store.create({"name": f"pytest {secrets.token_hex(3)}", "effective_from": "2099-01-01"}, "alice")
    try:
        assert t["drafted_by"] == "alice"
        with pytest.raises(HTTPException) as e:
            tariff_store.approve(t["id"], "Alice")
        assert e.value.status_code == 403
        tariff_store.update(t["id"], {"notes": "changed"}, "bob")                 # whoever last changes it becomes the drafter
        with pytest.raises(HTTPException):
            tariff_store.approve(t["id"], "bob")
        a = tariff_store.approve(t["id"], "alice")
        assert a["status"] == "APPROVED" and a["approved_by"] == "alice" and a["drafted_by"] == "bob"
        tariff_store.withdraw(t["id"])
    finally:
        tariff_store.delete(t["id"])


def test_budget_preparer_cannot_approve(monkeypatch):
    from app.perf import budget
    monkeypatch.setattr(budget, "version", lambda vid: {"id": vid, "status": "DRAFT", "created_by": "alice", "kind": "REVISED", "fy": 2099})
    with pytest.raises(HTTPException) as e:
        budget.approve(-1, "alice", None)
    assert e.value.status_code == 403 and "prepared this budget" in e.value.detail


def test_request_levels_kept_by_the_service():
    from app.cis import requests as RQ
    s = RQ.settings()
    assert s["tariff_review"] >= 1 and "connection" in s and "adjustment" in s
    assert not set(R.RETIRED_LEVELS) & set(s)
    old = s["incident"]
    RQ.save_settings({"incident": 3}, "pytest")
    try:
        assert RQ.approvals_needed("INCIDENT") == 3 and S.levels("incident") == 3
    finally:
        RQ.save_settings({"incident": old}, "pytest")
    with pytest.raises(HTTPException):
        S.set_levels({"no_such_approval": 2}, "pytest")


def test_register_for_the_screen():
    reg = S.register()
    keys = {a["key"] for a in reg["approvals"]}
    assert keys == set(R.BY_KEY)
    one = {a["key"] for a in reg["approvals"] if a["one_person"]}
    assert "receipt_case" not in one and "billing" not in one
    assert {r["key"] for r in reg["request_levels"]} == {"details_update", "closure", "incident", "add_service", "tariff_review"}
