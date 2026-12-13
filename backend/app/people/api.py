"""/api/people: HR (module hr), /api/people/payroll (module payroll), /api/people/my/… for everyone (the requisitions right): my record,
payslips, P9, leave and changes of my details."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from .. import db
from . import common as C
from . import feed  # noqa: F401
from . import hr as H
from . import leave as LV
from . import payroll as PR
from . import rates as R

router = APIRouter(prefix="/api/people", tags=["people"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _csv(text: str, name: str) -> Response:
    return Response(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------------------------------------ overview and settings
@router.get("")
def overview():
    m = C.today().replace(day=1)
    return plain({"headcount": db.fetch_one("""SELECT count(*) FILTER (WHERE status='ACTIVE') active, count(*) FILTER (WHERE status='SUSPENDED') suspended,
                                                      count(*) FILTER (WHERE status<>'EXITED' AND exit_date IS NOT NULL) leaving FROM hr_employees"""),
                  "by_department": db.fetch_all("""SELECT COALESCE(department,'—') department, count(*) n, sum(basic_pay) basic FROM hr_employees WHERE status='ACTIVE'
                                                    GROUP BY 1 ORDER BY 2 DESC"""),
                  "establishment": db.fetch_one("""SELECT COALESCE(sum(approved),0) approved, (SELECT count(*) FROM hr_employees WHERE status<>'EXITED'
                                                    AND position_id IS NOT NULL) filled FROM hr_positions WHERE active"""),
                  "vacancies": len(H.vacancies("OPEN")), "changes": len(H.changes("PENDING")), "leave_pending": len(LV.listing("REQUESTED")),
                  "on_leave_today": db.fetch_all("""SELECT l.no, e.full_name, e.department, t.name type, l.ends_on FROM leave_requests l
                                                    JOIN hr_employees e ON e.id=l.employee_id JOIN leave_types t ON t.code=l.type
                                                    WHERE l.status='APPROVED' AND current_date BETWEEN l.starts_on AND l.ends_on ORDER BY e.full_name"""),
                  "contracts": H.contracts_expiring(), "exits": H.exits("OPEN"), "payroll": PR.for_period(m) and {k: v for k, v in PR.for_period(m).items() if k != "slips"},
                  "last_payroll": db.fetch_one("SELECT run_no, period, status, employees, gross, net FROM pay_runs WHERE status IN ('APPROVED','PAID') ORDER BY period DESC LIMIT 1"),
                  "holidays": [{"day": k, "name": v} for k, v in sorted(C.holidays(C.today().year).items()) if k >= C.today()][:4]})


@router.get("/settings")
def settings():
    return C.settings()


@router.put("/settings")
def save_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


@router.get("/holidays")
def holidays(year: int = 0):
    y = year or C.today().year
    return plain([{"day": k, "name": v} for k, v in sorted(C.holidays(y).items())])


@router.post("/holidays")
def save_holiday(req: Request, body: dict = Body(...)):
    return plain(C.save_holiday(body, _me(req)))


# ------------------------------------------------------------------------------------------------ establishment and recruitment
@router.get("/positions")
def positions():
    return plain(H.positions())


@router.post("/positions")
def save_position(req: Request, body: dict = Body(...)):
    return plain(H.save_position(body, _me(req)))


@router.get("/vacancies")
def vacancies(status: str = ""):
    return plain(H.vacancies(status))


@router.post("/vacancies")
def open_vacancy(req: Request, body: dict = Body(...)):
    return plain(H.open_vacancy(body, _me(req)))


@router.get("/vacancies/{vid}/candidates")
def candidates(vid: int):
    return plain(H.candidates(vid))


@router.post("/vacancies/{vid}/candidates")
def add_candidate(vid: int, req: Request, body: dict = Body(...)):
    return plain(H.add_candidate(vid, body, _me(req)))


@router.post("/candidates/{cid}")
def move_candidate(cid: int, req: Request, body: dict = Body(...)):
    return plain(H.move_candidate(cid, body, _me(req)))


# ------------------------------------------------------------------------------------------------ staff
@router.get("/staff")
def staff(q: str = "", status: str = "", department: str = ""):
    return plain(H.employees(q, status, department))


@router.post("/staff")
def hire(req: Request, body: dict = Body(...)):
    return plain(H.hire(body, _me(req)))


@router.get("/staff/{ref}")
def employee(ref: str):
    e = H.employee(ref)
    e.pop("bank", None)
    from ..dms import core as dms
    return plain({**e, "records": H.records(e["id"]), "leave": LV.balances(e["id"]), "recurring": PR.recurring(e["id"]),
                  "changes": H.changes("", e["id"]), "documents": dms.count("EMPLOYEE", e["staff_no"]),
                  "slips": db.fetch_all("""SELECT s.id, r.period, r.run_no, s.gross, s.paye, s.net FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id
                                           WHERE s.employee_id=%s AND r.status IN ('APPROVED','PAID') ORDER BY r.period DESC LIMIT 24""", (e["id"],))})


@router.put("/staff/{eid}")
def update(eid: int, req: Request, body: dict = Body(...)):
    return plain(H.update(eid, body, _me(req)))


@router.post("/staff/{eid}/login")
def give_login(eid: int, req: Request, body: dict = Body(default={})):
    return plain(H.give_login(eid, _me(req), body.get("username")))


@router.get("/staff/{eid}/records")
def records(eid: int, kind: str = ""):
    return plain(H.records(eid, kind))


@router.post("/staff/{eid}/records")
def add_record(eid: int, req: Request, body: dict = Body(...)):
    return plain(H.add_record(eid, body, _me(req)))


@router.post("/staff/{eid}/changes")
def request_change(eid: int, req: Request, body: dict = Body(...)):
    return plain(H.request_change(eid, body, _me(req)))


@router.post("/staff/{eid}/exit")
def start_exit(eid: int, req: Request, body: dict = Body(...)):
    return plain(H.start_exit(eid, body, _me(req)))


@router.get("/staff/{eid}/leave")
def staff_leave(eid: int):
    return plain({"balances": LV.balances(eid), "ledger": LV.ledger(eid), "requests": LV.listing("", "", eid)})


@router.post("/staff/{eid}/leave/adjust")
def leave_adjust(eid: int, req: Request, body: dict = Body(...)):
    return plain(LV.adjust(eid, body, _me(req)))


@router.get("/changes")
def changes(status: str = "PENDING"):
    return plain(H.changes(status))


@router.post("/changes/{ref}/approve")
def approve_change(ref: str, req: Request, body: dict = Body(default={})):
    return plain(H.approve_change(ref, _me(req), body.get("note")))


@router.post("/changes/{ref}/reject")
def reject_change(ref: str, req: Request, body: dict = Body(...)):
    return plain(H.reject_change(ref, _me(req), body.get("note")))


@router.get("/exits")
def exits(status: str = ""):
    return plain(H.exits(status))


@router.post("/exits/{xid}/clearance/{key}")
def clear(xid: int, key: str, req: Request, body: dict = Body(default={})):
    return plain(H.clear(xid, key, body, _me(req)))


@router.post("/exits/{xid}/complete")
def complete_exit(xid: int, req: Request):
    return plain(H.complete_exit(xid, _me(req)))


@router.get("/contracts")
def contracts(days: int = 60):
    return plain(H.contracts_expiring(days))


# ------------------------------------------------------------------------------------------------ leave
@router.get("/leave")
def leave(status: str = "", department: str = ""):
    return plain(LV.listing(status, department))


@router.get("/leave/types")
def leave_types():
    return plain(LV.types())


@router.get("/leave/calendar")
def leave_calendar(month: str = "", department: str = ""):
    return plain(LV.team_calendar(month or C.today(), department))


@router.post("/leave")
def leave_for(req: Request, body: dict = Body(...)):
    e = H.employee(body.get("employee"))
    return plain(LV.request(e["id"], body, _me(req)))


@router.post("/leave/{rid}/approve")
def leave_approve(rid: str, req: Request, body: dict = Body(default={})):
    return plain(LV.approve(rid, _me(req), body.get("note")))


@router.post("/leave/{rid}/reject")
def leave_reject(rid: str, req: Request, body: dict = Body(...)):
    return plain(LV.reject(rid, _me(req), body.get("note")))


@router.post("/leave/{rid}/cancel")
def leave_cancel(rid: str, req: Request, body: dict = Body(default={})):
    return plain(LV.cancel(rid, _me(req), body.get("note")))


@router.post("/leave/accrue")
def leave_accrue(req: Request, body: dict = Body(...)):
    return plain(LV.accrue(body.get("month"), C.user(_me(req))))


# ------------------------------------------------------------------------------------------------ payroll (module payroll)
@router.get("/payroll/runs")
def runs():
    return plain(PR.runs())


@router.post("/payroll/runs")
def prepare(req: Request, body: dict = Body(...)):
    return plain(PR.prepare(body.get("period"), _me(req)))


@router.get("/payroll/runs/{rid}")
def run(rid: str):
    return plain(PR.run(rid))


@router.get("/payroll/runs/{rid}/journal")
def journal(rid: str):
    return plain(PR.journal(PR.run(rid)))


@router.post("/payroll/runs/{rid}/approve")
def approve(rid: str, req: Request, body: dict = Body(default={})):
    return plain(PR.approve(rid, _me(req), body.get("note")))


@router.post("/payroll/runs/{rid}/cancel")
def cancel(rid: str, req: Request, body: dict = Body(default={})):
    return plain(PR.cancel(rid, _me(req), body.get("note") or ""))


@router.post("/payroll/runs/{rid}/pay")
def pay(rid: str, req: Request, body: dict = Body(...)):
    return plain(PR.pay(rid, body, _me(req)))


@router.post("/payroll/runs/{rid}/release")
def release(rid: str, req: Request):
    return plain(PR.release(rid, _me(req)))


@router.get("/payroll/files/{kind}")
def files(kind: str, period: str):
    m = C.month1(period)
    fn = {"bank": PR.bank_file, "p10": PR.p10, "sha": PR.sha_file, "nssf": PR.nssf_file}.get(kind)
    if not fn:
        raise HTTPException(404, "File: bank, p10, sha or nssf")
    return _csv(fn(m), f"{kind}-{m:%Y-%m}.csv")


@router.get("/payroll/slips/{sid}/pdf")
def slip_pdf(sid: int):
    return Response(PR.slip_pdf(sid), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="payslip-{sid}.pdf"'})


@router.get("/payroll/p9/{eid}")
def p9(eid: int, year: int, format: str = ""):
    if format == "csv":
        return _csv(PR.p9_csv(eid, year), f"P9-{H.employee(eid)['staff_no']}-{year}.csv")
    return plain(PR.p9(eid, year))


@router.get("/payroll/elements")
def elements():
    return plain(PR.elements())


@router.post("/payroll/elements")
def save_element(req: Request, body: dict = Body(...)):
    return plain(PR.save_element(body, _me(req)))


@router.post("/payroll/recurring/{eid}")
def add_recurring(eid: int, req: Request, body: dict = Body(...)):
    return plain(PR.add_recurring(eid, body, _me(req)))


@router.post("/payroll/recurring/{rid}/end")
def end_recurring(rid: int, req: Request, body: dict = Body(default={})):
    return plain(PR.end_recurring(rid, body, _me(req)))


@router.get("/payroll/inputs")
def inputs(period: str):
    return plain(PR.inputs(period))


@router.post("/payroll/inputs")
def add_input(req: Request, body: dict = Body(...)):
    return plain(PR.add_input(body, _me(req)))


@router.delete("/payroll/inputs/{iid}")
def delete_input(iid: int, req: Request):
    return plain(PR.delete_input(iid, _me(req)))


@router.get("/payroll/rates")
def rates():
    R.seed()
    return plain({"rates": R.listing(), "codes": R.CODES, "in_force": R.on(C.today())})


@router.post("/payroll/rates")
def propose(req: Request, body: dict = Body(...)):
    return plain(R.propose(body, _me(req)))


@router.post("/payroll/rates/{rid}/approve")
def approve_rate(rid: int, req: Request, body: dict = Body(default={})):
    return plain(R.approve(rid, _me(req), body.get("note")))


@router.post("/payroll/rates/{rid}/reject")
def reject_rate(rid: int, req: Request, body: dict = Body(...)):
    return plain(R.reject(rid, _me(req), body.get("note")))


@router.get("/payroll/calculator")
def calculator(gross: float, benefits: float = 0, on: str = ""):
    return plain(PR.golden(gross, benefits, C.as_date(on, C.today())))


@router.post("/payroll/parallel")
def parallel_import(req: Request, body: dict = Body(...)):
    return plain(PR.import_bc(body.get("period"), body.get("csv") or "", _me(req)))


@router.get("/payroll/parallel")
def parallel(period: str):
    return plain(PR.compare(period))


# ------------------------------------------------------------------------------------------------ self-service (/my/: everyone)
def _mine(req: Request) -> dict:
    u = _me(req)
    e = H.by_username(u["username"])
    if not e:
        raise HTTPException(404, "Your login is not linked to a staff record: ask HR")
    return e


@router.get("/my/me")
def my_me(req: Request):
    e = _mine(req)
    e.pop("bank", None)
    return plain({**e, "leave": LV.balances(e["id"]), "changes": H.changes("", e["id"])})


@router.get("/my/payslips")
def my_payslips(req: Request):
    return plain(PR.my_slips(_me(req)["username"]))


@router.get("/my/payslips/{sid}/pdf")
def my_payslip_pdf(sid: int, req: Request):
    e = _mine(req)
    s = PR.slip(sid)
    if s["employee_id"] != e["id"] or not s["released_at"]:
        raise HTTPException(404, "Payslip not found")
    return Response(PR.slip_pdf(sid), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="payslip-{s["period"]:%Y-%m}.pdf"'})


@router.get("/my/p9")
def my_p9(req: Request, year: int, format: str = ""):
    e = _mine(req)
    if format == "csv":
        return _csv(PR.p9_csv(e["id"], year), f"P9-{year}.csv")
    return plain(PR.p9(e["id"], year))


@router.get("/my/leave")
def my_leave(req: Request):
    e = _mine(req)
    return plain({"balances": LV.balances(e["id"]), "requests": LV.listing("", "", e["id"]), "types": LV.types(),
                  "colleagues": db.fetch_all("""SELECT id, staff_no, full_name FROM hr_employees WHERE status='ACTIVE' AND id<>%s
                                                AND (department IS NOT DISTINCT FROM %s) ORDER BY full_name""", (e["id"], e["department"])),
                  "relieving": db.fetch_all("""SELECT l.no, e.full_name, l.starts_on, l.ends_on FROM leave_requests l JOIN hr_employees e ON e.id=l.employee_id
                                               WHERE l.relief_id=%s AND l.status IN ('REQUESTED','APPROVED') AND l.ends_on >= current_date""", (e["id"],))})


@router.post("/my/leave")
def my_leave_request(req: Request, body: dict = Body(...)):
    e = _mine(req)
    return plain(LV.request(e["id"], body, _me(req)))


@router.post("/my/leave/{rid}/call-off")
def my_leave_cancel(rid: str, req: Request):
    _mine(req)
    return plain(LV.cancel(rid, _me(req), "withdrawn", own=True))


@router.get("/my/calendar")
def my_calendar(req: Request, month: str = ""):
    e = _mine(req)
    return plain(LV.team_calendar(month or C.today(), e["department"] or ""))


@router.post("/my/changes")
def my_change(req: Request, body: dict = Body(...)):
    e = _mine(req)
    return plain(H.request_change(e["id"], body, _me(req)))
