"""HTTP endpoints for the general ledger and PSASB reporting (/api/gl/...)."""
import io
from datetime import date

import openpyxl
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from .. import db
from ..perf import budget, kpi, periods
from . import erp_ledger, frameworks as F
from . import ifrs, ledger, mapping, reconcile, revenue, tb

router = APIRouter(prefix="/api/gl", tags=["general ledger & PSASB reporting"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx(content: bytes, name: str):
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _ready():
    try:
        F.seed_builtin()
    except Exception:  # pragma: no cover - templates missing from assets
        pass


def _fy(fy):
    if fy:
        return fy
    r = db.fetch_one("SELECT max(fy) fy FROM gl_uploads WHERE active")
    return (r or {}).get("fy") or periods.fy_of(date.today())


# ------------------------------------------------------------------ meta
@router.get("/meta")
def meta():
    _ready()
    fys = [r["fy"] for r in db.fetch_all("SELECT DISTINCT fy FROM gl_net ORDER BY fy")]
    return budget.to_json({
        "fys": [{"fy": y, "label": periods.fy_label(y),
                 "months": {periods.MONTH_LABELS[m]: s for m, s in sorted(ledger.months_loaded(y).items())},
                 "detail": {periods.MONTH_LABELS[m]: d for m, d in sorted(ledger.months_detail(y).items())},
                 "last_month": max(ledger.months_loaded(y)) if ledger.months_loaded(y) else None,
                 "audited_prior": bool(mapping.audited(y - 1))} for y in fys],
        "default_fy": _fy(None), "month_labels": periods.MONTH_LABELS,
        "frameworks": F.frameworks(),
        "accounts": db.fetch_one("""SELECT count(*) FILTER (WHERE kind='POSTING') n,
                                           count(*) FILTER (WHERE kind='POSTING' AND account_no NOT IN (SELECT account_no FROM rf_map)) unmapped,
                                           count(*) FILTER (WHERE kind='POSTING' AND class IN ('INCOME','EXPENSE') AND budget_line IS NULL) no_budget
                                    FROM gl_accounts"""),
    })


# ------------------------------------------------------------------ trial balance uploads
@router.get("/uploads")
def uploads(fy: int | None = None):
    rows = db.fetch_all("SELECT id, filename, format, fy, period_from, period_to, months, basis, accounts, checks, uploaded_by, "
                        "uploaded_at, (parse_info IS NOT NULL) has_rows FROM gl_uploads"
                        + (" WHERE fy=%s" if fy else "") + " ORDER BY uploaded_at DESC", (fy,) if fy else None)
    for r in rows:
        live = reconcile.summary(r["id"])
        if live is not None:
            r["checks"] = live
    return budget.to_json(rows)


@router.get("/uploads/{uid}/reconcile")
def upload_reconcile(uid: int):
    return budget.to_json(reconcile.reconcile(uid))


@router.post("/uploads/{uid}/kinds")
def upload_kinds(uid: int, body: dict):
    r = reconcile.set_kinds(uid, body.get("changes") or {}, body.get("by"))
    mapping.auto_map(body.get("by") or "system", only_missing=True, fy=db.fetch_one("SELECT fy FROM gl_uploads WHERE id=%s", (r["id"],))["fy"])
    return r


@router.post("/uploads/{uid}/reapply")
def upload_reapply(uid: int, body: dict | None = None):
    return reconcile.reapply(uid, (body or {}).get("by"))


@router.post("/uploads/{uid}/opening")
def upload_opening(uid: int, body: dict):
    return reconcile.use_last_year(uid, body.get("accounts") or [], body.get("by"))


@router.post("/uploads")
def upload(file: UploadFile = File(...), by: str | None = Form(None), push_budget: bool = Form(True)):
    _ready()
    r = ledger.import_tb(file.file.read(), file.filename or "trial balance.xlsx", by, push_budget)
    if r.get("new_accounts"):
        r["mapped"] = mapping.auto_map(by or "system", only_missing=True, fy=r["fy"])
        if push_budget:
            r["budget"] = ledger.push_to_budget(r["fy"], by, r["id"])
    return budget.to_json(r)


@router.delete("/uploads/{uid}")
def delete_upload(uid: int):
    u = db.fetch_one("SELECT * FROM gl_uploads WHERE id=%s", (uid,))
    if not u:
        raise HTTPException(404, "Upload not found")
    db.execute("DELETE FROM gl_net WHERE upload_id=%s", (uid,))
    db.execute("DELETE FROM gl_opening WHERE upload_id=%s", (uid,))
    db.execute("DELETE FROM gl_uploads WHERE id=%s", (uid,))
    db.execute("DELETE FROM line_actuals WHERE source='GL' AND day BETWEEN %s AND %s", (periods.fy_start(u["fy"]), periods.fy_end(u["fy"])))
    if ledger.months_loaded(u["fy"]):
        ledger.push_to_budget(u["fy"], None, None)
    kpi.bump()
    return {"ok": True}


@router.get("/template")
def template(fy: int | None = None):
    fy = _fy(fy)
    opening = None
    if not db.fetch_one("SELECT 1 FROM gl_opening WHERE fy=%s LIMIT 1", (fy,)) and db.fetch_one("SELECT 1 FROM gl_net WHERE fy=%s LIMIT 1", (fy - 1,)):
        opening = ledger.closing(fy - 1, 11)
    return _xlsx(tb.template_xlsx(fy, ledger.accounts(), opening), f"Trial balance template {periods.fy_label(fy).replace('/', '-')}.xlsx")


# ------------------------------------------------------------------ chart of accounts & mapping
@router.get("/accounts")
def accounts(fy: int | None = None):
    _ready()
    fy = _fy(fy)
    have = ledger.months_loaded(fy)
    upto = max(have) if have else 11
    amounts = ledger.month_amounts(fy, upto)
    bal = ledger.closing(fy, upto)
    maps = {r["account_no"]: r["line_key"] for r in mapping.maps()}
    fw = F.active("QUARTERLY", fy) or F.active("ANNUAL", fy)
    lines = F.framework(fw["id"])["lines"] if fw else []
    by_key = {l["key"]: l for l in lines}
    out = []
    for a in ledger.accounts():
        k = maps.get(a["account_no"])
        ln = by_key.get(k) if k else None
        parent = by_key.get(ln["parent_key"]) if ln and ln["statement"] == "NOTE" else None
        out.append({**a, "line_key": k, "line_label": (parent or ln or {}).get("label"),
                    "note_line": ln["label"] if parent else None, "statement": (parent or ln or {}).get("statement"),
                    "line_missing": bool(k and not ln and not ifrs._resolve(k, set(by_key), by_key)),
                    "movement": sum(v or 0 for v in amounts.get(a["account_no"], [])[:upto + 1]),
                    "balance": bal.get(a["account_no"], 0.0)})
    v = budget.current(fy)
    blines = [{"code": ln["code"], "name": ln["name"], "line_type": ln["line_type"]} for ln in budget.lines(v["id"])] if v else []
    targets = [{"key": l["key"], "label": l["label"], "statement": l["statement"], "parent_key": l["parent_key"],
                "note_ref": l["note_ref"], "entity": l["change"] == "ENTITY"}
               for l in lines if l["kind"] == "LINE" and l["statement"] in ("SOPL", "SOFP", "NOTE")
               and (l["statement"] != "NOTE" or by_key.get(l["parent_key"], {}).get("statement") in ("SOPL", "SOFP"))]
    return budget.to_json({"fy": fy, "accounts": out, "budget_lines": blines, "targets": targets,
                           "framework": fw and {k: fw[k] for k in ("id", "code", "name")}})


@router.put("/accounts/{no}")
def update_account(no: str, body: dict):
    if not db.fetch_one("SELECT 1 FROM gl_accounts WHERE account_no=%s", (no,)):
        raise HTTPException(404, "Account not found")
    by = body.get("by")
    if "line_key" in body:
        mapping.set_map(no, body["line_key"], by)
    if "budget_line" in body:
        mapping.set_budget_line(no, body["budget_line"], by)
    if "class" in body:
        mapping.set_class(no, body["class"], by)
    if "budget_line" in body or "class" in body:
        for fy in [r["fy"] for r in db.fetch_all("SELECT DISTINCT fy FROM gl_net")]:
            ledger.push_to_budget(fy, by, None)
    return {"ok": True}


@router.post("/accounts/automap")
def automap(body: dict | None = None):
    body = body or {}
    fy = _fy(body.get("fy"))
    r = mapping.auto_map(body.get("by") or "system", only_missing=not body.get("all"), fy=fy)
    r["budget"] = ledger.push_to_budget(fy, body.get("by"), None)
    return r


@router.get("/accounts/export")
def accounts_export(fy: int | None = None):
    import xlsxwriter
    d = accounts(fy)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    hd = wb.add_format({"bold": True, "bg_color": "#1F3A5F", "font_color": "white", "border": 1})
    num = wb.add_format({"num_format": "#,##0;(#,##0)"})
    ws = wb.add_worksheet("Mapping")
    cols = ["Account No", "Name", "Kind", "Class", "Budget line", "PSASB line key", "Statement line", "Note line", "Movement", "Balance"]
    for c, h in enumerate(cols):
        ws.write(0, c, h, hd)
    for r, a in enumerate(d["accounts"], 1):
        for c, v in enumerate([a["account_no"], a["name"], a["kind"], a["class"], a["budget_line"] or "", a["line_key"] or "",
                               a["line_label"] or "", a["note_line"] or ""]):
            ws.write_string(r, c, str(v))
        ws.write_number(r, 8, a["movement"] or 0, num)
        ws.write_number(r, 9, a["balance"] or 0, num)
    ws.set_column(0, 0, 11)
    ws.set_column(1, 1, 36)
    ws.set_column(4, 4, 13)
    ws.set_column(5, 7, 44)
    ws.set_column(8, 9, 15)
    ws.freeze_panes(1, 2)
    ws.autofilter(0, 0, len(d["accounts"]), len(cols) - 1)
    ws2 = wb.add_worksheet("PSASB lines")
    for c, h in enumerate(["PSASB line key", "Statement", "Line", "Note", "Entity line"]):
        ws2.write(0, c, h, hd)
    for r, t in enumerate(d["targets"], 1):
        ws2.write_row(r, 0, [t["key"], t["statement"], t["label"], t["note_ref"] or "", "yes" if t["entity"] else ""])
    ws2.set_column(0, 0, 60)
    ws2.set_column(2, 2, 50)
    ws3 = wb.add_worksheet("Budget lines")
    for c, h in enumerate(["Code", "Name", "Type"]):
        ws3.write(0, c, h, hd)
    for r, b in enumerate(d["budget_lines"], 1):
        ws3.write_row(r, 0, [b["code"], b["name"], b["line_type"]])
    ws3.set_column(1, 1, 40)
    wb.close()
    return _xlsx(buf.getvalue(), "Chart of accounts mapping.xlsx")


@router.post("/accounts/import")
def accounts_import(file: UploadFile = File(...), by: str | None = Form(None)):
    wb = openpyxl.load_workbook(io.BytesIO(file.file.read()), read_only=True, data_only=True)
    ws = wb["Mapping"] if "Mapping" in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    head = [str(c or "").strip().lower() for c in rows[0]]
    try:
        ci, cb, ck = head.index("account no"), head.index("budget line"), head.index("psasb line key")
    except ValueError:
        raise HTTPException(400, "Use the mapping file downloaded from this page (columns Account No, Budget line, PSASB line key).") from None
    cc = head.index("class") if "class" in head else None
    known = {a["account_no"]: a for a in ledger.accounts()}
    keys = {l["key"] for f in F.frameworks() for l in F.framework(f["id"])["lines"]}
    n, bad = 0, []
    for r in rows[1:]:
        no = str(r[ci] or "").strip()
        if no not in known:
            continue
        k = str(r[ck] or "").strip() or None
        if k and k not in keys:
            bad.append(f"{no}: {k}")
            continue
        b = str(r[cb] or "").strip() or None
        if k != (mapping.maps(no) or [{}])[0].get("line_key"):
            mapping.set_map(no, k, by)
        if b != known[no]["budget_line"]:
            mapping.set_budget_line(no, b, by)
        if cc is not None and r[cc] and str(r[cc]).strip().upper() != known[no]["class"]:
            mapping.set_class(no, str(r[cc]).strip().upper(), by)
        n += 1
    for fy in [r["fy"] for r in db.fetch_all("SELECT DISTINCT fy FROM gl_net")]:
        ledger.push_to_budget(fy, by, None)
    return {"accounts": n, "unknown_keys": bad}


# ------------------------------------------------------------------ reporting templates
@router.get("/frameworks")
def frameworks():
    _ready()
    return budget.to_json(F.frameworks())


@router.get("/frameworks/{fid}")
def framework(fid: int):
    f = F.framework(fid)
    f["formulas"] = F.formulas(fid)
    mapped = {}
    for r in mapping.maps():
        mapped[r["line_key"]] = mapped.get(r["line_key"], 0) + 1
    for l in f["lines"]:
        l["accounts"] = 0 if l["kind"] != "LINE" else mapped.get(l["key"], 0) + sum(
            v for k, v in mapped.items() if k.startswith("N." + l["key"] + "."))
    return budget.to_json(f)


@router.get("/frameworks/{fid}/compare")
def compare(fid: int):
    return budget.to_json(F.compare(fid))


@router.post("/frameworks")
def load_framework(file: UploadFile = File(...), kind: str = Form(...), from_fy: int = Form(...),
                   name: str | None = Form(None), by: str | None = Form(None), based_on: int | None = Form(None)):
    _ready()
    if kind not in ("ANNUAL", "QUARTERLY"):
        raise HTTPException(400, "Choose annual or quarterly.")
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "Upload the PSASB template as a Word (.docx) file - save a .doc or PDF as .docx first.")
    f = F.load(file.file.read(), file.filename, kind, from_fy, name, by, based_on)
    return budget.to_json({"framework": {k: f[k] for k in ("id", "code", "name", "status")}, "compare": F.compare(f["id"])})


@router.post("/frameworks/{fid}/activate")
def activate(fid: int, body: dict | None = None):
    f = F.activate(fid, (body or {}).get("by"))
    return budget.to_json({k: f[k] for k in ("id", "code", "status")})


@router.delete("/frameworks/{fid}")
def delete_framework(fid: int):
    f = F.framework(fid)
    if f["status"] != "DRAFT":
        raise HTTPException(400, "Only a draft template can be deleted; retire an active one by activating its successor.")
    db.execute("DELETE FROM rf_lines WHERE framework_id=%s", (fid,))
    db.execute("DELETE FROM rf_formulas WHERE framework_id=%s", (fid,))
    db.execute("DELETE FROM rf_frameworks WHERE id=%s", (fid,))
    return {"ok": True}


@router.post("/frameworks/{fid}/lines")
def add_line(fid: int, body: dict):
    if not (body.get("label") or "").strip():
        raise HTTPException(400, "Name the line.")
    return {"key": F.add_line(fid, body)}


@router.delete("/frameworks/{fid}/lines/{key}")
def delete_line(fid: int, key: str):
    l = db.fetch_one("SELECT * FROM rf_lines WHERE framework_id=%s AND key=%s", (fid, key))
    if not l or l["change"] != "ENTITY":
        raise HTTPException(400, "Only lines the organisation added can be removed.")
    db.execute("DELETE FROM rf_lines WHERE framework_id=%s AND key=%s", (fid, key))
    for k, v in F.formulas(fid).items():
        if key in (v or "").split("+"):
            db.execute("UPDATE rf_formulas SET formula=%s WHERE framework_id=%s AND key=%s",
                       ("+".join(x for x in v.split("+") if x != key), fid, k))
    return {"ok": True}


# ------------------------------------------------------------------ audited figures
@router.get("/audited")
def audited(fy: int):
    _ready()
    fw = F.active("ANNUAL", fy) or F.active("QUARTERLY", fy)
    lines = [l for l in F.framework(fw["id"])["lines"] if l["statement"] in ("SOPL", "SOFP")] if fw else []
    vals = mapping.audited(fy)
    src = {r["line_key"]: r["source"] for r in db.fetch_all("SELECT line_key, source FROM rf_audited WHERE fy=%s", (fy,))}
    return budget.to_json({"fy": fy, "fy_label": periods.fy_label(fy),
                           "lines": [{"key": l["key"], "label": l["label"], "statement": l["statement"], "kind": l["kind"],
                                      "value": vals.get(l["key"]), "source": src.get(l["key"])} for l in lines]})


@router.put("/audited")
def save_audited(body: dict):
    mapping.set_audited(int(body["fy"]), body.get("values") or {}, body.get("source") or "Entered", body.get("by"))
    return {"ok": True}


# ------------------------------------------------------------------ statements
@router.get("/statements")
def statements(fy: int | None = None, upto: int | None = None, kind: str | None = None, framework: int | None = None,
               source: str | None = None):
    _ready()
    return budget.to_json(ifrs.statements(_fy(fy), upto, kind, framework, source))


@router.get("/statements/export")
def statements_export(fy: int | None = None, upto: int | None = None, kind: str | None = None, source: str | None = None):
    fy = _fy(fy)
    content = ifrs.export_xlsx(fy, upto, kind, source)
    have = (erp_ledger if source == "erp" else ledger).months_loaded(fy)
    m = upto if upto is not None else max(have)
    tag = " (ERP ledger)" if source == "erp" else ""
    return _xlsx(content, f"PSASB statements {periods.months(fy)[m]:%b %Y}{tag}.xlsx")


# ------------------------------------------------------------------ adjusting journals
@router.get("/journals")
def journals(fy: int | None = None):
    return budget.to_json(ledger.journals(_fy(fy)))


@router.post("/journals")
def create_journal(body: dict):
    return {"id": ledger.save_journal(body, body.get("by"))}


@router.put("/journals/{jid}")
def update_journal(jid: int, body: dict):
    return {"id": ledger.save_journal(body, body.get("by"), jid)}


@router.post("/journals/{jid}/post")
def post_journal(jid: int, body: dict | None = None):
    ledger.post_journal(jid, (body or {}).get("by"))
    return {"ok": True}


@router.delete("/journals/{jid}")
def delete_journal(jid: int):
    ledger.delete_journal(jid)
    return {"ok": True}


# ------------------------------------------------------------------ revenue: billing system vs ledger
@router.get("/revenue")
def revenue_recon(fy: int | None = None):
    return budget.to_json(revenue.reconcile(_fy(fy)))


@router.get("/revenue/detail")
def revenue_detail(fy: int, group: str, month: int):
    return budget.to_json(revenue.detail(fy, group, month))


@router.put("/revenue/source")
def revenue_source(body: dict):
    return revenue.set_source(int(body["fy"]), body["group"], body["source"], body.get("note"), body.get("by"))


@router.put("/revenue/note")
def revenue_note(body: dict):
    return revenue.set_note(int(body["fy"]), body["group"], int(body["month"]), (body.get("note") or "").strip() or None, body.get("by"))


@router.get("/revenue/export")
def revenue_export(fy: int | None = None):
    fy = _fy(fy)
    return _xlsx(revenue.export_xlsx(fy), f"Revenue reconciliation FY {periods.fy_label(fy).replace('/', '-')}.xlsx")
