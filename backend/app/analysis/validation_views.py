"""Read-side queries for a validation run (the 'Pre-Billing Analysis' workbook)."""
from .. import db
from .prebilling import FLAG_LABELS
FLAG_LABELS_ALL = FLAG_LABELS

ISSUE_FLAGS = ["WATER_MISMATCH", "SEWER_MISMATCH", "LEVY_MISMATCH", "EXHAUSTER_MISMATCH"]


def _num(v):
    return float(v) if v is not None else None


def runs():
    rows = db.fetch_all(
        "SELECT id, period, prev_period, trigger, summary, created_at FROM validation_runs ORDER BY id DESC")
    return [{**r, "period": r["period"].isoformat(),
             "prev_period": r["prev_period"].isoformat() if r["prev_period"] else None,
             "created_at": r["created_at"].isoformat()} for r in rows]


def run(run_id: int):
    r = db.fetch_one("SELECT * FROM validation_runs WHERE id=%s", (run_id,))
    if not r:
        return None
    return {"id": r["id"], "period": r["period"].isoformat(),
            "prev_period": r["prev_period"].isoformat() if r["prev_period"] else None,
            "trigger": r["trigger"], "params": r["params"], "summary": r["summary"],
            "created_at": r["created_at"].isoformat(), "flag_labels": FLAG_LABELS}


_BASE = """
FROM validation_results r
JOIN validation_runs v ON v.id = r.run_id
JOIN billing_listing l ON l.stage='PRE' AND l.period=v.period AND l.acc_no=r.acc_no
WHERE r.run_id = %(run)s
"""
# same, plus the account's review for that month
_RBASE = _BASE.replace("WHERE r.run_id", "LEFT JOIN validation_reviews rv ON rv.period = v.period AND rv.acc_no = r.acc_no\nWHERE r.run_id")

# common harmless causes, recognised from the readings (see reviews.suggestion)
PATTERN_SQL = """CASE
  WHEN l.prev_rdg = 0 AND l.cur_rdg >= 0 AND abs(l.cur_rdg - l.consp) < 0.5 AND coalesce(r.prev_cur_rdg, 0) > 0 THEN 'METER_RESET'
  WHEN l.cur_rdg < l.prev_rdg AND l.prev_rdg >= 900
       AND abs((l.cur_rdg + power(10, length(floor(l.prev_rdg)::bigint::text)) - l.prev_rdg) - l.consp) <= 1 THEN 'METER_ROLLOVER'
  WHEN coalesce(rv.original_volume, l.water_billed) < 0 AND l.consp >= 0 THEN 'NEGATIVE_VOLUME'
END"""
PATTERNS = {"METER_RESET": "Meter reset to 0", "METER_ROLLOVER": "Meter rolled over", "NEGATIVE_VOLUME": "Negative volume in listing"}
OPEN_SQL = "array(SELECT unnest(r.flags) EXCEPT SELECT unnest(coalesce(rv.flags, '{}'::text[])))"


def _act_wat():
    from .. import refdata  # billed statuses and water services: Settings
    return refdata.sql_in(refdata.status_codes("billed")), refdata.sql_in(refdata.service_codes("water"))


def zone_analysis(run_id: int):
    """Reading completion and month-on-month variance per zone."""
    ACT, WAT = _act_wat()
    rows = db.fetch_all(
        f"""
        SELECT coalesce(l.zone,'(blank)') zone,
          count(*) FILTER (WHERE l.acc_status IN {ACT} AND l.service IN {WAT}) accounts,
          count(*) FILTER (WHERE l.acc_status IN {ACT} AND l.service IN {WAT} AND l.reading IS NOT NULL) read,
          count(*) FILTER (WHERE l.acc_status IN {ACT} AND upper(l.reading)='ACTUAL' AND l.service IN {WAT}) actual,
          count(*) FILTER (WHERE l.acc_status IN {ACT} AND upper(l.reading)='ESTIMATE' AND l.service IN {WAT}) estimate,
          count(*) FILTER (WHERE l.acc_status IN {ACT} AND upper(l.reading)='AVERAGE' AND l.service IN {WAT}) average,
          sum(l.water_billed) volume, sum(r.prev_water_billed) prev_volume,
          sum(l.water) water, sum(r.prev_water) prev_water,
          sum(l.sewer) sewer, sum(r.prev_sewer) prev_sewer,
          sum(l.total_bill) total, sum(r.prev_total) prev_total,
          sum(r.computed_water) computed_water, sum(r.computed_sewer) computed_sewer,
          count(*) FILTER (WHERE NOT (r.water_match AND r.sewer_match AND r.levy_match AND r.exhauster_match)) bill_issues
        {_BASE}
        GROUP BY 1 ORDER BY 1
        """, {"run": run_id})
    out = []
    for r in rows:
        d = {k: (_num(v) if k != "zone" else v) for k, v in r.items()}
        d["completion"] = d["read"] / d["accounts"] if d["accounts"] else None
        for k in ["volume", "water", "sewer", "total"]:
            p, c = d[f"prev_{k}"] or 0, d[k] or 0
            d[f"{k}_var"] = (c - p) / p if p else (None if c == 0 else 1.0)
        out.append(d)
    return out


def exceptions_matrix(run_id: int):
    """ESTIMATE readings of active accounts by exempt type x zone."""
    ACT, WAT = _act_wat()
    rows = db.fetch_all(
        f"""
        SELECT coalesce(l.exempt_type,'(none)') exempt_type, coalesce(l.zone,'(blank)') zone, count(*) n
        {_BASE} AND l.acc_status IN {ACT} AND upper(l.reading)='ESTIMATE'
        GROUP BY 1,2
        """, {"run": run_id})
    zones = sorted({r["zone"] for r in rows})
    types = {}
    for r in rows:
        types.setdefault(r["exempt_type"], {})[r["zone"]] = r["n"]
    matrix = [{"exempt_type": t, "counts": [types[t].get(z, 0) for z in zones],
               "total": sum(types[t].values())} for t in types]
    matrix.sort(key=lambda x: -x["total"])
    return {"zones": zones, "rows": matrix}


def note_breakdown(run_id: int):
    rows = db.fetch_all(
        f"""
        SELECT regexp_replace(r.billing_note, '_[0-9.]+$', '') note, count(*) n,
          sum(l.water) billed_water, sum(r.computed_water) computed_water,
          sum(l.sewer) billed_sewer, sum(r.computed_sewer) computed_sewer,
          count(*) FILTER (WHERE NOT r.water_match) water_mismatch,
          count(*) FILTER (WHERE NOT r.sewer_match) sewer_mismatch,
          count(*) FILTER (WHERE NOT r.levy_match) levy_mismatch
        {_BASE}
        GROUP BY 1 ORDER BY 2 DESC
        """, {"run": run_id})
    return [{k: (_num(v) if k != "note" else v) for k, v in r.items()} for r in rows]


RESULT_COLS = """
  r.acc_no, l.customer_name, l.zone, l.route, l.category, l.acc_status, r.prev_status, l.service,
  l.reading, r.prev_reading, l.exempt_type, l.prev_rdg, r.prev_cur_rdg, l.cur_rdg, l.consp, l.water_billed,
  r.prev_water_billed, r.water_billed_var, r.computed_consumption, r.consumption_match,
  l.water, r.computed_water, r.prev_water, r.water_var, l.sewer, r.computed_sewer, r.prev_sewer, r.sewer_var,
  l.sanitation_levy, r.computed_levy,
  l.others, r.computed_exhauster, l.total_bill, r.prev_total, r.total_var,
  r.billing_note, r.water_match, r.sewer_match, r.levy_match, r.exhauster_match, r.flags,
  r.register_method, r.register_volume, r.register_sewer,
  rv.status AS review_status, rv.reason AS review_reason, rv.comment AS review_comment, rv.reviewed_by,
  rv.reviewed_at, rv.corrected_volume, rv.original_volume, rv.flags AS reviewed_flags
"""
SORTABLE = {"acc_no", "zone", "route", "water", "sewer", "total_bill", "water_billed_var", "consp", "water_billed",
            "water_diff", "sewer_diff", "water_var", "sewer_var", "total_var"}


def results(run_id: int, zone=None, flag=None, note=None, q=None, issues_only=False,
            sort="acc_no", desc=False, page=1, size=50, limit=None, review=None, pattern=None, accs=None):
    where, params = [], {"run": run_id}
    if review == "open":          # at least one flag not covered by a review
        where.append(f"cardinality({OPEN_SQL}) > 0")
    elif review == "reconciled":
        where.append(f"rv.status = 'RECONCILED' AND cardinality({OPEN_SQL}) = 0")
    elif review == "to_fix":
        where.append("rv.status = 'TO_FIX'")
    elif review == "reviewed":
        where.append("rv.acc_no IS NOT NULL")
    if pattern:
        where.append(f"({PATTERN_SQL}) = %(pattern)s"); params["pattern"] = pattern
    if accs:
        where.append("r.acc_no = ANY(%(accs)s)"); params["accs"] = list(accs)
    if zone:
        where.append("l.zone = %(zone)s"); params["zone"] = zone
    if flag:
        where.append("%(flag)s = ANY(r.flags)"); params["flag"] = flag
    if note:
        where.append("r.billing_note LIKE %(note)s"); params["note"] = note + "%"
    if q:
        where.append("(r.acc_no ILIKE %(q)s OR l.customer_name ILIKE %(q)s OR l.meter_no ILIKE %(q)s)")
        params["q"] = f"%{q}%"
    if issues_only:
        where.append("r.flags && %(issue)s"); params["issue"] = ISSUE_FLAGS
    w = (" AND " + " AND ".join(where)) if where else ""
    sort = sort if sort in SORTABLE else "acc_no"
    order = {
        "water_diff": "abs(coalesce(l.water,0) - r.computed_water)",
        "sewer_diff": "abs(coalesce(l.sewer,0) - r.computed_sewer)",
        "water_billed_var": "r.water_billed_var", "water_var": "r.water_var", "sewer_var": "r.sewer_var",
        "total_var": "r.total_var",
    }.get(sort, f"l.{sort}" if sort != "acc_no" else "r.acc_no")
    order += " DESC NULLS LAST" if desc else " ASC"
    total = db.fetch_one(f"SELECT count(*) n {_RBASE}{w}", params)["n"]
    lim = f"LIMIT {int(limit)}" if limit else f"LIMIT {int(size)} OFFSET {(int(page) - 1) * int(size)}"
    rows = db.fetch_all(f"SELECT {RESULT_COLS}, {OPEN_SQL} AS open_flags, ({PATTERN_SQL}) AS pattern "
                        f"{_RBASE}{w} ORDER BY {order} {lim}", params)
    data = [{k: (_num(v) if v.__class__.__name__ == "Decimal" else v) for k, v in r.items()} for r in rows]
    return {"total": total, "page": page, "size": size, "rows": data}


def zones_for_run(run_id: int):
    return [r["zone"] for r in db.fetch_all(
        f"SELECT DISTINCT l.zone {_BASE} AND l.zone IS NOT NULL ORDER BY 1", {"run": run_id})]


def _reasons():
    from .. import reviews
    return reviews.REASONS


def review_counts(run_id: int):
    """Per flag: accounts flagged, still open, reconciled, to be fixed; plus recognised patterns."""
    flags = db.fetch_all(
        """SELECT f, count(*) total,
                   count(*) FILTER (WHERE rv.acc_no IS NULL OR NOT f = ANY(rv.flags)) open,
                   count(*) FILTER (WHERE rv.status = 'RECONCILED' AND f = ANY(rv.flags)) reconciled,
                   count(*) FILTER (WHERE rv.status = 'TO_FIX' AND f = ANY(rv.flags)) to_fix
            FROM validation_results r
            JOIN validation_runs v ON v.id = r.run_id
            CROSS JOIN LATERAL unnest(r.flags) f
            LEFT JOIN validation_reviews rv ON rv.period = v.period AND rv.acc_no = r.acc_no
            WHERE r.run_id = %(run)s GROUP BY f""", {"run": run_id})
    tot = db.fetch_one(
        f"""SELECT count(*) FILTER (WHERE cardinality({OPEN_SQL}) > 0) open_accounts,
                   count(*) FILTER (WHERE rv.status = 'RECONCILED') reconciled_accounts,
                   count(*) FILTER (WHERE rv.status = 'TO_FIX') to_fix_accounts,
                   count(*) FILTER (WHERE ({PATTERN_SQL}) = 'METER_RESET') meter_reset,
                   count(*) FILTER (WHERE ({PATTERN_SQL}) = 'METER_ROLLOVER') meter_rollover,
                   count(*) FILTER (WHERE ({PATTERN_SQL}) = 'NEGATIVE_VOLUME') negative_volume,
                   count(*) FILTER (WHERE ({PATTERN_SQL}) IS NOT NULL AND cardinality({OPEN_SQL}) > 0) patterns_open
            {_RBASE}""", {"run": run_id})
    return {"flags": {r["f"]: {k: int(r[k]) for k in ("total", "open", "reconciled", "to_fix")} for r in flags},
            "accounts": {k: int(v or 0) for k, v in tot.items()}, "pattern_labels": PATTERNS,
            "reasons": _reasons()}


def review_context(run_id: int, acc: str):
    """What the review panel shows: this month's result, 6 months of readings, a suggestion."""
    from .. import reviews
    res = results(run_id, accs=[acc], limit=1)["rows"]
    if not res:
        return None
    x = res[0]
    run_ = db.fetch_one("SELECT period FROM validation_runs WHERE id=%s", (run_id,))
    hist = db.fetch_all(
        """SELECT period, stage, acc_status, meter_no, prev_rdg, cur_rdg, consp, water_billed, water, sewer,
                  reading, exempt_type
           FROM billing_listing WHERE acc_no=%s AND period <= %s AND period >= %s - interval '6 months'
           ORDER BY period DESC, stage""", (acc, run_["period"], run_["period"]))
    hist = [{k: (_num(v) if v.__class__.__name__ == "Decimal" else (v.isoformat() if hasattr(v, "isoformat") else v))
             for k, v in h.items()} for h in hist]
    sug = reviews.suggestion({**x, "water_billed": x["original_volume"] if x.get("original_volume") is not None else x["water_billed"]})
    return {"result": x, "history": hist, "suggestion": sug, "reasons": reviews.REASONS,
            "flag_labels": FLAG_LABELS_ALL}
