"""Previous owners' personal data (v3.15) — Kenya Data Protection Act, 2019: kept no longer than needed.

When an account changes owner, the previous owner's personal details (name, ID, KRA PIN, phones, email) and documents are
moved here out of the account, kept for the retention period (90 days by default, Settings → New connections) for disputes
and audit, then deleted: the documents' files and rows are removed and the stored details are wiped (the row keeps only
the dates, the account and the reference, as evidence that the deletion happened).
"""
import json
import threading
import time
from datetime import date, timedelta

from .. import db
from .common import audit, next_ref, plain, setting

OWNER_FIELDS = ("name", "mobile", "mobile2", "email", "id_no", "id_type", "kra_pin")


def retention_days() -> int:
    try:
        return max(0, int((setting("connections") or {}).get("archive_days", 90)))
    except (TypeError, ValueError):
        return 90


def archive_owner(c, acc: str, source_ref: str, by: str) -> str:
    """Inside the caller's transaction: copy the owner's details to the archive and move the account's documents there."""
    cur = c.execute(f"SELECT {', '.join(OWNER_FIELDS)} FROM cis_accounts WHERE acc_no=%s", (acc,))
    row = cur.fetchone()
    data = dict(zip(OWNER_FIELDS, row)) if row else {}
    n = next_ref(c, "ARC")
    arc = "ARC" + n[5:7] + n.split("-")[1]
    aid = c.execute("""INSERT INTO cis_data_archive (arc_no, acc_no, reason, source_ref, data, archived_by, purge_after)
                       VALUES (%s,%s,'OWNERSHIP_CHANGE',%s,%s,%s,%s) RETURNING id""",
                    (arc, acc, source_ref, json.dumps(data, default=str), by, date.today() + timedelta(days=retention_days()))).fetchone()[0]
    moved = c.execute("UPDATE cis_documents SET owner_type='ARCHIVE', owner_ref=%s WHERE owner_type='ACCOUNT' AND owner_ref=%s",
                      (arc, acc)).rowcount
    c.execute("UPDATE cis_data_archive SET documents=%s WHERE id=%s", (moved, aid))
    # the previous owner no longer sees the account in the customer portal / app
    c.execute("UPDATE portal_accounts SET status='REJECTED', decided_by=%s, decided_at=now() WHERE acc_no=%s AND status IN ('LINKED','PENDING')",
              (f"ownership change {source_ref}", acc))
    audit("account", acc, "ARCHIVE_OWNER", {"archive": arc, "documents": moved, "purge_after": str(date.today() + timedelta(days=retention_days()))}, by, c)
    return arc


def listing(acc: str | None = None):
    w, a = ["TRUE"], []
    if acc:
        w.append("acc_no=%s"); a.append(acc)
    return plain(db.fetch_all(f"""SELECT id, arc_no, acc_no, reason, source_ref, documents, archived_by, archived_at, purge_after, purged_at,
                                         CASE WHEN purged_at IS NULL THEN data->>'name' END name
                                  FROM cis_data_archive WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT 500""", a))


def purge(by: str = "system") -> dict:
    """Delete what has passed its retention date: documents (files and rows) and the stored personal details."""
    from .docs import DOC_DIR
    due = db.fetch_all("SELECT id, arc_no, acc_no, data FROM cis_data_archive WHERE purged_at IS NULL AND purge_after <= current_date")
    files = 0
    for r in due:
        old = r["data"] or {}
        # the previous owner's own applications for this account carry the same personal data and document copies
        apps = [x["app_no"] for x in db.fetch_all("""SELECT app_no FROM cis_applications WHERE acc_no=%s AND status IN ('ACTIVE','CANCELLED','REJECTED')
                                                     AND ((%s::text IS NOT NULL AND id_no=%s) OR (%s::text IS NOT NULL AND name=%s))""",
                                                  (r["acc_no"], old.get("id_no"), old.get("id_no"), old.get("name"), old.get("name")))]
        docs = db.fetch_all("""SELECT id, stored, dms_id FROM cis_documents WHERE (owner_type='ARCHIVE' AND owner_ref=%s)
                               OR (owner_type='APPLICATION' AND owner_ref = ANY(%s))""", (r["arc_no"], apps))
        from ..dms import core as dms
        for d in docs:
            if d.get("dms_id"):         # v4.20: kept by the documents service, which destroys it and records why
                dms.destroy_now(d["dms_id"], by, f"data-protection purge of the previous owner's details ({r['arc_no']})")
                files += 1
                continue
            # a file can be shared with an application's copy of the document; delete it only when nothing else uses it
            if not db.fetch_one("SELECT 1 FROM cis_documents WHERE stored=%s AND NOT (id = ANY(%s))", (d["stored"], [x["id"] for x in docs])):
                try:
                    (DOC_DIR / d["stored"]).unlink(missing_ok=True)
                    files += 1
                except OSError:
                    pass
        with db.connect() as c:
            c.execute("DELETE FROM cis_documents WHERE id = ANY(%s)", ([x["id"] for x in docs],))
            if apps:
                c.execute("""UPDATE cis_applications SET name=%s, phone=NULL, email=NULL, id_no=NULL, kra_pin=NULL, tenant_kra_pin=NULL,
                             postal_address=NULL, landlord_name=NULL, landlord_phone=NULL, landlord_id_no=NULL, landlord_kra_pin=NULL, landlord_email=NULL
                             WHERE app_no = ANY(%s)""", (f"(previous owner — data deleted {r['arc_no']})", apps))
            c.execute("UPDATE cis_data_archive SET data=NULL, purged_at=now(), purged_by=%s WHERE id=%s", (by, r["id"]))
            audit("account", r["acc_no"], "PURGE_ARCHIVE", {"archive": r["arc_no"], "documents": len(docs), "applications": apps}, by, c)
    return {"purged": len(due), "files": files}


def start_purge_thread(every_hours: float = 6):
    def loop():
        while True:
            try:
                purge()
            except Exception:       # noqa: BLE001 - try again next time
                pass
            time.sleep(every_hours * 3600)
    threading.Thread(target=loop, daemon=True, name="archive-purge").start()
