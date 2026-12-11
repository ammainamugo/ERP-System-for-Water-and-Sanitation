"""v4.10: units, map headers, leads (who it comes from, nearest route, Customer care link), account requests with field-level
audit, the staged closure (final bill, meter to store, deposit moved with the customer's code, approval) and closed
accounts on the customer apps."""
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db
from app.cis import closures as CL, marketing as M, requests as RQ
from app.units import label, normalize


def test_units_one_way():
    assert [normalize(u) for u in ["Ksh", "Ksh.", "kes", "M3", "m3", "KWH", "No", "#", "Ksh/M3", "KWH/M3", "ksh/No"]] == \
        ["KES", "KES", "KES", "m³", "m³", "kWh", "No.", "No.", "KES/m³", "kWh/m³", "KES/No."]
    assert normalize("Day of month") == "Day of month" and normalize(None) is None
    assert label("Consumption (m3) Ksh 200") == "Consumption (m³) KES 200"
    bad = db.fetch_one(r"SELECT count(*) n FROM kpi_defs WHERE unit ~* '(ksh|^m3$|/m3|kwh)' AND unit !~ '(KES|kWh|m³)'")["n"]
    assert bad == 0


def test_tile_servers_get_the_referer():
    from app.main import app
    r = TestClient(app).get("/api/public/access-points")
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_nearest_route_is_sorted_by_distance():
    a = db.fetch_one("SELECT latitude, longitude, zone, route FROM cis_accounts WHERE latitude IS NOT NULL AND latitude <> 0 AND route IS NOT NULL LIMIT 1")
    r = M.nearest(float(a["latitude"]), float(a["longitude"]))
    assert r["best"]["metres"] == 0
    assert [x["metres"] for x in r["routes"]] == sorted(x["metres"] for x in r["routes"])


def test_lead_request_from_carries_into_the_application():
    with pytest.raises(HTTPException):
        M.save_lead({"name": "X", "phone": "0700000001", "request_from": "ALIEN", "force": True}, "alice")
    z = db.fetch_one("SELECT s.zone, s.route, zm.scheme FROM cis_schemes s JOIN zone_map zm ON zm.zone=s.zone WHERE s.active LIMIT 1")
    r = M.save_lead({"name": "County office", "phone": "0700000002", "request_from": "GOVERNMENT", "zone": z["zone"], "route": z["route"], "force": True}, "alice")
    ld = db.fetch_one("SELECT scheme, route FROM cis_leads WHERE id=%s", (r["id"],))
    assert ld["scheme"] == z["scheme"] and ld["route"] == z["route"]           # scheme filled from the route
    c = M.convert(r["id"])
    assert c["prefill"]["applicant_type"] == "GOVERNMENT" and c["prefill"]["category"] == "GOVERNMENT"
    assert c["prefill"]["scheme"] == z["scheme"] and c["prefill"]["route"] == z["route"]


def test_lead_and_customer_care_are_linked_both_ways():
    r = M.save_lead({"name": "Linked lead", "phone": "0700000003", "request_from": "TENANT", "force": True}, "alice")
    t = M.to_customer_care(r["id"], "alice")
    assert M.to_customer_care(r["id"], "alice") == {"ref": t["ref"], "existing": True}
    M.add_activity(r["id"], {"kind": "CALL", "outcome": "site visit booked"}, "alice")
    notes = db.fetch_all("SELECT c.body FROM crm.comment c JOIN crm.ticket t ON t.id=c.ticket_id WHERE t.ref=%s", (t["ref"],))
    assert any("site visit booked" in n["body"] for n in notes)                  # the lead's step is noted on the ticket
    from app.crm import tickets as T
    k = T.create({"subcategory": "CON-NEW-FU", "contact_name": "Walk-in enquirer", "contact_phone": "0700000004",
                  "short_message": "wants a new water connection", "force": True}, "alice", "WALK_IN", strict=False)
    ref = k.get("ref") or k["ticket"]["ref"]
    assert db.fetch_one("SELECT source FROM cis_leads WHERE crm_ticket=%s", (ref,))["source"] == "CUSTOMER_CARE"


FREE = """FROM cis_accounts WHERE status='ON' AND acc_no NOT IN (SELECT acc_no FROM cis_terminations)
          AND acc_no NOT IN (SELECT acc_no FROM cis_requests WHERE kind='CLOSURE')"""


def _two_accounts():
    """Two live accounts with a phone, a meter and a reading. Each run of these tests closes accounts, so on a database that has
    run them many times the test gives two more live accounts what it needs rather than run out."""
    q = f"SELECT acc_no {FREE} AND mobile IS NOT NULL AND meter_no IS NOT NULL AND last_reading IS NOT NULL ORDER BY acc_no DESC LIMIT 2"
    rows = db.fetch_all(q)
    if len(rows) < 2:
        db.execute(f"""UPDATE cis_accounts SET mobile=coalesce(mobile, '0712' || lpad((random()*999999)::int::text, 6, '0')),
                           meter_no=coalesce(meter_no, 'TM' || acc_no), last_reading=coalesce(last_reading, 100)
                       WHERE acc_no IN (SELECT acc_no {FREE} ORDER BY acc_no DESC LIMIT 2)""")
        rows = db.fetch_all(q)
    return rows[0]["acc_no"], rows[1]["acc_no"]


def test_details_update_is_audited_field_by_field():
    acc, _ = _two_accounts()
    with pytest.raises(HTTPException, match="Close the account"):
        RQ.create({"kind": "DETAILS_UPDATE", "acc_no": acc, "details": {"status": "TERMINATED"}}, "alice")
    import time
    hh = int(db.fetch_one("SELECT coalesce(households,1) h FROM cis_accounts WHERE acc_no=%s", (acc,))["h"]) + 1
    r = RQ.create({"kind": "DETAILS_UPDATE", "acc_no": acc, "details": {"email": f"t{int(time.time())}@example.com", "households": hh}}, "alice")
    RQ.decide(r["ref"], True, {}, "carol")
    from app.cis.api_ops import account_audit
    rows = account_audit(acc=acc)["rows"]
    mine = [x for x in rows if x["source_ref"] == r["ref"]]
    assert {x["field"] for x in mine} >= {"email", "households"}
    assert all(x["requested_by"] == "alice" and x["approved_by"] == "carol" and x["change_type"] == "DETAILS" for x in mine)


def _code(vid):
    m = db.fetch_one("SELECT m.message FROM portal_otps o JOIN cis_sms_outbox m ON m.id=o.outbox_id WHERE o.vid=%s", (vid,))["message"]
    return m[:6]


def test_closure_runs_stage_by_stage_with_the_customers_code(monkeypatch):
    from app.portal import security as SEC
    monkeypatch.setattr(SEC, "COOLDOWN_S", 0)
    acc, other = _two_accounts()
    a = db.fetch_one("SELECT last_reading, meter_no FROM cis_accounts WHERE acc_no=%s", (acc,))
    from app.cis.accounts import balance
    bal = float(balance(acc)["balance"])
    db.execute("""INSERT INTO cis_payments (receipt_no, acc_no, amount, method, reference, note, received_by)
                  VALUES (%s,%s,%s,'CASH',%s,'test credit','alice')""", (f"T410-{acc}", acc, max(bal, 0) + 1500, f"T410-{acc}"))    # account in credit
    with pytest.raises(HTTPException):
        RQ.create({"kind": "CLOSURE", "acc_no": acc, "details": {"refund_as": "TRANSFER"}}, "alice")          # transfer needs the other account
    r = RQ.create({"kind": "CLOSURE", "acc_no": acc, "description": "moving out", "details": {"refund_as": "TRANSFER", "transfer_to": other}}, "alice")
    det = db.fetch_one("SELECT details FROM cis_requests WHERE ref=%s", (r["ref"],))["details"]
    assert det["crm_ticket"].startswith("TK")                                       # Customer care ticket opened with the request
    out = RQ.decide(r["ref"], True, {}, "carol")
    cid = out["closure_id"]
    c = CL.case(cid)
    assert c["stage"] == "FINAL_READING" and c["crm_ticket"] == det["crm_ticket"]
    with pytest.raises(HTTPException, match="not next"):
        CL.settle(cid, {"mode": "CASH"}, "carol")
    with pytest.raises(HTTPException, match="below"):
        CL.final_bill(cid, float(a["last_reading"]) - 1, "carol")
    c = CL.final_bill(cid, float(a["last_reading"]) + 4, "carol")
    assert c["stage"] == "METER_REMOVAL" and c["final_invoice_no"]
    with pytest.raises(HTTPException, match="not "):
        CL.meter_removed(cid, {"meter_no": "WRONG123"}, "carol")
    c = CL.meter_removed(cid, {"meter_no": a["meter_no"], "condition": "GOOD", "technician": "dan"}, "carol")
    assert c["stage"] == "DEPOSIT"
    assert db.fetch_one("SELECT status FROM cis_meter_stock WHERE upper(serial)=upper(%s)", (a["meter_no"],))["status"] == "IN_STORE"
    refund = c["money"]["refund"]
    assert refund > 0
    s = CL.settle(cid, {"mode": "TRANSFER", "to_acc": other}, "carol", "10.9.9.9")
    assert s["stage"] == "AWAITING_CODE"
    vid1 = db.fetch_one("SELECT otp_vid FROM cis_terminations WHERE id=%s", (cid,))["otp_vid"]
    old = _code(vid1)
    CL.resend_code(cid, "carol", "10.9.9.9")
    vid2 = db.fetch_one("SELECT otp_vid FROM cis_terminations WHERE id=%s", (cid,))["otp_vid"]
    with pytest.raises(HTTPException):
        CL.verify_transfer(cid, old if old != _code(vid2) else "000000", "carol")    # only the latest code works
    before = float(balance(other)["balance"])
    c = CL.verify_transfer(cid, _code(vid2), "carol")
    assert c["stage"] == "APPROVAL"
    assert round(before - float(balance(other)["balance"]), 2) == round(refund, 2)   # the money arrived on the other account
    with pytest.raises(HTTPException):
        CL.approve(cid, {}, "carol")                                               # not the person who opened it
    c = CL.approve(cid, {}, "rita")
    assert c["stage"] == "CLOSED"
    from app import refdata
    st = db.fetch_one("SELECT status, closed_on FROM cis_accounts WHERE acc_no=%s", (acc,))
    assert refdata.status(st["status"]).get("grp") == "CLOSED"
    assert abs(float(balance(acc)["balance"])) < 0.5
    # closed accounts on the customer apps
    from app.portal.api import access
    db.execute("INSERT INTO portal_users (phone, name, pw_hash) VALUES ('254799410410','T','x') ON CONFLICT (phone) DO NOTHING")
    uid = db.fetch_one("SELECT id FROM portal_users WHERE phone='254799410410'")["id"]
    db.execute("DELETE FROM portal_accounts WHERE user_id=%s", (uid,))
    db.execute("INSERT INTO portal_accounts (user_id, acc_no, status) VALUES (%s,%s,'LINKED')", (uid, acc))
    assert access(uid, acc) == "READONLY"                                       # just closed: final bill and statement still visible
    db.execute("UPDATE cis_accounts SET closed_on=%s WHERE acc_no=%s", (date.today() - timedelta(days=400), acc))
    assert access(uid, acc) == "HIDDEN"                                         # long closed and nothing else open
    db.execute("INSERT INTO portal_accounts (user_id, acc_no, status) VALUES (%s,%s,'LINKED')", (uid, other))
    assert access(uid, acc) == "READONLY" and access(uid, other) == "FULL"     # history, next to an open account
    from app.cis.api_ops import account_audit
    types = {x["change_type"] for x in account_audit(acc=acc)["rows"]}
    assert {"CLOSURE"} <= types
