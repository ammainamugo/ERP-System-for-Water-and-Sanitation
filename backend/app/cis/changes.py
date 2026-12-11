"""Maker-checker for billing policy settings (v4.1): screening rules, approval matrix, estimate policies, calendar, number series.

A change is proposed by one person and takes effect only when a different person approves it. Every proposal, approval and
rejection is kept (who, when, before and after)."""
import json
from datetime import datetime

from fastapi import HTTPException

from .. import db
from .common import audit, need_user, plain, save_setting, setting

KEYS = {"screening": "Screening rules, approval matrix, estimates, calendar", "series2": "Invoice number series",
        "collections": "Collections & disconnection policy", "integrity": "Revenue integrity limits and rules"}                                                   # v4.2


def pending() -> list:
    return plain(db.fetch_all("""SELECT id, key, value, proposed_by, proposed_at, note FROM cis_setting_changes WHERE status='PENDING'
                                 ORDER BY id"""))


def history(key: str = "", limit: int = 50) -> list:
    return plain(db.fetch_all("""SELECT * FROM cis_setting_changes WHERE (%s='' OR key=%s) ORDER BY id DESC LIMIT %s""", (key, key, limit)))


def propose(key: str, value: dict, by: str, note: str | None = None) -> dict:
    by = need_user(by)
    if key not in KEYS:
        raise HTTPException(400, "Unknown setting")
    if key == "series2":
        from .series import validate
        value = validate(value)
    if key == "screening":
        _check_screening(value)
    if key == "collections":
        from .collections import check_settings
        check_settings(value)
    if key == "integrity":
        from .integrity import check_settings as ci
        ci(value)
    with db.connect() as c:
        c.execute("UPDATE cis_setting_changes SET status='SUPERSEDED' WHERE key=%s AND status='PENDING'", (key,))
        cid = c.execute("""INSERT INTO cis_setting_changes (key, value, before, proposed_by, note) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                        (key, json.dumps(value), json.dumps(setting(key)), by, note)).fetchone()[0]
        audit("setting_change", cid, "PROPOSE", {"key": key, "note": note}, by, c)
    return {"id": cid, "status": "PENDING", "message": f"{KEYS[key]}: change proposed — another person must approve it before it takes effect."}


def decide(cid: int, approve: bool, by: str, note: str | None = None) -> dict:
    by = need_user(by)
    ch = db.fetch_one("SELECT * FROM cis_setting_changes WHERE id=%s", (cid,))
    if not ch or ch["status"] != "PENDING":
        raise HTTPException(400, "No pending change with that number")
    if ch["proposed_by"].lower() == by.lower():
        raise HTTPException(403, "You proposed this change: another person must approve it")
    if approve:
        val = ch["value"] if isinstance(ch["value"], dict) else json.loads(ch["value"])
        if ch["key"] == "series2":
            from .series import validate
            val = validate(val)          # the series may have moved on since the proposal
        save_setting(ch["key"], val, by)
    db.execute("UPDATE cis_setting_changes SET status=%s, decided_by=%s, decided_at=%s, decision_note=%s WHERE id=%s",
               ("APPROVED" if approve else "REJECTED", by, datetime.now(), note, cid))
    audit("setting_change", cid, "APPROVE" if approve else "REJECT", {"key": ch["key"], "note": note}, by)
    return {"ok": True}


def _check_screening(v: dict):
    b = v.get("bands")
    if b and (len(b) != 4 or sorted(b) != list(b) or b[-1] > 100):
        raise HTTPException(400, "Score bands must be four rising numbers up to 100")
    lim = v.get("impact_limits")
    if lim and (len(lim) != 3 or sorted(lim) != list(lim)):
        raise HTTPException(400, "Bill-impact limits must be three rising amounts")
    for k, p in (v.get("points") or {}).items():
        if not 0 <= int(p) <= 100:
            raise HTTPException(400, f"{k}: points must be 0 to 100")
    if v.get("bulk_ceiling") is not None and not 0 <= int(v["bulk_ceiling"]) <= 100:
        raise HTTPException(400, "Bulk ceiling must be 0 to 100")
