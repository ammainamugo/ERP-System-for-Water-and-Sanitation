"""Dashboards by role (MD, finance, commercial, technical, HR): each number comes from the module that owns it, and each carries the
report that should give the same figure (its source, as a report-builder query) and the page to open (drill-down). `reconcile`
works every number out both ways and lists any that differ — the roadmap's test that "every dashboard number reconciles to its
source report"."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from .. import db
from ..perf import periods as PP
from . import builder as BL

EAT = ZoneInfo("Africa/Nairobi")
CLOSED_TICKETS = ["RESOLVED", "VALIDATED", "CLOSED", "CANCELLED"]
ROLES = {"MD": "Managing director", "FINANCE": "Finance", "COMMERCIAL": "Commercial", "TECHNICAL": "Technical", "HR": "Human resources"}


def _today() -> date:
    return datetime.now(EAT).date()


def _f(x) -> float:
    return float(x or 0)


def _cash_accounts() -> list[str]:
    return [r["gl_account_no"] for r in db.fetch_all("SELECT DISTINCT gl_account_no FROM cash_accounts WHERE active AND gl_account_no IS NOT NULL")]


def _salary_budget(fy: int) -> dict:
    """The year's budget for pay (lines named salaries, wages, allowances, gratuity, NSSF, housing levy) and what is used to date."""
    try:
        from ..budgetctl import core as BC
        rows = [v for v in BC.votes(fy) if any(w in (v["name"] or "").lower() for w in ("salar", "wage", "allowance", "gratuity", "nssf", "housing levy", "pension"))]
    except Exception:  # noqa: BLE001 - no budget yet
        rows = []
    return {"annual": sum(_f(v["annual"]) for v in rows), "lines": [v["code"] for v in rows]}


# Each tile: key -> (label, roles, unit, value(), source spec or None, drill path, hint())
def _tiles(t: date) -> dict:
    m0, fy = t.replace(day=1), PP.fy_of(t)
    f0, f1 = PP.fy_start(fy), PP.fy_end(fy)
    last = db.fetch_one("SELECT max(period) p FROM cis_readings WHERE period <= %s", (m0,))["p"] or m0
    cash = _cash_accounts()
    tiles = {}

    def tile(key, label, roles, unit, value, source=None, path=None, hint=None, good=None):
        tiles[key] = {"key": key, "label": label, "roles": roles, "unit": unit, "value": value, "source": source, "path": path, "hint": hint, "good": good}

    billed = _f(db.fetch_one("SELECT sum(amount) s FROM cis_invoices WHERE period=%s AND status<>'CANCELLED'", (m0,))["s"])
    tile("billed", "Billed this month", ["MD", "COMMERCIAL", "FINANCE"], "KES", billed,
         {"dataset": "invoices", "measures": [{"field": "amount", "agg": "sum"}], "filters": [{"field": "period", "op": "eq", "value": m0.isoformat()},
                                                                                              {"field": "status", "op": "ne", "value": "CANCELLED"}]}, "/billing")
    coll = _f(db.fetch_one("""SELECT sum(amount) s FROM cis_payments WHERE status='POSTED' AND (paid_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s""",
                           (m0, t))["s"])
    tile("collected", "Collected this month", ["MD", "COMMERCIAL", "FINANCE"], "KES", coll,
         {"dataset": "payments", "measures": [{"field": "amount", "agg": "sum"}], "filters": [{"field": "paid_on", "op": "between", "value": [m0.isoformat(), t.isoformat()]},
                                                                                              {"field": "status", "op": "eq", "value": "POSTED"}]}, "/payments",
         good="up")
    pm0 = (m0 - timedelta(days=1)).replace(day=1)
    pb = _f(db.fetch_one("SELECT sum(amount) s FROM cis_invoices WHERE period=%s AND status<>'CANCELLED'", (pm0,))["s"])
    tile("collection_efficiency", "Collection efficiency", ["MD", "COMMERCIAL"], "%", round(100 * coll / pb, 1) if pb else None, None, "/analysis",
         f"this month's collections ÷ last month's billing ({pm0:%b})")
    open_t = db.fetch_one("SELECT count(*) n FROM crm.ticket WHERE NOT (status = ANY(%s))", (CLOSED_TICKETS,))["n"]
    tile("tickets_open", "Customer tickets open", ["COMMERCIAL", "MD"], "", open_t,
         {"dataset": "tickets", "measures": [{"agg": "count"}], "filters": [{"field": "status", "op": "nin", "value": CLOSED_TICKETS}]}, "/crm", good="down")
    prod = _f(db.fetch_one("""SELECT sum(l.volume_m3) s FROM ops_daily_logs l JOIN ops_works w ON w.code=l.works WHERE w.kind<>'STP' AND l.log_date BETWEEN %s AND %s""",
                           (m0, t))["s"])
    tile("produced", "Water produced this month", ["MD", "TECHNICAL"], "m³", prod,
         {"dataset": "plant_logs", "measures": [{"field": "volume_m3", "agg": "sum"}], "filters": [{"field": "log_date", "op": "between", "value": [m0.isoformat(), t.isoformat()]},
                                                                                                  {"field": "works_kind", "op": "ne", "value": "STP"}]}, "/operations?tab=production")
    from ..operations import production as PD
    zs = PD.nrw_by_zone(last)
    siv = sum(z["siv"] or 0 for z in zs)
    nrw = round(sum((z["siv"] or 0) * (z["nrw_pct"] or 0) for z in zs) / siv, 1) if siv else None
    worst = max(zs, key=lambda z: z["jump"] if z["jump"] is not None else -999) if zs else None
    tile("nrw", "Non-revenue water", ["MD", "TECHNICAL"], "%", nrw, None, "/operations?tab=balance",
         f"{last:%b %Y}" + (f"; {worst['zone']} moved {worst['jump']:+} points" if worst and worst["jump"] is not None else ""), good="down")
    q = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE passed) ok FROM ops_tests t JOIN ops_params p ON p.code=t.param WHERE p.kind='WATER'
                        AND (t.sampled_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s""", (m0, t))
    tile("quality", "Water quality tests passed", ["TECHNICAL", "MD"], "%", round(100 * q["ok"] / q["n"], 1) if q["n"] else None, None, "/operations?tab=quality",
         f"{q['n']} tests this month", good="up")
    wo = db.fetch_one("SELECT count(*) n FROM ops_work_orders WHERE status NOT IN ('CLOSED','CANCELLED')")["n"]
    tile("work_orders", "Work orders open", ["TECHNICAL"], "", wo,
         {"dataset": "work_orders", "measures": [{"agg": "count"}], "filters": [{"field": "status", "op": "nin", "value": ["CLOSED", "CANCELLED"]}]},
         "/operations?tab=maintenance", good="down")
    bursts = db.fetch_one("""SELECT count(*) n FROM ops_work_orders WHERE kind='BURST' AND (opened_at AT TIME ZONE 'Africa/Nairobi')::date BETWEEN %s AND %s""", (m0, t))["n"]
    tile("bursts", "Bursts this month", ["TECHNICAL", "MD"], "", bursts,
         {"dataset": "work_orders", "measures": [{"agg": "count"}], "filters": [{"field": "kind", "op": "eq", "value": "BURST"},
                                                                                 {"field": "opened_on", "op": "between", "value": [m0.isoformat(), t.isoformat()]}]},
         "/operations?tab=maintenance", good="down")
    from ..gl import posting as P
    cb = float(sum(P.account_balances(cash, t).values())) if cash else 0.0
    tile("cash", "Cash and bank", ["MD", "FINANCE"], "KES", cb,
         {"dataset": "ledger", "measures": [{"field": "net", "agg": "sum"}], "filters": [{"field": "account_no", "op": "in", "value": cash or ["-"]},
                                                                                        {"field": "posting_date", "op": "le", "value": t.isoformat()}]}, "/finance/cash")
    due = _f(db.fetch_one("SELECT sum(total-paid) s FROM ap_invoices WHERE status='APPROVED' AND total > paid")["s"])
    tile("payables", "Suppliers to pay", ["FINANCE"], "KES", due,
         {"dataset": "supplier_invoices", "measures": [{"field": "balance", "agg": "sum"}], "filters": [{"field": "status", "op": "eq", "value": "APPROVED"},
                                                                                                       {"field": "balance", "op": "gt", "value": 0}]}, "/finance/payables")
    inc = db.fetch_one("""SELECT sum(l.credit-l.debit) FILTER (WHERE a.class='REVENUE') rev, sum(l.debit-l.credit) FILTER (WHERE a.class='EXPENSE') exp
                          FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id JOIN gl_accounts a ON a.account_no=l.account_no
                          WHERE p.posting_date BETWEEN %s AND %s""", (f0, t))
    tile("surplus", "Surplus this financial year", ["MD", "FINANCE"], "KES", _f(inc["rev"]) - _f(inc["exp"]),
         {"dataset": "ledger", "measures": [{"field": "net", "agg": "sum"}], "filters": [{"field": "posting_date", "op": "between", "value": [f0.isoformat(), t.isoformat()]},
                                                                                        {"field": "account_class", "op": "in", "value": ["REVENUE", "EXPENSE"]}]},
         "/finance/statements", f"income {_f(inc['rev']):,.0f} − expenses {_f(inc['exp']):,.0f}", good="up")
    tiles["surplus"]["source_sign"] = -1                     # the ledger sums debit − credit
    pay = db.fetch_one("""SELECT sum(s.gross + s.nssf_er + s.ahl_er) c FROM pay_slips s JOIN pay_runs r ON r.id=s.run_id
                          WHERE r.status IN ('APPROVED','PAID') AND r.period BETWEEN %s AND %s""", (f0, f1))["c"]
    sb = _salary_budget(fy)
    used = (PP.month_index(t) + 1) / 12
    tile("payroll_cost", "Payroll cost this financial year", ["MD", "FINANCE", "HR"], "KES", _f(pay),
         {"dataset": "payslips", "measures": [{"field": "gross", "agg": "sum"}, {"field": "employer_cost", "agg": "sum"}],
          "filters": [{"field": "period", "op": "between", "value": [f0.isoformat(), f1.isoformat()]}]}, "/people?tab=payroll",
         (f"{100 * _f(pay) / sb['annual']:.0f}% of the year's pay budget (KES {sb['annual']:,.0f}) with {100 * used:.0f}% of the year gone" if sb["annual"]
          else "no pay budget lines found"), good="down")
    tiles["payroll_cost"]["budget"] = sb["annual"]
    hc = db.fetch_one("SELECT count(*) n FROM hr_employees WHERE status='ACTIVE'")["n"]
    tile("headcount", "Serving staff", ["HR", "MD"], "", hc, {"dataset": "staff", "measures": [{"agg": "count"}], "filters": [{"field": "status", "op": "eq", "value": "ACTIVE"}]},
         "/people?tab=staff")
    ol = db.fetch_one("SELECT count(*) n FROM leave_requests WHERE status='APPROVED' AND %s BETWEEN starts_on AND ends_on", (t,))["n"]
    tile("on_leave", "On leave today", ["HR"], "", ol, {"dataset": "leave", "measures": [{"agg": "count"}], "filters": [
        {"field": "status", "op": "eq", "value": "APPROVED"}, {"field": "starts_on", "op": "le", "value": t.isoformat()}, {"field": "ends_on", "op": "ge", "value": t.isoformat()}]},
         "/people?tab=leave")
    lp = db.fetch_one("SELECT period, net FROM pay_runs WHERE status IN ('APPROVED','PAID') ORDER BY period DESC LIMIT 1")
    tile("net_pay", "Net pay, last payroll", ["HR", "FINANCE"], "KES", _f(lp["net"]) if lp else None,
         {"dataset": "payslips", "measures": [{"field": "net", "agg": "sum"}], "filters": [{"field": "period", "op": "eq", "value": lp["period"].isoformat()}]} if lp else None,
         "/people?tab=payroll", f"{lp['period']:%B %Y}" if lp else None)
    rights = {"billed": "cis_invoices", "collected": "payments", "collection_efficiency": "payments", "tickets_open": "crm_tickets", "produced": "operations",
              "nrw": "operations", "quality": "operations", "work_orders": "operations", "bursts": "operations", "cash": "cash", "payables": "payables",
              "surplus": "gl", "payroll_cost": "payroll", "headcount": "hr", "on_leave": "hr", "net_pay": "payroll"}
    for k, x in tiles.items():
        x["right"] = rights[k]
    return tiles


def dashboard(role: str, username: str | None = None) -> dict:
    role = (role or "MD").upper()
    t = _today()
    r = BL.rights_of(username)
    tiles = [x for x in _tiles(t).values() if role in x["roles"] and (r is None or "view" in (r.get(x["right"]) or []))]
    from .datasets import DATASETS
    for x in tiles:
        x["can_drill"] = bool(x["source"]) and (r is None or "view" in (r.get(DATASETS[x["source"]["dataset"]]["right"]) or []))
    return {"role": role, "label": ROLES.get(role, role), "as_at": t, "tiles": tiles, "roles": ROLES}


def reconcile(role: str | None = None) -> list[dict]:
    """Each number with a source, worked out again through the report builder; differences listed."""
    out = []
    for x in _tiles(_today()).values():
        if not x["source"] or (role and role.upper() not in x["roles"]):
            continue
        res = BL.run(x["source"], None)
        row = res["rows"][0] if res["rows"] else {}
        src = sum(float(v or 0) for k, v in row.items()) * x.get("source_sign", 1)
        val = float(x["value"] or 0)
        out.append({"key": x["key"], "label": x["label"], "dashboard": round(val, 2), "report": round(src, 2), "ok": abs(val - src) < 0.005})
    return out
