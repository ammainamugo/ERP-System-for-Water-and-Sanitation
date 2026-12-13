"""v4.32: reporting (report builder, scheduled reports, role dashboards, WASREB and board packs), phase gates, backups.

Roadmap acceptance tests
  Reporting   every dashboard number reconciles to its source report; a scheduled report goes only to users allowed to see its data.
  Gates       each gate runs live, shows its evidence, and only its named owner signs it off while it passes.
  Backups     (asked for with this release) daily automatic and manual backups per the settings: checked, encrypted, copied,
              kept by the retention rules, restorable (test restore), downloads logged and limited."""
import json
import os
import secrets
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi import HTTPException

from app import config, db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.backups import core as K, crypto  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.main import app  # noqa: E402,F401
from app.reporting import builder as BL, dashboards as DB, gates as G, packs as PK, schedules as SC  # noqa: E402

auth.seed()
EAT = ZoneInfo("Africa/Nairobi")


def _user(profile: str, email: bool = True) -> str:
    name = f"r{secrets.token_hex(3)}"
    auth.create_user({"username": name, "full_name": name, "profile": profile, "password": "T" + secrets.token_hex(8) + "9", "must_change": False}, "pytest")
    if email:
        db.execute("UPDATE sys_users SET email=%s WHERE username=%s", (f"{name}@example.com", name))
    return name


# ================================================================================================ report builder
def test_the_builder_groups_drills_and_only_uses_names_from_the_dataset():
    spec = {"dataset": "invoices", "group_by": ["status", {"field": "period", "bucket": "year"}], "measures": [{"field": "amount", "agg": "sum"}, {"agg": "count"}]}
    res = BL.run(spec)
    assert res["grouped"] and [c["name"] for c in res["columns"]] == ["status", "period_year", "sum_amount", "count"]
    row = next(r for r in res["rows"] if r["count"] > 0)
    rec = BL.drill(spec, row)
    assert len(rec["rows"]) == min(row["count"], 2000) and abs(sum(r["amount"] or 0 for r in rec["rows"]) - row["sum_amount"]) < 0.01 or row["count"] > 2000
    for bad in ({"dataset": "invoices", "fields": ["amount); DROP TABLE cis_invoices; --"]},
                {"dataset": "invoices", "filters": [{"field": "nope", "op": "eq", "value": 1}]},
                {"dataset": "invoices", "measures": [{"field": "customer", "agg": "sum"}]},
                {"dataset": "invoices", "filters": [{"field": "amount", "op": "; delete", "value": 1}]}):
        with pytest.raises(HTTPException) as e:
            BL.run(bad)
        assert e.value.status_code == 400
    assert db.fetch_one("SELECT to_regclass('cis_invoices') r")["r"]
    q = BL.run({"dataset": "payments", "group_by": [{"field": "paid_on", "bucket": "quarter"}], "measures": [{"field": "amount", "agg": "sum"}]})
    assert all(" Q" in r["paid_on_quarter"] for r in q["rows"])
    a, b = BL.relative("last_month", date(2026, 3, 15))
    assert (a, b) == (date(2026, 2, 1), date(2026, 2, 28)) and BL.relative("this_fy", date(2026, 3, 15)) == (date(2025, 7, 1), date(2026, 6, 30))
    assert BL.xlsx(res, "Test")[:2] == b"PK" and BL.pdf(res, "Test")[:4] == b"%PDF"


def test_datasets_follow_the_users_rights():
    op = _user("Plant operator")
    with pytest.raises(HTTPException) as e:
        BL.run({"dataset": "payments", "measures": [{"field": "amount", "agg": "sum"}]}, op)
    assert e.value.status_code == 403
    assert BL.run({"dataset": "plant_logs", "measures": [{"field": "volume_m3", "agg": "sum"}]}, op)
    keys = {d["key"] for d in __import__("app.reporting.datasets", fromlist=["x"]).available(BL.rights_of(op))}
    assert "plant_logs" in keys and "payslips" not in keys and "ledger" not in keys
    tiles = {t["key"] for t in DB.dashboard("MD", op)["tiles"]}
    assert "produced" in tiles and "cash" not in tiles and "payroll_cost" not in tiles   # numbers only with the module's right


def test_every_dashboard_number_reconciles_to_its_source_report():
    for role in DB.ROLES:
        rec = DB.reconcile(role)
        assert rec, role
        bad = [r for r in rec if not r["ok"]]
        assert not bad, bad
    keys = {t["key"] for t in DB.dashboard("MD")["tiles"]}
    assert {"collected", "nrw", "payroll_cost"} <= keys                    # the MD's 7:00 phone screen
    pc = next(t for t in DB.dashboard("FINANCE")["tiles"] if t["key"] == "payroll_cost")
    assert "budget" in pc


def test_a_scheduled_report_goes_only_to_users_allowed_to_see_its_data():
    owner, fin, op = _user("Finance manager"), _user("Finance manager"), _user("Plant operator")
    noemail = _user("Finance manager", email=False)
    r = BL.save({"name": f"Collections by channel {secrets.token_hex(2)}", "spec": {"dataset": "payments", "group_by": ["channel"],
                 "measures": [{"field": "amount", "agg": "sum"}], "filters": [{"field": "paid_on", "op": "relative", "value": "last_month"}]}}, owner)
    with pytest.raises(HTTPException):
        BL.save({"name": "x", "spec": {"dataset": "payments"}}, op)          # cannot even save a report on data it may not see
    s = SC.save({"report_id": r["id"], "frequency": "MONTHLY", "monthday": 1, "hour": 7, "format": "XLSX", "recipients": [fin, op, noemail]}, owner)
    nr = s["next_run"].astimezone(EAT)
    assert nr.day == 1 and nr.hour == 7 and nr > datetime.now(EAT)
    out = {d["username"]: d for d in SC.deliver(s["id"])}
    assert out[fin]["status"] == "SENT" and out[fin]["doc_id"]
    assert out[op]["status"] == "SKIPPED" and "not allowed" in out[op]["note"] and not out[op]["doc_id"]
    assert out[noemail]["status"] == "KEPT"
    assert not db.fetch_one("SELECT 1 FROM rpt_deliveries WHERE schedule_id=%s AND username=%s AND doc_id IS NOT NULL", (s["id"], op))
    w = SC.next_run({"frequency": "WEEKLY", "weekday": 0, "hour": 7}, datetime(2026, 12, 13, 9, 0, tzinfo=EAT))
    assert w == datetime(2026, 12, 14, 7, 0, tzinfo=EAT)
    assert SC.next_run({"frequency": "MONTHLY", "monthday": 1, "hour": 7}, datetime(2026, 12, 1, 6, 0, tzinfo=EAT)) == datetime(2026, 12, 1, 7, 0, tzinfo=EAT)


def test_the_wasreb_pack_works_out_each_indicator_from_the_systems_data():
    PK.save_settings({"service_area_population": 250000}, "pytest")
    p = PK.wasreb(date(2026, 7, 1), date(2026, 12, 31))
    ind = {i["indicator"]: i for i in p["indicators"]}
    assert ind["Water coverage"]["value"] == round(100 * ind["Water coverage"]["numerator"] / 250000, 1)
    m = ind["Metering ratio"]
    assert m["value"] == (round(100 * m["numerator"] / m["denominator"], 1) if m["denominator"] else None)
    assert all(i["source"] for i in p["indicators"]) and p["missing"] == [i["indicator"] for i in p["indicators"] if i["value"] is None]
    assert PK.wasreb_xlsx(p)[:2] == b"PK" and PK.wasreb_pdf(p)[:4] == b"%PDF"
    assert PK.board_pack(date(2026, 7, 1), date(2026, 12, 31))[:4] == b"%PDF"


# ================================================================================================ phase gates
def test_a_gate_runs_live_and_only_its_owner_signs_it_while_it_passes():
    m = date(2990 + secrets.randbelow(9), 1 + secrets.randbelow(12), 1)
    end = (m.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    accts = [r["account_no"] for r in db.fetch_all("SELECT DISTINCT account_no FROM gl_posting_lines LIMIT 25")]
    bal = P.account_balances(accts, end)
    owner, other = _user("Finance manager"), _user("Finance manager")
    try:
        bad_csv = "account_no,balance\n" + "\n".join(f"{a},{bal.get(a, Decimal(0)) + (1 if i == 0 else 0)}" for i, a in enumerate(accts))
        G.import_bc_tb(m, bad_csv, "pytest")
        db.execute("DELETE FROM gate_bc_tb WHERE month<>%s AND month >= '2990-01-01'", (m,))
        g = G.run(1)
        assert not g["passed"] and any(accts[0] in p for p in g["problems"])
        G.set_owner(1, owner, "pytest")
        with pytest.raises(HTTPException) as e:
            G.sign(1, owner)                                                  # not while it fails
        assert e.value.status_code == 409
        good_csv = "account_no,balance\n" + "\n".join(f"{a},{bal.get(a, Decimal(0))}" for a in accts)
        G.import_bc_tb(m, good_csv, "pytest")
        others = db.fetch_all("SELECT DISTINCT month FROM gate_bc_tb WHERE month<>%s", (m,))
        if not others:
            assert G.run(1)["passed"]
            with pytest.raises(HTTPException) as e:
                G.sign(1, other)                                              # only the named owner
            assert e.value.status_code == 403
            s = G.sign(1, owner, "agreed with the auditors")
            assert s["signoff"]["signed_by"] == owner and s["signoff"]["evidence"]["evidence"]
            G.withdraw(1, owner, "re-run after the March close")
            assert G.run(1)["signoff"] is None
    finally:
        db.execute("DELETE FROM gate_bc_tb WHERE month=%s", (m,))
    st = G.status()
    assert [g["phase"] for g in st] == [0, 1, 2, 3, 4] and all("evidence" in g and "problems" in g for g in st)


# ================================================================================================ backups
@pytest.fixture()
def small_db(tmp_path, monkeypatch):
    """A small database to back up (the test database itself is too big to dump in a test)."""
    p = dict(config.DB_PARAMS)
    name = f"bk_src_{secrets.token_hex(3)}"
    admin = dict(host=p["host"], port=p["port"], user=p["user"], password=p.get("password"), dbname="postgres", autocommit=True)
    with psycopg.connect(**admin) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    with psycopg.connect(**{**admin, "dbname": name}) as c:
        c.execute("CREATE TABLE cis_accounts (acc_no TEXT PRIMARY KEY, name TEXT)")
        c.execute("CREATE TABLE sys_users (id SERIAL PRIMARY KEY, username TEXT)")
        c.execute("INSERT INTO cis_accounts SELECT 'A'||g, 'Customer '||g FROM generate_series(1, 500) g")
        c.execute("INSERT INTO sys_users (username) VALUES ('a'), ('b')")
    monkeypatch.setattr(config, "DB_PARAMS", {**p, "dbname": name})
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("BACKUP_COPY_DIR", str(tmp_path / "copy"))
    monkeypatch.setenv("BACKUP_PASSPHRASE", "correct horse battery staple")
    datadir = tmp_path / "data"
    (datadir / "uploads").mkdir(parents=True)
    (datadir / "uploads" / "scan.pdf").write_bytes(b"%PDF-1.4 test")
    monkeypatch.setattr(config, "DATA_DIR", datadir)
    yield name
    with psycopg.connect(**admin) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'DROP DATABASE IF EXISTS "{name}_restoretest" WITH (FORCE)')


def test_a_manual_backup_is_checked_encrypted_copied_and_restores(small_db, tmp_path):
    db.execute("UPDATE bk_backups SET status='FAILED', error='stale test row' WHERE status='RUNNING'")
    K.save_settings({"include_files": True, "encrypt": True, "copy": True}, "pytest")
    b = K.run_backup("MANUAL", "pytest", wait=True)
    assert b["status"] == "OK", b["error"]
    assert b["encrypted"] and b["db_file"].endswith(".dump.enc") and b["files_file"].endswith(".tar.gz.enc")
    assert b["tables"] == 2 and b["counts"] == {"cis_accounts": 500, "sys_users": 2}
    assert (tmp_path / "copy" / b["db_file"]).exists() and b["copied_to"] == str(tmp_path / "copy")
    assert K.verify(b["id"])["ok"]
    r = K.test_restore(b["id"], "pytest")
    assert r["ok"] and r["counts"]["cis_accounts"] == 500, r
    # decrypting by hand gives a dump pg_restore reads; a wrong passphrase does not
    out = tmp_path / "plain.dump"
    crypto.decrypt_file(str(tmp_path / "bk" / b["db_file"]), str(out), "correct horse battery staple")
    assert K._dump_tables(out) == 2
    with pytest.raises(Exception):
        crypto.decrypt_file(str(tmp_path / "bk" / b["db_file"]), str(tmp_path / "x"), "wrong")
    # a damaged copy is caught
    with open(tmp_path / "copy" / b["db_file"], "r+b") as f:
        f.seek(100)
        f.write(b"XX")
    assert not K.verify(b["id"])["ok"]
    p = K.download_path(b["id"], "db", "pytest", "10.0.0.1")
    assert p.name == b["db_file"] and db.fetch_one("SELECT 1 FROM bk_events WHERE backup_id=%s AND kind='DOWNLOAD'", (b["id"],))


def test_a_failed_backup_alerts_and_the_daily_one_starts_at_its_time(small_db, monkeypatch):
    db.execute("UPDATE bk_backups SET status='FAILED', error='stale test row' WHERE status='RUNNING'")
    monkeypatch.setattr(config, "DB_PARAMS", {**config.DB_PARAMS, "dbname": "no_such_database_x"})
    b = K.run_backup("MANUAL", "pytest", wait=True)
    assert b["status"] == "FAILED" and "pg_dump" in b["error"] or "no_such_database_x" in (b["error"] or "")
    assert db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='BACKUP_FAILED' AND resolved_at IS NULL")
    monkeypatch.setattr(config, "DB_PARAMS", {**config.DB_PARAMS, "dbname": small_db})
    now = datetime.now(EAT)
    db.execute("DELETE FROM bk_backups WHERE kind='SCHEDULED' AND (started_at AT TIME ZONE 'Africa/Nairobi')::date=%s", (now.date(),))
    early = (now - timedelta(minutes=5)).strftime("%H:%M") if now.hour or now.minute >= 5 else "00:00"
    K.save_settings({"enabled": True, "time": early, "days": K.DAYS}, "pytest")
    t = K.tick(now)
    assert t["started"]
    for _ in range(120):
        if K.get(t["started"])["status"] != "RUNNING":
            break
        time.sleep(0.5)
    assert K.get(t["started"])["status"] == "OK" and K.get(t["started"])["kind"] == "SCHEDULED"
    assert K.tick(now)["started"] is None                                   # once a day
    assert not db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='BACKUP_FAILED' AND resolved_at IS NULL")
    K.save_settings({"time": "01:30"}, "pytest")
    with pytest.raises(HTTPException):
        K.save_settings({"time": "25:00"}, "pytest")


def test_retention_keeps_dailies_weeklies_monthlies_and_manual_ones():
    base = datetime(2026, 12, 13, 2, 0, tzinfo=EAT)
    rows = [{"id": i, "kind": "SCHEDULED", "status": "OK", "started_at": base - timedelta(days=i)} for i in range(400)]
    rows += [{"id": 1000 + i, "kind": "MANUAL", "status": "OK", "started_at": base - timedelta(hours=i)} for i in range(15)]
    keep = K.keep_set(rows, {"keep_daily": 14, "keep_weekly": 8, "keep_monthly": 12, "keep_manual": 10})
    assert set(range(14)) <= keep                                           # the last fourteen days
    weeks = {tuple((base - timedelta(days=i)).isocalendar())[:2] for i in keep if i < 1000}
    months = {((base - timedelta(days=i)).year, (base - timedelta(days=i)).month) for i in keep if i < 1000}
    assert len(weeks) >= 8 and len(months) == 12
    assert len([i for i in keep if i >= 1000]) == 10 and 1014 not in keep
    assert 399 not in keep


def test_access_for_reporting_gates_and_backups():
    assert auth.classify("POST", "/api/insight/builder/preview") == ("report_builder", "view")
    assert auth.classify("GET", "/api/insight/dashboards/MD") == ("dashboard", "view")
    assert auth.classify("GET", "/api/insight/packs/wasreb") == ("waris", "view")
    assert auth.classify("GET", "/api/admin/backups/3/download/db") == ("backup_download", "view")
    assert auth.classify("POST", "/api/admin/backups/run") == ("backups", "add")
    assert auth.classify("POST", "/api/admin/phase-gates/1/sign") == ("phase_gates", "add")
    mgmt = db.fetch_one("SELECT rights FROM sys_profiles WHERE name='Management (view only)'")["rights"]
    assert "backup_download" not in mgmt and "view" in mgmt.get("backups", [])   # seeing backups is not taking them home
    from app import mobile
    assert "dashboard" in mobile.FEATURES


def test_the_integration_guide_lists_every_endpoint_and_connector():
    from pathlib import Path
    from app import integration_docs as ID
    md = ID.markdown()
    eps = ID.endpoints()
    assert eps and all(e["path"] in md for e in eps)
    assert any(e["path"] == "/api/public/mpesa/c2b/{token}" and e["auth"] == "token in the path" for e in eps)
    assert any(e["path"].startswith("/api/integration/v1/") and e["auth"] == "X-CRM-Key header" for e in eps)
    for c in ID.connectors():
        assert f"`{c['key']}`" in md
        for s in c["secrets"]:
            assert s in md
    committed = (Path(__file__).resolve().parents[2] / "docs" / "INTEGRATIONS.md").read_text(encoding="utf-8")
    missing = [e["path"] for e in eps if e["path"] not in committed]
    assert not missing, f"Regenerate docs/INTEGRATIONS.md (python -m app.integration_docs): {missing[:5]}"
    import os
    for v in ("MPESA_CONSUMER_SECRET", "AT_API_KEY", "BACKUP_PASSPHRASE"):
        if os.getenv(v):
            assert os.getenv(v) not in md                                     # names only, never values
