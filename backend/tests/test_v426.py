"""v4.26: fixed assets.

Roadmap acceptance tests: depreciation for a mid-month acquisition follows the policy; disposal clears cost and accumulated
depreciation; the register total equals the GL. Also: capitalisation from a goods-received posting and from a project's work in
progress into components (never twice), catch-up, the run under two people and in order, revaluation to the reserve and a later
fall against it, impairment, take-on from a spreadsheet, QR scan, verification counts with GPS and photo, GIS link, access."""
import base64
import io
import json
import secrets
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db  # noqa: E402
from app.auth import core as auth  # noqa: E402
from app.cash import accounts as CA  # noqa: E402
from app.fixedassets import capitalise as CAP, changes as CH, common as C, counts as CT, depreciation as DEP, register as RG, reports as RP  # noqa: E402
from app.gl import coa  # noqa: E402
from app.gl import posting as P  # noqa: E402
from app.main import app  # noqa: E402

auth.seed()
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + secrets.token_bytes(64)).decode()


@pytest.fixture(autouse=True, scope="module")
def _leave_the_months_as_found():
    """The runs these tests post go month by month after the last one; they are reversed afterwards (latest first), so the
    shared database's depreciation is left where it was."""
    start = db.fetch_one("SELECT max(id) i FROM fa_dep_runs")["i"] or 0
    yield
    for r in db.fetch_all("SELECT id FROM fa_dep_runs WHERE status='POSTED' AND id > %s ORDER BY period DESC", (start,)):
        DEP.reverse(r["id"], "pytest", "test run")


def _cls(method="SL", life=120, rate=None, conv="DAILY", residual=0) -> str:
    code = f"T{secrets.token_hex(3).upper()}"
    RG.save_class({"code": code, "name": f"Test {code}", "category": "Test assets", "method": method, "life_months": life, "rate_pct": rate,
                   "residual_pct": residual, "convention": conv, "cost_account": "P-1530", "accdep_account": "P-1630", "expense_account": "P-6510"}, "fa_clerk")
    return code


def _grn(amount, account="P-1530", project=None) -> dict:
    """What payables' goods received posts: Dr the asset account, Cr goods received not invoiced."""
    ref = f"PO-T{secrets.token_hex(4)}/GRN-1"
    p = P.post_event("payables", ref, 1, "AP_GRN", date.today(), [
        {"account_no": account, "debit": amount, "credit": 0, "project": project, "memo": "pump"},
        {"account_no": "P-2120", "debit": 0, "credit": amount, "memo": "pump"}], "ap_clerk", posting_date=date.today())
    return {"posting_id": p["id"], "line": 1, "ref": ref}


def _asset(code, cost, in_service: date, **kw) -> dict:
    g = _grn(cost)
    out = CAP.capitalise({"lines": [g], "class_code": code, "name": kw.pop("name", "Test pump"), "in_service_on": str(in_service), **kw}, "fa_clerk")
    return out["assets"][0]


def _next_period() -> date:
    last = db.fetch_one("SELECT max(period) p FROM fa_dep_runs WHERE status='POSTED'")["p"]
    return C.add_months(last, 1) if last else C.month1(date.today())


def _run(period) -> dict:
    db.execute("UPDATE fa_dep_runs SET status='CANCELLED' WHERE status='DRAFT'")
    r = DEP.prepare(period, "fa_clerk")
    return DEP.approve(r["id"], "fin_mgr")


# ------------------------------------------------------------------------------------------------ acceptance: mid-month acquisition
def test_depreciation_for_a_mid_month_acquisition_follows_the_policy():
    a = {"method": "SL", "life_months": 120, "residual": 0, "is_group": False, "rate_pct": None, "acquired_on": date(2030, 1, 16), "in_service_on": date(2030, 1, 16)}
    st = {"cost": Decimal(12000), "accdep": Decimal(0), "impairment": Decimal(0), "months": Decimal(0), "dep_through": None}
    jan, feb = date(2030, 1, 1), date(2030, 2, 1)
    got = {conv: [s["amount"] for s in DEP.schedule({**a, "convention": conv}, st, feb) if s["fraction"]] for conv in ("DAILY", "FULL_MONTH", "NEXT_MONTH", "HALF_MONTH")}
    assert got["DAILY"] == [Decimal("51.61"), Decimal("100.00")]                      # 16 of 31 days, then a full month: still 100 a month
    assert got["FULL_MONTH"] == [Decimal("100.00"), Decimal("100.00")]
    assert got["NEXT_MONTH"] == [Decimal("100.00")]                                   # nothing in January: February only
    assert got["HALF_MONTH"] == [Decimal("100.00")]                                   # in use after the 15th
    assert [s["amount"] for s in DEP.schedule({**a, "convention": "HALF_MONTH", "in_service_on": date(2030, 1, 15)}, st, jan)] == [Decimal("100.00")]
    # the whole life adds up exactly to cost less residual, ending in a part month (DAILY)
    full = DEP.schedule({**a, "convention": "DAILY"}, st, date(2040, 3, 1))
    assert sum(s["amount"] for s in full) == Decimal("12000.00") and full[-1]["amount"] < 100 and full[-1]["month"] == date(2040, 1, 1)
    # reducing balance: 25 % a year of the carrying amount, by the month
    rb = DEP.schedule({**a, "method": "RB", "rate_pct": 25, "life_months": None, "convention": "FULL_MONTH"}, st, feb)
    assert [s["amount"] for s in rb] == [Decimal("250.00"), Decimal("244.79")]

    # through a real run: an asset in use on the 16th of the run's month is charged 16/31 (or 16/30 …) of a month
    per = _next_period()
    code = _cls(conv="DAILY")
    x = _asset(code, 1_200_000, per.replace(day=16))
    r = _run(per)
    line = next(ln for ln in r["lines"] if ln["asset_no"] == x["asset_no"])
    days = C.month_end(per).day
    assert Decimal(str(line["amount"])) == C.d(Decimal(10000) * (days - 15) / days)
    assert r["status"] == "POSTED" and P.posting(r["posting_id"])
    # next month: a full month, and never twice for a month
    r2 = _run(C.add_months(per, 1))
    assert Decimal(str(next(ln for ln in r2["lines"] if ln["asset_no"] == x["asset_no"])["amount"])) == Decimal("10000.00")
    with pytest.raises(HTTPException) as e:
        DEP.prepare(C.add_months(per, 1), "fa_clerk")
    assert e.value.status_code == 409
    with pytest.raises(HTTPException):                                                # months go in order
        DEP.prepare(C.add_months(per, 3), "fa_clerk")


def test_the_run_needs_another_person_and_catches_up_late_capitalisations():
    per = _next_period()
    code = _cls(conv="FULL_MONTH", life=60)
    late = _asset(code, 600_000, C.add_months(per, -3))                              # in use three months ago, capitalised only now
    r = DEP.prepare(per, "fa_clerk")
    ln = next(x for x in r["lines"] if x["asset_no"] == late["asset_no"])
    assert Decimal(str(ln["amount"])) == Decimal("40000.00") and ln["catch_up"] == 3      # four months in one run
    with pytest.raises(HTTPException) as e:
        DEP.approve(r["id"], "fa_clerk")
    assert e.value.status_code == 403
    # the register changes after the preview: the approver is told to prepare it again
    _asset(code, 300_000, per)
    with pytest.raises(HTTPException) as e:
        DEP.approve(r["id"], "fin_mgr")
    assert e.value.status_code == 409
    r = DEP.approve(DEP.prepare(per, "fa_clerk")["id"], "fin_mgr")
    assert r["status"] == "POSTED"
    # the latest run can be reversed; the depreciation comes off the register with it
    before = RG.value(late["id"])["accdep"]
    DEP.reverse(r["id"], "fin_mgr", "wrong lives")
    assert RG.value(late["id"])["accdep"] == before - Decimal("40000.00")
    assert _run(per)["status"] == "POSTED"


# ------------------------------------------------------------------------------------------------ acceptance: disposal
def test_disposal_clears_cost_and_accumulated_depreciation():
    code = _cls(conv="NEXT_MONTH", life=120)
    today = date.today()
    start = C.add_months(C.month1(today), -24)
    x = _asset(code, 2_400_000, start, name="Pick-up KCX 123A")
    bank = CA.save({"code": f"T-{secrets.token_hex(3).upper()}", "name": "pytest", "kind": "BANK", "account_no": f"11{secrets.randbelow(10**8):08d}",
                    "gl_account_no": _gl_bank(), "opening_balance": 0, "opening_date": date(2000, 1, 1)}, "pytest")
    db.execute("UPDATE cash_accounts SET active=FALSE WHERE id=%s", (bank["id"],))
    with pytest.raises(HTTPException):
        CH.request("DISPOSE", x["asset_no"], {"how": "SALE", "proceeds": 1_000_000, "reason": "Board of survey BOS/1"}, "fa_clerk")   # no bank account
    rq = CH.request("DISPOSE", x["asset_no"], {"how": "SALE", "proceeds": 2_100_000, "cash_account": bank["id"], "buyer": "Auction winner",
                                               "reason": "Board of survey BOS/12/2026", "on": str(today)}, "fa_clerk")
    pv = rq["body"]["preview"]
    months = C.months_between(start, today)                                           # in use from the 1st: that month counts; not the month it goes
    assert Decimal(str(pv["final_dep"])) == Decimal(20000) * months and Decimal(str(pv["cost"])) == Decimal("2400000.00")
    with pytest.raises(HTTPException):
        CH.approve(rq["id"], "fa_clerk")
    out = CH.approve(rq["id"], "fin_mgr")["result"]
    assert out["gain"] == Decimal("2100000.00") - (Decimal("2400000.00") - Decimal(20000) * months)
    v = RG.value(x["id"])
    assert (v["cost"], v["accdep"], v["impairment"], v["carrying"]) == (0, 0, 0, 0)
    assert RG.get(x["id"])["status"] == "DISPOSED"
    post = P.posting(out["posting_id"])
    net = {}
    for ln in post["lines"]:
        net[ln["account_no"]] = net.get(ln["account_no"], 0) + Decimal(str(ln["debit"])) - Decimal(str(ln["credit"]))
    assert net["P-1530"] == Decimal("-2400000.00") and net["P-1630"] == 0              # cost out; the depreciation charged to the day is cleared with it
    assert net["P-6510"] == Decimal(20000) * months
    assert net.get("P-4950", 0) == -out["gain"]
    # disposed assets are no longer depreciated, scanned as live, nor disposed twice
    assert not any(ln["asset_no"] == x["asset_no"] for ln in DEP.compute(_next_period()))
    with pytest.raises(HTTPException):
        CH.request("DISPOSE", x["asset_no"], {"how": "SCRAP", "reason": "x"}, "fa_clerk")


def _gl_bank() -> str:
    gl = f"TB{secrets.token_hex(3).upper()}"
    coa.add_account({"account_no": gl, "name": "pytest bank", "class": "ASSET", "kind": "POSTING"}, "pytest")
    return gl


# ------------------------------------------------------------------------------------------------ acceptance: register = GL
def test_the_register_total_equals_the_gl():
    code = _cls(conv="FULL_MONTH", life=36)
    _asset(code, 90_000, date.today())
    waiting = _grn(55_000)                                                             # on the account, not yet capitalised
    t = RP.tie_out()
    assert t["agrees"], [r for r in t["rows"] if r["difference"]]
    row = next(r for r in t["rows"] if r["account_no"] == "P-1530")
    assert row["waiting"] >= Decimal("55000.00") and row["ledger"] == row["register"] + row["waiting"]
    CAP.capitalise({"lines": [waiting], "class_code": code, "name": "Switchgear", "in_service_on": str(date.today())}, "fa_clerk")
    t = RP.tie_out()
    assert t["agrees"]
    assert t["register_carrying"] + t["waiting"] == t["ledger_carrying"]
    s = RP.summary()
    assert s["total"]["carrying"] == t["register_carrying"]


# ------------------------------------------------------------------------------------------------ capitalisation
def test_capitalisation_from_orders_quantities_and_project_components_never_twice():
    code = _cls(conv="FULL_MONTH", life=120)
    g = _grn(300_000)
    out = CAP.capitalise({"lines": [g], "class_code": code, "name": "Chlorine dosing pump", "quantity": 3, "serial_nos": ["S1", "S2", "S3"]}, "fa_clerk")
    assert len(out["assets"]) == 3 and out["posting_id"] is None                         # already on the class's cost account: no posting
    assert [RG.value(a["id"])["cost"] for a in out["assets"]] == [Decimal("100000.00")] * 3
    with pytest.raises(HTTPException) as e:
        CAP.capitalise({"lines": [g], "class_code": code, "name": "again"}, "fa_clerk")
    assert e.value.status_code == 409
    # a finished project: its work in progress becomes the components of the works, each with its own class and life
    proj = f"PRJ{secrets.token_hex(3).upper()}"
    _grn(5_000_000, "P-1590", project=proj)
    assert next(p for p in CAP.projects() if p["project"] == proj)["balance"] == Decimal("5000000.00")
    civil = _cls(conv="NEXT_MONTH", life=600)
    with pytest.raises(HTTPException):
        CAP.capitalise({"project": proj, "name": "Kabati treatment works", "components": [{"name": "Civil works", "class_code": civil, "amount": 3_000_000}]}, "fa_clerk")
    out = CAP.capitalise({"project": proj, "name": "Kabati treatment works", "components": [
        {"name": "Civil works", "class_code": civil, "amount": 3_200_000}, {"name": "Pumps", "class_code": code, "amount": 1_800_000}]}, "fa_clerk")
    group, *parts = out["assets"]
    assert group["is_group"] and all(p["parent_id"] == group["id"] for p in parts)
    assert not any(p["project"] == proj for p in CAP.projects())                        # the work in progress is cleared
    card = RG.card(group["asset_no"])
    assert card["values"]["cost"] == Decimal("5000000.00") and len(card["components"]) == 2
    post = P.posting(out["posting_id"])
    assert sum(Decimal(str(ln["credit"])) for ln in post["lines"] if ln["account_no"] == "P-1590") == Decimal("5000000.00")
    assert all(ln["project"] == proj for ln in post["lines"] if ln["account_no"] == "P-1590")


# ------------------------------------------------------------------------------------------------ revaluation and impairment
def test_revaluation_goes_to_the_reserve_and_a_later_fall_uses_it_first():
    land = _cls(method="NONE", life=None)
    x = _asset(land, 1_000_000, date.today(), name="Plot LR 1234/5")
    rq = CH.request("REVALUE", x["asset_no"], {"fair_value": 1_600_000, "valuer": "Valuer & Co, report V/22"}, "fa_clerk")
    out = CH.approve(rq["id"], "fin_mgr")["result"]
    assert out["to_reserve"] == Decimal("600000.00") and out["pl"] == 0
    v = RG.value(x["id"])
    assert (v["cost"], v["reserve"], v["carrying"]) == (Decimal("1600000.00"), Decimal("600000.00"), Decimal("1600000.00"))
    # a fall of 800,000: 600,000 against the reserve, 200,000 a loss
    rq = CH.request("REVALUE", x["asset_no"], {"fair_value": 800_000, "valuer": "Valuer & Co, report V/23"}, "fa_clerk")
    out = CH.approve(rq["id"], "fin_mgr")["result"]
    assert out["to_reserve"] == Decimal("-600000.00") and out["pl"] == Decimal("200000.00")
    # a recovery first reverses that loss, then the reserve
    rq = CH.request("REVALUE", x["asset_no"], {"fair_value": 1_100_000, "valuer": "Valuer & Co, report V/24"}, "fa_clerk")
    out = CH.approve(rq["id"], "fin_mgr")["result"]
    assert out["pl"] == Decimal("-200000.00") and out["to_reserve"] == Decimal("100000.00")
    # impairment: against the reserve first
    rq = CH.request("IMPAIR", x["asset_no"], {"recoverable": 900_000, "reason": "encroachment"}, "fa_clerk")
    out = CH.approve(rq["id"], "fin_mgr")["result"]
    assert out["from_reserve"] == Decimal("100000.00") and out["pl"] == Decimal("100000.00")
    assert RG.value(x["id"])["carrying"] == Decimal("900000.00")
    assert RP.tie_out()["agrees"]
    with pytest.raises(HTTPException):                                                # one change at a time; the maker never approves
        rq = CH.request("IMPAIR", x["asset_no"], {"recoverable": 800_000, "reason": "x"}, "fa_clerk")
        CH.approve(rq["id"], "fa_clerk")


# ------------------------------------------------------------------------------------------------ take-on, scan, counts, GIS
def test_take_on_scan_count_and_gis():
    code = _cls(conv="NEXT_MONTH", life=180)
    loc = f"L{secrets.token_hex(2).upper()}"
    RG.save_location({"code": loc, "name": "Kabati booster station", "latitude": -0.95, "longitude": 37.13}, "fa_clerk")
    gis_id = f"PMP-{secrets.token_hex(3)}"
    csv = ("Name,Class,Acquired,In service,Cost,Accumulated depreciation,Location,Serial,GIS layer,GIS id\n"
           f"Booster pump 1,{code},2020-06-10,2020-07-01,1800000,600000,{loc},GR-1,pumps,{gis_id}\n"
           f"Booster pump 2,{code},2020-06-10,2020-07-01,1800000,600000,{loc},GR-2,,\n"
           f"Bad row,NOPE,2020-06-10,,100,,{loc},,,\n").encode()
    chk = CAP.take_on(csv, "reg.csv", "2026-06-30", "fa_clerk")
    assert chk["ok"] == 2 and len(chk["errors"]) == 1 and not chk["committed"]
    with pytest.raises(HTTPException):
        CAP.take_on(csv, "reg.csv", "2026-06-30", "fa_clerk", commit=True)
    out = CAP.take_on(csv.rsplit(b"Bad row", 1)[0], "reg.csv", "2026-06-30", "fa_clerk", commit=True)
    assert out["committed"] and out["cost"] == Decimal("3600000.00")
    p1 = db.fetch_one("SELECT * FROM fa_assets WHERE source_ref=%s AND serial_no='GR-1'", (out["reference"],))
    v = RG.value(p1["id"])
    assert v["carrying"] == Decimal("1200000.00") and v["months"] == 72            # Jul 2020 – Jun 2026
    # the QR label holds a link; scanning it shows cost, age and book value
    pdf = CT.labels_pdf([p1["id"]], "https://staff.example", "TEST UTILITY")
    assert pdf[:4] == b"%PDF"
    card = CT.scan(f"https://staff.example/?asset={p1['asset_no']}")
    assert card["asset"]["asset_no"] == p1["asset_no"] and card["book_value"] == Decimal("1200000.00") and card["cost"] == Decimal("1800000.00")
    assert card["age"].startswith("6 y") or card["age"].startswith("5 y")
    RG.record_maintenance(p1["asset_no"], {"kind": "CORRECTIVE", "description": "Mechanical seal replaced", "cost": 45000, "ref": "WO-1"}, "tech1", source="OPS")
    RG.record_maintenance(p1["asset_no"], {"kind": "CORRECTIVE", "description": "Mechanical seal replaced (corrected)", "cost": 47000, "ref": "WO-1"}, "tech1", source="OPS")
    assert CT.scan(p1["asset_no"])["maintenance_cost"] == Decimal("47000.00")          # the same work order once
    # a count of the station: GPS and photo needed; what is not scanned by the close is missing
    cnt = CT.open_count({"location_code": loc}, "fa_clerk")
    assert cnt["expected"] == 2
    with pytest.raises(HTTPException):
        CT.verify(cnt["id"], {"tag": p1["asset_no"], "latitude": -0.95, "longitude": 37.13}, "tech1")              # no photo
    r = CT.verify(cnt["id"], {"tag": p1["asset_no"], "latitude": -0.9501, "longitude": 37.1301, "gps_accuracy": 8, "photo": PNG, "condition": "FAIR"}, "tech1")
    assert r["expected"] and r["positioned"] is True                                   # the first good fix becomes its position
    c = CT.close(cnt["id"], "fa_clerk")
    assert (c["found"], c["missing"]) == (1, 1) and c["summary"]["conditions"]["FAIR"] == 1
    assert RG.get(p1["id"])["condition"] == "FAIR" and RG.get(p1["id"])["latitude"] is not None
    # GIS: the layer comes in; the pump already carrying the feature id takes its place; the other is linked by hand
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"PUMP_ID": gis_id}, "geometry": {"type": "Point", "coordinates": [37.131, -0.951]}},
        {"type": "Feature", "properties": {"PUMP_ID": gis_id + "b"}, "geometry": {"type": "Point", "coordinates": [37.132, -0.952]}},
        {"type": "Feature", "properties": {"PIPE": 1}, "geometry": {"type": "LineString", "coordinates": [[37.1, -0.9], [37.11, -0.9]]}}]}
    res = RG.import_gis(json.dumps(gj).encode(), "pumps", "PUMP_ID", "gis_officer")
    assert res["features"] == 2 and res["without_id"] == 1
    p2 = db.fetch_one("SELECT * FROM fa_assets WHERE source_ref=%s AND serial_no='GR-2'", (out["reference"],))
    RG.link_gis(p2["asset_no"], "pumps", gis_id + "b", "gis_officer")
    with pytest.raises(HTTPException):
        RG.link_gis(p1["asset_no"], "pumps", gis_id + "b", "gis_officer")             # one feature, one asset
    assert RG.get(p2["id"])["latitude"] is not None
    _, lat, lon, length = RG._geom({"type": "LineString", "coordinates": [[37.1, -0.9], [37.11, -0.9]]})
    assert 1100 < length < 1120


def test_access():
    name, pw = f"fa{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": "FA officer", "profile": "Fixed assets officer", "password": pw, "must_change": False}, "pytest")
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
        assert c.get("/api/fixed-assets").status_code == 200
        assert c.get("/api/fixed-assets/assets").status_code == 200
        r = c.post("/api/fixed-assets/depreciation/999999/approve", json={})
        assert r.status_code == 403                                                   # prepares; does not approve
        assert c.get("/api/receivables").status_code == 403
    assert auth.classify("POST", "/api/fixed-assets/counts/3/scan") == ("fixed_assets", "add")
    assert auth.classify("POST", "/api/fixed-assets/changes/REV-1/approve") == ("fixed_assets", "approve")
