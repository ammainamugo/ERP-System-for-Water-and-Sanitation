"""Payroll: earnings, benefits and deductions in the statutory order, net pay never below a third of wages, pro-rata for
joiners and leavers, a month locked once approved, and every output the month needs (payslips, bank file, P10, SHA, NSSF SF24, P9,
the GL journal by department). Rates come from rates.py (dated, approved data).

Order on each payslip
  1 earnings (basic, allowances, overtime, arrears, terminal dues) less unpaid leave = gross pay; benefits in kind add to taxable pay
  2 NSSF (tier I to the lower earnings limit, tier II to the upper), SHIF, housing levy
  3 PAYE on gross + benefits − what the law lets be deducted first (NSSF, SHIF, housing levy), less personal relief
  4 staff loans and advances (receivables), then SACCO, union, HELB and other third parties, in that order, each only as far as
    net pay stays at or above the floor (Employment Act s.19(3): deductions may not exceed two thirds of wages); a deduction that
    does not fit is cut (third parties) or left for next month (staff loans) and flagged on the slip.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..gl import posting as P
from . import common as C
from . import rates as R

ZERO = Decimal(0)
STATUTORY = ("NSSF", "SHIF", "AHL", "PAYE")


# ------------------------------------------------------------------------------------------------ elements, standing and one-month items
def elements() -> list[dict]:
    return db.fetch_all("SELECT * FROM pay_elements ORDER BY sort, code")


def element(code: str) -> dict:
    e = db.fetch_one("SELECT * FROM pay_elements WHERE code=%s", ((code or "").upper(),))
    if not e:
        raise HTTPException(400, f"No pay element {code}")
    return e


def save_element(body: dict, by) -> dict:
    C.user(by)
    code = (body.get("code") or "").strip().upper()
    kind = (body.get("kind") or "").upper()
    if not code or not (body.get("name") or "").strip() or kind not in ("EARNING", "BENEFIT", "DEDUCTION"):
        raise HTTPException(400, "Enter the code, the name and the kind (earning, benefit, deduction)")
    old = db.fetch_one("SELECT builtin FROM pay_elements WHERE code=%s", (code,))
    if old and old["builtin"] and body.get("kind") and kind != db.fetch_one("SELECT kind FROM pay_elements WHERE code=%s", (code,))["kind"]:
        raise HTTPException(409, "A built-in element keeps its kind")
    acc = body.get("account_no") or (C.setting("third_party_account") if kind == "DEDUCTION" else None)
    db.execute("""INSERT INTO pay_elements (code, name, kind, taxable, account_no, sort) VALUES (%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, taxable=EXCLUDED.taxable, account_no=EXCLUDED.account_no, sort=EXCLUDED.sort""",
               (code, body["name"].strip(), kind, bool(body.get("taxable", kind != "DEDUCTION")), acc, int(body.get("sort") or 100)))
    return element(code)


def locked(period) -> dict | None:
    return db.fetch_one("SELECT run_no, status FROM pay_runs WHERE period=%s AND status IN ('APPROVED','PAID')", (C.month1(period),))


def ensure_open(period) -> None:
    r = locked(period)
    if r:
        raise HTTPException(409, f"Payroll {r['run_no']} for {C.label(C.month1(period))} is {r['status'].lower()}: the month is locked "
                                 "(put the change in next month, as arrears)")


def recurring(eid: int) -> list[dict]:
    return db.fetch_all("""SELECT r.*, e.name, e.kind FROM pay_recurring r JOIN pay_elements e ON e.code=r.code WHERE r.employee_id=%s
                           ORDER BY r.to_period IS NOT NULL, e.sort""", (eid,))


def add_recurring(eid: int, body: dict, by) -> dict:
    by = C.user(by)
    el = element(body.get("code"))
    if el["code"] in ("BASIC", "UNPAID_LEAVE", "TERMINAL", "STAFF_LOAN"):
        raise HTTPException(400, f"{el['name']} is not a standing item (basic pay is on the staff record; loans come from receivables)")
    amt = C.d(body.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "Enter the amount")
    f = C.month1(body.get("from_period") or C.today())
    ensure_open(f)
    t = C.month1(body["to_period"]) if body.get("to_period") else None
    return db.fetch_one("""INSERT INTO pay_recurring (employee_id, code, amount, from_period, to_period, reference, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)
                           RETURNING *""", (eid, el["code"], amt, f, t, body.get("reference"), by))


def end_recurring(rid: int, body: dict, by) -> dict:
    C.user(by)
    r = db.fetch_one("SELECT * FROM pay_recurring WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Not found")
    last = C.month1(body.get("to_period") or C.today())
    if last < r["from_period"]:
        last = r["from_period"]
    ensure_open(C.add_months(last, 1))
    return db.fetch_one("UPDATE pay_recurring SET to_period=%s WHERE id=%s RETURNING *", (last, rid))


def inputs(period, eid: int | None = None) -> list[dict]:
    return db.fetch_all("""SELECT i.*, e.name, e.kind, x.staff_no, x.full_name FROM pay_inputs i JOIN pay_elements e ON e.code=i.code
                           JOIN hr_employees x ON x.id=i.employee_id WHERE i.period=%s AND (%s::int IS NULL OR i.employee_id=%s) ORDER BY x.full_name, e.sort""",
                        (C.month1(period), eid, eid))


def add_input(body: dict, by) -> dict:
    by = C.user(by)
    m = C.month1(body.get("period"))
    ensure_open(m)
    el = element(body.get("code"))
    if el["code"] in ("BASIC", "STAFF_LOAN"):
        raise HTTPException(400, f"{el['name']} is not entered by hand")
    amt = C.d(body.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "Enter the amount")
    from . import hr as H
    e = H.employee(body.get("employee"))
    return db.fetch_one("""INSERT INTO pay_inputs (period, employee_id, code, amount, note, source, created_by) VALUES (%s,%s,%s,%s,%s,'typed',%s) RETURNING *""",
                        (m, e["id"], el["code"], amt, body.get("note"), by))


def delete_input(iid: int, by) -> dict:
    C.user(by)
    r = db.fetch_one("SELECT * FROM pay_inputs WHERE id=%s", (iid,))
    if not r:
        raise HTTPException(404, "Not found")
    ensure_open(r["period"])
    if r["source"] and r["source"] != "typed":
        raise HTTPException(409, f"This comes from {r['source']}: change it there")
    db.execute("DELETE FROM pay_inputs WHERE id=%s", (iid,))
    return {"deleted": iid}


# ------------------------------------------------------------------------------------------------ the arithmetic
def _bands(taxable: Decimal, bands: list) -> Decimal:
    tax, left = ZERO, max(taxable, ZERO)
    for width, rate in bands:
        part = left if width is None else min(left, Decimal(str(width)))
        tax += part * Decimal(str(rate))
        left -= part
        if left <= 0:
            break
    return tax


def statutory(gross: Decimal, benefits: Decimal, rates: dict, untaxed: Decimal = ZERO) -> dict:
    """One month's statutory figures under one set of rates (unrounded)."""
    g = max(gross, ZERO)
    n = rates["NSSF"]
    rate, lel, uel = Decimal(str(n["rate"])), Decimal(str(n["lel"])), Decimal(str(n["uel"]))
    t1 = min(g, lel) * rate
    t2 = max(ZERO, min(g, uel) - lel) * rate
    s = rates["SHIF"]
    shif = max(g * Decimal(str(s["rate"])), Decimal(str(s.get("min") or 0))) if g > 0 else ZERO
    a = rates["AHL"]
    ahl, ahl_er = g * Decimal(str(a["employee"])), g * Decimal(str(a["employer"]))
    ded = {"NSSF": t1 + t2, "SHIF": shif, "AHL": ahl}
    taxable = g - untaxed + benefits - sum((ded[k] for k in rates["PAYE_BANDS"].get("deduct") or []), ZERO)
    taxable = max(taxable, ZERO)
    tax = _bands(taxable, rates["PAYE_BANDS"]["bands"])
    relief = min(tax, Decimal(str(rates["PERSONAL_RELIEF"]["amount"])))
    return {"nssf_t1": t1, "nssf_t2": t2, "nssf": t1 + t2, "nssf_er": t1 + t2, "shif": shif, "ahl": ahl, "ahl_er": ahl_er, "taxable": taxable,
            "tax": tax, "relief": relief, "paye": tax - relief, "nita": Decimal(str(rates["NITA"]["per_employee"])) if g > 0 else ZERO}


def golden(gross, benefits=0, on: date | None = None) -> dict:
    """The statutory figures for a gross pay on a day (the KRA examples; the calculator on the screen)."""
    st = statutory(C.d(gross), C.d(benefits), R.on(on or C.today()))
    return {k: C.d(v) for k, v in st.items()}


def _employed(e: dict, m0: date, m1: date) -> int:
    s = max(e["hire_date"], m0)
    f = min(e["exit_date"] or m1, m1)
    return max(0, (f - s).days + 1)


def compute(e: dict, m0: date, segs: list, loans: list[dict]) -> dict:
    m1 = C.month_end(m0)
    dim = C.days_in(m0)
    days = _employed(e, m0, m1)
    f = Decimal(days) / Decimal(dim)
    lines, flags = [], []
    els = {x["code"]: x for x in elements()}

    def add(code, amount, kind=None, note=None):
        amount = C.d(amount)
        if amount:
            el = els.get(code) or {"name": code, "kind": kind}
            lines.append({"code": code, "name": el["name"], "kind": kind or el["kind"], "amount": amount, **({"note": note} if note else {})})
    add("BASIC", Decimal(str(e["basic_pay"])) * f, note=None if days == dim else f"{days} of {dim} days")
    vol = []
    for r in db.fetch_all("""SELECT r.code, r.amount, el.kind FROM pay_recurring r JOIN pay_elements el ON el.code=r.code
                             WHERE r.employee_id=%s AND r.from_period <= %s AND (r.to_period IS NULL OR r.to_period >= %s) ORDER BY el.sort""",
                          (e["id"], m0, m0)):
        if r["kind"] == "DEDUCTION":
            vol.append({"code": r["code"], "amount": C.d(r["amount"])})
        else:
            add(r["code"], Decimal(str(r["amount"])) * f)
    for r in db.fetch_all("""SELECT i.code, sum(i.amount) amount, el.kind FROM pay_inputs i JOIN pay_elements el ON el.code=i.code
                             WHERE i.employee_id=%s AND i.period=%s GROUP BY i.code, el.kind, el.sort ORDER BY el.sort""", (e["id"], m0)):
        if r["code"] == "UNPAID_LEAVE":
            add("UNPAID_LEAVE", -Decimal(str(r["amount"])), "EARNING")
        elif r["kind"] == "DEDUCTION":
            vol.append({"code": r["code"], "amount": C.d(r["amount"])})
        else:
            add(r["code"], r["amount"])
    gross = sum((l["amount"] for l in lines if l["kind"] == "EARNING"), ZERO)
    untaxed = sum((l["amount"] for l in lines if l["kind"] == "EARNING" and not els.get(l["code"], {}).get("taxable", True)), ZERO)
    benefits = sum((l["amount"] for l in lines if l["kind"] == "BENEFIT"), ZERO)
    if gross < 0:
        gross = ZERO
    acc = {}
    for s0, s1, rates in segs:
        w = Decimal((s1 - s0).days + 1) / Decimal(dim)
        st = statutory(gross, benefits, rates, untaxed)
        for k, v in st.items():
            acc[k] = acc.get(k, ZERO) + v * w
    st = {k: C.d(v) for k, v in acc.items()}
    st["nssf"] = st["nssf_t1"] + st["nssf_t2"]
    st["nssf_er"] = st["nssf"]
    st["paye"] = max(st["tax"] - st["relief"], ZERO)
    for code, name, amt in (("NSSF", "NSSF (tier I + II)", st["nssf"]), ("SHIF", "SHIF", st["shif"]), ("AHL", "Housing levy", st["ahl"]), ("PAYE", "PAYE", st["paye"])):
        if amt:
            lines.append({"code": code, "name": name, "kind": "STATUTORY", "amount": amt, **({"tier1": st["nssf_t1"]} if code == "NSSF" else {})})
    for code, name, amt in (("NSSF_ER", "NSSF (employer)", st["nssf_er"]), ("AHL_ER", "Housing levy (employer)", st["ahl_er"]), ("NITA", "NITA (employer)", st["nita"])):
        if amt:
            lines.append({"code": code, "name": name, "kind": "EMPLOYER", "amount": amt})
    floor = C.d(gross * Decimal(str(C.setting("net_floor_fraction"))))
    net = gross - st["nssf"] - st["shif"] - st["ahl"] - st["paye"]
    if net < floor:
        flags.append({"code": "BELOW_FLOOR", "text": f"Statutory deductions alone leave KES {net:,.2f}, below a third of pay (KES {floor:,.2f})", "blocks": True})
    taken_loans, other = [], ZERO
    for ln in loans:
        if net - ln["amount"] >= floor:
            net -= ln["amount"]
            other += ln["amount"]
            taken_loans.append(ln["advance_id"])
            lines.append({"code": "STAFF_LOAN", "name": f"Staff {ln['kind'].lower()} {ln['adv_no']}", "kind": "DEDUCTION", "amount": C.d(ln["amount"]),
                          "advance_id": ln["advance_id"]})
        else:
            flags.append({"code": "LOAN_DEFERRED", "text": f"{ln['adv_no']} (KES {ln['amount']:,.2f}) left for next month: net pay would fall below a third"})
    for v in sorted(vol, key=lambda x: els.get(x["code"], {}).get("sort", 100)):
        amt = v["amount"]
        room = max(net - floor, ZERO)
        if amt > room:
            flags.append({"code": "DEDUCTION_CUT", "text": f"{els[v['code']]['name']} cut from KES {amt:,.2f} to KES {room:,.2f} to keep a third of pay"})
            amt = room
        if amt > 0:
            net -= amt
            other += amt
            lines.append({"code": v["code"], "name": els[v["code"]]["name"], "kind": "DEDUCTION", "amount": C.d(amt)})
    for k, txt in (("kra_pin", "No KRA PIN"), ("sha_no", "No SHA number"), ("nssf_no", "No NSSF number")):
        if not e.get(k):
            flags.append({"code": "NO_" + k.upper(), "text": txt})
    if not (e.get("bank") or {}).get("account_no"):
        flags.append({"code": "NO_BANK", "text": "No bank account"})
    return {"employee_id": e["id"], "days": days, "lines": lines, "gross": C.d(gross), "pensionable": C.d(gross), "nssf": st["nssf"], "nssf_er": st["nssf_er"],
            "shif": st["shif"], "ahl": st["ahl"], "ahl_er": st["ahl_er"], "taxable": st["taxable"], "tax": st["tax"], "relief": st["relief"], "paye": st["paye"],
            "other_deductions": C.d(other), "net": C.d(net), "flags": flags, "nita": st["nita"], "loans": taken_loans}


# ------------------------------------------------------------------------------------------------ runs
def _json(x) -> str:
    return json.dumps(x, default=lambda v: float(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else str(v))


def runs() -> list[dict]:
    return db.fetch_all("SELECT * FROM pay_runs ORDER BY period DESC, id DESC LIMIT 120")


def run(rid) -> dict:
    s = str(rid)
    r = db.fetch_one("SELECT * FROM pay_runs WHERE " + ("id=%s" if s.isdigit() else "run_no=%s"), (int(s) if s.isdigit() else s,))
    if not r:
        raise HTTPException(404, "Payroll run not found")
    r["slips"] = db.fetch_all("""SELECT s.*, e.staff_no, e.full_name, e.department, e.kra_pin, e.sha_no, e.nssf_no, e.id_no FROM pay_slips s
                                 JOIN hr_employees e ON e.id=s.employee_id WHERE s.run_id=%s ORDER BY e.department NULLS LAST, e.full_name""", (r["id"],))
    tot = {k: sum((C.d(s[k]) for s in r["slips"]), ZERO) for k in ("gross", "nssf", "nssf_er", "shif", "ahl", "ahl_er", "paye", "other_deductions", "net")}
    tot["nita"] = sum((C.d(l["amount"]) for s in r["slips"] for l in s["lines"] if l["code"] == "NITA"), ZERO)
    r["totals"] = tot
    r["blocking"] = [{"staff_no": s["staff_no"], "name": s["full_name"], "text": f["text"]} for s in r["slips"] for f in s["flags"] if f.get("blocks")]
    return r


def for_period(period) -> dict | None:
    r = db.fetch_one("SELECT id FROM pay_runs WHERE period=%s AND status IN ('DRAFT','APPROVED','PAID')", (C.month1(period),))
    return run(r["id"]) if r else None


def prepare(period, by) -> dict:
    """Work out the month (again, while it is a draft): every serving member of staff, with the rates in force on each day of the month."""
    by = C.user(by)
    m0 = C.month1(period)
    m1 = C.month_end(m0)
    ensure_open(m0)
    segs = R.segments(m0)
    from ..receivables import advances as ADV
    loans = {}
    for x in ADV.deductions(m0):
        loans.setdefault((x["staff_username"] or "").lower(), []).append(x)
    staff = db.fetch_all("""SELECT * FROM hr_employees WHERE hire_date <= %s AND (exit_date IS NULL OR exit_date >= %s) AND status<>'SUSPENDED'
                            ORDER BY staff_no""", (m1, m0))
    if not staff:
        raise HTTPException(409, f"Nobody is on the payroll for {C.label(m0)}")
    slips = [compute(e, m0, segs, loans.get((e["username"] or "").lower(), [])) for e in staff]
    rates_used = [{"from": s0, "to": s1, "rates": {k: {kk: vv for kk, vv in v.items()} for k, v in r.items()}} for s0, s1, r in segs]
    with db.connect() as c:
        old = c.execute("SELECT id, run_no FROM pay_runs WHERE period=%s AND status='DRAFT' FOR UPDATE", (m0,)).fetchone()
        if old:
            c.execute("DELETE FROM pay_slips WHERE run_id=%s", (old[0],))
            rid, no = old
        else:
            no = f"PAY-{m0:%Y-%m}"
            n = c.execute("SELECT count(*) FROM pay_runs WHERE run_no LIKE %s", (no + "%",)).fetchone()[0]
            no = no if not n else f"{no}-{n + 1}"
            rid = c.execute("INSERT INTO pay_runs (run_no, period, prepared_by) VALUES (%s,%s,%s) RETURNING id", (no, m0, by)).fetchone()[0]
        for s in slips:
            c.execute("""INSERT INTO pay_slips (run_id, employee_id, days, lines, gross, pensionable, nssf, nssf_er, shif, ahl, ahl_er, taxable, tax, relief, paye,
                                                other_deductions, net, flags) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (rid, s["employee_id"], s["days"], _json(s["lines"]), s["gross"], s["pensionable"], s["nssf"], s["nssf_er"], s["shif"], s["ahl"],
                       s["ahl_er"], s["taxable"], s["tax"], s["relief"], s["paye"], s["other_deductions"], s["net"], _json(s["flags"])))
        c.execute("""UPDATE pay_runs SET employees=%s, gross=%s, net=%s, rates=%s, flags=%s, prepared_by=%s, prepared_at=now(), approved_by=NULL, approved_at=NULL
                     WHERE id=%s""", (len(slips), sum(s["gross"] for s in slips), sum(s["net"] for s in slips), _json(rates_used),
                                      _json({"blocking": sum(1 for s in slips for f in s["flags"] if f.get("blocks")),
                                             "warnings": sum(1 for s in slips for f in s["flags"] if not f.get("blocks"))}), by, rid))
    S.reset("payroll", no, by, "prepared again")
    return run(rid)


def journal(r: dict) -> list[dict]:
    """The posting: pay and the employer's costs by department; what is owed to KRA, the agencies, third parties and the staff."""
    cfg = C.settings()
    lines, by_dept = [], {}
    third = {}
    for s in r["slips"]:
        dp = s["department"] or None
        x = by_dept.setdefault(dp, {"gross": ZERO, "nssf_er": ZERO, "levies": ZERO})
        x["gross"] += C.d(s["gross"])
        x["nssf_er"] += C.d(s["nssf_er"])
        x["levies"] += C.d(s["ahl_er"]) + sum((C.d(l["amount"]) for l in s["lines"] if l["code"] == "NITA"), ZERO)
        for l in s["lines"]:
            if l["kind"] == "DEDUCTION" and l["code"] != "STAFF_LOAN":
                acc = (db.fetch_one("SELECT account_no FROM pay_elements WHERE code=%s", (l["code"],)) or {}).get("account_no") or cfg["third_party_account"]
                third[acc] = third.get(acc, ZERO) + C.d(l["amount"])
    for dp, x in sorted(by_dept.items(), key=lambda k: k[0] or ""):
        dim = {"department": dp} if dp else {}
        for acc, amt, memo in ((cfg["salary_account"], x["gross"], "gross pay"), (cfg["employer_nssf_account"], x["nssf_er"], "employer NSSF"),
                               (cfg["employer_levies_account"], x["levies"], "employer housing levy and NITA")):
            if amt:
                lines.append({"account_no": acc, "debit": amt, "credit": 0, "memo": f"{r['run_no']} {memo}" + (f" ({dp})" if dp else ""), **dim})
    t = r["totals"]
    loans = sum((C.d(l["amount"]) for s in r["slips"] for l in s["lines"] if l["code"] == "STAFF_LOAN"), ZERO)
    for acc, amt, memo in ((cfg["paye_account"], t["paye"], "PAYE"),
                           (cfg["statutory_account"], t["nssf"] + t["nssf_er"] + t["shif"] + t["ahl"] + t["ahl_er"] + t["nita"], "NSSF, SHIF, housing levy, NITA"),
                           (cfg["net_pay_account"], t["net"] + loans, "net pay (and staff loans recovered)")):
        if amt:
            lines.append({"account_no": acc, "debit": 0, "credit": amt, "memo": f"{r['run_no']} {memo}"})
    for acc, amt in third.items():
        lines.append({"account_no": acc, "debit": 0, "credit": amt, "memo": f"{r['run_no']} third-party deductions"})
    return lines


def approve(rid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = run(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, f"The payroll is {r['status'].lower()}")
    if r["blocking"]:
        raise HTTPException(409, {"message": "These slips must be put right first", "slips": r["blocking"]})

    def do():
        x = run(r["id"])
        m1 = C.month_end(x["period"])
        p = P.post_event(C.SOURCE, x["run_no"], 1, "PAYROLL", m1, journal(x), by, description=f"Payroll {C.label(x['period'])}", posting_date=m1)
        taken = [l["advance_id"] for s in x["slips"] for l in s["lines"] if l.get("advance_id")]
        if taken:
            from ..receivables import advances as ADV
            ADV.payroll(x["period"], by, only=taken)
        db.execute("UPDATE pay_runs SET status='APPROVED', approved_by=%s, approved_at=now(), posting_id=%s WHERE id=%s", (by, p["id"], x["id"]))
        return run(x["id"])
    return S.gated("payroll", r["run_no"], by, do, note, maker=r["prepared_by"], what="prepared the payroll", amount=r["totals"]["gross"])


def cancel(rid, by, note: str) -> dict:
    by = C.user(by)
    r = run(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, "Only a draft is cancelled; an approved payroll is corrected in the next month")
    db.execute("UPDATE pay_runs SET status='CANCELLED' WHERE id=%s", (r["id"],))
    S.reset("payroll", r["run_no"], by, note or "cancelled")
    return run(r["id"])


def pay(rid, body: dict, by) -> dict:
    """The bank has paid the salaries (the bank file was sent): net pay leaves the bank account."""
    by = C.user(by)
    r = run(rid)
    if r["status"] != "APPROVED":
        raise HTTPException(409, "Only an approved payroll is paid")
    from ..cash import accounts as CA
    from ..cash import book as CB
    acc = CA.get(int(body.get("cash_account_id") or 0))
    on = C.as_date(body.get("pay_date"), C.today())
    ref = (body.get("ref") or "").strip() or r["run_no"]
    net = r["totals"]["net"]
    p = P.post_event(C.SOURCE, f"{r['run_no']}/PAID", 1, "PAYROLL_PAID", on,
                     [{"account_no": C.setting("net_pay_account"), "debit": net, "credit": 0, "memo": f"{r['run_no']} net pay"},
                      {"account_no": acc["gl_account_no"], "debit": 0, "credit": net, "memo": f"{r['run_no']} salaries ({ref})"}],
                     by, description=f"Salaries {C.label(r['period'])} paid", posting_date=on)
    CB.insert(acc["id"], on, -net, "PAYMENT", "PAYROLL", r["run_no"], by, ref=ref[:60], description=f"Salaries {C.label(r['period'])}",
              counterparty="Staff", gl_account_no=C.setting("net_pay_account"), posting_id=p["id"])
    db.execute("UPDATE pay_runs SET status='PAID', paid_posting=%s WHERE id=%s", (p["id"], r["id"]))
    return run(r["id"])


def statutory_totals(period) -> dict | None:
    """What the tax module files for the month (PAYE, SHIF, housing levy, NSSF, NITA), from the approved payroll."""
    r = db.fetch_one("SELECT id FROM pay_runs WHERE period=%s AND status IN ('APPROVED','PAID')", (C.month1(period),))
    if not r:
        return None
    t = run(r["id"])["totals"]
    return {"run_no": run(r["id"])["run_no"], "PAYE": t["paye"], "SHIF": t["shif"], "AHL": t["ahl"] + t["ahl_er"], "NSSF": t["nssf"] + t["nssf_er"], "NITA": t["nita"]}


# ------------------------------------------------------------------------------------------------ payslips
def slip(sid: int) -> dict:
    s = db.fetch_one("""SELECT s.*, r.run_no, r.period, r.status run_status, r.released_at, e.staff_no, e.full_name, e.department, e.kra_pin, e.username, e.email,
                               e.phone, e.bank, p.title position_title FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id JOIN hr_employees e ON e.id=s.employee_id
                        LEFT JOIN hr_positions p ON p.id=e.position_id WHERE s.id=%s""", (sid,))
    if not s:
        raise HTTPException(404, "Payslip not found")
    return s


def my_slips(username: str) -> list[dict]:
    return db.fetch_all("""SELECT s.id, r.period, r.run_no, s.gross, s.net, s.paye FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id JOIN hr_employees e ON e.id=s.employee_id
                           WHERE lower(e.username)=lower(%s) AND r.status IN ('APPROVED','PAID') AND r.released_at IS NOT NULL ORDER BY r.period DESC""", (username,))


def slip_pdf(sid: int) -> bytes:
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from .. import config
    s = slip(sid)
    buf = io.BytesIO()
    pg = canvas.Canvas(buf, pagesize=A5)
    w, h = A5
    y = h - 15 * mm
    pg.setFont("Helvetica-Bold", 11)
    pg.drawString(12 * mm, y, (config.COMPANY.get("name") or "").rstrip("."))
    y -= 6 * mm
    pg.setFont("Helvetica-Bold", 10)
    pg.drawString(12 * mm, y, f"Payslip — {C.label(s['period'])}")
    pg.setFont("Helvetica", 8)
    y -= 6 * mm
    for t in (f"{s['full_name']}   ·   {s['staff_no']}   ·   {s['position_title'] or ''}", f"Department: {s['department'] or '—'}   ·   KRA PIN: {s['kra_pin'] or '—'}",
              f"Days paid: {s['days']}   ·   Payroll {s['run_no']}"):
        pg.drawString(12 * mm, y, t)
        y -= 4.5 * mm
    y -= 2 * mm

    def row(label, amt, bold=False):
        nonlocal y
        pg.setFont("Helvetica-Bold" if bold else "Helvetica", 8.5)
        pg.drawString(14 * mm, y, label[:60])
        pg.drawRightString(w - 14 * mm, y, f"{C.d(amt):,.2f}")
        y -= 4.6 * mm
    for title, kinds in (("Earnings", ("EARNING",)), ("Benefits (taxable, not paid in cash)", ("BENEFIT",)), ("Statutory deductions", ("STATUTORY",)),
                         ("Other deductions", ("DEDUCTION",))):
        ls = [l for l in s["lines"] if l["kind"] in kinds]
        if not ls:
            continue
        pg.setFont("Helvetica-Bold", 9)
        pg.drawString(12 * mm, y, title)
        y -= 5 * mm
        for l in ls:
            row(l["name"] + (f"  ({l['note']})" if l.get("note") else ""), l["amount"])
        if kinds == ("EARNING",):
            row("Gross pay", s["gross"], True)
        y -= 1.5 * mm
    row(f"Taxable pay KES {C.d(s['taxable']):,.2f}; tax {C.d(s['tax']):,.2f} less relief {C.d(s['relief']):,.2f}", s["paye"])
    y -= 2 * mm
    pg.line(12 * mm, y + 3 * mm, w - 12 * mm, y + 3 * mm)
    row("NET PAY", s["net"], True)
    b = s["bank"] or {}
    if b.get("account_no"):
        pg.setFont("Helvetica", 7.5)
        pg.drawString(12 * mm, y, f"Paid to {b.get('bank')} ****{str(b['account_no'])[-4:]}")
        y -= 4 * mm
    pg.setFont("Helvetica", 7)
    emp = [l for l in s["lines"] if l["kind"] == "EMPLOYER"]
    if emp:
        pg.drawString(12 * mm, y, "Paid by the employer on top: " + ", ".join(f"{l['name']} {C.d(l['amount']):,.2f}" for l in emp))
        y -= 4 * mm
    for f in s["flags"]:
        pg.drawString(12 * mm, y, "Note: " + f["text"][:110])
        y -= 3.8 * mm
    pg.showPage()
    pg.save()
    return buf.getvalue()


def release(rid, by) -> dict:
    """Payslips to the staff app (and by email where we have one); an SMS says they are there. Once per payroll."""
    by = C.user(by)
    r = run(rid)
    if r["status"] not in ("APPROVED", "PAID"):
        raise HTTPException(409, "Payslips go out once the payroll is approved")
    if r["released_at"]:
        raise HTTPException(409, "The payslips have already gone out")
    from ..hub import email as mail
    from . import hr as H
    sent = 0
    for s in r["slips"]:
        x = slip(s["id"])
        doc = dms.add(slip_pdf(s["id"]), f"payslip-{x['staff_no']}-{r['period']:%Y-%m}.pdf", "PAYSLIP", by, title=f"Payslip {C.label(r['period'])} {x['full_name']}",
                      links=[("EMPLOYEE", x["staff_no"])], doc_date=C.month_end(r["period"]))
        if x["email"]:
            mail.queue(x["email"], f"Your payslip for {C.label(r['period'])}", f"Dear {x['full_name'].split()[0]},\n\nYour payslip for {C.label(r['period'])} "
                       f"is attached. Net pay KES {C.d(x['net']):,.2f}.\n\nHR", [{"dms_id": doc["id"], "name": f"payslip-{r['period']:%Y-%m}.pdf"}],
                       key=f"payslip:{r['run_no']}:{x['staff_no']}", ref_kind="PAYSLIP", ref=x["staff_no"], by=by)
        H._sms(x["phone"], f"Your payslip for {C.label(r['period'])} is in the staff app (Me → Payslips).", "PAYSLIP", by)
        sent += 1
    db.execute("UPDATE pay_runs SET released_at=now() WHERE id=%s", (r["id"],))
    return {**run(r["id"]), "released": sent}


# ------------------------------------------------------------------------------------------------ files
def _csv(header: list[str], rows: list[list]) -> str:
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(header)
    for r in rows:
        w.writerow([f"{v:.2f}" if isinstance(v, Decimal) else ("" if v is None else v) for v in r])
    return b.getvalue()


def _approved(period) -> dict:
    r = db.fetch_one("SELECT id FROM pay_runs WHERE period=%s AND status IN ('APPROVED','PAID')", (C.month1(period),))
    if not r:
        raise HTTPException(409, f"No approved payroll for {C.label(C.month1(period))}")
    return run(r["id"])


def _el(s: dict, *codes) -> Decimal:
    return sum((C.d(l["amount"]) for l in s["lines"] if l["code"] in codes), ZERO)


def bank_file(period) -> str:
    r = _approved(period)
    bad = [f"{s['full_name']} ({s['staff_no']})" for s in r["slips"] if C.d(s["net"]) > 0 and
           not (db.fetch_one("SELECT bank FROM hr_employees WHERE id=%s", (s["employee_id"],))["bank"] or {}).get("account_no")]
    if bad:
        raise HTTPException(409, {"message": "No bank account for: " + ", ".join(bad), "staff": bad})
    rows = []
    for s in r["slips"]:
        b = db.fetch_one("SELECT bank FROM hr_employees WHERE id=%s", (s["employee_id"],))["bank"]
        if C.d(s["net"]) > 0:
            rows.append([s["staff_no"], b.get("account_name") or s["full_name"], b.get("bank"), b.get("bank_code"), b.get("branch"), b.get("account_no"),
                         C.d(s["net"]), f"SALARY {r['period']:%b %Y}".upper()])
    return _csv(["Staff no", "Account name", "Bank", "Bank code", "Branch", "Account no", "Amount", "Narration"], rows)


def p10(period) -> str:
    r = _approved(period)
    rows = [[s["kra_pin"], s["full_name"], "Resident", "Primary Employee", _el(s, "BASIC"), _el(s, "HOUSE"), _el(s, "COMMUTER"), _el(s, "OVERTIME"),
             _el(s, "ACTING", "ARREARS", "TERMINAL", *[e["code"] for e in elements() if e["kind"] == "EARNING" and not e["builtin"]]) + _el(s, "UNPAID_LEAVE"),
             C.d(s["gross"]), _el(s, "BIK"), C.d(s["nssf"]), C.d(s["shif"]), C.d(s["ahl"]), C.d(s["taxable"]), C.d(s["tax"]), C.d(s["relief"]), C.d(s["paye"])]
            for s in r["slips"]]
    return _csv(["PIN of employee", "Name of employee", "Residential status", "Type of employee", "Basic salary", "Housing allowance", "Transport allowance",
                 "Overtime allowance", "Other allowances", "Total cash pay", "Value of non-cash benefits", "Actual contribution (NSSF)", "SHIF deduction",
                 "Affordable housing levy", "Taxable pay", "Tax payable", "Monthly personal relief", "PAYE tax"], rows)


def sha_file(period) -> str:
    """The SHIF return: every member of staff with an SHA number; anyone without one stops the file (named), so nobody is left out."""
    r = _approved(period)
    missing = [f"{s['full_name']} ({s['staff_no']})" for s in r["slips"] if C.d(s["shif"]) > 0 and not s["sha_no"]]
    if missing:
        raise HTTPException(409, {"message": "No SHA number for: " + ", ".join(missing) + ". Add them to the staff records, then make the file again.",
                                  "staff": missing})
    rows = []
    for s in r["slips"]:
        if C.d(s["shif"]) > 0:
            parts = s["full_name"].split()
            rows.append([s["staff_no"], parts[0], " ".join(parts[1:]), s["id_no"], s["kra_pin"], s["sha_no"], C.d(s["gross"]), C.d(s["shif"])])
    return _csv(["Payroll number", "First name", "Last name", "ID number", "KRA PIN", "SHA number", "Gross pay", "SHIF amount"], rows)


def nssf_file(period) -> str:
    """SF24: each member's NSSF tiers, the employee's share and the employer's."""
    r = _approved(period)
    rows = []
    for s in r["slips"]:
        parts = s["full_name"].split()
        t1 = C.d(next((l.get("tier1") or 0 for l in s["lines"] if l["code"] == "NSSF"), 0))
        rows.append([s["staff_no"], parts[-1], " ".join(parts[:-1]), s["id_no"], s["kra_pin"], s["nssf_no"], C.d(s["gross"]), t1, C.d(s["nssf"]) - t1,
                     C.d(s["nssf"]), C.d(s["nssf_er"]), C.d(s["nssf"]) + C.d(s["nssf_er"])])
    return _csv(["Payroll number", "Surname", "Other names", "ID number", "KRA PIN", "NSSF number", "Gross pay", "Tier I (employee)", "Tier II (employee)",
                 "Employee total", "Employer total", "Total"], rows)


def p9(eid: int, year: int) -> dict:
    rows = db.fetch_all("""SELECT r.period, s.* FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id WHERE s.employee_id=%s AND r.status IN ('APPROVED','PAID')
                           AND r.period BETWEEN %s AND %s ORDER BY r.period""", (eid, date(year, 1, 1), date(year, 12, 1)))
    months = [{"month": x["period"], "basic": _el(x, "BASIC"), "benefits": _el(x, "BIK"), "gross": C.d(x["gross"]), "nssf": C.d(x["nssf"]),
               "shif": C.d(x["shif"]), "ahl": C.d(x["ahl"]), "taxable": C.d(x["taxable"]), "tax": C.d(x["tax"]), "relief": C.d(x["relief"]), "paye": C.d(x["paye"])}
              for x in rows]
    tot = {k: sum((m[k] for m in months), ZERO) for k in ("basic", "benefits", "gross", "nssf", "shif", "ahl", "taxable", "tax", "relief", "paye")}
    return {"year": year, "months": months, "totals": tot}


def p9_csv(eid: int, year: int) -> str:
    p = p9(eid, year)
    return _csv(["Month", "Basic salary", "Benefits non-cash", "Gross pay", "Defined contribution (NSSF)", "SHIF", "Housing levy", "Chargeable pay",
                 "Tax charged", "Personal relief", "PAYE tax"],
                [[f"{m['month']:%B}", m["basic"], m["benefits"], m["gross"], m["nssf"], m["shif"], m["ahl"], m["taxable"], m["tax"], m["relief"], m["paye"]]
                 for m in p["months"]] + [["Total", *[p["totals"][k] for k in ("basic", "benefits", "gross", "nssf", "shif", "ahl", "taxable", "tax", "relief", "paye")]]])


# ------------------------------------------------------------------------------------------------ the parallel run (Business Central)
BC_CODES = ("BASIC", "GROSS", "NSSF", "SHIF", "AHL", "TAXABLE", "PAYE", "NET")


def import_bc(period, text: str, by) -> dict:
    """Business Central's results for the month: CSV with staff_no, code, amount (one row per element), or wide (staff_no then one column per code)."""
    by = C.user(by)
    m0 = C.month1(period)
    rd = list(csv.reader(io.StringIO(text.strip())))
    if not rd:
        raise HTTPException(400, "The file is empty")
    head = [h.strip().upper().replace(" ", "_") for h in rd[0]]
    rows = []
    if head[:3] == ["STAFF_NO", "CODE", "AMOUNT"]:
        rows = [(r[0].strip().upper(), r[1].strip().upper(), r[2]) for r in rd[1:] if len(r) >= 3 and r[0].strip()]
    elif head and head[0] == "STAFF_NO":
        for r in rd[1:]:
            for i, h in enumerate(head[1:], 1):
                if i < len(r) and r[i].strip() != "":
                    rows.append((r[0].strip().upper(), h, r[i]))
    else:
        raise HTTPException(400, "Columns: staff_no, code, amount — or staff_no followed by one column per element")
    batch = f"BC-{m0:%Y%m}-{C.now():%H%M%S}"
    with db.connect() as c:
        c.execute("DELETE FROM pay_bc_results WHERE period=%s", (m0,))
        for sn, code, amt in rows:
            c.execute("""INSERT INTO pay_bc_results (period, staff_no, code, amount, batch, imported_by) VALUES (%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (period, staff_no, code) DO UPDATE SET amount=EXCLUDED.amount""", (m0, sn, code, C.d(str(amt).replace(",", "")), batch, by))
    return {"period": m0, "rows": len(rows), "batch": batch}


def ours(s: dict) -> dict:
    out = {l["code"]: C.d(l["amount"]) for l in s["lines"] if l["kind"] in ("EARNING", "BENEFIT")}
    out.update({"GROSS": C.d(s["gross"]), "NSSF": C.d(s["nssf"]), "SHIF": C.d(s["shif"]), "AHL": C.d(s["ahl"]), "TAXABLE": C.d(s["taxable"]),
                "PAYE": C.d(s["paye"]), "NET": C.d(s["net"])})
    return out


def compare(period) -> dict:
    """Differences per employee per element between this system's payroll and Business Central's, for the month."""
    m0 = C.month1(period)
    r = for_period(m0)
    if not r:
        raise HTTPException(409, f"Prepare the payroll for {C.label(m0)} first")
    bc = {}
    for x in db.fetch_all("SELECT staff_no, code, amount FROM pay_bc_results WHERE period=%s", (m0,)):
        bc.setdefault(x["staff_no"], {})[x["code"]] = C.d(x["amount"])
    if not bc:
        raise HTTPException(409, f"Import Business Central's payroll for {C.label(m0)} first")
    diffs, matched = [], 0
    seen = set()
    for s in r["slips"]:
        sn = s["staff_no"].upper()
        seen.add(sn)
        mine, theirs = ours(s), bc.get(sn)
        if theirs is None:
            diffs.append({"staff_no": sn, "name": s["full_name"], "code": "*", "ours": C.d(s["net"]), "bc": None, "diff": None, "text": "not in Business Central"})
            continue
        ok = True
        for code in sorted(set(theirs) | (set(mine) & set(BC_CODES))):
            a, b = mine.get(code, ZERO), theirs.get(code)
            if b is None:
                continue
            if abs(a - b) >= Decimal("0.01"):
                ok = False
                diffs.append({"staff_no": sn, "name": s["full_name"], "code": code, "ours": a, "bc": b, "diff": a - b})
        matched += 1 if ok else 0
    for sn in set(bc) - seen:
        diffs.append({"staff_no": sn, "name": None, "code": "*", "ours": None, "bc": bc[sn].get("NET"), "diff": None, "text": "only in Business Central"})
    return {"period": m0, "run_no": r["run_no"], "employees": len(r["slips"]), "matched": matched, "differences": diffs,
            "zero": not diffs}
