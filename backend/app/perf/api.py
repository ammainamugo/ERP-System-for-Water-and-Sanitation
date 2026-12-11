"""HTTP endpoints for budget & performance (/api/perf/...)."""
from datetime import date

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response

from . import auto, budget, finmodel, io as pio, kpi, periods, phasing, reports, settings

router = APIRouter(prefix="/api/perf", tags=["budget & performance"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx(content: bytes, name: str):
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _fy(fy: int | None) -> int:
    if fy:
        return fy
    ys = budget.fys()
    today = periods.fy_of(date.today())
    return today if today in ys else (max(ys) if ys else today)


def _month(m: str | None, fy: int) -> date:
    return periods.parse_month(m) if m else settings.reporting_month(fy)


# ------------------------------------------------------------------ meta & settings
@router.get("/meta")
def meta(fy: int | None = None):
    fy = _fy(fy)
    cur = budget.current(fy)
    return budget.to_json({
        "fy": fy, "fy_label": periods.fy_label(fy), "fys": [{"fy": y, "label": periods.fy_label(y)} for y in budget.fys()],
        "months": periods.months(fy), "reporting_month": settings.reporting_month(fy),
        "current_version": cur, "versions": budget.versions(fy), "departments": kpi.departments(),
        "phasings": phasing.PHASINGS, "settings": settings.get(fy),
        "data_months": auto.available_months(fy),
    })


@router.get("/settings")
def get_settings(fy: int | None = None):
    fy = _fy(fy)
    return budget.to_json({"fy": fy, "settings": settings.get(fy), "model": finmodel.collection_model(fy)})


@router.put("/settings")
def put_settings(body: dict, fy: int | None = None):
    fy = _fy(fy)
    s = body.get("settings", body)
    c = s.get("collection", {})
    for k in ("current_rate", "arrears_rate"):
        if k in c and c[k] is not None and not (0 <= float(c[k]) <= 1):
            raise HTTPException(400, f"{k.replace('_', ' ')} must be between 0 and 1 (e.g. 0.95).")
    if "tolerance" in s and s["tolerance"] is not None and not (0 < float(s["tolerance"]) <= 1):
        raise HTTPException(400, "Tolerance must be between 0 and 1 (e.g. 0.9).")
    out = settings.save(fy, s)
    kpi.bump()
    return {"settings": out}


# ------------------------------------------------------------------ budget
@router.get("/budget/versions")
def versions(fy: int | None = None):
    return budget.to_json(budget.versions(fy))


@router.get("/budget/versions/{vid}")
def version_detail(vid: int):
    v = budget.version(vid)
    ls = budget.lines(vid)
    acts = budget.line_actuals(v["fy"], {ln["code"]: ln for ln in ls})
    return budget.to_json({"version": v, "lines": ls, "actuals": acts, "locked_before": budget.locked_before(v),
                           "months": periods.months(v["fy"]), "compare": budget.compare(vid)})


@router.post("/budget/versions/{vid}/revise")
def revise(vid: int, body: dict):
    if not body.get("effective_month"):
        raise HTTPException(400, "Choose the month the revision takes effect.")
    v = budget.create_revision(vid, body.get("name") or "Mid-year revision", body["effective_month"],
                               body.get("reason"), body.get("by"))
    kpi.bump()
    return budget.to_json(v)


@router.post("/budget/versions/{vid}/approve")
def approve(vid: int, body: dict | None = None, x_user: str | None = Header(None)):
    body = body or {}
    v = budget.approve(vid, body.get("by") or x_user, body.get("reference"))
    kpi.bump()
    return budget.to_json(v)


@router.delete("/budget/versions/{vid}")
def delete_version(vid: int):
    budget.delete_draft(vid)
    kpi.bump()
    return {"ok": True}


@router.patch("/budget/lines/{line_id}")
def patch_line(line_id: int, body: dict):
    if not (body.get("reason") or "").strip():
        raise HTTPException(400, "Give a reason for the change - it is kept in the change log.")
    out = budget.update_line(line_id, body.get("months") or {}, body.get("reason"), body.get("by"), body.get("fields"))
    kpi.bump()
    return out


@router.post("/budget/versions/{vid}/lines")
def add_line(vid: int, body: dict):
    budget.add_line(vid, body, body.get("by"))
    kpi.bump()
    return {"ok": True}


@router.get("/budget/versions/{vid}/changes")
def line_changes(vid: int):
    return budget.to_json(budget.changes(vid))


@router.get("/budget/lines/{code}/daily")
def line_daily(code: str, month: str, fy: int | None = None, version: int | None = None):
    fy = _fy(fy)
    v = budget.version(version) if version else budget.current(fy)
    ls = budget.line_months(v["id"])
    if code not in ls:
        raise HTTPException(404, "Line not found")
    m = periods.parse_month(month)
    b, a = budget.line_daily(fy, ls[code], m)
    days = periods.days_in(m)
    cb = ca = 0.0
    out = []
    last = max(a) if a else None
    for d in days:
        cb += b.get(d, 0.0)
        if d in a:
            ca += a[d]
        out.append({"day": d, "budget": b.get(d), "actual": a.get(d), "mtd_budget": cb,
                    "mtd_actual": ca if last and d <= last else None})
    return budget.to_json({"line": ls[code], "days": out})


@router.put("/budget/actuals")
def put_line_actual(body: dict):
    budget.save_line_actual(body["code"], body["day"], body.get("amount"), body.get("granularity", "M"),
                            body.get("note"), body.get("by"))
    kpi.bump()
    return {"ok": True}


@router.get("/budget/template")
def budget_template(version: int):
    v = budget.version(version)
    return _xlsx(pio.budget_template(version), f"Budget_{periods.fy_label(v['fy']).replace('/', '-')}_{v['id']}.xlsx")


@router.post("/budget/import")
def budget_import(version: int = Form(...), file: UploadFile = File(...), by: str | None = Form(None)):
    return pio.import_budget(file.file.read(), version, by)


# ------------------------------------------------------------------ monitoring & statements
@router.get("/monitoring")
def monitoring(fy: int | None = None, month: str | None = None, version: int | None = None):
    fy = _fy(fy)
    out = reports.monitoring(fy, _month(month, fy), version)
    if out is None:
        raise HTTPException(404, "No budget for this year yet.")
    return budget.to_json(out)


@router.get("/monitoring/export")
def monitoring_export(fy: int | None = None, month: str | None = None, version: int | None = None):
    fy = _fy(fy)
    m = _month(month, fy)
    return _xlsx(reports.monitoring_xlsx(fy, m, version), f"Budget_monitoring_{m:%b_%Y}.xlsx")


@router.put("/monitoring/comment")
def monitoring_comment(body: dict):
    budget.save_comment(body["code"], body["month"], body.get("comment") or "", body.get("by"))
    return {"ok": True}


@router.get("/statements")
def statements(fy: int | None = None, version: int | None = None):
    fy = _fy(fy)
    st = finmodel.statements(fy, version)
    if st is None:
        raise HTTPException(404, "No budget for this year yet.")
    for k in ("budget", "actual"):
        st[k].pop("lines", None)
    st["model"] = finmodel.collection_model(fy, version)
    st["settings"] = settings.get(fy)
    return budget.to_json(st)


@router.get("/statements/drill")
def statements_drill(kind: str, type: str, month: int, fy: int | None = None, version: int | None = None,
                     code: str | None = None):
    """The original data behind one figure of the statements (a budget line, receipts, the loan schedule)."""
    fy = _fy(fy)
    v = budget.version(version) if version else budget.current(fy)
    from . import drill
    return budget.to_json(drill.drill(fy, v["id"], kind, type, code, month))


@router.get("/statements/drill/export")
def statements_drill_export(kind: str, type: str, month: int, fy: int | None = None, version: int | None = None,
                            code: str | None = None):
    fy = _fy(fy)
    v = budget.version(version) if version else budget.current(fy)
    from . import drill
    m = periods.months(fy)[month]
    return _xlsx(drill.export(fy, v["id"], kind, type, code, month), f"{code or type}_{m:%b_%Y}_records.xlsx")


@router.get("/statements/export")
def statements_export(fy: int | None = None, version: int | None = None):
    fy = _fy(fy)
    return _xlsx(reports.statements_xlsx(fy, version), f"Financial_statements_{periods.fy_label(fy).replace('/', '-')}.xlsx")


@router.get("/statements/opening")
def opening(fy: int | None = None):
    fy = _fy(fy)
    return budget.to_json({"rows": finmodel._opening_bs(fy), "classes": finmodel.BS_CLASSES,
                           "note": settings.get(fy).get("opening_bs_note")})


@router.put("/statements/opening")
def put_opening(body: dict, fy: int | None = None):
    fy = _fy(fy)
    pio.save_opening_bs(fy, body.get("rows") or [])
    if body.get("note") is not None:
        settings.save(fy, {"opening_bs_note": body["note"]})
    return {"ok": True}


@router.get("/statements/opening/template")
def opening_template(fy: int | None = None):
    fy = _fy(fy)
    return _xlsx(pio.opening_bs_template(fy), f"Opening_balance_sheet_{fy}.xlsx")


@router.post("/statements/opening/import")
def opening_import(fy: int = Form(...), file: UploadFile = File(...)):
    return pio.import_opening_bs(file.file.read(), fy)


# ------------------------------------------------------------------ dashboards & KPIs
@router.get("/dashboard/{dept}")
def dashboard(dept: str, fy: int | None = None, month: str | None = None, version: int | None = None):
    fy = _fy(fy)
    return budget.to_json(kpi.dashboard(dept.upper(), fy, _month(month, fy), version))


@router.get("/overview")
def overview(fy: int | None = None, month: str | None = None):
    fy = _fy(fy)
    m = _month(month, fy)
    out = []
    for d in kpi.departments():
        dash = kpi.dashboard(d["code"], fy, m)
        out.append({"dept": d, "counts": dash["counts"], "headline": [r for r in dash["rows"] if r["headline"]],
                    "red": [r for r in dash["rows"] if r["m_rag"] == "red"][:8]})
    return budget.to_json({"fy": fy, "month": m, "departments": out, "model": finmodel.collection_model(fy)})


@router.get("/kpi/{code}")
def kpi_detail(code: str, fy: int | None = None, month: str | None = None, version: int | None = None):
    fy = _fy(fy)
    return budget.to_json(kpi.detail(code, fy, _month(month, fy), version))


@router.put("/kpi/{code}/note")
def kpi_note(code: str, body: dict):
    kpi.save_note(code, body["month"], body.get("comment"), body.get("action"), body.get("by"))
    return {"ok": True}


@router.put("/kpi/{code}/actual")
def kpi_actual(code: str, body: dict):
    kpi.save_actual(code, body["day"], body.get("value"), body.get("granularity", "M"), body.get("note"), body.get("by"))
    return {"ok": True}


@router.put("/kpi/{code}/target")
def kpi_target(code: str, body: dict):
    kpi.save_target(code, body["month"], body.get("value"), int(body["version"]))
    return {"ok": True}


@router.get("/register")
def register(dept: str | None = None):
    return budget.to_json(kpi.defs(dept, active_only=False))


@router.put("/register/{code}")
def register_update(code: str, body: dict):
    kpi.update_def(code, body)
    return {"ok": True}


@router.post("/register")
def register_create(body: dict):
    kpi.create_def(body)
    return {"ok": True}


@router.get("/entry")
def entry(dept: str, fy: int | None = None, month: str | None = None, version: int | None = None):
    """Figures for the data-entry screen: every KPI of a department for one month, with the
    entered monthly value, the daily values and the system's own figure."""
    fy = _fy(fy)
    m = _month(month, fy)
    i = periods.month_index(m)
    e = kpi.engine(fy, version)
    out = []
    for d in kpi.defs(dept.upper()):
        days = e.man_d.get(d["code"], {}).get(i, {})
        out.append({"code": d["code"], "name": d["name"], "unit": d["unit"], "section": d["section"], "agg": d["agg"],
                    "polarity": d["polarity"], "kind": kpi._kind(d), "source": d["actual_source"],
                    "locked": kpi.is_locked(d), "target_locked": bool(d["target_source"]),
                    "entered": e.man_m.get(d["code"], {}).get(i), "daily": {k.isoformat(): v for k, v in days.items()},
                    "value": e.actual(d["code"])[i], "target": e.target(d["code"])[i],
                    "target_source": d["target_source"]})
    return budget.to_json({"dept": dept.upper(), "month": m, "fy": fy, "rows": out, "days": periods.days_in(m),
                           "version": e.v})


def _opt_month(month: str | None, fy: int):
    if not month:
        return None
    m = periods.parse_month(month)
    if periods.fy_of(m) != fy:
        raise HTTPException(400, f"{m:%B %Y} is not in FY {periods.fy_label(fy)}")
    return m


@router.get("/templates/kpi-actuals")
def t_kpi_actuals(dept: str, fy: int | None = None, month: str | None = None, site: str | None = None,
                  scope: str = "manual"):
    """Only the indicators typed in by hand. month=YYYY-MM-01 gives a one-month template with a
    day-by-day grid; site= limits it to one site / section."""
    fy = _fy(fy)
    m = _opt_month(month, fy)
    when = f"{m:%b_%Y}" if m else periods.fy_label(fy).replace("/", "-")
    tag = "".join(ch for ch in (site or "") if ch.isalnum() or ch in " -")[:30].strip().replace(" ", "_")
    return _xlsx(pio.kpi_actuals_template(dept.upper(), fy, m, site=site or None),
                 f"KPI_actuals_{dept.upper()}{'_' + tag if tag else ''}_{when}.xlsx")


@router.post("/import/kpi-actuals")
def i_kpi_actuals(fy: int = Form(...), file: UploadFile = File(...), dept: str | None = Form(None), by: str | None = Form(None),
                  month: str | None = Form(None)):
    return pio.import_kpi_actuals(file.file.read(), fy, by, dept.upper() if dept else None, _opt_month(month, fy))


@router.get("/actuals/kpi")
def actuals_kpi(dept: str, fy: int | None = None, version: int | None = None, scope: str = "all"):
    """The dashboard's Actuals sheet: every indicator x 12 months, with what was typed in (monthly or
    daily), the figure used and the target."""
    fy = _fy(fy)
    e = kpi.engine(fy, version)
    rows = []
    for d in kpi.defs(None if dept.upper() == "ALL" else dept.upper()):
        if scope == "manual" and d["actual_source"]:
            continue
        man, days = e.man_m.get(d["code"], {}), e.man_d.get(d["code"], {})
        act, tgt = e.actual(d["code"]), e.target(d["code"])
        rows.append({"code": d["code"], "ref": d.get("ref"), "name": d["name"], "unit": d["unit"], "section": d["section"],
                     "agg": d["agg"], "polarity": d["polarity"], "kind": kpi._kind(d), "manual": not d["actual_source"],
                     "locked": kpi.is_locked(d),
                     "entered": [man.get(i) for i in range(12)], "daily": [len(days.get(i, {})) for i in range(12)],
                     "value": act, "target": tgt})
    rm = settings.reporting_month(fy)
    return budget.to_json({"fy": fy, "months": periods.months(fy), "rows": rows, "version": e.v,
                           "reporting_month": rm})


@router.get("/actuals/lines")
def actuals_lines(fy: int | None = None, scope: str = "all"):
    """Budget lines x 12 months: budget, actual used, and which months were typed in."""
    fy = _fy(fy)
    v = budget.current(fy)
    ls = budget.lines(v["id"])
    acts = budget.line_actuals(fy, {ln["code"]: ln for ln in ls})
    m, d = budget._manual(fy)
    rows = []
    for ln in ls:
        if scope == "manual" and ln["auto_source"]:
            continue
        rows.append({"code": ln["code"], "name": ln["name"], "section": ln["section"], "grp": ln["grp"],
                     "dept": ln.get("dept"), "manual": not ln["auto_source"],
                     "entered": [m.get((ln["code"], i)) for i in range(12)],
                     "daily": [len(d.get((ln["code"], i), {})) for i in range(12)],
                     "value": acts[ln["code"]], "budget": ln["months"]})
    return budget.to_json({"fy": fy, "months": periods.months(fy), "rows": rows, "version": v,
                           "reporting_month": settings.reporting_month(fy)})


@router.get("/templates/kpi-targets")
def t_kpi_targets(dept: str, version: int):
    v = budget.version(version)
    return _xlsx(pio.kpi_targets_template(dept.upper(), v["fy"], version), f"KPI_targets_{dept.upper()}_{v['id']}.xlsx")


@router.post("/import/kpi-targets")
def i_kpi_targets(version: int = Form(...), file: UploadFile = File(...)):
    return pio.import_kpi_targets(file.file.read(), version)


@router.get("/templates/line-actuals")
def t_line_actuals(fy: int | None = None, month: str | None = None, scope: str = "manual", grp: str | None = None):
    fy = _fy(fy)
    m = _opt_month(month, fy)
    when = f"{m:%b_%Y}" if m else periods.fy_label(fy).replace("/", "-")
    return _xlsx(pio.line_actuals_template(fy, m, grp=grp), f"Budget_actuals_{when}.xlsx")


@router.post("/import/line-actuals")
def i_line_actuals(fy: int = Form(...), file: UploadFile = File(...), by: str | None = Form(None),
                   month: str | None = Form(None)):
    return pio.import_line_actuals(file.file.read(), fy, by, _opt_month(month, fy))


@router.get("/pack")
def pack(fy: int | None = None, month: str | None = None):
    fy = _fy(fy)
    m = _month(month, fy)
    return _xlsx(reports.management_pack(fy, m), f"Management_pack_{m:%b_%Y}.xlsx")


# ------------------------------------------------------------------ budget preparation (v3.2)
from . import prep  # noqa: E402


@router.get("/prep/cycles")
def prep_cycles():
    out = []
    for c in prep.cycles():
        out.append({**c, "fy_label": periods.fy_label(c["fy"])})
    nxt = max([c["fy"] for c in out] + [max(budget.fys() or [periods.fy_of(date.today())])]) + (0 if out else 1)
    return budget.to_json({"cycles": out, "suggested_fy": nxt, "suggested_label": periods.fy_label(nxt),
                           "defaults": prep.DEFAULT_ASSUMPTIONS, "departments": kpi.departments()})


@router.post("/prep/cycles")
def prep_create(body: dict):
    return budget.to_json(prep.create_cycle(body, body.get("by")))


@router.patch("/prep/cycles/{cid}")
def prep_update(cid: int, body: dict):
    return budget.to_json(prep.update_cycle(cid, body))


@router.get("/prep/cycles/{cid}")
def prep_overview(cid: int, include: str = "APPROVED"):
    c = prep.consolidation(cid, include)
    c["ceilings"] = prep.ceilings(cid)
    return budget.to_json(c)


@router.post("/prep/cycles/{cid}/consolidate")
def prep_consolidate(cid: int, body: dict):
    return budget.to_json(prep.consolidate(cid, body.get("by"), body.get("include", "APPROVED")))


@router.get("/prep/cycles/{cid}/dept/{dept}")
def prep_detail(cid: int, dept: str):
    return budget.to_json(prep.detail(cid, dept.upper()))


@router.post("/prep/cycles/{cid}/dept/{dept}/items")
def prep_add_item(cid: int, dept: str, body: dict):
    s = prep.submission(cid, dept.upper())
    return budget.to_json(prep.save_item(s["id"], body, body.get("by")))


@router.put("/prep/cycles/{cid}/dept/{dept}/items/{iid}")
def prep_edit_item(cid: int, dept: str, iid: int, body: dict):
    s = prep.submission(cid, dept.upper())
    return budget.to_json(prep.save_item(s["id"], body, body.get("by"), iid))


@router.delete("/prep/cycles/{cid}/dept/{dept}/items/{iid}")
def prep_del_item(cid: int, dept: str, iid: int, by: str | None = None):
    s = prep.submission(cid, dept.upper())
    prep.delete_item(s["id"], iid, by)
    return {"ok": True}


@router.put("/prep/cycles/{cid}/dept/{dept}/items/{iid}/finance")
def prep_finance(cid: int, dept: str, iid: int, body: dict):
    s = prep.submission(cid, dept.upper())
    prep.finance_amount(s["id"], iid, body.get("amount"), body.get("note"), body.get("by"))
    return {"ok": True}


@router.post("/prep/cycles/{cid}/dept/{dept}/action")
def prep_action(cid: int, dept: str, body: dict):
    s = prep.submission(cid, dept.upper())
    return budget.to_json(prep.act(s["id"], body.get("action", ""), body.get("comment"), body.get("by")))


@router.get("/prep/cycles/{cid}/dept/{dept}/suggest/{code}")
def prep_suggest(cid: int, dept: str, code: str):
    return budget.to_json(prep.revenue_suggestion(cid, code.upper()))


@router.get("/prep/cycles/{cid}/dept/{dept}/template")
def prep_template(cid: int, dept: str):
    c = prep.cycle(cid)
    return _xlsx(prep.template(cid, dept.upper()),
                 f"Budget_{dept.upper()}_{periods.fy_label(c['fy']).replace('/', '-')}.xlsx")


@router.post("/prep/cycles/{cid}/dept/{dept}/import")
def prep_import(cid: int, dept: str, file: UploadFile = File(...), by: str | None = Form(None),
                replace: str | None = Form(None)):
    return prep.import_items(cid, dept.upper(), file.file.read(), by, str(replace).lower() in ("1", "true", "yes", "on"))


@router.post("/prep/cycles/{cid}/dept/{dept}/prefill-income")
def prep_prefill(cid: int, dept: str, body: dict):
    return prep.prefill_income(cid, dept.upper(), body.get("by"))
