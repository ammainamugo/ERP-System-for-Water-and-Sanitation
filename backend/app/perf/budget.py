"""Budget versions, budget lines, mid-year revisions and budget-line actuals."""
import json
from datetime import date

from fastapi import HTTPException

from .. import db
from . import auto, periods, phasing


# ------------------------------------------------------------------ versions
def versions(fy: int | None = None):
    sql = "SELECT * FROM budget_versions" + (" WHERE fy=%s" if fy else "") + " ORDER BY fy DESC, id"
    return db.fetch_all(sql, (fy,) if fy else None)


def version(vid: int):
    v = db.fetch_one("SELECT * FROM budget_versions WHERE id=%s", (vid,))
    if not v:
        raise HTTPException(404, "Budget version not found")
    return v


def current(fy: int):
    """The approved version in force (the latest approved revision, else the original)."""
    return db.fetch_one("SELECT * FROM budget_versions WHERE fy=%s AND status='APPROVED' "
                        "ORDER BY coalesce(effective_month, '1900-01-01') DESC, id DESC LIMIT 1", (fy,))


def original(fy: int):
    return db.fetch_one("SELECT * FROM budget_versions WHERE fy=%s AND kind='ORIGINAL' "
                        "AND status IN ('APPROVED','SUPERSEDED') ORDER BY id LIMIT 1", (fy,)) or \
        db.fetch_one("SELECT * FROM budget_versions WHERE fy=%s ORDER BY id LIMIT 1", (fy,))


def fys():
    rows = db.fetch_all("SELECT DISTINCT fy FROM budget_versions ORDER BY fy")
    return [r["fy"] for r in rows]


def locked_before(v) -> int:
    """Months (index) before this are locked in a revision."""
    if v["kind"] == "REVISED" and v["effective_month"]:
        return periods.month_index(v["effective_month"]) if periods.fy_of(v["effective_month"]) == v["fy"] else 0
    return 0


def create_revision(vid: int, name: str, effective_month, reason: str | None, by: str | None):
    base = version(vid)
    if base["status"] != "APPROVED":
        raise HTTPException(400, "A revision starts from the approved budget in force.")
    eff = periods.parse_month(effective_month)
    if periods.fy_of(eff) != base["fy"]:
        raise HTTPException(400, f"The effective month must be in FY {periods.fy_label(base['fy'])}.")
    if db.fetch_one("SELECT 1 FROM budget_versions WHERE fy=%s AND status='DRAFT'", (base["fy"],)):
        raise HTTPException(400, "There is already a draft budget for this year - finish or delete it first.")
    with db.connect() as conn:
        new = conn.execute(
            "INSERT INTO budget_versions (fy, name, kind, status, effective_month, parent_id, notes, created_by) "
            "VALUES (%s,%s,'REVISED','DRAFT',%s,%s,%s,%s) RETURNING id",
            (base["fy"], name, eff, vid, reason, by)).fetchone()[0]
        conn.execute(
            "INSERT INTO budget_lines (version_id, code, name, section, grp, line_type, dept, sort, months, phasing, "
            "auto_source, is_cash, is_billing, source) SELECT %s, code, name, section, grp, line_type, dept, sort, "
            "months, phasing, auto_source, is_cash, is_billing, source FROM budget_lines WHERE version_id=%s", (new, vid))
        conn.execute("INSERT INTO kpi_targets (kpi_code, month, version_id, value) "
                     "SELECT kpi_code, month, %s, value FROM kpi_targets t WHERE version_id = %s", (new, vid))
        # targets entered under earlier versions that the base does not carry yet
        conn.execute("""INSERT INTO kpi_targets (kpi_code, month, version_id, value)
                        SELECT DISTINCT ON (kpi_code, month) kpi_code, month, %s, value FROM kpi_targets t
                        JOIN budget_versions v ON v.id = t.version_id
                        WHERE v.fy = %s AND v.status IN ('APPROVED','SUPERSEDED')
                        ORDER BY kpi_code, month, v.id DESC
                        ON CONFLICT DO NOTHING""", (new, base["fy"]))
    return version(new)


def approve(vid: int, by: str | None, reference: str | None):
    v = version(vid)
    if v["status"] != "DRAFT":
        raise HTTPException(400, "Only a draft can be approved.")
    if by:                                              # v4.17: the person who prepared the draft does not approve it
        from ..approvals import service as approvals
        approvals.not_same(v.get("created_by"), by, "prepared this budget", "budget", vid)
    with db.connect() as conn:
        if v["kind"] == "REVISED" or db.fetch_one("SELECT 1 FROM budget_versions WHERE fy=%s AND status='APPROVED'", (v["fy"],)):
            conn.execute("UPDATE budget_versions SET status='SUPERSEDED' WHERE fy=%s AND status='APPROVED'", (v["fy"],))
        conn.execute("UPDATE budget_versions SET status='APPROVED', approved_by=%s, approved_at=now(), "
                     "reference=coalesce(%s, reference) WHERE id=%s", (by, reference, vid))
    return version(vid)


def delete_draft(vid: int):
    v = version(vid)
    if v["status"] != "DRAFT":
        raise HTTPException(400, "Only a draft can be deleted.")
    db.execute("DELETE FROM budget_versions WHERE id=%s", (vid,))


# ------------------------------------------------------------------ lines
def lines(vid: int):
    rows = db.fetch_all("SELECT * FROM budget_lines WHERE version_id=%s ORDER BY sort, id", (vid,))
    for r in rows:
        r["months"] = [float(x) if x is not None else 0.0 for x in r["months"]]
        r["total"] = sum(r["months"])
    return rows


def line_months(vid: int) -> dict:
    return {r["code"]: r for r in lines(vid)}


def update_line(line_id: int, changes: dict, reason: str | None, by: str | None, fields: dict | None = None):
    r = db.fetch_one("SELECT l.*, v.status, v.kind, v.effective_month, v.fy FROM budget_lines l "
                     "JOIN budget_versions v ON v.id = l.version_id WHERE l.id=%s", (line_id,))
    if not r:
        raise HTTPException(404, "Line not found")
    if r["status"] != "DRAFT":
        raise HTTPException(400, "Approved budgets are read-only. Start a revision to change a line.")
    lock = locked_before(r)
    months = [float(x) for x in r["months"]]
    ms = periods.months(r["fy"])
    log = []
    for k, val in (changes or {}).items():
        i = int(k)
        if i < lock:
            raise HTTPException(400, f"{periods.MONTH_LABELS[i]} is before the revision's effective month and cannot change.")
        new = float(val or 0)
        if abs(new - months[i]) > 1e-9:
            log.append((r["version_id"], r["code"], ms[i], months[i], new, reason, by))
            months[i] = new
    with db.connect() as conn:
        conn.execute("UPDATE budget_lines SET months=%s WHERE id=%s", (months, line_id))
        for k in ("name", "dept", "phasing", "grp", "section"):
            if fields and k in fields and fields[k] is not None and fields[k] != r[k]:
                conn.execute(f"UPDATE budget_lines SET {k}=%s WHERE id=%s", (fields[k], line_id))
                log.append((r["version_id"], r["code"], None, None, None, f"{k}: {r[k]} -> {fields[k]}. {reason or ''}", by))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO budget_line_changes (version_id, code, month, old_value, new_value, reason, changed_by) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s)", log)
    return {"changed": len(log)}


def add_line(vid: int, data: dict, by: str | None):
    v = version(vid)
    if v["status"] != "DRAFT":
        raise HTTPException(400, "Lines can be added to a draft only.")
    code = (data.get("code") or "").strip().upper()
    if not code:
        raise HTTPException(400, "A line needs a code.")
    months = [float(x or 0) for x in (data.get("months") or [0] * 12)]
    lock = locked_before(v)
    if any(months[:lock]):
        raise HTTPException(400, "A new line in a revision can only have amounts from the effective month.")
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO budget_lines (version_id, code, name, section, grp, line_type, dept, sort, months, phasing, is_cash, source) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (vid, code, data.get("name") or code, data.get("section") or "EXPENSES", data.get("grp") or "General expenses",
             data.get("line_type") or "EXPENSE", data.get("dept"), int(data.get("sort") or 900), months,
             data.get("phasing") or "calendar", bool(data.get("is_cash", True)), "added manually"))
        conn.execute("INSERT INTO budget_line_changes (version_id, code, reason, changed_by) VALUES (%s,%s,%s,%s)",
                     (vid, code, f"line added. {data.get('reason') or ''}", by))


def changes(vid: int):
    return db.fetch_all("SELECT * FROM budget_line_changes WHERE version_id=%s ORDER BY changed_at DESC, id DESC", (vid,))


def compare(vid: int):
    """Line totals of a revision against the version it replaces."""
    v = version(vid)
    if not v["parent_id"]:
        return []
    a, b = line_months(v["parent_id"]), line_months(vid)
    out = []
    for code in sorted(set(a) | set(b), key=lambda c: (b.get(c) or a.get(c))["sort"]):
        x, y = a.get(code), b.get(code)
        ta, tb = (x["total"] if x else 0.0), (y["total"] if y else 0.0)
        if abs(ta - tb) > 0.5:
            out.append({"code": code, "name": (y or x)["name"], "before": ta, "after": tb, "change": tb - ta})
    return out


# ------------------------------------------------------------------ line actuals
def _manual(fy: int):
    rows = db.fetch_all("SELECT code, day, granularity, amount FROM line_actuals WHERE day BETWEEN %s AND %s",
                        (periods.fy_start(fy), periods.fy_end(fy)))
    m, d = {}, {}
    for r in rows:
        i = periods.month_index(r["day"])
        if r["granularity"] == "M":
            m[(r["code"], i)] = float(r["amount"])
        else:
            d.setdefault((r["code"], i), {})[r["day"]] = float(r["amount"])
    return m, d


def line_actuals(fy: int, ls: dict) -> dict:
    """{code: [12 monthly actuals or None]} for every line: entered monthly figure, else the sum of
    entered daily figures, else the automatic source."""
    m, d = _manual(fy)
    out = {}
    for code, ln in ls.items():
        auto_vals = auto.monthly(fy, ln["auto_source"]) if ln.get("auto_source") else [None] * 12
        vals = []
        for i in range(12):
            if (code, i) in m:
                vals.append(m[(code, i)])
            elif (code, i) in d:
                vals.append(sum(d[(code, i)].values()))
            else:
                vals.append(auto_vals[i])
        out[code] = vals
    return out


def line_daily(fy: int, ln: dict, month: date):
    """(daily budget, daily actual) for one line and month."""
    i = periods.month_index(month)
    budget = phasing.spread(ln["months"][i], ln["phasing"], month)
    m, d = _manual(fy)
    if (ln["code"], i) in d:
        act = d[(ln["code"], i)]
    elif (ln["code"], i) in m:
        act = phasing.spread(m[(ln["code"], i)], ln["phasing"], month)
    elif ln.get("auto_source"):
        act = auto.daily(fy, ln["auto_source"], month)
    else:
        act = {}
    return budget, act


def save_line_actual(code: str, day, amount, granularity: str, note: str | None, by: str | None, source="MANUAL"):
    if source in ("MANUAL", "IMPORT"):
        ln = db.fetch_one("SELECT name, auto_source FROM budget_lines WHERE code=%s AND auto_source IS NOT NULL "
                          "AND auto_source <> '' LIMIT 1", (code,))
        if ln:
            raise HTTPException(400, f"{ln['name']} comes from the billing data and cannot be typed in.")
    day = periods.parse_month(day) if granularity == "M" else (day if isinstance(day, date) else date.fromisoformat(str(day)[:10]))
    if amount is None or amount == "":
        db.execute("DELETE FROM line_actuals WHERE code=%s AND day=%s AND granularity=%s", (code, day, granularity))
        return
    db.execute("INSERT INTO line_actuals (code, day, granularity, amount, source, note, entered_by) "
               "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (code, day, granularity) DO UPDATE SET "
               "amount=EXCLUDED.amount, source=EXCLUDED.source, note=EXCLUDED.note, entered_by=EXCLUDED.entered_by, "
               "entered_at=now()", (code, day, granularity, float(amount), source, note, by))


def comments(fy: int) -> dict:
    rows = db.fetch_all("SELECT code, month, comment FROM line_comments WHERE month BETWEEN %s AND %s",
                        (periods.fy_start(fy), periods.fy_end(fy)))
    return {(r["code"], r["month"]): r["comment"] for r in rows}


def save_comment(code: str, month, comment: str, by: str | None):
    m = periods.parse_month(month)
    if not (comment or "").strip():
        db.execute("DELETE FROM line_comments WHERE code=%s AND month=%s", (code, m))
        return
    db.execute("INSERT INTO line_comments (code, month, comment, updated_by) VALUES (%s,%s,%s,%s) "
               "ON CONFLICT (code, month) DO UPDATE SET comment=EXCLUDED.comment, updated_by=EXCLUDED.updated_by, "
               "updated_at=now()", (code, m, comment.strip(), by))


def to_json(x):
    return json.loads(json.dumps(x, default=str))


# ------------------------------------------------------------------------------------------------ the approvals inbox (v4.19)
from ..approvals.inbox import provider as _inbox  # noqa: E402


@_inbox("budget")
def _waiting(ctx):
    return [{"ref": v["id"], "title": f"Budget {v['name']} ({v['kind'].lower()}, FY {v['fy']}/{str(v['fy'] + 1)[2:]})", "maker": v["created_by"],
             "since": v["created_at"], "path": "/budget", "level": 1, "needed": 1}
            for v in db.fetch_all("SELECT id, fy, name, kind, created_by, created_at FROM budget_versions WHERE status='DRAFT' ORDER BY created_at")]
