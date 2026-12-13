"""Phase gates: no phase is declared done on opinion — each exit test runs live against the data, shows its evidence, and is signed
off by the phase's named owner (only while it passes). Cut-over: 1 July 2028.

  0  billing, receipts and adjustments post to the ledger and every posting balances
  1  the ERP trial balance equals Business Central's (imported) for every month imported
  2  an order → goods received → supplier invoice validated by eTIMS → paid chain completes end to end
  3  two payrolls run in parallel with Business Central show zero differences per employee per element
  4  the WASREB indicator pack is generated from the system's data alone
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db

EAT = ZoneInfo("Africa/Nairobi")
CUTOVER = date(2028, 7, 1)
PHASES = {
    0: ("Billing journals post and balance", "Billing, receipts and adjustments are posted to the ledger for every month, up to date, and every posting balances"),
    1: ("Finance: the trial balance agrees with Business Central", "The ERP trial balance equals the imported Business Central trial balance, account by account, for every month imported"),
    2: ("Supply: order to payment with eTIMS", "A purchase order, its goods received note, a supplier invoice validated by KRA eTIMS and its payment complete end to end"),
    3: ("People: two parallel payrolls with zero differences", "At least two months of payroll run alongside Business Central show no difference for any employee or element"),
    4: ("Operations and reporting: the WASREB pack from ERP data", "The WASREB indicator pack is generated from the system's own data, every indicator worked out"),
}


def _owner(phase: int) -> str | None:
    r = db.fetch_one("SELECT value FROM rpt_settings WHERE key=%s", (f"gate_owner_{phase}",))
    return r["value"] if r else None


def set_owner(phase: int, username: str, by: str) -> dict:
    import json
    if phase not in PHASES:
        raise HTTPException(404, "No such phase")
    if not db.fetch_one("SELECT 1 FROM sys_users WHERE username=%s", (username,)):
        raise HTTPException(400, f"No user {username}")
    db.execute("""INSERT INTO rpt_settings (key, value, updated_by) VALUES (%s,%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by,
                  updated_at=now()""", (f"gate_owner_{phase}", json.dumps(username), by))
    return {"phase": phase, "owner": username}


# ------------------------------------------------------------------------------------------------ the tests
def _phase0() -> dict:
    from .. import posting_sources as PS
    ev, bad = [], []
    for key in ("billing", "receipts", "adjustments"):
        st = PS.status(key)
        nb = [s for s in st if s["state"] != "UP_TO_DATE" or s["problem"]]
        ev.append(f"{key}: {len(st)} month(s), {len(st) - len(nb)} up to date")
        bad += [f"{key} {s['period']:%b %Y}: {s['state'].lower().replace('_', ' ')}" + (f" ({s['problem']})" if s["problem"] else "") for s in nb[:5]]
        if not st:
            bad.append(f"{key}: nothing to post yet")
    unb = db.fetch_all("""SELECT p.id, p.source, p.source_id FROM gl_postings p JOIN gl_posting_lines l ON l.posting_id=p.id GROUP BY p.id
                          HAVING sum(l.debit) <> sum(l.credit) LIMIT 5""")
    ev.append(f"{db.fetch_one('SELECT count(*) n FROM gl_postings')['n']} postings, {len(unb)} out of balance")
    bad += [f"posting {u['id']} ({u['source']} {u['source_id']}) does not balance" for u in unb]
    return {"passed": not bad, "evidence": ev, "problems": bad, "links": ["/finance/posting"]}


def _phase1() -> dict:
    from ..gl import posting as P
    months = [r["month"] for r in db.fetch_all("SELECT DISTINCT month FROM gate_bc_tb ORDER BY 1")]
    if not months:
        return {"passed": False, "evidence": [], "problems": ["Import Business Central's trial balance for at least one month"], "links": ["/admin/phase-gates"]}
    ev, bad = [], []
    for m in months:
        rows = db.fetch_all("SELECT account_no, balance FROM gate_bc_tb WHERE month=%s", (m,))
        end = (m.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        ours = P.account_balances([r["account_no"] for r in rows], end)
        diffs = [(r["account_no"], Decimal(str(r["balance"])), ours.get(r["account_no"], Decimal(0))) for r in rows
                 if abs(Decimal(str(r["balance"])) - ours.get(r["account_no"], Decimal(0))) >= Decimal("0.01")]
        ev.append(f"{m:%b %Y}: {len(rows)} accounts, {len(diffs)} differ")
        bad += [f"{m:%b %Y} {a}: Business Central {bc:,.2f}, ERP {er:,.2f}" for a, bc, er in diffs[:10]]
    return {"passed": not bad, "evidence": ev, "problems": bad, "links": ["/finance/ledger?tab=tb"]}


def _phase2() -> dict:
    r = db.fetch_one("""SELECT o.po_no, g.grn_no, i.inv_no, i.etims_no, i.etims_status, i.total, i.paid FROM ap_orders o JOIN ap_grns g ON g.po_id=o.id
                        JOIN ap_invoices i ON i.po_id=o.id WHERE i.etims_status='VALID' AND i.status='PAID' AND i.paid >= i.total
                        AND coalesce(g.status,'') NOT IN ('REVERSED','CANCELLED') ORDER BY i.id DESC LIMIT 1""")
    if not r:
        return {"passed": False, "evidence": [], "problems": ["No order yet has goods received, an eTIMS-validated invoice and a payment"], "links": ["/finance/payables"]}
    n = db.fetch_one("""SELECT count(DISTINCT i.id) n FROM ap_orders o JOIN ap_grns g ON g.po_id=o.id JOIN ap_invoices i ON i.po_id=o.id
                        WHERE i.etims_status='VALID' AND i.status='PAID'""")["n"]
    return {"passed": True, "evidence": [f"{r['po_no']} → {r['grn_no']} → {r['inv_no']} (eTIMS {r['etims_no'] or 'validated'}) → paid KES {float(r['paid']):,.2f}",
                                        f"{n} complete chain(s) in all"], "problems": [], "links": ["/finance/payables"]}


def _phase3() -> dict:
    from ..people import payroll as PR
    months = [r["period"] for r in db.fetch_all("SELECT DISTINCT period FROM pay_bc_results ORDER BY 1 DESC")]
    ev, bad, zero = [], [], 0
    for m in months[:6]:
        try:
            c = PR.compare(m)
        except HTTPException as e:
            bad.append(f"{m:%b %Y}: {e.detail}")
            continue
        ev.append(f"{m:%b %Y}: {c['employees']} staff, {len(c['differences'])} difference(s)")
        if c["zero"]:
            zero += 1
        else:
            bad += [f"{m:%b %Y} {d['staff_no']} {d['code']}: {d.get('diff') or d.get('text')}" for d in c["differences"][:5]]
    if zero < 2:
        bad.insert(0, f"{zero} month(s) with zero differences; two are needed")
    return {"passed": zero >= 2 and not bad, "evidence": ev, "problems": bad, "links": ["/people?tab=parallel"]}


def _phase4() -> dict:
    from . import packs as PK
    from ..perf import periods as PP
    t = datetime.now(EAT).date()
    fy = PP.fy_of(t) - 1
    p = PK.wasreb(PP.fy_start(fy), PP.fy_end(fy))
    return {"passed": p["complete"], "evidence": [f"FY {PP.fy_label(fy)}: {len(p['indicators']) - len(p['missing'])} of {len(p['indicators'])} indicators worked out"],
            "problems": [f"cannot be worked out: {m}" for m in p["missing"]], "links": ["/reports/builder?tab=wasreb"]}


TESTS = {0: _phase0, 1: _phase1, 2: _phase2, 3: _phase3, 4: _phase4}


def run(phase: int) -> dict:
    if phase not in TESTS:
        raise HTTPException(404, "No such phase")
    try:
        res = TESTS[phase]()
    except HTTPException as e:
        res = {"passed": False, "evidence": [], "problems": [str(e.detail)], "links": []}
    t, d = PHASES[phase]
    so = db.fetch_one("SELECT * FROM gate_signoffs WHERE phase=%s AND NOT withdrawn ORDER BY at DESC LIMIT 1", (phase,))
    return {"phase": phase, "title": t, "detail": d, "owner": _owner(phase), **res, "signoff": so, "checked_at": datetime.now(EAT)}


def status() -> list[dict]:
    return [run(p) for p in PHASES]


def sign(phase: int, by: str, note: str | None = None) -> dict:
    """Only the phase's named owner, only while the test passes; the evidence is kept with the signature."""
    import json
    g = run(phase)
    if not g["owner"]:
        raise HTTPException(409, "Name the phase's owner first")
    if g["owner"].lower() != by.lower():
        raise HTTPException(403, f"Phase {phase} is signed off by its owner, {g['owner']}")
    if not g["passed"]:
        raise HTTPException(409, "The exit test does not pass: " + "; ".join(g["problems"][:3]))
    db.execute("INSERT INTO gate_signoffs (phase, signed_by, note, evidence) VALUES (%s,%s,%s,%s)",
               (phase, by, note, json.dumps({"evidence": g["evidence"]})))
    return run(phase)


def withdraw(phase: int, by: str, note: str) -> dict:
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    db.execute("UPDATE gate_signoffs SET withdrawn=TRUE, withdrawn_by=%s, withdrawn_note=%s WHERE phase=%s AND NOT withdrawn", (by, note, phase))
    return run(phase)


def history(phase: int) -> list[dict]:
    return db.fetch_all("SELECT * FROM gate_signoffs WHERE phase=%s ORDER BY at DESC", (phase,))


def import_bc_tb(month, text: str, by: str) -> dict:
    """Business Central's trial balance for a month end: CSV account_no,balance (debit positive), accounts already mapped to the ERP's."""
    m = date.fromisoformat(str(month)[:10]).replace(day=1)
    rd = list(csv.reader(io.StringIO((text or "").strip())))
    if len(rd) < 2 or [h.strip().lower() for h in rd[0][:2]] != ["account_no", "balance"]:
        raise HTTPException(400, "Columns: account_no, balance (debit positive)")
    with db.connect() as c:
        c.execute("DELETE FROM gate_bc_tb WHERE month=%s", (m,))
        for r in rd[1:]:
            if len(r) >= 2 and r[0].strip():
                c.execute("INSERT INTO gate_bc_tb (month, account_no, balance, imported_by) VALUES (%s,%s,%s,%s)", (m, r[0].strip(), Decimal(r[1].replace(",", "")), by))
    return {"month": m, "rows": len(rd) - 1}
