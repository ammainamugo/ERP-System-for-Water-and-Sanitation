"""Maps and routing (v4.10.1).

Routing — our own OSRM servers first:
  The apps never call a routing service directly: they ask /api/public/maps/route/{profile}/{lon,lat;lon,lat}. This server
  forwards the request to OUR OSRM servers (docker compose profile "routing": osrm-car, osrm-foot, osrm-bike, built from the
  OpenStreetMap extract of Kenya by routing/build.sh). If our server is down or not set up, and the setting allows it, the
  public FOSSGIS servers answer instead. Answers are cached for 10 minutes; requests are limited per address and must lie
  inside the service area, so the public customer ports cannot be used as a free routing service by others.

Basemaps — what the apps may offer:
  raster: Streets (OpenStreetMap), Light (CARTO), Satellite (Esri) — light on old phones;
  vector: OpenFreeMap (no keys, no view limits; needs WebGL — MapLibre GL), styles Liberty / Bright / Positron, or our own
          OpenFreeMap / tile server via OPENFREEMAP_URL.
Settings live in cis_settings 'maps' (Admin → Settings → Maps); server addresses come from the environment.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict

from fastapi import APIRouter, Body, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from .cis.common import save_setting, setting

public = APIRouter(prefix="/api/public/maps")
admin = APIRouter(prefix="/api/settings/maps")

PROFILES = {"car": ("OSRM_CAR_URL", "routed-car", "driving"), "foot": ("OSRM_FOOT_URL", "routed-foot", "foot"),
            "bike": ("OSRM_BIKE_URL", "routed-bike", "bike")}
PUBLIC_ROUTER = "https://routing.openstreetmap.de"
VECTOR_STYLES = {"liberty": "Liberty (detailed)", "bright": "Bright", "positron": "Positron (light, for data on top)"}
DEFAULTS = {
    "routing_mode": "auto",                 # auto: our server, then the public one · own: ours only · public: public only
    "service_area": [33.9, -4.8, 41.95, 5.1],   # lon/lat box the routes must lie in (Kenya)
    "basemaps": ["streets", "light", "satellite", "vector"],
    "vector_style": "liberty",
    "default_office": "streets",            # back office
    "default_field": "streets",             # staff app (phones): raster is lighter
    "default_customer": "light",
}


def cfg() -> dict:
    return {**DEFAULTS, **(setting("maps") or {})}


def own_url(profile: str) -> str | None:
    u = os.environ.get(PROFILES[profile][0], "").strip().rstrip("/")
    return u or None


def vector_base() -> str:
    return os.environ.get("OPENFREEMAP_URL", "https://tiles.openfreemap.org").rstrip("/")


def public_config() -> dict:
    c = cfg()
    return {"basemaps": c["basemaps"], "vector_style_url": f"{vector_base()}/styles/{c['vector_style']}",
            "vector_style": c["vector_style"], "vector_self_hosted": "OPENFREEMAP_URL" in os.environ,
            "defaults": {"office": c["default_office"], "field": c["default_field"], "customer": c["default_customer"]},
            "routing": {"mode": c["routing_mode"], "own": {p: bool(own_url(p)) for p in PROFILES}},
            "route_url": "/api/public/maps/route"}


# ------------------------------------------------------------------ routing proxy
_cache: "OrderedDict[str, tuple[float, dict]]" = OrderedDict()
_hits: dict[str, list[float]] = {}
_lock = threading.Lock()
CACHE_S, CACHE_N, PER_MIN = 600, 800, int(os.environ.get("ROUTE_PER_MIN", "60"))
COORDS = re.compile(r"^-?\d{1,3}(\.\d+)?,-?\d{1,2}(\.\d+)?(;-?\d{1,3}(\.\d+)?,-?\d{1,2}(\.\d+)?){1,4}$")


def _fetch(url: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "billing-system-routing/4.10 (+utility field directions)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:          # noqa: S310 - fixed hosts only (env / public router)
        return json.loads(r.read().decode())


def _limited(ip: str) -> bool:
    now = time.time()
    with _lock:
        h = [t for t in _hits.get(ip, []) if now - t < 60]
        h.append(now)
        _hits[ip] = h
        if len(_hits) > 5000:
            _hits.clear()
        return len(h) > PER_MIN


def route(profile: str, coords: str, ip: str = "?") -> dict:
    if profile not in PROFILES:
        raise HTTPException(400, "Profile is car, foot or bike")
    if not COORDS.match(coords):
        raise HTTPException(400, "Points are lon,lat;lon,lat")
    c = cfg()
    pts = [tuple(map(float, p.split(","))) for p in coords.split(";")]
    x0, y0, x1, y1 = c["service_area"]
    if not all(x0 <= lon <= x1 and y0 <= lat <= y1 for lon, lat in pts):
        raise HTTPException(400, "Directions are for places inside our service area")
    key = f"{profile}/" + ";".join(f"{lon:.5f},{lat:.5f}" for lon, lat in pts)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_S:
            _cache.move_to_end(key)
            return {**hit[1], "cached": True}
    if _limited(ip):
        raise HTTPException(429, "Too many route requests: wait a minute")
    q = "?overview=full&geometries=geojson&steps=true"
    path = ";".join(f"{lon},{lat}" for lon, lat in pts)
    tried = []
    order = {"own": ["own"], "public": ["public"]}.get(c["routing_mode"], ["own", "public"])
    for who in order:
        if who == "own":
            base = own_url(profile)
            if not base:
                tried.append("own: not set up")
                continue
            url, timeout = f"{base}/route/v1/{PROFILES[profile][2]}/{path}{q}", 6
        else:
            url, timeout = f"{PUBLIC_ROUTER}/{PROFILES[profile][1]}/route/v1/{PROFILES[profile][2]}/{path}{q}", 10
        try:
            j = _fetch(url, timeout)
        except urllib.error.HTTPError as e:            # OSRM answers 400 with code NoRoute etc.: a real answer, not an outage
            try:
                j = json.loads(e.read().decode())
            except Exception:  # noqa: BLE001
                tried.append(f"{who}: HTTP {e.code}")
                continue
        except Exception as e:  # noqa: BLE001 - down, timeout, DNS
            tried.append(f"{who}: {type(e).__name__}")
            continue
        out = {**j, "served_by": who}
        if j.get("code") == "Ok":
            with _lock:
                _cache[key] = (time.time(), out)
                while len(_cache) > CACHE_N:
                    _cache.popitem(last=False)
        return out
    raise HTTPException(503, "No routing server answered (" + "; ".join(tried) + ")")


@public.get("/config")
def get_config():
    return public_config()


@public.get("/route/{profile}/{coords}")
def get_route(profile: str, coords: str, request: Request):
    r = route(profile, coords, request.client.host if request.client else "?")
    return JSONResponse(r, headers={"Cache-Control": "private, max-age=300"})


# ------------------------------------------------------------------ settings & health (Admin → Settings → Maps)
def status() -> dict:
    """Is each routing server answering, how fast, and how old is its map data."""
    c = cfg()
    x0, y0, x1, y1 = c["service_area"]
    a = ((x0 + x1) / 2, (y0 + y1) / 2)
    probe = f"{a[0]:.5f},{a[1]:.5f};{a[0] + 0.01:.5f},{a[1] + 0.01:.5f}"
    if c.get("probe"):
        probe = c["probe"]
    out = {}
    for p, (env, path, osrm) in PROFILES.items():
        row = {"own_url": own_url(p), "own": None, "public": None}
        for who, url in (("own", f"{own_url(p)}/route/v1/{osrm}/{probe}?overview=false" if own_url(p) else None),
                         ("public", f"{PUBLIC_ROUTER}/{path}/route/v1/{osrm}/{probe}?overview=false")):
            if not url:
                row[who] = {"ok": False, "note": f"not set up ({env})"}
                continue
            t = time.time()
            try:
                j = _fetch(url, 6)
                row[who] = {"ok": j.get("code") in ("Ok", "NoRoute"), "ms": round((time.time() - t) * 1000), "data_version": j.get("data_version")}
            except urllib.error.HTTPError as e:
                row[who] = {"ok": e.code == 400, "ms": round((time.time() - t) * 1000), "note": f"HTTP {e.code}"}
            except Exception as e:  # noqa: BLE001
                row[who] = {"ok": False, "note": type(e).__name__}
        out[p] = row
    return {"profiles": out, "mode": c["routing_mode"], "cache": len(_cache)}


@admin.get("")
def get_settings():
    return {"settings": cfg(), "vector_styles": VECTOR_STYLES, "vector_base": vector_base(),
            "env": {p: own_url(p) for p in PROFILES}, "public_router": PUBLIC_ROUTER}


@admin.get("/status")
def get_status():
    return status()


@admin.put("")
def put_settings(body: dict = Body(...), x_user: str = Header(None)):
    c = cfg()
    if body.get("routing_mode", c["routing_mode"]) not in ("auto", "own", "public"):
        raise HTTPException(400, "Routing is auto, own or public")
    if body.get("vector_style", c["vector_style"]) not in VECTOR_STYLES:
        raise HTTPException(400, "Unknown vector style")
    allowed = {"streets", "light", "satellite", "vector"}
    bm = body.get("basemaps", c["basemaps"])
    if not bm or not set(bm) <= allowed:
        raise HTTPException(400, "Choose at least one basemap")
    for k in ("default_office", "default_field", "default_customer"):
        if body.get(k, c[k]) not in bm:
            raise HTTPException(400, f"The default map ({k.split('_')[1]}) must be one of the offered basemaps")
    if "service_area" in body:
        sa = [float(v) for v in body["service_area"]]
        if len(sa) != 4 or not (sa[0] < sa[2] and sa[1] < sa[3]):
            raise HTTPException(400, "Service area is west, south, east, north")
        body["service_area"] = sa
    keep = {k: body[k] for k in DEFAULTS if k in body}
    save_setting("maps", {**(setting("maps") or {}), **keep}, x_user)
    with _lock:
        _cache.clear()
    return get_settings()
