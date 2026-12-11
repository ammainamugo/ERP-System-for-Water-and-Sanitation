"""Retention, legal holds and disposal (v4.20).

  * each document type says how long its documents are kept and from when (creation, the end of the financial year, the
    closure of the record they support, or permanently)
  * a legal hold (on a document, every document of a record, or a whole type) stops removal and disposal until it is lifted;
    the person who lifts it is not the person who placed it
  * disposal is never automatic: records staff propose a list of what has passed its retention date, another person
    approves it (the approvals service, "doc_disposal", 2 approvers by default), and only then are the files destroyed.
    The register keeps each document's number, type, title, dates and fingerprint, and a destruction certificate (PDF) is
    kept for the batch
"""
from __future__ import annotations

import io
import json
from fastapi import HTTPException

from .. import db
from ..approvals import service as approvals
from . import core, store

APPROVAL = "doc_disposal"


def _user(by) -> str:
    return core._user(by)


# ------------------------------------------------------------------------------------------------ legal holds
def holds(active_only: bool = True) -> list[dict]:
    rows = db.fetch_all(f"""SELECT h.*, d.doc_no, d.title,
                                   (SELECT count(*) FROM dms_documents x WHERE x.status <> 'DISPOSED' AND (
                                        (h.scope='DOCUMENT' AND x.id=h.document_id) OR (h.scope='TYPE' AND x.type=h.type)
                                     OR (h.scope='RECORD' AND EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=x.id AND l.removed_at IS NULL
                                                                      AND l.record_kind=h.record_kind AND upper(l.record_ref)=upper(h.record_ref))))) documents
                            FROM dms_holds h LEFT JOIN dms_documents d ON d.id=h.document_id
                            {'WHERE h.lifted_at IS NULL' if active_only else ''} ORDER BY h.placed_at DESC LIMIT 500""")
    return rows


def place_hold(body: dict, by) -> dict:
    by = _user(by)
    scope = (body.get("scope") or "").upper()
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(400, "Give the reason for the hold (the case, audit or request)")
    if scope == "DOCUMENT":
        doc = core._doc(int(body.get("document_id") or 0))
        args = (scope, doc["id"], None, None, None)
    elif scope == "RECORD":
        kind, ref = (body.get("record_kind") or "").upper(), (body.get("record_ref") or "").strip()
        if kind not in core.RECORDS or not ref:
            raise HTTPException(400, "Choose the record")
        args = (scope, None, kind, ref, None)
    elif scope == "TYPE":
        args = (scope, None, None, None, core.type_of(body.get("type"))["code"])
    else:
        raise HTTPException(400, "A hold is on a document, a record or a document type")
    r = db.fetch_one("""INSERT INTO dms_holds (scope, document_id, record_kind, record_ref, type, reason, matter, placed_by)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (*args, reason, (body.get("matter") or "").strip() or None, by))
    if args[1]:
        core.log(args[1], "HOLD", by, None, None, {"hold": r["id"], "reason": reason})
    approvals.log("dms_hold", r["id"], "HOLD_PLACED", by, {"scope": scope, "reason": reason})
    return db.fetch_one("SELECT * FROM dms_holds WHERE id=%s", (r["id"],))


def lift_hold(hid: int, note: str, by) -> dict:
    by = _user(by)
    h = db.fetch_one("SELECT * FROM dms_holds WHERE id=%s", (hid,))
    if not h:
        raise HTTPException(404, "Hold not found")
    if h["lifted_at"]:
        raise HTTPException(400, "This hold has already been lifted")
    if not (note or "").strip():
        raise HTTPException(400, "Say why the hold is lifted (the matter is closed …)")
    approvals.not_same(h["placed_by"], by, "placed this hold", "dms_hold", hid)
    db.execute("UPDATE dms_holds SET lifted_by=%s, lifted_at=now(), lift_note=%s WHERE id=%s", (by, note.strip(), hid))
    if h["document_id"]:
        core.log(h["document_id"], "LIFT", by, None, None, {"hold": hid, "note": note})
    approvals.log("dms_hold", hid, "HOLD_LIFTED", by, {"note": note})
    return db.fetch_one("SELECT * FROM dms_holds WHERE id=%s", (hid,))


# ------------------------------------------------------------------------------------------------ what may go
_HELD = """EXISTS (SELECT 1 FROM dms_holds h WHERE h.lifted_at IS NULL AND (
               (h.scope='DOCUMENT' AND h.document_id=d.id) OR (h.scope='TYPE' AND h.type=d.type)
            OR (h.scope='RECORD' AND EXISTS (SELECT 1 FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL
                                             AND l.record_kind=h.record_kind AND upper(l.record_ref)=upper(h.record_ref)))))"""
_IN_BATCH = """EXISTS (SELECT 1 FROM dms_disposal_items i JOIN dms_disposals b ON b.id=i.disposal_id
                       WHERE i.document_id=d.id AND NOT i.excluded AND b.status IN ('PROPOSED','APPROVED'))"""


def due(limit: int = 1000, type_code: str = "") -> dict:
    """Documents past their retention date, not held and not already on a list."""
    w, a = [f"d.status='ACTIVE' AND d.retention_until < %(t)s AND NOT {_HELD} AND NOT {_IN_BATCH}"], {"t": core._today(), "lim": limit}
    if type_code:
        w.append("d.type=%(ty)s")
        a["ty"] = type_code.upper()
    where = " AND ".join(w)
    rows = db.fetch_all(f"""SELECT d.id, d.doc_no, d.type, t.label type_label, d.title, d.retention_until, d.created_at,
                                   (SELECT coalesce(sum(size),0) FROM dms_versions v WHERE v.document_id=d.id AND v.path IS NOT NULL) bytes,
                                   (SELECT string_agg(l.record_kind || ' ' || l.record_ref, ', ') FROM dms_links l WHERE l.document_id=d.id AND l.removed_at IS NULL) records
                            FROM dms_documents d JOIN dms_types t ON t.code=d.type WHERE {where} ORDER BY d.retention_until LIMIT %(lim)s""", a)
    tot = db.fetch_one(f"""SELECT count(*) n, coalesce(sum((SELECT coalesce(sum(size),0) FROM dms_versions v WHERE v.document_id=d.id AND v.path IS NOT NULL)),0) bytes
                           FROM dms_documents d WHERE {where}""", a)
    held = db.fetch_one(f"SELECT count(*) n FROM dms_documents d WHERE d.status='ACTIVE' AND d.retention_until < %(t)s AND {_HELD}", a)["n"]
    return {"rows": rows, "total": tot["n"], "bytes": tot["bytes"], "held": held}


def propose(body: dict, by) -> dict:
    by = _user(by)
    ids = [int(x) for x in (body.get("documents") or [])]
    pool = {r["id"]: r for r in due(limit=20000, type_code=body.get("type") or "")["rows"]}
    pick = [pool[i] for i in ids if i in pool] if ids else list(pool.values())
    if ids and len(pick) < len(ids):
        raise HTTPException(400, f"{len(ids) - len(pick)} of the documents chosen are not due, are held, or are already on a list")
    if not pick:
        raise HTTPException(400, "Nothing is due for disposal")
    with db.connect() as c:
        n = c.execute("SELECT count(*) + 1 FROM dms_disposals").fetchone()[0]
        no = f"DSP-{core._today().year}-{n:04d}"
        bid = c.execute("""INSERT INTO dms_disposals (batch_no, note, documents, bytes, proposed_by) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                        (no, (body.get("note") or "").strip() or None, len(pick), sum(int(r["bytes"]) for r in pick), by)).fetchone()[0]
        for r in pick:
            c.execute("INSERT INTO dms_disposal_items (disposal_id, document_id, retention_until) VALUES (%s,%s,%s)", (bid, r["id"], r["retention_until"]))
    approvals.log(APPROVAL, bid, "PROPOSED", by, {"documents": len(pick)})
    return batch(bid)


def batch(bid: int) -> dict:
    b = db.fetch_one("SELECT * FROM dms_disposals WHERE id=%s", (bid,))
    if not b:
        raise HTTPException(404, "Disposal list not found")
    items = db.fetch_all("""SELECT i.*, d.doc_no, d.type, t.label type_label, d.title, d.status, d.created_at,
                                   (SELECT string_agg(l.record_kind || ' ' || l.record_ref, ', ') FROM dms_links l WHERE l.document_id=d.id) records
                            FROM dms_disposal_items i JOIN dms_documents d ON d.id=i.document_id JOIN dms_types t ON t.code=d.type
                            WHERE i.disposal_id=%s ORDER BY d.retention_until, d.id""", (bid,))
    return {**b, "items": items, "approvals": approvals.pending(APPROVAL, bid), "levels": approvals.levels(APPROVAL)}


def batches(status: str = "") -> list[dict]:
    return db.fetch_all(f"""SELECT * FROM dms_disposals {"WHERE status=%s" if status else ""} ORDER BY id DESC LIMIT 200""",
                        (status.upper(),) if status else ())


def reject(bid: int, reason: str, by) -> dict:
    by = _user(by)
    b = batch(bid)
    if b["status"] != "PROPOSED":
        raise HTTPException(400, "This list has been decided")
    if not (reason or "").strip():
        raise HTTPException(400, "Say why the list is rejected")
    approvals.not_same(b["proposed_by"], by, "proposed this disposal list", APPROVAL, bid)
    approvals.reset(APPROVAL, bid, by, "rejected")
    db.execute("UPDATE dms_disposals SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, reason, bid))
    return batch(bid)


def cancel(bid: int, by) -> dict:
    by = _user(by)
    b = batch(bid)
    if b["status"] != "PROPOSED":
        raise HTTPException(400, "This list has been decided")
    if b["proposed_by"].lower() != by.lower():
        raise HTTPException(403, "Only the person who proposed the list can withdraw it")
    approvals.reset(APPROVAL, bid, by, "withdrawn")
    db.execute("UPDATE dms_disposals SET status='CANCELLED', decided_by=%s, decided_at=now() WHERE id=%s", (by, bid))
    return batch(bid)


def approve(bid: int, note: str | None, by) -> dict:
    by = _user(by)
    b = batch(bid)
    if b["status"] != "PROPOSED":
        raise HTTPException(400, "This list has been decided")
    out = approvals.gated(APPROVAL, bid, by, lambda: _destroy(bid, by, note), note=note, maker=b["proposed_by"],
                          what="proposed this disposal list")
    if isinstance(out, dict) and out.get("status") == "AWAITING_APPROVAL":
        return {**batch(bid), "message": out["message"], "approval": {"level": out["level"], "needed": out["needed"]}}
    return out


def _destroy(bid: int, by: str, note: str | None) -> dict:
    """The last approval: re-check every document (a hold placed meanwhile wins), then destroy the files."""
    b = batch(bid)
    today = core._today()
    gone, freed = 0, 0
    for it in b["items"]:
        d = db.fetch_one(f"SELECT d.* FROM dms_documents d WHERE d.id=%s", (it["document_id"],))
        why = None
        if d["status"] != "ACTIVE":
            why = f"no longer active ({d['status'].lower()})"
        elif core.on_hold(d["id"]):
            why = "placed under a legal hold after the list was proposed"
        elif not d["retention_until"] or d["retention_until"] >= today:
            why = "its retention date changed"
        if why:
            db.execute("UPDATE dms_disposal_items SET excluded=TRUE, excluded_why=%s WHERE disposal_id=%s AND document_id=%s", (why, bid, d["id"]))
            continue
        for v in db.fetch_all("SELECT * FROM dms_versions WHERE document_id=%s AND path IS NOT NULL", (d["id"],)):
            shared = db.fetch_one("SELECT 1 FROM dms_versions WHERE sha256=%s AND path IS NOT NULL AND id<>%s AND document_id<>%s LIMIT 1",
                                  (v["sha256"], v["id"], d["id"]))
            if not shared:          # the same file kept for another document stays
                store.remove(v["path"])
                store.remove(v["thumb"])
                freed += int(v["size"])
            db.execute("UPDATE dms_versions SET path=NULL, thumb=NULL, text=NULL, destroyed_at=now() WHERE id=%s", (v["id"],))
        db.execute("""UPDATE dms_documents SET status='DISPOSED', disposed_at=now(), disposal_id=%s, search=NULL, updated_by=%s, updated_at=now()
                      WHERE id=%s""", (bid, by, d["id"]))
        core.log(d["id"], "DISPOSE", by, None, None, {"batch": b["batch_no"]})
        gone += 1
    db.execute("UPDATE dms_disposals SET status='DONE', decided_by=%s, decided_at=now(), decision_note=%s, documents=%s, bytes=%s WHERE id=%s",
               (by, note, gone, freed, bid))
    rel = _certificate(bid)
    db.execute("UPDATE dms_disposals SET certificate=%s WHERE id=%s", (rel, bid))
    return {**batch(bid), "destroyed": gone, "freed_bytes": freed}


def _certificate(bid: int) -> str:
    """A destruction certificate (PDF): what was destroyed, under which rules, who proposed and approved it."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    b = batch(bid)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=16 * mm,
                            title=f"Destruction certificate {b['batch_no']}")
    st = getSampleStyleSheet()
    small = st["BodyText"].clone("small", fontSize=8, leading=10)
    story = [Paragraph(f"Certificate of destruction of records — {b['batch_no']}", st["Title"]),
             Paragraph(f"Proposed by <b>{b['proposed_by']}</b> on {b['proposed_at']:%d %B %Y}. Approved and carried out by <b>{b['decided_by']}</b> "
                       f"on {b['decided_at']:%d %B %Y at %H:%M}. Documents destroyed: <b>{b['documents']}</b>; storage freed: {int(b['bytes']) / 1048576:,.1f} MB.",
                       st["BodyText"]),
             Paragraph("Each document below had passed the retention period of its document type, was under no legal hold when the list "
                       "was approved, and was destroyed by deleting every stored version. The register keeps its number, type, title, dates "
                       "and fingerprint (SHA-256), so the destruction itself can be proved.", st["BodyText"])]
    if b.get("decision_note") or b.get("note"):
        story.append(Paragraph(f"Notes: {b.get('note') or ''} {b.get('decision_note') or ''}", st["BodyText"]))
    story.append(Spacer(1, 6))
    fps = {r["document_id"]: r for r in db.fetch_all("""SELECT document_id, string_agg(left(sha256, 16), ' ') fp FROM dms_versions
                                                         WHERE document_id = ANY(%s) GROUP BY 1""", ([i["document_id"] for i in b["items"]],))}
    data = [["Document", "Type", "Title", "Kept until", "Fingerprint", ""]]
    for i in b["items"]:
        data.append([i["doc_no"], Paragraph(i["type_label"], small), Paragraph((i["title"] or "")[:90], small),
                     f"{i['retention_until']:%d %b %Y}" if i["retention_until"] else "", Paragraph(fps.get(i["document_id"], {}).get("fp", ""), small),
                     "excluded: " + (i["excluded_why"] or "") if i["excluded"] else "destroyed"])
    t = Table(data, colWidths=[28 * mm, 30 * mm, 50 * mm, 20 * mm, 28 * mm, 18 * mm], repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7.5), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef3")),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#b8c4cc")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [t, Spacer(1, 18), Paragraph("Records manager: ____________________________ &nbsp;&nbsp; Date: ______________", st["BodyText"]),
              Spacer(1, 10), Paragraph("Approved by: ________________________________ &nbsp;&nbsp; Date: ______________", st["BodyText"])]
    doc.build(story)
    raw = buf.getvalue()
    sha, rel = store.put(raw, "pdf")
    return rel


def certificate(bid: int) -> bytes:
    b = batch(bid)
    if not b.get("certificate"):
        raise HTTPException(404, "No certificate: the list has not been carried out")
    return store.read(b["certificate"], None)


# ------------------------------------------------------------------------------------------------ integrity and the overview
def verify(limit: int = 2000) -> dict:
    """Read every kept file back and compare it with its fingerprint (the oldest checks first)."""
    bad, missing, ok = [], [], 0
    for v in db.fetch_all("""SELECT v.id, v.document_id, d.doc_no, v.version, v.path, v.sha256 FROM dms_versions v JOIN dms_documents d ON d.id=v.document_id
                             WHERE v.path IS NOT NULL ORDER BY v.id LIMIT %s""", (limit,)):
        p = store.path_of(v["path"])
        if not p.exists():
            missing.append(v)
        elif store.sha256(p.read_bytes()) != v["sha256"]:
            bad.append(v)
        else:
            ok += 1
    approvals.log("dms_integrity", None, "INTEGRITY_CHECK", "system", {"ok": ok, "altered": len(bad), "missing": len(missing)})
    return {"checked": ok + len(bad) + len(missing), "ok": ok, "altered": bad, "missing": missing}


def overview() -> dict:
    t = core._today()
    by_cat = db.fetch_all("""SELECT t.category, count(*) n, count(*) FILTER (WHERE d.status='ACTIVE') active,
                                    coalesce(sum((SELECT sum(size) FROM dms_versions v WHERE v.document_id=d.id AND v.path IS NOT NULL)),0) bytes
                             FROM dms_documents d JOIN dms_types t ON t.code=d.type GROUP BY 1 ORDER BY 2 DESC""")
    counts = db.fetch_one("""SELECT count(*) FILTER (WHERE status='ACTIVE') active, count(*) FILTER (WHERE status='UNFILED') unfiled,
                                    count(*) FILTER (WHERE status='DISPOSED') disposed, count(*) FILTER (WHERE locked) locked,
                                    count(*) FILTER (WHERE status='ACTIVE' AND retention_until IS NULL) permanent_or_open,
                                    count(*) FILTER (WHERE created_at > now() - interval '30 days') new_30d
                             FROM dms_documents""")
    text = {r["text_status"]: r["n"] for r in db.fetch_all("SELECT text_status, count(*) n FROM dms_versions WHERE path IS NOT NULL GROUP BY 1")}
    soon = db.fetch_one("SELECT count(*) n FROM dms_documents WHERE status='ACTIVE' AND retention_until BETWEEN %s AND %s + 365", (t, t))["n"]
    refused = db.fetch_one("SELECT count(*) n FROM dms_access_log WHERE action='REFUSED' AND at > now() - interval '30 days'")["n"]
    opened = db.fetch_one("SELECT count(*) n FROM dms_access_log WHERE action IN ('VIEW','DOWNLOAD','PREVIEW') AND at > now() - interval '30 days'")["n"]
    d = due(limit=1)
    return {"counts": counts, "by_category": by_cat, "text": text, "storage": store.storage(), "ocr_available": bool(store.tesseract()),
            "due": {"n": d["total"], "bytes": d["bytes"], "held": d["held"]}, "due_within_year": soon, "holds": len(holds()),
            "refused_30d": refused, "opened_30d": opened, "virus_scanner": bool(__import__("os").getenv("DMS_CLAMD")),
            "pending_lists": db.fetch_one("SELECT count(*) n FROM dms_disposals WHERE status='PROPOSED'")["n"]}


# ------------------------------------------------------------------------------------------------ the approvals inbox
from ..approvals.inbox import provider as _inbox  # noqa: E402


@_inbox("doc_disposal")
def _waiting(ctx):
    return [{"ref": b["id"], "title": f"Disposal list {b['batch_no']}: {b['documents']:,} document(s) past their retention",
             "maker": b["proposed_by"], "since": b["proposed_at"], "path": f"/documents?tab=disposal&b={b['id']}",
             "detail": f"{int(b['bytes']) / 1048576:,.1f} MB" + (f" · {b['note']}" if b["note"] else "")}
            for b in db.fetch_all("SELECT * FROM dms_disposals WHERE status='PROPOSED' ORDER BY proposed_at")]
