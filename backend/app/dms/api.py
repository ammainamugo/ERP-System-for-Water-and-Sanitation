"""/api/dms: the document library, a record's documents, versions, links, retention, holds, disposal and scanning (v4.20).

Access: /search, /documents, /records, /types and /kinds are open to every signed-in user and check in code (a document opens
for whoever may view one of its records); everything else needs the documents right (records staff): view to see the library
tools, add to scan and file, edit to change types, delete to propose disposal, approve for holds, disposal and integrity.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from . import core, retention, scan, store


def plain(x):
    """Rows (with dates, decimals, nested lists and dicts) as plain JSON values."""
    import json
    from datetime import date, datetime
    from decimal import Decimal

    def conv(v):
        if isinstance(v, (datetime, date)):
            return v.isoformat()
        if isinstance(v, Decimal):
            return float(v)
        if isinstance(v, (bytes, memoryview)):
            return None
        return str(v)
    return json.loads(json.dumps(x, default=conv))

router = APIRouter(prefix="/api/dms", tags=["documents"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _need(u: dict, action: str, module: str = "documents"):
    if not core._has(u, module, action):
        raise HTTPException(403, f"This needs the {action} right in {'the document library' if module == 'documents' else module}")


def _record_right(u: dict, kind: str, actions: tuple[str, ...]) -> bool:
    rk = core.RECORDS.get(kind.upper())
    return bool(rk) and any(core._has(u, rk.right[0], a) for a in actions)


def _file_response(raw: bytes, mime: str, name: str, inline: bool) -> Response:
    disp = "inline" if inline else "attachment"
    return Response(raw, media_type=mime, headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(name)}",
                                                    "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


# ------------------------------------------------------------------------------------------------ the library and one document
@router.get("/kinds")
def kinds(req: Request):
    u = _me(req)
    return {"kinds": [{"key": k, "label": r.label, "right": list(r.right), "visible": core._has(u, *r.right)} for k, r in sorted(core.RECORDS.items())]}


@router.get("/types")
def types(req: Request, all: bool = False):
    _me(req)
    return {"types": core.types(active_only=not all)}


@router.get("/search")
def search(req: Request, q: str = "", type: str = "", category: str = "", kind: str = "", ref: str = "", year: int | None = None,
           status: str = "", text_status: str = "", sort: str = "", limit: int = 50, offset: int = 0):
    return plain(core.search(_me(req), q, type, category, kind, ref, year, status, text_status, sort, limit, offset))


@router.get("/documents/{doc_id}")
def document(req: Request, doc_id: int):
    return plain(core.get(doc_id, _me(req)))


@router.get("/documents/{doc_id}/file")
def document_file(req: Request, doc_id: int, version: int | None = None, inline: bool = False):
    raw, mime, name = core.open_file(doc_id, _me(req), version, "VIEW" if inline else "DOWNLOAD")
    return _file_response(raw, mime, name, inline)


@router.get("/documents/{doc_id}/thumb")
def document_thumb(req: Request, doc_id: int):
    return Response(core.thumb(doc_id, _me(req)), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.put("/documents/{doc_id}")
def document_edit(req: Request, doc_id: int, body: dict = Body(...)):
    u = _me(req)
    d, via = core.guard(u, doc_id, "EDIT")
    if not (core._has(u, "documents", "edit") or (via and _record_right(u, via.split(":")[0], ("edit",)))):
        raise HTTPException(403, "Changing a document's details needs the edit right on its record or in the document library")
    return plain(core.edit(doc_id, body, u["username"]))


@router.post("/documents/{doc_id}/versions")
async def document_version(req: Request, doc_id: int, file: UploadFile = File(...), note: str | None = Form(None)):
    u = _me(req)
    d, via = core.guard(u, doc_id, "NEW_VERSION")
    if not (core._has(u, "documents", "edit") or (via and _record_right(u, via.split(":")[0], ("add", "edit")))):
        raise HTTPException(403, "A new version needs the add or edit right on the document's record")
    return plain(core.new_version(doc_id, await file.read(), file.filename, u["username"], note))


@router.post("/documents/{doc_id}/links")
def document_link(req: Request, doc_id: int, body: dict = Body(...)):
    u = _me(req)
    core.guard(u, doc_id, "LINK")
    kind = (body.get("record_kind") or "").upper()
    if not (core._has(u, "documents", "edit") or _record_right(u, kind, ("add", "edit"))):
        raise HTTPException(403, "Attaching to that record needs the add or edit right there")
    return plain(core.link(doc_id, kind, body.get("record_ref") or "", u["username"], body.get("role") or "RELATED"))


@router.post("/documents/{doc_id}/unlink")
def document_unlink(req: Request, doc_id: int, body: dict = Body(...)):
    u = _me(req)
    kind = (body.get("record_kind") or "").upper()
    if not (core._has(u, "documents", "edit") or _record_right(u, kind, ("edit",))):
        raise HTTPException(403, "Removing a document from that record needs the edit right there")
    return plain(core.unlink(doc_id, kind, body.get("record_ref") or "", u["username"], body.get("why") or ""))


# ------------------------------------------------------------------------------------------------ a record's documents
@router.get("/records/{kind}/{ref}")
def record_documents(req: Request, kind: str, ref: str):
    u = _me(req)
    kind = kind.upper()
    if kind not in core.RECORDS:
        raise HTTPException(404, "Unknown record kind")
    if not (core._has(u, "documents", "view") or core._record_ok(u, kind, ref)):
        raise HTTPException(403, f"You cannot see this {core.RECORDS[kind].label.lower()}")
    return {"documents": plain(core.for_record(kind, ref, u)), "kind": kind, "label": core.RECORDS[kind].label,
            "may_add": core._has(u, "documents", "add") or _record_right(u, kind, ("add", "edit"))}


@router.post("/records/{kind}/{ref}")
async def record_add(req: Request, kind: str, ref: str, file: UploadFile = File(...), type: str = Form("OTHER"), title: str | None = Form(None),
                     doc_date: str | None = Form(None), tags: str | None = Form(None), related: str | None = Form(None)):
    """Attach a new document to a record. related: other references it also belongs to, comma separated (KIND:REF)."""
    u = _me(req)
    kind = kind.upper()
    if kind not in core.RECORDS:
        raise HTTPException(404, "Unknown record kind")
    if not (core._has(u, "documents", "add") or (_record_right(u, kind, ("add", "edit")) and core._record_ok(u, kind, ref))):
        raise HTTPException(403, f"Attaching documents to this {core.RECORDS[kind].label.lower()} needs the add or edit right")
    links = [(kind, ref)]
    for x in (related or "").split(","):
        if ":" in x:
            k, r = x.split(":", 1)
            if k.strip().upper() in core.RECORDS and r.strip():
                links.append((k.strip().upper(), r.strip(), "RELATED"))
    doc = core.add(await file.read(), file.filename, type, u["username"], title=title, links=links, doc_date=doc_date or None,
                   tags=[t.strip() for t in (tags or "").split(",") if t.strip()])
    return plain(core.get(doc["id"]))


# ------------------------------------------------------------------------------------------------ records staff: types, overview
@router.get("/overview")
def overview():
    return plain(retention.overview())


@router.post("/types")
def type_add(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(_save_type(body, u["username"], new=True))


@router.put("/types/{code}")
def type_edit(req: Request, code: str, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(_save_type({**body, "code": code}, u["username"], new=False))


def _save_type(body: dict, by: str, new: bool) -> dict:
    import re

    from .. import db
    code = re.sub(r"[^A-Z0-9_]", "", (body.get("code") or "").upper())[:40]
    if not code:
        raise HTTPException(400, "Give the type a code (letters, digits, _)")
    cur = db.fetch_one("SELECT * FROM dms_types WHERE code=%s", (code,))
    if new and cur:
        raise HTTPException(400, "A type with this code exists")
    if not new and not cur:
        raise HTTPException(404, "Unknown type")
    base = cur or {}
    f = {k: body.get(k, base.get(k)) for k in ("label", "category", "retention_years", "retention_from", "confidential", "watermark", "max_mb",
                                                "formats", "note", "active")}
    if not (f["label"] or "").strip():
        raise HTTPException(400, "Name the type")
    if f["retention_from"] not in ("CREATED", "FY_END", "RECORD_CLOSED", "PERMANENT"):
        raise HTTPException(400, "Retention runs from CREATED, FY_END, RECORD_CLOSED or PERMANENT")
    fmts = [x for x in (f["formats"] or list(store.MIME)) if x in store.MIME]
    if not fmts:
        raise HTTPException(400, "Accept at least one file format")
    vals = (f["label"].strip(), (f["category"] or "GENERAL").upper(), int(f["retention_years"] or 0), f["retention_from"],
            bool(f["confidential"]), bool(f["watermark"]), int(f["max_mb"] or 20), fmts, f["note"], bool(True if f["active"] is None else f["active"]), by)
    if new:
        db.execute("""INSERT INTO dms_types (code, label, category, retention_years, retention_from, confidential, watermark, max_mb, formats, note, active, updated_by)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (code, *vals))
    else:
        db.execute("""UPDATE dms_types SET label=%s, category=%s, retention_years=%s, retention_from=%s, confidential=%s, watermark=%s, max_mb=%s,
                      formats=%s, note=%s, active=%s, updated_by=%s, updated_at=now() WHERE code=%s""", (*vals, code))
        if (cur["retention_years"], cur["retention_from"]) != (vals[2], vals[3]):       # retention dates follow the type
            for r in db.fetch_all("SELECT id FROM dms_documents WHERE type=%s AND status <> 'DISPOSED'", (code,)):
                core.recompute(r["id"])
    from ..approvals import service as approvals
    approvals.log("dms_type", code, "TYPE_ADDED" if new else "TYPE_CHANGED", by,
                  {"before": {k: cur.get(k) for k in ("retention_years", "retention_from", "confidential")} if cur else None,
                   "after": {"retention_years": vals[2], "retention_from": vals[3], "confidential": vals[4]}})
    return db.fetch_one("SELECT * FROM dms_types WHERE code=%s", (code,))


# ------------------------------------------------------------------------------------------------ holds and disposal
@router.get("/holds")
def holds(all: bool = False):
    return plain(retention.holds(active_only=not all))


@router.post("/holds")
def hold_add(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return plain(retention.place_hold(body, u["username"]))


@router.post("/holds/{hid}/lift")
def hold_lift(req: Request, hid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return plain(retention.lift_hold(hid, body.get("note") or "", u["username"]))


@router.get("/disposal/due")
def disposal_due(type: str = "", limit: int = 500):
    return plain(retention.due(limit=max(1, min(5000, limit)), type_code=type))


@router.get("/disposals")
def disposals(status: str = ""):
    return plain(retention.batches(status))


@router.get("/disposals/{bid}")
def disposal(bid: int):
    return plain(retention.batch(bid))


@router.post("/disposals")
def disposal_propose(req: Request, body: dict = Body(default={})):
    u = _me(req)
    _need(u, "delete")
    return plain(retention.propose(body, u["username"]))


@router.post("/disposals/{bid}/approve")
def disposal_approve(req: Request, bid: int, body: dict = Body(default={})):
    return plain(retention.approve(bid, body.get("note"), _me(req)["username"]))


@router.post("/disposals/{bid}/reject")
def disposal_reject(req: Request, bid: int, body: dict = Body(...)):
    return plain(retention.reject(bid, body.get("reason") or "", _me(req)["username"]))


@router.post("/disposals/{bid}/withdraw")
def disposal_withdraw(req: Request, bid: int):
    return plain(retention.cancel(bid, _me(req)["username"]))


@router.get("/disposals/{bid}/certificate")
def disposal_certificate(bid: int):
    b = retention.batch(bid)
    return _file_response(retention.certificate(bid), "application/pdf", f"destruction-certificate-{b['batch_no']}.pdf", True)


@router.post("/integrity")
def integrity(req: Request, limit: int = 2000):
    _need(_me(req), "approve")
    return plain(retention.verify(max(1, min(100000, limit))))


# ------------------------------------------------------------------------------------------------ scanning
@router.post("/cover-sheets")
def cover_sheets(req: Request, body: dict = Body(...)):
    u = _me(req)
    pdf, codes = scan.cover_sheets(body.get("items") or [], u["username"])
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": "inline; filename=cover-sheets.pdf", "X-Codes": ",".join(codes)})


@router.post("/scan")
async def scan_upload(req: Request, file: UploadFile = File(...)):
    u = _me(req)
    return plain(scan.process(await file.read(), file.filename, u["username"]))


@router.get("/scan/batches")
def scan_batches():
    return plain(scan.batches())


@router.get("/unfiled")
def unfiled():
    return plain(scan.unfiled())


@router.post("/unfiled/{doc_id}/file")
def unfiled_file(req: Request, doc_id: int, body: dict = Body(...)):
    u = _me(req)
    return plain(scan.file_it(doc_id, body, u["username"]))


@router.post("/ocr/run")
def ocr_run(req: Request, limit: int = 20):
    _need(_me(req), "edit")
    return {"done": store.process_pending(max(1, min(200, limit)))}
