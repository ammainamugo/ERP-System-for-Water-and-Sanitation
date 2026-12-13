"""Statutory rates as dated data (roadmap: "a rate change is data entry, not a code change").

Each rate has the day it takes effect, its source (Finance Act, gazette notice, circular), a reference, who proposed it and who
approved it (another person). Payroll uses, for each day of the month it pays, the approved rate in force on that day: a March
payroll run in April uses March's rates, and a rate that changes on the 15th applies from the 15th only (the month is split by days).

  PAYE_BANDS       {"bands": [[width, rate], …, [null, rate]], "deduct": ["NSSF", "SHIF", "AHL"]}  monthly bands; what is deducted before tax
  PERSONAL_RELIEF  {"amount": 2400}
  NSSF             {"rate": 0.06, "lel": 9000, "uel": 108000}     tier I to the lower limit, tier II to the upper; the employer matches
  SHIF             {"rate": 0.0275, "min": 300}
  AHL              {"employee": 0.015, "employer": 0.015}
  NITA             {"per_employee": 50}                            employer only
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from . import common as C

CODES = {"PAYE_BANDS": "PAYE bands (monthly)", "PERSONAL_RELIEF": "Personal relief", "NSSF": "NSSF (tiers I and II)", "SHIF": "SHIF (Social Health Insurance Fund)",
         "AHL": "Affordable housing levy", "NITA": "NITA training levy"}

# what a fresh installation starts with: the law as it stands, each with its source
SEED = [
    ("PAYE_BANDS", date(2023, 7, 1), {"bands": [[24000, 0.10], [8333, 0.25], [467667, 0.30], [300000, 0.325], [None, 0.35]], "deduct": ["NSSF"]},
     "Finance Act 2023", "Income Tax Act, Third Schedule as amended by the Finance Act 2023 (from 1 July 2023)"),
    ("PAYE_BANDS", date(2024, 12, 1), {"bands": [[24000, 0.10], [8333, 0.25], [467667, 0.30], [300000, 0.325], [None, 0.35]], "deduct": ["NSSF", "SHIF", "AHL"]},
     "Tax Laws (Amendment) Act 2024", "SHIF and the housing levy deductible from taxable pay (from 27 December 2024; applied from the December 2024 payroll)"),
    ("PERSONAL_RELIEF", date(2017, 1, 1), {"amount": 2400}, "Finance Act 2017", "KES 28,800 a year"),
    ("NSSF", date(2024, 2, 1), {"rate": 0.06, "lel": 7000, "uel": 36000}, "NSSF Act 2013", "Year 2 limits (February 2024)"),
    ("NSSF", date(2025, 2, 1), {"rate": 0.06, "lel": 8000, "uel": 72000}, "NSSF Act 2013", "Year 3 limits (February 2025)"),
    ("NSSF", date(2026, 2, 1), {"rate": 0.06, "lel": 9000, "uel": 108000}, "NSSF Act 2013", "Year 4 limits (February 2026)"),
    ("SHIF", date(2024, 10, 1), {"rate": 0.0275, "min": 300}, "Social Health Insurance Act 2023", "Social Health Insurance (General) Regulations 2024"),
    ("AHL", date(2024, 3, 1), {"employee": 0.015, "employer": 0.015}, "Affordable Housing Act 2024", "From 19 March 2024 (applied from the March 2024 payroll)"),
    ("NITA", date(2011, 1, 1), {"per_employee": 50}, "Industrial Training Act", "Industrial Training (Training Levy) Order"),
]


def seed() -> None:
    if db.fetch_one("SELECT 1 FROM stat_rates LIMIT 1"):
        return
    for code, eff, val, src, ref in SEED:
        db.execute("""INSERT INTO stat_rates (code, effective_from, value, source, reference, status, proposed_by, approved_by, approved_at)
                      VALUES (%s,%s,%s,%s,%s,'APPROVED','system','system (as enacted)',now()) ON CONFLICT DO NOTHING""",
                   (code, eff, json.dumps(val), src, ref))


def _check(code: str, v: dict) -> dict:
    try:
        if code == "PAYE_BANDS":
            bands = [[None if w in (None, "") else float(w), float(r)] for w, r in v["bands"]]
            if not bands or bands[-1][0] is not None or any(w is None or w <= 0 for w, _ in bands[:-1]) or any(not 0 <= r < 1 for _, r in bands):
                raise ValueError
            ded = [x for x in v.get("deduct") or [] if x in ("NSSF", "SHIF", "AHL")]
            return {"bands": bands, "deduct": ded}
        if code == "PERSONAL_RELIEF":
            return {"amount": float(v["amount"])}
        if code == "NSSF":
            out = {"rate": float(v["rate"]), "lel": float(v["lel"]), "uel": float(v["uel"])}
            if not 0 < out["rate"] < 1 or out["uel"] < out["lel"]:
                raise ValueError
            return out
        if code == "SHIF":
            return {"rate": float(v["rate"]), "min": float(v.get("min") or 0)}
        if code == "AHL":
            return {"employee": float(v["employee"]), "employer": float(v["employer"])}
        if code == "NITA":
            return {"per_employee": float(v["per_employee"])}
    except (KeyError, TypeError, ValueError):
        pass
    raise HTTPException(400, f"The values for {CODES.get(code, code)} are not complete or not sensible")


def listing() -> list[dict]:
    return db.fetch_all("SELECT * FROM stat_rates ORDER BY code, effective_from DESC")


def propose(body: dict, by) -> dict:
    by = C.user(by)
    code = (body.get("code") or "").upper()
    if code not in CODES:
        raise HTTPException(400, f"Rate: {', '.join(CODES)}")
    eff = C.as_date(body.get("effective_from"))
    if not eff:
        raise HTTPException(400, "Enter the day the rate takes effect")
    if not (body.get("source") or "").strip():
        raise HTTPException(400, "Say where the rate comes from (Finance Act, gazette notice, circular)")
    val = _check(code, body.get("value") or {})
    locked = _changes_locked(code, eff, val)
    if locked:
        raise HTTPException(409, f"Payroll {locked} is already approved with the rate this would change: a back-dated rate is paid as arrears, "
                                 "not by changing a locked month")
    with db.connect() as c:
        if c.execute("SELECT 1 FROM stat_rates WHERE code=%s AND effective_from=%s AND status IN ('PROPOSED','APPROVED')", (code, eff)).fetchone():
            raise HTTPException(409, f"{CODES[code]} already has a rate from {eff:%d %b %Y}")
        rid = c.execute("""INSERT INTO stat_rates (code, effective_from, value, source, reference, proposed_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (code, eff, json.dumps(val), body["source"].strip(), (body.get("reference") or "").strip() or None, by)).fetchone()[0]
    return get(rid)


def _changes_locked(code: str, eff: date, val: dict) -> str | None:
    """The approved payroll (if any) that used a different value for this rate on a day the new rate would cover."""
    nxt = db.fetch_one("SELECT min(effective_from) d FROM stat_rates WHERE code=%s AND status='APPROVED' AND effective_from > %s", (code, eff))["d"]
    for r in db.fetch_all("""SELECT run_no, rates FROM pay_runs WHERE status IN ('APPROVED','PAID') AND period + interval '1 month' > %s
                             AND (%s::date IS NULL OR period < %s) ORDER BY period""", (eff, nxt, nxt)):
        for seg in r["rates"] or []:
            s0, s1 = date.fromisoformat(str(seg["from"])[:10]), date.fromisoformat(str(seg["to"])[:10])
            if s1 < eff or (nxt and s0 >= nxt):
                continue
            used = {k: v for k, v in (seg["rates"].get(code) or {}).items() if not k.startswith("_")}
            if used != val:
                return r["run_no"]
    return None


def get(rid) -> dict:
    r = db.fetch_one("SELECT * FROM stat_rates WHERE id=%s", (int(rid),))
    if not r:
        raise HTTPException(404, "Rate not found")
    return r


def approve(rid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "PROPOSED":
        raise HTTPException(409, f"The rate is {r['status'].lower()}")

    def do():
        db.execute("UPDATE stat_rates SET status='APPROVED', approved_by=%s, approved_at=now() WHERE id=%s", (by, r["id"]))
        return get(r["id"])
    return S.gated("stat_rate", r["id"], by, do, note, maker=r["proposed_by"], what="proposed the rate")


def reject(rid, by, note: str) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "PROPOSED":
        raise HTTPException(409, f"The rate is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    db.execute("UPDATE stat_rates SET status='REJECTED', approved_by=%s, approved_at=now() WHERE id=%s", (by, r["id"]))
    S.reset("stat_rate", r["id"], by, note)
    return get(r["id"])


# ------------------------------------------------------------------------------------------------ in force
def on(day: date) -> dict:
    """Every approved rate in force on the day: {code: value}."""
    seed()
    out = {}
    for r in db.fetch_all("""SELECT DISTINCT ON (code) code, value, effective_from, id FROM stat_rates WHERE status='APPROVED' AND effective_from <= %s
                             ORDER BY code, effective_from DESC""", (day,)):
        out[r["code"]] = {**r["value"], "_id": r["id"], "_from": r["effective_from"].isoformat()}
    missing = [c for c in CODES if c not in out]
    if missing:
        raise HTTPException(409, f"No approved rate on {day:%d %b %Y} for: {', '.join(CODES[m] for m in missing)}")
    return out


def segments(period: date) -> list[tuple[date, date, dict]]:
    """The month split where an approved rate changes inside it: [(first day, last day, rates)]; one segment in most months."""
    seed()
    m0, m1 = period.replace(day=1), C.month_end(period)
    cuts = sorted({r["effective_from"] for r in db.fetch_all("""SELECT DISTINCT effective_from FROM stat_rates WHERE status='APPROVED'
                                                                 AND effective_from > %s AND effective_from <= %s""", (m0, m1))})
    starts = [m0] + cuts
    out = []
    for i, s in enumerate(starts):
        e = (starts[i + 1] - timedelta(days=1)) if i + 1 < len(starts) else m1
        out.append((s, e, on(s)))
    return out
