"""Bulk scanning with cover sheets (v4.20).

Records staff print a cover sheet for each record (a QR code and the code in large letters, the record and the document
type), put it on top of that record's papers, and scan the whole pile as one PDF. The upload is split at every cover sheet:
the pages after a sheet become one document of its type, attached to its record. Pages before the first sheet, or after a
sheet that is not recognised, go to the "to file" tray for a person to file. Each document is OCR'd for search.
"""
from __future__ import annotations

import io
import secrets

from fastapi import HTTPException

from .. import db
from . import core, store

PREFIX = "DMS1:"


def _code() -> str:
    return "CS" + secrets.token_hex(4).upper()


def cover_sheets(items: list[dict], by) -> tuple[bytes, list[str]]:
    """One A4 page per item {record_kind, record_ref, type, title}; returns the PDF and the codes made."""
    by = core._user(by)
    if not items:
        raise HTTPException(400, "Choose at least one record")
    if len(items) > 200:
        raise HTTPException(400, "At most 200 cover sheets at a time")
    rows = []
    for it in items:
        kind, ref = (it.get("record_kind") or "").upper(), (it.get("record_ref") or "").strip()
        if kind not in core.RECORDS or not ref:
            raise HTTPException(400, "Each cover sheet needs a record")
        t = core.type_of(it.get("type") or "OTHER")
        code = _code()
        db.execute("INSERT INTO dms_cover_sheets (code, record_kind, record_ref, type, title, created_by) VALUES (%s,%s,%s,%s,%s,%s)",
                   (code, kind, ref, t["code"], (it.get("title") or "").strip() or None, by))
        rows.append((code, core.RECORDS[kind].label, ref, t["label"], (it.get("title") or "").strip()))
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    for code, label, ref, tlabel, title in rows:
        c.setFont("Helvetica-Bold", 30)
        c.drawCentredString(W / 2, H - 40 * mm, "SCAN COVER SHEET")
        c.setFont("Helvetica", 11)
        c.drawCentredString(W / 2, H - 50 * mm, "Put this sheet on top of the papers below and scan them together. Do not staple.")
        qr = QrCodeWidget(PREFIX + code)
        size = 90 * mm
        bx = qr.getBounds()
        d = Drawing(size, size, transform=[size / (bx[2] - bx[0]), 0, 0, size / (bx[3] - bx[1]), 0, 0])
        d.add(qr)
        renderPDF.draw(d, c, (W - size) / 2, H - 150 * mm)
        c.setFont("Courier-Bold", 34)
        c.drawCentredString(W / 2, H - 168 * mm, code)
        c.setFont("Helvetica-Bold", 16)
        c.drawCentredString(W / 2, H - 186 * mm, f"{label}: {ref}")
        c.setFont("Helvetica", 14)
        c.drawCentredString(W / 2, H - 198 * mm, f"Document type: {tlabel}")
        if title:
            c.drawCentredString(W / 2, H - 210 * mm, title[:80])
        c.setFont("Helvetica", 9)
        c.drawCentredString(W / 2, 20 * mm, f"Printed by {by}. Each sheet files the pages that follow it, up to the next sheet.")
        c.showPage()
    c.save()
    return buf.getvalue(), [r[0] for r in rows]


def _codes_on_page(page) -> list[str]:
    """Cover-sheet codes on a page: the QR code (rendered at 150 dpi), else the printed text layer."""
    import zxingcpp
    from PIL import Image
    found = []
    try:
        pix = page.get_pixmap(dpi=150)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        for r in zxingcpp.read_barcodes(img):
            if r.text.startswith(PREFIX):
                found.append(r.text[len(PREFIX):].strip())
    except Exception:  # noqa: BLE001 - an unreadable page is simply not a cover sheet
        pass
    if not found:
        t = page.get_text() or ""
        if "SCAN COVER SHEET" in t:
            found += [w for w in t.split() if w.startswith("CS") and len(w) == 10]
    return found


def process(raw: bytes, filename: str | None, by) -> dict:
    """Split a scanned PDF at its cover sheets and file each part."""
    import pymupdf
    by = core._user(by)
    if store.sniff(raw, filename) != "pdf":
        raise HTTPException(400, "Upload the scan as one PDF")
    if len(raw) > 200 * 1024 * 1024:
        raise HTTPException(400, "A scan batch can be up to 200 MB: split larger piles")
    src = pymupdf.open(stream=raw, filetype="pdf")
    parts, cur = [], {"code": None, "pages": []}
    for i, page in enumerate(src):
        codes = _codes_on_page(page)
        if codes:
            if cur["pages"] or cur["code"]:
                parts.append(cur)
            cur = {"code": codes[0], "pages": []}
        else:
            cur["pages"].append(i)
    parts.append(cur)
    n = db.fetch_one("SELECT count(*) + 1 n FROM dms_scan_batches")["n"]
    batch_no = f"SCN-{core._today().year}-{n:04d}"
    detail, filed, unfiled = [], 0, 0
    for p in parts:
        if not p["pages"]:
            if p["code"]:
                detail.append({"code": p["code"], "pages": 0, "result": "cover sheet with no pages after it"})
            continue
        out = pymupdf.open()
        for i in p["pages"]:
            out.insert_pdf(src, from_page=i, to_page=i)
        part = out.tobytes(garbage=3, deflate=True)
        out.close()
        sheet = db.fetch_one("SELECT * FROM dms_cover_sheets WHERE code=%s", (p["code"],)) if p["code"] else None
        pages = f"{p['pages'][0] + 1}–{p['pages'][-1] + 1}"
        if sheet:
            doc = core.add(part, f"{batch_no}-{sheet['code']}.pdf", sheet["type"], by,
                           title=sheet["title"] or f"{core.type_of(sheet['type'])['label']} — {sheet['record_ref']}",
                           links=[(sheet["record_kind"], sheet["record_ref"])], note=f"scanned in {batch_no}, pages {pages}")
            db.execute("UPDATE dms_cover_sheets SET used=used+1, last_used_at=now() WHERE code=%s", (sheet["code"],))
            filed += 1
            detail.append({"code": sheet["code"], "pages": len(p["pages"]), "range": pages, "document": doc["doc_no"], "id": doc["id"],
                           "record": f"{sheet['record_kind']} {sheet['record_ref']}", "result": "filed"})
        else:
            doc = core.add(part, f"{batch_no}-unfiled-{pages}.pdf", "OTHER", by, title=f"Unfiled scan {batch_no} pages {pages}",
                           status="UNFILED", note="no cover sheet" if not p["code"] else f"unknown cover sheet {p['code']}")
            unfiled += 1
            detail.append({"code": p["code"], "pages": len(p["pages"]), "range": pages, "document": doc["doc_no"], "id": doc["id"],
                           "result": "to file: unknown cover sheet" if p["code"] else "to file: no cover sheet before these pages"})
    total = src.page_count
    src.close()
    import json
    db.execute("""INSERT INTO dms_scan_batches (batch_no, filename, pages, filed, unfiled, detail, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (batch_no, filename, total, filed, unfiled, json.dumps(detail), by))
    return {"batch_no": batch_no, "pages": total, "filed": filed, "unfiled": unfiled, "detail": detail}


def batches() -> list[dict]:
    return db.fetch_all("SELECT * FROM dms_scan_batches ORDER BY id DESC LIMIT 100")


def unfiled() -> list[dict]:
    return db.fetch_all("""SELECT d.id, d.doc_no, d.title, d.created_by, d.created_at, v.pages, v.size, v.note, v.thumb IS NOT NULL has_thumb
                           FROM dms_documents d JOIN dms_versions v ON v.document_id=d.id AND v.version=d.version
                           WHERE d.status='UNFILED' ORDER BY d.id""")


def file_it(doc_id: int, body: dict, by) -> dict:
    """File a document from the tray: its record, and optionally its type and title."""
    d = core._doc(doc_id)
    if d["status"] != "UNFILED":
        raise HTTPException(400, "This document is already filed")
    if body.get("type") or body.get("title"):
        core.edit(doc_id, {k: body[k] for k in ("type", "title") if body.get(k)}, by)
    return core.link(doc_id, body.get("record_kind") or "", body.get("record_ref") or "", by)
