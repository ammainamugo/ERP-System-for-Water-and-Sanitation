"""Per-financial-year assumptions: collection model, adjustment target, tolerance, reporting month."""
import copy
import json
from datetime import date

from .. import db
from . import periods

DEFAULTS = {
    "tolerance": 0.9,               # amber band for all KPIs unless a KPI sets its own
    "reporting_month": None,        # None = latest month with billing data
    "collection": {
        # Collection target for month t = current_rate x billing of month t-1  +  arrears collected in t.
        # Arrears collected: arrears_rate of the opening arrears per year (basis "annual", spread evenly
        # over 12 months) or per month of the arrears outstanding (basis "monthly").
        "current_rate": 0.95,
        "arrears_rate": 0.10,
        "arrears_basis": "annual",
        # 1 - current_rate of every month's billing is not collected and joins the arrears.
        # billing_basis: which billing the collection target is built on - "actual" (the month's actual
        # billing once known, budget before then) or "budget".
        "billing_basis": "actual",
        "opening_receivables": None,    # receivables at 30 June of the previous year
        "opening_billing": None,        # billing of June of the previous year (collected in July)
        "as_at": None,
    },
    "adjustments": {
        # Billing corrections (credits + debits, excluding payment transfers between accounts) should
        # stay within target_pct of the month's billing. Lower is better; amber up to 1/tolerance x target.
        "target_pct": 0.0025,
        "tolerance": 0.5,
    },
}


def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def get(fy: int) -> dict:
    row = db.fetch_one("SELECT data FROM perf_settings WHERE fy=%s", (fy,))
    s = _merge(DEFAULTS, row["data"] if row else {})
    return s


def save(fy: int, data: dict) -> dict:
    cur = get(fy)
    new = _merge(cur, data)
    with db.connect() as conn:
        conn.execute("INSERT INTO perf_settings (fy, data) VALUES (%s, %s) "
                     "ON CONFLICT (fy) DO UPDATE SET data = EXCLUDED.data", (fy, json.dumps(new, default=str)))
    return new


def reporting_month(fy: int) -> date:
    s = get(fy)
    if s.get("reporting_month"):
        return periods.parse_month(s["reporting_month"])
    row = db.fetch_one("SELECT max(period) m FROM sales WHERE period BETWEEN %s AND %s",
                       (periods.fy_start(fy), periods.fy_end(fy)))
    if row and row["m"]:
        return row["m"]
    today = date.today()
    return periods.first_of(min(today, periods.fy_end(fy)))
