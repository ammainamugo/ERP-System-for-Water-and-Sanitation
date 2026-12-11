"""Procurement reports: AGPO against the legal minimum, the plan's execution, and the exports for e-GP and PPRA.

AGPO (PPADA s.157 and the 2020 Regulations): at least 30 % of the procurement budget is reserved for youth, women and persons with
disabilities. The report shows, for a financial year, the plan's total and the part reserved, what was awarded and contracted
under reserved procurements and to AGPO-certified suppliers, each against the minimum, by group."""
from __future__ import annotations

import csv
import io
from decimal import Decimal

from .. import db
from . import common as C
from . import plan as PL
from . import suppliers as PQ


def agpo(fy: int) -> dict:
    p = PL.get(fy)
    total = C.d(p["total"])
    reserved_plan = C.d(p.get("agpo_reserved"))
    awards = db.fetch_all("""SELECT t.tender_no, t.title, t.agpo, t.agpo_group, t.award_value, t.awarded_at, b.supplier_id, s.name
                             FROM proc_tenders t JOIN proc_bids b ON b.id=t.awarded_bid JOIN ap_suppliers s ON s.id=b.supplier_id
                             WHERE t.fy=%s AND t.status IN ('AWARDED','CONTRACTED')""", (fy,))
    all_awards = sum((C.d(a["award_value"]) for a in awards), Decimal(0))
    by_group = {g: Decimal(0) for g in ("YOUTH", "WOMEN", "PWD")}
    to_agpo = Decimal(0)
    reserved_awarded = Decimal(0)
    rows = []
    for a in awards:
        g = PQ.agpo_of(a["supplier_id"], fy, a["awarded_at"].date() if a["awarded_at"] else None)
        if a["agpo"]:
            reserved_awarded += C.d(a["award_value"])
        if g:
            by_group[g] += C.d(a["award_value"])
            to_agpo += C.d(a["award_value"])
        rows.append({**a, "supplier_group": g})
    mn = C.d(C.setting("agpo_min_pct"))
    base = total or Decimal(1)
    out = {"fy": fy, "min_pct": mn, "plan_total": total, "plan_reserved": reserved_plan,
           "plan_reserved_pct": round(reserved_plan / base * 100, 2) if total else Decimal(0),
           "awarded_total": all_awards, "awarded_reserved": reserved_awarded, "awarded_to_agpo": to_agpo,
           "awarded_to_agpo_pct_of_budget": round(to_agpo / base * 100, 2) if total else Decimal(0),
           "awarded_to_agpo_pct_of_awards": round(to_agpo / all_awards * 100, 2) if all_awards else Decimal(0),
           "by_group": by_group, "awards": rows}
    out["plan_meets_minimum"] = out["plan_reserved_pct"] >= mn
    out["shortfall"] = max(total * mn / 100 - to_agpo, Decimal(0))
    return out


def _csv(head, rows) -> bytes:
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\r\n")
    w.writerow(head)
    for r in rows:
        w.writerow(["" if v is None else (f"{v:.2f}" if isinstance(v, Decimal) else v) for v in r])
    return b.getvalue().encode()


def awards_csv(fy: int) -> bytes:
    """Awards for e-GP and the PPRA quarterly return."""
    rows = db.fetch_all("""SELECT t.tender_no, t.title, t.category, m.name method, t.estimate, t.award_value, t.awarded_at, t.agpo, t.agpo_group, t.po_no, t.contract_no,
                                  s.name, s.pin, b.supplier_id, (SELECT count(*) FROM proc_bids x WHERE x.tender_id=t.id AND NOT x.late) bids
                           FROM proc_tenders t JOIN proc_methods m ON m.code=t.method JOIN proc_bids b ON b.id=t.awarded_bid JOIN ap_suppliers s ON s.id=b.supplier_id
                           WHERE t.fy=%s AND t.status IN ('AWARDED','CONTRACTED') ORDER BY t.awarded_at""", (fy,))
    return _csv(["Tender Number", "Description", "Category", "Procurement Method", "Estimated Cost (KES)", "Awarded Amount (KES)", "Date of Award", "Bids Received",
                 "Successful Bidder", "Bidder KRA PIN", "AGPO Reserved", "AGPO Category of Bidder", "LPO/LSO", "Contract Number", "Quarter"],
                [[r["tender_no"], r["title"], r["category"], r["method"], C.d(r["estimate"]), C.d(r["award_value"]), r["awarded_at"].date() if r["awarded_at"] else "",
                  r["bids"], r["name"], r["pin"], "Yes" if r["agpo"] else "No", PQ.agpo_of(r["supplier_id"], fy) or "", r["po_no"] or "", r["contract_no"] or "",
                  f"Q{((r['awarded_at'].month - 7) % 12) // 3 + 1}" if r["awarded_at"] else ""] for r in rows])


def contracts_csv() -> bytes:
    from . import contracts as K
    rows = K.listing()
    return _csv(["Contract Number", "Title", "Contractor", "Tender Number", "Contract Value (KES)", "Current Value (KES)", "Variations %", "Start", "End",
                 "Performance Security Expiry", "Status", "LPO/LSO"],
                [[r["contract_no"], r["title"], r["supplier"], r["tender_no"] or "", C.d(r["value"]), C.d(r["current_value"]), r["varied_pct"], r["start_date"],
                  r["end_now"], r["security_expiry"] or "", r["status"], r["po_no"] or ""] for r in rows])


def overview(fy: int) -> dict:
    p = PL.get(fy)
    t = db.fetch_all("SELECT status, count(*) n, coalesce(sum(estimate),0) est, coalesce(sum(award_value),0) awarded FROM proc_tenders WHERE fy=%s GROUP BY 1", (fy,))
    from ..budgetctl import requisitions as RQ
    busy = {n for r in db.fetch_all("SELECT req_nos FROM proc_tenders WHERE status <> 'CANCELLED'") for n in r["req_nos"]}
    waiting = [{k: r.get(k) for k in ("id", "req_no", "title", "total", "dept", "decided_at", "fy")} for r in RQ.listing("APPROVED") if r["req_no"] not in busy][:100]
    return {"fy": fy, "plan": {k: p.get(k) for k in ("status", "total", "agpo_reserved", "agpo_pct", "version")}, "tenders": t, "agpo": {k: v for k, v in agpo(fy).items() if k != "awards"},
            "waiting": waiting}
