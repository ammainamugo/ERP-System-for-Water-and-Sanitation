"""v4.20: documents and records management — one store, versions, search with OCR, access that follows the record, retention
by document type, legal holds, approved disposal with a certificate, scanning with cover sheets, and the earlier customer and
ledger attachments on top of it.

Roadmap acceptance tests: a user without access to a record cannot open its attachment by URL; OCR text is searchable;
retention dates follow the document type. Demo: one search finds an LPO, its GRN and the supplier's invoice."""
import base64
import io
import json
import secrets
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import db
from app.approvals import service as AS
from app.auth import core as auth
from app.dms import core as dms, retention as R, scan, store
from app.main import app

# record kinds for these tests (procurement records arrive with modules 7 and 11; registered here as they will be)
dms.record("LPO", "Local purchase order", ("gl", "view"), path=lambda r: f"/procurement/lpo/{r}")
dms.record("GRN", "Goods received note", ("gl", "view"))
dms.record("SUPPLIER_INVOICE", "Supplier invoice", ("gl", "view"))


# ------------------------------------------------------------------------------------------------ helpers
def _pdf(text: str, pages: int = 1) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)          # the same text gives the same bytes
    for i in range(pages):
        c.setFont("Helvetica", 14)
        c.drawString(72, 760, f"{text} page {i + 1}")
        c.drawString(72, 740, "Naivasha Water and Sewerage Company")
        c.showPage()
    c.save()
    return buf.getvalue()


def _png(text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1400, 260), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("DejaVuSans.ttf", 64)
    except OSError:
        f = ImageFont.load_default(size=64)
    d.text((40, 80), text, fill="black", font=f)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def _profile(name: str, rights: dict) -> str:
    r = db.fetch_one("SELECT id FROM sys_profiles WHERE name=%s", (name,))
    if r:
        db.execute("UPDATE sys_profiles SET rights=%s WHERE id=%s", (json.dumps(rights), r["id"]))
    else:
        db.execute("INSERT INTO sys_profiles (name, description, rights, updated_by) VALUES (%s,'pytest',%s,'pytest')", (name, json.dumps(rights)))
    return name


def _user(profile: str, prefix: str) -> tuple[str, str]:
    name, pw = f"pd{prefix}{secrets.token_hex(3)}", "T" + secrets.token_hex(8) + "9"
    auth.create_user({"username": name, "full_name": name, "profile": profile, "password": pw, "must_change": False}, "pytest")
    return name, pw


def _client(name, pw) -> TestClient:
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
    return c


def U(name: str, rights: dict) -> dict:
    return {"username": name, "rights": rights, "profile": "x"}


@pytest.fixture(scope="module")
def people():
    tag = secrets.token_hex(2)
    gl_viewer = _profile(f"pd gl view {tag}", {"gl": ["view"], "dashboard": ["view"]})
    gl_clerk = _profile(f"pd gl clerk {tag}", {"gl": ["view", "add", "edit"], "dashboard": ["view"]})
    nobody = _profile(f"pd nobody {tag}", {"dashboard": ["view"]})
    records = _profile(f"pd records {tag}", {"documents": ["view", "add", "edit", "delete", "approve"], "dashboard": ["view"]})
    out = {}
    for k, p in (("viewer", gl_viewer), ("clerk", gl_clerk), ("nobody", nobody), ("rec1", records), ("rec2", records), ("rec3", records)):
        out[k], out[k + "_pw"] = _user(p, k)
    return out


def _ref():
    return secrets.token_hex(4).upper()


# ------------------------------------------------------------------------------------------------ store and types
def test_the_type_is_read_from_the_bytes():
    assert store.sniff(b"%PDF-1.7 x") == "pdf" and store.sniff(_png("x")) == "png"
    for bad in (b"MZ\x90\x00 program", b"<html><script>alert(1)</script>", b"<svg onload=alert(1)>", b"\x00\x01\x02\xff\xfe binary"):
        with pytest.raises(HTTPException):
            store.sniff(bad)
    zipped = io.BytesIO()
    import zipfile
    with zipfile.ZipFile(zipped, "w") as z:
        z.writestr("evil.exe", "x")
    with pytest.raises(HTTPException):
        store.sniff(zipped.getvalue())


def test_retention_follows_the_document_type():
    ref = _ref()
    inv = dms.add(_pdf("invoice"), "inv.pdf", "SUPPLIER_INVOICE", "pytest", links=[("GL_JOURNAL", ref)], doc_date="2026-08-15")
    d = dms.get(inv["id"])
    assert d["retention_until"] == date(2034, 6, 30)                 # 7 years from the end of FY 2026/27 (30 June 2027)
    photo = dms.add(_png(f"photo {ref}"), "p.png", "PHOTO", "pytest", links=[("GL_JOURNAL", ref)])
    assert dms.get(photo["id"])["retention_until"] == dms._add_years(dms._today(), 3)
    board = dms.add(_pdf("minutes"), "m.pdf", "BOARD_PAPER", "pytest", links=[("GL_JOURNAL", ref)])
    assert dms.get(board["id"])["retention_until"] is None          # permanent
    idd = dms.add(_png(f"id {ref}"), "id.png", "ID", "pytest", links=[("ACCOUNT", f"ACC{ref}")])
    assert dms.get(idd["id"])["retention_until"] is None             # runs from the account's closure
    assert dms.close_record("ACCOUNT", f"ACC{ref}", date(2027, 1, 10)) == 1
    assert dms.get(idd["id"])["retention_until"] == date(2029, 1, 10)
    # changing the type's rule moves the dates of its documents
    admin, pw = _user("Administrator", "ty")
    c = _client(admin, pw)
    old = db.fetch_one("SELECT retention_years FROM dms_types WHERE code='PHOTO'")["retention_years"]
    try:
        assert c.put("/api/dms/types/PHOTO", json={"retention_years": 5}).status_code == 200
        assert dms.get(photo["id"])["retention_until"] == dms._add_years(dms._today(), 5)
    finally:
        c.put("/api/dms/types/PHOTO", json={"retention_years": old})


def test_formats_size_and_the_same_file_twice():
    ref = _ref()
    a = dms.add(_pdf("same"), "a.pdf", "JOURNAL_SUPPORT", "pytest", links=[("GL_JOURNAL", ref)])
    b = dms.add(_pdf("same"), "again.pdf", "JOURNAL_SUPPORT", "pytest", links=[("GL_JOURNAL", ref)])
    assert a["id"] == b["id"]                                          # re-uploading the same file for the same record
    assert dms.add(_pdf("same"), "a.pdf", "JOURNAL_SUPPORT", "pytest", links=[("GL_JOURNAL", _ref())])["id"] != a["id"]
    with pytest.raises(HTTPException):                                 # an ID must be a PDF or an image, not a spreadsheet
        dms.add(b"a,b\n1,2\n", "x.csv", "ID", "pytest", links=[("ACCOUNT", ref)])


def test_versions_and_integrity(tmp_path):
    ref = _ref()
    d = dms.add(_pdf("v1"), "contract.pdf", "CONTRACT", "pytest", links=[("GL_JOURNAL", ref)])
    with pytest.raises(HTTPException):
        dms.new_version(d["id"], _pdf("v1"), "same.pdf", "pytest")      # identical file
    dms.new_version(d["id"], _pdf("v2 signed"), "contract-signed.pdf", "pytest", "signed copy")
    g = dms.get(d["id"])
    assert g["version"] == 2 and [v["version"] for v in g["versions"]] == [2, 1]
    admin = U("pytest", {"documents": ["approve"]})
    raw, _, name = dms.open_file(d["id"], admin, version=1)
    assert b"v1" in raw or raw.startswith(b"%PDF") and name == "contract.pdf"
    # someone edits the file on disk: it is refused, never served
    v = db.fetch_one("SELECT path FROM dms_versions WHERE document_id=%s AND version=2", (d["id"],))
    p = store.path_of(v["path"])
    keep = p.read_bytes()
    try:
        p.write_bytes(keep + b"%tampered")
        with pytest.raises(HTTPException) as e:
            dms.open_file(d["id"], admin)
        assert e.value.status_code == 409
        assert any(x["document_id"] == d["id"] for x in R.verify(100000)["altered"])
    finally:
        p.write_bytes(keep)
    dms.lock("GL_JOURNAL", ref)
    with pytest.raises(HTTPException):
        dms.new_version(d["id"], _pdf("v3"), "v3.pdf", "pytest")        # the record is final


# ------------------------------------------------------------------------------------------------ access follows the record
def test_no_access_to_the_record_no_file_even_by_url(people):
    ref = _ref()
    d = dms.add(_pdf("support"), "support.pdf", "JOURNAL_SUPPORT", "pytest", links=[("GL_JOURNAL", ref)])
    nobody = _client(people["nobody"], people["nobody_pw"])
    r = nobody.get(f"/api/dms/documents/{d['id']}/file")
    assert r.status_code == 403
    assert nobody.get(f"/api/dms/documents/{d['id']}").status_code == 403
    assert nobody.get(f"/api/dms/documents/{d['id']}/thumb").status_code == 403
    assert db.fetch_one("SELECT 1 FROM dms_access_log WHERE document_id=%s AND action='REFUSED' AND by_user=%s", (d["id"], people["nobody"]))
    viewer = _client(people["viewer"], people["viewer_pw"])
    r = viewer.get(f"/api/dms/documents/{d['id']}/file")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert db.fetch_one("SELECT via FROM dms_access_log WHERE document_id=%s AND action='DOWNLOAD' AND by_user=%s", (d["id"], people["viewer"]))["via"] == f"GL_JOURNAL:{ref}"
    # and the search shows nobody what they may not see
    assert not any(x["id"] == d["id"] for x in nobody.get("/api/dms/search", params={"q": ref}).json()["rows"])
    assert any(x["id"] == d["id"] for x in viewer.get("/api/dms/search", params={"q": ref}).json()["rows"])


def test_confidential_documents_need_more_than_view_and_are_watermarked(people):
    ref = _ref()
    d = dms.add(_pdf("bank statement"), "stmt.pdf", "BANK_STATEMENT", "pytest", links=[("GL_JOURNAL", ref)])
    assert _client(people["viewer"], people["viewer_pw"]).get(f"/api/dms/documents/{d['id']}/file").status_code == 403
    r = _client(people["clerk"], people["clerk_pw"]).get(f"/api/dms/documents/{d['id']}/file")
    assert r.status_code == 200
    import pymupdf
    with pymupdf.open(stream=r.content, filetype="pdf") as pdf:
        assert f"downloaded by {people['clerk']}" in pdf[0].get_text()


def test_record_listing_and_upload_through_the_api(people):
    ref = _ref()
    clerk = _client(people["clerk"], people["clerk_pw"])
    r = clerk.post(f"/api/dms/records/GL_JOURNAL/{ref}", files={"file": ("x.pdf", _pdf("api upload"), "application/pdf")},
                   data={"type": "JOURNAL_SUPPORT", "title": "API upload"})
    assert r.status_code == 200, r.text
    lst = clerk.get(f"/api/dms/records/GL_JOURNAL/{ref}").json()
    assert lst["may_add"] and lst["documents"][0]["may_open"]
    viewer = _client(people["viewer"], people["viewer_pw"])
    assert viewer.post(f"/api/dms/records/GL_JOURNAL/{ref}", files={"file": ("y.pdf", _pdf("y"), "application/pdf")},
                       data={"type": "JOURNAL_SUPPORT"}).status_code == 403
    assert _client(people["nobody"], people["nobody_pw"]).get(f"/api/dms/records/GL_JOURNAL/{ref}").status_code == 403


# ------------------------------------------------------------------------------------------------ search
def test_one_search_finds_the_lpo_its_grn_and_the_invoice():
    n = 10000 + secrets.randbelow(80000)
    lpo, grn, inv = f"LPO-{n}", f"GRN-{n}", f"INV-{n}"
    a = dms.add(_pdf(f"Local purchase order {lpo}"), "lpo.pdf", "LPO", "pytest", links=[("LPO", lpo)])
    b = dms.add(_pdf("Goods received"), "grn.pdf", "GRN", "pytest", links=[("GRN", grn), ("LPO", lpo, "RELATED")])
    c = dms.add(_pdf("Tax invoice"), "inv.pdf", "SUPPLIER_INVOICE", "pytest", links=[("SUPPLIER_INVOICE", inv), ("LPO", lpo, "RELATED")])
    auditor = U("auditor", {"documents": ["view"]})
    for q in (f"LPO {n}", lpo, f"lpo{n}"):
        found = {x["id"] for x in dms.search(auditor, q)["rows"]}
        assert {a["id"], b["id"], c["id"]} <= found, q


def test_text_and_ocr_are_searchable():
    word = f"zebra{secrets.token_hex(3)}"
    t = dms.add(_pdf(f"meter calibration certificate {word}"), "cert.pdf", "SUPPORT", "pytest", links=[("GL_JOURNAL", _ref())])
    assert db.fetch_one("SELECT text_status, text_source FROM dms_versions WHERE document_id=%s", (t["id"],)) == {"text_status": "DONE", "text_source": "TEXT_LAYER"}
    rec = U("r", {"documents": ["view"]})
    assert any(x["id"] == t["id"] for x in dms.search(rec, word)["rows"])
    if not store.tesseract():
        pytest.skip("Tesseract is not installed here")
    code = f"QX{secrets.randbelow(900000) + 100000}"
    s = dms.add(_png(f"RECEIPT {code}"), "scan.png", "RECEIPT", "pytest", links=[("GL_JOURNAL", _ref())])
    assert db.fetch_one("SELECT text_status FROM dms_versions WHERE document_id=%s", (s["id"],))["text_status"] == "OCR"
    while store.process_pending(50):
        pass
    assert db.fetch_one("SELECT text_source FROM dms_versions WHERE document_id=%s", (s["id"],))["text_source"] == "OCR"
    hit = [x for x in dms.search(rec, code)["rows"] if x["id"] == s["id"]]
    assert hit and "<<" in (hit[0]["snippet"] or "")


# ------------------------------------------------------------------------------------------------ holds and disposal
def _old(type_code: str, years_ago: int, ref: str, raw: bytes | None = None) -> int:
    d = dms.add(raw or _pdf(f"old {secrets.token_hex(3)}"), "old.pdf", type_code, "pytest", links=[("GL_JOURNAL", ref)])
    db.execute("UPDATE dms_documents SET created_at=now() - make_interval(years => %s) WHERE id=%s", (years_ago, d["id"]))
    dms.recompute(d["id"])
    return d["id"]


def test_holds(people):
    ref = _ref()
    d = dms.add(_pdf("held"), "h.pdf", "JOURNAL_SUPPORT", "pytest", links=[("GL_JOURNAL", ref)])
    h = R.place_hold({"scope": "RECORD", "record_kind": "GL_JOURNAL", "record_ref": ref, "reason": "KRA audit 2026", "matter": "KRA/AUD/77"}, people["rec1"])
    assert dms.on_hold(d["id"])
    with pytest.raises(HTTPException):
        dms.unlink(d["id"], "GL_JOURNAL", ref, "pytest", "mistake")
    with pytest.raises(HTTPException) as e:
        R.lift_hold(h["id"], "done", people["rec1"])                    # not the person who placed it
    assert e.value.status_code == 403
    R.lift_hold(h["id"], "audit closed", people["rec2"])
    assert not dms.on_hold(d["id"])
    dms.unlink(d["id"], "GL_JOURNAL", ref, "pytest", "attached to the wrong journal")
    assert dms.get(d["id"])["status"] == "ACTIVE"                      # unlinked, still in the library


def test_disposal_needs_two_other_people_and_leaves_a_certificate(people):
    ref = _ref()
    shared = _pdf(f"shared {secrets.token_hex(3)}")
    gone = _old("PHOTO", 10, ref, raw=shared)
    held = _old("PHOTO", 10, ref)
    late = _old("PHOTO", 10, ref)
    keeper = dms.add(shared, "keep.pdf", "BOARD_PAPER", "pytest", links=[("GL_JOURNAL", _ref())])   # same bytes, kept for ever
    young = dms.add(_pdf("new"), "n.pdf", "PHOTO", "pytest", links=[("GL_JOURNAL", ref)])["id"]
    R.place_hold({"scope": "DOCUMENT", "document_id": held, "reason": "court case"}, people["rec1"])
    due = {r["id"] for r in R.due(limit=100000)["rows"]}
    assert gone in due and late in due and held not in due and young not in due
    b = R.propose({"documents": [gone, late], "note": "photos older than three years"}, people["rec1"])
    assert b["status"] == "PROPOSED" and b["documents"] == 2
    with pytest.raises(HTTPException):
        R.propose({"documents": [gone]}, people["rec1"])                # already on a list
    with pytest.raises(HTTPException) as e:
        R.approve(b["id"], None, people["rec1"])                        # the proposer
    assert e.value.status_code == 403
    R.place_hold({"scope": "DOCUMENT", "document_id": late, "reason": "found to be evidence"}, people["rec2"])
    r = R.approve(b["id"], "checked", people["rec2"])
    assert r["approval"] == {"level": 1, "needed": 2}                   # two approvers by default
    path = db.fetch_one("SELECT path FROM dms_versions WHERE document_id=%s", (gone,))["path"]
    done = R.approve(b["id"], "agreed", people["rec3"])
    assert done["status"] == "DONE" and done["destroyed"] == 1
    items = {i["document_id"]: i for i in done["items"]}
    assert items[late]["excluded"] and "hold" in items[late]["excluded_why"]
    g = dms.get(gone)
    assert g["status"] == "DISPOSED" and all(v["destroyed_at"] and not v["kept"] for v in g["versions"])
    assert store.path_of(path).exists()                                 # the same bytes are still kept for the board paper
    with pytest.raises(HTTPException) as e:
        dms.open_file(gone, U("a", {"documents": ["approve"]}))
    assert e.value.status_code == 410
    assert dms.open_file(keeper["id"], U("a", {"documents": ["approve"]}), action="VIEW")[0] == shared
    cert = R.certificate(b["id"])
    import pymupdf
    with pymupdf.open(stream=cert, filetype="pdf") as pdf:
        text = "".join(p.get_text() for p in pdf)
    assert b["batch_no"] in text and g["doc_no"] in text


def test_disposal_in_the_inbox(people):
    ref = _ref()
    did = _old("PHOTO", 10, ref)
    b = R.propose({"documents": [did]}, people["rec1"])
    from app.approvals import inbox
    mine = inbox.collect(people["rec2"])
    assert any(x["key"] == "doc_disposal" and x["ref"] == str(b["id"]) for x in mine["items"])
    assert not any(x["key"] == "doc_disposal" and x["ref"] == str(b["id"]) for x in inbox.collect(people["rec1"])["items"])
    R.cancel(b["id"], people["rec1"])


# ------------------------------------------------------------------------------------------------ scanning
def test_cover_sheets_split_and_file_a_scanned_pile(people):
    import pymupdf
    j1, j2 = _ref(), _ref()
    sheets, codes = scan.cover_sheets([{"record_kind": "GL_JOURNAL", "record_ref": j1, "type": "JOURNAL_SUPPORT", "title": "Petty cash"},
                                       {"record_kind": "GL_JOURNAL", "record_ref": j2, "type": "SUPPLIER_INVOICE"}], people["rec1"])
    assert len(codes) == 2
    cov = pymupdf.open(stream=sheets, filetype="pdf")
    pile = pymupdf.open()
    stray = pymupdf.open(stream=_pdf("stray page before any sheet"), filetype="pdf")
    pile.insert_pdf(stray)
    # the sheets go through a "scanner": rendered to images, so only the QR code can be read (no text layer)
    for i, (content, pages) in enumerate(((f"petty cash slips {j1}", 2), (f"invoice {j2}", 1))):
        pix = cov[i].get_pixmap(dpi=120)
        img_page = pile.new_page(width=cov[i].rect.width, height=cov[i].rect.height)
        img_page.insert_image(img_page.rect, stream=pix.tobytes("png"))
        pile.insert_pdf(pymupdf.open(stream=_pdf(content, pages), filetype="pdf"))
    out = scan.process(pile.tobytes(), "pile.pdf", people["rec1"])
    assert out["pages"] == 6 and out["filed"] == 2 and out["unfiled"] == 1
    a = dms.for_record("GL_JOURNAL", j1)
    b = dms.for_record("GL_JOURNAL", j2)
    assert len(a) == 1 and a[0]["pages"] == 2 and a[0]["type"] == "JOURNAL_SUPPORT" and a[0]["title"] == "Petty cash"
    assert len(b) == 1 and b[0]["pages"] == 1 and b[0]["type"] == "SUPPLIER_INVOICE"
    tray = [d for d in scan.unfiled() if out["batch_no"] in d["title"]]
    assert len(tray) == 1
    j3 = _ref()
    scan.file_it(tray[0]["id"], {"record_kind": "GL_JOURNAL", "record_ref": j3, "type": "CORRESPONDENCE"}, people["rec1"])
    assert dms.for_record("GL_JOURNAL", j3)[0]["status"] == "ACTIVE"


# ------------------------------------------------------------------------------------------------ the earlier attachments
def test_customer_documents_and_ledger_support_use_the_store(people):
    from app.cis import docs
    ref = f"REQ-{_ref()}"
    data = "data:image/png;base64," + base64.b64encode(_png("ID 12345678")).decode()
    cid = docs.save("REQUEST", ref, "ID", data, "id.png", "pytest")
    row, path = docs.get(cid, "pytest")
    assert row["dms_id"] and path.exists() and row["mime"] == "image/png"
    assert dms.for_record("REQUEST", ref)[0]["type"] == "ID"
    with pytest.raises(HTTPException):
        docs.save("REQUEST", ref, "ID", "data:text/csv;base64," + base64.b64encode(b"a,b").decode(), "x.csv", "pytest")
    from app.gl import journals as J
    from app.gl import coa
    a, e = f"TA{secrets.token_hex(3)}", f"TE{secrets.token_hex(3)}"
    coa.save_account({"account_no": a, "name": "a", "class": "ASSET"}, "x")
    coa.save_account({"account_no": e, "name": "e", "class": "EXPENSE"}, "x")
    j = J.save({"period": f"{2900 + secrets.randbelow(99)}-08", "description": "v420", "lines": [{"account_no": e, "debit": 5}, {"account_no": a, "credit": 5}]},
               people["clerk"])
    att = J.attach("journal", j["id"], "support.pdf", _pdf("support"), people["clerk"])
    assert att["dms_id"] and dms.for_record("GL_JOURNAL", str(j["id"]))[0]["id"] == att["dms_id"]
    J.submit(j["id"], people["clerk"])
    AS.set_levels({"gl_journal": 1}, "pytest")
    J.approve(j["id"], "pytest-approver")
    assert dms.get(att["dms_id"])["locked"]
