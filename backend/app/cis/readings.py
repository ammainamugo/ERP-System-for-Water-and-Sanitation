"""Meter readings: capture (field app, upload, office), validation against each account's own history, and
the decisions that make a reading billable.

Validation follows the high/low method of utility billing systems (Oracle CC&B, SAP IS-U, Infor): an expected
consumption is estimated from the account's history, a low and a high limit are derived from it, and a reading
outside them is flagged for review before billing. Expected = moving average of the last `window` actual
readings since the account was created; fewer than `min_history` actual readings -> the category's median
(new accounts). Limits = expected x low/high factor, but never closer to the expected than `abs_tolerance_m3`.
Further checks: negative and roll-over, zero on an active account, statistical outlier (z-score), stuck meter,
a run of estimated bills, a check meter. A reading inside the limits is OK and billed as read.
"""
import base64
import io
import json
import statistics
import uuid
from collections import defaultdict
from datetime import date, datetime

import openpyxl
from fastapi import HTTPException

from .. import config, db, refdata
from .common import FLAG_TEXT, RANK, READER_EXCEPTIONS, SEVERITY, audit, need_user, plain, rules

PHOTO_DIR = config.DATA_DIR / "photos"

# How a reading was obtained, what it is for, and what its status means to people used to the old system.
METHODS = {"ACTUAL": "Actual — the meter was read", "ESTIMATE": "Estimate — the meter could not be read (give the reason)",
           "AVERAGE": "Average — bill on the account's average (office decision)"}
BILL_TYPES = {"MONTHLY": "Monthly bill", "FINAL": "Final reading (closing or meter removal)"}
# reading status -> the simple status shown on screens: ACTIVE (will be billed), PENDING (waiting for a decision), CANCELLED
STATUS_GROUP = {"OK": "ACTIVE", "ACCEPTED": "ACTIVE", "CORRECTED": "ACTIVE", "ESTIMATE": "ACTIVE", "SERVICE": "ACTIVE", "CARRIED": "ACTIVE",
                "FLAGGED": "PENDING", "REREAD": "PENDING", "HELD": "PENDING", "CANCELLED": "CANCELLED", "SUPERSEDED": "CANCELLED"}
STATUS_HELP = {
    "ACTIVE": "Accepted for billing: within range, approved after review, corrected, or billed on average.",
    "PENDING": "Waiting for a decision: an exception to approve, or sent back for re-reading / inspection.",
    "CANCELLED": "Not used for billing: cancelled by the office, or replaced by a later reading of the same month.",
}


# ------------------------------------------------------------------ history and expected consumption
def _history(acc_nos: list[str] | None, before: date) -> dict:
    """acc_no -> list of history rows before `before`, oldest first."""
    sql = "SELECT acc_no, period, prev_rdg, cur_rdg, consumption, kind FROM cis_history WHERE period < %s"
    args = [before]
    if acc_nos is not None:
        sql += " AND acc_no = ANY(%s)"
        args.append(acc_nos)
    out = defaultdict(list)
    for r in db.fetch_all(sql + " ORDER BY acc_no, period", args):
        out[r["acc_no"]].append(r)
    return out


_MED_CACHE: dict = {}


def _category_medians(before: date) -> dict:
    import time
    hit = _MED_CACHE.get(before)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    rows = db.fetch_all("""SELECT a.category, percentile_cont(0.5) WITHIN GROUP (ORDER BY h.consumption) m
                           FROM cis_history h JOIN cis_accounts a USING (acc_no)
                           WHERE h.kind='ACTUAL' AND h.consumption > 0 AND h.period >= (%s::date - interval '12 months')
                             AND h.period < %s GROUP BY 1""", (before, before))
    out = {r["category"]: float(r["m"]) for r in rows}
    _MED_CACHE[before] = (time.time(), out)
    return out


def expected(hist: list, r: dict, category_median: float | None):
    actual = [float(h["consumption"]) for h in hist if h["kind"] == "ACTUAL" and h["consumption"] is not None
              and float(h["consumption"]) >= 0]
    w = actual[-int(r["window"]):]
    if len(actual) >= int(r["min_history"]):
        exp = sum(w) / len(w)
        sd = statistics.pstdev(actual) if len(actual) >= 6 else None
        per = [h["period"] for h in hist if h["kind"] == "ACTUAL" and h["consumption"] is not None and float(h["consumption"]) >= 0][-len(w):]
        span = f" ({per[0]:%b %Y}–{per[-1]:%b %Y})" if per and hasattr(per[0], "strftime") else ""
        return {"expected": exp, "n": len(w), "basis": f"average of the last {len(w)} actual readings{span}, per 30 days",
                "mean_all": sum(actual) / len(actual), "sd": sd, "n_all": len(actual), "new": False}
    if category_median is not None:
        return {"expected": category_median, "n": len(actual), "basis": "category median (new account)", "sd": None,
                "mean_all": None, "n_all": len(actual), "new": True}
    return {"expected": None, "n": len(actual), "basis": "no history", "sd": None, "mean_all": None, "n_all": 0, "new": True}


def limits(exp: float, r: dict, new: bool = False):
    if exp is None:
        return None, None
    tol = float(r["abs_tolerance_m3"])
    hf = float(r["new_account_factor"] if new else r["high_factor"])
    high = max(exp * hf, exp + tol)
    low = max(0.0, min(exp * float(r["low_factor"]), exp - tol))
    return round(low, 2), round(high, 2)


def estimate(hist: list, r: dict):
    """Volume to bill on average: mean of the last `estimate_months` actual readings, counting only readings from the
    last `estimate_max_age_months` (an actual reading from years ago says little about use today: such meters are
    billed nil and flagged for an actual reading)."""
    if not hist:
        return 0.0
    ref = hist[-1]["period"]
    age = int(r.get("estimate_max_age_months", 12))
    cut = date(ref.year - (age // 12) - (1 if ref.month <= age % 12 else 0), (ref.month - age % 12 - 1) % 12 + 1, 1)
    actual = [float(h["consumption"]) for h in hist if h["kind"] == "ACTUAL" and h["consumption"] is not None
              and float(h["consumption"]) >= 0 and h["period"] > cut]
    last = actual[-int(r["estimate_months"]):]
    return round(sum(last) / len(last), 2) if last else 0.0


# ------------------------------------------------------------------ v4.12 reasons, runs and the exception policy
# Reason wording in vendor reports and old listings -> reader exception code (checked in order: the first match wins)
REASON_WORDS = [
    (("METER BOX LOCKED", "BOX LOCKED", "PADLOCK"), "METER_BOX_LOCKED"),
    (("GATE LOCKED", "GATE CLOSED", "LOCKED", "SCHOOL CLOSED"), "GATE_LOCKED"),
    (("METER COVERED", "BURIED", "COVERED"), "METER_COVERED"),
    (("NOT SEEN", "INVISIBLE", "SITE UNKNOWN", "NOT VISIBLE", "NOT TRACED", "NOT FOUND", "CANT BE TRACED"), "NOT_SEEN"),
    (("NO WATER",), "NO_WATER"),
    (("NOT USING", "NOT IN USE", "VACANT"), "NOT_IN_USE"),
    (("ACCESS DENIED", "DENIED ACCESS", "NO-ACCESS", "NO ACCESS", "INACCESSIBLE"), "ACCESS_DENIED"),
    (("NO METER", "METER REMOVED", "STOLEN"), "NO_METER"),
    (("FAULTY", "DAMAGED", "BROKEN"), "BROKEN"),
    (("STOPPED", "STUCK"), "STUCK"),
    (("MISTY", "FOGGED"), "MISTY"),
    (("LEAK",), "LEAKING"),
    (("REVERS",), "REVERSING"),
    (("DOG", "UNSAFE"), "UNSAFE"),
    (("REFUSED",), "CUSTOMER_REFUSED"),
    (("DEMOLISHED",), "DEMOLISHED"),
    (("TAMPER",), "TAMPERED"),
    (("DISCONNECTED",), "DISCONNECTED"),
]
# Outcome labels the old system put in "Exception Type" for meters that WERE read: kept as its flag, never a reason
VENDOR_OUTCOMES = ("OVER-CONSUMPTION", "UNDER-CONSUMPTION", "UNDER-", "LAST-BILL-ESTIMATE", "INSTITUTION", "NONE", "METER-REVERSING",
                   "WATER_AND_SEWER", "ZERO-CONSUMPTION", "PENDING-MEMO")


def reason_code(text) -> str | None:
    """Reader exception code for a reason written in words ('Gate Locked', 'no meter present', 'METER_COVERED')."""
    t = " ".join(str(text or "").upper().replace("_", " ").split())
    if not t or t in ("NULL", "NAN"):
        return None
    if t.replace(" ", "_") in READER_EXCEPTIONS:
        return t.replace(" ", "_")
    for words, code in REASON_WORDS:
        if any(w in t for w in words):
            return code
    return None


def _add_months(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 + n
    return date(m // 12, m % 12 + 1, 1)


def exception_history(acc_nos: list[str] | None, period: date, months: int = 12) -> dict:
    """acc_no -> {month: reason code} for the months before `period`: '' = read, '?' = not read (reason unknown).
    Readings captured here win; earlier months come from the posted listings (their exempt type)."""
    start = _add_months(period, -months)
    out: dict = defaultdict(dict)
    where, args = "", [start, period]
    if acc_nos is not None:
        where, args = " AND acc_no = ANY(%s)", args + [acc_nos]
    for x in db.fetch_all(f"""SELECT acc_no, period, upper(coalesce(reading,'')) rd, exempt_type FROM billing_listing
                              WHERE stage='POSTED' AND period >= %s AND period < %s{where}""", args):
        out[x["acc_no"]][x["period"]] = "" if x["rd"].startswith("ACT") else (reason_code(x["exempt_type"]) or "?")
    for x in db.fetch_all(f"""SELECT DISTINCT ON (acc_no, period) acc_no, period, exception_code, cur_rdg FROM cis_readings
                              WHERE period >= %s AND period < %s AND status NOT IN ('SUPERSEDED','CANCELLED'){where}
                              ORDER BY acc_no, period, id DESC""", args):
        out[x["acc_no"]][x["period"]] = x["exception_code"] or ("" if x["cur_rdg"] is not None else "?")
    return out


def run_before(prior: dict | None, period: date, codes) -> int:
    """Months in a row, just before `period`, not read for one of `codes`."""
    n, d = 0, _add_months(period, -1)
    while prior and prior.get(d) in codes:
        n += 1
        d = _add_months(d, -1)
    return n


def exception_policy(acc: dict, code: str | None, prior: dict | None, period: date | None, r: dict) -> dict:
    """What a reason-not-read does this month (v4.12):
    repeat codes (gate locked, covered, not seen, no water, access denied, not in use ...): month 1 of a run is flagged and
      raises a field-investigation ticket; months 2..escalate-1 are billed on average quietly; the escalation month (4th)
      is flagged and raises a field-verification / disconnection ticket; later months stay quiet (the ticket is re-raised
      if it was closed with the meter still unread).
    NO_METER: billed on average from the first month; flagged the first month, afterwards only on a connected (ON) account;
      a disconnection-from-main / meter-replacement ticket is kept open."""
    if not code or period is None:
        return {}
    st = (acc.get("status") or "").upper()
    if code == "NO_METER":
        n = 1 + run_before(prior, period, {"NO_METER"})
        flag = n == 1 or st == (r.get("connected_status") or "ON")
        return {"managed": True, "n": n, "flag": "NO_METER" if flag else None, "ticket": "NO_METER",
                "detail": f"no meter, month {n} in a row" + ("" if flag else " (not connected: not flagged)")}
    codes = set(r.get("repeat_codes") or [])
    if code not in codes:
        return {}
    n = 1 + run_before(prior, period, codes)
    esc = int(r.get("repeat_escalate_month", 4))
    if n == 1:
        return {"managed": True, "n": n, "flag": "EXC_FIRST" if r.get("repeat_first_review", True) else None, "ticket": "INVESTIGATE", "detail": f"{code.lower().replace('_', ' ')}: first month"}
    if n < esc:
        return {"managed": True, "n": n, "flag": None, "ticket": None, "detail": f"{code.lower().replace('_', ' ')}: month {n}, billed on average"}
    return {"managed": True, "n": n, "flag": "EXC_PERSIST" if n == esc else None, "ticket": "DISCONNECT",
            "detail": f"{code.lower().replace('_', ' ')}: month {n} not read"}


def _monthly_actuals(hist: list, months: int) -> list[float]:
    """Actual consumption per month over the last `months` months of history: an actual reading after estimated months is
    spread over the months it covers (so a catch-up reading is not taken for one month's use)."""
    if not hist:
        return []
    cut = _add_months(hist[-1]["period"].replace(day=1), -(months - 1)) if hasattr(hist[-1]["period"], "year") else None
    vals, k = [], 1
    for h in hist:
        if h["kind"] == "ESTIMATE":
            k += 1
            continue
        if h["kind"] == "ACTUAL" and h["consumption"] is not None and float(h["consumption"]) >= 0 and (cut is None or h["period"] >= cut):
            vals.append(float(h["consumption"]) / k)
        k = 1
    return vals


def evaluate(acc: dict, hist: list, cur_rdg, prev_rdg, exception_code, r: dict, category_median=None,
             prior: dict | None = None, period: date | None = None) -> dict:
    """Flags for one reading. Returns consumption, expected, limits, flags, severity, status.
    prior / period (v4.12): the account's reasons-not-read in earlier months, for the exception policy."""
    e = expected(hist, r, category_median)
    exp = e["expected"]
    low, high = limits(exp, r, e["new"])
    flags = []
    cons = None
    k = 1                                  # months this reading covers: 1 + estimated months since the last actual reading
    for h in reversed(hist):
        if h["kind"] == "ESTIMATE":
            k += 1
        else:
            break
    status_acc = (acc.get("status") or "").upper()
    st = refdata.status(status_acc)
    connected = status_acc == (r.get("connected_status") or "ON")
    cut_off = status_acc == "CONP" or st.get("grp") == "DISCONNECTED"
    if acc.get("meter_role") in ("CHECK", "MASTER") or st.get("grp") == "CHECK":
        flags.append("CHECK_METER")
    if not st.get("read_meter"):
        flags.append("INACTIVE")
    if exception_code or cur_rdg is None:
        flags.append("NO_READING")
    else:
        cur = float(cur_rdg)
        if prev_rdg is None:
            flags.append("NO_PREVIOUS")
            cons = None
        else:
            prev = float(prev_rdg)
            cons = cur - prev
            if cons < 0:
                digits = int(acc.get("meter_dials") or len(str(int(prev))) or 1)
                top = 10 ** digits
                if prev >= 0.9 * top and cur <= 0.1 * top:
                    cons = top - prev + cur
                    flags.append("ROLLOVER")
                else:
                    flags.append("NEGATIVE")
        if cons is not None and cons >= 0 and exp is not None:
            cn = cons / k                  # normalised to one cycle (30 days) when estimates were billed in between
            if cn > exp * float(r["very_high_factor"]) and cn - exp > float(r["abs_tolerance_m3"]):
                flags.append("NEW_HIGH" if e["new"] else "VERY_HIGH")
            elif cn > high:
                flags.append("NEW_HIGH" if e["new"] else "HIGH")
            elif e["sd"] and e["sd"] > 0 and (cn - e["mean_all"]) / e["sd"] > float(r["z_score"]) \
                    and cn - exp > float(r["abs_tolerance_m3"]):
                flags.append("STAT_HIGH")
            if cons == 0 and exp >= float(r["zero_min_avg"]) and st.get("billed"):
                flags.append("ZERO")
            elif 0 < cn < low:
                flags.append("LOW")
        # stuck: unchanged reading for N months (this one included)
        if cons == 0 and exp and exp > 0:
            sk = int(r["stuck_months"]) - 1
            last = hist[-sk:] if sk > 0 else []
            if len(last) == sk and all(h["cur_rdg"] is not None and h["prev_rdg"] is not None
                                      and float(h["cur_rdg"]) == float(h["prev_rdg"]) for h in last):
                flags.append("STUCK")
        # v4.12 -------------------------------------------------------------------------------------------------
        if cons is not None and cons >= 0:
            sv = refdata.service(acc.get("service") or "")
            if not connected:                     # cut off / pending / dormant: zero or low use is expected, not an exception
                flags = [f for f in flags if f not in ("ZERO", "LOW", "STUCK")]
            elif cons == 0 and sv.get("water") and sv.get("sewer"):
                flags = [f for f in flags if f not in ("ZERO", "STUCK")]      # water & sewer at zero: billed sewer on its average
            if r.get("range_check", True):
                vals = _monthly_actuals(hist, int(r.get("range_months", 12)))
                if len(vals) >= int(r["min_history"]):
                    cn = cons / k
                    if cn <= max(vals):           # within the account's own 12-month range: not high
                        flags = [f for f in flags if f not in ("HIGH", "VERY_HIGH", "STAT_HIGH")]
                    if cn >= min(vals):           # ... and not low
                        flags = [f for f in flags if f != "LOW"]
            if cut_off and cons > 0:
                last = next((h for h in reversed(hist) if h["consumption"] is not None), None)
                if not last or float(last["consumption"]) <= 0:      # first month of use while cut off
                    flags.append("CUTOFF_USE")
            if st.get("grp") == "DORMANT":
                flags.append("DORMANT_USE")       # NAWC / dormant with an actual reading
    pol = exception_policy(acc, exception_code, prior, period, r)
    if cur_rdg is None and not exception_code:
        pol = {}
    if pol.get("flag"):
        flags.append(pol["flag"])
    if "CUTOFF_USE" in flags:                 # first month of use while cut off: flagged + a ticket (later months stay quiet)
        pol = {**pol, "ticket": pol.get("ticket") or "CUTOFF_USE", "m3": round(cons, 3),
               "detail": pol.get("detail") or f"{round(cons, 3)} m³ used while cut off"}
    sk = int(r["estimate_streak"])
    if not pol.get("managed") and len(hist) >= sk and all(h["kind"] == "ESTIMATE" for h in hist[-sk:]):
        flags.append("ESTIMATE_STREAK")
    sev = max((SEVERITY[f] for f in flags), key=lambda s: RANK[s], default=None)
    blocking = [f for f in flags if f not in ("NO_PREVIOUS", "CHECK_METER", "INACTIVE", "ESTIMATE_STREAK", "NO_READING")]
    large = exp is not None and exp >= float(r["large_customer_m3"])
    if large and sev == "warn":
        sev = "error"            # priority customers: review first
    return {"consumption": None if cons is None else round(cons, 3), "expected": None if exp is None else round(exp, 2),
            "low": low, "high": high, "basis_n": e["n"], "basis": e["basis"], "flags": flags, "severity": sev,
            # a meter that could not be read is billed on average without review (the reason is kept; meter-condition
            # reasons queue the meter for servicing); a large customer's no-read is reviewed
            "status": "FLAGGED" if blocking or ("NO_READING" in flags and large) else ("ESTIMATE" if "NO_READING" in flags else "OK"),
            "large": large, "months_spanned": k, "policy": pol,
            "estimate": estimate(hist, r)}


def _billed(ev):
    return ev["consumption"] if ev["status"] == "OK" else (ev["estimate"] if ev["status"] == "ESTIMATE" else None)


# ------------------------------------------------------------------ capture
def _account(acc_no):
    a = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not a:
        raise HTTPException(404, f"Account {acc_no} not found")
    return a


def _prev_reading(acc, period, hist):
    """Previous reading: the last accepted reading here, else the last history reading."""
    r = db.fetch_one("""SELECT cur_rdg, rdg_date FROM cis_readings WHERE acc_no=%s AND period < %s AND cur_rdg IS NOT NULL
                        AND status IN ('OK','ACCEPTED','CORRECTED') ORDER BY period DESC, id DESC LIMIT 1""",
                     (acc["acc_no"], period))
    mi = acc.get("meter_installed_on")
    if mi and acc.get("last_reading") is not None and (not r or (r["rdg_date"] and r["rdg_date"] < mi)):
        return float(acc["last_reading"])      # meter changed since: start from the new meter's initial reading
    if r:
        return float(r["cur_rdg"])
    for h in reversed(hist):
        if h["cur_rdg"] is not None and h["kind"] == "ACTUAL":
            return float(h["cur_rdg"])
    if acc.get("last_reading") is not None:
        return float(acc["last_reading"])
    return None


def _save_photo(data: str | None) -> str | None:
    if not data:
        return None
    if "," in data:
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=False)
    except (ValueError, TypeError):
        raise HTTPException(400, "The photo could not be read: take it again") from None
    if raw[:2] != b"\xff\xd8" and raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise HTTPException(400, "The photo must be a JPEG or PNG picture")
    if len(raw) > 6_000_000:
        raise HTTPException(400, "Photo too large")
    now = datetime.now()
    folder = PHOTO_DIR / f"{now:%Y}" / f"{now:%m}"
    folder.mkdir(parents=True, exist_ok=True)
    ext = "png" if raw[:4] == b"\x89PNG" else "jpg"
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(raw)
    return f"{now:%Y}/{now:%m}/{name}"


def capture(body: dict, by: str | None, source: str = "FIELD") -> dict:
    """Record one reading (or a reason it could not be read), validate it and screen it (risk score and approval level).
    Earlier readings of the same account and month are superseded, never overwritten. A retried sync with the same
    client_uuid returns the reading already stored. The response tells a field reader only whether to check again -
    never the expected value (blind entry: readers do not see past usage)."""
    from . import screening as SC
    if body.get("client_uuid"):
        dup = db.fetch_one("SELECT id, status FROM cis_readings WHERE client_uuid=%s", (str(body["client_uuid"]),))
        if dup:
            return {"id": dup["id"], "status": dup["status"], "group": STATUS_GROUP.get(dup["status"]), "recheck": False, "duplicate": True}
    period = date.fromisoformat(str(body["period"])[:10]).replace(day=1)
    acc = _account(str(body["acc_no"]).strip())
    cyc = db.fetch_one("SELECT status FROM cis_cycles WHERE period=%s", (period,))
    if not cyc:
        raise HTTPException(400, f"No billing cycle is open for {period:%B %Y}")
    if cyc["status"] == "BILLED":
        raise HTTPException(400, f"{period:%B %Y} is billed; readings are closed")
    if not body.get("_job"):
        from .routebooks import check_capture          # v4.4: a route booked to another reader is theirs
        check_capture(acc["acc_no"], period, body.get("reader") or by, source)
    code, cur, method, bill_type = _inputs(body)
    s = SC.settings()
    r = SC.rules_for(acc, rules(), s)
    hist = _history([acc["acc_no"]], period).get(acc["acc_no"], [])
    prev = _prev_reading(acc, period, hist)
    med = _category_medians(period).get(acc["category"])
    prior = exception_history([acc["acc_no"]], period).get(acc["acc_no"], {})
    ev = evaluate(acc, hist, cur, prev, code, r, med, prior, period)
    office_avg = method == "AVERAGE"
    if office_avg:                      # the office decided to bill on average: no review needed
        if not (body.get("note") or "").strip():
            raise HTTPException(400, "Say why this account is billed on average")
        ev = {**ev, "status": "ESTIMATE"}
    ask_recheck = source == "FIELD" and not body.get("confirmed") and cur is not None \
        and any(f in ev["flags"] for f in ("NEGATIVE", "VERY_HIGH", "HIGH", "NEW_HIGH", "LOW", "STAT_HIGH"))
    if ask_recheck:                     # blind entry: re-enter from scratch, then the warning
        return {"recheck": True, "message": "Please check the meter reading again and enter it from scratch."}
    sc = SC.screen(acc, ev, hist, period, {**body, "cur_rdg": cur, "exception_code": code, "reader": body.get("reader") or by}, source, r, s)
    status = ev["status"]
    if office_avg:
        status, sc["level"] = "ESTIMATE", 0
    elif code or cur is None:           # read failure: billed on estimate unless the cap or a large customer needs a decision
        status, sc["level"] = _no_read_status(ev, sc)
    elif sc["level"] > 0:
        status = "FLAGGED"
    else:
        status = "OK"                   # every rule passed (a single zero, for example, is not an exception)
    ev = {**ev, "status": status}
    photo = _save_photo(body.get("photo"))
    with db.connect() as c:
        replaced = c.execute("UPDATE cis_readings SET status='SUPERSEDED' WHERE period=%s AND acc_no=%s AND status NOT IN ('SUPERSEDED','CANCELLED') RETURNING id",
                             (period, acc["acc_no"])).fetchall()
        row = c.execute("""INSERT INTO cis_readings (period, acc_no, meter_no, prev_rdg, cur_rdg, consumption, rdg_date, reader,
                               source, exception_code, note, photo, latitude, longitude, gps_accuracy, captured_at,
                               reader_confirmed, expected, low_limit, high_limit, basis_n, flags, severity, status, billed_m3,
                               method, bill_type, decided_by, decided_at, decision_note,
                               risk_score, level, impact_kes, rule_hits, sla_due, client_uuid, scanned_serial, ocr_value, observations,
                               device, gps_distance, gps_reason, months_spanned)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                                   %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (period, acc["acc_no"], body.get("meter_no") or acc["meter_no"], prev, cur, ev["consumption"],
                         body.get("rdg_date") or date.today(), body.get("reader") or by, source, code, body.get("note"), photo,
                         body.get("latitude"), body.get("longitude"), body.get("gps_accuracy"),
                         body.get("captured_at") or datetime.now(), bool(body.get("confirmed")), ev["expected"], ev["low"],
                         ev["high"], ev["basis_n"], ev["flags"], ev["severity"], ev["status"],
                         _billed(ev), method, bill_type, by if office_avg else None, datetime.now() if office_avg else None,
                         "billed on average by the office" if office_avg else None,
                         sc["score"], sc["level"], sc["impact"], json.dumps(sc["hits"]), SC.sla_due(sc["level"], s) if status == "FLAGGED" else None,
                         body.get("client_uuid"), body.get("scanned_serial"), body.get("ocr_value") or None,
                         [o for o in (body.get("observations") or []) if o] or None, body.get("device"), sc["distance"],
                         body.get("gps_reason"), ev["months_spanned"])).fetchone()[0]
        if body.get("latitude") and body.get("longitude") and acc["latitude"] is None:
            c.execute("UPDATE cis_accounts SET latitude=%s, longitude=%s WHERE acc_no=%s",
                      (body["latitude"], body["longitude"], acc["acc_no"]))
        reader = body.get("reader") or by
        action = (s.get("failure_actions") or {}).get(code) if code else None
        if (ev.get("policy") or {}).get("managed") and r.get("repeat_tickets", True):
            action = None                   # v4.12: the CRM ticket to the route's plumber replaces the re-read job
        if code and (code in r["service_codes"] or action == "SERVICE"):
            _queue_service(c, acc, code, row, reader, "READING")
        if not body.get("_job"):
            if action in ("REREAD", "VERIFY") and source in ("FIELD", "UPLOAD", "OFFICE", "SELF"):
                SC.create_job(c, action, acc["acc_no"], period, row, f"read failure: {code.lower()}", "READ_FAILURE", reader or "system", reader)
            if any(h["rule"] == "ESTIMATE_STREAK" for h in sc["hits"]):
                SC.create_job(c, "VERIFY", acc["acc_no"], period, row, f"{sc['streak']} estimates in a row", "ESTIMATE_CAP", "system", reader)
            for o in body.get("observations") or []:
                if o in ("LEAK_AT_METER", "METER_REVERSED", "CHAMBER_DAMAGED"):
                    _queue_service(c, acc, o, row, reader, "OBSERVATION")
                elif o in ("ILLEGAL_SUSPECTED", "NEW_STRUCTURE"):
                    SC.create_job(c, "VERIFY", acc["acc_no"], period, row, SC.OBSERVATIONS.get(o, o).lower(), "OBSERVATION", reader or "system", None)
            from .collections import tamper_check          # v4.2: consumption on a disconnected account
            tamper_check(c, acc["acc_no"], cur, period, row, reader)
        audit("reading", row, "CAPTURE", {"acc_no": acc["acc_no"], "cur": cur, "code": code, "flags": ev["flags"], "score": sc["score"],
                                          "level": sc["level"], "source": source, "method": method, "bill_type": bill_type,
                                          "replaced": [x[0] for x in replaced] or None}, reader, c)
    ticket = None
    pol = ev.get("policy") or {}
    if pol.get("ticket") and r.get("repeat_tickets", True) and not body.get("_job"):
        from .reading_tickets import raise_ticket                 # after the reading is saved: a CRM problem never loses it
        ticket = raise_ticket(pol["ticket"], acc, period, row, code, pol.get("n") or 1, pol.get("m3"))
        if ticket:
            db.execute("UPDATE cis_readings SET ticket_ref=%s WHERE id=%s", (ticket["ref"], row))
    return {"id": row, "status": ev["status"], "group": STATUS_GROUP.get(ev["status"]), "recheck": False,
            "billed_m3": _billed(ev), "flags": ev["flags"], "risk_score": sc["score"], "level": sc["level"],
            "ticket": (ticket or {}).get("ref")}


POLICY_FLAGS = ("EXC_FIRST", "EXC_PERSIST", "NO_METER")


def _no_read_status(ev, sc) -> tuple[str, int]:
    """Status and approval level of a meter that was not read: billed on average unless something needs a decision.
    A month flagged only by the exception policy (first month, 4th month, no meter) needs L1; anything else L2."""
    flagged = sc["level"] >= 2 or ev["status"] == "FLAGGED"
    if not flagged:
        return "ESTIMATE", 0
    only_policy = sc["level"] < 2 and all(f in POLICY_FLAGS or f in ("NO_READING", "INACTIVE", "CHECK_METER", "NO_PREVIOUS")
                                          for f in ev["flags"]) and not ev.get("large")
    return "FLAGGED", max(sc["level"], 1 if only_policy else 2)


def _inputs(body: dict):
    """Reason code, current reading, method and bill type from a capture / preview request, checked."""
    code = (body.get("exception_code") or "").strip().upper() or None
    if code and code not in READER_EXCEPTIONS:
        raise HTTPException(400, "Unknown reason code")
    cur = body.get("cur_rdg")
    cur = None if cur in (None, "") else float(cur)
    method = (body.get("method") or ("ESTIMATE" if code or cur is None else "ACTUAL")).upper()
    if method not in METHODS:
        raise HTTPException(400, "Reading method must be ACTUAL, ESTIMATE or AVERAGE")
    bill_type = (body.get("bill_type") or "MONTHLY").upper()
    if bill_type not in BILL_TYPES:
        raise HTTPException(400, "Billing type must be MONTHLY or FINAL")
    if method == "ACTUAL":
        if cur is None:
            raise HTTPException(400, "Enter the current reading")
        if cur < 0:
            raise HTTPException(400, "A meter reading cannot be negative")
        code = None
    elif method == "ESTIMATE":
        if not code:
            raise HTTPException(400, "Choose the reason the meter could not be read")
        cur = None
    else:                               # AVERAGE
        cur, code = None, code
    if bill_type == "FINAL" and method != "ACTUAL":
        raise HTTPException(400, "A final reading must be an actual reading of the meter")
    return code, cur, method, bill_type


def lookup(acc_no: str, period: date):
    """Everything the manual-reading form needs for one account: previous reading, expected range, history."""
    acc = _account(str(acc_no).strip())
    cyc = db.fetch_one("SELECT status FROM cis_cycles WHERE period=%s", (period,))
    r = rules()
    hist = _history([acc["acc_no"]], period).get(acc["acc_no"], [])
    prev = _prev_reading(acc, period, hist)
    last = db.fetch_one("""SELECT period, rdg_date, cur_rdg, reader, status FROM cis_readings WHERE acc_no=%s AND period < %s
                           AND cur_rdg IS NOT NULL AND status IN ('OK','ACCEPTED','CORRECTED') ORDER BY period DESC, id DESC LIMIT 1""",
                        (acc["acc_no"], period))
    med = _category_medians(period).get(acc["category"])
    e = expected(hist, r, med)
    low, high = limits(e["expected"], r, e["new"]) if e["expected"] is not None else (None, None)
    cur = db.fetch_one("""SELECT id, cur_rdg, exception_code, status, method, bill_type, reader, received_at FROM cis_readings
                          WHERE acc_no=%s AND period=%s AND status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY id DESC LIMIT 1""",
                       (acc["acc_no"], period))
    st, sv = refdata.status(acc["status"]), refdata.service(acc["service"])
    warn = []
    if not st.get("read_meter"):
        warn.append(f"Account status {acc['status']} is not read each month (Settings → Account statuses).")
    if not sv.get("metered"):
        warn.append(f"Service {acc['service']} has no meter to read.")
    if acc.get("meter_role") in ("CHECK", "MASTER"):
        warn.append(f"This is a {acc['meter_role'].lower()} meter.")
    if not cyc:
        warn.append(f"No reading cycle is open for {period:%B %Y}.")
    elif cyc["status"] == "BILLED":
        warn.append(f"{period:%B %Y} is billed: readings are closed.")
    recent = [{"period": h["period"].isoformat() if hasattr(h["period"], "isoformat") else h["period"], "m3": h["consumption"],
               "kind": h["kind"], "cur": h["cur_rdg"]} for h in hist[-12:]]
    return {"account": {k: plain(acc).get(k) for k in ("acc_no", "name", "meter_no", "status", "service", "category", "zone", "route",
                                                       "meter_role", "mobile", "plot_no", "landmark", "legacy_acc", "meter_installed_on")},
            "status_label": st.get("label"), "status_group": st.get("grp"),
            "prev_rdg": prev, "last": plain(last) if last else None, "expected": e["expected"], "low": low, "high": high,
            "basis_n": e["n"], "new": e["new"], "estimate": estimate(hist, r), "recent": plain(recent),
            "this_month": plain(cur) if cur else None, "cycle": cyc["status"] if cyc else None, "warnings": warn}


def preview(body: dict):
    """What would happen with this reading, without saving it (live check on the manual-reading form)."""
    period = date.fromisoformat(str(body["period"])[:10]).replace(day=1)
    acc = _account(str(body["acc_no"]).strip())
    code, cur, method, bill_type = _inputs(body)
    r = rules()
    hist = _history([acc["acc_no"]], period).get(acc["acc_no"], [])
    prev = _prev_reading(acc, period, hist)
    ev = evaluate(acc, hist, cur, prev, code, r, _category_medians(period).get(acc["category"]),
                  exception_history([acc["acc_no"]], period).get(acc["acc_no"], {}), period)
    if method == "AVERAGE":
        ev = {**ev, "status": "ESTIMATE"}
    return {"prev_rdg": prev, "consumption": ev["consumption"], "expected": ev["expected"], "low": ev["low"], "high": ev["high"],
            "flags": [{"code": f, "text": FLAG_TEXT.get(f, f), "severity": SEVERITY.get(f)} for f in ev["flags"]],
            "status": ev["status"], "group": STATUS_GROUP.get(ev["status"]), "billed_m3": _billed(ev), "estimate": ev["estimate"],
            "method": method, "bill_type": bill_type}


def cancel(reading_id: int, reason: str, by: str | None):
    """Cancel a reading entered in error. The account then has no reading this month (billed on average at billing
    if nothing else is captured); the cancelled reading stays visible with who cancelled it and why."""
    by = need_user(by)
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for cancelling the reading")
    x = db.fetch_one("SELECT * FROM cis_readings WHERE id=%s", (reading_id,))
    if not x or x["status"] in ("SUPERSEDED", "CANCELLED"):
        raise HTTPException(400, "This reading is already cancelled or replaced")
    cyc = db.fetch_one("SELECT status FROM cis_cycles WHERE period=%s", (x["period"],))
    if cyc and cyc["status"] == "BILLED":
        raise HTTPException(400, "This month is billed: cancel the invoice instead (Billing → Invoices)")
    db.execute("UPDATE cis_readings SET status='CANCELLED', cancelled_by=%s, cancelled_at=now(), cancel_reason=%s WHERE id=%s",
               (by, reason, reading_id))
    audit("reading", reading_id, "CANCEL", {"reason": reason, "acc_no": x["acc_no"], "was": x["status"]}, by)
    return {"ok": True}


def _queue_service(conn, acc, reason, reading_id, by, source):
    if conn.execute("SELECT 1 FROM cis_service_requests WHERE acc_no=%s AND status IN ('QUEUED','ASSIGNED')",
                    (acc["acc_no"],)).fetchone():
        return
    conn.execute("""INSERT INTO cis_service_requests (acc_no, meter_no, reason, source, reading_id, created_by)
                    VALUES (%s,%s,%s,%s,%s,%s)""", (acc["acc_no"], acc["meter_no"], reason, source, reading_id, by))


# ------------------------------------------------------------------ cycle and bulk validation
def open_cycle(period: date, by: str | None):
    by = need_user(by)
    period = period.replace(day=1)
    if db.fetch_one("SELECT 1 FROM cis_cycles WHERE period=%s", (period,)):
        raise HTTPException(400, f"{period:%B %Y} is already open")
    last = db.fetch_one("SELECT period, status FROM cis_cycles ORDER BY period DESC LIMIT 1")
    if last and last["status"] != "BILLED":
        raise HTTPException(400, f"Finish {last['period']:%B %Y} first (it is not billed yet)")
    db.execute("INSERT INTO cis_cycles (period, opened_by) VALUES (%s,%s)", (period, by))
    audit("cycle", period.isoformat(), "OPEN", None, by)
    return {"period": period.isoformat()}


def cycles():
    return plain(db.fetch_all("""SELECT c.*, (SELECT count(*) FROM cis_readings r WHERE r.period=c.period AND r.status NOT IN ('SUPERSEDED','CANCELLED')) readings,
                                        (SELECT count(*) FROM cis_readings r WHERE r.period=c.period AND r.status='FLAGGED') flagged,
                                        (SELECT count(*) FROM cis_invoices i WHERE i.period=c.period AND i.kind='PERIODIC') invoices
                                 FROM cis_cycles c ORDER BY period DESC"""))


def _rescreen_fields(a, x, hist, period, r, s, med, prior=None):
    from . import screening as SC
    ev = evaluate(a, hist, x["cur_rdg"], x["prev_rdg"], x["exception_code"], r, med, prior, period)
    body = {"cur_rdg": x["cur_rdg"], "exception_code": x["exception_code"], "scanned_serial": x.get("scanned_serial"),
            "ocr_value": x.get("ocr_value"), "_has_photo": bool(x.get("photo")), "latitude": x.get("latitude"), "longitude": x.get("longitude"),
            "gps_reason": x.get("gps_reason")}
    sc = SC.screen(a, ev, hist, period, body, "OFFICE", r, s)      # field-only evidence rules are not re-run
    if x["exception_code"] or x["cur_rdg"] is None:
        status, sc["level"] = _no_read_status(ev, sc)
    else:
        status = "FLAGGED" if sc["level"] > 0 else "OK"
    # evidence hits recorded at capture (photo, GPS, clock, OCR, reader pattern) stay part of the score
    kept = [h for h in (x.get("rule_hits") or []) if h["rule"] in ("NO_PHOTO", "GEOFENCE", "CLOCK", "OUT_OF_WINDOW", "READER_PATTERN", "OCR_MISMATCH")
            and h["rule"] not in {k["rule"] for k in sc["hits"]}]
    if kept and status != "ESTIMATE":
        sc["hits"] += kept
        sc["score"] = 100 if sc.get("blocked") else min(99, sum(h["points"] for h in sc["hits"]))
        bands = s.get("bands") or [20, 50, 80, 100]
        lv = 3 if sc["score"] >= bands[2] else 2 if sc["score"] >= bands[1] else 1 if sc["score"] >= bands[0] else 0
        sc["level"] = max(sc["level"], lv)
        status = "FLAGGED" if sc["level"] else status
    return {**ev, "status": status}, sc


def _write_screen(conn, rid, ev, sc, s):
    from . import screening as SC
    conn.execute("""UPDATE cis_readings SET consumption=%s, expected=%s, low_limit=%s, high_limit=%s, basis_n=%s, flags=%s,
                    severity=%s, status=%s, billed_m3=%s, risk_score=%s, level=%s, impact_kes=%s, rule_hits=%s, months_spanned=%s,
                    sla_due = CASE WHEN %s='FLAGGED' THEN coalesce(sla_due, %s) END WHERE id=%s""",
                 (ev["consumption"], ev["expected"], ev["low"], ev["high"], ev["basis_n"], ev["flags"], ev["severity"],
                  ev["status"], _billed(ev), sc["score"], sc["level"], sc["impact"], json.dumps(sc["hits"]), ev["months_spanned"],
                  ev["status"], SC.sla_due(sc["level"], s), rid))


def set_previous(reading_id: int, prev, reason: str, by: str | None) -> dict:
    """v4.12: correct the PREVIOUS reading of one month's reading (e.g. blocked as negative because the previous on record is
    wrong) and screen it again. Only this reading changes: history, earlier months and the account's last reading stay as
    they are. The change is audited with the old and new value."""
    from . import screening as SC
    by = need_user(by)
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for changing the previous reading")
    try:
        prev = float(prev)
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter the previous reading as a number") from None
    if prev < 0:
        raise HTTPException(400, "A meter reading cannot be negative")
    x = db.fetch_one("SELECT * FROM cis_readings WHERE id=%s", (reading_id,))
    if not x or x["status"] in ("SUPERSEDED", "CANCELLED"):
        raise HTTPException(404, "Reading not found or replaced by a later one")
    if x["status"] not in ("FLAGGED", "OK", "HELD", "REREAD"):
        raise HTTPException(400, "This reading is already decided: only a reading waiting for a decision (or auto-passed) can have its previous changed")
    if x["cur_rdg"] is None:
        raise HTTPException(400, "The meter was not read this month: there is no consumption to correct")
    cyc = db.fetch_one("SELECT status FROM cis_cycles WHERE period=%s", (x["period"],))
    if cyc and cyc["status"] == "BILLED":
        raise HTTPException(400, "This month is billed")
    s = SC.settings()
    if SC.user_level(by, s) == 0 and not SC._has(by, "cis_readings", "add"):
        raise HTTPException(403, "Your profile cannot change readings")
    if (x.get("reader") or "").lower() == by.lower() and x["source"] in ("FIELD", "REREAD", "SELF"):
        raise HTTPException(403, "You took this reading: another person must correct it")
    a = _account(x["acc_no"])
    period = x["period"]
    hist = _history([a["acc_no"]], period).get(a["acc_no"], [])
    old = x["prev_rdg"]
    x2 = {**x, "prev_rdg": prev}
    ev, sc = _rescreen_fields(a, x2, hist, period, SC.rules_for(a, rules(), s), s, _category_medians(period).get(a["category"]),
                              exception_history([a["acc_no"]], period).get(a["acc_no"], {}))
    with db.connect() as conn:
        conn.execute("UPDATE cis_readings SET prev_rdg=%s, decision_note=%s WHERE id=%s",
                     (prev, f"previous corrected from {old} to {prev}: {reason.strip()}", reading_id))
        _write_screen(conn, reading_id, ev, sc, s)
        audit("reading", reading_id, "PREVIOUS_CORRECTED", {"acc_no": a["acc_no"], "period": period.isoformat(), "old_prev": old,
                                                            "new_prev": prev, "reason": reason.strip(), "status": ev["status"],
                                                            "consumption": ev["consumption"]}, by, conn)
    return {"ok": True, "status": ev["status"], "consumption": ev["consumption"], "flags": ev["flags"], "level": sc["level"]}


def estimate_all(body: dict, by: str | None) -> dict:
    """v4.12: bill everything in the current view on the account's average.
    Reading tabs: readings waiting for a decision (flagged / held / re-read) are billed on estimate under the approval matrix
    (each is still checked against the decider's level; readings that passed stay as read).
    Not read tab: an AVERAGE reading is recorded for every meter with no reading yet."""
    by = need_user(by)
    period = date.fromisoformat(str(body["period"])[:10]).replace(day=1)
    note = (body.get("note") or "").strip() or "billed on average (bulk)"
    f = {k: (body.get(k) or "") for k in ("tab", "flag", "q", "scheme", "zone", "route", "exemption")}
    if f["tab"] == "notread":
        rows = not_read(period, f["zone"], f["route"], f["q"], 50000, f["scheme"])
        n, skipped = 0, []
        for a in rows:
            try:
                capture({"period": period.isoformat(), "acc_no": a["acc_no"], "method": "AVERAGE", "note": note}, by, source="OFFICE")
                n += 1
            except HTTPException as e:
                skipped.append({"acc_no": a["acc_no"], "reason": e.detail})
        audit("cycle", period.isoformat(), "ESTIMATE_ALL_UNREAD", {"filters": f, "billed": n, "skipped": len(skipped)}, by)
        return {"decided": n, "skipped": skipped[:200], "skipped_count": len(skipped), "kind": "not read"}
    rows = readings(period, "", f["flag"], f["zone"], f["route"], f["q"], 50000, f["tab"], "", "", None, f["scheme"], f["exemption"])
    ids = [r["id"] for r in rows if r["status"] in ("FLAGGED", "HELD", "REREAD")]
    out = decide_many(ids, "ESTIMATE", by, note)
    return {**out, "skipped": out["skipped"][:200], "skipped_count": len(out["skipped"]), "kind": "waiting for a decision",
            "left_as_read": len(rows) - len(ids)}


def revalidate(period: date, by: str | None):
    """Screen again every reading of the month that is not decided yet (after the rules or thresholds changed)."""
    from . import screening as SC
    s = SC.settings()
    base = rules()
    rows = db.fetch_all("SELECT * FROM cis_readings WHERE period=%s AND status IN ('OK','FLAGGED') "
                        "OR (period=%s AND status='ESTIMATE' AND decided_by IS NULL)", (period, period))
    accs = {a["acc_no"]: a for a in db.fetch_all("SELECT * FROM cis_accounts WHERE acc_no = ANY(%s)", ([x["acc_no"] for x in rows],))}
    hist = _history(list(accs), period)
    meds = _category_medians(period)
    prior = exception_history(list(accs), period)
    n = 0
    with db.connect() as conn:
        for x in rows:
            a = accs.get(x["acc_no"])
            if not a:
                continue
            ev, sc = _rescreen_fields(a, x, hist.get(x["acc_no"], []), period, SC.rules_for(a, base, s), s, meds.get(a["category"]),
                                      prior.get(x["acc_no"], {}))
            _write_screen(conn, x["id"], ev, sc, s)
            n += 1
    audit("cycle", period.isoformat(), "REVALIDATE", {"readings": n}, by)
    return {"readings": n}


# ------------------------------------------------------------------ review
def summary(period: date):
    by_status = db.fetch_all("SELECT status, count(*) n FROM cis_readings WHERE period=%s AND status NOT IN ('SUPERSEDED','CANCELLED') GROUP BY 1", (period,))
    by_flag = db.fetch_all("""SELECT f flag, count(*) n FROM cis_readings, unnest(flags) f WHERE period=%s AND status NOT IN ('SUPERSEDED','CANCELLED')
                              GROUP BY 1 ORDER BY 2 DESC""", (period,))
    # meters to read: statuses billed (Settings) on metered service types
    bst, msv = refdata.status_codes("billed"), refdata.service_codes("metered")
    billable = db.fetch_one("SELECT count(*) n FROM cis_accounts WHERE status = ANY(%s) AND service = ANY(%s) AND meter_role='NORMAL'", (bst, msv))["n"]
    read = db.fetch_one("""SELECT count(DISTINCT r.acc_no) n FROM cis_readings r JOIN cis_accounts a USING (acc_no)
                           WHERE r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED') AND a.status = ANY(%s) AND a.service = ANY(%s)""", (period, bst, msv))["n"]
    routes = db.fetch_all("""SELECT a.zone, a.route, min(a.scheme) scheme, count(*) accounts,
                                    count(r.id) read, count(r.id) FILTER (WHERE r.status='FLAGGED') flagged,
                                    count(r.id) FILTER (WHERE r.status IN ('ESTIMATE','SERVICE')) estimated,
                                    count(r.id) FILTER (WHERE r.status IN ('REREAD','HELD')) field_check
                             FROM cis_accounts a LEFT JOIN cis_readings r ON r.acc_no=a.acc_no AND r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED')
                             WHERE a.status = ANY(%s) AND a.service = ANY(%s) AND a.meter_role='NORMAL'
                             GROUP BY 1, 2 ORDER BY 1, 2""", (period, bst, msv))
    return {"period": period.isoformat(), "by_status": plain(by_status),
            "by_flag": [{**plain(f), "text": FLAG_TEXT.get(f["flag"], f["flag"])} for f in by_flag],
            "billable": billable, "read": read, "routes": plain(routes), "flag_text": FLAG_TEXT,
            "exceptions": READER_EXCEPTIONS, "methods": METHODS, "bill_types": BILL_TYPES, "status_group": STATUS_GROUP,
            "status_help": STATUS_HELP, "tabs": tab_counts(period), "actions": ACTIONS,
            "failure_codes": {k: v[0] for k, v in __import__("app.cis.screening", fromlist=["x"]).FAILURE_CODES.items()},
            "observations": __import__("app.cis.screening", fromlist=["x"]).OBSERVATIONS,
            "levels": db.fetch_all("""SELECT coalesce(level,0) level, count(*) n FROM cis_readings WHERE period=%s AND status='FLAGGED' GROUP BY 1 ORDER BY 1""", (period,)),
            "cancelled": db.fetch_one("SELECT count(*) n FROM cis_readings WHERE period=%s AND status='CANCELLED'", (period,))["n"]}


TABS = {
    "all": "r.status NOT IN ('SUPERSEDED','CANCELLED')",
    "synced": "r.status='OK'",
    "flagged": "r.status='FLAGGED' AND coalesce(r.level,1) < 4",
    "blocked": "r.status='FLAGGED' AND r.level >= 4",
    "approved": "r.status IN ('ACCEPTED','CORRECTED')",
    "reread": "r.status='REREAD' AND EXISTS (SELECT 1 FROM cis_field_jobs j WHERE j.reading_id=r.id AND j.kind='REREAD' AND j.status='OPEN')",
    "verify": "EXISTS (SELECT 1 FROM cis_field_jobs j WHERE j.reading_id=r.id AND j.kind='VERIFY' AND j.status='OPEN')",
    "estimated": "r.status IN ('ESTIMATE','SERVICE')",
    "held": "r.status='HELD'",
    "billed": "r.status NOT IN ('SUPERSEDED','CANCELLED') AND EXISTS (SELECT 1 FROM cis_invoices i WHERE i.reading_id=r.id AND i.status <> 'CANCELLED')",
    "cancelled": "r.status='CANCELLED'",
}


def _exemption_where(exemption: str, w: list, a: list):
    """exemption: a reader reason code (GATE_LOCKED ...), EXT:<old system's outcome> (UNDER-CONSUMPTION ...), or NONE (read, nothing noted)."""
    if not exemption:
        return
    if exemption == "NONE":
        w.append("r.exception_code IS NULL AND r.ext_flag IS NULL")
    elif exemption.startswith("EXT:"):
        w.append("r.ext_flag=%s"); a.append(exemption[4:])
    else:
        w.append("r.exception_code=%s"); a.append(exemption)


def _place_where(scheme: str, zone: str, route: str, w: list, a: list, alias: str = "c"):
    for col, v in (("scheme", scheme), ("zone", zone), ("route", route)):
        if v:
            w.append(f"{alias}.{col}=%s"); a.append(v)


def facets(period: date, scheme: str = "", zone: str = "", route: str = "", exemption: str = "") -> dict:
    """Filter options with counts from this month's readings; each list is narrowed by the other choices (scheme -> zone -> route)."""
    def count(col, use_scheme=True, use_zone=True, use_route=True, use_exemption=True):
        w, a = ["r.period=%s", "r.status NOT IN ('SUPERSEDED','CANCELLED')"], [period]
        _place_where(scheme if use_scheme else "", zone if use_zone else "", route if use_route else "", w, a)
        if use_exemption:
            _exemption_where(exemption, w, a)
        return db.fetch_all(f"""SELECT {col} v, min(c.zone) zone, count(*) n FROM cis_readings r JOIN cis_accounts c USING (acc_no)
                                WHERE {' AND '.join(w)} GROUP BY 1 ORDER BY 1 NULLS LAST""", a)
    ex = count("""CASE WHEN r.exception_code IS NOT NULL THEN r.exception_code WHEN r.ext_flag IS NOT NULL THEN 'EXT:' || r.ext_flag
                       ELSE 'NONE' END""", use_exemption=False)
    exemptions = []
    for x in ex:
        v = x["v"]
        if v == "NONE":
            label, grp = "Read, nothing noted", "Read"
        elif v.startswith("EXT:"):
            label, grp = v[4:].replace("_", " ").title(), "Read: old system's flag"
        else:
            label, grp = READER_EXCEPTIONS.get(v, v.replace("_", " ").title()), "Not read"
        exemptions.append({"value": v, "label": label, "group": grp, "n": x["n"]})
    exemptions.sort(key=lambda e: (["Not read", "Read: old system's flag", "Read"].index(e["group"]), -e["n"]))
    return {"schemes": [{"value": x["v"], "n": x["n"]} for x in count("c.scheme", use_scheme=False, use_zone=False, use_route=False) if x["v"]],
            "zones": [{"value": x["v"], "n": x["n"]} for x in count("c.zone", use_zone=False, use_route=False) if x["v"]],
            "routes": [{"value": x["v"], "zone": x["zone"], "n": x["n"]} for x in count("c.route", use_route=False) if x["v"]],
            "exemptions": exemptions}


def readings(period: date, status: str = "", flag: str = "", zone: str = "", route: str = "", q: str = "", limit: int = 500,
             tab: str = "", source: str = "", reader: str = "", min_score: int | None = None, scheme: str = "", exemption: str = ""):
    w, a = ["r.period=%s"], [period]
    if tab == "notread":
        return not_read(period, zone, route, q, limit, scheme)
    if tab in TABS:
        w.append(TABS[tab])
    else:
        w.append("r.status NOT IN ('SUPERSEDED','CANCELLED')" if status != "CANCELLED" else "TRUE")
    if status:
        w.append("r.status=%s"); a.append(status)
    if flag:
        w.append("(%s = ANY(r.flags) OR r.rule_hits @> %s::jsonb)"); a += [flag, json.dumps([{"rule": flag}])]
    _place_where(scheme, zone, route, w, a)
    _exemption_where(exemption, w, a)
    if source:
        w.append("r.source=%s"); a.append(source)
    if reader:
        w.append("lower(r.reader)=lower(%s)"); a.append(reader)
    if min_score is not None:
        w.append("coalesce(r.risk_score,0) >= %s"); a.append(min_score)
    if q:
        w.append("(r.acc_no ILIKE %s OR c.name ILIKE %s OR r.meter_no ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"""SELECT r.*, c.name, c.zone, c.route, c.category, c.service, c.status acc_status, c.legacy_acc,
                                   (SELECT j.kind || ':' || j.status FROM cis_field_jobs j WHERE j.reading_id=r.id ORDER BY j.id DESC LIMIT 1) job
                            FROM cis_readings r JOIN cis_accounts c USING (acc_no) WHERE {' AND '.join(w)}
                            ORDER BY coalesce(r.level,0) DESC, coalesce(r.risk_score,0) DESC, r.expected DESC NULLS LAST
                            LIMIT %s""", (*a, limit))
    return plain(rows)


def not_read(period: date, zone: str = "", route: str = "", q: str = "", limit: int = 500, scheme: str = ""):
    """Accounts due for reading this cycle with no reading yet."""
    w, a = ["a.status = ANY(%s)", "a.service = ANY(%s)", "a.meter_role='NORMAL'"], [refdata.status_codes("read_meter"), refdata.service_codes("metered")]
    _place_where(scheme, zone, route, w, a, "a")
    if q:
        w.append("(a.acc_no ILIKE %s OR a.name ILIKE %s OR a.meter_no ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"""SELECT a.acc_no, a.name, a.zone, a.route, a.category, a.service, a.meter_no, a.status acc_status, a.read_source,
                                   a.last_reading, a.last_reading_date, 'NOT_READ' status
                            FROM cis_accounts a WHERE {' AND '.join(w)} AND NOT EXISTS (SELECT 1 FROM cis_readings r WHERE r.acc_no=a.acc_no
                              AND r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED'))
                            ORDER BY a.zone, a.route, a.acc_no LIMIT %s""", (*a, period, limit))
    return plain(rows)


def tab_counts(period: date) -> dict:
    out = {k: db.fetch_one(f"SELECT count(*) n FROM cis_readings r WHERE r.period=%s AND {v}", (period,))["n"] for k, v in TABS.items()}
    out["notread"] = db.fetch_one("""SELECT count(*) n FROM cis_accounts a WHERE a.status = ANY(%s) AND a.service = ANY(%s) AND a.meter_role='NORMAL'
                                     AND NOT EXISTS (SELECT 1 FROM cis_readings r WHERE r.acc_no=a.acc_no AND r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED'))""",
                                  (refdata.status_codes("read_meter"), refdata.service_codes("metered"), period))["n"]
    return out


def detail(reading_id: int):
    from . import screening as SC
    x = db.fetch_one("SELECT r.*, c.name, c.zone, c.route, c.category, c.service, c.status acc_status, c.latitude acc_lat, "
                     "c.longitude acc_lon, c.meter_size, c.legacy_acc FROM cis_readings r JOIN cis_accounts c USING (acc_no) WHERE r.id=%s", (reading_id,))
    if not x:
        raise HTTPException(404, "Reading not found")
    hist = db.fetch_all("""SELECT * FROM (SELECT period, consumption, kind, prev_rdg, cur_rdg FROM cis_history WHERE acc_no=%s
                           AND period < %s ORDER BY period DESC LIMIT 24) h ORDER BY period""", (x["acc_no"], x["period"]))
    r = rules()
    full = _history([x["acc_no"]], x["period"]).get(x["acc_no"], [])
    est = estimate(full, r)
    others = db.fetch_all("SELECT id, cur_rdg, status, reader, received_at, exception_code, source, photo, risk_score FROM cis_readings WHERE period=%s "
                          "AND acc_no=%s ORDER BY id DESC", (x["period"], x["acc_no"]))
    photos = db.fetch_all("""SELECT period, cur_rdg, photo, reader, rdg_date, source FROM cis_readings WHERE acc_no=%s AND photo IS NOT NULL
                             AND status NOT IN ('SUPERSEDED') ORDER BY period DESC, id DESC LIMIT 12""", (x["acc_no"],))
    return {"reading": plain(x), "history": plain(hist), "estimate": est,
            "flags": [{"code": f, "text": FLAG_TEXT.get(f, f), "severity": SEVERITY.get(f)} for f in x["flags"]],
            "rule_hits": x.get("rule_hits") or [], "effective_level": SC.effective_level(x),
            "corrections": plain(db.fetch_all("SELECT * FROM cis_reading_versions WHERE reading_id=%s ORDER BY id", (reading_id,))),
            "jobs": plain(db.fetch_all("SELECT * FROM cis_field_jobs WHERE reading_id=%s OR (acc_no=%s AND period=%s) ORDER BY id DESC",
                                       (reading_id, x["acc_no"], x["period"]))),
            "photos": plain(photos),
            "failure_codes": {k: v[0] for k, v in SC.FAILURE_CODES.items()},
            "versions": plain(others), "trail": plain(db.fetch_all("SELECT * FROM cis_audit WHERE entity='reading' AND ref=%s "
                                                                    "ORDER BY at DESC", (str(reading_id),)))}


ACTIONS = {"ACCEPT": "Approve as read", "CORRECT": "Approve with correction", "REREAD": "Send for re-read", "VERIFY": "Send for ground verification",
           "ESTIMATE": "Bill on estimate", "SERVICE": "Bill on estimate and service the meter", "HOLD": "Hold (not billed this run)",
           "REJECT": "Reject (reading void, reader told)"}


def decide(reading_id: int, action: str, by: str | None, note: str | None = None, corrected: float | None = None,
           hold_until: str | None = None, bulk: bool = False):
    """Decisions on a flagged reading, under the approval matrix (level by risk score, KES impact, customer) and segregation
    of duties. A correction never overwrites: the original is kept as a version with the reason."""
    from . import screening as SC
    by = need_user(by)
    action = (action or "").upper()
    if action not in ACTIONS:
        raise HTTPException(400, "Unknown action")
    x = db.fetch_one("SELECT * FROM cis_readings WHERE id=%s", (reading_id,))
    if not x or x["status"] in ("SUPERSEDED", "CANCELLED"):
        raise HTTPException(404, "Reading not found or replaced by a later one")
    cyc = db.fetch_one("SELECT status FROM cis_cycles WHERE period=%s", (x["period"],))
    if cyc and cyc["status"] == "BILLED":
        raise HTTPException(400, "This month is billed")
    s = SC.settings()
    SC.check_decider(x, by, action, s)
    if bulk and action not in ("REREAD", "ESTIMATE") and int(x.get("risk_score") or 0) > int(s.get("bulk_ceiling", 35)):
        raise HTTPException(400, f"Risk score {x['risk_score']} is above the bulk-approval ceiling ({s.get('bulk_ceiling', 35)}): decide it on its own")
    if action in ("CORRECT", "HOLD", "REJECT") and not (note or "").strip():
        raise HTTPException(400, "Give the reason")
    acc = _account(x["acc_no"])
    hist = _history([x["acc_no"]], x["period"]).get(x["acc_no"], [])
    est = estimate(hist, rules())
    with db.connect() as conn:
        if action == "ACCEPT":
            if x["consumption"] is None or float(x["consumption"]) < 0:
                raise HTTPException(400, "A negative or missing consumption cannot be billed as read: estimate or correct it")
            conn.execute("UPDATE cis_readings SET status='ACCEPTED', billed_m3=consumption, decided_by=%s, decided_at=now(), "
                         "decision_note=%s WHERE id=%s", (by, note, reading_id))
        elif action in ("ESTIMATE", "SERVICE"):
            if int(x.get("level") or 0) >= 2 and SC.user_level(by, s) < 2 and any(h["rule"] == "ESTIMATE_STREAK" for h in (x.get("rule_hits") or [])):
                raise HTTPException(403, "Another estimate after the cap needs a level 2 approver")
            conn.execute("UPDATE cis_readings SET status=%s, billed_m3=%s, decided_by=%s, decided_at=now(), decision_note=%s "
                         "WHERE id=%s", (action, est, by, note, reading_id))
            if action == "SERVICE":
                _queue_service(conn, acc, (x["exception_code"] or (x["flags"] or ["OTHER"])[0]), reading_id, by, "REVIEW")
        elif action in ("REREAD", "VERIFY"):
            conn.execute("UPDATE cis_readings SET status='REREAD', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s",
                         (by, note or ACTIONS[action].lower(), reading_id))
            SC.create_job(conn, action, x["acc_no"], x["period"], reading_id, note or ", ".join(h["rule"].lower() for h in (x.get("rule_hits") or [])[:3]),
                          "APPROVER", by, x["reader"])
        elif action == "CORRECT":
            if corrected is None:
                raise HTTPException(400, "Enter the corrected reading")
            cons = float(corrected) - float(x["prev_rdg"] or 0)
            if cons < 0:
                raise HTTPException(400, "The corrected reading is still below the previous reading")
            conn.execute("""INSERT INTO cis_reading_versions (reading_id, old_rdg, new_rdg, old_m3, new_m3, reason, by_user)
                            VALUES (%s,%s,%s,%s,%s,%s,%s)""", (reading_id, x["cur_rdg"], corrected, x["consumption"], cons, note, by))
            conn.execute("UPDATE cis_readings SET status='CORRECTED', cur_rdg=%s, consumption=%s, billed_m3=%s, decided_by=%s, "
                         "decided_at=now(), decision_note=%s WHERE id=%s", (corrected, cons, cons, by,
                                                                            f"corrected from {x['cur_rdg']}: {note or ''}", reading_id))
        elif action == "HOLD":
            conn.execute("UPDATE cis_readings SET status='HELD', hold_until=%s, decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s",
                         (hold_until or None, by, note, reading_id))
        elif action == "REJECT":
            conn.execute("UPDATE cis_readings SET status='CANCELLED', cancelled_by=%s, cancelled_at=now(), cancel_reason=%s WHERE id=%s",
                         (by, f"rejected: {note}", reading_id))
            if x["source"] in ("FIELD", "REREAD"):
                SC.create_job(conn, "REREAD", x["acc_no"], x["period"], None, f"reading {x['cur_rdg']} rejected: {note}", "APPROVER", by, x["reader"])
        audit("reading", reading_id, action, {"note": note, "corrected": corrected, "estimate": est, "level": x.get("level"),
                                              "score": x.get("risk_score"), "bulk": bulk or None}, by, conn)
    return {"ok": True}


def decide_many(ids: list[int], action: str, by: str | None, note: str | None = None):
    """Bulk decisions: only below the bulk ceiling (risk score), logged as one batch."""
    n, skipped = 0, []
    batch = f"batch-{datetime.now():%Y%m%d%H%M%S}"
    for i in ids:
        try:
            decide(int(i), action, by, f"{note or ''} [{batch}]".strip(), bulk=True)
            n += 1
        except HTTPException as e:
            skipped.append({"id": int(i), "reason": e.detail})
    audit("reading_batch", batch, (action or "").upper(), {"ids": ids, "decided": n, "skipped": len(skipped)}, by)
    return {"decided": n, "skipped": skipped, "batch": batch}


# ------------------------------------------------------------------ field app
def route_meters(period: date, route: str, zone: str = "") -> dict:
    """v4.12 (office): every billable meter on a route with this month's reading, as counted on the Reading tasks screen."""
    w, a = ["a.route=%s", "a.status = ANY(%s)", "a.service = ANY(%s)", "a.meter_role='NORMAL'"],         [route, refdata.status_codes("billed"), refdata.service_codes("metered")]
    if zone:
        w.append("a.zone=%s"); a.append(zone)
    rows = db.fetch_all(f"""SELECT a.acc_no, a.name, a.meter_no, a.zone, a.status acc_status, a.plot_no, a.landmark,
                                   r.id, r.status, r.prev_rdg, r.cur_rdg, r.consumption, r.billed_m3, r.expected, r.exception_code, r.flags,
                                   r.level, r.risk_score, r.reader, r.rdg_date, r.source, r.ticket_ref, r.ext_flag
                            FROM cis_accounts a
                            LEFT JOIN LATERAL (SELECT * FROM cis_readings x WHERE x.acc_no=a.acc_no AND x.period=%s
                                               AND x.status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY x.id DESC LIMIT 1) r ON TRUE
                            WHERE {' AND '.join(w)} ORDER BY a.acc_no""", [period, *a])
    for r in rows:
        r["state"] = "UNREAD" if r["id"] is None else ("WAITING" if r["status"] == "FLAGGED" else
                                                         "FIELD" if r["status"] in ("REREAD", "HELD") else "READ")
    return {"route": route, "zone": zone, "rows": plain(rows)}


def route_list(period: date, route: str):
    """Accounts on a route for the reader: no consumption history (readers should not see past usage)."""
    rows = db.fetch_all("""SELECT a.acc_no, a.name, a.meter_no, a.plot_no, a.landmark, a.latitude, a.longitude, a.category,
                                  a.status, a.meter_role,
                                  (SELECT r.status FROM cis_readings r WHERE r.acc_no=a.acc_no AND r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED')
                                   ORDER BY r.id DESC LIMIT 1) reading_status,
                                  EXISTS (SELECT 1 FROM cis_collection_cases k WHERE k.acc_no=a.acc_no AND k.status='OPEN'
                                          AND k.next_action='COLLECT_CONTACT') collect_contact      -- v4.2: ask for a mobile number
                           FROM cis_accounts a WHERE a.route=%s AND a.status = ANY(%s) AND a.service = ANY(%s)
                             AND (a.read_source = 'MANUAL' OR NOT EXISTS (SELECT 1 FROM cis_meter_reads m WHERE m.acc_no=a.acc_no
                                  AND m.read_at > now() - make_interval(days => %s)))     -- hybrid routes: silent smart meters come back
                           ORDER BY a.acc_no""", (period, route, refdata.status_codes("read_meter"), refdata.service_codes("metered"),
                                                  int(__import__("app.cis.screening", fromlist=["x"]).settings().get("ami_silent_days", 3))))
    return plain(rows)


def photo_path(rel: str):
    p = (PHOTO_DIR / rel).resolve()
    if not str(p).startswith(str(PHOTO_DIR.resolve())) or not p.exists():
        raise HTTPException(404, "Photo not found")
    return p


# ------------------------------------------------------------------ upload (transition from the existing reading app)
# ------------------------------------------------------------------ v4.12 template, import (readings report + coordinates report), map
TEMPLATE_COLS = ["Account No", "Name", "Meter No", "Zone", "Route", "Acc Status", "Previous reading", "Current reading", "Reading date",
                 "Reading type", "Reason not read", "Reader", "Note", "Latitude", "Longitude"]


def template_xlsx(period: date, route: str | None = None) -> bytes:
    """One sheet for the field and for the old system's exports: the app's columns, the ALL METER READINGS columns
    (Current, Reading Type, Exception Type, Acc Status, Zone, Route) and the METER READING COORDINATES columns
    (latitude, longitude). Either report can also be uploaded as it comes out of the old system."""
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet("Readings")
    hd = wb.add_format({"bold": True, "bg_color": "#17375E", "font_color": "white", "text_wrap": True, "valign": "top"})
    ro = wb.add_format({"bg_color": "#F2F2F2"})
    ws.write_row(0, 0, TEMPLATE_COLS, hd)
    rows = db.fetch_all("""SELECT acc_no, name, meter_no, zone, route, status, last_reading, latitude, longitude FROM cis_accounts
                           WHERE status = ANY(%s) AND service = ANY(%s)""" + (" AND route=%s" if route else "") + " ORDER BY zone, route, acc_no",
                        (refdata.status_codes("read_meter"), refdata.service_codes("metered"), *([route] if route else [])))
    hist = _history([r["acc_no"] for r in rows], period) if rows else {}
    for i, r in enumerate(rows, 1):
        h = hist.get(r["acc_no"], [])
        prev = _prev_reading(r, period, h) if h else (float(r["last_reading"]) if r["last_reading"] is not None else None)
        ws.write_string(i, 0, r["acc_no"], ro); ws.write(i, 1, r["name"], ro); ws.write_string(i, 2, r["meter_no"] or "", ro)
        ws.write(i, 3, r["zone"], ro); ws.write(i, 4, r["route"], ro); ws.write(i, 5, r["status"], ro)
        if prev is not None:
            ws.write_number(i, 6, prev, ro)
        if r["latitude"] is not None and r["longitude"] is not None:
            ws.write_number(i, 13, float(r["latitude"])); ws.write_number(i, 14, float(r["longitude"]))
    n = max(len(rows), 1)
    ws.data_validation(1, 9, n, 9, {"validate": "list", "source": list(METHODS)})
    ws.data_validation(1, 10, n, 10, {"validate": "list", "source": list(READER_EXCEPTIONS)})
    ws.set_column(0, 0, 12); ws.set_column(1, 1, 30); ws.set_column(2, 14, 14)
    ws.freeze_panes(1, 2)
    help_ = wb.add_worksheet("How to fill")
    lines = [
        "Fill one row per meter. Grey columns come from the system; fill Current reading, or leave it empty and choose the Reason not read.",
        "Reading type: ACTUAL (read), ESTIMATE (not read: give the reason) or AVERAGE (office decision: give a note).",
        "Latitude / Longitude: where the meter is (decimal degrees, e.g. -0.71706 and 36.43106). Optional.",
        "Reading date: day/month/year or the old system's month/day/year: the date that falls in the reading month is used.",
        "",
        "You can also upload, unchanged, the old system's exports:",
        "  ALL METER READINGS (csv or xlsx): Acc No, Date, Current, Reading Type, Exception Type, Exception reason & M.reader, Acc Status ...",
        "  METER READING COORDINATES (csv or xlsx): ACC NUMBER, METER NO, MTR LATITUDE, MTR LONGITUDE, MTR DATE",
        "Their 'Exception Type' is read as the reason for ESTIMATE rows (Gate Locked, No Meter, Not Seen ...) and kept as the old",
        "system's flag for ACTUAL rows (OVER-CONSUMPTION, UNDER-CONSUMPTION, LAST-BILL-ESTIMATE ...).",
        "",
        "Reason codes:"] + [f"  {k} - {v}" for k, v in READER_EXCEPTIONS.items()]
    for i, t in enumerate(lines):
        help_.write(i, 0, t)
    help_.set_column(0, 0, 120)
    wb.close()
    return buf.getvalue()


def _norm(h) -> str:
    return " ".join(str(h or "").strip().lower().replace("\n", " ").split())


def _sheet_rows(content: bytes, filename: str | None) -> list[list]:
    """Rows of the first sheet (xlsx) or of a csv file, cells as found."""
    import csv
    name = (filename or "").lower()
    if content[:2] == b"PK" and not name.endswith(".csv"):
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb["Readings"] if "Readings" in wb.sheetnames else wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if content[:2] == b"\xd0\xcf":
        raise HTTPException(400, "Old .xls files cannot be read: save the file as .xlsx or .csv")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    return [r for r in csv.reader(io.StringIO(text))]


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace(",", "")
    if not t or t.lower() in ("null", "nan", "none", "-"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _date_in(v, period: date) -> date | None:
    """A reading date written either way round (25/03/2025 or 12/5/26 12:00 AM): the reading that falls between the
    start of the month and two months later wins; otherwise the first that parses."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    t = str(v).strip().split(" ")[0].split("T")[0]
    found = []
    for f in ("%d/%m/%Y", "%m/%d/%Y", "%d/%m/%y", "%m/%d/%y", "%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d-%b-%y", "%d.%m.%Y"):
        try:
            d = datetime.strptime(t, f).date()
        except ValueError:
            continue
        if d not in found:
            found.append(d)
    if not found:
        return None
    end = _add_months(period, 2)
    return next((d for d in found if period <= d < end), found[0])


def _latlon(lat, lon):
    y, x = _num(lat), _num(lon)
    if y is None or x is None or not (-5.5 <= y <= 5.5 and 33 <= x <= 42.5):     # Kenya
        return None, None
    return round(y, 8), round(x, 8)


def import_xlsx(content: bytes, period: date, by: str | None, filename: str | None = None):
    """Readings and/or meter coordinates from the merged template, the old system's ALL METER READINGS report, or its
    METER READING COORDINATES report (csv or xlsx). The title row above the header is skipped. Every row is screened
    like a reading from the field; rows that only carry coordinates update the map."""
    by = need_user(by)
    rows = _sheet_rows(content, filename)
    hi = next((i for i, r in enumerate(rows[:20]) if any(_norm(c) in ("account no", "acc no", "acc number", "account number", "account")
                                                          for c in r)), None)
    if hi is None:
        raise HTTPException(400, "No header row with the account number (Account No / Acc No / ACC NUMBER) in the first 20 rows")
    head = [_norm(c) for c in rows[hi]]

    def col(*names, contains=()):
        for n in names:
            if n in head:
                return head.index(n)
        return next((i for i, h in enumerate(head) if any(c in h for c in contains)), None)
    ca = col("account no", "acc no", "acc number", "account number", "account")
    cr = col("current reading", "current", "cur reading")
    cd = col("reading date", "date", "mtr date")
    ce = col("reason not read", "reason")
    cx = col("exception type")
    ct = col("exception reason & m.reader", "exception reason", "remark", "remarks")
    cty = col("reading type", "type")
    crd = col("reader", "meter reader")
    cn = col("note", "notes")
    cm = col("meter no", "meter number", "mtr no")
    cms = col("meter status")
    cinv = col("invoice", "invoice no", "bill no")
    clat, clon = col("latitude", "mtr latitude", "lat"), col("longitude", "mtr longitude", "lon", "long")
    if cr is None and (clat is None or clon is None):
        raise HTTPException(400, "The sheet needs a 'Current reading' column, or latitude and longitude columns (download the template)")

    def cell(r, i):
        return r[i] if i is not None and i < len(r) else None

    accs = {a["acc_no"]: a for a in db.fetch_all("SELECT acc_no, meter_no, latitude FROM cis_accounts")}
    ok = flagged = located = skipped = 0
    tickets, errors, geo = 0, [], []
    rows_of: dict[str, list] = {}
    for i, r in enumerate(rows[hi + 1:], hi + 2):
        acc = str(cell(r, ca) or "").strip()
        if acc.endswith(".0"):
            acc = acc[:-2]
        if not acc or ":" in acc or acc.lower().startswith("total") \
                or any(str(x or "").strip().lower().startswith("total accounts") for x in r[:3]):     # the report's footer line
            continue
        if acc not in accs:
            errors.append(f"row {i} ({acc}): no such account")
            continue
        rows_of.setdefault(acc, []).append((i, r))
    # One row per account. The old system lists an account more than once when a reading was redone: the row that
    # became the bill (ACTIVE with an invoice number) wins, then one still waiting for approval there (PENDING), then any
    # other live row; a CANCELLED row is never imported. Equal rows: the later one. Only a real conflict — two rows of the
    # same standing that carry different readings — is left for someone to look at.
    status_of = lambda r: str(cell(r, cms) or "").strip().upper()
    def rank(r):
        st = status_of(r)
        if st == "CANCELLED":
            return None
        if st == "ACTIVE" and str(cell(r, cinv) or "").strip():
            return 0
        return 1 if st == "PENDING" else 2
    why = {0: "active, invoiced", 1: "pending approval", 2: "no invoice", None: "cancelled"}
    sig = lambda r: (_num(cell(r, cr)), str(cell(r, cty) or "").strip().upper(), _latlon(cell(r, clat), cell(r, clon)))
    chosen, duplicates, resolved = [], 0, []
    for acc, lst in rows_of.items():
        live = [(rank(r), i, r) for i, r in lst if rank(r) is not None]
        if not live:                                   # only cancelled rows: nothing to import (coordinates still count)
            chosen.append((lst[-1][0], acc, lst[-1][1]))
            continue
        best = min(k for k, _, _ in live)
        top = [(i, r) for k, i, r in live if k == best]
        i, r = top[-1]
        chosen.append((i, acc, r))
        if len(lst) > 1:
            duplicates += len(lst) - 1
            others = [(j, x) for j, x in lst if j != i]
            if any(sig(x) != sig(r) for j, x in top[:-1]):
                errors.append(f"row {i} ({acc}): account repeated with a different reading (row(s) {', '.join(str(j) for j, _ in top[:-1])}), "
                              f"both {why[best]}; the later row is used")
            else:
                used = f"row {i} ({why[best]}{', ' + str(cell(r, cinv)).strip() if best == 0 else ''})"
                resolved.append(f"{acc}: {used} used; " + ", ".join(f"row {j} ({why[rank(x)]})" for j, x in others) + " left out")
    chosen.sort()
    for i, acc, r in chosen:
        lat, lon = _latlon(cell(r, clat), cell(r, clon))
        when = _date_in(cell(r, cd), period)
        meter = str(cell(r, cm) or "").strip()
        meter = "" if meter.lower() in ("null", "none") else meter
        if lat is not None:
            geo.append((period, acc, meter or None, lat, lon, when, by,
                        bool(meter and accs[acc]["meter_no"] and meter.replace(" ", "").upper() != str(accs[acc]["meter_no"]).replace(" ", "").upper())))
        if cr is None:
            continue                                   # a coordinates report: location only
        if status_of(r) == "CANCELLED":
            skipped += 1
            continue
        cur = _num(cell(r, cr))
        rtype = str(cell(r, cty) or "").strip().upper()
        rtype = rtype if rtype in METHODS else ""
        exc = str(cell(r, cx) or "").strip()
        remark = " ".join(str(cell(r, ct) or "").split())[:300] or None
        ext = exc.upper() if exc and any(exc.upper().startswith(o) for o in VENDOR_OUTCOMES) else None
        code = reason_code(cell(r, ce)) or (None if ext else reason_code(exc))
        if rtype in ("ESTIMATE", "AVERAGE") or (cur is None and code):
            code = code or reason_code(remark) or "OTHER"
            body = {"exception_code": code, "method": rtype or "ESTIMATE", "cur_rdg": None}
        elif cur is not None:
            body = {"cur_rdg": cur, "method": "ACTUAL"}
        else:
            if lat is None:
                skipped += 1
            continue
        note = " ".join(x for x in [str(cell(r, cn) or "").strip(), remark or ""] if x)[:500] or None
        if status_of(r) == "PENDING":
            note = ("waiting for approval in the old system" + (f"; {note}" if note else ""))[:500]
        if body["method"] == "AVERAGE" and not note:
            note = "billed on average in the old system"
        try:
            res = capture({"period": period.isoformat(), "acc_no": acc, **body, "rdg_date": when.isoformat() if when else None,
                           "reader": str(cell(r, crd) or "").strip() or by, "note": note, "latitude": lat, "longitude": lon,
                           "meter_no": meter or None}, by, source="UPLOAD")
            if ext:
                db.execute("UPDATE cis_readings SET ext_flag=%s WHERE id=%s", (ext, res["id"]))
            ok += 1
            flagged += res["status"] == "FLAGGED"
            tickets += bool(res.get("ticket"))
        except HTTPException as ex:
            errors.append(f"row {i} ({acc}): {ex.detail}")
    if geo:
        located = save_locations(geo)
    audit("cycle", period.isoformat(), "IMPORT_READINGS", {"file": filename, "readings": ok, "flagged": flagged, "located": located,
                                                          "tickets": tickets, "errors": len(errors), "duplicates": duplicates}, by)
    return {"readings": ok, "flagged": flagged, "located": located, "tickets": tickets, "skipped": skipped,
            "duplicates": duplicates, "resolved": resolved[:300],
            "errors": errors[:300], "error_count": len(errors),
            "kind": "coordinates" if cr is None else ("readings + coordinates" if located else "readings")}


def save_locations(geo: list[tuple]) -> int:
    """(period, acc_no, meter_no, lat, lon, taken_on, by, meter_mismatch) rows: kept per month (the map reads them);
    the account gets the position when it has none and the meter number agrees."""
    with db.connect() as c:
        for g in geo:
            c.execute("""INSERT INTO cis_reading_geo (period, acc_no, meter_no, latitude, longitude, taken_on, uploaded_by, meter_mismatch)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (period, acc_no) DO UPDATE SET meter_no=EXCLUDED.meter_no, latitude=EXCLUDED.latitude,
                             longitude=EXCLUDED.longitude, taken_on=EXCLUDED.taken_on, uploaded_by=EXCLUDED.uploaded_by,
                             meter_mismatch=EXCLUDED.meter_mismatch, created_at=now()""", g)
        ps = {g[0] for g in geo}
        for p in ps:
            c.execute("""UPDATE cis_accounts a SET latitude=g.latitude, longitude=g.longitude FROM cis_reading_geo g
                         WHERE g.period=%s AND g.acc_no=a.acc_no AND a.latitude IS NULL AND NOT g.meter_mismatch""", (p,))
    return len(geo)


def map_points(period: date, zone: str = "", route: str = "", status: str = "", q: str = "", scheme: str = "", exemption: str = "") -> dict:
    """Where this month's meters were read: the reading's own GPS, else the uploaded coordinates, else the account's
    recorded position. Each point carries the reading status (colour) and what the office needs to look at."""
    w, a = ["r.period=%s", "r.status NOT IN ('SUPERSEDED','CANCELLED')"], [period]
    _place_where(scheme, zone, route, w, a)
    _exemption_where(exemption, w, a)
    if status:
        grp = [k for k, v in STATUS_GROUP.items() if v == status.upper()]
        w.append("r.status = ANY(%s)"); a.append(grp or [status.upper()])
    if q:
        w.append("(r.acc_no ILIKE %s OR c.name ILIKE %s OR c.meter_no ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"""SELECT DISTINCT ON (r.acc_no) r.id, r.acc_no a, c.name n, c.zone z, c.route rt, r.status s, r.exception_code e,
                                   r.consumption m3, r.flags f, r.source src, r.reader rd, r.ticket_ref t, r.ext_flag xf,
                                   CASE WHEN r.latitude IS NOT NULL AND r.source <> 'UPLOAD' THEN 'reading'
                                        WHEN r.latitude IS NOT NULL OR g.latitude IS NOT NULL THEN 'upload'
                                        WHEN c.latitude IS NOT NULL THEN 'account' END loc,
                                   round(coalesce(CASE WHEN r.source <> 'UPLOAD' THEN r.latitude END, g.latitude, r.latitude, c.latitude)::numeric, 6)::float y,
                                   round(coalesce(CASE WHEN r.source <> 'UPLOAD' THEN r.longitude END, g.longitude, r.longitude, c.longitude)::numeric, 6)::float x,
                                   g.meter_mismatch mm
                            FROM cis_readings r JOIN cis_accounts c USING (acc_no)
                            LEFT JOIN cis_reading_geo g ON g.period=r.period AND g.acc_no=r.acc_no
                            WHERE {' AND '.join(w)} ORDER BY r.acc_no, r.id DESC""", a)
    pts, missing = [], 0
    for r in rows:
        if r["y"] is None or not (-5.5 <= r["y"] <= 5.5 and 33 <= r["x"] <= 42.5):
            missing += 1
            continue
        r["g"] = STATUS_GROUP.get(r["s"])
        pts.append(r)
    geo_only = db.fetch_one("""SELECT count(*) n FROM cis_reading_geo g WHERE g.period=%s AND NOT EXISTS
                               (SELECT 1 FROM cis_readings r WHERE r.period=g.period AND r.acc_no=g.acc_no AND r.status NOT IN ('SUPERSEDED','CANCELLED'))""",
                             (period,))["n"]
    by_loc = defaultdict(int)
    for p_ in pts:
        by_loc[p_["loc"]] += 1
    return {"period": period.isoformat(), "points": plain(pts), "readings": len(rows), "located": len(pts), "no_position": missing,
            "by_source": dict(by_loc), "uploaded_without_reading": geo_only}
