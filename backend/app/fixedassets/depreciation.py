"""Monthly depreciation, by each class's policy.

  straight line      (carrying amount − residual) ÷ the months of life left, each month: equal instalments that end exactly at
                     the residual value; after a revaluation, impairment or change of estimate the rest is spread over what is left
  reducing balance   carrying amount × rate ÷ 12 each month, never below the residual
  first month        by the class convention: DAILY (the days in use ÷ the days of the month), FULL_MONTH, NEXT_MONTH (nothing in the
                     month it comes into use unless that is the 1st) or HALF_MONTH (a full month if in use by the 15th)
  catch-up           an asset capitalised late is depreciated for every month it was in use but not yet charged, in the next run
  runs               one a month, in order; prepared by one person and posted by another (approval fa_dep_run): Dr each asset's
                     depreciation account with its department, scheme, zone, project and fund, Cr the class's accumulated
                     depreciation; the latest run may be reversed.
"""
from __future__ import annotations

import calendar
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..gl import posting as P
from . import common as C
from . import register as RG

DIMS = ("department", "scheme", "zone", "project", "fund")


def _fraction_first(conv: str, start: date) -> Decimal:
    days = calendar.monthrange(start.year, start.month)[1]
    if conv == "DAILY":
        return Decimal(days - start.day + 1) / Decimal(days)
    if conv == "FULL_MONTH":
        return Decimal(1)
    if conv == "HALF_MONTH":
        return Decimal(1 if start.day <= 15 else 0)
    return Decimal(1 if start.day == 1 else 0)                     # NEXT_MONTH


def _fraction_last(conv: str, end: date) -> Decimal:
    """The month an asset leaves the register (disposal on `end`)."""
    days = calendar.monthrange(end.year, end.month)[1]
    if conv == "DAILY":
        return Decimal(end.day) / Decimal(days)
    if conv == "FULL_MONTH":
        return Decimal(1)
    if conv == "HALF_MONTH":
        return Decimal(1 if end.day > 15 else 0)
    return Decimal(0)                                              # NEXT_MONTH: none in the month it goes


def one_month(a: dict, st: dict, fraction: Decimal) -> Decimal:
    """The charge for one month (or part of one) from the state before it: {cost, accdep, impairment, months}."""
    if fraction <= 0:
        return Decimal(0)
    carrying = st["cost"] - st["accdep"] - st["impairment"]
    room = carrying - C.d(a["residual"])
    if room <= 0:
        return Decimal(0)
    if a["method"] == "SL":
        left = Decimal(a["life_months"] or 0) - st["months"]
        amt = room if left <= fraction else room * fraction / left
    elif a["method"] == "RB":
        amt = carrying * Decimal(str(a["rate_pct"] or 0)) / Decimal(1200) * fraction
    else:
        return Decimal(0)
    return min(C.d(amt), room)


def schedule(a: dict, st: dict, through: date, leaving_on: date | None = None) -> list[dict]:
    """Charges month by month from the first month not yet charged to `through` (a month), given the state now."""
    if a["method"] == "NONE" or a["is_group"]:
        return []
    start = a["in_service_on"] or a["acquired_on"]
    first = C.add_months(st["dep_through"], 1) if st.get("dep_through") else C.month1(start)
    st = dict(st)
    out = []
    m = first
    while m <= through:
        if not st.get("dep_through") and m == C.month1(start):
            f = _fraction_first(a["convention"], start)
        else:
            f = Decimal(1)
        if leaving_on and m == C.month1(leaving_on):
            first_month = not st.get("dep_through") and m == C.month1(start)
            if first_month and a["convention"] == "DAILY":
                f = Decimal(leaving_on.day - start.day + 1) / Decimal(calendar.monthrange(m.year, m.month)[1])
            else:
                f = min(f, _fraction_last(a["convention"], leaving_on))
        amt = one_month(a, st, f)
        if amt:
            out.append({"month": m, "fraction": f, "amount": amt})
        st["accdep"] += amt
        st["months"] += f
        st["dep_through"] = m
        m = C.add_months(m, 1)
    return out


def _state(a_id: int, vals: dict) -> dict:
    return vals.get(a_id) or {**RG.ZERO, "carrying": Decimal(0), "dep_through": None}


def compute(period: date) -> list[dict]:
    """What the run for the month would charge, asset by asset."""
    period = C.month1(period)
    end = C.month_end(period)
    assets = db.fetch_all("""SELECT a.*, c.expense_account, c.accdep_account FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code
                             WHERE a.status='ACTIVE' AND NOT a.is_group AND a.method <> 'NONE' AND coalesce(a.in_service_on, a.acquired_on) <= %s
                             ORDER BY a.asset_no""", (end,))
    vals = RG.values([a["id"] for a in assets], end)
    out = []
    for a in assets:
        st = _state(a["id"], vals)
        if st["cost"] <= 0:
            continue
        sch = schedule(a, st, period)
        amt = sum((s["amount"] for s in sch), Decimal(0))
        if amt <= 0 and not sch:
            continue
        out.append({"asset_id": a["id"], "asset_no": a["asset_no"], "name": a["name"], "class_code": a["class_code"], "amount": amt,
                    "months": sum((s["fraction"] for s in sch), Decimal(0)), "catch_up": len(sch) - 1 if len(sch) > 1 else 0,
                    "carrying_after": st["carrying"] - amt, "expense_account": a["expense_account"], "accdep_account": a["accdep_account"],
                    **{k: a[k] for k in DIMS}})
    return [x for x in out if x["amount"] > 0 or x["months"] > 0]


def _run(rid: int) -> dict:
    r = db.fetch_one("SELECT * FROM fa_dep_runs WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "No such depreciation run")
    return r


def runs() -> list[dict]:
    return db.fetch_all("SELECT id, run_no, period, status, total, assets, posting_id, created_by, created_at, decided_by, decided_at FROM fa_dep_runs ORDER BY period DESC, id DESC")


def get(rid: int) -> dict:
    r = _run(rid)
    return {**r, "by_class": _by(r["lines"] or [], "class_code"), "by_department": _by(r["lines"] or [], "department")}


def _by(lines: list, key: str) -> list[dict]:
    g = defaultdict(lambda: Decimal(0))
    for x in lines:
        g[x.get(key) or "—"] += Decimal(str(x["amount"]))
    return [{"key": k, "amount": v} for k, v in sorted(g.items())]


def _check_order(period: date):
    last = db.fetch_one("SELECT max(period) p FROM fa_dep_runs WHERE status='POSTED'")["p"]
    if last and period <= last:
        raise HTTPException(409, f"Depreciation is posted up to {last:%B %Y}: the next run is {C.add_months(last, 1):%B %Y}")
    if last and period != C.add_months(last, 1):
        raise HTTPException(409, f"Runs go month by month: {C.add_months(last, 1):%B %Y} comes first")
    if P.period_status(period) == "CLOSED":
        raise HTTPException(409, f"{period:%B %Y} is closed in the ledger")


def prepare(period, by) -> dict:
    by = C.user(by)
    period = C.month1(period)
    _check_order(period)
    if db.fetch_one("SELECT 1 FROM fa_dep_runs WHERE period=%s AND status='DRAFT'", (period,)):
        db.execute("UPDATE fa_dep_runs SET status='CANCELLED', decided_by=%s, decided_at=now() WHERE period=%s AND status='DRAFT'", (by, period))
    lines = compute(period)
    total = sum((x["amount"] for x in lines), Decimal(0))
    r = db.fetch_one("""INSERT INTO fa_dep_runs (run_no, period, status, total, assets, lines, created_by) VALUES (%s,%s,'DRAFT',%s,%s,%s,%s) RETURNING id""",
                     (C.number("DEP"), period, total, len(lines), json.dumps(lines, default=str), by))
    return get(r["id"])


def approve(rid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = _run(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, f"The run is {r['status'].lower()}")

    def do():
        _check_order(r["period"])
        lines = compute(r["period"])
        total = sum((x["amount"] for x in lines), Decimal(0))
        if total != C.d(r["total"]) or len(lines) != r["assets"]:
            raise HTTPException(409, f"The register changed since the run was prepared (now KES {total:,.2f} on {len(lines)} assets): prepare it again")
        dr, cr = defaultdict(lambda: Decimal(0)), defaultdict(lambda: Decimal(0))
        for x in lines:
            dr[(x["expense_account"],) + tuple(x[k] for k in DIMS)] += x["amount"]
            cr[x["accdep_account"]] += x["amount"]
        gl = [{"account_no": k[0], "debit": v, "credit": 0, **dict(zip(DIMS, k[1:])), "memo": f"Depreciation {r['period']:%b %Y}"} for k, v in sorted(dr.items(), key=str) if v]
        gl += [{"account_no": k, "debit": 0, "credit": v, "memo": f"Depreciation {r['period']:%b %Y}"} for k, v in sorted(cr.items()) if v]
        p = P.post_event(C.SOURCE, r["run_no"], 1, "FA_DEPRECIATION", r["period"], gl, by, description=f"Depreciation {r['period']:%B %Y} ({len(lines)} assets)",
                         posting_date=C.month_end(r["period"])) if gl else {"id": None}
        with db.connect() as c:
            for x in lines:
                RG.event(c, x["asset_id"], "DEPRECIATE", C.month_end(r["period"]), by, accdep=x["amount"], months=x["months"],
                         detail={"catch_up": x["catch_up"]} if x["catch_up"] else None, posting_id=p["id"], run_id=r["id"])
            c.execute("UPDATE fa_dep_runs SET status='POSTED', posting_id=%s, decided_by=%s, decided_at=now() WHERE id=%s", (p["id"], by, r["id"]))
        return get(r["id"])
    return S.gated("fa_dep_run", r["run_no"], by, do, note, maker=r["created_by"], what="prepared the run", amount=r["total"])


def reverse(rid: int, by, reason: str) -> dict:
    by = C.user(by)
    r = _run(rid)
    if r["status"] != "POSTED":
        raise HTTPException(409, "Only a posted run is reversed")
    if not (reason or "").strip():
        raise HTTPException(400, "Say why")
    last = db.fetch_one("SELECT id FROM fa_dep_runs WHERE status='POSTED' ORDER BY period DESC LIMIT 1")
    if last["id"] != r["id"]:
        raise HTTPException(409, "Only the latest run can be reversed")
    later = db.fetch_one("""SELECT x.asset_no FROM fa_events e JOIN fa_assets x ON x.id=e.asset_id WHERE e.status='POSTED' AND e.kind IN ('DISPOSE','REVALUE','IMPAIR')
                            AND e.asset_id IN (SELECT asset_id FROM fa_events WHERE run_id=%s) AND e.id > (SELECT max(id) FROM fa_events WHERE run_id=%s) LIMIT 1""",
                        (r["id"], r["id"]))
    if later:
        raise HTTPException(409, f"{later['asset_no']} has changed in value since this run: it cannot be reversed")
    if r["posting_id"]:
        P.reverse(r["posting_id"], by, reason.strip())
    with db.connect() as c:
        c.execute("UPDATE fa_events SET status='REVERSED' WHERE run_id=%s", (r["id"],))
        c.execute("UPDATE fa_dep_runs SET status='REVERSED', decided_by=%s, decided_at=now() WHERE id=%s", (by, r["id"]))
    return get(r["id"])


def cancel(rid: int, by) -> dict:
    by = C.user(by)
    r = _run(rid)
    if r["status"] != "DRAFT":
        raise HTTPException(409, f"The run is {r['status'].lower()}")
    db.execute("UPDATE fa_dep_runs SET status='CANCELLED', decided_by=%s, decided_at=now() WHERE id=%s", (by, rid))
    S.reset("fa_dep_run", r["run_no"], by, "cancelled")
    return get(rid)


def forecast(months: int = 12) -> list[dict]:
    """The next months' depreciation if nothing changes (for the budget)."""
    last = db.fetch_one("SELECT max(period) p FROM fa_dep_runs WHERE status='POSTED'")["p"]
    m = C.add_months(last, 1) if last else C.month1(date.today())
    assets = db.fetch_all("""SELECT a.* FROM fa_assets a WHERE a.status='ACTIVE' AND NOT a.is_group AND a.method <> 'NONE'""")
    vals = RG.values([a["id"] for a in assets])
    tot = defaultdict(lambda: Decimal(0))
    end = C.add_months(m, months - 1)
    for a in assets:
        st = _state(a["id"], vals)
        if st["cost"] <= 0:
            continue
        for s in schedule(a, st, end):
            if s["month"] >= m:
                tot[s["month"]] += s["amount"]
            else:
                tot[m] += s["amount"]               # catch-up lands in the first open month
    return [{"month": k, "amount": v} for k, v in sorted(tot.items())]


def through_check(a: dict, on: date):
    """Revaluations and impairments are measured on a carrying amount depreciated up to the month before."""
    if a["method"] == "NONE" or a["is_group"]:
        return
    start = a["in_service_on"] or a["acquired_on"]
    need = C.add_months(C.month1(on), -1)
    if C.month1(start) > need:
        return
    v = RG.value(a["id"])
    if not v["dep_through"] or v["dep_through"] < need:
        done = f"is depreciated only to {v['dep_through']:%B %Y}" if v["dep_through"] else "has not been depreciated yet"
        raise HTTPException(409, f"{a['asset_no']} {done}: post depreciation up to {need:%B %Y} first")
