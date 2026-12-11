"""The bytes of every document (v4.20).

  * content-addressed: a file is kept once per SHA-256 under DATA_DIR/dms/ab/abcdef….ext, whatever it is attached to;
    every read checks the hash, so a file changed on disk is reported instead of served
  * the type is read from the bytes (magic numbers), never from the name or what the browser says
  * a first-page thumbnail for PDFs and images (PyMuPDF / Pillow)
  * text for search: the PDF text layer, Word, Excel, CSV and plain text at once; scans and photos are OCR'd in the
    background (Tesseract, when installed: apt install tesseract-ocr); without Tesseract they are marked NO_OCR
  * an optional virus scan when DMS_CLAMD is set (host:port or a socket path of a ClamAV daemon)
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import socket
import struct
import threading
import time
import zipfile
from pathlib import Path

from fastapi import HTTPException

from .. import config, db

log = logging.getLogger(__name__)
ROOT = Path(config.DATA_DIR)
DIR = ROOT / "dms"
MAX_TEXT = 400_000          # characters kept for search per version

MIME = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "tif": "image/tiff", "webp": "image/webp", "gif": "image/gif",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "doc": "application/msword", "xls": "application/vnd.ms-excel", "csv": "text/csv", "txt": "text/plain"}
IMAGES = ("jpg", "png", "tif", "webp", "gif")


# ------------------------------------------------------------------------------------------------ what the bytes are
def sniff(raw: bytes, filename: str | None = None) -> str:
    """The file's real type from its first bytes; raises 400 for anything not accepted."""
    h = raw[:16]
    if h.startswith(b"%PDF"):
        return "pdf"
    if h.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "tif"
    if h[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h.startswith(b"PK\x03\x04"):
        try:
            names = zipfile.ZipFile(io.BytesIO(raw)).namelist()
        except zipfile.BadZipFile:
            raise HTTPException(400, "The file is damaged (not a valid Office file)") from None
        if any(n.startswith("word/") for n in names):
            return "docx"
        if any(n.startswith("xl/") for n in names):
            return "xlsx"
        raise HTTPException(400, "Zip archives are not accepted: attach the documents themselves")
    if h.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):          # old Office (OLE): trust the extension between doc and xls
        return "xls" if (filename or "").lower().endswith(".xls") else "doc"
    if h[:2] == b"MZ" or h[:4] == b"\x7fELF" or h[:2] == b"#!":
        raise HTTPException(400, "Programs and scripts cannot be attached")
    try:
        txt = raw[:65536].decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "This kind of file is not accepted: attach a PDF, an image, a Word or Excel file, CSV or text") from None
    low = txt.lstrip().lower()
    if low.startswith("<?xml") and "urn:iso:std:iso:20022" in low[:3000] and not any(x in low for x in ("<script", "<!doctype", "<!entity", "<svg")):
        return "txt"                        # v4.24: bank payment files and statements (ISO 20022) are kept, and served as plain text
    if low.startswith(("<!doctype html", "<html", "<script", "<svg", "<?xml")):
        raise HTTPException(400, "Web pages, SVG and XML files are not accepted as documents")
    return "csv" if (filename or "").lower().endswith(".csv") else "txt"


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _rel(sha: str, ext: str) -> str:
    return f"dms/{sha[:2]}/{sha}.{ext}"


def put(raw: bytes, ext: str) -> tuple[str, str]:
    """Keep the bytes once; returns (sha256, path relative to DATA_DIR)."""
    sha = sha256(raw)
    rel = _rel(sha, ext)
    p = ROOT / rel
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + f".{os.getpid()}.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, p)
    return sha, rel


def path_of(rel: str) -> Path:
    p = (ROOT / rel).resolve()
    if not str(p).startswith(str(ROOT.resolve()) + os.sep):
        raise HTTPException(404, "File missing")
    return p


def read(rel: str, expect_sha: str | None) -> bytes:
    """The bytes, checked against their hash (a file altered on disk is never served)."""
    p = path_of(rel)
    if not p.exists():
        raise HTTPException(410, "The file is no longer kept (destroyed or missing)")
    raw = p.read_bytes()
    if expect_sha and sha256(raw) != expect_sha:
        log.error("dms: checksum mismatch for %s", rel)
        raise HTTPException(409, "The stored file does not match its fingerprint: it may have been altered. ICT has been told (see Documents → Integrity).")
    return raw


def remove(rel: str | None):
    if not rel:
        return
    try:
        p = path_of(rel)
        if p.exists():
            p.unlink()
    except HTTPException:
        pass


# ------------------------------------------------------------------------------------------------ previews
def thumbnail(raw: bytes, ext: str, sha: str) -> tuple[str | None, int | None]:
    """(path of a PNG thumbnail of the first page, number of pages)."""
    rel = f"dms/thumbs/{sha[:2]}/{sha}.png"
    out, pages = ROOT / rel, None
    try:
        if ext == "pdf":
            import pymupdf
            with pymupdf.open(stream=raw, filetype="pdf") as d:
                pages = d.page_count
                if not out.exists() and pages:
                    pix = d[0].get_pixmap(matrix=pymupdf.Matrix(0.5, 0.5))
                    out.parent.mkdir(parents=True, exist_ok=True)
                    pix.save(str(out))
        elif ext in IMAGES:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                pages = getattr(im, "n_frames", 1)
                if not out.exists():
                    im.seek(0)
                    im = im.convert("RGB")
                    im.thumbnail((360, 480))
                    out.parent.mkdir(parents=True, exist_ok=True)
                    im.save(out, "PNG")
        else:
            return None, None
    except Exception as e:  # noqa: BLE001 - a preview is a nicety
        log.warning("dms: no thumbnail (%s)", e)
        return None, pages
    return (rel if out.exists() else None), pages


# ------------------------------------------------------------------------------------------------ text for search
def tesseract() -> str | None:
    return shutil.which("tesseract")


def text_now(raw: bytes, ext: str) -> tuple[str | None, str, str | None]:
    """Text that can be read at once: (text, status, source). Scans and images: ('', 'OCR', None) for the background."""
    try:
        if ext == "pdf":
            import pymupdf
            with pymupdf.open(stream=raw, filetype="pdf") as d:
                t = "\n".join(p.get_text() for p in d)
            if len(t.strip()) >= 20:
                return t[:MAX_TEXT], "DONE", "TEXT_LAYER"
            return "", ("OCR" if tesseract() else "NO_OCR"), None
        if ext in IMAGES:
            return "", ("OCR" if tesseract() else "NO_OCR"), None
        if ext == "docx":
            import docx
            d = docx.Document(io.BytesIO(raw))
            parts = [p.text for p in d.paragraphs]
            for tb in d.tables:
                for row in tb.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
            return "\n".join(parts)[:MAX_TEXT], "DONE", "DOCX"
        if ext == "xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            parts = []
            for ws in wb.worksheets:
                parts.append(ws.title)
                for row in ws.iter_rows(values_only=True):
                    vals = [str(v) for v in row if v is not None]
                    if vals:
                        parts.append(" ".join(vals))
                    if sum(len(x) for x in parts) > MAX_TEXT:
                        break
            return "\n".join(parts)[:MAX_TEXT], "DONE", "XLSX"
        if ext in ("csv", "txt"):
            return raw.decode("utf-8", errors="replace")[:MAX_TEXT], "DONE", "PLAIN"
    except Exception as e:  # noqa: BLE001 - a broken file still keeps its name and links for search
        log.warning("dms: text extraction failed (%s)", e)
        return None, "FAILED", None
    return None, "NONE", None


def ocr(raw: bytes, ext: str, max_pages: int = 30) -> str:
    """OCR scans and images (English, Tesseract). PDFs are rendered at 200 dpi, page by page."""
    import pytesseract
    from PIL import Image
    texts = []
    if ext == "pdf":
        import pymupdf
        with pymupdf.open(stream=raw, filetype="pdf") as d:
            for i, page in enumerate(d):
                if i >= max_pages:
                    break
                pix = page.get_pixmap(dpi=200)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                texts.append(pytesseract.image_to_string(img))
    else:
        with Image.open(io.BytesIO(raw)) as im:
            for i in range(min(getattr(im, "n_frames", 1), max_pages)):
                im.seek(i)
                texts.append(pytesseract.image_to_string(im.convert("RGB")))
    return "\n".join(texts)[:MAX_TEXT]


def process_pending(limit: int = 10) -> int:
    """OCR the versions waiting for it (the background worker, and tests)."""
    from . import core
    done = 0
    for v in db.fetch_all("""SELECT id, document_id, ext, path, sha256 FROM dms_versions WHERE text_status IN ('OCR','PENDING') AND path IS NOT NULL
                             ORDER BY id LIMIT %s""", (limit,)):
        try:
            raw = read(v["path"], v["sha256"])
            if not tesseract():
                db.execute("UPDATE dms_versions SET text_status='NO_OCR' WHERE id=%s", (v["id"],))
                continue
            t = ocr(raw, v["ext"])
            db.execute("UPDATE dms_versions SET text=%s, text_status=%s, text_source='OCR' WHERE id=%s",
                       (t, "DONE" if t.strip() else "NONE", v["id"]))
            core.reindex(v["document_id"])
            done += 1
        except Exception as e:  # noqa: BLE001 - one bad scan must not stop the queue
            log.warning("dms: OCR failed for version %s (%s)", v["id"], e)
            db.execute("UPDATE dms_versions SET text_status='FAILED' WHERE id=%s", (v["id"],))
    return done


def start_worker(every_seconds: int = 20):
    def loop():
        while True:
            try:
                while process_pending() > 0:
                    pass
            except Exception:  # noqa: BLE001 - try again next time
                pass
            time.sleep(every_seconds)
    threading.Thread(target=loop, daemon=True, name="dms-ocr").start()


# ------------------------------------------------------------------------------------------------ virus scan (optional)
def virus_scan(raw: bytes) -> str:
    """CLEAN / INFECTED / NOT_SCANNED. Uses a ClamAV daemon when DMS_CLAMD is set (host:port or a unix socket path)."""
    target = os.getenv("DMS_CLAMD", "").strip()
    if not target:
        return "NOT_SCANNED"
    try:
        if ":" in target and not target.startswith("/"):
            host, port = target.rsplit(":", 1)
            s = socket.create_connection((host, int(port)), timeout=15)
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(15)
            s.connect(target)
        with s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(raw), 65536):
                chunk = raw[i:i + 65536]
                s.sendall(struct.pack(">I", len(chunk)) + chunk)
            s.sendall(struct.pack(">I", 0))
            reply = s.recv(4096).decode(errors="replace")
        return "INFECTED" if "FOUND" in reply else "CLEAN"
    except OSError as e:
        log.warning("dms: virus scanner not reachable (%s)", e)
        return "NOT_SCANNED"


def storage() -> dict:
    r = db.fetch_one("""SELECT count(*) versions, coalesce(sum(size),0) bytes, count(DISTINCT sha256) unique_files,
                               coalesce(sum(size) FILTER (WHERE path IS NOT NULL),0) kept
                        FROM dms_versions""")
    return {**r, "disk_free": shutil.disk_usage(ROOT).free if ROOT.exists() else None}
