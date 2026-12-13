"""HR: the establishment (positions by department and grade), one staff record from offer letter to exit, recruitment against a
vacancy, contracts with expiry alerts, appraisals, training and discipline, changes of details approved by HR, and exits with a
clearance checklist and terminal dues to payroll.

Rules the roadmap tests:
  * a position cannot be filled twice: hiring into a position needs a free place in its approved establishment;
  * a leaver's system access ends on the exit date: the login expires at midnight after the last day (sys_users.expires_at);
  * bank details change only when HR approves (another person than who asked), and the staff member gets an SMS on the phone
    on record before the change (so a fraudulent change is noticed by the real owner).
Hiring creates the system login with the position's profile on the spot, so a new meter reader has the staff app on day one.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..hub import core as hub
from ..hub.core import Connector, Unavailable
from . import common as C

EAT = ZoneInfo("Africa/Nairobi")
CLEARANCE = {"STORES": "Stores: tools, uniform, materials returned", "ICT": "ICT: laptop, phone, access cards; accounts closed",
             "FINANCE": "Finance: imprests surrendered, staff debts settled or set against dues", "HR": "HR: exit interview, certificate of service"}
RECORD_KINDS = ("APPRAISAL", "TRAINING", "DISCIPLINE", "CONTRACT", "NOTE")
BANK_FIELDS = ("bank", "bank_code", "branch", "account_no", "account_name")
DETAIL_FIELDS = ("phone", "email", "next_of_kin", "kra_pin", "nssf_no", "sha_no", "qualifications")

dms.record("EMPLOYEE", "Staff file", ("hr", "view"), path=lambda r: f"/people?tab=staff&e={r}")


# ------------------------------------------------------------------------------------------------ IPRS (the national ID register)
def _iprs_sim(c: Connector, s: dict, p: dict, op: str):
    """For tests and training: any 7–8 digit ID is found, with the name given; an ID ending 000 is not found."""
    if s.get("simulate_down"):
        raise Unavailable("simulated outage")
    idn = str(p.get("id_no") or "")
    if not re.fullmatch(r"\d{6,9}", idn) or idn.endswith("000"):
        return {"found": False}
    return {"found": True, "name": p.get("name"), "dob": p.get("dob")}


hub.register(Connector("iprs_sim", "IPRS check simulator", "PEOPLE", "iprs", settings={"simulate_down": "Simulate an outage"},
                       defaults={"simulate_down": False}, send=_iprs_sim,
                       note="for tests and training: confirms a national ID and name at hiring; switch on the licensed IPRS gateway in production"))


def iprs_check(id_no: str, name: str, dob=None) -> dict:
    try:
        prov, res = hub.dispatch("iprs", "VERIFY", {"id_no": id_no, "name": name, "dob": str(dob) if dob else None})
    except Unavailable as e:
        return {"ok": None, "note": f"not checked: {e}", "at": C.now().isoformat()}
    if not res.get("found"):
        return {"ok": False, "note": "ID number not found in IPRS", "provider": prov, "at": C.now().isoformat()}
    got = (res.get("name") or "").upper().split()
    want = name.upper().split()
    match = bool(got) and len(set(got) & set(want)) >= min(2, len(want))
    return {"ok": match, "name_match": match, "note": None if match else "the name on IPRS differs", "provider": prov, "at": C.now().isoformat()}


# ------------------------------------------------------------------------------------------------ positions
def positions() -> list[dict]:
    return db.fetch_all("""SELECT p.*, (SELECT count(*) FROM hr_employees e WHERE e.position_id=p.id AND e.status<>'EXITED') filled,
                                  (SELECT count(*) FROM hr_vacancies v WHERE v.position_id=p.id AND v.status='OPEN') open_vacancies
                           FROM hr_positions p ORDER BY p.department NULLS LAST, p.grade, p.title""")


def position(ref) -> dict:
    s = str(ref).strip()
    p = db.fetch_one("SELECT * FROM hr_positions WHERE " + ("id=%s" if s.isdigit() else "upper(code)=upper(%s)"), (int(s) if s.isdigit() else s,))
    if not p:
        raise HTTPException(404, f"No position {s}")
    return p


def save_position(body: dict, by) -> dict:
    C.user(by)
    code = (body.get("code") or "").strip().upper()
    title = (body.get("title") or "").strip()
    if not code or not title:
        raise HTTPException(400, "Enter the position's code and title")
    n = int(body.get("approved") if body.get("approved") not in (None, "") else 1)
    if n < 0:
        raise HTTPException(400, "The approved establishment cannot be negative")
    prof = (body.get("profile") or "").strip() or None
    if prof and not db.fetch_one("SELECT 1 FROM sys_profiles WHERE name=%s", (prof,)):
        raise HTTPException(400, f"No system profile {prof}")
    old = db.fetch_one("SELECT id FROM hr_positions WHERE code=%s", (code,))
    if old:
        filled = db.fetch_one("SELECT count(*) n FROM hr_employees WHERE position_id=%s AND status<>'EXITED'", (old["id"],))["n"]
        if n < filled:
            raise HTTPException(409, f"{filled} people hold {code}: the establishment cannot be cut below that")
    db.execute("""INSERT INTO hr_positions (code, title, department, grade, approved, profile, active) VALUES (%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET title=EXCLUDED.title, department=EXCLUDED.department, grade=EXCLUDED.grade,
                  approved=EXCLUDED.approved, profile=EXCLUDED.profile, active=EXCLUDED.active""",
               (code, title, body.get("department") or None, body.get("grade") or None, n, prof, body.get("active", True)))
    return position(code)


def _free_place(c, pos: dict, ignore_emp: int | None = None) -> None:
    c.execute("SELECT id FROM hr_positions WHERE id=%s FOR UPDATE", (pos["id"],))
    filled = c.execute("SELECT count(*) FROM hr_employees WHERE position_id=%s AND status<>'EXITED' AND id<>%s",
                       (pos["id"], ignore_emp or 0)).fetchone()[0]
    if filled >= pos["approved"]:
        raise HTTPException(409, f"{pos['code']} {pos['title']} is filled ({filled} of {pos['approved']} approved): "
                                 "a position cannot be filled twice; raise the establishment or choose a vacant position")


# ------------------------------------------------------------------------------------------------ vacancies and candidates
def vacancies(status: str = "") -> list[dict]:
    return db.fetch_all("""SELECT v.*, p.code position_code, p.title, p.department, p.grade,
                                  (SELECT count(*) FROM hr_candidates c WHERE c.vacancy_id=v.id) candidates
                           FROM hr_vacancies v JOIN hr_positions p ON p.id=v.position_id WHERE (%s='' OR v.status=%s) ORDER BY v.opened_at DESC""",
                        (status, status))


def open_vacancy(body: dict, by) -> dict:
    by = C.user(by)
    p = position(body.get("position"))
    filled = db.fetch_one("SELECT count(*) n FROM hr_employees WHERE position_id=%s AND status<>'EXITED'", (p["id"],))["n"]
    opened = db.fetch_one("SELECT count(*) n FROM hr_vacancies WHERE position_id=%s AND status='OPEN'", (p["id"],))["n"]
    if filled + opened >= p["approved"]:
        raise HTTPException(409, f"{p['code']} has no free place ({filled} filled, {opened} already advertised of {p['approved']})")
    no = C.number("VAC")
    db.execute("INSERT INTO hr_vacancies (no, position_id, note, opened_by) VALUES (%s,%s,%s,%s)", (no, p["id"], body.get("note"), by))
    return db.fetch_one("SELECT * FROM hr_vacancies WHERE no=%s", (no,))


def candidates(vid: int) -> list[dict]:
    return db.fetch_all("SELECT * FROM hr_candidates WHERE vacancy_id=%s ORDER BY score DESC NULLS LAST, id", (vid,))


def add_candidate(vid: int, body: dict, by) -> dict:
    by = C.user(by)
    v = db.fetch_one("SELECT * FROM hr_vacancies WHERE id=%s", (vid,))
    if not v or v["status"] != "OPEN":
        raise HTTPException(409, "The vacancy is not open")
    if not (body.get("full_name") or "").strip():
        raise HTTPException(400, "Enter the candidate's name")
    return db.fetch_one("""INSERT INTO hr_candidates (vacancy_id, full_name, id_no, phone, email, note, updated_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                        (vid, body["full_name"].strip(), body.get("id_no"), body.get("phone"), body.get("email"), body.get("note"), by))


def move_candidate(cid: int, body: dict, by) -> dict:
    by = C.user(by)
    stage = (body.get("stage") or "").upper()
    if stage not in ("APPLIED", "SHORTLISTED", "INTERVIEWED", "OFFERED", "REJECTED"):
        raise HTTPException(400, "Stage: applied, shortlisted, interviewed, offered or rejected (hiring is its own step)")
    r = db.fetch_one("""UPDATE hr_candidates SET stage=%s, score=COALESCE(%s, score), note=COALESCE(%s, note), updated_by=%s, updated_at=now()
                        WHERE id=%s AND stage<>'HIRED' RETURNING *""", (stage, body.get("score"), body.get("note"), by, cid))
    if not r:
        raise HTTPException(404, "Candidate not found (or already hired)")
    return r


# ------------------------------------------------------------------------------------------------ staff
def _clean(e: dict | None) -> dict | None:
    if e and e.get("bank"):
        a = str(e["bank"].get("account_no") or "")
        e["bank_masked"] = {**e["bank"], "account_no": ("•" * max(0, len(a) - 4)) + a[-4:]}
    return e


def employee(ref) -> dict:
    s = str(ref).strip()
    e = db.fetch_one("""SELECT e.*, p.code position_code, p.title position_title FROM hr_employees e LEFT JOIN hr_positions p ON p.id=e.position_id
                        WHERE """ + ("e.id=%s" if s.isdigit() and len(s) < 7 else "upper(e.staff_no)=upper(%s) OR lower(e.username)=lower(%s)"),
                     (int(s),) if s.isdigit() and len(s) < 7 else (s, s))
    if not e:
        raise HTTPException(404, f"No staff member {s}")
    return _clean(e)


def by_username(username: str) -> dict | None:
    e = db.fetch_one("SELECT * FROM hr_employees WHERE lower(username)=lower(%s) ORDER BY status='EXITED', id DESC LIMIT 1", (username,))
    return _clean(e)


def employees(q: str = "", status: str = "", department: str = "") -> list[dict]:
    rows = db.fetch_all("""SELECT e.id, e.staff_no, e.full_name, e.department, e.grade, e.status, e.hire_date, e.exit_date, e.contract_type, e.contract_end,
                                  e.phone, e.username, e.basic_pay, e.kra_pin IS NOT NULL has_pin, e.sha_no IS NOT NULL has_sha, e.nssf_no IS NOT NULL has_nssf,
                                  p.code position_code, p.title position_title
                           FROM hr_employees e LEFT JOIN hr_positions p ON p.id=e.position_id
                           WHERE (%s='' OR e.status=%s) AND (%s='' OR e.department=%s)
                             AND (%s='' OR e.full_name ILIKE %s OR e.staff_no ILIKE %s OR e.id_no=%s)
                           ORDER BY e.status='EXITED', e.department NULLS LAST, e.full_name""",
                        (status, status, department, department, q, f"%{q}%", f"%{q}%", q))
    return rows


def hire(body: dict, by) -> dict:
    """Offer accepted: the staff record, the position taken, the IPRS check, the login with the position's profile (staff app from
    day one), the candidate marked hired and the vacancy filled."""
    by = C.user(by)
    name = (body.get("full_name") or "").strip()
    idn = re.sub(r"\D", "", str(body.get("id_no") or ""))
    if not name or not idn:
        raise HTTPException(400, "Enter the full name and the national ID number")
    hired = C.as_date(body.get("hire_date"), C.today())
    p = position(body.get("position")) if body.get("position") not in (None, "") else None
    if not p:
        raise HTTPException(400, "Choose the position (every member of staff holds one in the establishment)")
    basic = C.d(body.get("basic_pay"))
    if basic <= 0:
        raise HTTPException(400, "Enter the basic pay")
    ctype = (body.get("contract_type") or "PERMANENT").upper()
    cend = C.as_date(body.get("contract_end"))
    if ctype in ("CONTRACT", "INTERN") and not cend:
        raise HTTPException(400, "A contract has an end date")
    if db.fetch_one("SELECT staff_no FROM hr_employees WHERE id_no=%s", (idn,)):
        raise HTTPException(409, f"ID {idn} is already on the staff register")
    chk = iprs_check(idn, name, body.get("dob"))
    if chk["ok"] is False or (chk["ok"] is None and C.setting("iprs_required")):
        raise HTTPException(409, f"IPRS: {chk['note']}")
    phone = (body.get("phone") or "").strip() or None
    staff_no = (body.get("staff_no") or "").strip().upper() or None
    uname = (body.get("username") or "").strip().lower() or None
    with db.connect() as c:
        _free_place(c, p)
        if not staff_no:
            staff_no = f"EMP{c.execute('SELECT nextval(%s)', ('hr_seq',)).fetchone()[0]:05d}"
        if c.execute("SELECT 1 FROM hr_employees WHERE staff_no=%s", (staff_no,)).fetchone():
            raise HTTPException(409, f"Staff number {staff_no} is taken")
        eid = c.execute("""INSERT INTO hr_employees (staff_no, full_name, id_no, kra_pin, nssf_no, sha_no, phone, email, dob, gender, position_id, department,
                                   grade, hire_date, contract_type, contract_end, basic_pay, bank, next_of_kin, qualifications, iprs, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (staff_no, name, idn, (body.get("kra_pin") or "").strip().upper() or None, body.get("nssf_no") or None, body.get("sha_no") or None,
                         phone, body.get("email") or None, C.as_date(body.get("dob")), body.get("gender") or None, p["id"], p["department"], p["grade"],
                         hired, ctype, cend, basic, json.dumps(_bank(body.get("bank"))) if body.get("bank") else None,
                         json.dumps(body.get("next_of_kin")) if body.get("next_of_kin") else None,
                         json.dumps(body.get("qualifications")) if body.get("qualifications") else None, json.dumps(chk), by)).fetchone()[0]
        if body.get("vacancy_id"):
            c.execute("UPDATE hr_vacancies SET status='FILLED' WHERE id=%s AND status='OPEN'", (body["vacancy_id"],))
        if body.get("candidate_id"):
            c.execute("UPDATE hr_candidates SET stage='HIRED', employee_id=%s, updated_by=%s, updated_at=now() WHERE id=%s", (eid, by, body["candidate_id"]))
        for code, amt in (body.get("allowances") or {}).items():
            if C.d(amt) > 0:
                c.execute("""INSERT INTO pay_recurring (employee_id, code, amount, from_period, created_by) VALUES (%s,%s,%s,%s,%s)""",
                          (eid, code.upper(), C.d(amt), hired.replace(day=1), by))
        if cend:
            c.execute("""INSERT INTO hr_records (employee_id, kind, title, starts_on, ends_on, status, created_by) VALUES (%s,'CONTRACT',%s,%s,%s,'ACTIVE',%s)""",
                      (eid, f"{ctype.title()} contract", hired, cend, by))
    out = {"employee": employee(eid), "iprs": chk, "login": None}
    if body.get("create_login", True) and p.get("profile"):
        out["login"] = give_login(eid, by, uname)
    from . import leave as LV
    LV.open_employee(eid, by)
    return out


def _bank(b: dict | None) -> dict | None:
    if not b:
        return None
    out = {k: (str(b.get(k) or "").strip() or None) for k in BANK_FIELDS}
    if not out["bank"] or not out["account_no"]:
        raise HTTPException(400, "Bank details need the bank and the account number")
    return out


def give_login(eid: int, by, username: str | None = None) -> dict:
    """The system login with the position's profile; active from the hire date (the first sign-in sets the password)."""
    from ..auth import core as A
    by = C.user(by)
    e = employee(eid)
    if e["username"]:
        raise HTTPException(409, f"{e['full_name']} already signs in as {e['username']}")
    prof = (position(e["position_id"])["profile"] if e["position_id"] else None)
    if not prof:
        raise HTTPException(400, "The position has no system profile: set one on the position first")
    parts = e["full_name"].split()
    base = username or re.sub(r"[^a-z0-9]", "", (parts[0][0] + parts[-1]).lower())[:20]
    if len(base) < 3:
        base = re.sub(r"[^a-z0-9]", "", ("".join(parts)).lower())[:20] or f"staff{e['id']}"
    if len(base) < 3:
        base = f"staff{e['id']}"
    u, k = base, 1
    while db.fetch_one("SELECT 1 FROM sys_users WHERE username=%s", (u,)):
        k += 1
        u = f"{base}{k}"
    res = A.create_user({"username": u, "full_name": e["full_name"], "profile": prof, "phone": e["phone"], "staff_no": e["staff_no"],
                         "email": e["email"], "must_change": True}, by)
    db.execute("UPDATE hr_employees SET username=%s WHERE id=%s", (res["username"], e["id"]))
    if e["exit_date"]:
        _end_access(res["username"], e["exit_date"])
    if e["phone"] and res.get("temporary_password"):
        _sms(e["phone"], f"Welcome to {_company()}: sign in to the staff app as {res['username']} with the temporary password "
                         f"{res['temporary_password']} (you will choose your own).", "HR_WELCOME", by)
    return {"username": res["username"], "profile": prof, "temporary_password": res.get("temporary_password")}


def _company() -> str:
    from .. import config
    return (config.COMPANY.get("name") or "the company").rstrip(".")


def _sms(phone: str | None, text: str, kind: str, by: str) -> int | None:
    if not phone:
        return None
    from ..cis import messaging as M
    with db.connect() as c:
        return M.queue_sms(c, phone, text, None, kind, by)


def update(eid: int, body: dict, by) -> dict:
    """HR edits the record directly (not bank details: those go through a change request so a second person approves)."""
    by = C.user(by)
    e = employee(eid)
    if "bank" in body:
        raise HTTPException(400, "Bank details change through a change request that another HR officer approves")
    sets, vals = [], []
    for k in ("full_name", "phone", "email", "kra_pin", "nssf_no", "sha_no", "gender", "grade", "department", "contract_type"):
        if k in body:
            sets.append(f"{k}=%s")
            vals.append((str(body[k]).strip() or None) if body[k] is not None else None)
    for k in ("dob", "contract_end"):
        if k in body:
            sets.append(f"{k}=%s")
            vals.append(C.as_date(body[k]))
    for k in ("next_of_kin", "qualifications"):
        if k in body:
            sets.append(f"{k}=%s")
            vals.append(json.dumps(body[k]) if body[k] else None)
    if "basic_pay" in body:
        if C.d(body["basic_pay"]) <= 0:
            raise HTTPException(400, "Enter the basic pay")
        sets.append("basic_pay=%s")
        vals.append(C.d(body["basic_pay"]))
    with db.connect() as c:
        if "position" in body and body["position"] not in (None, ""):
            p = position(body["position"])
            if p["id"] != e["position_id"]:
                _free_place(c, p, e["id"])
                sets += ["position_id=%s", "department=%s", "grade=%s"]
                vals += [p["id"], p["department"], p["grade"]]
        if sets:
            c.execute(f"UPDATE hr_employees SET {', '.join(sets)} WHERE id=%s", (*vals, e["id"]))
    return employee(e["id"])


# ------------------------------------------------------------------------------------------------ change requests (self-service, HR approves)
def request_change(eid: int, body: dict, by) -> dict:
    by = C.user(by)
    e = employee(eid)
    kind = (body.get("kind") or "").upper()
    if kind == "BANK":
        after = _bank(body.get("bank") or body.get("after"))
        before = e.get("bank")
    elif kind == "DETAILS":
        after = {k: v for k, v in (body.get("after") or {}).items() if k in DETAIL_FIELDS}
        if not after:
            raise HTTPException(400, f"Change one of: {', '.join(DETAIL_FIELDS)}")
        before = {k: e.get(k) for k in after}
    else:
        raise HTTPException(400, "Kind: BANK or DETAILS")
    if db.fetch_one("SELECT no FROM hr_changes WHERE employee_id=%s AND kind=%s AND status='PENDING'", (e["id"], kind)):
        raise HTTPException(409, "A change of the same kind is already waiting for HR")
    no = C.number("HRC")
    db.execute("""INSERT INTO hr_changes (no, employee_id, kind, before, after, requested_by, note) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (no, e["id"], kind, json.dumps(before, default=str) if before else None, json.dumps(after, default=str), by, body.get("note")))
    return change(no)


def change(ref) -> dict:
    s = str(ref)
    r = db.fetch_one("""SELECT h.*, e.staff_no, e.full_name, e.phone FROM hr_changes h JOIN hr_employees e ON e.id=h.employee_id
                        WHERE """ + ("h.id=%s" if s.isdigit() else "h.no=%s"), (int(s) if s.isdigit() else s,))
    if not r:
        raise HTTPException(404, "Change request not found")
    return r


def changes(status: str = "PENDING", eid: int | None = None) -> list[dict]:
    return db.fetch_all("""SELECT h.*, e.staff_no, e.full_name FROM hr_changes h JOIN hr_employees e ON e.id=h.employee_id
                           WHERE (%s='' OR h.status=%s) AND (%s::int IS NULL OR h.employee_id=%s) ORDER BY h.requested_at DESC LIMIT 300""",
                        (status, status, eid, eid))


def approve_change(ref, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = change(ref)
    if r["status"] != "PENDING":
        raise HTTPException(409, f"The change is {r['status'].lower()}")
    e = employee(r["employee_id"])
    if e["username"] and S.same_person(e["username"], by):
        raise HTTPException(403, "These are your own details: another HR officer approves them")
    from ..crm.tickets import can
    if db.fetch_one("SELECT 1 FROM sys_users WHERE username=%s", (by,)) and not can(by, "hr", "edit"):
        raise HTTPException(403, "Changes of bank and personal details are approved by HR officers")

    def do():
        old_phone = e["phone"]
        with db.connect() as c:
            if r["kind"] == "BANK":
                c.execute("UPDATE hr_employees SET bank=%s WHERE id=%s", (json.dumps(r["after"]), e["id"]))
            else:
                for k, v in r["after"].items():
                    c.execute(f"UPDATE hr_employees SET {k}=%s WHERE id=%s", (json.dumps(v) if isinstance(v, (dict, list)) else (v or None), e["id"]))
            c.execute("UPDATE hr_changes SET status='APPROVED', decided_by=%s, decided_at=now(), note=COALESCE(%s, note) WHERE id=%s", (by, note, r["id"]))
        if r["kind"] == "BANK":
            a = str(r["after"].get("account_no") or "")
            for ph in {old_phone, (r["after"].get("phone") if isinstance(r["after"], dict) else None)} - {None}:
                _sms(ph, f"{_company()} HR: the bank account for your salary was changed to {r['after'].get('bank')} ****{a[-4:]} ({r['no']}). "
                         "If you did not ask for this, call HR at once.", "HR_BANK_CHANGE", by)
        elif "phone" in r["after"] and old_phone:
            _sms(old_phone, f"{_company()} HR: your phone number on the staff record was changed ({r['no']}). If this was not you, call HR.", "HR_DETAILS", by)
        return change(r["id"])
    return S.gated("hr_change", r["no"], by, do, note, maker=r["requested_by"], what="asked for the change")


def reject_change(ref, by, note: str) -> dict:
    by = C.user(by)
    r = change(ref)
    if r["status"] != "PENDING":
        raise HTTPException(409, f"The change is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    db.execute("UPDATE hr_changes SET status='REJECTED', decided_by=%s, decided_at=now(), note=%s WHERE id=%s", (by, note, r["id"]))
    S.reset("hr_change", r["no"], by, note)
    return change(r["id"])


# ------------------------------------------------------------------------------------------------ records: appraisals, training, discipline, contracts
def records(eid: int, kind: str = "") -> list[dict]:
    return db.fetch_all("SELECT * FROM hr_records WHERE employee_id=%s AND (%s='' OR kind=%s) ORDER BY COALESCE(starts_on, created_at::date) DESC, id DESC",
                        (eid, kind, kind))


def add_record(eid: int, body: dict, by) -> dict:
    by = C.user(by)
    e = employee(eid)
    kind = (body.get("kind") or "").upper()
    if kind not in RECORD_KINDS:
        raise HTTPException(400, f"Kind: {', '.join(RECORD_KINDS)}")
    if not (body.get("title") or "").strip():
        raise HTTPException(400, "Enter a title")
    if e["username"] and S.same_person(e["username"], by) and kind in ("APPRAISAL", "DISCIPLINE"):
        raise HTTPException(403, "Your own appraisal or disciplinary record is written by someone else")
    st, en = C.as_date(body.get("starts_on")), C.as_date(body.get("ends_on"))
    if kind == "CONTRACT":
        if not en:
            raise HTTPException(400, "A contract has an end date")
        db.execute("UPDATE hr_records SET status='RENEWED' WHERE employee_id=%s AND kind='CONTRACT' AND status='ACTIVE'", (e["id"],))
        db.execute("UPDATE hr_employees SET contract_end=%s WHERE id=%s", (en, e["id"]))
    r = db.fetch_one("""INSERT INTO hr_records (employee_id, kind, title, starts_on, ends_on, score, detail, status, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        RETURNING *""", (e["id"], kind, body["title"].strip(), st, en, body.get("score"), json.dumps(body.get("detail") or {}),
                                         body.get("status") or ("ACTIVE" if kind == "CONTRACT" else None), by))
    return r


def contracts_expiring(days: int | None = None, on: date | None = None) -> list[dict]:
    on = on or C.today()
    days = int(days if days is not None else C.setting("contract_warning_days"))
    return db.fetch_all("""SELECT id, staff_no, full_name, department, contract_type, contract_end, contract_end - %s::date days_left FROM hr_employees
                           WHERE status='ACTIVE' AND contract_end IS NOT NULL AND contract_end <= %s::date + %s ORDER BY contract_end""", (on, on, days))


# ------------------------------------------------------------------------------------------------ exits
def _end_access(username: str, exit_date: date) -> datetime:
    """The login stops working at midnight (Nairobi) at the end of the exit date."""
    at = datetime.combine(exit_date + timedelta(days=1), time(0, 0), EAT)
    db.execute("UPDATE sys_users SET expires_at=%s WHERE username=%s AND (expires_at IS NULL OR expires_at > %s)", (at, username, at))
    db.execute("UPDATE sys_sessions SET expires_at=LEAST(expires_at, %s) WHERE user_id=(SELECT id FROM sys_users WHERE username=%s) AND NOT revoked",
               (at, username))
    return at


def start_exit(eid: int, body: dict, by) -> dict:
    by = C.user(by)
    e = employee(eid)
    if e["status"] == "EXITED":
        raise HTTPException(409, f"{e['full_name']} has already left")
    on = C.as_date(body.get("exit_date"))
    reason = (body.get("reason") or "").strip()
    if not on or not reason:
        raise HTTPException(400, "Enter the exit date and the reason (resignation, retirement, end of contract, dismissal, death)")
    if on < e["hire_date"]:
        raise HTTPException(400, "The exit date is before the hire date")
    if db.fetch_one("SELECT 1 FROM hr_exits WHERE employee_id=%s AND status='OPEN'", (e["id"],)):
        raise HTTPException(409, "An exit is already open")
    with db.connect() as c:
        xid = c.execute("""INSERT INTO hr_exits (employee_id, exit_date, reason, clearance, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                        (e["id"], on, reason, json.dumps({k: None for k in CLEARANCE}), by)).fetchone()[0]
        c.execute("UPDATE hr_employees SET exit_date=%s, exit_reason=%s WHERE id=%s", (on, reason, e["id"]))
    at = _end_access(e["username"], on) if e["username"] else None
    dues = terminal_dues(e["id"], on)
    db.execute("UPDATE hr_exits SET terminal_dues=%s WHERE id=%s", (json.dumps(dues, default=str), xid))
    return {**exit_get(xid), "access_ends_at": at}


def exit_get(xid: int) -> dict:
    x = db.fetch_one("""SELECT x.*, e.staff_no, e.full_name, e.department, e.username FROM hr_exits x JOIN hr_employees e ON e.id=x.employee_id WHERE x.id=%s""",
                     (xid,))
    if not x:
        raise HTTPException(404, "Exit not found")
    x["checklist"] = [{"key": k, "label": v, "done": (x["clearance"] or {}).get(k)} for k, v in CLEARANCE.items()]
    return x


def exits(status: str = "") -> list[dict]:
    return [exit_get(r["id"]) for r in db.fetch_all("SELECT id FROM hr_exits WHERE (%s='' OR status=%s) ORDER BY exit_date DESC LIMIT 200", (status, status))]


def terminal_dues(eid: int, on: date) -> dict:
    """Days of annual leave not taken paid at basic ÷ working days a month; outstanding staff debts listed (set against the dues)."""
    from . import leave as LV
    e = employee(eid)
    bal = LV.balance(e["id"], "ANNUAL", on)
    day_rate = C.d(C.d(e["basic_pay"]) / C.d(C.setting("work_days_per_month")))
    leave_pay = C.d(day_rate * C.d(max(bal["balance"], 0)))
    debts = []
    if e["username"]:
        debts = db.fetch_all("""SELECT a.adv_no, a.kind, a.principal - a.recovered balance FROM ar_advances a JOIN ar_debtors x ON x.id=a.debtor_id
                                WHERE lower(x.staff_username)=lower(%s) AND a.status='RECOVERING'""", (e["username"],))
    return {"leave_days": bal["balance"], "day_rate": day_rate, "leave_pay": leave_pay, "debts": debts,
            "debts_total": sum((C.d(x["balance"]) for x in debts), C.d(0))}


def clear(xid: int, key: str, body: dict, by) -> dict:
    by = C.user(by)
    x = exit_get(xid)
    key = key.upper()
    if key not in CLEARANCE:
        raise HTTPException(400, f"Clearance: {', '.join(CLEARANCE)}")
    if x["status"] != "OPEN":
        raise HTTPException(409, "The exit is closed")
    if x["username"] and S.same_person(x["username"], by):
        raise HTTPException(403, "You cannot clear yourself")
    cl = dict(x["clearance"] or {})
    cl[key] = {"by": by, "at": C.now().isoformat(), "note": body.get("note")}
    db.execute("UPDATE hr_exits SET clearance=%s WHERE id=%s", (json.dumps(cl), xid))
    return exit_get(xid)


def complete_exit(xid: int, by) -> dict:
    """Every department has cleared: terminal dues go to the exit month's payroll and the record is closed on the exit date."""
    by = C.user(by)
    x = exit_get(xid)
    if x["status"] != "OPEN":
        raise HTTPException(409, "The exit is already complete")
    missing = [CLEARANCE[k].split(":")[0] for k, v in (x["clearance"] or {}).items() if not v]
    if missing:
        raise HTTPException(409, f"Waiting for clearance from: {', '.join(missing)}")
    dues = terminal_dues(x["employee_id"], x["exit_date"])
    period = x["exit_date"].replace(day=1)
    from . import payroll as PR
    PR.ensure_open(period)
    with db.connect() as c:
        if C.d(dues["leave_pay"]) > 0:
            c.execute("""INSERT INTO pay_inputs (period, employee_id, code, amount, note, source, created_by) VALUES (%s,%s,'TERMINAL',%s,%s,%s,%s)""",
                      (period, x["employee_id"], dues["leave_pay"], f"{dues['leave_days']} days of leave not taken", f"EXIT:{xid}", by))
        c.execute("UPDATE hr_exits SET status='CLEARED', terminal_dues=%s WHERE id=%s", (json.dumps(dues, default=str), xid))
        if c.execute("UPDATE hr_employees SET status='EXITED' WHERE id=%s AND exit_date < current_date RETURNING id", (x["employee_id"],)).fetchone() \
                and x["username"]:
            c.execute("UPDATE sys_users SET active=FALSE WHERE username=%s", (x["username"],))
    return exit_get(xid)


def close_leavers(on: date | None = None) -> int:
    """Daily: whoever's exit date has passed is marked as left and the login is switched off."""
    on = on or C.today()
    rows = db.fetch_all("SELECT id, username FROM hr_employees WHERE status<>'EXITED' AND exit_date IS NOT NULL AND exit_date < %s", (on,))
    for r in rows:
        db.execute("UPDATE hr_employees SET status='EXITED' WHERE id=%s", (r["id"],))
        if r["username"]:
            db.execute("UPDATE sys_users SET active=FALSE WHERE username=%s", (r["username"],))
    return len(rows)


@hub.job("people_daily", 3600, "People: leavers' access, contract expiry, monthly leave accrual")
def _daily():
    n = close_leavers()
    exp = contracts_expiring()
    if exp:
        hub.raise_alert("HR_CONTRACTS", None, "WARN", f"{len(exp)} contract(s) end within {int(C.setting('contract_warning_days'))} days: "
                        + ", ".join(f"{x['full_name']} ({x['contract_end']:%d %b})" for x in exp[:5]))
    else:
        hub.resolve_alert("HR_CONTRACTS", None, "system")
    from . import leave as LV
    m = C.today().replace(day=1)
    LV.accrue(C.add_months(m, -1), "system")
    return {"leavers": n, "contracts": len(exp)}
