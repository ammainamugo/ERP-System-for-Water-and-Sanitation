"""Leave: annual leave earned month by month (to the hundredth of a day), sick, maternity, paternity, compassionate, study and
unpaid leave; carry-forward caps at the year end; Kenya's public holidays never counted; a relief officer who is not on leave the
same days; a team calendar that warns when a department falls below its minimum staffing; unpaid leave deducted through payroll.

The ledger (leave_ledger) holds every accrual, leave taken, lapse and adjustment, so a balance is a sum anyone can check."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from . import common as C

ACTIVE = ("REQUESTED", "APPROVED")


def types() -> list[dict]:
    return db.fetch_all("SELECT * FROM leave_types ORDER BY paid DESC, code='ANNUAL' DESC, name")


def ltype(code: str) -> dict:
    t = db.fetch_one("SELECT * FROM leave_types WHERE code=%s", ((code or "").upper(),))
    if not t or not t["active"]:
        raise HTTPException(400, f"No leave type {code}")
    return t


def count_days(t: dict, a: date, b: date) -> Decimal:
    if b < a:
        raise HTTPException(400, "The leave ends before it starts")
    n = (b - a).days + 1 if t["calendar_days"] else C.working_days(a, b)
    return Decimal(n)


# ------------------------------------------------------------------------------------------------ accrual
def _employed(e: dict, m0: date, m1: date) -> int:
    s = max(e["hire_date"], m0)
    f = min(e["exit_date"] or m1, m1)
    return max(0, (f - s).days + 1)


def accrue(month, by: str = "system") -> dict:
    """Annual leave earned in the month: days a year ÷ 12, pro-rata to the days employed; once per person and month."""
    m0 = C.month1(month)
    m1 = C.month_end(m0)
    n = 0
    for t in db.fetch_all("SELECT * FROM leave_types WHERE accrues AND active"):
        per = Decimal(str(t["days_per_year"])) / 12
        for e in db.fetch_all("""SELECT id, hire_date, exit_date FROM hr_employees WHERE hire_date <= %s AND (exit_date IS NULL OR exit_date >= %s)
                                 AND contract_type<>'CASUAL'""", (m1, m0)):
            days = _employed(e, m0, m1)
            amt = (per * days / C.days_in(m0)).quantize(Decimal("0.01"))
            if amt <= 0:
                continue
            r = db.fetch_one("""INSERT INTO leave_ledger (employee_id, type, on_date, days, kind, ref, by_user) VALUES (%s,%s,%s,%s,'ACCRUAL',%s,%s)
                                ON CONFLICT (employee_id, type, on_date) WHERE kind='ACCRUAL' DO NOTHING RETURNING id""",
                             (e["id"], t["code"], m1, amt, f"{m0:%Y-%m}", by))
            n += 1 if r else 0
    if m0.month == 12:
        year_end(m0.year, by)
    return {"month": m0, "accrued": n}


def year_end(year: int, by: str = "system") -> dict:
    """Days above the carry-forward cap lapse on 31 December (recorded, so the employee sees why)."""
    end = date(year, 12, 31)
    lapsed = 0
    for t in db.fetch_all("SELECT * FROM leave_types WHERE accrues AND carry_cap IS NOT NULL"):
        for e in db.fetch_all("SELECT DISTINCT employee_id FROM leave_ledger WHERE type=%s AND on_date <= %s", (t["code"], end)):
            if db.fetch_one("SELECT 1 FROM leave_ledger WHERE employee_id=%s AND type=%s AND kind='LAPSE' AND ref=%s",
                            (e["employee_id"], t["code"], f"YE{year}")):
                continue
            bal = Decimal(str(db.fetch_one("SELECT COALESCE(sum(days),0) s FROM leave_ledger WHERE employee_id=%s AND type=%s AND on_date <= %s",
                                           (e["employee_id"], t["code"], end))["s"]))
            cap = Decimal(str(t["carry_cap"]))
            if bal > cap:
                db.execute("""INSERT INTO leave_ledger (employee_id, type, on_date, days, kind, ref, by_user) VALUES (%s,%s,%s,%s,'LAPSE',%s,%s)""",
                           (e["employee_id"], t["code"], end, cap - bal, f"YE{year}", by))
                lapsed += 1
    return {"year": year, "lapsed": lapsed}


def open_employee(eid: int, by: str) -> None:
    """A hire back-dated into earlier months earns those months at once (the monthly job does the rest)."""
    e = db.fetch_one("SELECT hire_date FROM hr_employees WHERE id=%s", (eid,))
    m = e["hire_date"].replace(day=1)
    last = C.add_months(C.today().replace(day=1), -1)
    k = 0
    while m <= last and k < 36:
        accrue(m, by)
        m = C.add_months(m, 1)
        k += 1


def adjust(eid: int, body: dict, by) -> dict:
    by = C.user(by)
    t = ltype(body.get("type") or "ANNUAL")
    days = Decimal(str(body.get("days") or 0)).quantize(Decimal("0.01"))
    if not days or not (body.get("reason") or "").strip():
        raise HTTPException(400, "Enter the days (+ or −) and the reason")
    kind = "OPENING" if body.get("opening") else "ADJUST"
    db.execute("""INSERT INTO leave_ledger (employee_id, type, on_date, days, kind, ref, by_user) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (eid, t["code"], C.as_date(body.get("on"), C.today()), days, kind, body["reason"].strip()[:200], by))
    return balance(eid, t["code"])


# ------------------------------------------------------------------------------------------------ balances
def balance(eid: int, code: str = "ANNUAL", on: date | None = None) -> dict:
    t = ltype(code)
    on = on or C.today()
    if t["accrues"]:
        r = db.fetch_one("""SELECT COALESCE(sum(days) FILTER (WHERE kind IN ('ACCRUAL','OPENING','ADJUST','CARRY')),0) earned,
                                   COALESCE(-sum(days) FILTER (WHERE kind='TAKEN'),0) taken, COALESCE(-sum(days) FILTER (WHERE kind='LAPSE'),0) lapsed,
                                   COALESCE(sum(days),0) balance FROM leave_ledger WHERE employee_id=%s AND type=%s AND on_date <= %s""", (eid, t["code"], on))
        out = {"earned": float(r["earned"]), "taken": float(r["taken"]), "lapsed": float(r["lapsed"]), "balance": float(r["balance"])}
    else:
        y0, y1 = date(on.year, 1, 1), date(on.year, 12, 31)
        r = db.fetch_one("""SELECT COALESCE(-sum(days) FILTER (WHERE kind='TAKEN'),0) taken, COALESCE(sum(days) FILTER (WHERE kind IN ('ADJUST','OPENING')),0) adj
                            FROM leave_ledger WHERE employee_id=%s AND type=%s AND on_date BETWEEN %s AND %s""", (eid, t["code"], y0, y1))
        ent = float(t["days_per_year"]) + float(r["adj"])
        out = {"earned": ent, "taken": float(r["taken"]), "lapsed": 0.0, "balance": round(ent - float(r["taken"]), 2)}
    pend = db.fetch_one("SELECT COALESCE(sum(days),0) s FROM leave_requests WHERE employee_id=%s AND type=%s AND status='REQUESTED'", (eid, t["code"]))["s"]
    return {"type": t["code"], "name": t["name"], "on": on, **out, "pending": float(pend), "available": round(out["balance"] - float(pend), 2)}


def balances(eid: int, on: date | None = None) -> list[dict]:
    e = db.fetch_one("SELECT gender FROM hr_employees WHERE id=%s", (eid,))
    return [balance(eid, t["code"], on) for t in types() if t["active"] and (not t["gender"] or not e or not e["gender"] or e["gender"][:1].upper() == t["gender"])]


def ledger(eid: int, code: str = "") -> list[dict]:
    return db.fetch_all("SELECT * FROM leave_ledger WHERE employee_id=%s AND (%s='' OR type=%s) ORDER BY on_date DESC, id DESC LIMIT 500", (eid, code, code))


# ------------------------------------------------------------------------------------------------ requests
def get(rid) -> dict:
    s = str(rid)
    r = db.fetch_one("""SELECT l.*, e.staff_no, e.full_name, e.department, e.username, t.name type_name, t.paid,
                               x.full_name relief_name, x.staff_no relief_staff_no
                        FROM leave_requests l JOIN hr_employees e ON e.id=l.employee_id JOIN leave_types t ON t.code=l.type
                        LEFT JOIN hr_employees x ON x.id=l.relief_id WHERE """ + ("l.id=%s" if s.isdigit() else "l.no=%s"), (int(s) if s.isdigit() else s,))
    if not r:
        raise HTTPException(404, "Leave request not found")
    return r


def listing(status: str = "", department: str = "", eid: int | None = None, d0: date | None = None, d1: date | None = None) -> list[dict]:
    return db.fetch_all("""SELECT l.*, e.staff_no, e.full_name, e.department, t.name type_name, x.full_name relief_name
                           FROM leave_requests l JOIN hr_employees e ON e.id=l.employee_id JOIN leave_types t ON t.code=l.type
                           LEFT JOIN hr_employees x ON x.id=l.relief_id
                           WHERE (%s='' OR l.status=%s) AND (%s='' OR e.department=%s) AND (%s::int IS NULL OR l.employee_id=%s)
                             AND (%s::date IS NULL OR l.ends_on >= %s) AND (%s::date IS NULL OR l.starts_on <= %s)
                           ORDER BY l.starts_on DESC LIMIT 500""", (status, status, department, department, eid, eid, d0, d0, d1, d1))


def _away(c, eid: int, a: date, b: date, skip: int | None = None):
    return c.execute("""SELECT no, starts_on, ends_on, status FROM leave_requests WHERE employee_id=%s AND status IN ('REQUESTED','APPROVED')
                        AND starts_on <= %s AND ends_on >= %s AND id<>%s LIMIT 1""", (eid, b, a, skip or 0)).fetchone()


def staffing(department: str | None, a: date, b: date, extra: int = 0, skip: int | None = None) -> dict:
    """The lowest share of the department at work on any working day between a and b (counting leave asked for and approved)."""
    if not department:
        return {"headcount": 0, "lowest_pct": 100.0, "day": None}
    head = db.fetch_one("SELECT count(*) n FROM hr_employees WHERE department=%s AND status='ACTIVE'", (department,))["n"]
    if not head:
        return {"headcount": 0, "lowest_pct": 100.0, "day": None}
    away = db.fetch_all("""SELECT l.starts_on, l.ends_on FROM leave_requests l JOIN hr_employees e ON e.id=l.employee_id
                           WHERE e.department=%s AND l.status IN ('REQUESTED','APPROVED') AND l.starts_on <= %s AND l.ends_on >= %s AND l.id<>%s""",
                        (department, b, a, skip or 0))
    low, low_day, x = 100.0, None, a
    hol = {}
    for y in range(a.year, b.year + 1):
        hol.update(C.holidays(y))
    while x <= b:
        if C.is_working_day(x, hol):
            n = sum(1 for r in away if r["starts_on"] <= x <= r["ends_on"]) + extra
            pct = round(100.0 * (head - n) / head, 1)
            if pct < low:
                low, low_day = pct, x
        x += timedelta(days=1)
    return {"headcount": head, "lowest_pct": low, "day": low_day}


def request(eid: int, body: dict, by) -> dict:
    by = C.user(by)
    e = db.fetch_one("SELECT * FROM hr_employees WHERE id=%s", (eid,))
    if not e or e["status"] != "ACTIVE":
        raise HTTPException(409, "Only serving staff ask for leave")
    t = ltype(body.get("type"))
    if t["gender"] and e["gender"] and e["gender"][:1].upper() != t["gender"]:
        raise HTTPException(400, f"{t['name']} is not available to this staff member")
    a, b = C.as_date(body.get("starts_on")), C.as_date(body.get("ends_on"))
    if not a or not b:
        raise HTTPException(400, "Enter the first and last day of the leave")
    if e["exit_date"] and b > e["exit_date"]:
        raise HTTPException(400, f"The leave runs past the exit date ({e['exit_date']:%d %b %Y})")
    days = count_days(t, a, b)
    if days <= 0:
        raise HTTPException(400, "Those days are all weekends or public holidays: nothing to take")
    relief = None
    if body.get("relief") not in (None, ""):
        rs = str(body["relief"]).strip()
        relief = db.fetch_one("SELECT * FROM hr_employees WHERE " + ("id=%s" if rs.isdigit() and len(rs) < 7 else "upper(staff_no)=upper(%s) OR lower(username)=lower(%s)"),
                              (int(rs),) if rs.isdigit() and len(rs) < 7 else (rs, rs))
        if not relief or relief["status"] != "ACTIVE":
            raise HTTPException(400, "The relief officer must be serving staff")
        if relief["id"] == e["id"]:
            raise HTTPException(400, "You cannot relieve yourself")
    if t["needs_document"] and not body.get("document") and t["code"] != "STUDY" and days > 2:
        pass                                                 # the certificate is attached afterwards (document library); HR checks it
    bal = balance(e["id"], t["code"], b)
    if t["paid"] and float(days) > bal["available"]:
        raise HTTPException(409, f"{t['name']}: {bal['available']:g} day(s) available, {days:g} asked for")
    if not t["paid"] and float(days) > float(t["days_per_year"]) - bal["taken"] - bal["pending"]:
        raise HTTPException(409, f"Unpaid leave is limited to {t['days_per_year']:g} days a year")
    st = staffing(e["department"], a, b, extra=1)
    warn = None
    if st["headcount"] and st["lowest_pct"] < float(C.setting("min_staffing_pct")):
        warn = f"{e['department']} would be at {st['lowest_pct']:g}% on {st['day']:%a %d %b} (minimum {C.setting('min_staffing_pct'):g}%)"
    with db.connect() as c:
        c.execute("SELECT id FROM hr_employees WHERE id = ANY(%s) ORDER BY id FOR UPDATE", ([e["id"]] + ([relief["id"]] if relief else []),))
        x = _away(c, e["id"], a, b)
        if x:
            raise HTTPException(409, f"You already have leave {x[0]} from {x[1]:%d %b} to {x[2]:%d %b}")
        if relief:
            x = _away(c, relief["id"], a, b)
            if x:
                raise HTTPException(409, f"{relief['full_name']} is on leave ({x[0]}, {x[1]:%d %b}–{x[2]:%d %b}) on some of those days: "
                                         "choose another relief officer")
        y = c.execute("""SELECT l.no, x.full_name FROM leave_requests l JOIN hr_employees x ON x.id=l.employee_id WHERE l.relief_id=%s
                         AND l.status IN ('REQUESTED','APPROVED') AND l.starts_on <= %s AND l.ends_on >= %s LIMIT 1""", (e["id"], b, a)).fetchone()
        if y:
            raise HTTPException(409, f"You are the relief officer for {y[1]} on some of those days ({y[0]}): agree another relief first")
        no = C.number("LV", c)
        c.execute("""INSERT INTO leave_requests (no, employee_id, type, starts_on, ends_on, days, relief_id, reason, requested_by, warning)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (no, e["id"], t["code"], a, b, days, relief["id"] if relief else None,
                                                             body.get("reason"), by, warn))
    return get(no)


def approve(rid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "REQUESTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    if r["username"] and S.same_person(r["username"], by):
        raise HTTPException(403, "Your own leave is approved by someone else")

    def do():
        with db.connect() as c:
            if r["relief_id"]:
                x = _away(c, r["relief_id"], r["starts_on"], r["ends_on"])
                if x and x[3] == "APPROVED":
                    raise HTTPException(409, f"{r['relief_name']} has since gone on leave ({x[0]}): change the relief officer")
            if c.execute("SELECT status FROM leave_requests WHERE id=%s FOR UPDATE", (r["id"],)).fetchone()[0] != "REQUESTED":
                raise HTTPException(409, "Already decided")
            c.execute("UPDATE leave_requests SET status='APPROVED', decided_by=%s, decided_at=now(), note=%s WHERE id=%s", (by, note, r["id"]))
            c.execute("""INSERT INTO leave_ledger (employee_id, type, on_date, days, kind, ref, by_user) VALUES (%s,%s,%s,%s,'TAKEN',%s,%s)""",
                      (r["employee_id"], r["type"], r["starts_on"], -Decimal(str(r["days"])), r["no"], by))
        if not r["paid"]:
            _unpaid_to_payroll(r, by)
        return get(r["id"])
    return S.gated("leave", r["no"], by, do, note, maker=r["requested_by"], what="asked for the leave")


def _unpaid_to_payroll(r: dict, by: str) -> None:
    """Unpaid leave: a day's basic pay for each working day, in the payroll of the month the day falls in."""
    from . import payroll as PR
    e = db.fetch_one("SELECT basic_pay FROM hr_employees WHERE id=%s", (r["employee_id"],))
    per_day = C.d(C.d(e["basic_pay"]) / C.d(C.setting("work_days_per_month")))
    m = r["starts_on"].replace(day=1)
    while m <= r["ends_on"]:
        a, b = max(r["starts_on"], m), min(r["ends_on"], C.month_end(m))
        n = C.working_days(a, b)
        if n:
            PR.ensure_open(m)
            db.execute("""INSERT INTO pay_inputs (period, employee_id, code, amount, note, source, created_by) VALUES (%s,%s,'UNPAID_LEAVE',%s,%s,%s,%s)""",
                       (m, r["employee_id"], C.d(per_day * n), f"{n} day(s) unpaid leave {r['no']}", f"LEAVE:{r['no']}", by))
        m = C.add_months(m, 1)


def reject(rid, by, note: str) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "REQUESTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    db.execute("UPDATE leave_requests SET status='REJECTED', decided_by=%s, decided_at=now(), note=%s WHERE id=%s", (by, note, r["id"]))
    S.reset("leave", r["no"], by, note)
    return get(r["id"])


def cancel(rid, by, note: str | None = None, own: bool = False) -> dict:
    """Asked for: the employee withdraws it. Approved: before it starts, the days go back (and unpaid leave comes out of an open payroll)."""
    by = C.user(by)
    r = get(rid)
    if own and not S.same_person(r["username"], by):
        raise HTTPException(403, "Not your leave")
    if r["status"] not in ACTIVE:
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    if r["status"] == "APPROVED" and r["starts_on"] <= C.today() and own:
        raise HTTPException(409, "The leave has started: ask HR to recall you")
    from . import payroll as PR
    with db.connect() as c:
        c.execute("UPDATE leave_requests SET status='CANCELLED', decided_by=%s, decided_at=now(), note=COALESCE(%s, note) WHERE id=%s", (by, note, r["id"]))
        if r["status"] == "APPROVED":
            c.execute("DELETE FROM leave_ledger WHERE kind='TAKEN' AND ref=%s", (r["no"],))
            for p in c.execute("SELECT DISTINCT period FROM pay_inputs WHERE source=%s", (f"LEAVE:{r['no']}",)).fetchall():
                if PR.locked(p[0]):
                    raise HTTPException(409, f"Payroll for {C.label(p[0])} is approved: the unpaid days are refunded as arrears")
            c.execute("DELETE FROM pay_inputs WHERE source=%s", (f"LEAVE:{r['no']}",))
    return get(r["id"])


def team_calendar(month, department: str = "") -> dict:
    m0 = C.month1(month)
    m1 = C.month_end(m0)
    rows = listing("", department, None, m0, m1)
    rows = [r for r in rows if r["status"] in ACTIVE]
    hol = C.holidays(m0.year)
    days = []
    heads = {}
    for x in range((m1 - m0).days + 1):
        dd = m0 + timedelta(days=x)
        away = [r for r in rows if r["starts_on"] <= dd <= r["ends_on"]]
        by_dept = {}
        for r in away:
            by_dept[r["department"]] = by_dept.get(r["department"], 0) + 1
        warn = []
        if C.is_working_day(dd, hol):
            for dept, n in by_dept.items():
                if dept not in heads:
                    heads[dept] = db.fetch_one("SELECT count(*) n FROM hr_employees WHERE department=%s AND status='ACTIVE'", (dept,))["n"] or 1
                pct = round(100.0 * (heads[dept] - n) / heads[dept], 1)
                if pct < float(C.setting("min_staffing_pct")):
                    warn.append({"department": dept, "at_work_pct": pct})
        days.append({"day": dd, "holiday": hol.get(dd), "weekend": dd.weekday() >= 5, "away": [r["no"] for r in away], "warnings": warn})
    return {"month": m0, "requests": rows, "days": days, "min_staffing_pct": C.setting("min_staffing_pct")}
