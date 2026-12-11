"""Budget preparation: from departmental budgets to the company-wide budget.

The flow follows the budget workbooks (the departments' bills of quantities, the Calculation
sheets and the BUDGET sheet):

  1. Finance opens a budget cycle for the coming year: guidelines, assumptions (inflation,
     salary increment, tariff change, growth) and a spending ceiling per department.
  2. Each department builds its budget item by item - description, site, unit, quantity, unit
     cost, times a year, the month(s) it falls in, priority, funding and justification - and
     each item rolls up to a line of the chart of accounts (the budget monitoring lines). The
     department sees each line's last-year actual, this year's budget and this year's actual
     to date projected to the full year.
  3. Workflow: DRAFT -> SUBMITTED (head of department) -> REVIEWED (Finance, who may recommend
     a different amount per item) -> APPROVED (management). Finance or management can return
     it to the department with a comment; every step is logged.
  4. Consolidation adds the approved items up by line and month into the company budget: a
     draft ORIGINAL budget for the year, which is then approved on the Budget page like any
     other budget (and becomes the basis for the dashboards' targets and monitoring).
"""

from fastapi import HTTPException

from .. import db
from . import budget, kpi, periods, settings

STATUSES = ["DRAFT", "SUBMITTED", "RETURNED", "REVIEWED", "APPROVED"]
EDITABLE = {"DRAFT", "RETURNED"}                 # the department can change its items
FINANCE_EDITABLE = {"SUBMITTED", "REVIEWED"}     # Finance can set recommended amounts
ACTIONS = {
    # action: (allowed from, to, label)
    "submit": ({"DRAFT", "RETURNED"}, "SUBMITTED", "Submitted to Finance"),
    "review": ({"SUBMITTED"}, "REVIEWED", "Reviewed by Finance"),
    "approve": ({"REVIEWED"}, "APPROVED", "Approved by management"),
    "return": ({"SUBMITTED", "REVIEWED", "APPROVED"}, "RETURNED", "Returned to the department"),
    "reopen": ({"APPROVED"}, "REVIEWED", "Re-opened for review"),
}
PHASINGS = {
    "even": "Equal each month",
    "calendar": "By days in the month",
    "quarterly": "Quarterly (Jul, Oct, Jan, Apr)",
    "once": "Once, in one month",
    "pattern": "Like this year's monthly pattern",
    "custom": "Typed month by month",
}
DEFAULT_ASSUMPTIONS = {"inflation_pct": 5.0, "salary_increment_pct": 3.0, "tariff_change_pct": 0.0,
                       "connection_growth_pct": 4.0, "revenue_growth_pct": 5.0}
KIND_OF = {"EXPENSE": "OPEX", "CAPEX": "CAPEX", "INCOME": "INCOME"}


def _f(x):
    return float(x) if x is not None else None


# ------------------------------------------------------------------ cycles
def cycles():
    return db.fetch_all("SELECT * FROM prep_cycles ORDER BY fy DESC, id DESC")


def cycle(cid: int):
    c = db.fetch_one("SELECT * FROM prep_cycles WHERE id=%s", (cid,))
    if not c:
        raise HTTPException(404, "Budget cycle not found")
    return c


def create_cycle(data: dict, by: str | None):
    fy = int(data["fy"])
    if db.fetch_one("SELECT 1 FROM prep_cycles WHERE fy=%s AND status='OPEN'", (fy,)):
        raise HTTPException(400, f"A budget cycle for FY {periods.fy_label(fy)} is already open.")
    if not _template_version(fy):
        raise HTTPException(400, "No approved budget to take the chart of accounts from.")
    a = {**DEFAULT_ASSUMPTIONS, **(data.get("assumptions") or {})}
    import json
    row = db.fetch_one(
        "INSERT INTO prep_cycles (fy, name, deadline, guidelines, assumptions, created_by) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
        (fy, data.get("name") or f"Budget {periods.fy_label(fy)}", data.get("deadline") or None,
         data.get("guidelines"), json.dumps(a), by))
    cid = row["id"]
    for d in kpi.departments():
        db.execute("INSERT INTO prep_submissions (cycle_id, dept) VALUES (%s,%s) ON CONFLICT DO NOTHING", (cid, d["code"]))
    if data.get("ceilings_from_budget", True):
        _ceilings_from_budget(cid, fy, a)
    return cycle(cid)


def update_cycle(cid: int, data: dict):
    import json
    c = cycle(cid)
    a = {**c["assumptions"], **(data.get("assumptions") or {})}
    db.execute("UPDATE prep_cycles SET name=%s, deadline=%s, guidelines=%s, assumptions=%s, status=%s WHERE id=%s",
               (data.get("name", c["name"]), data.get("deadline", c["deadline"]) or None,
                data.get("guidelines", c["guidelines"]), json.dumps(a), data.get("status", c["status"]), cid))
    for dept, kinds in (data.get("ceilings") or {}).items():
        for kind, amt in kinds.items():
            if amt is None or amt == "":
                db.execute("DELETE FROM prep_ceilings WHERE cycle_id=%s AND dept=%s AND kind=%s", (cid, dept, kind))
            else:
                db.execute("INSERT INTO prep_ceilings (cycle_id, dept, kind, amount) VALUES (%s,%s,%s,%s) "
                           "ON CONFLICT (cycle_id, dept, kind) DO UPDATE SET amount=EXCLUDED.amount",
                           (cid, dept, kind, float(amt)))
    return cycle(cid)


def _ceilings_from_budget(cid: int, fy: int, a: dict):
    """Starting ceilings: this year's budget per department, raised by inflation."""
    v = _template_version(fy)
    up = 1 + float(a.get("inflation_pct") or 0) / 100
    for r in db.fetch_all(
            """SELECT dept, line_type, sum((SELECT sum(x) FROM unnest(months) x)) total FROM budget_lines
               WHERE version_id=%s AND dept IS NOT NULL AND line_type IN ('EXPENSE','CAPEX') GROUP BY 1, 2""",
            (v["id"],)):
        db.execute("INSERT INTO prep_ceilings (cycle_id, dept, kind, amount) VALUES (%s,%s,%s,%s) "
                   "ON CONFLICT DO NOTHING", (cid, r["dept"], KIND_OF[r["line_type"]], round(float(r["total"] or 0) * up, -3)))


def ceilings(cid: int) -> dict:
    out: dict = {}
    for r in db.fetch_all("SELECT dept, kind, amount FROM prep_ceilings WHERE cycle_id=%s", (cid,)):
        out.setdefault(r["dept"], {})[r["kind"]] = float(r["amount"])
    return out


# ------------------------------------------------------------------ chart of accounts and baselines
def _template_version(fy: int):
    """The chart of accounts comes from the budget in force for the year before (else the latest approved)."""
    return budget.current(fy - 1) or db.fetch_one(
        "SELECT * FROM budget_versions WHERE status='APPROVED' ORDER BY fy DESC, id DESC LIMIT 1")


def chart(fy: int):
    v = _template_version(fy)
    return budget.lines(v["id"]) if v else []


_base_cache: dict = {}


def baselines(fy: int) -> dict:
    """Per line: last year's actual, this year's budget, this year's actual to date and its full-year projection,
    and this year's monthly shape (for the 'pattern' phasing)."""
    from ..analysis.aging import _data_version
    key = (fy, _data_version(), db.fetch_one("SELECT count(*) n, max(entered_at) t FROM line_actuals")["t"])
    if key in _base_cache:
        return _base_cache[key]
    cur_fy, prev_fy = fy - 1, fy - 2
    ls = {ln["code"]: ln for ln in chart(fy)}
    out = {c: {"prev_actual": None, "cur_budget": ls[c]["total"], "cur_ytd": None, "cur_projection": None,
               "months_elapsed": 0, "shape": None} for c in ls}
    rm = settings.reporting_month(cur_fy)
    n = periods.month_index(rm) + 1 if rm and periods.fy_of(rm) == cur_fy else 0
    try:
        acts = budget.line_actuals(cur_fy, ls)
    except Exception:
        acts = {}
    for c, ln in ls.items():
        a = acts.get(c) or [None] * 12
        got = [x for x in a[:n] if x is not None]
        if got:
            ytd = sum(got)
            out[c].update(cur_ytd=ytd, months_elapsed=n, cur_projection=ytd / n * 12)
        tot = sum(ln["months"]) or 0
        out[c]["shape"] = [m / tot for m in ln["months"]] if tot else None
    pv = budget.current(prev_fy)
    if pv:
        try:
            pacts = budget.line_actuals(prev_fy, {ln["code"]: ln for ln in budget.lines(pv["id"])})
            for c in out:
                vals = [x for x in (pacts.get(c) or []) if x is not None]
                if vals:
                    out[c]["prev_actual"] = sum(vals)
        except Exception:
            pass
    if len(_base_cache) > 4:
        _base_cache.clear()
    _base_cache[key] = out
    return out


# ------------------------------------------------------------------ phasing
def spread(amount: float, phasing: str, fy: int, phase_month=None, custom=None, shape=None) -> list[float]:
    ms = periods.months(fy)
    if phasing == "custom" and custom:
        return [float(x or 0) for x in (list(custom) + [0] * 12)[:12]]
    if phasing == "once":
        m = int(phase_month or 0)
        return [amount if i == m else 0.0 for i in range(12)]
    if phasing == "quarterly":
        return [amount / 4 if i in (0, 3, 6, 9) else 0.0 for i in range(12)]
    if phasing == "calendar":
        days = [len(periods.days_in(m)) for m in ms]
        t = sum(days)
        return [amount * d / t for d in days]
    if phasing == "pattern" and shape and abs(sum(shape) - 1) < 1e-6:
        return [amount * s for s in shape]
    return [amount / 12] * 12


# ------------------------------------------------------------------ submissions
def submissions(cid: int):
    c = cycle(cid)
    names = {d["code"]: d["name"] for d in kpi.departments()}
    ceil = ceilings(cid)
    rows = db.fetch_all(
        """SELECT s.*, count(i.id) items,
                  coalesce(sum(i.amount), 0) proposed,
                  coalesce(sum(coalesce(i.finance_amount, i.amount)), 0) recommended,
                  (SELECT a.acted_at FROM prep_actions a WHERE a.submission_id = s.id ORDER BY a.id DESC LIMIT 1) last_action_at
           FROM prep_submissions s LEFT JOIN prep_items i ON i.submission_id = s.id
           WHERE s.cycle_id=%s GROUP BY s.id ORDER BY s.id""", (cid,))
    ls = {ln["code"]: ln for ln in chart(c["fy"])}
    by_kind = {}
    for r in db.fetch_all(
            """SELECT s.dept, i.line_code, sum(i.amount) p, sum(coalesce(i.finance_amount, i.amount)) r
               FROM prep_items i JOIN prep_submissions s ON s.id = i.submission_id WHERE s.cycle_id=%s GROUP BY 1, 2""",
            (cid,)):
        k = KIND_OF.get(ls.get(r["line_code"], {}).get("line_type"), "OPEX")
        d = by_kind.setdefault(r["dept"], {})
        d[k] = d.get(k, 0) + float(r["r"] or 0)
    for r in rows:
        r["dept_name"] = names.get(r["dept"], r["dept"])
        r["ceiling"] = ceil.get(r["dept"], {})
        r["by_kind"] = by_kind.get(r["dept"], {})
        r["proposed"], r["recommended"] = float(r["proposed"]), float(r["recommended"])
    return rows


def submission(cid: int, dept: str):
    s = db.fetch_one("SELECT * FROM prep_submissions WHERE cycle_id=%s AND dept=%s", (cid, dept))
    if not s:
        cycle(cid)
        db.execute("INSERT INTO prep_submissions (cycle_id, dept) VALUES (%s,%s) ON CONFLICT DO NOTHING", (cid, dept))
        s = db.fetch_one("SELECT * FROM prep_submissions WHERE cycle_id=%s AND dept=%s", (cid, dept))
    return s


def _sub(sid: int):
    s = db.fetch_one("SELECT s.*, c.fy, c.status cycle_status FROM prep_submissions s JOIN prep_cycles c ON c.id = s.cycle_id "
                     "WHERE s.id=%s", (sid,))
    if not s:
        raise HTTPException(404, "Submission not found")
    return s


def items(sid: int):
    rows = db.fetch_all("SELECT * FROM prep_items WHERE submission_id=%s ORDER BY sort, id", (sid,))
    for r in rows:
        r["months"] = [float(x) for x in r["months"]]
        for k in ("qty", "unit_cost", "times", "amount", "finance_amount"):
            r[k] = _f(r[k])
    return rows


def detail(cid: int, dept: str):
    c = cycle(cid)
    s = submission(cid, dept)
    ls = chart(c["fy"])
    base = baselines(c["fy"])
    its = items(s["id"])
    used = {}
    for it in its:
        u = used.setdefault(it["line_code"], {"proposed": 0.0, "recommended": 0.0, "items": 0})
        u["proposed"] += it["amount"]
        u["recommended"] += it["finance_amount"] if it["finance_amount"] is not None else it["amount"]
        u["items"] += 1
    lines = []
    for ln in ls:
        if ln["dept"] == dept or ln["code"] in used:
            lines.append({"code": ln["code"], "name": ln["name"], "section": ln["section"], "grp": ln["grp"],
                          "line_type": ln["line_type"], "dept": ln["dept"], "auto_source": ln["auto_source"],
                          **base.get(ln["code"], {}), **used.get(ln["code"], {"proposed": 0.0, "recommended": 0.0, "items": 0})})
    acts = db.fetch_all("SELECT * FROM prep_actions WHERE submission_id=%s ORDER BY id DESC", (s["id"],))
    names = {d["code"]: d["name"] for d in kpi.departments()}
    return {"cycle": c, "submission": s, "dept": dept, "dept_name": names.get(dept, dept), "items": its,
            "lines": lines, "chart": [{"code": ln["code"], "name": ln["name"], "line_type": ln["line_type"],
                                       "section": ln["section"], "grp": ln["grp"], "dept": ln["dept"]} for ln in ls],
            "ceiling": ceilings(cid).get(dept, {}), "actions": acts, "phasings": PHASINGS,
            "editable": s["status"] in EDITABLE and c["status"] == "OPEN",
            "finance_editable": s["status"] in FINANCE_EDITABLE and c["status"] == "OPEN",
            "months": periods.months(c["fy"]), "fy_label": periods.fy_label(c["fy"])}


def _clean_item(data: dict, fy: int, line_codes: dict, base: dict) -> dict:
    code = str(data.get("line_code") or "").strip().upper()
    if code not in line_codes:
        raise HTTPException(400, f"Unknown budget line {code!r}")
    desc = str(data.get("description") or "").strip()
    if not desc:
        raise HTTPException(400, "Each item needs a description.")
    ph = data.get("phasing") or "even"
    if ph not in PHASINGS:
        raise HTTPException(400, f"Unknown spread {ph!r}")

    def num(k, d):
        v = data.get(k)
        if v is None or v == "":
            return d
        try:
            return float(str(v).replace(",", ""))
        except ValueError:
            raise HTTPException(400, f"{k.replace('_', ' ')}: {v!r} is not a number") from None
    qty, uc, times = num("qty", 1.0), num("unit_cost", 0.0), num("times", 1.0)
    custom = data.get("months") if ph == "custom" else None
    if custom:
        months = [float(str(x).replace(",", "")) if x not in (None, "") else 0.0 for x in (list(custom) + [0] * 12)[:12]]
        amount = sum(months)
    else:
        amount = qty * uc * times
        pm = data.get("phase_month")
        months = spread(amount, ph, fy, pm, None, base.get(code, {}).get("shape"))
    pm = data.get("phase_month")
    return {"line_code": code, "description": desc, "site": data.get("site") or None, "unit": data.get("unit") or None,
            "qty": qty, "unit_cost": uc, "times": times, "amount": round(amount, 2), "phasing": ph,
            "phase_month": int(pm) if pm not in (None, "") else None, "months": [round(m, 2) for m in months],
            "priority": data.get("priority") or None, "funding": data.get("funding") or None,
            "impact": data.get("impact") or None, "justification": data.get("justification") or None,
            "procurement": bool(data.get("procurement"))}


def save_item(sid: int, data: dict, by: str | None, item_id: int | None = None):
    s = _sub(sid)
    if s["cycle_status"] != "OPEN":
        raise HTTPException(400, "The budget cycle is closed.")
    if s["status"] not in EDITABLE:
        raise HTTPException(400, f"The submission is {s['status'].lower()}; it can only be changed after it is returned to the department.")
    ls = {ln["code"]: ln for ln in chart(s["fy"])}
    it = _clean_item(data, s["fy"], ls, baselines(s["fy"]))
    cols = list(it.keys())
    if item_id:
        old = db.fetch_one("SELECT id FROM prep_items WHERE id=%s AND submission_id=%s", (item_id, sid))
        if not old:
            raise HTTPException(404, "Item not found")
        db.execute(f"UPDATE prep_items SET {', '.join(f'{k}=%s' for k in cols)}, updated_by=%s, updated_at=now() WHERE id=%s",
                   [it[k] for k in cols] + [by, item_id])
        rid = item_id
    else:
        srt = db.fetch_one("SELECT coalesce(max(sort), 0) + 1 n FROM prep_items WHERE submission_id=%s", (sid,))["n"]
        rid = db.fetch_one(f"INSERT INTO prep_items (submission_id, {', '.join(cols)}, sort, updated_by) VALUES "
                           f"(%s, {', '.join(['%s'] * len(cols))}, %s, %s) RETURNING id",
                           [sid] + [it[k] for k in cols] + [srt, by])["id"]
    _touch(sid, by)
    return next(i for i in items(sid) if i["id"] == rid)


def delete_item(sid: int, item_id: int, by: str | None):
    s = _sub(sid)
    if s["status"] not in EDITABLE or s["cycle_status"] != "OPEN":
        raise HTTPException(400, "Items can only be removed while the submission is with the department.")
    db.execute("DELETE FROM prep_items WHERE id=%s AND submission_id=%s", (item_id, sid))
    _touch(sid, by)


def finance_amount(sid: int, item_id: int, amount, note: str | None, by: str | None):
    s = _sub(sid)
    if s["status"] not in FINANCE_EDITABLE or s["cycle_status"] != "OPEN":
        raise HTTPException(400, "Finance can recommend amounts once the submission is submitted, until it is approved.")
    db.execute("UPDATE prep_items SET finance_amount=%s, finance_note=%s, updated_by=%s, updated_at=now() "
               "WHERE id=%s AND submission_id=%s",
               (None if amount in (None, "") else float(amount), note or None, by, item_id, sid))
    _touch(sid, by)


def _touch(sid: int, by):
    db.execute("UPDATE prep_submissions SET updated_by=%s, updated_at=now() WHERE id=%s", (by, sid))


def act(sid: int, action: str, comment: str | None, by: str | None):
    s = _sub(sid)
    if action not in ACTIONS:
        raise HTTPException(400, f"Unknown action {action}")
    if s["cycle_status"] != "OPEN":
        raise HTTPException(400, "The budget cycle is closed.")
    allowed, to, _ = ACTIONS[action]
    if s["status"] not in allowed:
        raise HTTPException(400, f"A {s['status'].lower()} submission cannot be {ACTIONS[action][2].lower()}.")
    if action == "return" and not (comment or "").strip():
        raise HTTPException(400, "Say why it is returned, so the department knows what to change.")
    if action == "submit" and not db.fetch_one("SELECT 1 FROM prep_items WHERE submission_id=%s", (sid,)):
        raise HTTPException(400, "Add at least one item before submitting.")
    if not (by or "").strip():
        raise HTTPException(400, "Type your name - each step records who took it.")
    db.execute("UPDATE prep_submissions SET status=%s, updated_by=%s, updated_at=now() WHERE id=%s", (to, by, sid))
    db.execute("INSERT INTO prep_actions (submission_id, action, from_status, to_status, comment, acted_by) "
               "VALUES (%s,%s,%s,%s,%s,%s)", (sid, action, s["status"], to, comment, by))
    return _sub(sid)


# ------------------------------------------------------------------ consolidation
def consolidation(cid: int, include: str = "APPROVED"):
    """Company-wide view: every line with what each department asks for (proposed) and what Finance
    recommends, the year before and this year, and the totals that make the income statement."""
    c = cycle(cid)
    ls = chart(c["fy"])
    base = baselines(c["fy"])
    states = {"APPROVED": ("APPROVED",), "REVIEWED": ("REVIEWED", "APPROVED"),
              "ALL": tuple(STATUSES)}.get(include, ("APPROVED",))
    rows = db.fetch_all(
        """SELECT i.line_code, s.dept, s.status, i.amount, coalesce(i.finance_amount, i.amount) rec, i.months
           FROM prep_items i JOIN prep_submissions s ON s.id = i.submission_id WHERE s.cycle_id=%s""", (cid,))
    per = {}
    for r in rows:
        p = per.setdefault(r["line_code"], {"proposed": 0.0, "recommended": 0.0, "included": 0.0,
                                            "months": [0.0] * 12, "depts": {}})
        amt, rec = float(r["amount"]), float(r["rec"])
        p["proposed"] += amt
        p["recommended"] += rec
        p["depts"][r["dept"]] = p["depts"].get(r["dept"], 0) + rec
        if r["status"] in states:
            p["included"] += rec
            scale = rec / amt if amt else 0
            for i, m in enumerate(r["months"]):
                p["months"][i] += float(m) * scale
    out, totals = [], {}
    for ln in ls:
        p = per.get(ln["code"], {"proposed": 0.0, "recommended": 0.0, "included": 0.0, "months": [0.0] * 12, "depts": {}})
        b = base.get(ln["code"], {})
        out.append({"code": ln["code"], "name": ln["name"], "section": ln["section"], "grp": ln["grp"],
                    "line_type": ln["line_type"], "dept": ln["dept"], **p,
                    "prev_actual": b.get("prev_actual"), "cur_budget": b.get("cur_budget"),
                    "cur_projection": b.get("cur_projection")})
        t = totals.setdefault(ln["line_type"], {k: 0.0 for k in ("proposed", "recommended", "included", "cur_budget",
                                                                  "cur_projection", "prev_actual")})
        for k in t:
            t[k] += float(out[-1].get(k) or 0)
    surplus = {k: totals.get("INCOME", {}).get(k, 0) - totals.get("EXPENSE", {}).get(k, 0)
               for k in ("proposed", "recommended", "included", "cur_budget", "cur_projection", "prev_actual")}
    subs = submissions(cid)
    return {"cycle": c, "fy_label": periods.fy_label(c["fy"]), "include": include, "lines": out, "totals": totals,
            "surplus": surplus, "submissions": subs, "months": periods.months(c["fy"]),
            "version": budget.version(c["version_id"]) if c["version_id"] else None,
            "status_counts": {st: sum(1 for s in subs if s["status"] == st) for st in STATUSES}}


def consolidate(cid: int, by: str | None, include: str = "APPROVED"):
    """Create (or refresh) the draft company budget for the year from the included submissions."""
    c = cycle(cid)
    cons = consolidation(cid, include)
    if not any(r["included"] for r in cons["lines"]):
        raise HTTPException(400, "No approved items to consolidate yet." if include == "APPROVED" else "No items to consolidate yet.")
    tmpl = _template_version(c["fy"])
    fy = c["fy"]
    v = budget.version(c["version_id"]) if c["version_id"] else None
    if v and v["status"] != "DRAFT":
        raise HTTPException(400, "The consolidated budget has already been approved; start a revision on the Budget page to change it.")
    if not v and db.fetch_one("SELECT 1 FROM budget_versions WHERE fy=%s AND status='DRAFT'", (fy,)):
        raise HTTPException(400, f"There is already a draft budget for FY {periods.fy_label(fy)} - approve or delete it first.")
    tl = {ln["code"]: ln for ln in budget.lines(tmpl["id"])}
    with db.connect() as conn:
        if not v:
            vid = conn.execute(
                "INSERT INTO budget_versions (fy, name, kind, status, notes, created_by, reference) "
                "VALUES (%s,%s,'ORIGINAL','DRAFT',%s,%s,%s) RETURNING id",
                (fy, f"Budget {periods.fy_label(fy)} (consolidated)",
                 f"Consolidated from the departmental submissions of '{c['name']}'.", by, c["name"])).fetchone()[0]
            conn.execute("UPDATE prep_cycles SET version_id=%s WHERE id=%s", (vid, cid))
        else:
            vid = v["id"]
        old = {r[0]: [float(x) for x in r[1]] for r in conn.execute(
            "SELECT code, months FROM budget_lines WHERE version_id=%s", (vid,)).fetchall()}
        for r in cons["lines"]:
            ln = tl[r["code"]]
            months = [round(m, 2) for m in r["months"]]
            if r["code"] in old:
                if any(abs(a - b) > 0.005 for a, b in zip(old[r["code"]], months)):
                    conn.execute("UPDATE budget_lines SET months=%s WHERE version_id=%s AND code=%s", (months, vid, r["code"]))
                    conn.execute("INSERT INTO budget_line_changes (version_id, code, month, old_value, new_value, reason, changed_by) "
                                 "VALUES (%s,%s,NULL,%s,%s,%s,%s)",
                                 (vid, r["code"], sum(old[r["code"]]), sum(months), "re-consolidated from submissions", by))
            else:
                conn.execute(
                    "INSERT INTO budget_lines (version_id, code, name, section, grp, line_type, dept, sort, months, phasing, "
                    "auto_source, is_cash, is_billing, source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (vid, ln["code"], ln["name"], ln["section"], ln["grp"], ln["line_type"], ln["dept"], ln["sort"], months,
                     ln["phasing"], ln["auto_source"], ln["is_cash"], ln["is_billing"], f"submissions: {c['name']}"))
        if not v:
            # KPI targets typed in last year carry over as a starting point (a year later); Finance adjusts them
            conn.execute("""INSERT INTO kpi_targets (kpi_code, month, version_id, value)
                            SELECT kpi_code, (month + interval '1 year')::date, %s, value FROM kpi_targets
                            WHERE version_id=%s ON CONFLICT DO NOTHING""", (vid, tmpl["id"]))
    kpi.bump()
    return budget.version(vid)


# ------------------------------------------------------------------ revenue helper
def revenue_suggestion(cid: int, code: str):
    """A starting figure for an income line: this year's projection (actual to date, annualised; else the budget)
    raised by the revenue growth and tariff change assumptions, spread like this year."""
    c = cycle(cid)
    b = baselines(c["fy"]).get(code)
    if b is None:
        raise HTTPException(404, "Unknown line")
    a = c["assumptions"]
    basis = b["cur_projection"] if b["cur_projection"] is not None else b["cur_budget"] or 0
    g = (1 + float(a.get("revenue_growth_pct") or 0) / 100) * (1 + float(a.get("tariff_change_pct") or 0) / 100)
    return {"basis": basis, "basis_kind": "projection" if b["cur_projection"] is not None else "budget",
            "growth": g - 1, "amount": round(basis * g, -2), "phasing": "pattern" if b["shape"] else "even"}


# ------------------------------------------------------------------ Excel template and import
TEMPLATE_COLS = ["Item ID", "Budget line", "Description", "Site / location", "Unit", "Quantity", "Unit cost (KES)",
                 "Times a year", "Amount (KES)", "Spread", "Month (if once)", "Priority", "Funding source",
                 "Impact / target", "Justification", "Procurement needed (Y/N)"]
MONTH_NAMES = ["July", "August", "September", "October", "November", "December", "January", "February", "March",
               "April", "May", "June"]


def template(cid: int, dept: str) -> bytes:
    """The department's budget as a workbook: its items (to change or add to) and its lines with last
    year's actual, this year's budget and projection. Amount is a formula and is locked."""
    from .io import _book, _instructions
    d = detail(cid, dept)
    buf, wb, fm = _book()
    money = wb.add_format({"num_format": "#,##0", "border": 1, "bg_color": "#EDEDED", "font_color": "#595959", "locked": True})
    inp = wb.add_format({"bg_color": "#FFF2CC", "border": 1, "locked": False})
    inp_n = wb.add_format({"bg_color": "#FFF2CC", "border": 1, "num_format": "#,##0.00", "locked": False})
    lock = wb.add_format({"bg_color": "#EDEDED", "font_color": "#7F7F7F", "border": 1, "locked": True})
    _instructions(wb, fm, [
        f"{d['dept_name']} - budget proposal for FY {d['fy_label']} ({d['cycle']['name']}).",
        "Sheet 'Items': one row per item. Yellow cells are typed in; Amount (Quantity x Unit cost x Times a year) is "
        "worked out and locked. Leave Item ID empty for a new item; keep it to change an existing one.",
        "Budget line: pick the line the item belongs to (see sheet 'Lines' for each line's last-year actual, this "
        "year's budget and this year's projection).",
        "Times a year: 12 for a monthly cost, 4 for quarterly, 1 for a one-off. Spread: " +
        "; ".join(f"{k} = {v}" for k, v in PHASINGS.items() if k != "custom") + ". For 'once' give the month.",
        "Priority: HIGH, MEDIUM or LOW. Procurement needed: Y if the item goes through procurement.",
        "Import the file on the department's budget page. Items whose ID is not in the file are kept unless "
        "'replace all items' is ticked.",
    ])
    ws = wb.add_worksheet("Items")
    ws.protect("", {"insert_rows": True, "delete_rows": True, "autofilter": True, "sort": True,
                    "format_columns": True, "select_locked_cells": True, "select_unlocked_cells": True})
    for c, h in enumerate(TEMPLATE_COLS):
        ws.write(0, c, h, fm["head"])
    widths = [8, 14, 44, 18, 8, 10, 14, 10, 15, 11, 13, 10, 14, 30, 40, 12]
    for c, w in enumerate(widths):
        ws.set_column(c, c, w)
    ws.set_row(0, 32)
    ws.freeze_panes(1, 3)
    n = max(len(d["items"]) + 200, 300)
    codes = [x["code"] for x in d["chart"]]
    lw = wb.add_worksheet("Lines")
    heads = ["Code", "Line", "Type", "Group", "Department", "Last year actual", "This year budget",
             "This year projection", "Proposed now"]
    for c, h in enumerate(heads):
        lw.write(0, c, h, fm["head"])
    lw.set_column(0, 0, 13)
    lw.set_column(1, 1, 40)
    lw.set_column(2, 4, 14)
    lw.set_column(5, 8, 16)
    lines = {x["code"]: x for x in d["lines"]}
    base = baselines(d["cycle"]["fy"])
    for r, x in enumerate(d["chart"], start=1):
        b = base.get(x["code"], {})
        lw.write_row(r, 0, [x["code"], x["name"], x["line_type"], x["grp"], x["dept"] or ""])
        for c, k in enumerate(["prev_actual", "cur_budget", "cur_projection"]):
            v = b.get(k)
            lw.write(r, 5 + c, round(v) if v is not None else None)
        lw.write(r, 8, round(lines.get(x["code"], {}).get("proposed") or 0))
    ws.data_validation(1, 1, n, 1, {"validate": "list", "source": f"=Lines!$A$2:$A${len(codes) + 1}"})
    ws.data_validation(1, 9, n, 9, {"validate": "list", "source": [k for k in PHASINGS if k != "custom"]})
    ws.data_validation(1, 10, n, 10, {"validate": "list", "source": MONTH_NAMES})
    ws.data_validation(1, 11, n, 11, {"validate": "list", "source": ["HIGH", "MEDIUM", "LOW"]})
    ws.data_validation(1, 15, n, 15, {"validate": "list", "source": ["Y", "N"]})
    for r in range(1, n + 1):
        it = d["items"][r - 1] if r - 1 < len(d["items"]) else None
        ws.write(r, 0, it["id"] if it else None, lock)
        vals = [it["line_code"], it["description"], it["site"], it["unit"]] if it else [None] * 4
        for c, v in enumerate(vals, start=1):
            ws.write(r, c, v, inp)
        nums = [it["qty"], it["unit_cost"], it["times"]] if it else [None, None, None]
        for c, v in enumerate(nums, start=5):
            ws.write(r, c, v, inp_n)
        ws.write_formula(r, 8, f'=IF(G{r + 1}="","",F{r + 1}*G{r + 1}*IF(H{r + 1}="",1,H{r + 1}))', money,
                         it["amount"] if it else "")
        rest = ([it["phasing"] if it["phasing"] != "custom" else "even",
                 MONTH_NAMES[it["phase_month"]] if it and it["phase_month"] is not None else None,
                 it["priority"], it["funding"], it["impact"], it["justification"], "Y" if it["procurement"] else "N"]
                if it else [None] * 7)
        for c, v in enumerate(rest, start=9):
            ws.write(r, c, v, inp)
    wb.close()
    return buf.getvalue()


def import_items(cid: int, dept: str, content: bytes, by: str | None, replace: bool = False):
    import io as _io
    import openpyxl
    s = submission(cid, dept)
    c = cycle(cid)
    if s["status"] not in EDITABLE or c["status"] != "OPEN":
        raise HTTPException(400, f"The submission is {s['status'].lower()}: items can only be imported while it is with the department.")
    wb = openpyxl.load_workbook(_io.BytesIO(content), data_only=True)
    if "Items" not in wb.sheetnames:
        raise HTTPException(400, "The file has no 'Items' sheet - download the template from this page.")
    rows = list(wb["Items"].iter_rows(values_only=True))
    head = [str(h or "").strip().lower() for h in rows[0]] if rows else []

    def col(name):
        n = name.lower()
        for i, h in enumerate(head):
            if h.startswith(n):
                return i
        return None
    ix = {k: col(h) for k, h in [("id", "Item ID"), ("line_code", "Budget line"), ("description", "Description"),
                                 ("site", "Site"), ("unit", "Unit"), ("qty", "Quantity"), ("unit_cost", "Unit cost"),
                                 ("times", "Times a year"), ("phasing", "Spread"), ("month", "Month"),
                                 ("priority", "Priority"), ("funding", "Funding"), ("impact", "Impact"),
                                 ("justification", "Justification"), ("procurement", "Procurement")]}
    if ix["line_code"] is None or ix["description"] is None:
        raise HTTPException(400, "The Items sheet needs 'Budget line' and 'Description' columns.")
    existing = {it["id"] for it in items(s["id"])}
    seen, added, updated, errors = set(), 0, 0, []
    for rn, row in enumerate(rows[1:], start=2):
        def g(k):
            i = ix.get(k)
            return row[i] if i is not None and i < len(row) else None
        if not g("line_code") and not g("description"):
            continue
        ph = str(g("phasing") or "even").strip().lower()
        mon = g("month")
        pm = None
        if mon not in (None, ""):
            m = str(mon).strip().lower()[:3]
            pm = next((i for i, x in enumerate(MONTH_NAMES) if x.lower()[:3] == m), None)
        data = {"line_code": g("line_code"), "description": g("description"), "site": g("site"), "unit": g("unit"),
                "qty": g("qty"), "unit_cost": g("unit_cost"), "times": g("times"), "phasing": ph, "phase_month": pm,
                "priority": (str(g("priority")).strip().upper() if g("priority") else None), "funding": g("funding"),
                "impact": g("impact"), "justification": g("justification"),
                "procurement": str(g("procurement") or "").strip().upper().startswith("Y")}
        iid = g("id")
        try:
            iid = int(iid) if iid not in (None, "") else None
            if iid is not None and iid not in existing:
                iid = None                       # an ID from another department or a deleted item: add it as new
            save_item(s["id"], data, by, iid)
            if iid:
                updated += 1
                seen.add(iid)
            else:
                added += 1
        except HTTPException as ex:
            errors.append(f"Row {rn}: {ex.detail}")
        except (TypeError, ValueError) as ex:
            errors.append(f"Row {rn}: {ex}")
    removed = 0
    if replace and not errors:
        for iid in existing - seen:
            delete_item(s["id"], iid, by)
            removed += 1
    return {"saved": added + updated, "added": added, "updated": updated, "removed": removed,
            "errors": errors[:200], "error_count": len(errors)}


def prefill_income(cid: int, dept: str, by: str | None):
    """One starting item per income line of the department that has none yet: this year's projection
    raised by the growth and tariff assumptions, spread like this year."""
    c = cycle(cid)
    s = submission(cid, dept)
    have = {i["line_code"] for i in items(s["id"])}
    n = 0
    for ln in chart(c["fy"]):
        if ln["line_type"] != "INCOME" or ln["dept"] != dept or ln["code"] in have:
            continue
        sg = revenue_suggestion(cid, ln["code"])
        if not sg["amount"]:
            continue
        save_item(s["id"], {"line_code": ln["code"], "description": f"{ln['name']} - FY {periods.fy_label(c['fy'])}",
                            "unit": "year", "qty": 1, "unit_cost": sg["amount"], "times": 1, "phasing": sg["phasing"],
                            "justification": f"This year's {sg['basis_kind']} {sg['basis']:,.0f} plus {sg['growth'] * 100:.1f}% "
                                             "(revenue growth and tariff change assumptions)."}, by)
        n += 1
    return {"added": n}
