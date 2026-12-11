"""v4.10.1: our own routing servers first (public fallback by setting), cached and limited; OpenFreeMap vector option."""
import urllib.error

import pytest
from fastapi import HTTPException

from app import db, maps

A = "36.430000,-0.717000;36.442000,-0.724000"
OK = {"code": "Ok", "routes": [{"distance": 1500, "duration": 200, "geometry": {"coordinates": []}, "legs": []}], "data_version": "20261201-0330"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.execute("DELETE FROM cis_settings WHERE key='maps'")
    maps._cache.clear(); maps._hits.clear()
    for v in ("OSRM_CAR_URL", "OSRM_FOOT_URL", "OSRM_BIKE_URL", "OPENFREEMAP_URL"):
        monkeypatch.delenv(v, raising=False)
    yield
    db.execute("DELETE FROM cis_settings WHERE key='maps'")


def fake(calls, own_ok=True, public_ok=True):
    def f(url, timeout):
        calls.append(url)
        if url.startswith("http://osrm-"):
            if not own_ok:
                raise urllib.error.URLError("down")
            return {**OK, "who": "own"}
        if not public_ok:
            raise TimeoutError()
        return {**OK, "who": "public"}
    return f


def test_config_offers_the_vector_map():
    c = maps.public_config()
    assert "vector" in c["basemaps"] and c["vector_style_url"] == "https://tiles.openfreemap.org/styles/liberty"
    assert c["defaults"]["field"] == "streets" and c["routing"]["own"] == {"car": False, "foot": False, "bike": False}


def test_own_server_first_then_public(monkeypatch):
    calls = []
    monkeypatch.setenv("OSRM_CAR_URL", "http://osrm-car:5000")
    monkeypatch.setattr(maps, "_fetch", fake(calls))
    r = maps.route("car", A)
    assert r["served_by"] == "own" and calls[0].startswith("http://osrm-car:5000/route/v1/driving/36.43,-0.717;")
    assert maps.route("car", A)["cached"] is True and len(calls) == 1          # cached
    calls.clear(); maps._cache.clear()
    monkeypatch.setattr(maps, "_fetch", fake(calls, own_ok=False))
    r = maps.route("car", A)
    assert r["served_by"] == "public" and calls[1].startswith("https://routing.openstreetmap.de/routed-car/route/v1/driving/")


def test_not_set_up_uses_public_and_own_only_refuses(monkeypatch):
    calls = []
    monkeypatch.setattr(maps, "_fetch", fake(calls))
    assert maps.route("foot", A)["served_by"] == "public"
    maps.put_settings({"routing_mode": "own"}, "sysadmin")
    with pytest.raises(HTTPException) as e:
        maps.route("bike", A)
    assert e.value.status_code == 503 and "not set up" in e.value.detail


def test_points_checked_and_requests_limited(monkeypatch):
    monkeypatch.setattr(maps, "_fetch", fake([]))
    for bad in ("1,2", "abc", "36.43,-0.717;36.44,-0.72;" * 3 + "1,1"):
        with pytest.raises(HTTPException):
            maps.route("car", bad)
    with pytest.raises(HTTPException, match="service area"):
        maps.route("car", "2.35,48.85;2.36,48.86")                                # Paris is outside
    with pytest.raises(HTTPException):
        maps.route("plane", A)
    monkeypatch.setattr(maps, "PER_MIN", 3)
    for i in range(3):
        maps.route("car", f"36.43{i},-0.717;36.44,-0.72", "9.9.9.9")
    with pytest.raises(HTTPException) as e:
        maps.route("car", "36.439,-0.717;36.44,-0.72", "9.9.9.9")
    assert e.value.status_code == 429


def test_settings_validated():
    for bad in ({"routing_mode": "x"}, {"basemaps": []}, {"basemaps": ["streets"], "default_office": "vector"}, {"vector_style": "neon"},
                {"service_area": [40, 0, 30, 1]}):
        with pytest.raises(HTTPException):
            maps.put_settings(bad, "sysadmin")
    s = maps.put_settings({"vector_style": "positron", "default_field": "vector"}, "sysadmin")["settings"]
    assert s["vector_style"] == "positron" and maps.public_config()["vector_style_url"].endswith("/styles/positron")


def test_public_on_every_port_and_settings_behind_sign_in():
    from fastapi.testclient import TestClient
    from app import customer_main, main, staff_main
    for a in (main.app, staff_main.app, customer_main.build()):
        assert TestClient(a).get("/api/public/maps/config").status_code == 200
    assert TestClient(main.app).get("/api/settings/maps").status_code == 401
