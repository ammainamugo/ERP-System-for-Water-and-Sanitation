"""Documents attached to applications, requests, accounts, adjustments, money cases and tickets (ID, KRA PIN, title deed …).

v4.20: the files are kept by the documents service (app.dms): content-addressed and checked on every read, searchable (OCR),
with retention by document type, legal holds and approved disposal. This module keeps its listing (cis_documents, with dms_id)
so every screen that lists a record's documents is unchanged. Customer-facing uploads stay limited to PDF, JPEG and PNG.
"""
import base64
import re
from pathlib import Path

from fastapi import HTTPException

from .. import config, db
from ..dms import core as dms, store as dms_store
from .common import plain

DOC_DIR = Path(config.DATA_DIR) / "docs"          # where files were kept before v4.20 (moved into the documents store)
KINDS = {"APPLICATION_FORM": "Signed application form", "ID": "National ID / passport", "KRA_PIN": "KRA PIN certificate", "TITLE_DEED": "Title deed", "ALLOTMENT_LETTER": "Allotment letter",
         "SALE_AGREEMENT": "Sale agreement", "LEASE": "Lease / tenancy agreement", "CONSENT": "Landlord's consent",
         "POLICE_ABSTRACT": "Police abstract", "PHOTO": "Photo", "CERTIFICATE": "Company certificate",
         "LANDLORD_ID": "Landlord's ID / passport", "DRAWING": "Technical drawing (sewer plan, levels, inverts)",
         "BOREHOLE_PERMIT": "Borehole permit / WRA approval", "SUPPORT": "Supporting document (meter test, photo, letter …)", "RECEIPT": "Payment receipt / M-Pesa message", "APPROVAL_LETTER": "Approval / authority letter", "OTHER": "Other document"}
OWNERSHIP = ("TITLE_DEED", "ALLOTMENT_LETTER", "SALE_AGREEMENT", "LEASE")
MAX_BYTES = 8 * 1024 * 1024
CUSTOMER_FORMATS = ("pdf", "jpg", "png")


def _decode(data: str) -> tuple[str, str, bytes]:
    m = re.match(r"data:([\w/+.-]+);base64,(.*)$", data or "", re.S)
    if not m:
        raise HTTPException(400, "The file could not be read")
    raw = base64.b64decode(m.group(2))
    if len(raw) > MAX_BYTES:
        raise HTTPException(400, "Files must be under 8 MB")
    try:
        ext = dms_store.sniff(raw)                          # the type is read from the bytes, not from what the browser said
    except HTTPException:
        ext = None
    if ext not in CUSTOMER_FORMATS:
        raise HTTPException(400, "Attach a PDF, JPEG or PNG file")
    return dms_store.MIME[ext], ext, raw


def save(owner_type: str, owner_ref: str, kind: str, data: str, filename: str | None, by: str, conn=None) -> int:
    kind = (kind or "OTHER").upper()
    if kind not in KINDS:
        raise HTTPException(400, f"Unknown document type {kind}")
    mime, ext, raw = _decode(data)
    doc = dms.add(raw, filename or f"{kind.lower()}", kind, by or "system", title=f"{KINDS[kind]} — {owner_ref}",
                  links=[(owner_type, owner_ref)], conn=conn)
    sql = """INSERT INTO cis_documents (owner_type, owner_ref, kind, filename, stored, mime, size, uploaded_by, dms_id)
             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id"""
    args = (owner_type, owner_ref, kind, (filename or f"{kind.lower()}.{ext}")[:200], f"dms:{doc['id']}", mime, len(raw), by,
            doc["id"])
    if conn is not None:
        return conn.execute(sql, args).fetchone()[0]
    return db.fetch_one(sql, args)["id"]


def save_many(owner_type: str, owner_ref: str, files: list | None, by: str, conn=None) -> list:
    return [save(owner_type, owner_ref, f.get("kind"), f.get("data"), f.get("name"), by, conn) for f in (files or []) if f.get("data")]


def listing(owner_type: str, owner_ref: str):
    return plain(db.fetch_all("""SELECT id, kind, filename, mime, size, uploaded_by, at, dms_id FROM cis_documents
                                 WHERE owner_type=%s AND owner_ref=%s ORDER BY id""", (owner_type, owner_ref)))


def get(doc_id: int, by: str | None = None):
    """(the listing row, the path of the checked file). The caller has checked who may see the record."""
    d = db.fetch_one("SELECT * FROM cis_documents WHERE id=%s", (doc_id,))
    if not d:
        raise HTTPException(404, "Document not found")
    if d.get("dms_id"):
        v = dms.current_file(d["dms_id"])
        if by:
            dms.log(d["dms_id"], "DOWNLOAD", by, None, f"{d['owner_type']}:{d['owner_ref']}")
        return {**d, "mime": v["mime"]}, v["file"]
    p = (DOC_DIR / d["stored"]).resolve()
    if not str(p).startswith(str(DOC_DIR.resolve())) or not p.exists():
        raise HTTPException(404, "File missing")
    return d, p


# ------------------------------------------------------------------------------------------------ v4.20: the record kinds and the move
dms.record("ACCOUNT", "Customer account", ("cis_accounts", "view"), path=lambda r: f"/cis/accounts/{r}")
dms.record("APPLICATION", "New connection application", ("customers", "view"), path=lambda r: f"/cis/connections?q={r}")
dms.record("REQUEST", "Account service request", ("customers", "view"), path=lambda r: f"/cis/requests?q={r}")
dms.record("ADJUSTMENT", "Credit / debit note", ("adjustments", "view"), path=lambda r: f"/cis/adjustments?q={r}")
dms.record("MONEY_CASE", "Money case (re-allocation, reversal, refund)", ("payments", "view"), path=lambda r: "/cis/money-cases")
dms.record("ARCHIVE", "Archived previous-owner details", ("customers", "approve"))


def _crm_ok(user: dict, ref: str):
    from ..crm import tickets as T
    T.detail(ref, user["username"])          # raises for restricted tickets the person may not see
    return True


dms.record("CRM", "Customer care ticket", ("crm_tickets", "view"), path=lambda r: f"/crm/tickets?q={r}", can=_crm_ok)


def migrate() -> dict:
    """Move files kept before v4.20 into the documents store (once per file; the listing rows keep their ids)."""
    moved, missing = 0, 0
    for d in db.fetch_all("SELECT * FROM cis_documents WHERE dms_id IS NULL ORDER BY id LIMIT 5000"):
        p = (DOC_DIR / (d["stored"] or "")).resolve()
        if not str(p).startswith(str(DOC_DIR.resolve())) or not p.exists():
            missing += 1
            continue
        raw = p.read_bytes()
        kind = d["kind"] if d["kind"] in KINDS else "OTHER"
        try:
            doc = dms.add(raw, d["filename"], kind, d["uploaded_by"] or "migration", title=f"{KINDS[kind]} — {d['owner_ref']}",
                          links=[(d["owner_type"], d["owner_ref"])], note="moved into the documents store (v4.20)", created_at=d["at"])
        except HTTPException:
            missing += 1
            continue
        db.execute("UPDATE cis_documents SET dms_id=%s WHERE id=%s", (doc["id"], d["id"]))
        moved += 1
    return {"moved": moved, "missing": missing}
