"""Saved reports sent on a schedule (daily, weekly, monthly — e.g. PDF or Excel on the 1st). Each recipient gets the report run
with their own rights: someone who may not see the dataset is skipped (and the skip is recorded), never sent it."""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from ..hub import core as hub
from . import builder as BL

EAT = ZoneInfo("Africa/Nairobi")
FREQ = ("DAILY", "WEEKLY", "MONTHLY")


def next_run(s: dict, after: datetime | None = None) -> datetime:
    after = (after or datetime.now(EAT)).astimezone(EAT)
    h = int(s.get("hour") if s.get("hour") is not None else 7)
    c = after.replace(hour=h, minute=0, second=0, microsecond=0)
    if s["frequency"] == "DAILY":
        return c if c > after else c + timedelta(days=1)
    if s["frequency"] == "WEEKLY":
        wd = int(s.get("weekday") or 0)
        c = c + timedelta(days=(wd - c.weekday()) % 7)
        return c if c > after else c + timedelta(days=7)
    md = int(s.get("monthday") or 1)
    for k in range(0, 14):
        y, m = after.year + (after.month - 1 + k) // 12, (after.month - 1 + k) % 12 + 1
        cand = c.replace(year=y, month=m, day=min(md, calendar.monthrange(y, m)[1]))
        if cand > after:
            return cand
    raise HTTPException(500, "no next run")


def listing(report_id: int | None = None) -> list[dict]:
    return db.fetch_all("""SELECT s.*, r.name report, r.owner FROM rpt_schedules s JOIN rpt_reports r ON r.id=s.report_id
                           WHERE (%s::int IS NULL OR s.report_id=%s) ORDER BY s.next_run""", (report_id, report_id))


def save(body: dict, username: str) -> dict:
    r = BL.get(body.get("report_id"))
    if r["owner"] != username and not r["shared"]:
        raise HTTPException(403, "Schedule your own or a shared report")
    f = (body.get("frequency") or "MONTHLY").upper()
    fmt = (body.get("format") or "PDF").upper()
    if f not in FREQ or fmt not in ("PDF", "XLSX"):
        raise HTTPException(400, "Frequency daily, weekly or monthly; format PDF or Excel")
    rec = sorted({str(x).strip().lower() for x in (body.get("recipients") or []) if str(x).strip()})
    if not rec:
        raise HTTPException(400, "Choose who receives it")
    unknown = [u for u in rec if not db.fetch_one("SELECT 1 FROM sys_users WHERE lower(username)=%s", (u,))]
    if unknown:
        raise HTTPException(400, f"No such user: {', '.join(unknown)}")
    s = {"frequency": f, "hour": int(body.get("hour") if body.get("hour") is not None else 7), "weekday": int(body.get("weekday") or 0),
         "monthday": max(1, min(28, int(body.get("monthday") or 1)))}
    nr = next_run(s)
    if body.get("id"):
        db.execute("""UPDATE rpt_schedules SET frequency=%s, hour=%s, weekday=%s, monthday=%s, format=%s, recipients=%s, active=%s, next_run=%s WHERE id=%s""",
                   (f, s["hour"], s["weekday"], s["monthday"], fmt, rec, body.get("active", True), nr, int(body["id"])))
        return db.fetch_one("SELECT * FROM rpt_schedules WHERE id=%s", (int(body["id"]),))
    return db.fetch_one("""INSERT INTO rpt_schedules (report_id, frequency, hour, weekday, monthday, format, recipients, next_run, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""", (r["id"], f, s["hour"], s["weekday"], s["monthday"], fmt, rec, nr, username))


def deliver(sid: int, at: datetime | None = None) -> list[dict]:
    """Run the schedule now: one file per recipient, made with that recipient's rights."""
    from ..hub import email as mail
    s = db.fetch_one("SELECT * FROM rpt_schedules WHERE id=%s", (sid,))
    if not s:
        raise HTTPException(404, "Schedule not found")
    r = BL.get(s["report_id"])
    out = []
    for u in s["recipients"]:
        usr = db.fetch_one("SELECT username, email, active FROM sys_users WHERE lower(username)=lower(%s)", (u,))
        status, doc_id, note = "SENT", None, None
        if not usr or not usr["active"]:
            status, note = "SKIPPED", "no active user"
        else:
            try:
                res = BL.run(r["spec"], usr["username"])
            except HTTPException as e:
                status, note = "SKIPPED", f"not allowed: {e.detail}"
                res = None
            if res is not None:
                ext = "pdf" if s["format"] == "PDF" else "xlsx"
                raw = BL.pdf(res, r["name"]) if ext == "pdf" else BL.xlsx(res, r["name"])
                doc = dms.add(raw, f"{r['name'][:60]}-{datetime.now(EAT):%Y-%m-%d}-{usr['username']}.{ext}", "REPORT", "system",
                              title=f"{r['name']} for {usr['username']}", links=[("REPORT", str(r["id"]))])
                doc_id = doc["id"]
                if usr["email"]:
                    mail.queue(usr["email"], f"{r['name']} — {datetime.now(EAT):%d %b %Y}", f"The report {r['name']} is attached ({len(res['rows'])} rows).",
                               [{"dms_id": doc_id, "name": f"{r['name'][:60]}.{ext}"}], key=f"report:{sid}:{usr['username']}:{datetime.now(EAT):%Y%m%d%H}",
                               ref_kind="REPORT", ref=str(r["id"]), by="system")
                else:
                    status, note = "KEPT", "no email address: in the document library"
        db.execute("INSERT INTO rpt_deliveries (schedule_id, username, status, note, doc_id) VALUES (%s,%s,%s,%s,%s)", (sid, u, status, note, doc_id))
        out.append({"username": u, "status": status, "note": note, "doc_id": doc_id})
    db.execute("UPDATE rpt_schedules SET last_run=now(), next_run=%s WHERE id=%s", (next_run(s, at), sid))
    return out


def deliveries(sid: int) -> list[dict]:
    return db.fetch_all("SELECT * FROM rpt_deliveries WHERE schedule_id=%s ORDER BY at DESC LIMIT 200", (sid,))


@hub.job("reports_scheduled", 300, "Reports: send the scheduled reports that are due")
def _job():
    n = 0
    for s in db.fetch_all("SELECT id FROM rpt_schedules WHERE active AND next_run <= now() ORDER BY next_run LIMIT 50"):
        deliver(s["id"])
        n += 1
    return {"sent": n}
