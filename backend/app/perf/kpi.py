"""KPI engine: targets, actuals (monthly, cumulative, daily), traffic lights.

Traffic lights (tolerance t, default 0.9):
  higher is better  green actual >= target, amber actual >= t x target, red below
  lower is better   green actual <= target, amber actual <= target / t, red above
Performance index = actual / target (higher is better) or target / actual (lower is better),
so above 100% is always good.
"""
import re
from datetime import date

from fastapi import HTTPException

from .. import db
from ..analysis import aging
from . import auto, budget, finmodel, periods, phasing, settings

_rev = [0]          # bumped on every write to budgets / KPIs so cached results refresh
_cache: dict = {}


def bump():
    _rev[0] += 1
    _cache.clear()


TOKEN = re.compile(r"\{([^}@]+)(?:@(-?\d+))?\}")


# ------------------------------------------------------------------ register
def defs(dept: str | None = None, active_only=True):
    sql = "SELECT * FROM kpi_defs WHERE true"
    p = []
    if dept:
        sql += " AND dept=%s"
        p.append(dept)
    if active_only:
        sql += " AND active"
    return db.fetch_all(sql + " ORDER BY dept, sort, code", p)


def departments():
    return db.fetch_all("SELECT * FROM perf_departments ORDER BY sort")


# ------------------------------------------------------------------ sources
def line_codes(expr: str, ls: dict) -> list[str]:
    out = []
    for tok in [t.strip() for t in expr.split("+") if t.strip()]:
        if tok.startswith("@"):
            k, _, val = tok[1:].partition("=")
            if k == "billing":
                out += [c for c, ln in ls.items() if ln["is_billing"]]
            elif k in ("income", "expense", "capex"):
                out += [c for c, ln in ls.items() if ln["line_type"] == k.upper()]
            elif k == "dept":
                d, _, t = val.partition(":")
                out += [c for c, ln in ls.items() if ln["dept"] == d and ln["line_type"] == (t or "EXPENSE")]
            elif k == "grp":
                out += [c for c, ln in ls.items() if ln["grp"].lower() == val.lower()]
        elif tok in ls:
            out.append(tok)
    return out


def _effective_targets(fy: int, vid: int | None):
    """{code: [12]} - for each month the target of the latest approved version (or the given draft)."""
    rows = db.fetch_all("""SELECT t.kpi_code, t.month, t.value, t.version_id, v.status, v.id vid
                           FROM kpi_targets t JOIN budget_versions v ON v.id = t.version_id
                           WHERE v.fy = %s""", (fy,))
    cur = budget.current(fy)
    pick = vid or (cur["id"] if cur else None)
    best = {}
    for r in rows:
        if r["status"] == "DRAFT" and r["vid"] != pick:
            continue
        i = periods.month_index(r["month"])
        k = (r["kpi_code"], i)
        rank = (r["vid"] == pick, r["status"] != "SUPERSEDED", r["vid"])
        if k not in best or rank > best[k][0]:
            best[k] = (rank, None if r["value"] is None else float(r["value"]))
    out = {}
    for (code, i), (_, v) in best.items():
        out.setdefault(code, [None] * 12)[i] = v
    return out


def _manual(fy: int):
    rows = db.fetch_all("SELECT kpi_code, day, granularity, value FROM kpi_actuals WHERE day BETWEEN %s AND %s",
                        (periods.fy_start(fy), periods.fy_end(fy)))
    m, d = {}, {}
    for r in rows:
        i = periods.month_index(r["day"])
        v = None if r["value"] is None else float(r["value"])
        if r["granularity"] == "M":
            m.setdefault(r["kpi_code"], {})[i] = v
        else:
            d.setdefault(r["kpi_code"], {}).setdefault(i, {})[r["day"]] = v
    return m, d


def _agg(vals, agg):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    if agg == "SUM":
        return sum(vals)
    if agg == "LAST":
        return vals[-1]
    return sum(vals) / len(vals)


def _cum(vals, agg, upto=12):
    out = []
    for i in range(upto):
        out.append(_agg(vals[: i + 1], agg))
    return out + [None] * (12 - upto)


def _formula(expr: str, get, i: int):
    def sub(m):
        v = get(m.group(1).strip(), i + int(m.group(2) or 0))
        if v is None:
            raise ValueError
        return f"({v!r})"
    try:
        e = TOKEN.sub(sub, expr)
        if not re.fullmatch(r"[\d\s.+\-*/()eE]*", e):
            return None
        return float(eval(e, {"__builtins__": {}}, {}))  # noqa: S307 - digits and operators only
    except (ValueError, ZeroDivisionError, SyntaxError):
        return None


# ------------------------------------------------------------------ evaluation
class Engine:
    def __init__(self, fy: int, vid: int | None = None, with_prev=True):
        self.fy, self.vid = fy, vid
        self.v = budget.version(vid) if vid else budget.current(fy)
        self.ls = budget.line_months(self.v["id"]) if self.v else {}
        self.lact = budget.line_actuals(fy, self.ls) if self.ls else {}
        self.defs = {d["code"]: d for d in defs(active_only=False)}
        self.targets_in = _effective_targets(fy, self.v["id"] if self.v else None)
        self.man_m, self.man_d = _manual(fy)
        self.model = finmodel.collection_model(fy, self.v["id"]) if self.v else None
        self._a, self._t = {}, {}
        self.with_prev = with_prev
        self._prev = None
        self.rep = settings.reporting_month(fy)
        # actuals show up to the reporting month, or the current month if later (month-to-date figures)
        last = max(self.rep, periods.first_of(date.today()))
        self.upto = periods.month_index(last) if periods.fy_of(last) == fy else (11 if last > periods.fy_end(fy) else -1)

    # previous year (actuals only) for "last year" columns and @-1 in July
    def prev(self):
        if self._prev is None and self.with_prev:
            try:
                self._prev = Engine(self.fy - 1, with_prev=False)
            except Exception:  # noqa: BLE001
                self._prev = False
        return self._prev or None

    def _src_actual(self, d):
        code, src = d["code"], d["actual_source"] or ""
        if src.startswith("AUTO:receivables"):
            return self._receivables_actual(code)
        if src.startswith("AUTO:"):
            base = auto.monthly(self.fy, src[5:])
        elif src.startswith("BUDGET:"):
            codes = line_codes(src[7:], self.ls)
            base = []
            for i in range(12):
                vs = [self.lact[c][i] for c in codes if c in self.lact]
                base.append(sum(x for x in vs if x is not None) if any(x is not None for x in vs) else None)
        elif src.startswith("FORMULA:"):
            base = [_formula(src[8:], self.actual_at, i) for i in range(12)]
        else:
            base = [None] * 12
        out = list(base)
        man = self.man_m.get(code, {})
        days = self.man_d.get(code, {})
        for i in range(12):
            if i in man:
                out[i] = man[i]
            elif i in days:
                out[i] = _agg(list(days[i].values()), d["agg"])
        return out

    def _receivables_actual(self, code):
        """Entered month-end receivables (ERP) where available; other months rolled forward from the
        last known figure with billing - collections + adjustments."""
        r0, _ = finmodel.opening_receivables(self.fy)
        billed = auto.monthly(self.fy, "sales:billed")
        coll = auto.monthly(self.fy, "coll:total")
        adj = auto.monthly(self.fy, "adj:net_all")
        man = self.man_m.get(code, {})
        out, last = [], r0
        for i in range(12):
            if i in man and man[i] is not None:
                last = man[i]
                out.append(last)
            elif billed[i] is not None and coll[i] is not None:
                last = last + billed[i] - coll[i] + (adj[i] or 0.0)
                out.append(last)
            else:
                out.append(None)
        return out

    def actual(self, code):
        if code not in self._a:
            self._a[code] = [None] * 12          # guards against circular formulas
            d = self.defs.get(code)
            self._a[code] = self._src_actual(d) if d else [None] * 12
        return self._a[code]

    def actual_at(self, code, i):
        if i < 0:
            p = self.prev()
            return p.actual(code)[12 + i] if p and code in p.defs else None
        if i > 11:
            return None
        return self.actual(code)[i]

    def target(self, code):
        if code in self._t:
            return self._t[code]
        self._t[code] = [None] * 12
        d = self.defs.get(code)
        if not d:
            return self._t[code]
        src = d["target_source"] or ""
        entered = self.targets_in.get(code)
        if src.startswith("BUDGET:"):
            codes = line_codes(src[7:], self.ls)
            out = [sum(self.ls[c]["months"][i] for c in codes) if codes else None for i in range(12)]
            if entered and not any(out):          # year without line amounts (e.g. prior year): use entered targets
                out = entered
        elif src.startswith("MODEL:") and self.model:
            k = src[6:]
            m = self.model
            if k == "collections":
                out = m["collections_target"]
            elif k == "receivables":
                out = m["receivables_target"]
            elif k == "adjustments":
                out = m["adjustments_target"]
            elif k == "adj_pct":
                out = [m["adjustments_pct"]] * 12
            elif k == "coll_eff":
                pb = [m["opening_billing"]] + [m["billing_actual"][i] if m["billing_actual"][i] is not None else m["billing_budget"][i] for i in range(11)]
                out = [m["collections_target"][i] / pb[i] if pb[i] else None for i in range(12)]
            elif k.startswith("coll_region="):
                reg = k.split("=", 1)[1]
                out = self._regional_collection_target(reg)
            else:
                out = [None] * 12
        elif src.startswith("FORMULA:"):
            out = [_formula(src[8:], self.target_at, i) for i in range(12)]
        else:
            out = entered or [None] * 12
        if entered and src and not src.startswith(("MODEL:", "BUDGET:")):
            out = [entered[i] if entered[i] is not None else out[i] for i in range(12)]
        self._t[code] = list(out)
        return self._t[code]

    def _regional_collection_target(self, region):
        """Regional share of the collection target = the region's share of billing."""
        tot = self.model["collections_target"]
        reg_b = auto.monthly(self.fy, f"sales:billed:region={region}")
        all_b = self.model["billing_actual"]
        out = []
        for i in range(12):
            j = i - 1
            if j >= 0 and reg_b[j] and all_b[j]:
                share = reg_b[j] / all_b[j]
            else:
                sh = [reg_b[k] / all_b[k] for k in range(12) if reg_b[k] and all_b[k]]
                share = sum(sh) / len(sh) if sh else None
            out.append(tot[i] * share if share is not None else None)
        return out

    def target_at(self, code, i):
        if i < 0:
            if code == "FIN.5" and self.model:
                return self.model["opening_billing"]
            p = self.prev()
            return p.actual(code)[12 + i] if p and code in p.defs else None
        if i > 11:
            return None
        return self.target(code)[i]

    # cumulative ----------------------------------------------------------------
    def cumulative(self, code, part):
        d = self.defs[code]
        src = (d["actual_source"] if part == "actual" else d["target_source"]) or ""
        series = self.actual(code) if part == "actual" else self.target(code)
        upto = (self.upto + 1) if part == "actual" else 12
        if src.startswith("FORMULA:"):
            expr = src[8:]
            at = self.actual_at if part == "actual" else self.target_at

            def get_range(c, lo, hi):
                dd = self.defs.get(c)
                if not dd:
                    return None
                return _agg([at(c, j) for j in range(lo, hi + 1)], dd["agg"])
            out = [_formula_cum(expr, get_range, i) for i in range(upto)]
            return out + [None] * (12 - upto)
        if part == "actual":
            series = [series[i] if i <= self.upto else None for i in range(12)]
        return _cum(series, d["agg"], upto)


def _formula_cum(expr, get_range, i):
    """Formula on cumulative figures: {X} = X over months 0..i, {X@-1} = X over months -1..i-1."""
    def sub(m):
        s = int(m.group(2) or 0)
        v = get_range(m.group(1).strip(), s, i + s)
        if v is None:
            raise ValueError
        return f"({v!r})"
    try:
        e = TOKEN.sub(sub, expr)
        if not re.fullmatch(r"[\d\s.+\-*/()eE]*", e):
            return None
        return float(eval(e, {"__builtins__": {}}, {}))  # noqa: S307 - digits and operators only
    except (ValueError, ZeroDivisionError, SyntaxError):
        return None


def engine(fy: int, vid: int | None = None) -> Engine:
    key = (fy, vid, aging._data_version(), _rev[0])
    if key not in _cache:
        if len(_cache) > 6:
            _cache.pop(next(iter(_cache)))
        _cache[key] = Engine(fy, vid)
    return _cache[key]


def rag(actual, target, polarity, tol):
    """Traffic light. Works on the gap relative to the size of the target, so negative targets
    (e.g. a budgeted deficit) are judged the same way as positive ones."""
    if actual is None or target is None:
        return None
    tol = float(tol or 0.9)
    if target == 0:
        if polarity == "L":
            return "green" if actual <= 0 else "red"
        return None if actual == 0 else ("green" if actual > 0 else "red")
    gap = (actual - target) / abs(target)          # > 0: above target
    if polarity == "L":
        if gap <= 0:
            return "green"
        return "amber" if gap <= (1 / tol - 1) + 1e-12 else "red"
    if gap >= 0:
        return "green"
    return "amber" if -gap <= (1 - tol) + 1e-12 else "red"


def perf_index(actual, target, polarity):
    """Above 100% is always good."""
    if actual is None or target in (None, 0):
        return None
    if target > 0 and actual > 0:
        return target / actual if polarity == "L" else actual / target
    gap = (actual - target) / abs(target)
    return 1 - gap if polarity == "L" else 1 + gap


def _kind(d):
    s = d["actual_source"] or ""
    return "auto" if s.startswith("AUTO:") else "budget" if s.startswith("BUDGET:") else "formula" if s.startswith("FORMULA:") else "entered"


def row(e: Engine, d, i: int):
    code = d["code"]
    t, a = e.target(code), e.actual(code)
    ct, ca = e.cumulative(code, "target"), e.cumulative(code, "actual")
    tol = d["tolerance"]
    p = e.prev()
    pa = p.actual(code) if p and code in p.defs else [None] * 12
    a_i = a[i] if i <= e.upto else None
    entered = i in e.man_m.get(code, {}) or i in e.man_d.get(code, {})
    return {
        "code": code, "ref": d["ref"], "name": d["name"], "unit": d["unit"], "section": d["section"],
        "polarity": d["polarity"], "tolerance": float(tol), "agg": d["agg"], "kind": _kind(d), "entered": entered,
        "headline": d["headline"], "decimals": d["decimals"],
        "m_target": t[i], "m_actual": a_i, "m_pi": perf_index(a_i, t[i], d["polarity"]),
        "m_rag": rag(a_i, t[i], d["polarity"], tol),
        "c_target": ct[i], "c_actual": ca[i], "c_pi": perf_index(ca[i], ct[i], d["polarity"]),
        "c_rag": rag(ca[i], ct[i], d["polarity"], tol),
        "prev_month": pa[i], "prev_cum": _agg(pa[: i + 1], d["agg"]),
    }


def dashboard(dept: str, fy: int, month: date | None = None, vid: int | None = None):
    e = engine(fy, vid)
    month = month or e.rep
    i = periods.month_index(month)
    notes = {r["kpi_code"]: r for r in db.fetch_all(
        "SELECT kpi_code, comment, action FROM kpi_notes WHERE month=%s", (periods.first_of(month),))}
    rows = []
    for d in defs(dept):
        r = row(e, d, i)
        n = notes.get(d["code"])
        r["comment"], r["action"] = (n["comment"], n["action"]) if n else (None, None)
        rows.append(r)
    counts = {"green": 0, "amber": 0, "red": 0, "none": 0}
    for r in rows:
        counts[r["m_rag"] or "none"] += 1
    return {"dept": dept, "fy": fy, "month": periods.first_of(month), "reporting_month": e.rep,
            "version": budget.to_json(e.v) if e.v else None, "rows": rows, "counts": counts}


def detail(code: str, fy: int, month: date | None = None, vid: int | None = None):
    e = engine(fy, vid)
    d = e.defs.get(code)
    if not d:
        raise HTTPException(404, "KPI not found")
    month = periods.first_of(month or e.rep)
    i = periods.month_index(month)
    p = e.prev()
    t, a = e.target(code), e.actual(code)
    a = [a[k] if k <= e.upto else None for k in range(12)]
    out = {
        "def": budget.to_json(d), "kind": _kind(d), "months": periods.months(fy), "month": month,
        "target": t, "actual": a, "cum_target": e.cumulative(code, "target"), "cum_actual": e.cumulative(code, "actual"),
        "prev_actual": p.actual(code) if p and code in p.defs else [None] * 12,
        "rag": [rag(a[k], t[k], d["polarity"], d["tolerance"]) for k in range(12)],
        "row": row(e, d, i),
    }
    # daily view of the month
    dd = daily(e, d, month)
    out.update(dd)
    out["notes"] = budget.to_json(db.fetch_all("SELECT * FROM kpi_notes WHERE kpi_code=%s ORDER BY month", (code,)))
    out["entries"] = budget.to_json(db.fetch_all(
        "SELECT day, granularity, value, source, note, entered_by, entered_at FROM kpi_actuals "
        "WHERE kpi_code=%s AND day BETWEEN %s AND %s ORDER BY day", (code, periods.fy_start(fy), periods.fy_end(fy))))
    return out


def daily(e: Engine, d, month: date):
    """Daily target (phased) and actual for one KPI and month, with month-to-date running totals."""
    i = periods.month_index(month)
    code, src = d["code"], d["actual_source"] or ""
    days = periods.days_in(month)
    tgt = e.target(code)[i]
    if d["agg"] == "SUM":
        tday = phasing.spread(tgt, d["phasing"], month) if tgt is not None else {}
    else:
        tday = {x: tgt for x in days} if tgt is not None else {}
    act, how = {}, None
    if code in e.man_d and i in e.man_d[code]:
        act, how = e.man_d[code][i], "entered daily"
    elif src.startswith("AUTO:") and auto.is_daily(src[5:]) and i not in e.man_m.get(code, {}):
        act, how = auto.daily(e.fy, src[5:], month), "billing data"
    elif src.startswith("BUDGET:") and i not in e.man_m.get(code, {}):
        codes = line_codes(src[7:], e.ls)
        for c in codes:
            _, la = budget.line_daily(e.fy, e.ls[c], month)
            for k, v in la.items():
                act[k] = act.get(k, 0.0) + v
        how = "budget-line actuals" if act else None
    series, ct, ca = [], 0.0, 0.0
    has_act = bool(act)
    for x in days:
        tv, av = tday.get(x), act.get(x) if has_act else None
        if d["agg"] == "SUM":
            ct += tv or 0.0
            if av is not None:
                ca += av
        series.append({"day": x, "target": tv, "actual": av,
                       "mtd_target": ct if d["agg"] == "SUM" else tv,
                       "mtd_actual": (ca if d["agg"] == "SUM" else av) if has_act and x <= max(act) else None})
    return {"daily": series, "daily_source": how, "phasing": d["phasing"]}


# ------------------------------------------------------------------ writes
KIND_LABEL = {"auto": "the billing data", "budget": "the budget lines", "formula": "a formula"}


def is_locked(d) -> bool:
    """Indicators the system works out (billing data, budget lines, formulas) cannot be typed in."""
    return bool(d and d["actual_source"])


def save_actual(code: str, day, value, granularity: str, note: str | None, by: str | None, source="MANUAL"):
    if source in ("MANUAL", "IMPORT"):
        d = db.fetch_one("SELECT code, name, actual_source FROM kpi_defs WHERE code=%s", (code,))
        if not d:
            raise HTTPException(404, f"Unknown indicator {code}")
        if is_locked(d):
            raise HTTPException(400, f"{d['name']} is worked out from {KIND_LABEL[_kind(d)]} and cannot be typed in.")
    if granularity == "M":
        day = periods.parse_month(day)
    elif not isinstance(day, date):
        day = date.fromisoformat(str(day)[:10])
    if value is None or value == "":
        db.execute("DELETE FROM kpi_actuals WHERE kpi_code=%s AND day=%s AND granularity=%s", (code, day, granularity))
    else:
        db.execute("INSERT INTO kpi_actuals (kpi_code, day, granularity, value, source, note, entered_by) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (kpi_code, day, granularity) DO UPDATE SET "
                   "value=EXCLUDED.value, source=EXCLUDED.source, note=EXCLUDED.note, entered_by=EXCLUDED.entered_by, "
                   "entered_at=now()", (code, day, granularity, float(value), source, note, by))
    bump()


def save_target(code: str, month, value, vid: int):
    d = db.fetch_one("SELECT name, target_source FROM kpi_defs WHERE code=%s", (code,))
    if d and d["target_source"]:
        raise HTTPException(400, f"The target for {d['name']} is worked out ({d['target_source']}) and cannot be typed in.")
    v = budget.version(vid)
    m = periods.parse_month(month)
    if v["status"] != "DRAFT":
        raise HTTPException(400, "Targets of an approved budget are read-only. Start a revision to change them.")
    if periods.month_index(m) < budget.locked_before(v):
        raise HTTPException(400, "Months before the revision's effective month cannot change.")
    if value is None or value == "":
        db.execute("DELETE FROM kpi_targets WHERE kpi_code=%s AND month=%s AND version_id=%s", (code, m, vid))
    else:
        db.execute("INSERT INTO kpi_targets (kpi_code, month, version_id, value) VALUES (%s,%s,%s,%s) "
                   "ON CONFLICT (kpi_code, month, version_id) DO UPDATE SET value=EXCLUDED.value",
                   (code, m, vid, float(value)))
    bump()


def save_note(code: str, month, comment: str | None, action: str | None, by: str | None):
    m = periods.parse_month(month)
    db.execute("INSERT INTO kpi_notes (kpi_code, month, comment, action, updated_by) VALUES (%s,%s,%s,%s,%s) "
               "ON CONFLICT (kpi_code, month) DO UPDATE SET comment=EXCLUDED.comment, action=EXCLUDED.action, "
               "updated_by=EXCLUDED.updated_by, updated_at=now()", (code, m, comment, action, by))


EDITABLE = ("name", "unit", "section", "polarity", "tolerance", "agg", "phasing", "actual_source", "target_source",
            "decimals", "owner", "notes", "active", "headline", "sort", "ref")


def update_def(code: str, data: dict):
    sets = {k: v for k, v in data.items() if k in EDITABLE}
    if not sets:
        return
    if "polarity" in sets and sets["polarity"] not in ("H", "L"):
        raise HTTPException(400, "Polarity is H (higher is better) or L (lower is better).")
    if "agg" in sets and sets["agg"] not in ("SUM", "AVG", "LAST"):
        raise HTTPException(400, "Aggregation is SUM, AVG or LAST.")
    if "unit" in sets:
        from ..units import normalize
        sets["unit"] = normalize(sets["unit"])
    cols = ", ".join(f"{k}=%s" for k in sets)
    db.execute(f"UPDATE kpi_defs SET {cols} WHERE code=%s", (*sets.values(), code))
    bump()


def create_def(data: dict):
    code = (data.get("code") or "").strip()
    if not code or not data.get("dept") or not data.get("name"):
        raise HTTPException(400, "A KPI needs a code, a department and a name.")
    db.execute("INSERT INTO kpi_defs (code, dept, name, section, unit, polarity, agg, sort) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
               (code, data["dept"], data["name"], data.get("section"), __import__("app.units", fromlist=["normalize"]).normalize(data.get("unit")), data.get("polarity", "H"),
                data.get("agg", "SUM"), int(data.get("sort") or 999)))
    bump()
