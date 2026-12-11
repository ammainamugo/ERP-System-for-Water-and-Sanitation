"""Documents (v4.20): one record of every file, its versions, the records it belongs to, who may open it and who did.

Access follows the record. Each owning package registers its record kinds (@record("GL_JOURNAL", "Ledger journal",
("gl", "view"), path=…)). A user may open a document when they may view at least one record it is attached to, or hold the
documents right (records staff). Confidential document types (IDs, title deeds, bank statements, HR files …) also need the
record area's edit / approve right or documents:approve. Every opening, download and refusal is logged against the document.

Nothing is deleted here: a document is unlinked from a record (with a reason) and stays in the library until its retention
ends and a disposal list is approved (dms.retention).
"""
from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .. import db
from . import store

TZ = ZoneInfo("Africa/Nairobi")


@dataclass(frozen=True)
class RecordKind:
    key: str
    label: str
    right: tuple[str, str]                         # (module, action) that lets someone view the record
    path: Callable[[str], str | None] | None = None
    can: Callable[[dict, str], bool | None] | None = None    # an extra check (e.g. restricted CRM tickets); None = no opinion


RECORDS: dict[str, RecordKind] = {}


def record(key: str, label: str, right: tuple[str, str], path: Callable[[str], str | None] | None = None,
           can: Callable[[dict, str], bool | None] | None = None) -> RecordKind:
    rk = RecordKind(key.upper(), label, right, path, can)
    RECORDS[rk.key] = rk
    return rk


def _has(user: dict | None, module: str, action: str) -> bool:
    return bool(user) and action in ((user.get("rights") or {}).get(module) or [])


def _user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


def log(doc_id: int, action: str, by: str, version: int | None = None, via: str | None = None, detail: dict | None = None, conn=None):
    sql = "INSERT INTO dms_access_log (document_id, version, action, by_user, via, detail) VALUES (%s,%s,%s,%s,%s,%s)"
    args = (doc_id, version, action, by, via, json.dumps(detail, default=str) if detail else None)
    if conn is not None:
        conn.execute(sql, args)
    else:
        db.execute(sql, args)


# ------------------------------------------------------------------------------------------------ types and retention
def types(active_only: bool = False) -> list[dict]:
    rows = db.fetch_all("SELECT * FROM dms_types ORDER BY category, label")
    return [r for r in rows if r["active"] or not active_only]


def type_of(code: str) -> dict:
    t = db.fetch_one("SELECT * FROM dms_types WHERE code=%s", ((code or "OTHER").upper(),))
    if not t:
        raise HTTPException(400, f"Unknown document type {code}")
    return t


def fy_end(d: date) -> date:
    """30 June that closes the July–June financial year containing d."""
    return date(d.year if d.month <= 6 else d.year + 1, 6, 30)


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:                       # 29 February
        return d.replace(year=d.year + n, day=28)


def retention_until(t: dict, created: date, doc_date: date | None, record_closed: date | None) -> date | None:
    """The day after which the document may be proposed for disposal; None = permanent or not yet known."""
    rule, years = t["retention_from"], int(t["retention_years"])
    if rule == "PERMANENT":
        return None
    if rule == "CREATED":
        return _add_years(created, years)
    if rule == "FY_END":
        return _add_years(fy_end(doc_date or created), years)
    if rule == "RECORD_CLOSED":
        return _add_years(record_closed, years) if record_closed else None
    return None


def _today() -> date:
    return datetime.now(timezone.utc).astimezone(TZ).date()


def _one(conn, sql: str, args=()) -> dict | None:
    if conn is None:
        return db.fetch_one(sql, args)
    from psycopg.rows import dict_row
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def recompute(doc_id: int, conn=None):
    d = _one(conn, "SELECT d.*, t.retention_from, t.retention_years FROM dms_documents d JOIN dms_types t ON t.code=d.type WHERE d.id=%s", (doc_id,))
    if not d:
        return
    until = retention_until(d, d["created_at"].astimezone(TZ).date(), d["doc_date"], d["record_closed"])
    sql, args = "UPDATE dms_documents SET retention_until=%s WHERE id=%s", (until, doc_id)
    if conn is not None:
        conn.execute(sql, args)
    else:
        db.execute(sql, args)


# ------------------------------------------------------------------------------------------------ the search index
def reindex(doc_id: int, conn=None):
    """Title, number and references weigh most; type, tags and the file names next; the text of the latest version last."""
    sql = """UPDATE dms_documents d SET search =
               setweight(to_tsvector('simple', coalesce(d.title,'') || ' ' || d.doc_no || ' ' ||
                   coalesce((SELECT string_agg(l.record_ref || ' ' || replace(replace(l.record_ref,'-',' '),'/',' '), ' ')
                             FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL), '')), 'A') ||
               setweight(to_tsvector('english', coalesce(d.title,'')), 'A') ||
               setweight(to_tsvector('simple', coalesce((SELECT label FROM dms_types t WHERE t.code=d.type),'') || ' ' ||
                   array_to_string(d.tags, ' ') || ' ' ||
                   coalesce((SELECT string_agg(v.filename, ' ') FROM dms_versions v WHERE v.document_id=d.id), '')), 'B') ||
               setweight(to_tsvector('english', coalesce((SELECT v.text FROM dms_versions v WHERE v.document_id=d.id AND v.version=d.version), '')), 'C')
             WHERE d.id=%s"""
    if conn is not None:
        conn.execute(sql, (doc_id,))
    else:
        db.execute(sql, (doc_id,))


# ------------------------------------------------------------------------------------------------ adding
def _check_file(raw: bytes, filename: str | None, t: dict) -> str:
    if not raw:
        raise HTTPException(400, "The file is empty")
    if len(raw) > int(t["max_mb"]) * 1024 * 1024:
        raise HTTPException(400, f"{t['label']}: files up to {t['max_mb']} MB")
    ext = store.sniff(raw, filename)
    allowed = list(t["formats"] or [])
    if ext not in allowed and not (ext == "gif" and "png" in allowed):
        raise HTTPException(400, f"{t['label']}: {ext.upper()} files are not accepted here (accepted: {', '.join(a.upper() for a in allowed)})")
    return ext


def _version_row(conn, doc_id: int, version: int, raw: bytes, ext: str, filename: str | None, by: str, note: str | None) -> dict:
    scan = store.virus_scan(raw)
    if scan == "INFECTED":
        raise HTTPException(400, "The virus scanner found something in this file: it was not kept. Tell ICT.")
    sha, rel = store.put(raw, ext)
    thumb, pages = store.thumbnail(raw, ext, sha)
    text, status, source = store.text_now(raw, ext)
    name = (filename or f"document.{ext}").replace("\\", "/").split("/")[-1][:200]
    vid = conn.execute("""INSERT INTO dms_versions (document_id, version, filename, ext, mime, size, sha256, path, pages, thumb, text, text_status,
                                                   text_source, scan_status, note, uploaded_by)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                       (doc_id, version, name, ext, store.MIME.get(ext, "application/octet-stream"), len(raw), sha, rel, pages, thumb,
                        text, status, source, scan, note, by)).fetchone()[0]
    return {"id": vid, "sha256": sha, "ext": ext, "text_status": status}


def _next_no(conn) -> str:
    n = conn.execute("SELECT nextval('dms_doc_seq')").fetchone()[0]
    return f"DOC-{_today().year}-{n:06d}"


def add(raw: bytes, filename: str | None, type_code: str, by, title: str | None = None, links: list | None = None,
        doc_date: date | str | None = None, tags: list[str] | None = None, note: str | None = None, status: str = "ACTIVE",
        conn=None, created_at=None) -> dict:
    """Keep a new document and attach it. links: [(record_kind, record_ref) or (kind, ref, role)]. Re-uploading the same file
    for the same record and type returns the document already kept."""
    by = _user(by)
    t = type_of(type_code)
    if not t["active"]:
        raise HTTPException(400, f"{t['label']} is no longer in use")
    ext = _check_file(raw, filename, t)
    links = [(k.upper(), str(r).strip(), *(rest or ["ATTACHED"])) for k, r, *rest in (links or []) if str(r).strip()]
    for k, _, *_r in links:
        if k not in RECORDS:
            raise HTTPException(400, f"Unknown record kind {k}")
    sha = store.sha256(raw)
    if links:
        k, r = links[0][0], links[0][1]
        dup = db.fetch_one("""SELECT d.id FROM dms_documents d JOIN dms_versions v ON v.document_id=d.id AND v.version=d.version
                              JOIN dms_links l ON l.document_id=d.id AND l.removed_at IS NULL
                              WHERE v.sha256=%s AND d.type=%s AND l.record_kind=%s AND upper(l.record_ref)=upper(%s) AND d.status<>'DISPOSED' LIMIT 1""",
                          (sha, t["code"], k, r))
        if dup:
            return get(dup["id"])
    if isinstance(doc_date, str):
        doc_date = date.fromisoformat(doc_date[:10]) if doc_date else None
    def _insert(c):
        no = _next_no(c)
        did = c.execute("""INSERT INTO dms_documents (doc_no, type, title, status, tags, doc_date, created_by, updated_by, created_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,coalesce(%s, now())) RETURNING id""",
                        (no, t["code"], (title or (filename or t["label"])).strip()[:300], status, tags or [], doc_date, by, by,
                         created_at)).fetchone()[0]
        v = _version_row(c, did, 1, raw, ext, filename, by, note)
        for k, r, role in links:
            c.execute("""INSERT INTO dms_links (document_id, record_kind, record_ref, role, linked_by) VALUES (%s,%s,%s,%s,%s)
                         ON CONFLICT DO NOTHING""", (did, k, r, role, by))
        log(did, "UPLOAD", by, 1, f"{links[0][0]}:{links[0][1]}" if links else None, {"sha256": v["sha256"], "type": t["code"]}, conn=c)
        recompute(did, c)
        reindex(did, c)
        return did, no, v
    if conn is None:
        with db.connect() as c:
            did, no, v = _insert(c)
    else:
        did, no, v = _insert(conn)
    return {"id": did, "doc_no": no, "version": 1, "text_status": v["text_status"], "sha256": v["sha256"]}


def new_version(doc_id: int, raw: bytes, filename: str | None, by, note: str | None = None) -> dict:
    by = _user(by)
    d = _doc(doc_id)
    if d["status"] == "DISPOSED":
        raise HTTPException(400, "This document has been destroyed")
    if d["locked"]:
        raise HTTPException(400, "The record this document supports is final: add a new document instead of changing this one")
    t = type_of(d["type"])
    ext = _check_file(raw, filename, t)
    cur = db.fetch_one("SELECT sha256 FROM dms_versions WHERE document_id=%s AND version=%s", (doc_id, d["version"]))
    if cur and cur["sha256"] == store.sha256(raw):
        raise HTTPException(400, "This file is the same as the current version")
    with db.connect() as c:
        n = d["version"] + 1
        v = _version_row(c, doc_id, n, raw, ext, filename, by, note)
        c.execute("UPDATE dms_documents SET version=%s, updated_by=%s, updated_at=now() WHERE id=%s", (n, by, doc_id))
        log(doc_id, "NEW_VERSION", by, n, None, {"note": note, "sha256": v["sha256"]}, conn=c)
        reindex(doc_id, c)
    return get(doc_id)


def link(doc_id: int, kind: str, ref: str, by, role: str = "ATTACHED") -> dict:
    by = _user(by)
    kind = kind.upper()
    if kind not in RECORDS:
        raise HTTPException(400, f"Unknown record kind {kind}")
    d = _doc(doc_id)
    if d["status"] == "DISPOSED":
        raise HTTPException(400, "This document has been destroyed")
    with db.connect() as c:
        c.execute("""INSERT INTO dms_links (document_id, record_kind, record_ref, role, linked_by) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                  (doc_id, kind, str(ref).strip(), role if role in ("ATTACHED", "RELATED") else "RELATED", by))
        if d["status"] == "UNFILED":
            c.execute("UPDATE dms_documents SET status='ACTIVE', updated_by=%s, updated_at=now() WHERE id=%s", (by, doc_id))
        log(doc_id, "LINK", by, None, f"{kind}:{ref}", {"role": role}, conn=c)
        reindex(doc_id, c)
    return get(doc_id)


def unlink(doc_id: int, kind: str, ref: str, by, why: str) -> dict:
    by = _user(by)
    if not (why or "").strip():
        raise HTTPException(400, "Say why the document is removed from the record")
    d = _doc(doc_id)
    if d["locked"]:
        raise HTTPException(400, "The record this document supports is final: its documents stay attached")
    if on_hold(doc_id):
        raise HTTPException(400, "This document is under a legal hold")
    n = db.execute("""UPDATE dms_links SET removed_by=%s, removed_at=now(), removed_why=%s
                      WHERE document_id=%s AND record_kind=%s AND upper(record_ref)=upper(%s) AND removed_at IS NULL""",
                   (by, why, doc_id, kind.upper(), ref))
    if not n:
        raise HTTPException(404, "This document is not attached to that record")
    log(doc_id, "UNLINK", by, None, f"{kind.upper()}:{ref}", {"why": why})
    reindex(doc_id)
    return get(doc_id)


def edit(doc_id: int, body: dict, by) -> dict:
    by = _user(by)
    d = _doc(doc_id)
    if d["status"] == "DISPOSED":
        raise HTTPException(400, "This document has been destroyed")
    fields = {}
    if "title" in body and (body["title"] or "").strip():
        fields["title"] = body["title"].strip()[:300]
    if "type" in body and body["type"] != d["type"]:
        if d["locked"]:
            raise HTTPException(400, "The record is final: the document type cannot change")
        fields["type"] = type_of(body["type"])["code"]
    if "tags" in body:
        fields["tags"] = [str(x).strip()[:40] for x in (body["tags"] or []) if str(x).strip()][:20]
    if "doc_date" in body:
        fields["doc_date"] = date.fromisoformat(body["doc_date"][:10]) if body["doc_date"] else None
    if not fields:
        return get(doc_id)
    sets = ", ".join(f"{k}=%s" for k in fields)
    with db.connect() as c:
        c.execute(f"UPDATE dms_documents SET {sets}, updated_by=%s, updated_at=now() WHERE id=%s", (*fields.values(), by, doc_id))
        log(doc_id, "EDIT", by, None, None, {k: {"before": d.get(k), "after": v} for k, v in fields.items()}, conn=c)
        recompute(doc_id, c)
        reindex(doc_id, c)
    return get(doc_id)


# ------------------------------------------------------------------------------------------------ records' life
def lock(kind: str, ref: str, by: str = "system") -> int:
    """The record is final (posted, paid, approved): its documents cannot get new versions or be removed."""
    n = db.execute("""UPDATE dms_documents SET locked=TRUE, updated_at=now() WHERE NOT locked AND id IN
                      (SELECT document_id FROM dms_links WHERE record_kind=%s AND upper(record_ref)=upper(%s) AND removed_at IS NULL AND role='ATTACHED')""",
                   (kind.upper(), ref))
    return n


def close_record(kind: str, ref: str, closed: date | None = None) -> int:
    """The record has ended (account closed, contract ended, person left): retention that runs from the closure starts."""
    closed = closed or _today()
    ids = [r["document_id"] for r in db.fetch_all("""SELECT DISTINCT document_id FROM dms_links WHERE record_kind=%s AND upper(record_ref)=upper(%s)
                                                      AND removed_at IS NULL""", (kind.upper(), ref))]
    for i in ids:
        db.execute("UPDATE dms_documents SET record_closed=coalesce(record_closed, %s) WHERE id=%s", (closed, i))
        recompute(i)
    return len(ids)


def on_hold(doc_id: int) -> list[dict]:
    return db.fetch_all("""SELECT h.* FROM dms_holds h WHERE h.lifted_at IS NULL AND (
                               (h.scope='DOCUMENT' AND h.document_id=%(d)s)
                            OR (h.scope='TYPE' AND h.type=(SELECT type FROM dms_documents WHERE id=%(d)s))
                            OR (h.scope='RECORD' AND EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=%(d)s AND l.record_kind=h.record_kind
                                                             AND upper(l.record_ref)=upper(h.record_ref))))""", {"d": doc_id})


# ------------------------------------------------------------------------------------------------ who may see
def _record_ok(user: dict, kind: str, ref: str) -> bool:
    rk = RECORDS.get(kind)
    if not rk or not _has(user, *rk.right):
        return False
    if rk.can:
        try:
            v = rk.can(user, ref)
        except HTTPException:
            return False
        if v is False:
            return False
    return True


def may_open(user: dict, d: dict, links: list[dict]) -> tuple[bool, str | None, str]:
    """(allowed, the record it goes through, why not)."""
    t = type_of(d["type"])
    live = [l for l in links if not l.get("removed_at")]
    if _has(user, "documents", "approve"):
        return True, "documents", ""
    if d["status"] == "UNFILED":
        return (_has(user, "documents", "add"), "documents", "This scan is waiting to be filed by records staff")
    via = next((l for l in live if _record_ok(user, l["record_kind"], l["record_ref"])), None)
    if via is None:
        if not live and _has(user, "documents", "view"):
            via = {"record_kind": "LIBRARY", "record_ref": d["doc_no"]}
        elif _has(user, "documents", "view") and not t["confidential"]:
            via = {"record_kind": "LIBRARY", "record_ref": d["doc_no"]}
        else:
            what = ", ".join(sorted({RECORDS[l['record_kind']].label.lower() for l in live if l["record_kind"] in RECORDS})) or "its records"
            return False, None, f"You cannot open this document: you do not have access to {what}"
    if t["confidential"] and via["record_kind"] != "LIBRARY":
        rk = RECORDS[via["record_kind"]]
        if not (_has(user, rk.right[0], "edit") or _has(user, rk.right[0], "approve")):
            return False, None, f"{t['label']} is confidential: it needs more than view access to {rk.label.lower()}"
    if t["confidential"] and via["record_kind"] == "LIBRARY":
        return False, None, f"{t['label']} is confidential: open it from its record"
    return True, f"{via['record_kind']}:{via['record_ref']}", ""


def _doc(doc_id: int) -> dict:
    d = db.fetch_one("SELECT * FROM dms_documents WHERE id=%s", (doc_id,))
    if not d:
        raise HTTPException(404, "Document not found")
    return d


def _links(doc_id: int, include_removed: bool = False) -> list[dict]:
    rows = db.fetch_all(f"""SELECT * FROM dms_links WHERE document_id=%s {'' if include_removed else 'AND removed_at IS NULL'} ORDER BY id""", (doc_id,))
    for r in rows:
        rk = RECORDS.get(r["record_kind"])
        r["label"] = rk.label if rk else r["record_kind"]
        r["path"] = rk.path(r["record_ref"]) if rk and rk.path else None
    return rows


def guard(user: dict, doc_id: int, action: str = "VIEW") -> tuple[dict, str]:
    d = _doc(doc_id)
    ok, via, why = may_open(user, d, _links(doc_id))
    if not ok:
        log(doc_id, "REFUSED", user.get("username") or "?", None, None, {"action": action, "why": why})
        raise HTTPException(403, why)
    return d, via


def get(doc_id: int, user: dict | None = None) -> dict:
    """The document with its versions, links, holds and retention. With a user: checked and logged as a VIEW."""
    d = _doc(doc_id)
    via = None
    if user is not None:
        d, via = guard(user, doc_id)
        log(doc_id, "VIEW", user["username"], d["version"], via)
    t = type_of(d["type"])
    versions = db.fetch_all("""SELECT id, version, filename, ext, mime, size, sha256, pages, thumb IS NOT NULL has_thumb, text_status, text_source,
                                      scan_status, note, uploaded_by, uploaded_at, destroyed_at, (path IS NOT NULL) kept
                               FROM dms_versions WHERE document_id=%s ORDER BY version DESC""", (doc_id,))
    d.pop("search", None)
    return {**d, "type_label": t["label"], "category": t["category"], "confidential": t["confidential"], "retention_rule":
            {"years": t["retention_years"], "from": t["retention_from"]}, "versions": versions, "links": _links(doc_id, True),
            "holds": on_hold(doc_id), "via": via,
            "access": db.fetch_all("SELECT action, by_user, via, version, detail, at FROM dms_access_log WHERE document_id=%s ORDER BY id DESC LIMIT 60",
                                   (doc_id,)) if user is not None else []}


def count(kind: str, ref: str) -> int:
    return db.fetch_one("""SELECT count(DISTINCT l.document_id) n FROM dms_links l JOIN dms_documents d ON d.id=l.document_id
                           WHERE l.record_kind=%s AND upper(l.record_ref)=upper(%s) AND l.removed_at IS NULL AND d.status <> 'DISPOSED'""",
                        (kind.upper(), ref))["n"]


def for_record(kind: str, ref: str, user: dict | None = None) -> list[dict]:
    """The documents attached to (or related to) one record; each says whether this user may open it."""
    rows = db.fetch_all("""SELECT d.id, d.doc_no, d.type, t.label type_label, t.confidential, d.title, d.status, d.version, d.locked, d.doc_date,
                                  d.retention_until, d.created_by, d.created_at, l.role, l.record_kind, l.record_ref,
                                  v.id version_id, v.filename, v.ext, v.mime, v.size, v.pages, v.thumb IS NOT NULL has_thumb, v.text_status,
                                  v.uploaded_by, v.uploaded_at
                           FROM dms_links l JOIN dms_documents d ON d.id=l.document_id JOIN dms_types t ON t.code=d.type
                           JOIN dms_versions v ON v.document_id=d.id AND v.version=d.version
                           WHERE l.record_kind=%s AND upper(l.record_ref)=upper(%s) AND l.removed_at IS NULL ORDER BY d.id""", (kind.upper(), ref))
    if user is not None:
        for r in rows:
            ok, _, why = may_open(user, {"type": r["type"], "status": r["status"], "doc_no": r["doc_no"]}, _links(r["id"]))
            r["may_open"], r["why_not"] = ok, (why or None)
    return rows


# ------------------------------------------------------------------------------------------------ opening the file
def _watermark(raw: bytes, who: str, doc_no: str) -> bytes:
    import pymupdf
    stamp = f"{doc_no} · confidential · downloaded by {who} on {datetime.now(TZ):%d %b %Y %H:%M} EAT · do not share"
    with pymupdf.open(stream=raw, filetype="pdf") as d:
        for page in d:
            r = page.rect
            page.insert_text((24, r.height - 14), stamp, fontsize=7, color=(0.75, 0.1, 0.1), overlay=True)
        return d.tobytes(garbage=3, deflate=True)


def open_file(doc_id: int, user: dict, version: int | None = None, action: str = "DOWNLOAD") -> tuple[bytes, str, str]:
    """(bytes, mime, filename) after the access check; logged. Confidential and watermarked PDFs carry who and when."""
    d, via = guard(user, doc_id, action)
    v = db.fetch_one("SELECT * FROM dms_versions WHERE document_id=%s AND version=%s", (doc_id, version or d["version"]))
    if not v:
        raise HTTPException(404, "No such version")
    if not v["path"]:
        raise HTTPException(410, f"Version {v['version']} was destroyed on {v['destroyed_at']:%d %b %Y} (disposal {d.get('disposal_id') or ''})")
    raw = store.read(v["path"], v["sha256"])
    t = type_of(d["type"])
    if v["ext"] == "pdf" and (t["watermark"] or t["confidential"]) and action == "DOWNLOAD":
        try:
            raw = _watermark(raw, user["username"], d["doc_no"])
        except Exception:  # noqa: BLE001 - an unreadable PDF is served as kept
            pass
    log(doc_id, action, user["username"], v["version"], via)
    return raw, v["mime"], v["filename"]


def current_file(doc_id: int, version: int | None = None) -> dict:
    """The checked file of a version, for modules that serve their own documents after their own access check."""
    d = _doc(doc_id)
    v = db.fetch_one("SELECT * FROM dms_versions WHERE document_id=%s AND version=%s", (doc_id, version or d["version"]))
    if not v or not v["path"]:
        raise HTTPException(410, "The file is no longer kept")
    store.read(v["path"], v["sha256"])                       # refuses an altered file
    return {"file": store.path_of(v["path"]), "mime": v["mime"], "filename": v["filename"], "sha256": v["sha256"], "size": v["size"],
            "version": v["version"], "doc_no": d["doc_no"]}


def destroy_now(doc_id: int, by: str, reason: str) -> int:
    """Destroy a document at once, outside a disposal list: only for deletion the law requires (the data-protection purge of
    a previous owner's details, cis.archive), recorded on the document. Returns the bytes freed."""
    freed = 0
    for v in db.fetch_all("SELECT * FROM dms_versions WHERE document_id=%s AND path IS NOT NULL", (doc_id,)):
        if not db.fetch_one("SELECT 1 FROM dms_versions WHERE sha256=%s AND path IS NOT NULL AND document_id<>%s LIMIT 1", (v["sha256"], doc_id)):
            store.remove(v["path"])
            store.remove(v["thumb"])
            freed += int(v["size"])
        db.execute("UPDATE dms_versions SET path=NULL, thumb=NULL, text=NULL, destroyed_at=now() WHERE id=%s", (v["id"],))
    db.execute("UPDATE dms_documents SET status='DISPOSED', disposed_at=now(), search=NULL, updated_by=%s, updated_at=now() WHERE id=%s", (by, doc_id))
    log(doc_id, "DISPOSE", by, None, None, {"reason": reason, "outside_list": True})
    return freed


def thumb(doc_id: int, user: dict) -> bytes:
    d, _ = guard(user, doc_id, "PREVIEW")
    v = db.fetch_one("SELECT thumb FROM dms_versions WHERE document_id=%s AND version=%s", (doc_id, d["version"]))
    if not v or not v["thumb"]:
        raise HTTPException(404, "No preview")
    p = store.path_of(v["thumb"])
    if not p.exists():
        raise HTTPException(404, "No preview")
    return p.read_bytes()


# ------------------------------------------------------------------------------------------------ search
def _kinds_visible(user: dict) -> list[str]:
    return [k for k, rk in RECORDS.items() if _has(user, *rk.right)]


def search(user: dict, q: str = "", type_code: str = "", category: str = "", kind: str = "", ref: str = "", year: int | None = None,
           status: str = "", text_status: str = "", sort: str = "", limit: int = 50, offset: int = 0) -> dict:
    """Full-text search over titles, numbers, references, types, tags, file names and the text inside (OCR included), with
    highlighted snippets. Records staff (documents:view) see the whole library; others only what is attached to records they
    can view."""
    w, a = ["TRUE"], {}
    library = _has(user, "documents", "view")
    if not library:
        a["kinds"] = _kinds_visible(user) or ["-"]
        w.append("EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL AND l.record_kind = ANY(%(kinds)s))")
        w.append("d.status <> 'UNFILED'")
    q = (q or "").strip()
    rank = "0"
    if q:
        a["q"], a["like"] = q, f"%{q.replace('%', '').replace('_', '')}%"
        a["qn"] = re.sub(r"[\s\-_/]+", "", q).upper()
        w.append("""(d.search @@ (websearch_to_tsquery('english', %(q)s) || websearch_to_tsquery('simple', %(q)s))
                     OR d.doc_no ILIKE %(like)s OR d.title ILIKE %(like)s
                     OR EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL
                                AND (l.record_ref ILIKE %(like)s OR regexp_replace(upper(l.record_ref), '[\\s\\-_/]+', '', 'g') = %(qn)s)))""")
        rank = """ts_rank_cd(d.search, websearch_to_tsquery('english', %(q)s) || websearch_to_tsquery('simple', %(q)s))
                  + CASE WHEN EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL
                         AND regexp_replace(upper(l.record_ref), '[\\s\\-_/]+', '', 'g') = %(qn)s) THEN 10 ELSE 0 END"""
    if type_code:
        a["t"] = type_code.upper()
        w.append("d.type=%(t)s")
    if category:
        a["c"] = category.upper()
        w.append("t.category=%(c)s")
    if kind:
        a["k"] = kind.upper()
        w.append("EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL AND l.record_kind=%(k)s)")
    if ref:
        a["r"] = ref.strip()
        w.append("EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL AND upper(l.record_ref)=upper(%(r)s))")
    if year:
        a["y"] = int(year)
        w.append("extract(year FROM coalesce(d.doc_date, d.created_at::date)) = %(y)s")
    if status:
        a["s"] = status.upper()
        w.append("d.status=%(s)s")
    else:
        w.append("d.status <> 'DISPOSED'")
    if text_status:
        a["ts"] = text_status.upper()
        w.append("v.text_status=%(ts)s")
    order = {"new": "d.created_at DESC", "old": "d.created_at", "title": "d.title"}.get(sort, f"({rank}) DESC, d.created_at DESC" if q else "d.created_at DESC")
    a["lim"], a["off"] = max(1, min(200, int(limit))), max(0, int(offset))
    where = " AND ".join(w)
    base = f"""FROM dms_documents d JOIN dms_types t ON t.code=d.type JOIN dms_versions v ON v.document_id=d.id AND v.version=d.version WHERE {where}"""
    snippet = ("ts_headline('english', coalesce(v.text, d.title), websearch_to_tsquery('english', %(q)s), "
               "'MaxFragments=2, MinWords=6, MaxWords=22, StartSel=<<, StopSel=>>')") if q else "NULL"
    rows = db.fetch_all(f"""SELECT d.id, d.doc_no, d.type, t.label type_label, t.category, t.confidential, d.title, d.status, d.version, d.doc_date,
                                   d.retention_until, d.locked, d.created_by, d.created_at, v.filename, v.ext, v.size, v.pages, v.text_status,
                                   v.thumb IS NOT NULL has_thumb, {snippet} snippet, ({rank}) score
                            {base} ORDER BY {order} LIMIT %(lim)s OFFSET %(off)s""", a)
    total = db.fetch_one(f"SELECT count(*) n {base}", a)["n"]
    ids = [r["id"] for r in rows]
    links = {}
    for l in db.fetch_all("SELECT document_id, record_kind, record_ref, role FROM dms_links WHERE document_id = ANY(%s) AND removed_at IS NULL ORDER BY id", (ids,)):
        rk = RECORDS.get(l["record_kind"])
        links.setdefault(l["document_id"], []).append({**l, "label": rk.label if rk else l["record_kind"],
                                                         "path": rk.path(l["record_ref"]) if rk and rk.path else None})
    for r in rows:
        r["links"] = links.get(r["id"], [])
    facets = {
        "types": db.fetch_all(f"SELECT d.type, t.label, count(*) n {base} GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 30", a),
        "kinds": db.fetch_all(f"""SELECT l.record_kind, count(DISTINCT d.id) n {base.replace('WHERE', 'JOIN dms_links l ON l.document_id=d.id AND l.removed_at IS NULL WHERE', 1)}
                                  GROUP BY 1 ORDER BY 2 DESC""", a),
        "years": db.fetch_all(f"SELECT extract(year FROM coalesce(d.doc_date, d.created_at::date))::int y, count(*) n {base} GROUP BY 1 ORDER BY 1 DESC", a),
    }
    for k in facets["kinds"]:
        k["label"] = RECORDS[k["record_kind"]].label if k["record_kind"] in RECORDS else k["record_kind"]
    return {"rows": rows, "total": total, "facets": facets, "library": library}
