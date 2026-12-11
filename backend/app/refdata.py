"""Reference data kept under Settings and used everywhere: zones -> schemes (and report groups), routes, account
statuses and service types, each with what it means (flags) and the other spellings found in uploaded files.

The starting values reproduce exactly what the code assumed before (e.g. billed = ON and CONP; active connections =
ON, CONP, CHECK METER and CORT), so reports do not change until someone edits the settings.
"""
import time

from . import db

STATUS_SEED = [
    # code, label, group, aliases, active_connection, billed, read_meter, pursue_debt, sort
    ("ON", "Active", "ACTIVE", [], True, True, True, True, 1),
    ("CONP", "Cut off (non-payment)", "ACTIVE", [], True, True, True, True, 2),
    ("CHECK METER", "Check meter (not billed)", "CHECK", ["CHECK_METER"], True, False, True, True, 3),
    ("CORT", "CORT", "OTHER", [], True, False, False, False, 4),
    ("PENDING_PAYMENT", "Pending payment", "PENDING", ["PENDING PAYMENT"], False, False, False, True, 5),
    ("PENDING_INSTALL", "Awaiting meter installation", "PENDING", [], False, False, False, True, 6),
    ("DISCONNECTED", "Disconnected for arrears", "DISCONNECTED", [], False, False, False, True, 7),
    ("CA", "Cut off", "DISCONNECTED", [], False, False, False, False, 8),
    ("NAWC", "No active water connection", "DORMANT", [], False, False, False, False, 9),
    ("DORMANT", "Dormant", "DORMANT", [], False, False, False, False, 10),
    ("TERMINATED", "Terminated (closed)", "CLOSED", [], False, False, False, False, 11),
    ("CANCELLED", "Cancelled", "CLOSED", [], False, False, False, False, 12),
]
SERVICE_SEED = [
    # code, label, aliases, water, sewer, metered, billing_run, sort
    ("WATER_ONLY", "Water only", [], True, False, True, True, 1),
    ("WATER_AND_SEWER", "Water and sewer", ["WATER_AND_SEWE"], True, True, True, True, 2),
    ("SEWER_ONLY", "Sewer only", [], False, True, False, True, 3),
    ("EXHAUSTER", "Exhauster services", [], False, False, False, False, 4),
    ("SEWER_METERED", "Sewer only, metered (own meter / borehole)", [], False, True, True, True, 5),   # v3.13
]
GROUPS = ["ACTIVE", "PENDING", "CHECK", "DISCONNECTED", "DORMANT", "CLOSED", "OTHER"]
STATUS_FLAGS = ["active_connection", "billed", "read_meter", "pursue_debt"]
SERVICE_FLAGS = ["water", "sewer", "metered", "billing_run"]

_cache: dict = {"at": 0.0}


def seed():
    if not db.fetch_one("SELECT 1 FROM cfg_statuses LIMIT 1"):
        for c, l, g, al, a, b, r, p, s in STATUS_SEED:
            db.execute("""INSERT INTO cfg_statuses (code, label, grp, aliases, active_connection, billed, read_meter, pursue_debt, sort)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (c, l, g, al, a, b, r, p, s))
    if not db.fetch_one("SELECT 1 FROM cfg_services LIMIT 1"):
        for c, l, al, w, sw, m, br, s in SERVICE_SEED:
            db.execute("""INSERT INTO cfg_services (code, label, aliases, water, sewer, metered, billing_run, sort)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (c, l, al, w, sw, m, br, s))
    # v3.13: sewer billed on a meter on another water source (own meter or a metered borehole)
    db.execute("""INSERT INTO cfg_services (code, label, aliases, water, sewer, metered, billing_run, sort)
                  VALUES ('SEWER_METERED','Sewer only, metered (own meter / borehole)','{}',FALSE,TRUE,TRUE,TRUE,5) ON CONFLICT DO NOTHING""")
    # routes follow the zone -> scheme mapping
    db.execute("UPDATE cis_schemes s SET scheme = z.scheme FROM zone_map z WHERE z.zone = s.zone AND s.scheme IS DISTINCT FROM z.scheme")
    db.execute("UPDATE cis_accounts a SET scheme = z.scheme FROM zone_map z WHERE z.zone = a.zone AND a.scheme IS DISTINCT FROM z.scheme")
    # v4.12: CONP is a cut-off account (still billed and read: use while cut off is flagged); relabel once, unless renamed already
    db.execute("""UPDATE cfg_statuses SET label='Cut off (non-payment)' WHERE code='CONP' AND label='Active (connected, pending)'""")
    invalidate()


def invalidate():
    _cache.clear()
    _cache["at"] = 0.0


def _load():
    if time.time() - _cache.get("at", 0) < 60 and "st" in _cache:
        return _cache
    try:
        st = db.fetch_all("SELECT * FROM cfg_statuses ORDER BY sort, code")
        sv = db.fetch_all("SELECT * FROM cfg_services ORDER BY sort, code")
        zm = db.fetch_all("SELECT zone, scheme, report_group FROM zone_map")
    except Exception:  # noqa: BLE001 - before the tables exist (first start), fall back to the seed values
        st = [dict(zip(["code", "label", "grp", "aliases", *STATUS_FLAGS, "sort"], r)) for r in STATUS_SEED]
        sv = [dict(zip(["code", "label", "aliases", *SERVICE_FLAGS, "sort"], r)) for r in SERVICE_SEED]
        zm = []
    if not st:
        st = [dict(zip(["code", "label", "grp", "aliases", *STATUS_FLAGS, "sort"], r)) for r in STATUS_SEED]
    if not sv:
        sv = [dict(zip(["code", "label", "aliases", *SERVICE_FLAGS, "sort"], r)) for r in SERVICE_SEED]
    _cache.update(st=st, sv=sv, zm={z["zone"]: z for z in zm}, at=time.time())
    return _cache


def statuses():
    return _load()["st"]


def services():
    return _load()["sv"]


def _with_aliases(rows) -> list[str]:
    out = []
    for r in rows:
        out.append(r["code"])
        out += list(r.get("aliases") or [])
    return out


def status_codes(flag: str | None = None, group: str | None = None, exclude_group: str | None = None) -> list[str]:
    """Status codes (with their other spellings) that have a flag / are in a group."""
    rows = [r for r in statuses() if (flag is None or r.get(flag)) and (group is None or r["grp"] == group)
            and (exclude_group is None or r["grp"] != exclude_group)]
    return _with_aliases(rows)


def service_codes(flag: str | None = None, without: str | None = None) -> list[str]:
    rows = [r for r in services() if (flag is None or r.get(flag)) and (without is None or not r.get(without))]
    return _with_aliases(rows)


def status_for(group: str, default: str) -> str:
    """The code used when the system moves an account into a group (e.g. ACTIVE -> ON on reconnection)."""
    return next((r["code"] for r in statuses() if r["grp"] == group), default)


def canonical_status(raw: str | None) -> str | None:
    s = (raw or "").strip().upper()
    if not s:
        return None
    for r in statuses():
        if s == r["code"] or s in [a.upper() for a in (r.get("aliases") or [])]:
            return r["code"]
    return s


def canonical_service(raw: str | None) -> str | None:
    s = (raw or "").strip().upper()
    if not s:
        return None
    for r in services():
        if s == r["code"] or s in [a.upper() for a in (r.get("aliases") or [])]:
            return r["code"]
    return s


def service(code: str | None) -> dict:
    c = canonical_service(code) or ""
    return next((r for r in services() if r["code"] == c), {"code": c, "water": True, "sewer": False, "metered": True, "billing_run": True})


def status(code: str | None) -> dict:
    c = canonical_status(code) or ""
    return next((r for r in statuses() if r["code"] == c), {"code": c, "grp": "OTHER", "label": c})


def sql_in(codes: list[str]) -> str:
    """Literal SQL list for queries built as text: ('ON','CONP')."""
    return "(" + ",".join("'" + c.replace("'", "''") + "'" for c in codes) + ")" if codes else "(NULL)"


def scheme_of(zone: str | None) -> str | None:
    z = _load()["zm"].get(zone or "")
    return z["scheme"] if z else None


def label_status(code: str | None) -> str:
    st = status(code)
    return st.get("label") or (code or "")


def label_service(code: str | None) -> str:
    sv = service(code)
    return sv.get("label") or (code or "").replace("_", " ").title()


def engine_service(code: str | None) -> str:
    """The billing calculator knows three service kinds; any service type maps onto one by its flags."""
    s = service(code)
    if s.get("water") and s.get("sewer"):
        return "WATER_AND_SEWER"
    if s.get("sewer"):
        return "SEWER_ONLY"
    if s.get("water"):
        return "WATER_ONLY"
    return s.get("code") or "WATER_ONLY"


def engine_status(code: str | None) -> str:
    """ON/CONP keep their meaning in the calculator; any other status that is billed is billed as ON."""
    c = canonical_status(code) or "ON"
    if c in ("ON", "CONP"):
        return c
    return "ON" if status(c).get("billed") else c


def is_sewer_only(code: str | None) -> bool:
    s = service(code)
    return bool(s.get("sewer") and not s.get("water"))


def is_assessed(code: str | None) -> bool:
    """Billed on an assessed volume (no meter read): sewer-only connections and any service not metered."""
    s = service(code)
    return bool(s.get("billing_run") and not s.get("metered"))


def service_with(water: bool, sewer: bool) -> str | None:
    """The service type with these flags (e.g. water + sewer -> WATER_AND_SEWER)."""
    return next((r["code"] for r in services() if bool(r.get("water")) == water and bool(r.get("sewer")) == sewer and r.get("billing_run")), None)


def service_codes_exact(water: bool, sewer: bool) -> list[str]:
    """Service types with exactly this combination (e.g. water only = water and not sewer)."""
    return _with_aliases([r for r in services() if bool(r.get("water")) == water and bool(r.get("sewer")) == sewer])
