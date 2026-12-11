"""v4.29: inventory.

Roadmap acceptance tests: FIFO and weighted average both reproduce hand-worked examples; a method switch mid-year is blocked;
stock value equals the GL inventory account after every transaction. Also: receiving against an order with an inspection committee
(part accepted, meters by serial), payables refusing stores lines received around inventory, issues only by another person and the
job's cost at once, returns at the issue cost, transfers keeping their cost, a stock take with variance approval (the store closed
meanwhile), reorder into a requisition, the GRN reversal refused once stock has left, the phone's request and access."""
import secrets
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.inventory import common as C, counts as CT, grn as G, issues as I, ledger as L, policy as POL, reports as RP, valuation as V  # noqa: E402
from app.main import app  # noqa: E402
from app.payables import orders as O, suppliers as SUP  # noqa: E402
from app.perf import periods  # noqa: E402

auth.seed()
D = Decimal


def _ties():
    t = L.tie_out()
    assert t["agrees"], t
    return t


def _store() -> str:
    code = f"T{secrets.token_hex(3).upper()}"
    RP.save_store({"code": code, "name": f"Test store {code}", "kind": "SUB"}, "inv_admin")
    return code


def _item(serialised=False, **kw) -> str:
    code = f"TI-{secrets.token_hex(3).upper()}"
    RP.save_item({"code": code, "name": f"Test fitting {code}", "unit": "pc", "unit_price": 10, "serialised": serialised, **kw}, "inv_admin")
    return code


def _receive(store, code, qty, unit, on=None):
    out = L.receive_direct({"store": store, "on": str(on or date.today()), "reason": "pytest receipt", "lines": [{"code": code, "qty": qty, "unit_cost": unit}]},
                           "inv_keeper")
    _ties()
    return out


def _issue(store, code, qty, on=None) -> Decimal:
    with db.connect() as c:
        r = I.book_issue(c, store, "WORK", f"WO-{secrets.token_hex(2)}", {}, [{"code": code, "qty": qty}], "inv_keeper", on or date.today(), "plumber")
    _ties()
    return r["value"]


def _free_fy(lo: int, hi: int) -> int:
    """A far-future year with no movements and no change of method around it (the shared test database keeps old runs)."""
    for _ in range(200):
        fy = secrets.randbelow(hi - lo) + lo
        busy = db.fetch_one("SELECT count(*) n FROM inv_moves WHERE on_date BETWEEN %s AND %s", (periods.fy_start(fy - 1), periods.fy_end(fy + 1)))["n"]
        pol = db.fetch_one("SELECT count(*) n FROM inv_policy WHERE fy BETWEEN %s AND %s", (fy - 1, fy + 1))["n"]
        if not busy and not pol and C.method_for(periods.fy_start(fy)) == "FIFO":
            return fy
    raise AssertionError("no free year")


# ------------------------------------------------------------------------------------------------ acceptance: hand-worked examples
def test_fifo_and_weighted_average_reproduce_hand_worked_examples():
    # receive 100 @ 10, 200 @ 12; issue 150; receive 100 @ 14; issue 120
    moves = [{"kind": "RECEIPT", "qty": 100, "value": 1000}, {"kind": "RECEIPT", "qty": 200, "value": 2400}, {"kind": "ISSUE", "qty": -150},
             {"kind": "RECEIPT", "qty": 100, "value": 1400}, {"kind": "ISSUE", "qty": -120}]
    f = V.replay(moves, "FIFO")
    assert f["costs"] == [D("1600.00"), D("1440.00")]                 # 100×10 + 50×12; then 120×12
    assert (f["qty"], f["value"]) == (D(130), D("1760.00"))           # 30×12 + 100×14
    w = V.replay(moves, "WAC")
    assert w["costs"] == [D("1700.00"), D("1488.00")]                 # 3,400/300 = 11.333…×150; then 3,100/250 = 12.40×120
    assert (w["qty"], w["value"]) == (D(130), D("1612.00"))
    assert sum(l["value_left"] for l in w["layers"]) == D("1612.00")
    # a third out at an awkward average loses no cent: the last unit takes what is left
    r = V.replay([{"kind": "RECEIPT", "qty": 3, "value": 10}, {"kind": "ISSUE", "qty": -1}, {"kind": "ISSUE", "qty": -1}, {"kind": "ISSUE", "qty": -1}], "WAC")
    assert sum(r["costs"]) == D("10.00") and r["value"] == 0

    # the same through the stores ledger under FIFO (today), the GL agreeing after every step
    st, it = _store(), _item()
    _receive(st, it, 100, 10)
    _receive(st, it, 200, 12)
    assert _issue(st, it, 150) == D("1600.00")
    _receive(st, it, 100, 14)
    assert _issue(st, it, 120) == D("1440.00")
    b = L.balances(st)[0]
    assert (b["qty"], b["value"]) == (D(130), D("1760.00"))


def test_weighted_average_through_the_ledger_in_a_year_changed_to_it():
    fy = _free_fy(8000, 8790)
    start = periods.fy_start(fy)
    p = POL.propose({"fy": fy, "method": "WAC", "reason": "Fittings are interchangeable and bought often",
                     "note": "Weighted average reflects the cost of fittings issued better than FIFO given frequent small purchases."}, "inv_acct")
    assert p["status"] == "PROPOSED" and "difference" in p["preview"]
    with pytest.raises(HTTPException) as e:
        POL.approve(fy, "inv_acct")                                   # never the person who proposed it
    assert e.value.status_code == 403
    gl0 = _ties()["ledger"]
    p = POL.approve(fy, "inv_fm")
    assert p["status"] == "APPROVED" and p["posting_id"] is not None or p["revaluation"] == 0
    t = _ties()
    assert t["ledger"] - gl0 == D(p["revaluation"] or 0)               # the revaluation journal is the whole change
    assert C.method_for(start) == "WAC" and C.method_for(start - timedelta(days=1)) == "FIFO"
    try:
        st, it = _store(), _item()
        on = start + timedelta(days=10)
        _receive(st, it, 100, 10, on)
        _receive(st, it, 200, 12, on)
        assert _issue(st, it, 150, on) == D("1700.00")
        _receive(st, it, 100, 14, on)
        assert _issue(st, it, 120, on) == D("1488.00")
        b = L.balances(st)[0]
        assert (b["qty"], b["value"]) == (D(130), D("1612.00"))
        assert L.moves(store=st)[0]["method"] == "WAC"
        assert db.fetch_one("SELECT doc_id FROM inv_policy WHERE fy=%s", (fy,))["doc_id"]     # the policy note is kept
        assert b"retrospectively" in POL.note_pdf(fy) or POL.note_pdf(fy)[:4] == b"%PDF"
    finally:                                                          # back to FIFO the year after, for the rest of the shared database
        POL.propose({"fy": fy + 1, "method": "FIFO", "reason": "Back to the default after the test",
                     "note": "First in, first out restored as the cost formula for inventories (pytest)."}, "inv_acct")
        POL.approve(fy + 1, "inv_fm")
        _ties()
    assert C.method_for(periods.fy_start(fy + 1)) == "FIFO"


# ------------------------------------------------------------------------------------------------ acceptance: no switching mid-year
def test_a_method_switch_mid_year_is_blocked():
    fy = _free_fy(8800, 8990)
    st, it = _store(), _item()
    _receive(st, it, 5, 100, periods.fy_start(fy) + timedelta(days=40))   # the year has started moving stock
    body = {"method": "WAC", "reason": "Trying to switch in the middle of the year", "note": "This must be refused: the year has already started."}
    with pytest.raises(HTTPException) as e:
        POL.propose({**body, "fy": fy}, "inv_acct")
    assert e.value.status_code == 409 and "first day of a financial year" in e.value.detail
    with pytest.raises(HTTPException) as e:
        POL.propose({**body, "effective_from": str(periods.fy_start(fy + 1) + timedelta(days=31))}, "inv_acct")
    assert e.value.status_code == 409 and "first day" in e.value.detail
    with pytest.raises(HTTPException) as e:                           # nor in the admin settings once stock has moved
        C.save_settings({"method": "WAC"}, "inv_admin")
    assert e.value.status_code == 409
    p = POL.propose({**body, "fy": fy + 1}, "inv_acct")               # from the next year start it may be proposed …
    assert p["effective_from"] == periods.fy_start(fy + 1)
    _receive(st, it, 1, 100, periods.fy_start(fy + 1) + timedelta(days=3))
    with pytest.raises(HTTPException) as e:                           # … but not approved once that year has moved too
        POL.approve(fy + 1, "inv_fm")
    assert e.value.status_code == 409
    POL.reject(fy + 1, "inv_fm", "the year has started")
    assert POL.get(fy + 1)["status"] == "REJECTED" and C.method_for(periods.fy_start(fy + 1)) == "FIFO"


# ------------------------------------------------------------------------------------------------ acceptance: stock = GL, every transaction
def test_stock_value_equals_the_gl_after_every_transaction():
    st, fit, meter = _store(), _item(reorder_level=50, reorder_qty=100), _item(serialised=True)
    s = SUP.save({"name": f"Fittings {secrets.token_hex(3)} Ltd", "pin": f"P0{secrets.randbelow(10**8):08d}Q", "method": "CHEQUE"}, "ap_clerk")
    o = O.create({"supplier_id": s["id"], "lines": [
        {"description": "Elbows 20 mm", "qty": 40, "unit_price": 100, "account_no": "P-1450", "item": fit, "vat_rate": 0},
        {"description": "15 mm meters", "qty": 3, "unit_price": 2500, "account_no": "P-1450", "item": meter, "vat_rate": 0}]}, "ap_buyer")
    O.submit(o["id"], "ap_buyer")
    O.approve(o["id"], "inv_fm")
    t0 = _ties()
    # payables will not take stores goods in around inspection
    with pytest.raises(HTTPException) as e:
        O.receive(o["id"], {"lines": [{"n": 1, "qty": 40}]}, "inv_keeper")
    assert e.value.status_code == 409 and "Inventory" in e.value.detail
    assert [x["po_no"] for x in G.due()].count(o["po_no"]) == 1
    serials = [f"TM{secrets.token_hex(4).upper()}" for _ in range(3)]
    with pytest.raises(HTTPException):
        G.create({"po_id": o["id"], "store": st, "lines": [{"n": 1, "qty": 40}], "committee": ["c1", "c2"]}, "inv_keeper")       # too few members
    with pytest.raises(HTTPException):
        G.create({"po_id": o["id"], "store": st, "lines": [{"n": 1, "qty": 50}], "committee": ["c1", "c2", "c3"]}, "inv_keeper")  # more than ordered
    with pytest.raises(HTTPException):
        G.create({"po_id": o["id"], "store": st, "lines": [{"n": 2, "qty": 3, "serials": serials[:2]}], "committee": ["c1", "c2", "c3"]}, "inv_keeper")
    ins = G.create({"po_id": o["id"], "store": st, "delivery_note": "DN-55", "committee": ["c1", "c2", "c3"],
                    "lines": [{"n": 1, "qty": 40}, {"n": 2, "qty": 3, "serials": serials}]}, "inv_keeper")
    assert ins["status"] == "INSPECTION" and ins["waiting_for"] == ["c1", "c2", "c3"]
    with pytest.raises(HTTPException):
        G.sign(ins["id"], {"verdict": "ACCEPT"}, "inv_keeper")       # not on the committee
    G.sign(ins["id"], {"verdict": "ACCEPT"}, "c1")
    G.sign(ins["id"], {"verdict": "PART", "note": "Four elbows cracked", "lines": [{"n": 1, "qty": 36}]}, "c2")
    assert _ties()["ledger"] == t0["ledger"]                           # nothing enters before the last signature
    ins = G.sign(ins["id"], {"verdict": "ACCEPT"}, "c3")
    assert ins["status"] == "ACCEPTED" and ins["grn_no"]
    t1 = _ties()
    assert t1["ledger"] - t0["ledger"] == D("3600.00") + D("7500.00")   # at the order price (no VAT on these lines)
    assert {x["code"]: x["qty"] for x in ins["accepted"]} == {fit: 36, meter: 3}
    assert O.get(o["id"])["status"] == "PARTLY_RECEIVED"
    assert all(RP.scan(x)["serial"]["store"] == st for x in serials)
    assert G.certificate_pdf(ins["id"])[:4] == b"%PDF"

    # a plumber asks; he cannot issue to himself; the storekeeper issues by scanning; the job's cost is there at once
    r = I.create_request({"store": st, "target_kind": "WORK", "target": (wo := f"WO-{secrets.token_hex(3)}"), "lines": [{"code": fit, "qty": 10}, {"code": meter, "qty": 1}]}, "plumber1")
    with pytest.raises(HTTPException) as e:
        I.issue(r["id"], {}, "plumber1")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        I.issue(r["id"], {}, "inv_keeper")                            # the meter goes out by serial
    out = I.issue(r["id"], {"lines": [{"code": fit, "qty": 10}, {"code": meter, "qty": 1, "serials": [serials[0]]}]}, "inv_keeper")
    assert out["status"] == "ISSUED" and out["issue"]["value"] == D("1000.00") + D("2500.00")
    assert L.job_cost("WORK", wo)["total"] == D("3500.00")
    assert RP.scan(serials[0])["serial"]["status"] == "ISSUED"
    t2 = _ties()
    assert t1["ledger"] - t2["ledger"] == D("3500.00")
    # the GRN cannot be reversed in payables now that some of it has left
    with pytest.raises(HTTPException) as e:
        O.reverse_grn(ins["grn_id"], "inv_fm", "wrong delivery")
    assert e.value.status_code == 409
    # two elbows come back, at the cost they left at
    back = I.return_items(out["doc_no"], {"reason": "not used", "lines": [{"code": fit, "qty": 2}]}, "inv_keeper")
    assert back["value"] == D("200.00")
    _ties()
    with pytest.raises(HTTPException):
        I.return_items(out["doc_no"], {"reason": "again", "lines": [{"code": fit, "qty": 9}]}, "inv_keeper")    # 8 can still come back
    # a transfer: in transit counts, the other store receives (another person), costs kept
    st2 = _store()
    tr = I.send({"from_store": st, "to_store": st2, "lines": [{"code": fit, "qty": 8}, {"code": meter, "qty": 1, "serials": [serials[1]]}]}, "inv_keeper")
    t3 = _ties()
    assert t3["in_transit"] >= D("3300.00")
    with pytest.raises(HTTPException):
        I.receive_transfer(tr["id"], {}, "inv_keeper")
    I.receive_transfer(tr["id"], {}, "inv_keeper2")
    _ties()
    assert {b["code"]: (b["qty"], b["value"]) for b in L.balances(st2)} == {fit: (D(8), D("800.00")), meter: (D(1), D("2500.00"))}
    # a stock take: blind, the store closed meanwhile, the variance approved by another person
    c = CT.start({"store": st}, "inv_keeper")
    assert CT.get(c["id"], reveal=False)["lines"][0]["system"] is None
    with pytest.raises(HTTPException) as e:
        _receive(st, fit, 1, 100)
    assert e.value.status_code == 409 and "counted" in e.value.detail
    held = {b["code"]: b["qty"] for b in L.balances(st)}
    with pytest.raises(HTTPException):
        CT.submit(c["id"], {}, "inv_keeper")                          # not everything counted
    CT.record(c["id"], {"lines": [{"code": fit, "counted": float(held[fit]) - 3}, {"code": meter, "counted": float(held[meter]) - 1}]}, "inv_keeper")
    CT.record(c["id"], {"lines": [{"code": meter, "add": True}]}, "inv_keeper")                          # one more scanned on the phone
    c = CT.submit(c["id"], {"note": "three elbows missing"}, "inv_keeper")
    assert c["status"] == "SUBMITTED" and D(c["loss"]) == D("300.00") and D(c["gain"]) == 0
    with pytest.raises(HTTPException):
        CT.approve(c["id"], "inv_keeper")
    t4 = _ties()
    c = CT.approve(c["id"], "inv_fm", "agreed")
    assert c["status"] == "APPROVED"
    assert t4["ledger"] - _ties()["ledger"] == D("300.00")
    assert C.store(st)["counting_id"] is None
    assert CT.sheet_pdf(c["id"])[:4] == b"%PDF"
    # reorder: under its level, counting what is on order
    sug = {x["code"]: x for x in RP.reorder()}
    assert fit in sug and sug[fit]["on_order"] == 4
    db.execute("INSERT INTO inv_settings (key, value) VALUES ('stock_vote', 'null') ON CONFLICT (key) DO NOTHING")
    db.execute("DELETE FROM inv_settings WHERE key='stock_vote'")
    with pytest.raises(HTTPException):
        RP.raise_requisition({"lines": [{"code": fit}]}, "inv_keeper")   # the stores vote is not set
    assert L.moves(store=st, kind="ISSUE")[0]["posting_id"]


def test_a_reversed_delivery_leaves_the_store_and_the_ledger_together():
    st, it = _store(), _item()
    s = SUP.save({"name": f"Valves {secrets.token_hex(3)} Ltd", "pin": f"P0{secrets.randbelow(10**8):08d}R", "method": "CHEQUE"}, "ap_clerk")
    o = O.create({"supplier_id": s["id"], "lines": [{"description": "Gate valves", "qty": 5, "unit_price": 900, "account_no": "P-1450", "item": it, "vat_rate": 0}]},
                 "ap_buyer")
    O.submit(o["id"], "ap_buyer")
    O.approve(o["id"], "inv_fm")
    ins = G.create({"po_id": o["id"], "store": st, "lines": [{"n": 1, "qty": 5}], "committee": ["c1", "c2", "c3"]}, "inv_keeper")
    for m in ("c1", "c2", "c3"):
        ins = G.sign(ins["id"], {"verdict": "ACCEPT"}, m)
    assert L.balances(st)[0]["qty"] == 5
    t = _ties()
    O.reverse_grn(ins["grn_id"], "inv_fm", "delivered to the wrong site")
    assert L.balances(st)[0]["qty"] == 0 and G.get(ins["id"])["status"] == "REVERSED"
    assert t["ledger"] - _ties()["ledger"] == D("4500.00")


def test_rejected_delivery_and_requests_on_the_phone():
    st, it = _store(), _item()
    s = SUP.save({"name": f"Pipes {secrets.token_hex(3)} Ltd", "pin": f"P0{secrets.randbelow(10**8):08d}S", "method": "CHEQUE"}, "ap_clerk")
    o = O.create({"supplier_id": s["id"], "lines": [{"description": "HDPE pipe", "qty": 100, "unit_price": 95, "account_no": "P-1450", "item": it}]}, "ap_buyer")
    O.submit(o["id"], "ap_buyer")
    O.approve(o["id"], "inv_fm")
    ins = G.create({"po_id": o["id"], "store": st, "lines": [{"n": 1, "qty": 100}], "committee": ["c1", "c2", "c3"]}, "inv_keeper")
    G.sign(ins["id"], {"verdict": "ACCEPT"}, "c1")
    with pytest.raises(HTTPException):
        G.sign(ins["id"], {"verdict": "REJECT"}, "c2")                  # say why
    G.sign(ins["id"], {"verdict": "REJECT", "note": "Wrong pressure rating"}, "c2")
    ins = G.sign(ins["id"], {"verdict": "ACCEPT"}, "c3")
    assert ins["status"] == "REJECTED" and O.get(o["id"])["status"] == "APPROVED"
    _ties()

    # the phone: everyone may ask the store; only storekeepers see the store's pages
    _receive(st, it, 30, 95)

    def mk(profile):
        name, pw = f"iv{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
        auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
        c = TestClient(app)
        assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        return c, name
    pl, pname = mk("Plumber / surveyor")
    r = pl.post("/api/inventory/my/requests", json={"store": st, "target_kind": "WORK", "target": f"LEAK-{secrets.token_hex(3)}", "lines": [{"code": it, "qty": 4}]})
    assert r.status_code == 200, r.text
    assert pl.get("/api/inventory/my/requests").json()[0]["req_no"] == r.json()["req_no"]
    assert pl.get("/api/inventory/my/options").status_code == 200
    assert pl.get("/api/inventory").status_code == 403
    assert pl.post(f"/api/inventory/requests/{r.json()['id']}/issue", json={}).status_code == 403
    sk, _ = mk("Storekeeper")
    assert sk.get(f"/api/inventory/scan/INV:{it}?store={st}").json()["in_store"] == 30
    got = sk.post(f"/api/inventory/requests/{r.json()['id']}/issue", json={})
    assert got.status_code == 200, got.text
    assert pl.get("/api/inventory/my/requests").json()[0]["cost"] == 380.0               # 4 × 95, on the plumber's phone at once
    assert sk.post("/api/inventory/policy/9999/approve", json={}).status_code == 403
    assert auth.classify("POST", "/api/inventory/issues/ISS-1/returns") == ("inventory", "add")
    assert auth.classify("POST", "/api/inventory/counts/1/approve") == ("inventory", "approve")
    _ties()


def test_stock_counted_before_the_ledger_is_taken_on_and_the_old_store_screen_receives_into_it():
    it = _item()
    db.execute("UPDATE cis_materials SET legacy_qty=12, unit_price=50 WHERE code=%s", (it,))
    from app.cis import store as ST
    assert next(m for m in ST.materials() if m["code"] == it)["stock_qty"] == 12        # still shown, waiting to be taken on
    t = _ties()
    out = L.take_on_legacy("MAIN", [it], "inv_keeper")
    assert out["value"] == D("600.00") and _ties()["ledger"] - t["ledger"] == D("600.00")
    assert C.item(it)["legacy_qty"] == 0 and L.on_hand(it, "MAIN") == 12
    ST.receive_stock({"ref": "delivery from the depot", "lines": [{"code": it, "qty": 3}]}, "inv_keeper")
    assert L.on_hand(it, "MAIN") == 15 and next(m for m in ST.materials() if m["code"] == it)["stock_qty"] == 15
    _ties()
