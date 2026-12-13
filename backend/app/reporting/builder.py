"""The report builder: a dataset, the fields to show, filters, grouping (dates by day, month, financial quarter or year), totals,
a sort, a chart. Only names from the dataset reach the database (identifiers are whitelisted, values are parameters). Every
grouped row can be opened ("drill") to the records behind it. Reports are saved, shared and scheduled (schedules.py).
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import delegation as DG
from .datasets import DATASETS

OPS = {"eq": "=", "ne": "<>", "gt": ">", "ge": ">=", "lt": "<", "le": "<=", "in": "IN", "nin": "NOT IN", "contains": "ILIKE", "between": "BETWEEN", "empty": "IS NULL",
       "not_empty": "IS NOT NULL", "relative": "BETWEEN"}
RELATIVE = {"today": "Today", "yesterday": "Yesterday", "last_7_days": "The last 7 days", "last_30_days": "The last 30 days", "this_month": "This month",
            "last_month": "Last month", "this_fy": "This financial year", "last_fy": "Last financial year", "this_year": "This calendar year"}
AGGS = {"sum": "sum", "avg": "avg", "count": "count", "min": "min", "max": "max", "count_distinct": "count"}
BUCKETS = ("day", "month", "quarter", "year", "fy")
MAX_ROWS = 20000


def rights_of(username: str | None) -> dict | None:
    if username in (None, "system"):
        return None
    return DG.rights_of(username)


def dataset(key: str, username: str | None = None) -> dict:
    d = DATASETS.get(key)
    if not d:
        raise HTTPException(404, f"No dataset {key}")
    r = rights_of(username)
    if r is not None and "view" not in (r.get(d["right"]) or []):
        raise HTTPException(403, f"{d['label']} needs the {d['right']} view right")
    return d


def _field(d: dict, name: str) -> tuple[str, str]:
    if name not in d["fields"]:
        raise HTTPException(400, f"{d['label']} has no field {name}")
    return d["fields"][name]


def _col(d: dict, g) -> tuple[str, str, str]:
    """A grouping: 'zone' or {'field': 'paid_on', 'bucket': 'month'} -> (sql expression, alias, label)."""
    if isinstance(g, str):
        g = {"field": g}
    f = g["field"]
    label, typ = _field(d, f)
    b = g.get("bucket")
    if not b or typ != "date":
        return f'"{f}"', f, label
    if b not in BUCKETS:
        raise HTTPException(400, f"Bucket: {', '.join(BUCKETS)}")
    if b == "fy":                                             # the financial year starting 1 July, named by its first year (2026 = 2026/27)
        return f"""(extract(year FROM "{f}") - CASE WHEN extract(month FROM "{f}") < 7 THEN 1 ELSE 0 END)::int""", f"{f}_fy", f"{label} (financial year)"
    if b == "quarter":                                        # financial quarters: Q1 = Jul–Sep
        return f"""((extract(year FROM "{f}") - CASE WHEN extract(month FROM "{f}") < 7 THEN 1 ELSE 0 END)::int)::text || ' Q' ||
                   (mod(extract(month FROM "{f}")::int + 5, 12) / 3 + 1)::text""", f"{f}_quarter", f"{label} (quarter)"
    return f"""date_trunc('{b}', "{f}")::date""", f"{f}_{b}", f"{label} ({b})"


def _where(d: dict, filters: list[dict]) -> tuple[str, list]:
    parts, vals = [], []
    for flt in filters or []:
        f, op = flt.get("field"), (flt.get("op") or "eq")
        if op not in OPS:
            raise HTTPException(400, f"Filter operation: {', '.join(OPS)}")
        _, typ = _field(d, f)
        v = flt.get("value")
        if op == "relative":
            a, b = relative(str(v))
            parts.append(f'"{f}" BETWEEN %s AND %s')
            vals += [a, b]
        elif op in ("empty", "not_empty"):
            parts.append(f'"{f}" {OPS[op]}')
        elif op in ("in", "nin"):
            vs = v if isinstance(v, list) else [x.strip() for x in str(v).split(",") if x.strip()]
            parts.append(f'"{f}"::text = ANY(%s)' if op == "in" else f'NOT ("{f}"::text = ANY(%s))')
            vals.append([str(x) for x in vs])
        elif op == "between":
            a, b = (v or [None, None]) if isinstance(v, list) else (flt.get("from"), flt.get("to"))
            parts.append(f'"{f}" BETWEEN %s AND %s')
            vals += [a, b]
        elif op == "contains":
            parts.append(f'"{f}"::text ILIKE %s')
            vals.append(f"%{v}%")
        else:
            parts.append(f'"{f}" {OPS[op]} %s')
            vals.append((v if isinstance(v, bool) else str(v).lower() in ("true", "1", "yes")) if typ == "bool" else v)
    return (" WHERE " + " AND ".join(parts)) if parts else "", vals


def relative(key: str, today: date | None = None) -> tuple[date, date]:
    """A period named relative to today (Nairobi): a scheduled report on the 1st with 'last month' always reports the month just ended."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    from ..perf import periods as PP
    t = today or datetime.now(ZoneInfo("Africa/Nairobi")).date()
    m0 = t.replace(day=1)
    if key == "today":
        return t, t
    if key == "yesterday":
        return t - timedelta(days=1), t - timedelta(days=1)
    if key == "last_7_days":
        return t - timedelta(days=6), t
    if key == "last_30_days":
        return t - timedelta(days=29), t
    if key == "this_month":
        return m0, (date(m0.year + m0.month // 12, m0.month % 12 + 1, 1) - timedelta(days=1))
    if key == "last_month":
        e = m0 - timedelta(days=1)
        return e.replace(day=1), e
    if key == "this_fy":
        fy = PP.fy_of(t)
        return PP.fy_start(fy), PP.fy_end(fy)
    if key == "last_fy":
        fy = PP.fy_of(t) - 1
        return PP.fy_start(fy), PP.fy_end(fy)
    if key == "this_year":
        return date(t.year, 1, 1), date(t.year, 12, 31)
    raise HTTPException(400, f"Period: {', '.join(RELATIVE)}")


def _plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def run(spec: dict, username: str | None = None, limit: int | None = None) -> dict:
    """spec: {dataset, fields: [names] (a list), group_by: [name | {field, bucket}], measures: [{field, agg}], filters: [...],
    sort: [{field|alias, desc}], limit}. Without group_by: the records; with it: one row per group with the measures."""
    d = dataset(spec.get("dataset"), username)
    where, vals = _where(d, spec.get("filters"))
    base = f"({d['sql']}) x"
    groups = [_col(d, g) for g in spec.get("group_by") or []]
    lim = min(int(limit or spec.get("limit") or 5000), MAX_ROWS)
    if groups or spec.get("measures"):
        meas = []
        for m in spec.get("measures") or [{"field": None, "agg": "count"}]:
            agg = m.get("agg") or "sum"
            if agg not in AGGS:
                raise HTTPException(400, f"Total: {', '.join(AGGS)}")
            if m.get("field"):
                label, typ = _field(d, m["field"])
                if agg in ("sum", "avg") and typ not in ("number", "money"):
                    raise HTTPException(400, f"{label} is not a number")
                expr = f'count(DISTINCT "{m["field"]}")' if agg == "count_distinct" else f'{AGGS[agg]}("{m["field"]}")'
                meas.append((expr, f"{agg}_{m['field']}", f"{label} ({agg.replace('_', ' ')})", typ if agg not in ("count", "count_distinct") else "number"))
            else:
                meas.append(("count(*)", "count", "Records", "number"))
        sel = ", ".join([f'{e} AS "{a}"' for e, a, _ in groups] + [f'{e} AS "{a}"' for e, a, _, _ in meas])
        gb = (" GROUP BY " + ", ".join(str(i + 1) for i in range(len(groups)))) if groups else ""
        aliases = [a for _, a, _ in groups] + [a for _, a, _, _ in meas]
        order = _order(spec, aliases) or (" ORDER BY " + ", ".join(str(i + 1) for i in range(len(groups))) if groups else "")
        sql = f"SELECT {sel} FROM {base}{where}{gb}{order} LIMIT {lim + 1}"
        cols = [{"name": a, "label": l, "type": _gtype(d, a), "group": True}
                for _, a, l in groups] + [{"name": a, "label": l, "type": t} for _, a, l, t in meas]
    else:
        names = spec.get("fields") or list(d["fields"])
        for n in names:
            _field(d, n)
        aliases = names
        order = _order(spec, aliases)
        sql = f"SELECT {', '.join(chr(34) + n + chr(34) for n in names)} FROM {base}{where}{order} LIMIT {lim + 1}"
        cols = [{"name": n, "label": d["fields"][n][0], "type": d["fields"][n][1]} for n in names]
    rows = db.fetch_all(sql, tuple(vals) or None)
    more = len(rows) > lim
    rows = rows[:lim]
    totals = {}
    for c in cols:
        if c["type"] in ("money", "number") and not c.get("group") and not c["name"].startswith(("avg_", "min_", "max_")):
            totals[c["name"]] = sum((float(r[c["name"]] or 0) for r in rows))
    return {"dataset": spec["dataset"], "label": d["label"], "columns": cols, "rows": [{k: _plain(v) for k, v in r.items()} for r in rows],
            "totals": totals, "truncated": more, "path": d.get("path"), "grouped": bool(groups or spec.get("measures"))}


def _gtype(d: dict, alias: str) -> str:
    if alias in d["fields"]:
        return d["fields"][alias][1]
    return "number" if alias.endswith("_fy") else "text" if alias.endswith("_quarter") else "date"


def _order(spec: dict, aliases: list[str]) -> str:
    parts = []
    for s in spec.get("sort") or []:
        k = s.get("field") if isinstance(s, dict) else s
        if k not in aliases:
            raise HTTPException(400, f"Sort by one of the columns ({k})")
        parts.append(f'"{k}"' + (" DESC" if isinstance(s, dict) and s.get("desc") else ""))
    return (" ORDER BY " + ", ".join(parts)) if parts else ""


def drill(spec: dict, row: dict, username: str | None = None) -> dict:
    """The records behind one grouped row: the report's filters plus each grouping equal to the row's value."""
    d = dataset(spec.get("dataset"), username)
    flt = list(spec.get("filters") or [])
    for g in spec.get("group_by") or []:
        g = {"field": g} if isinstance(g, str) else g
        expr, alias, _ = _col(d, g)
        v = row.get(alias)
        f = g["field"]
        if not g.get("bucket") or d["fields"][f][1] != "date":
            flt.append({"field": f, "op": "empty"} if v is None else {"field": f, "op": "eq", "value": v})
        else:
            a, b = _bucket_range(g["bucket"], v)
            flt.append({"field": f, "op": "between", "value": [a, b]})
    return run({"dataset": spec["dataset"], "filters": flt, "limit": 2000}, username)


def _bucket_range(b: str, v) -> tuple[date, date]:
    from ..perf import periods as PP
    if b == "fy":
        return PP.fy_start(int(v)), PP.fy_end(int(v))
    if b == "quarter":
        fy, q = str(v).split(" Q")
        s = PP.fy_start(int(fy))
        m = (s.month - 1 + 3 * (int(q) - 1))
        a = date(s.year + m // 12, m % 12 + 1, 1)
        e = (date(a.year + (a.month + 2) // 12, (a.month + 2) % 12 + 1, 1))
        from datetime import timedelta
        return a, e - timedelta(days=1)
    a = date.fromisoformat(str(v)[:10])
    from datetime import timedelta
    if b == "day":
        return a, a
    if b == "month":
        return a, (date(a.year + a.month // 12, a.month % 12 + 1, 1) - timedelta(days=1))
    return a, date(a.year, 12, 31)


# ------------------------------------------------------------------------------------------------ export
def xlsx(res: dict, title: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Report")[:31].replace("/", "-")
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"{res['label']} · {datetime.now():%d %b %Y %H:%M}"])
    ws.append([])
    ws.append([c["label"] for c in res["columns"]])
    for c in ws[4]:
        c.font = Font(bold=True)
    for r in res["rows"]:
        ws.append([r.get(c["name"]) for c in res["columns"]])
    if res["totals"]:
        ws.append([("Total" if i == 0 else res["totals"].get(c["name"], "")) for i, c in enumerate(res["columns"])])
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
    for i, c in enumerate(res["columns"], 1):
        ws.column_dimensions[ws.cell(4, i).column_letter].width = max(10, min(40, len(c["label"]) + 4))
        if c["type"] == "money":
            for row in ws.iter_rows(min_row=5, min_col=i, max_col=i):
                row[0].number_format = "#,##0.00"
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def pdf(res: dict, title: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from .. import config
    st = getSampleStyleSheet()
    b = io.BytesIO()
    doc = SimpleDocTemplate(b, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm, title=title)

    def fmt(v, t):
        if v is None:
            return ""
        if t == "money":
            return f"{float(v):,.2f}"
        if t == "number":
            return f"{float(v):,.2f}".rstrip("0").rstrip(".")
        return str(v)
    data = [[c["label"] for c in res["columns"]]] + [[fmt(r.get(c["name"]), c["type"]) for c in res["columns"]] for r in res["rows"][:3000]]
    if res["totals"]:
        data.append([("Total" if i == 0 else fmt(res["totals"].get(c["name"]), c["type"]) if c["name"] in res["totals"] else "") for i, c in enumerate(res["columns"])])
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7.5), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17375E")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9D3DD")), ("ALIGN", (0, 1), (-1, -1), "LEFT"),
                           *[("ALIGN", (i, 1), (i, -1), "RIGHT") for i, c in enumerate(res["columns"]) if c["type"] in ("money", "number")],
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold" if res["totals"] else "Helvetica")]))
    doc.build([Paragraph((config.COMPANY.get("name") or "").rstrip("."), st["Normal"]), Paragraph(title, st["Title"]),
               Paragraph(f"{res['label']} · {datetime.now():%d %b %Y %H:%M}" + (" · first rows only" if res["truncated"] else ""), st["Normal"]), Spacer(1, 6), t])
    return b.getvalue()


# ------------------------------------------------------------------------------------------------ saved reports
def _clean_spec(spec: dict, username: str | None) -> dict:
    run({**spec, "limit": 1}, username)                    # validates every name and the right
    return {k: spec.get(k) for k in ("dataset", "fields", "group_by", "measures", "filters", "sort", "limit", "chart") if spec.get(k) is not None}


def saved(username: str) -> list[dict]:
    r = rights_of(username)
    rows = db.fetch_all("""SELECT r.*, (SELECT count(*) FROM rpt_schedules s WHERE s.report_id=r.id AND s.active) schedules FROM rpt_reports r
                           WHERE r.owner=%s OR r.shared ORDER BY r.name""", (username,))
    return [x for x in rows if r is None or "view" in (r.get(DATASETS.get(x["spec"]["dataset"], {}).get("right")) or [])]


def save(body: dict, username: str) -> dict:
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name the report")
    spec = _clean_spec(body.get("spec") or {}, username)
    if body.get("id"):
        r = get(body["id"])
        if r["owner"] != username:
            raise HTTPException(403, f"{r['name']} belongs to {r['owner']}: save a copy under another name")
        db.execute("UPDATE rpt_reports SET name=%s, description=%s, spec=%s, shared=%s, updated_at=now() WHERE id=%s",
                   (name, body.get("description"), json.dumps(spec), bool(body.get("shared")), r["id"]))
        return get(r["id"])
    return db.fetch_one("""INSERT INTO rpt_reports (name, description, spec, owner, shared) VALUES (%s,%s,%s,%s,%s) RETURNING *""",
                        (name, body.get("description"), json.dumps(spec), username, bool(body.get("shared"))))


def get(rid) -> dict:
    r = db.fetch_one("SELECT * FROM rpt_reports WHERE id=%s", (int(rid),))
    if not r:
        raise HTTPException(404, "Report not found")
    return r


def delete(rid, username: str) -> dict:
    r = get(rid)
    if r["owner"] != username:
        raise HTTPException(403, "Only its owner deletes a report")
    db.execute("DELETE FROM rpt_schedules WHERE report_id=%s", (r["id"],))
    db.execute("DELETE FROM rpt_reports WHERE id=%s", (r["id"],))
    return {"deleted": r["id"]}
