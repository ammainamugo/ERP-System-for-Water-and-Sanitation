"""Reading screening (v4.1): a 0–100 risk score from configurable rules, and the approval matrix that routes each reading.

Every reading is screened twice: on the phone (instant feedback, blind entry) and here at sync (authoritative). Each rule that
fires adds points; the score, the bill impact in shillings and the customer decide the level that must approve it:

    score 0–19 and impact ≤ KES 1,000   → auto-pass (billed with no human touch)
    20–49 or impact ≤ 10,000            → L1 (zone billing supervisor)          SLA 24 h, then L2
    50–79 or impact ≤ 100,000           → L2 (billing / revenue manager)        SLA 24 h, then L3
    80–99, impact > 100,000, or a large customer → L3 (commercial manager)       SLA 48 h
    100 (hard block)                    → blocked until corrected, re-read or verified

All points, thresholds, bands, limits and SLAs are settings (Admin → Billing settings), changed through maker-checker.
"""
import math
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException

from .. import db, refdata
from .common import audit, need_user, plain, setting

RULES = {
    # rule: (label, kind)   kind: BLOCK (hard block), FLAG (adds points), ROUTE (decides the next step)
    "NEGATIVE": ("Current reading below the previous one (no roll-over or meter change recorded)", "BLOCK"),
    "SERIAL_MISMATCH": ("Meter serial scanned does not match the account", "BLOCK"),
    "OVER_CAPACITY": ("Consumption exceeds what the meter can pass (rated flow × days × 24 h)", "BLOCK"),
    "VERY_HIGH": ("Consumption far above the average", "FLAG"),
    "HIGH": ("High consumption (percentage and volume above the average)", "FLAG"),
    "NEW_HIGH": ("New account far above its category's usual", "FLAG"),
    "STAT_HIGH": ("Statistically unusual for this account", "FLAG"),
    "LOW": ("Low consumption", "FLAG"),
    "ZERO": ("Zero consumption on an active account (consecutive cycles)", "FLAG"),
    "STUCK": ("Same reading for several months", "FLAG"),
    "ROLLOVER": ("Meter went round", "FLAG"),
    "SEASONAL": ("Jump compared with the same month last year", "FLAG"),
    "OCR_MISMATCH": ("Typed value differs from the photo's OCR value", "FLAG"),
    "NO_PHOTO": ("No photo (or the photo failed the quality check)", "FLAG"),
    "GEOFENCE": ("GPS outside the meter's geofence, no reason given", "FLAG"),
    "CLOCK": ("Phone clock altered / reading sent long after it was taken", "FLAG"),
    "OUT_OF_WINDOW": ("Reading taken outside the reading window", "FLAG"),
    "READER_PATTERN": ("Reader pattern (too fast, repeated last digits)", "FLAG"),
    "LARGE_CHANGE": ("Large customer: change of more than the set % against the average", "FLAG"),
    "ESTIMATE_STREAK": ("Estimated bills running (cap reached)", "ROUTE"),
    "EXC_FIRST": ("Meter not read: first month for this reason (field investigation ticket)", "FLAG"),
    "EXC_PERSIST": ("Meter not read for several months running (field verification / disconnection ticket)", "FLAG"),
    "NO_METER": ("No meter on site (billed on average; disconnection / replacement ticket)", "FLAG"),
    "CUTOFF_USE": ("Water used while the account is cut off", "FLAG"),
    "DORMANT_USE": ("Reading or use on an account with no active water connection", "FLAG"),
}

# Read-failure codes (could not read) — kept apart from anomaly codes (read, but suspicious). Action: REREAD, VERIFY, SERVICE, ESTIMATE.
FAILURE_CODES = {
    "GATE_LOCKED": ("Gate locked", "REREAD"), "ACCESS_DENIED": ("Access denied", "REREAD"), "METER_BOX_LOCKED": ("Meter box locked", "REREAD"),
    "CUSTOMER_REFUSED": ("Customer refused", "REREAD"), "UNSAFE": ("Dog / unsafe", "REREAD"),
    "METER_COVERED": ("Meter buried / covered", "SERVICE"), "METER_NOT_VISIBLE": ("Meter not visible", "SERVICE"),
    "MISTY": ("Glass fogged / illegible", "SERVICE"), "FADED_DIGITS": ("Faded digits", "SERVICE"), "STUCK": ("Meter stuck", "SERVICE"),
    "BROKEN": ("Meter broken", "SERVICE"), "LEAKING": ("Leak at meter", "SERVICE"), "REVERSING": ("Meter reversing", "SERVICE"),
    "BURIED": ("Meter buried", "SERVICE"),
    "NO_METER": ("Meter missing", "VERIFY"), "TAMPERED": ("Tampered", "VERIFY"), "DEMOLISHED": ("Demolished", "VERIFY"),
    "NOT_IN_USE": ("Premises vacant", "ESTIMATE"), "DISCONNECTED": ("Supply disconnected", "VERIFY"), "OTHER": ("Other", "REREAD"),
    "NOT_SEEN": ("Meter not seen / site not found", "REREAD"), "NO_WATER": ("No water supply", "ESTIMATE"),
}
OBSERVATIONS = {"LEAK_AT_METER": "Leak at meter", "ILLEGAL_SUSPECTED": "Illegal connection suspected", "METER_REVERSED": "Meter fitted backwards",
                "NEW_STRUCTURE": "New structure (more houses)", "CHAMBER_DAMAGED": "Chamber damaged"}
# Rated flow (Q3, m³/h) by meter size in inches, ISO 4064
RATED_FLOW = {0.5: 2.5, 0.75: 4.0, 1.0: 6.3, 1.25: 10.0, 1.5: 16.0, 2.0: 25.0, 3.0: 63.0, 4.0: 100.0, 6.0: 250.0}

DEFAULTS = {
    "points": {"NEGATIVE": 100, "SERIAL_MISMATCH": 100, "OVER_CAPACITY": 100, "VERY_HIGH": 70, "HIGH": 40, "NEW_HIGH": 40,
               "STAT_HIGH": 30, "LOW": 30, "ZERO": 35, "STUCK": 35, "ROLLOVER": 20, "SEASONAL": 20, "OCR_MISMATCH": 45,
               "NO_PHOTO": 50, "GEOFENCE": 40, "CLOCK": 30, "OUT_OF_WINDOW": 30, "READER_PATTERN": 20, "LARGE_CHANGE": 25,
               "ESTIMATE_STREAK": 50, "EXC_FIRST": 20, "EXC_PERSIST": 50, "NO_METER": 20, "CUTOFF_USE": 50, "DORMANT_USE": 50},
    "high_points_max": 70,                       # HIGH scales from its points up to this as the jump grows
    "bands": [20, 50, 80, 100],                  # score ≥ 20 → L1, ≥ 50 → L2, ≥ 80 → L3, 100 → blocked
    "impact_limits": [1000, 10000, 100000],      # KES: above → L1, L2, L3
    "large_customer_level": 3,
    "large_change_pct": 25,
    "sla_hours": {"1": 24, "2": 24, "3": 48},
    "bulk_ceiling": 35,
    "category_rules": {"COMMERCIAL": {"high_factor": 2.5, "abs_tolerance_m3": 15}, "INSTITUTION": {"high_factor": 2.5, "abs_tolerance_m3": 30},
                       "INDUSTRIAL": {"high_factor": 3.0, "abs_tolerance_m3": 50}, "BULK": {"high_factor": 2.0, "abs_tolerance_m3": 100}},
    "geofence_m": 30,
    "photo_required": "ALL",                     # ALL, EXCEPTIONS, FAILURES, NONE
    "failure_photo": True,                       # read-failure codes need a photo
    "failure_actions": {k: v[1] for k, v in FAILURE_CODES.items()},
    "clock_skew_min": 15,
    "seasonal_pct": 250,
    "zero_cycles": 2,
    "reader_burst": [30, 10],                    # more than 30 readings in 10 minutes
    "estimate_cap": 2,                           # after 2 estimates in a row: ground verification; the 3rd needs L2
    "category_default_m3": {"DOMESTIC": 6, "RESIDENTIAL": 6, "COMMERCIAL": 15, "INSTITUTION": 40, "_default": 6},
    "new_connection_days": 30, "new_connection_policy": "CARRY",   # CARRY (skip, first bill actual) or PRORATE
    "reread_days": 3, "verify_days": 5,
    "reread_different_reader": True,
    "control_tolerance_pct": 10,
    "calendar": {"read_from": 1, "read_to": 10, "bill_day": 12, "schemes": {}},
    "ami_silent_days": 3,                        # smart meter silent this long → back on the manual route
    "delegations": [],                           # [{from, to, start, end}]
}


def settings() -> dict:
    s = setting("screening") or {}
    out = {**DEFAULTS, **s}
    out["points"] = {**DEFAULTS["points"], **(s.get("points") or {})}
    return out


def rules_for(acc: dict, base: dict, s: dict | None = None) -> dict:
    """Validation thresholds with the category's own limits (a school's normal swing is a red flag for a household)."""
    s = s or settings()
    cat = (acc.get("category") or "").upper()
    over = next((v for k, v in (s.get("category_rules") or {}).items() if k.upper() in cat), None)
    return {**base, **(over or {})}


# ------------------------------------------------------------------ helpers
def _dist_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(a))


def meter_capacity(size, days: int) -> float | None:
    try:
        inch = float(str(size).replace('"', "").strip())
    except (TypeError, ValueError):
        return None
    q = min(RATED_FLOW.items(), key=lambda kv: abs(kv[0] - inch))[1]
    return q * 24 * days


_TARIFF = {}


def price(category: str, m3: float | None, service: str | None, period: date) -> float | None:
    """Approximate bill for a volume (water by tariff blocks, sewer and levy following) — used for the KES impact."""
    if m3 is None:
        return None
    from .. import tariff_store
    from ..engine import rules as E
    if period not in _TARIFF:
        _TARIFF[period] = tariff_store.for_period(period)[0]
    t = _TARIFF[period]
    try:
        w = float(E.compute_water_bill(category or "", max(0.0, float(m3)), t))
    except Exception:  # noqa: BLE001
        return None
    sv = refdata.service(service or "")
    sewer = w * 0.75 if sv.get("sewer") and sv.get("water") else 0.0
    return round(w + sewer + w * 0.05, 2)


def sla_due(level: int, s: dict | None = None) -> datetime | None:
    if not level or level >= 4:
        return None
    s = s or settings()
    return datetime.now(timezone.utc) + timedelta(hours=float((s.get("sla_hours") or {}).get(str(level), 24)))


# ------------------------------------------------------------------ the screen
def screen(acc: dict, ev: dict, hist: list, period: date, body: dict, source: str, r: dict, s: dict | None = None) -> dict:
    """Rule hits, risk score, KES impact and approval level for one evaluated reading.
    ev: readings.evaluate() result (consumption, expected, flags, status)."""
    s = s or settings()
    pts = s["points"]
    hits = []

    def hit(rule, detail, points=None):
        hits.append({"rule": rule, "points": int(points if points is not None else pts.get(rule, 0)), "detail": detail,
                     "label": RULES.get(rule, (rule,))[0], "kind": RULES.get(rule, (rule, "FLAG"))[1]})

    cons, exp = ev["consumption"], ev["expected"]
    k = int(ev.get("months_spanned") or 1)
    flags = set(ev["flags"])
    # anomaly rules from validation
    if "NEGATIVE" in flags:
        hit("NEGATIVE", f"{body.get('cur_rdg')} is below the previous reading")
    for f in ("VERY_HIGH", "NEW_HIGH", "STAT_HIGH", "LOW", "STUCK", "ROLLOVER"):
        if f in flags:
            hit(f, f"{cons} m³ against an expected {exp} m³" if exp is not None else f)
    xpol = ev.get("policy") or {}
    for f in ("EXC_FIRST", "EXC_PERSIST", "NO_METER", "CUTOFF_USE", "DORMANT_USE"):
        if f in flags:
            hit(f, xpol.get("detail") or f)
    if "HIGH" in flags and exp:
        ratio = (cons / k) / exp if exp else 2
        scaled = pts["HIGH"] + min(1.0, max(0.0, (ratio - 2) / 3)) * (int(s.get("high_points_max", 70)) - pts["HIGH"])
        hit("HIGH", f"{round(ratio * 100)}% of the average ({exp} m³/30 d)", round(scaled))
    if "ZERO" in flags:
        zeros = 0
        for h in reversed(hist):
            if h["kind"] == "ACTUAL" and h["consumption"] is not None and float(h["consumption"]) == 0:
                zeros += 1
            else:
                break
        if zeros + 1 >= int(s.get("zero_cycles", 2)):
            hit("ZERO", f"zero for {zeros + 1} consecutive cycles")
    if cons is not None and cons > 0:
        cap = meter_capacity(acc.get("meter_size") or 0.5, 30 * k)
        if cap and cons > cap:
            hit("OVER_CAPACITY", f"{cons} m³ is more than a {acc.get('meter_size') or '½'}\" meter can pass in {30 * k} days ({round(cap)} m³)")
        ly = next((h for h in hist if h["period"].month == period.month and h["period"].year == period.year - 1 and h["kind"] == "ACTUAL"), None)
        if ly and ly["consumption"] and float(ly["consumption"]) > 0:
            pct = (cons / k) * 100 / float(ly["consumption"])
            if pct >= float(s.get("seasonal_pct", 250)) and cons / k - float(ly["consumption"]) > float(r.get("abs_tolerance_m3", 5)):
                hit("SEASONAL", f"{round(pct)}% of {period.strftime('%b')} last year ({ly['consumption']} m³)")
        if ev.get("large") and exp and abs(cons / k - exp) * 100 / exp > float(s.get("large_change_pct", 25)):
            hit("LARGE_CHANGE", f"{round((cons / k - exp) * 100 / exp)}% against the average")
    # evidence rules
    serial = (body.get("scanned_serial") or "").strip().upper()
    if serial and acc.get("meter_no") and serial.replace(" ", "") != str(acc["meter_no"]).strip().upper().replace(" ", ""):
        hit("SERIAL_MISMATCH", f"scanned {serial}, account has {acc['meter_no']}")
    cur = body.get("cur_rdg")
    if body.get("ocr_value") not in (None, "") and cur not in (None, "") and abs(float(body["ocr_value"]) - float(cur)) >= 1:
        hit("OCR_MISMATCH", f"typed {cur}, photo reads {body['ocr_value']}")
    field = source in ("FIELD", "REREAD", "SELF")
    code = body.get("exception_code")
    pol = s.get("photo_required", "ALL")
    need_photo = field and ((pol == "ALL") or (pol == "FAILURES" and code) or (pol == "EXCEPTIONS" and (code or ev["flags"])))
    if code and s.get("failure_photo") and field:
        need_photo = True
    if need_photo and not body.get("photo") and not body.get("_has_photo"):
        hit("NO_PHOTO", "no photo of the register" if not code else f"no photo for '{code.lower()}'")
    dist = None
    if body.get("latitude") and body.get("longitude") and acc.get("latitude") is not None and acc.get("longitude") is not None:
        dist = round(_dist_m(body["latitude"], body["longitude"], acc["latitude"], acc["longitude"]))
        if dist > float(s.get("geofence_m", 30)) and not (body.get("gps_reason") or "").strip() and field:
            hit("GEOFENCE", f"{dist} m from the meter's recorded position")
    cap_at = body.get("captured_at")
    if cap_at and field:
        try:
            t = datetime.fromisoformat(str(cap_at).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            skew = (t - datetime.now(timezone.utc)).total_seconds() / 60
            if skew > float(s.get("clock_skew_min", 15)) or body.get("auto_time") is False:
                hit("CLOCK", "phone time ahead of the server" if skew > 0 else "automatic time switched off")
            cal = s.get("calendar") or {}
            start = period
            end = (date(period.year + (period.month == 12), period.month % 12 + 1, 1) + timedelta(days=int(cal.get("read_to", 10)) + 5))
            if not (start <= t.date() <= end):
                hit("OUT_OF_WINDOW", f"taken {t.date()}, window {start} – {end}")
        except ValueError:
            pass
    reader = body.get("reader")
    if reader and field:
        burst, mins = (s.get("reader_burst") or [30, 10])[:2]
        n = db.fetch_one("SELECT count(*) n FROM cis_readings WHERE reader=%s AND received_at > now() - make_interval(mins => %s)",
                         (reader, int(mins)))["n"]
        last = [x["cur_rdg"] for x in db.fetch_all("""SELECT cur_rdg FROM cis_readings WHERE reader=%s AND cur_rdg IS NOT NULL
                                                         ORDER BY id DESC LIMIT 9""", (reader,))]
        same_digit = cur not in (None, "") and len(last) >= 9 and len({int(float(x)) % 10 for x in last} | {int(float(cur)) % 10}) == 1
        if n >= int(burst) or same_digit:
            hit("READER_PATTERN", f"{n} readings in {mins} min" if n >= int(burst) else "same last digit on 10 readings")
    # estimates running
    streak = 0
    for h in reversed(hist):
        if h["kind"] == "ESTIMATE":
            streak += 1
        else:
            break
    no_read = cur in (None, "") or code
    if no_read and streak >= int(s.get("estimate_cap", 2)) and not xpol.get("managed"):   # v4.12: run-managed codes raise tickets instead
        hit("ESTIMATE_STREAK", f"{streak} estimates in a row: a ground verification is needed and another estimate needs L2")

    blocked = any(h["kind"] == "BLOCK" for h in hits)
    score = 100 if blocked else min(99, sum(h["points"] for h in hits))     # only a hard rule blocks; flags top out at 99
    bands = s.get("bands") or [20, 50, 80, 100]
    level = 4 if blocked else 3 if score >= bands[2] else 2 if score >= bands[1] else 1 if score >= bands[0] else 0
    impact = None
    if cons is not None and exp is not None and cons >= 0:
        a, b = price(acc.get("category"), cons, acc.get("service"), period), price(acc.get("category"), exp * k, acc.get("service"), period)
        impact = round(abs(a - b), 2) if a is not None and b is not None else None
    lim = s.get("impact_limits") or [1000, 10000, 100000]
    if impact is not None and level < 4:
        il = 3 if impact > lim[2] else 2 if impact > lim[1] else 1 if impact > lim[0] else 0
        if il and (level or score > 0):      # an untouched reading inside its range is never held up by its size alone
            level = max(level, il)
    if ev.get("large") and level and level < 4:
        level = max(level, int(s.get("large_customer_level", 3)))
    if "ESTIMATE_STREAK" in {h["rule"] for h in hits}:
        level = max(level, 2)
    return {"hits": hits, "score": score, "level": level, "impact": impact, "distance": dist, "blocked": blocked, "streak": streak}


# ------------------------------------------------------------------ who may decide
LEVEL_RIGHTS = {1: "reading_l1", 2: "reading_l2", 3: "reading_l3"}


def own_level(username: str | None) -> int:
    r = db.fetch_one("""SELECT p.rights FROM sys_users u LEFT JOIN sys_profiles p ON p.id=u.profile_id
                        WHERE lower(u.username)=lower(%s) AND u.active""", (username or "",))
    rights = (r or {}).get("rights") or {}
    return max([lv for lv, m in LEVEL_RIGHTS.items() if "approve" in rights.get(m, [])] or [0])


def user_level(username: str | None, s: dict | None = None) -> int:
    """The user's reading-approval level, including levels delegated to them for leave (here, and since v4.19 through the
    approvals delegation, which passes on the delegator's reading approve rights)."""
    from ..approvals.delegation import rights_of
    s = s or settings()
    rights = rights_of(username)
    lv = max([n for n, m in LEVEL_RIGHTS.items() if "approve" in rights.get(m, [])] or [own_level(username)])
    today = date.today().isoformat()
    for d in s.get("delegations") or []:
        if (d.get("to") or "").lower() == (username or "").lower() and (d.get("start") or "") <= today <= (d.get("end") or "9999"):
            lv = max(lv, own_level(d.get("from")))
    return lv


def effective_level(x: dict, now=None) -> int:
    """A decision not taken within its SLA climbs one level (L3 stays L3 and alerts the managing director's dashboard)."""
    lv = int(x.get("level") or 0)
    due = x.get("sla_due")
    now = now or datetime.now(timezone.utc)
    if due and lv in (1, 2) and now > due:
        return lv + 1
    return lv


def _has(username, module, action) -> bool:
    """v4.19: the user's own rights plus approve rights delegated to them today."""
    from ..approvals.delegation import rights_of
    return action in (rights_of(username).get(module) or [])


def check_decider(x: dict, by: str, action: str, s: dict | None = None):
    """Approval matrix and segregation of duties for a decision on a reading."""
    s = s or settings()
    if action in ("REREAD", "VERIFY"):             # sending for a field check is not a billing decision: readings staff may do it
        if user_level(by, s) == 0 and not _has(by, "cis_readings", "add"):
            raise HTTPException(403, "Your profile cannot send readings for re-reading")
        return
    if user_level(by, s) == 0 and not _has(by, "cis_readings", "add"):
        raise HTTPException(403, "Your profile cannot decide readings")
    need = int(x.get("level") or 0)
    if (x.get("reader") or "").lower() == by.lower():
        raise HTTPException(403, "You took this reading: another person must decide it")
    if need >= 4 and action in ("ACCEPT", "HOLD"):
        raise HTTPException(400, "This reading is blocked (a hard rule failed): correct it, re-read it, verify it, bill on estimate or reject it")
    if need and min(need, 3) > user_level(by, s) and effective_level(x) > user_level(by, s):
        raise HTTPException(403, f"This reading needs a level {min(need, 3)} approver (risk score {x.get('risk_score')}, "
                                 f"impact KES {float(x.get('impact_kes') or 0):,.0f})")
    if action == "CORRECT" and user_level(by, s) >= 2:
        z = db.fetch_one("SELECT zones FROM sys_users WHERE lower(username)=lower(%s)", (by,))
        acc = db.fetch_one("SELECT zone FROM cis_accounts WHERE acc_no=%s", (x["acc_no"],))
        if z and z.get("zones") and acc and acc["zone"] in z["zones"]:
            raise HTTPException(403, f"You supervise {acc['zone']} directly: an approver from outside the zone must correct this reading")


# ------------------------------------------------------------------ field jobs: re-reads and ground verifications
VERIFY_OUTCOMES = {"CONFIRMED": "Reading confirmed", "CORRECTED": "Reading corrected", "METER_FAULTY": "Meter faulty (estimate and replace)",
                   "LEAK": "Leak after the meter (customer notified)", "TAMPER": "Tamper / illegal use (case opened)", "NO_ACCESS": "Still no access"}
CHECKLIST = ["meter_condition", "running_or_stuck", "leak_after_meter", "bypass_or_illegal", "seal_intact", "house_count", "meter_test_result"]


def create_job(conn, kind: str, acc_no: str, period: date | None, reading_id: int | None, reason: str, source: str, by: str,
               original_reader: str | None = None, ticket_ref: str | None = None, assigned_to: str | None = None) -> int:
    s = settings()
    open_ = conn.execute("SELECT id FROM cis_field_jobs WHERE acc_no=%s AND kind=%s AND status='OPEN'", (acc_no, kind)).fetchone()
    if open_:
        if ticket_ref:
            conn.execute("UPDATE cis_field_jobs SET ticket_ref=coalesce(ticket_ref, %s) WHERE id=%s", (ticket_ref, open_[0]))
        return open_[0]
    days = int(s.get("reread_days" if kind == "REREAD" else "verify_days", 3 if kind == "REREAD" else 5))
    if not assigned_to and kind == "REREAD":
        assigned_to = _nearest_reader(conn, acc_no, original_reader)
    jid = conn.execute("""INSERT INTO cis_field_jobs (kind, reading_id, acc_no, period, reason, source, original_reader, assigned_to, due_at,
                              ticket_ref, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now() + make_interval(days => %s),%s,%s) RETURNING id""",
                       (kind, reading_id, acc_no, period, reason, source, original_reader, assigned_to, days, ticket_ref, by)).fetchone()[0]
    audit("field_job", jid, "CREATE", {"kind": kind, "acc_no": acc_no, "reason": reason, "source": source, "assigned_to": assigned_to}, by, conn)
    return jid


def _nearest_reader(conn, acc_no, not_reader):
    """A reader already on that route this cycle (not the one who took the original reading)."""
    r = conn.execute("""SELECT r.reader FROM cis_readings r JOIN cis_accounts a USING (acc_no)
                        WHERE a.route = (SELECT route FROM cis_accounts WHERE acc_no=%s) AND r.received_at > now() - interval '20 days'
                          AND r.reader IS NOT NULL AND lower(r.reader) <> lower(coalesce(%s,'')) AND r.source IN ('FIELD','REREAD')
                        GROUP BY 1 ORDER BY max(r.received_at) DESC LIMIT 1""", (acc_no, not_reader)).fetchone()
    return r[0] if r else None


def jobs(status: str = "OPEN", kind: str = "", assigned: str = "", q: str = "") -> dict:
    w, a = ["TRUE"], []
    if status:
        w.append("j.status=%s"); a.append(status)
    if kind:
        w.append("j.kind=%s"); a.append(kind)
    if assigned:
        w.append("lower(j.assigned_to)=lower(%s)"); a.append(assigned)
    if q:
        w.append("(j.acc_no ILIKE %s OR c.name ILIKE %s OR j.ticket_ref ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"""SELECT j.*, c.name, c.zone, c.route, c.meter_no, c.landmark, c.latitude, c.longitude, c.households,
                                   r.cur_rdg orig_rdg, r.consumption orig_m3, r.expected, r.risk_score, r.photo orig_photo,
                                   (j.status='OPEN' AND j.due_at < now()) overdue
                            FROM cis_field_jobs j JOIN cis_accounts c USING (acc_no) LEFT JOIN cis_readings r ON r.id=j.reading_id
                            WHERE {' AND '.join(w)} ORDER BY (j.status='OPEN') DESC, j.due_at NULLS LAST, j.id DESC LIMIT 500""", a)
    counts = db.fetch_one("""SELECT count(*) FILTER (WHERE status='OPEN' AND kind='REREAD') reread, count(*) FILTER (WHERE status='OPEN' AND kind='VERIFY') verify,
                                    count(*) FILTER (WHERE status='OPEN' AND assigned_to IS NULL) unassigned,
                                    count(*) FILTER (WHERE status='OPEN' AND due_at < now()) overdue FROM cis_field_jobs""")
    return {"rows": plain(rows), "counts": plain(counts), "outcomes": VERIFY_OUTCOMES, "checklist": CHECKLIST}


def assign_job(jid: int, user: str | None, by: str):
    by = need_user(by)
    j = db.fetch_one("SELECT * FROM cis_field_jobs WHERE id=%s", (jid,))
    if not j or j["status"] != "OPEN":
        raise HTTPException(400, "Job not open")
    from ..auth.workload import require_active
    require_active(user, "reader")
    if user and j["kind"] == "REREAD" and settings().get("reread_different_reader", True) and (j["original_reader"] or "").lower() == user.lower():
        raise HTTPException(400, f"{user} took the original reading: a re-read must be done by a different reader")
    db.execute("UPDATE cis_field_jobs SET assigned_to=%s WHERE id=%s", (user or None, jid))
    audit("field_job", jid, "ASSIGN", {"to": user}, by)
    return {"ok": True}


def complete_job(jid: int, body: dict, by: str) -> dict:
    """Close a re-read or a verification; the result goes back through screening before anything is billed."""
    from . import readings as R
    by = need_user(by)
    j = db.fetch_one("SELECT * FROM cis_field_jobs WHERE id=%s", (jid,))
    if not j or j["status"] != "OPEN":
        raise HTTPException(400, "Job not open")
    if j["kind"] == "REREAD" and settings().get("reread_different_reader", True) and (j["original_reader"] or "").lower() == by.lower():
        raise HTTPException(403, "You took the original reading: a different reader must re-read the meter")
    orig = db.fetch_one("SELECT * FROM cis_readings WHERE id=%s", (j["reading_id"],)) if j["reading_id"] else None
    period = j["period"] or (orig["period"] if orig else None)
    outcome = (body.get("outcome") or "").upper()
    new_id = None
    if body.get("cur_rdg") not in (None, "") or (j["kind"] == "REREAD" and body.get("exception_code")):
        res = R.capture({**body, "acc_no": j["acc_no"], "period": period.isoformat(), "reader": by, "confirmed": True, "_job": jid},
                        by, "REREAD")
        new_id = res.get("id")
        if not outcome:
            if body.get("exception_code"):
                outcome = "NO_ACCESS"
            elif not orig or orig["cur_rdg"] is None:
                outcome = "READ"
            elif abs(float(orig["cur_rdg"]) - float(body["cur_rdg"])) < 1:
                outcome = "CONFIRMED"
            else:
                outcome = "CORRECTED"
    if j["kind"] == "VERIFY" and outcome not in VERIFY_OUTCOMES:
        raise HTTPException(400, "Choose the outcome of the verification")
    if j["kind"] == "REREAD" and not outcome:
        raise HTTPException(400, "Enter the reading (or the reason it still could not be read)")
    notes = (body.get("notes") or "").strip() or None
    with db.connect() as c:
        if j["kind"] == "VERIFY" and orig and orig["status"] not in ("SUPERSEDED", "CANCELLED"):
            if outcome == "CONFIRMED":
                c.execute("""UPDATE cis_readings SET status='FLAGGED', level=LEAST(coalesce(level,1),1), sla_due=now() + interval '24 hours',
                             decision_note='ground verification confirmed the reading' WHERE id=%s""", (orig["id"],))
            elif outcome in ("METER_FAULTY", "TAMPER", "NO_ACCESS"):
                hist = R._history([j["acc_no"]], orig["period"]).get(j["acc_no"], [])
                est = R.estimate(hist, R.rules())
                c.execute("""UPDATE cis_readings SET status='ESTIMATE', billed_m3=%s, decided_by=%s, decided_at=now(),
                             decision_note=%s WHERE id=%s""", (est, by, f"verification: {VERIFY_OUTCOMES[outcome].lower()}", orig["id"]))
            elif outcome == "LEAK":
                c.execute("""UPDATE cis_readings SET status='FLAGGED', level=LEAST(coalesce(level,1),1), decision_note='leak after the meter found: customer notified'
                             WHERE id=%s""", (orig["id"],))
        if outcome in ("METER_FAULTY", "TAMPER") or (outcome == "NO_ACCESS" and j["kind"] == "VERIFY"):
            acc = db.fetch_one("SELECT acc_no, meter_no FROM cis_accounts WHERE acc_no=%s", (j["acc_no"],))
            if not c.execute("SELECT 1 FROM cis_service_requests WHERE acc_no=%s AND status IN ('QUEUED','ASSIGNED')", (j["acc_no"],)).fetchone():
                c.execute("INSERT INTO cis_service_requests (acc_no, meter_no, reason, source, reading_id, created_by) VALUES (%s,%s,%s,'VERIFY',%s,%s)",
                          (j["acc_no"], acc["meter_no"], {"METER_FAULTY": "REPLACE", "TAMPER": "TAMPER"}.get(outcome, "ACCESS"), j["reading_id"], by))
        if outcome == "LEAK":
            from .messaging import queue_sms
            a = db.fetch_one("SELECT mobile FROM cis_accounts WHERE acc_no=%s", (j["acc_no"],))
            if a and a["mobile"]:
                queue_sms(c, a["mobile"], f"NAIVAWASCO: our officer found a leak after your meter ({j['acc_no']}). Please repair it to avoid high bills.",
                          j["acc_no"], "leak", by)
        hh = (body.get("checklist") or {}).get("house_count")
        if hh not in (None, ""):
            c.execute("UPDATE cis_accounts SET households=%s WHERE acc_no=%s AND households IS DISTINCT FROM %s", (int(hh), j["acc_no"], int(hh)))
        c.execute("""UPDATE cis_field_jobs SET status='DONE', outcome=%s, checklist=%s, result_reading_id=%s, notes=%s, done_by=%s, done_at=now()
                     WHERE id=%s""", (outcome, _json(body.get("checklist")), new_id, notes, by, jid))
        audit("field_job", jid, "DONE", {"outcome": outcome, "reading": new_id, "notes": notes}, by, c)
    out = {"ok": True, "outcome": outcome, "reading_id": new_id}
    if outcome == "TAMPER" and j["source"] == "TAMPER":          # v4.2: self-reconnection after a disconnection
        from .collections import on_tamper_confirmed
        out["self_reconnection"] = on_tamper_confirmed(j, by)
    return out


def cancel_job(jid: int, reason: str, by: str):
    by = need_user(by)
    db.execute("UPDATE cis_field_jobs SET status='CANCELLED', notes=%s, done_by=%s, done_at=now() WHERE id=%s AND status='OPEN'", (reason, by, jid))
    audit("field_job", jid, "CANCEL", {"reason": reason}, by)
    return {"ok": True}


def _json(v):
    import json
    return json.dumps(v) if v is not None else None
