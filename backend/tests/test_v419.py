"""v4.19: approvals and workflow, stage 2 — approval chains as data (amount bands, roles per level, SLA, step-up), delegation
with dates, segregation-of-duties rules as data (checked when access is given), the one approvals inbox and the security
dashboard.

Journals are posted in far-future financial years (see test_v418). Chain settings changed by a test are put back."""
import json
import secrets
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db
from app.approvals import chains, delegation, inbox, sod, stepup
from app.approvals import service as AS
from app.approvals.registry import BY_KEY
from app.auth import core
from app.gl import coa, journals as J
from app.main import app

NBO = ZoneInfo("Africa/Nairobi")


# ------------------------------------------------------------------------------------------------ helpers
def _profile(name: str, rights: dict) -> int:
    db.execute("DELETE FROM sys_profiles WHERE name=%s AND NOT EXISTS (SELECT 1 FROM sys_users u WHERE u.profile_id=sys_profiles.id)", (name,))
    r = db.fetch_one("SELECT id FROM sys_profiles WHERE name=%s", (name,))
    if r:
        db.execute("UPDATE sys_profiles SET rights=%s WHERE id=%s", (json.dumps(rights), r["id"]))
        return r["id"]
    return db.fetch_one("INSERT INTO sys_profiles (name, description, rights, updated_by) VALUES (%s,'pytest',%s,'pytest') RETURNING id",
                        (name, json.dumps(rights)))["id"]


def _user(profile: str, prefix: str = "u") -> tuple[str, str]:
    name = f"pt{prefix}{secrets.token_hex(3)}"
    pw = "T" + secrets.token_hex(8) + "9"
    core.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
    return name, pw


def _client(name: str, pw: str) -> TestClient:
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
    return c


@pytest.fixture(scope="module")
def people():
    """Profiles and users: two preparers, a ledger approver profile (P_APP), another approver profile (P_OTHER), and a profile
    that can only view the ledger (P_VIEW)."""
    tag = secrets.token_hex(2)
    p_prep, p_app, p_other, p_view = f"pt prep {tag}", f"pt approver {tag}", f"pt other {tag}", f"pt view {tag}"
    _profile(p_prep, {"gl": ["view", "add", "edit"], "dashboard": ["view"]})
    _profile(p_app, {"gl": ["view", "approve"], "dashboard": ["view"]})
    _profile(p_other, {"gl": ["view", "approve"], "dashboard": ["view"]})
    _profile(p_view, {"gl": ["view"], "dashboard": ["view"]})
    u = {"P_PREP": p_prep, "P_APP": p_app, "P_OTHER": p_other, "P_VIEW": p_view}
    for key, prof in (("prep", p_prep), ("prep2", p_prep), ("app", p_app), ("app2", p_app), ("other", p_other), ("view", p_view), ("view2", p_view)):
        u[key], u[key + "_pw"] = _user(prof, key)
    return u


@pytest.fixture
def chain_reset():
    """Put the gl_journal (and any other touched) chain back after the test."""
    kinds = ["gl_journal", "refund"]
    saved = {k: (db.fetch_one("SELECT levels FROM approval_levels WHERE kind=%s", (k,)),
                 db.fetch_one("SELECT roles, sla_hours, step_up_from FROM approval_chains WHERE kind=%s", (k,)),
                 db.fetch_all("SELECT min_amount, levels FROM approval_bands WHERE kind=%s", (k,))) for k in kinds}
    yield
    for k, (lv, ch, bs) in saved.items():
        db.execute("DELETE FROM approval_levels WHERE kind=%s", (k,))
        if lv:
            db.execute("INSERT INTO approval_levels (kind, levels) VALUES (%s,%s)", (k, lv["levels"]))
        db.execute("DELETE FROM approval_chains WHERE kind=%s", (k,))
        if ch:
            db.execute("INSERT INTO approval_chains (kind, roles, sla_hours, step_up_from) VALUES (%s,%s,%s,%s)",
                       (k, json.dumps(ch["roles"]), ch["sla_hours"], ch["step_up_from"]))
        db.execute("DELETE FROM approval_bands WHERE kind=%s", (k,))
        for b in bs:
            db.execute("INSERT INTO approval_bands (kind, min_amount, levels) VALUES (%s,%s,%s)", (k, b["min_amount"], b["levels"]))


def _accounts():
    a, e = f"TA{secrets.token_hex(3)}", f"TE{secrets.token_hex(3)}"
    coa.save_account({"account_no": a, "name": f"Test asset {a}", "class": "ASSET"}, "pytest")
    coa.save_account({"account_no": e, "name": f"Test expense {e}", "class": "EXPENSE"}, "pytest")
    return a, e


def _journal(prep: str, amount: float, submit: bool = True) -> dict:
    a, e = _accounts()
    fy = 2900 + secrets.randbelow(99)          # outside the v4.18 tests' years (2300–2899), whose balances they check
    return J.save({"kind": "GENERAL", "period": f"{fy}-08", "description": f"v419 {secrets.token_hex(2)}", "submit": submit,
                   "lines": [{"account_no": e, "debit": amount}, {"account_no": a, "credit": amount}]}, prep)


def _set(kind="gl_journal", **body):
    return chains.save(kind, body, "pytest", chains_profiles())


def chains_profiles():
    from app.approvals import directory
    return directory.profiles()


# ------------------------------------------------------------------------------------------------ chains
def test_amount_band_raises_the_number_of_approvers(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    _set(bands=[{"min_amount": 1000, "levels": 2}, {"min_amount": 50000, "levels": 3}])
    assert chains.chain("gl_journal", 999)["levels"] == 1
    assert chains.chain("gl_journal", 1000)["levels"] == 2 and chains.chain("gl_journal", 1000)["band"] == 1000
    assert chains.chain("gl_journal", 80000)["levels"] == 3
    AS.set_levels({"gl_journal": 4}, "pytest")                     # a band never lowers the base
    assert chains.chain("gl_journal", 1000)["levels"] == 4
    with pytest.raises(HTTPException) as e:
        _set(bands=[{"min_amount": 0, "levels": 2}])
    assert e.value.status_code == 400
    assert db.fetch_one("SELECT 1 FROM approval_log WHERE kind='gl_journal' AND action='CHAIN'")


def test_large_journal_needs_two_different_approvers(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    _set(bands=[{"min_amount": 1000, "levels": 2}])
    small = _journal(people["prep"], 500)
    assert J.approve(small["id"], people["app"])["status"] == "POSTED"
    big = _journal(people["prep"], 5000)
    r = J.approve(big["id"], people["app"])
    assert r["status"] == "SUBMITTED" and r["approval"] == {"level": 1, "needed": 2}
    with pytest.raises(HTTPException) as e:
        J.approve(big["id"], people["app"])
    assert e.value.status_code == 403
    assert J.approve(big["id"], people["app2"])["status"] == "POSTED"
    steps = db.fetch_all("SELECT level, by_user, amount FROM approval_steps WHERE kind='gl_journal' AND ref=%s ORDER BY level", (str(big["id"]),))
    assert [s["by_user"] for s in steps] == [people["app"], people["app2"]] and float(steps[0]["amount"]) == 5000


def test_roles_per_level(people, chain_reset):
    AS.set_levels({"gl_journal": 2}, "pytest")
    _set(roles=[[people["P_OTHER"]], [people["P_APP"]]])
    j = _journal(people["prep"], 300)
    with pytest.raises(HTTPException) as e:                        # level 1 belongs to P_OTHER
        J.approve(j["id"], people["app"])
    assert e.value.status_code == 403 and people["P_OTHER"] in e.value.detail
    assert J.approve(j["id"], people["other"])["approval"]["level"] == 1
    with pytest.raises(HTTPException):                             # level 2 belongs to P_APP, not P_OTHER
        J.approve(j["id"], people["other"])
    assert J.approve(j["id"], people["app"])["status"] == "POSTED"
    assert db.fetch_one("SELECT 1 FROM approval_log WHERE kind='gl_journal' AND action='ROLE_REFUSED' AND by_user=%s", (people["app"],))
    with pytest.raises(HTTPException):
        _set(roles=[["no such profile"]])


def test_step_up_above_the_amount(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    _set(step_up_from=1000)
    stepup.clear(people["app"])
    assert J.approve(_journal(people["prep"], 999)["id"], people["app"])["status"] == "POSTED"
    j = _journal(people["prep"], 1500)
    with pytest.raises(HTTPException) as e:
        J.approve(j["id"], people["app"])
    assert e.value.status_code == 428 and e.value.detail["code"] == "STEP_UP"
    c = _client(people["app"], people["app_pw"])
    assert c.post("/api/auth/step-up", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/auth/step-up", json={"password": people["app_pw"]}).status_code == 200
    assert J.approve(j["id"], people["app"])["status"] == "POSTED"
    # through the API the browser gets the 428 with a code to ask for the password
    stepup.clear(people["app"])
    j2 = _journal(people["prep"], 2000)
    r = c.post(f"/api/gl/erp/journals/{j2['id']}/approve", json={})
    assert r.status_code == 428 and r.json()["detail"]["code"] == "STEP_UP"


# ------------------------------------------------------------------------------------------------ delegation
def test_delegation_gives_approve_rights_for_its_dates(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    d = delegation.create({"from_user": people["app"], "to_user": people["view"], "kinds": ["gl_journal"], "ends": date.today().isoformat(),
                           "reason": "annual leave"}, people["app"], False)
    assert d["state"] == "ACTIVE"
    assert "approve" in delegation.rights_of(people["view"])["gl"]
    assert "add" not in delegation.rights_of(people["view"]).get("gl", [])     # never the right to originate
    c = _client(people["view"], people["view_pw"])
    me = c.get("/api/auth/me").json()
    assert "approve" in me["rights"]["gl"] and me["delegated"][0]["from_user"] == people["app"]
    j = _journal(people["prep"], 100)
    r = c.post(f"/api/gl/erp/journals/{j['id']}/approve", json={})
    assert r.status_code == 200, r.text
    step = db.fetch_one("SELECT by_user, on_behalf_of FROM approval_steps WHERE kind='gl_journal' AND ref=%s", (str(j["id"]),))
    assert step["by_user"] == people["view"] and step["on_behalf_of"] == people["app"]
    delegation.revoke(d["id"], people["app"], False, "back early")
    assert "approve" not in delegation.rights_of(people["view"]).get("gl", [])
    j2 = _journal(people["prep"], 100)
    assert c.post(f"/api/gl/erp/journals/{j2['id']}/approve", json={}).status_code == 403


def test_delegation_stops_at_midnight(people):
    t = delegation.today()
    d = delegation.create({"from_user": people["app2"], "to_user": people["view2"], "ends": t.isoformat(), "reason": "one day off"},
                          people["app2"], False)
    last_minute = datetime(t.year, t.month, t.day, 23, 59, tzinfo=NBO)
    midnight = last_minute + timedelta(minutes=1)
    assert any(x["id"] == d["id"] for x in delegation.active_to(people["view2"], last_minute))
    assert not any(x["id"] == d["id"] for x in delegation.active_to(people["view2"], midnight))
    assert "approve" not in delegation.effective(people["view2"], {}, midnight)[0].get("gl", [])
    delegation.revoke(d["id"], people["app2"], False)


def test_delegate_cannot_approve_the_delegators_own_item(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    # the preparer submits, then (holding approve rights through another profile) delegates to app2: app2 must not approve it
    _profile(people["P_PREP"] + " plus", {"gl": ["view", "add", "edit", "approve"]})
    maker, _ = _user(people["P_PREP"] + " plus", "mk")
    j = _journal(maker, 100)
    d = delegation.create({"from_user": maker, "to_user": people["app2"], "kinds": ["gl_journal"], "ends": date.today().isoformat(),
                           "reason": "leave"}, maker, False)
    with pytest.raises(HTTPException) as e:
        J.approve(j["id"], people["app2"])
    assert e.value.status_code == 403 and "delegated" in e.value.detail
    delegation.revoke(d["id"], maker, False)
    assert J.approve(j["id"], people["app2"])["status"] == "POSTED"


def test_delegation_rules(people):
    t = date.today()
    bad = [
        ({"from_user": people["app"], "to_user": people["app"], "ends": t.isoformat(), "reason": "x"}, 400),
        ({"from_user": people["app"], "to_user": people["view"], "starts": (t - timedelta(days=1)).isoformat(), "ends": t.isoformat(), "reason": "x"}, 400),
        ({"from_user": people["app"], "to_user": people["view"], "ends": (t + timedelta(days=200)).isoformat(), "reason": "x"}, 400),
        ({"from_user": people["app"], "to_user": people["view"], "ends": t.isoformat(), "reason": ""}, 400),
        ({"from_user": people["app"], "to_user": people["view"], "ends": t.isoformat(), "reason": "x", "kinds": ["access_review"]}, 400),
        ({"from_user": people["view"], "to_user": people["app"], "ends": t.isoformat(), "reason": "x"}, 400),    # nothing to pass on
    ]
    for body, code in bad:
        with pytest.raises(HTTPException) as e:
            delegation.create(body, body["from_user"], False)
        assert e.value.status_code == code, body
    with pytest.raises(HTTPException) as e:                        # someone else's approvals: administrators only
        delegation.create({"from_user": people["app"], "to_user": people["view"], "ends": t.isoformat(), "reason": "x"}, people["other"], False)
    assert e.value.status_code == 403
    assert "access_review" not in delegation.delegable() and "gl_reverse" not in delegation.delegable()
    c = _client(people["view"], people["view_pw"])
    r = c.get("/api/approvals/delegations")
    assert r.status_code == 200 and "gl_journal" in r.json()["delegable"]


def test_delegation_checks_segregation_of_duties(people):
    t = date.today().isoformat()
    # the preparer receiving the approver's gl approve right would prepare and approve ledger journals (gl_prepare_approve)
    with pytest.raises(HTTPException) as e:
        delegation.create({"from_user": people["app"], "to_user": people["prep2"], "ends": t, "reason": "leave"}, people["app"], False)
    assert e.value.status_code == 409 and e.value.detail["code"] == "SOD_JUSTIFY"
    d = delegation.create({"from_user": people["app"], "to_user": people["prep2"], "ends": t, "reason": "leave",
                           "justification": "only finance person on site this week"}, people["app"], False)
    log = db.fetch_one("SELECT detail FROM approval_log WHERE kind='delegation' AND ref=%s AND action='DELEGATED'", (str(d["id"]),))["detail"]
    assert "gl_prepare_approve" in log["sod"] and log["justification"]
    delegation.revoke(d["id"], people["app"], False)


# ------------------------------------------------------------------------------------------------ segregation of duties
def test_sod_rules_are_data():
    rid = sod.save({"name": "pytest: books stock and approves payments", "side_a": [["meters", "add"]], "side_b": [["payments", "approve"]],
                    "severity": "BLOCK"}, "pytest", set(core.MODULES), core.ACTIONS)["id"]
    assert any(c["severity"] == "BLOCK" for c in sod.conflicts({"meters": ["add"], "payments": ["approve"]}))
    with pytest.raises(HTTPException) as e:
        sod.gate({"meters": ["add"], "payments": ["approve"]}, "a very good reason", "test")
    assert e.value.status_code == 409 and e.value.detail["code"] == "SOD_BLOCK"
    with pytest.raises(HTTPException):
        sod.save({"name": "x", "side_a": [["nope", "add"]], "side_b": [["payments", "approve"]]}, "pytest", set(core.MODULES), core.ACTIONS)
    builtin = db.fetch_one("SELECT id FROM sod_rules WHERE builtin LIMIT 1")["id"]
    with pytest.raises(HTTPException):
        sod.delete(builtin, "pytest")
    sod.delete(rid, "pytest")
    # the old helper still answers in words
    from app.cis.assurance import sod_conflicts
    assert any("refunds" in x.lower() for x in sod_conflicts({"refunds": ["add", "approve"]}))


def test_sod_checked_when_a_profile_with_users_changes(people):
    admin, pw = _user("Administrator", "ad")
    c = _client(admin, pw)
    pid = _profile(f"pt sodedit {secrets.token_hex(2)}", {"gl": ["view", "add"]})
    u, _ = _user(db.fetch_one("SELECT name FROM sys_profiles WHERE id=%s", (pid,))["name"], "se")
    r = c.put(f"/api/admin/profiles/{pid}", json={"rights": {"gl": ["view", "add", "approve"]}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SOD_JUSTIFY"
    r = c.put(f"/api/admin/profiles/{pid}", json={"rights": {"gl": ["view", "add", "approve"]}, "sod_override": "small office, reviewed monthly"})
    assert r.status_code == 200
    assert db.fetch_one("SELECT 1 FROM sys_audit WHERE action='SOD_OVERRIDE' AND detail LIKE %s", (f"%small office%",))
    # a profile with no users yet: saved, and the conflict is shown on the profile list
    pid2 = _profile(f"pt sodnew {secrets.token_hex(2)}", {})
    assert c.put(f"/api/admin/profiles/{pid2}", json={"rights": {"refunds": ["add", "approve"]}}).status_code == 200
    row = next(p for p in c.get("/api/admin/profiles").json() if p["id"] == pid2)
    assert row["sod"] and row["sod"][0]["code"] == "refund_both"
    # giving it to a user needs a justification
    r = c.patch(f"/api/admin/users/{db.fetch_one('SELECT id FROM sys_users WHERE username=%s', (u,))['id']}", json={"profile_id": pid2})
    assert r.status_code == 409


# ------------------------------------------------------------------------------------------------ the inbox
def test_inbox_shows_what_each_person_may_decide(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    _set(sla_hours=1)
    j = _journal(people["prep"], 700)
    db.execute("UPDATE gl_manual_journals SET submitted_at=now() - interval '3 hours' WHERE id=%s", (j["id"],))
    mine = inbox.collect(people["app"])
    it = next(x for x in mine["items"] if x["key"] == "gl_journal" and x["ref"] == str(j["id"]))
    assert it["overdue"] and it["path"].endswith(f"j={j['id']}") and it["amount"] == 700
    assert not any(x["ref"] == str(j["id"]) and x["key"] == "gl_journal" for x in inbox.collect(people["view"])["items"])   # no right
    prep = inbox.collect(people["prep"])
    assert not any(x["ref"] == str(j["id"]) and x["key"] == "gl_journal" for x in prep["items"])                           # the maker
    assert any(x["ref"] == str(j["id"]) for x in prep["sent_by_me"])
    J.approve(j["id"], people["app"])
    assert not any(x["ref"] == str(j["id"]) and x["key"] == "gl_journal" for x in inbox.collect(people["app2"])["items"])


def test_inbox_every_provider_runs_and_coverage_is_declared():
    admin, pw = _user("Administrator", "ib")
    c = _client(admin, pw)
    r = c.get("/api/approvals/inbox")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["errors"] == [], body["errors"]
    assert c.get("/api/approvals/inbox/count").json()["total"] == body["total"]
    # approvals with nothing that waits (asked and decided in one step, or a list order) are listed as not covered
    assert {x["key"] for x in body["not_covered"]} == {"exception_close", "receipt_case", "hold_release", "crm_key", "meter_swap",
                                                       "gl_reverse", "disconnection_order", "cash_entry_reverse", "grn_reverse", "ar_receipt_reverse", "fa_dep_reverse", "fa_count_close", "proc_prequal", "proc_contract_close", "fleet_alloc_reverse", "fleet_incident_close",
                                                       "leave_cancel", "payroll_cancel", "payslip_release", "wo_cancel", "ops_compliance_close", "exh_close", "exh_cancel", "gate_withdraw"}
    assert set(body["covered"]) | {x["key"] for x in body["not_covered"]} == set(BY_KEY)


def test_inbox_includes_delegated_items(people, chain_reset):
    AS.set_levels({"gl_journal": 1}, "pytest")
    j = _journal(people["prep"], 50)
    assert not any(x["ref"] == str(j["id"]) and x["key"] == "gl_journal" for x in inbox.collect(people["view2"])["items"])
    d = delegation.create({"from_user": people["app2"], "to_user": people["view2"], "kinds": ["gl_journal"], "ends": date.today().isoformat(),
                           "reason": "leave"}, people["app2"], False)
    it = next(x for x in inbox.collect(people["view2"])["items"] if x["ref"] == str(j["id"]) and x["key"] == "gl_journal")
    assert it["on_behalf_of"] == people["app2"]
    delegation.revoke(d["id"], people["app2"], False)


# ------------------------------------------------------------------------------------------------ the security dashboard
def test_security_dashboard(people):
    TestClient(app).post("/api/auth/login", json={"username": people["view"], "password": "wrong-password"})
    admin, pw = _user("Administrator", "sd")
    c = _client(admin, pw)
    r = c.get("/api/admin/security", params={"days": 7})
    assert r.status_code == 200, r.text
    k = r.json()["kpis"]
    assert k["failed_logins"] >= 1 and k["administrators"] >= 1 and "dormant" in k
    assert any(x["username"] == people["view"] for x in r.json()["failed_by_user"])
    # not for everyone
    assert _client(people["view"], people["view_pw"]).get("/api/admin/security").status_code == 403
