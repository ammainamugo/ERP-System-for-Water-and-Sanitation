"""Reviewing flagged accounts in the pre-billing validation.

A review covers one account for one billing month and records:
  * the flags it covered (flags raised later, e.g. after a new upload, show as open again),
  * the outcome: RECONCILED (checked, OK as billed) or TO_FIX (to be corrected in the
    billing system), with a reason, a comment and who reviewed it,
  * optionally a corrected volume billed (m3) where the listing's figure is wrong
    (e.g. -8,603 after a meter reset). The correction is written to that month's listing
    rows so every report uses it; the original is kept and restored if the review is
    removed. A correction is applied only while the listing still holds the original
    value, so a later upload that already fixes it wins.
Reviews belong to the month, not to a validation run, so re-running the validation keeps them.
"""
import json
from datetime import date

from . import db

REASONS = [
    "Meter replaced / reading restarted from 0",
    "Meter rolled over",
    "Previous reading corrected",
    "Estimated or average reading",
    "Consumption confirmed with customer / reader",
    "Status change confirmed",
    "Bill correct per tariff or rules",
    "Billing system figure wrong (volume corrected here)",
    "To be corrected in billing system",
    "Other (see comment)",
]
CHECK_FIELDS = ["prev_rdg", "cur_rdg", "consp", "water_billed", "water", "sewer", "sanitation_levy", "acc_status"]


class ReviewError(ValueError):
    pass


def _latest_run(period: date):
    r = db.fetch_one("SELECT max(id) id FROM validation_runs WHERE period=%s", (period,))
    return r["id"] if r else None


def save(period: date, accs: list[str], status: str, reason: str | None, comment: str | None,
         reviewed_by: str | None, corrected_volume: float | None = None, use_suggested: bool = False):
    """Create or update reviews for one or more accounts of a month."""
    if status not in ("RECONCILED", "TO_FIX"):
        raise ReviewError("Outcome must be RECONCILED or TO_FIX")
    if not accs:
        raise ReviewError("No accounts chosen")
    if not reason:
        raise ReviewError("Choose a reason")
    run = _latest_run(period)
    rows = db.fetch_all(
        f"""SELECT l.acc_no, {', '.join('l.' + f for f in CHECK_FIELDS)}, coalesce(r.flags, '{{}}') flags,
                   c.original_volume
            FROM billing_listing l
            LEFT JOIN validation_results r ON r.run_id = %(run)s AND r.acc_no = l.acc_no
            LEFT JOIN validation_reviews c ON c.period = l.period AND c.acc_no = l.acc_no
            WHERE l.stage = 'PRE' AND l.period = %(p)s AND l.acc_no = ANY(%(a)s)""",
        {"run": run, "p": period, "a": accs})
    if not rows:
        raise ReviewError("None of these accounts is in the pre-billing listing for this month")
    with db.connect() as conn:
        for r in rows:
            snap = {f: (float(r[f]) if r[f] is not None and f != "acc_status" else r[f]) for f in CHECK_FIELDS}
            # what the listing held before any correction of ours
            original = float(r["original_volume"]) if r["original_volume"] is not None else snap["water_billed"]
            vol = corrected_volume
            if use_suggested:
                s = suggestion(r)
                vol = s["volume"] if s and s.get("volume") is not None else None
            before = conn.execute("SELECT status, reason, comment, corrected_volume FROM validation_reviews "
                                  "WHERE period=%s AND acc_no=%s", (period, r["acc_no"])).fetchone()
            conn.execute(
                """INSERT INTO validation_reviews (period, acc_no, status, reason, comment, flags, corrected_volume,
                                                   original_volume, snapshot, reviewed_by, reviewed_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (period, acc_no) DO UPDATE SET status=EXCLUDED.status, reason=EXCLUDED.reason,
                     comment=EXCLUDED.comment, flags=EXCLUDED.flags, corrected_volume=EXCLUDED.corrected_volume,
                     original_volume=EXCLUDED.original_volume, snapshot=EXCLUDED.snapshot,
                     reviewed_by=EXCLUDED.reviewed_by, reviewed_at=now()""",
                (period, r["acc_no"], status, reason, comment, list(r["flags"]), vol,
                 original if vol is not None else None, json.dumps(snap), reviewed_by))
            conn.execute(
                "INSERT INTO audit_log (actor, action, dataset, period, before, after) VALUES (%s,%s,'review',%s,%s,%s)",
                (reviewed_by, f"review {r['acc_no']}", period,
                 json.dumps(dict(zip(["status", "reason", "comment", "corrected_volume"], before)), default=str) if before else None,
                 json.dumps({"status": status, "reason": reason, "comment": comment, "flags": list(r["flags"]),
                             "corrected_volume": vol}, default=str)))
            _restore(conn, period, r["acc_no"])
    apply_corrections(period)
    return len(rows)


def remove(period: date, accs: list[str], reviewed_by: str | None = None):
    """Reopen: delete the reviews and put back any original volume."""
    with db.connect() as conn:
        for a in accs:
            before = conn.execute("SELECT status, reason, comment, corrected_volume FROM validation_reviews "
                                  "WHERE period=%s AND acc_no=%s", (period, a)).fetchone()
            if not before:
                continue
            _restore(conn, period, a)
            conn.execute("DELETE FROM validation_reviews WHERE period=%s AND acc_no=%s", (period, a))
            conn.execute("INSERT INTO audit_log (actor, action, dataset, period, before) VALUES (%s,%s,'review',%s,%s)",
                         (reviewed_by, f"reopen {a}", period,
                          json.dumps(dict(zip(["status", "reason", "comment", "corrected_volume"], before)), default=str)))


def _restore(conn, period, acc):
    """Undo a correction of ours on this account's listing rows."""
    conn.execute(
        """UPDATE billing_listing l SET water_billed = v.original_volume
           FROM validation_reviews v
           WHERE v.period = %s AND v.acc_no = %s AND l.period = v.period AND l.acc_no = v.acc_no
             AND v.corrected_volume IS NOT NULL AND l.water_billed IS NOT DISTINCT FROM v.corrected_volume""",
        (period, acc))


def apply_corrections(period: date | None = None):
    """Write corrected volumes into the listing (both pre-billing and posted rows of the month),
    only where the row still holds the original value."""
    where = "AND v.period = %(p)s" if period else ""
    with db.connect() as conn:
        n = conn.execute(
            f"""UPDATE billing_listing l SET water_billed = v.corrected_volume
                FROM validation_reviews v
                WHERE v.corrected_volume IS NOT NULL AND l.period = v.period AND l.acc_no = v.acc_no
                  AND l.water_billed IS NOT DISTINCT FROM v.original_volume {where}""", {"p": period}).rowcount
    return n


# ------------------------------------------------------------------ recognised patterns

def suggestion(r) -> dict | None:
    """Explain common harmless causes of a flag, with the volume that should be used.
    r holds prev_rdg, cur_rdg, consp, water_billed and (optionally) prev_cur_rdg."""
    f = lambda k: float(r[k]) if r.get(k) is not None else None
    prev, cur, consp, wb, pcur = f("prev_rdg"), f("cur_rdg"), f("consp"), f("water_billed"), f("prev_cur_rdg")
    if prev is None or cur is None or consp is None:
        return None
    if prev == 0 and cur >= 0 and abs(cur - consp) < 0.5 and (pcur or 0) > 0:
        return {"kind": "METER_RESET", "reason": REASONS[0], "volume": consp if wb is not None and abs(wb - consp) >= 0.5 else None,
                "text": f"Readings restarted from 0 (last month ended at {pcur:,.0f}); the {consp:,.0f} m³ billed is the new meter's reading."}
    if cur < prev and prev >= 900:
        size = 10 ** len(str(int(prev)))
        if abs((cur + size - prev) - consp) <= 1:
            return {"kind": "METER_ROLLOVER", "reason": REASONS[1], "volume": consp if wb is not None and abs(wb - consp) >= 0.5 else None,
                    "text": f"The meter passed {size - 1:,} and started again: {prev:,.0f} → {cur:,.0f} is {consp:,.0f} m³."}
    if wb is not None and wb < 0 and consp >= 0:
        return {"kind": "NEGATIVE_VOLUME", "reason": REASONS[7], "volume": consp,
                "text": f"Volume billed in the listing is {wb:,.0f} m³ but the bill is for {consp:,.0f} m³; use {consp:,.0f}."}
    return None
