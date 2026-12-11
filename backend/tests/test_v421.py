"""v4.21: the integration hub and KRA eTIMS.

Roadmap acceptance tests: the same M-Pesa callback received three times posts one receipt; a provider outage queues messages and
drains them in order when it returns; secrets never appear in logs; every bill has an eTIMS number or sits in the retry queue; a
credit note always references the original invoice; bulk signing is fast enough for a 20,000-bill night run.
Every connector a test switches on is put back afterwards."""
import base64
import io
import json
import logging
import os
import secrets
import time
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("HUB_MASTER_KEY", base64.b64encode(b"k" * 32).decode())

from app import db  # noqa: E402
from app.approvals import service as AS  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.etims import core as E, gava  # noqa: E402
from app.hub import core as hub, sms, vault  # noqa: E402
from app.hub.core import Connector  # noqa: E402
from app.main import app  # noqa: E402

TOUCHED = ["sms_sim", "sms_sim2", "etims_vscu", "etims_oscu", "kra_gava", "mpesa_c2b", "bank_test"]


@pytest.fixture(autouse=True)
def clean_hub():
    yield
    for k in TOUCHED:
        db.execute("DELETE FROM hub_connectors WHERE key=%s", (k,))
        db.execute("DELETE FROM hub_breakers WHERE connector=%s", (k,))
    db.execute("DELETE FROM etims_cursors WHERE source LIKE 'TEST%%'")
    db.execute("UPDATE hub_outbox SET status='CANCELLED' WHERE connector='etims' AND status IN ('QUEUED','RETRYING')")
    db.execute("UPDATE etims_docs SET status='EXCLUDED', hold_reason='test cleanup' WHERE status IN ('QUEUED','HELD') AND source LIKE 'TEST%%'")


def _on(key, mode="SIMULATOR", **settings):
    return hub.configure(key, {"enabled": True, "mode": mode, "settings": settings}, "pytest")


def _user(profile: str) -> tuple[str, str]:
    name, pw = f"ph{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
    return name, pw


# second simulated SMS provider for the fallback test
SIM2: list[dict] = []
hub.register(Connector("sms_sim2", "Second SMS simulator (tests)", "MESSAGING", "sms", send=lambda c, s, p, op: SIM2.append(p) or {"ref": f"S2-{len(SIM2)}"}))


# ------------------------------------------------------------------------------------------------ the vault and the logs
def test_secrets_are_encrypted_and_never_shown_or_logged(caplog):
    vault.put("SMS_SIM_KEY", "sk-live-very-secret-9931", "pytest", "sms_sim")
    raw = db.fetch_one("SELECT value_enc FROM hub_secrets WHERE name='SMS_SIM_KEY'")["value_enc"]
    assert b"very-secret" not in bytes(raw)
    assert vault.get("SMS_SIM_KEY") == "sk-live-very-secret-9931"
    hub.install_log_redaction()
    caplog.set_level(logging.INFO)
    logging.getLogger("anything").warning("calling with key sk-live-very-secret-9931 and Authorization: Bearer abcdefghijklmnop")
    assert "very-secret" not in caplog.text and "abcdefghijklmnop" not in caplog.text
    _on("sms_sim", simulate_down=True)                      # the simulator's error message carries the key …
    with pytest.raises(hub.Unavailable):
        sms.send("254712000111", "hello")
    err = db.fetch_one("SELECT error FROM hub_calls WHERE connector='sms_sim' ORDER BY id DESC LIMIT 1")["error"]
    assert "very-secret" not in err and "***" in err      # … which never reaches the call log
    admin, pw = _user("Administrator")
    c = TestClient(app)
    c.post("/api/auth/login", json={"username": admin, "password": pw})
    body = c.get("/api/hub").text
    assert "very-secret" not in body and "…931" in body      # the hint only
    vault.clear("SMS_SIM_KEY")


# ------------------------------------------------------------------------------------------------ SMS: outage, order, fallback
def test_an_outage_queues_messages_and_they_drain_in_order_when_it_returns():
    from app.cis.messaging import queue_sms, send_queued
    _on("sms_sim", simulate_down=True)
    tag = secrets.token_hex(3)
    with db.connect() as conn:
        ids = [queue_sms(conn, f"07{secrets.randbelow(10**8):08d}", f"bill {tag} {i}", None, "bill", "pytest") for i in range(500)]
    out = send_queued(1000)
    assert out["sent"] == 0 and "paused" in out.get("waiting", "")
    st = db.fetch_all("SELECT status, attempts FROM cis_sms_outbox WHERE id = ANY(%s)", (ids,))
    assert all(r["status"] == "QUEUED" and r["attempts"] == 0 for r in st)    # nothing lost, no attempt spent on the outage
    _on("sms_sim", simulate_down=False)
    sms.SIM_SENT.clear()
    send_queued(5000)
    mine = [p["message"] for p in sms.SIM_SENT if f"bill {tag} " in p["message"]]
    assert mine == [f"bill {tag} {i}" for i in range(500)]                    # every one, in order
    assert db.fetch_one("SELECT count(*) n FROM cis_sms_outbox WHERE id = ANY(%s) AND status='SENT'", (ids,))["n"] == 500


def test_the_second_provider_takes_over_and_the_breaker_opens():
    _on("sms_sim", simulate_down=True)
    hub.configure("sms_sim2", {"enabled": True, "mode": "SIMULATOR", "priority": 200}, "pytest")
    SIM2.clear()
    for i in range(4):
        provider, _ = sms.send("254712000222", f"x{i}")
        assert provider == "sms_sim2"
    assert hub.breaker("sms_sim")["state"] == "OPEN"                          # tried three times, then skipped
    assert db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='PROVIDER_DOWN' AND connector='sms_sim' AND resolved_at IS NULL")
    calls = db.fetch_one("SELECT count(*) n FROM hub_calls WHERE connector='sms_sim' AND at > now() - interval '1 minute'")["n"]
    sms.send("254712000222", "y")
    assert db.fetch_one("SELECT count(*) n FROM hub_calls WHERE connector='sms_sim' AND at > now() - interval '1 minute'")["n"] == calls


# ------------------------------------------------------------------------------------------------ inbound
def test_the_same_mpesa_callback_three_times_posts_one_receipt(monkeypatch):
    monkeypatch.setenv("MPESA_CALLBACK_TOKEN", "cb-token-123456")
    acc = db.fetch_one("SELECT acc_no FROM cis_accounts WHERE status='ON' ORDER BY acc_no LIMIT 1")["acc_no"]
    tx = "QX" + secrets.token_hex(4).upper()
    body = {"TransactionType": "Pay Bill", "TransID": tx, "TransTime": "20261208101500", "TransAmount": "150.00", "BusinessShortCode": "522522",
            "BillRefNumber": acc, "MSISDN": "254712345678", "FirstName": "JANE"}
    c = TestClient(app)
    for _ in range(3):
        r = c.post("/api/public/mpesa/c2b/cb-token-123456", json=body)
        assert r.status_code == 200 and r.json()["ResultCode"] == 0
    assert db.fetch_one("SELECT count(*) n FROM cis_payment_inbox WHERE channel_txn=%s", (tx,))["n"] == 1
    rows = db.fetch_all("SELECT status FROM hub_inbound WHERE connector='mpesa_c2b' AND external_ref=%s ORDER BY id", (tx,))
    assert [r["status"] for r in rows] == ["PROCESSED", "DUPLICATE", "DUPLICATE"]
    receipts = db.fetch_one("SELECT receipt_no FROM cis_payment_inbox WHERE channel_txn=%s", (tx,))["receipt_no"]
    if receipts:
        assert db.fetch_one("SELECT count(*) n FROM cis_payments WHERE receipt_no=%s", (receipts,))["n"] == 1
    # the allow-list, when enforced, refuses other addresses and keeps the refused call
    hub.configure("mpesa_c2b", {"enabled": True, "mode": "LIVE", "settings": {"enforce_ip_allowlist": True, "ip_allowlist": "196.201.214.200"}}, "pytest")
    tx2 = "QY" + secrets.token_hex(4).upper()
    assert c.post("/api/public/mpesa/c2b/cb-token-123456", json={**body, "TransID": tx2}).status_code == 403
    assert db.fetch_one("SELECT status FROM hub_inbound WHERE external_ref=%s", (tx2,))["status"] == "REJECTED"
    assert not db.fetch_one("SELECT 1 FROM cis_payment_inbox WHERE channel_txn=%s", (tx2,))


def test_signed_partner_callbacks_and_replay(monkeypatch):
    import hashlib
    import hmac
    seen = []
    hub.register(Connector("bank_test", "Bank callbacks (tests)", "BANKS", "bank_in", "IN"))
    hub.INBOUND["bank_test"] = lambda body, row: seen.append(body["amount"]) or {"booked": body["amount"]}
    monkeypatch.setenv("BANK_TEST_WEBHOOK_SECRET", "whsec-77")
    c = TestClient(app)
    raw = json.dumps({"id": "EVT-" + secrets.token_hex(3), "amount": 5000}).encode()
    good = hmac.new(b"whsec-77", raw, hashlib.sha256).hexdigest()
    assert c.post("/api/public/hub/bank_test", content=raw, headers={"X-Signature": "00" * 32, "Content-Type": "application/json"}).status_code == 403
    r = c.post("/api/public/hub/bank_test", content=raw, headers={"X-Signature": good, "Content-Type": "application/json"})
    assert r.status_code == 200 and not r.json()["duplicate"] and seen == [5000]
    r2 = c.post("/api/public/hub/bank_test", content=raw, headers={"X-Signature": good, "Content-Type": "application/json"})
    assert r2.json()["duplicate"] and seen == [5000]                       # stored, not processed twice
    out = hub.replay(r.json()["id"], "pytest")                              # an authorised replay processes it again
    assert out["result"] == {"booked": 5000} and seen == [5000, 5000]


# ------------------------------------------------------------------------------------------------ eTIMS
TODAY = date.today()


def _etims(**s):
    _on("etims_vscu", tin="P051111111A", bhf_id="00", start_date=(TODAY - timedelta(days=1)).isoformat(), **s)


def _item(key: str, tax="A") -> str:
    a, b = _user("Administrator"), _user("Administrator")
    E.propose_item(key, {"description": f"Test {key}", "treatment": "SUPPLY", "item_cls_cd": "83101500", "tax_ty_cd": tax}, a[0])
    with pytest.raises(HTTPException) as e:
        E.approve_item(key, a[0])                                           # the person who proposed it
    assert e.value.status_code == 403
    return E.approve_item(key, b[0])["item_cd"]


FEED: list[dict] = []


@E.source("TEST", "Test documents")
def _feed(cursor, start, limit):
    out = list(FEED)
    FEED.clear()
    return out, (cursor or "0")


def _doc(kind="SALE", amount=1000, key="BILL:WATER", original=None, ref=None, channel="VSCU"):
    ref = ref or f"T{secrets.token_hex(5).upper()}"
    FEED.append({"ref": ref, "kind": kind, "channel": channel, "date": TODAY, "acc_no": "TEST", "cust_name": "Test customer",
                 "lines": [{"item_key": key, "name": "Water", "qty": 1, "amount": amount}], "original": ("TEST", original) if original else None})
    E.sync()
    return db.fetch_one("SELECT * FROM etims_docs WHERE source='TEST' AND source_ref=%s", (ref,))


def test_item_map_needs_a_second_person_and_holds_documents_until_approved():
    _etims()
    key = f"TEST:{secrets.token_hex(3).upper()}"
    a, _ = _user("Administrator")
    E.propose_item(key, {"description": "Test item", "treatment": "SUPPLY", "item_cls_cd": "83101500", "tax_ty_cd": "B"}, a)
    d = _doc(key=key)
    assert d["status"] == "HELD" and "approval" in d["hold_reason"]
    b, _ = _user("Administrator")
    it = E.approve_item(key, b)
    assert it["status"] == "APPROVED" and it["item_cd"].startswith("KE3NTU")
    hub.process("etims")
    d = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (d["id"],))
    assert d["status"] == "SIGNED" and d["rcpt_sign"] and d["sdc_id"] and d["inv_no"]
    body = d["request"]
    assert body["taxblAmtB"] == 1000 and abs(body["taxAmtB"] - 137.93) < 0.01 and body["taxRtB"] == 16   # 16% inside 1,000
    assert E.signature("TEST", d["source_ref"])["qr"].endswith(d["rcpt_sign"])


def test_a_credit_note_always_references_its_original_invoice():
    _etims()
    key = f"TEST:{secrets.token_hex(3).upper()}"
    _item(key)
    inv = _doc(amount=3000, key=key)
    cn = _doc(kind="CREDIT_NOTE", amount=1000, key=key, original=inv["source_ref"])
    assert cn["original_id"] == inv["id"]
    if inv["status"] != "SIGNED":
        assert cn["status"] == "HELD" and "original" in cn["hold_reason"]
    hub.process("etims")
    hub.process("etims")
    inv = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (inv["id"],))
    cn = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (cn["id"],))
    assert inv["status"] == cn["status"] == "SIGNED"
    assert cn["request"]["rcptTyCd"] == "R" and cn["request"]["orgInvcNo"] == inv["inv_no"]
    orphan = _doc(kind="CREDIT_NOTE", amount=10, key=key, original="NO-SUCH-INVOICE")
    assert orphan["status"] == "HELD"                                       # never sent without its original


def test_an_etims_outage_queues_bills_and_the_oscu_takes_over():
    _etims(simulate_down=True)
    key = f"TEST:{secrets.token_hex(3).upper()}"
    _item(key)
    docs = [_doc(amount=500 + i, key=key) for i in range(5)]
    for _ in range(4):
        hub.process("etims")
    st = db.fetch_all("SELECT status, inv_no FROM etims_docs WHERE id = ANY(%s) ORDER BY id", ([d["id"] for d in docs],))
    assert all(r["status"] == "QUEUED" for r in st)                         # waiting, not failed, not lost
    assert hub.breaker("etims_vscu")["state"] == "OPEN"
    _on("etims_oscu", tin="P051111111A", bhf_id="00")                       # the fallback
    hub.process("etims")
    st = db.fetch_all("SELECT status, signed_via, inv_no FROM etims_docs WHERE id = ANY(%s) ORDER BY id", ([d["id"] for d in docs],))
    assert all(r["status"] == "SIGNED" and r["signed_via"] == "etims_oscu" for r in st)
    nos = [r["inv_no"] for r in st]
    assert nos == sorted(nos)                                               # in order, one number each


def test_unsigned_for_an_hour_raises_an_alert():
    _etims(simulate_down=True)
    key = f"TEST:{secrets.token_hex(3).upper()}"
    _item(key)
    d = _doc(key=key)
    db.execute("UPDATE etims_docs SET created_at=now() - interval '2 hours' WHERE id=%s", (d["id"],))
    hub.run_job("etims_unsigned")
    assert db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='ETIMS_UNSIGNED' AND resolved_at IS NULL")
    db.execute("UPDATE etims_docs SET status='EXCLUDED' WHERE status IN ('QUEUED','HELD','FAILED') AND created_at < now() - interval '1 hour'")
    hub.run_job("etims_unsigned")
    assert not db.fetch_one("SELECT 1 FROM hub_alerts WHERE code='ETIMS_UNSIGNED' AND resolved_at IS NULL")


def test_bulk_signing_rate():
    _etims()
    key = f"TEST:{secrets.token_hex(3).upper()}"
    _item(key)
    n = 300
    for i in range(n):
        FEED.append({"ref": f"B{secrets.token_hex(5)}{i}", "kind": "SALE", "channel": "VSCU", "date": TODAY, "acc_no": "TEST", "cust_name": "Bulk",
                     "lines": [{"item_key": key, "name": "Water", "qty": 1, "amount": 900}]})
    E.sync()
    t0 = time.monotonic()
    hub.process("etims", limit=n + 50)
    secs = time.monotonic() - t0
    signed = db.fetch_one("SELECT count(*) n FROM etims_docs WHERE source='TEST' AND cust_name='Bulk' AND status='SIGNED' AND signed_at > now() - interval '5 minutes'")["n"]
    assert signed >= n
    per_hour = n / secs * 3600
    assert per_hour > 20000 / 6, f"{per_hour:,.0f} documents an hour"      # 20,000 within a 6-hour night, with room to spare


def test_customer_invoices_become_etims_documents_from_go_live():
    from app.cis import etims_feed  # noqa: F401 - registers the sources
    inv = db.fetch_one("SELECT * FROM cis_invoices WHERE status='ISSUED' AND kind='PERIODIC' ORDER BY id DESC LIMIT 1")
    _on("etims_vscu", tin="P051111111A", bhf_id="00", start_date=inv["inv_date"].isoformat())
    db.execute("""INSERT INTO etims_cursors (source, cursor) VALUES ('CIS_INVOICE', %s), ('CIS_NOTE', '999999999'), ('CIS_CANCEL', '2999-01-01T00:00:00+00:00')
                  ON CONFLICT (source) DO UPDATE SET cursor=EXCLUDED.cursor""", (str(inv["id"] - 1),))
    try:
        E.sync()
        d = db.fetch_one("SELECT * FROM etims_docs WHERE source='CIS_INVOICE' AND source_ref=%s", (inv["invoice_no"],))
        assert d and d["channel"] == "VSCU" and all(x["item_key"].startswith("BILL:") for x in d["lines"])
        assert d["status"] in ("HELD", "QUEUED", "SIGNED", "EXCLUDED")       # held until the tax adviser approves the bill types
        assert E.signed_refs("CIS_INVOICE", [inv["invoice_no"]])[inv["invoice_no"]] == d["status"]
        assert E.hold_bills()
    finally:
        db.execute("DELETE FROM etims_cursors WHERE source IN ('CIS_INVOICE','CIS_NOTE','CIS_CANCEL')")
        db.execute("DELETE FROM etims_docs WHERE source='CIS_INVOICE' AND source_ref=%s AND status <> 'SIGNED'", (inv["invoice_no"],))


def test_the_bill_carries_the_kra_signature():
    _etims()
    key = f"TEST:{secrets.token_hex(3).upper()}"
    _item(key)
    ref = f"INV{secrets.token_hex(4).upper()}"
    db.execute("""INSERT INTO etims_docs (source, source_ref, kind, doc_date, lines, total, status, rcpt_no, intrl_data, rcpt_sign, sdc_id, inv_no, signed_at)
                  VALUES ('CIS_INVOICE', %s, 'SALE', current_date, '[]', 100, 'SIGNED', 77, 'ABCDEF', 'SIGN1234', 'KRACU0300000001', nextval('etims_inv_seq'), now())""", (ref,))
    from app.documents import _etims_block
    blk = _etims_block(ref, 500)
    assert blk and "KRACU0300000001" in str(blk[-1]._cellvalues[0][1].text)


# ------------------------------------------------------------------------------------------------ reconciliation, KRA checks, certification
def test_itax_reconciliation():
    _etims()
    key = f"TEST:{secrets.token_hex(3).upper()}"
    _item(key)
    a, b, c = _doc(amount=100, key=key), _doc(amount=200, key=key), _doc(amount=300, key=key)
    hub.process("etims")
    rows = {r["id"]: r for r in db.fetch_all("SELECT id, inv_no FROM etims_docs WHERE id = ANY(%s)", ([a["id"], b["id"], c["id"]],))}
    csv = "Invoice No,Invoice Date,Total Amount\n" + f"{rows[a['id']]['inv_no']},{TODAY},100.00\n{rows[b['id']]['inv_no']},{TODAY},250.00\n99999991,{TODAY},40\n"
    res = E.reconcile(csv.encode(), "schedule.csv", TODAY.isoformat()[:7], "pytest")
    assert any(x["inv_no"] == str(rows[b["id"]]["inv_no"]) for x in res["differ"])
    assert any(x["inv_no"] == str(rows[c["id"]]["inv_no"]) for x in res["only_ours"])
    assert any(x["inv_no"] == "99999991" for x in res["only_itax"])


def test_kra_pin_and_tcc_checks():
    _on("kra_gava")
    r = gava.check("PIN", "p051234567x", "pytest")
    assert r["ok"] and r["result"]["name"]
    assert not gava.check("TCC", "P051234567X", "pytest", "KRATCC2026000")["ok"]
    assert gava.check("TCC", "P051234567X", "pytest", "KRATCC2026123")["ok"]
    with pytest.raises(HTTPException):
        gava.check("PIN", "12345", "pytest")
    assert gava.last("TCC", "P051234567X")["ok"]


def test_certification_script_in_the_simulator():
    _etims()
    _item(f"TEST:{secrets.token_hex(3).upper()}")
    run = E.certify("pytest")
    assert run["failed"] == 0 and run["passed"] == 7, run["steps"]
    assert db.fetch_one("SELECT dms_id FROM etims_cert_runs WHERE id=%s", (run["id"],))["dms_id"]
    assert vault.get("ETIMS_CMC_KEY_VSCU")                                 # the device key went into the vault
    vault.clear("ETIMS_CMC_KEY_VSCU")
