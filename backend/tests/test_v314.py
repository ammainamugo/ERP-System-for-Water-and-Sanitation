"""v3.14: the gazetted tariff charges (Gazette Notice 3553) and their criteria."""
from app.cis import charges as C
from app.engine.tariffs import DEFAULT_RATES, validate_rates


def test_gazette_schedule_is_valid_and_complete():
    assert C.validate(C.GAZETTE_CHARGES) == []
    codes = {c["code"]: c for c in C.GAZETTE_CHARGES}
    assert len(codes) == len(C.GAZETTE_CHARGES)
    deposits = [c for c in C.GAZETTE_CHARGES if c["group"] == "DEPOSIT"]
    assert len(deposits) == 19 and codes["DEP_IND_HEAVY"]["amount"] == 100000 and codes["DEP_KIOSK"]["amount"] == 5000
    assert [codes[k]["amount"] for k in ("NC_WATER_S", "NC_WATER_M", "NC_WATER_L")] == [2500, 7500, 15000]
    assert [codes[k]["amount"] for k in ("SC_DOMESTIC", "SC_COMMERCIAL", "SC_INDUSTRIAL")] == [5000, 7500, 15000]
    assert codes["RC_MAINS"]["extras"] == ["DOUBLE_DEPOSIT"] and codes["RC_SEWER"]["amount"] == 1500     # Board correction
    assert codes["METER_REPLACE"]["basis"] == "PERCENT_OF_COST" and codes["METER_REPLACE"]["percent"] == 100
    assert codes["PEN_ILLEGAL_W_COM"]["extras"] == ["ESTIMATED_CONSUMPTION"] and codes["PEN_SELF_RECON"]["extras"] == ["BACKDATE"]
    assert (codes["EXH_COMPANY"]["amount"], codes["EXH_COMPANY_INF"]["amount"]) == (5000, 4000)
    assert C.GAZETTE_CRITERIA["sewer_per_dwelling_no_meter"] == 350 and C.GAZETTE_CRITERIA["non_functional_meter_months"] == 3


def test_tariff_with_charges_validates():
    assert validate_rates({**DEFAULT_RATES, "charges": C.GAZETTE_CHARGES}) == []
    bad = [{**C.GAZETTE_CHARGES[0]}, {**C.GAZETTE_CHARGES[0], "amount": -1}, {**C.GAZETTE_CHARGES[1], "code": "X", "bill_type": ""}]
    errs = validate_rates({**DEFAULT_RATES, "charges": bad})
    assert any("Two charges" in e for e in errs) and any("bill type" in e for e in errs) and any("0 or more" in e for e in errs)


def test_matching_rules():
    codes = {c["code"]: c for c in C.GAZETTE_CHARGES}
    assert C.matches(codes["NC_WATER_S"], {"size": 0.75})[0]
    assert not C.matches(codes["NC_WATER_S"], {"size": 2})[0] and C.matches(codes["NC_WATER_M"], {"size": 2})[0]
    assert C.matches(codes["NC_WATER_L"], {"size": 4})[0] and not C.matches(codes["NC_WATER_L"], {"size": 3})[0]
    assert C.matches(codes["DEP_BAR_S"], {"cls": "commercial", "m3": 12})[0]
    ok, why = C.matches(codes["DEP_BAR_S"], {"cls": "commercial", "m3": 20})
    assert not ok and why == ["under 15 m³"]
    assert not C.matches(codes["SC_DOMESTIC"], {"cls": "commercial"})[0]
    assert C.matches(codes["EXH_COMPANY_INF"], {"informal": True})[0] and not C.matches(codes["EXH_COMPANY"], {"informal": True})[0]
    assert C.describe(codes["DEP_RETAIL_L"]) == "commercial / industrial / government; retail shop; over 10 m³ a month"
    rates = {"categories": DEFAULT_RATES["categories"]}
    assert C.class_of("Residential(individual)", rates) == "domestic" and C.class_of("GOVERNMENT", rates) == "commercial"
    assert C.class_of("SOMETHING NEW", rates) == "other"


def test_connection_fees_from_the_tariff(monkeypatch):
    from datetime import date
    rates = {**DEFAULT_RATES, "charges": C.GAZETTE_CHARGES}
    monkeypatch.setattr(C, "_version", lambda on=None, tid=None: {"id": 2, "rates": rates, "effective_from": date(2025, 4, 21)})
    f = C.connection_fees("Residential(individual)", "0.5", True, True)
    assert f["connection_fee"] == (2500.0, "NC_WATER_S") and f["sewer_connection"] == (5000.0, "SC_DOMESTIC") and f["deposit"] == (2500.0, "DEP_DOMESTIC")
    f = C.connection_fees("COMMERCIAL/INDUSTRIAL", "2", True, True, "DEP_HOTEL_AB_L")
    assert f["connection_fee"][0] == 7500 and f["sewer_connection"] == (7500.0, "SC_COMMERCIAL") and f["deposit"] == (15000.0, "DEP_HOTEL_AB_L")
    f = C.connection_fees("COMMERCIAL/INDUSTRIAL", "4", True, True, "DEP_IND_HEAVY")
    assert f["connection_fee"][0] == 15000 and f["sewer_connection"] == (15000.0, "SC_INDUSTRIAL") and f["deposit"][0] == 100000
    assert "deposit" not in C.connection_fees("COMMERCIAL/INDUSTRIAL", "1", True, False)       # several classes: choose one
    assert C.connection_fees("SCHOOLS < 600 M3 PER", "1", False, True)["sewer_connection"][0] == 7500


def test_adjustment_options_are_complete():
    from app.cis import adjustments as A
    from app.cis.levels import DEFAULTS, GATES
    assert set(A.KINDS) == {"CREDIT", "DEBIT"} and "METER_OVER_REGISTRATION" in A.CATEGORIES
    assert set(A.MODES) == {"VOLUME", "HOUSES", "MONTHS", "AMOUNT"} and A.PERIODIC == ("WATER", "SEWER", "LEVY", "METER_RENT")
    assert "adjustment" in GATES and DEFAULTS["adjustment"] == 2
    from app.auth import core
    assert core.classify("POST", "/api/cis/adjustments/calc") == ("adjustments", "view")
    assert core.classify("POST", "/api/cis/adjustments/4/approve") == ("adjustments", "approve")
    assert core.classify("PUT", "/api/cis/adjustments/4/cancel") == ("adjustments", "edit")
