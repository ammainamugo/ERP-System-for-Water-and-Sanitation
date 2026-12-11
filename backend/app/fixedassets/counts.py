"""Tags and verification. Every asset carries a QR label holding a link to the staff app (…/?asset=FA-000123): scanned with the
app it opens the asset's card — cost, age, book value, where it should be, its last maintenance; scanned with any phone camera it
opens the same page. A verification count lists the assets expected in a place (or a class, or a department); staff scan each one
on the ground with a GPS fix and a photo, note its condition, and what is not found by the close is reported missing. An asset
found far from where the register has it, or found in a count it was not expected in, is flagged."""
from __future__ import annotations

import base64
import io
import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from . import common as C
from . import register as RG


def _count(cid) -> dict:
    c = db.fetch_one("SELECT * FROM fa_counts WHERE " + ("id=%s" if str(cid).isdigit() else "count_no=%s"), (int(cid) if str(cid).isdigit() else cid,))
    if not c:
        raise HTTPException(404, "No such count")
    return c


def counts(status: str = "") -> list[dict]:
    return db.fetch_all("""SELECT c.*, (SELECT count(*) FROM fa_count_lines l WHERE l.count_id=c.id AND l.result='FOUND') found,
                                  (SELECT count(*) FROM fa_count_lines l WHERE l.count_id=c.id AND l.result='FOUND' AND NOT l.expected) unexpected,
                                  (SELECT count(*) FROM fa_count_lines l WHERE l.count_id=c.id AND l.result='MISSING') missing
                           FROM fa_counts c WHERE (%s='' OR c.status=%s) ORDER BY c.id DESC""", (status, status))


def get(cid) -> dict:
    c = _count(cid)
    lines = db.fetch_all("""SELECT l.*, a.asset_no, a.name, a.class_code, a.location_code, a.custodian, a.latitude reg_lat, a.longitude reg_lon
                            FROM fa_count_lines l JOIN fa_assets a ON a.id=l.asset_id WHERE l.count_id=%s ORDER BY l.result, a.asset_no""", (c["id"],))
    tol = C.setting("gps_tolerance_m")
    for x in lines:
        x["far"] = x["distance_m"] is not None and float(x["distance_m"]) > tol
    return {**c, "lines": lines, "tolerance_m": tol,
            "found": sum(1 for x in lines if x["result"] == "FOUND"), "pending": sum(1 for x in lines if x["result"] == "PENDING"),
            "missing": sum(1 for x in lines if x["result"] == "MISSING"), "unexpected": sum(1 for x in lines if not x["expected"]),
            "far": sum(1 for x in lines if x["far"])}


def open_count(body: dict, by) -> dict:
    by = C.user(by)
    scope = {k: body.get(k) or None for k in ("location_code", "class_code", "department", "scheme", "category")}
    if not any(scope.values()) and not body.get("everything"):
        raise HTTPException(400, "Say what is counted: a location, class, department or scheme (or everything)")
    w, a = ["a.status='ACTIVE'", "NOT a.is_group"], []
    for k in ("location_code", "class_code", "department", "scheme"):
        if scope[k]:
            w.append(f"a.{k}=%s"); a.append(scope[k])
    if scope["category"]:
        w.append("a.class_code IN (SELECT code FROM fa_classes WHERE category=%s)"); a.append(scope["category"])
    name = str(body.get("name") or "").strip() or "Verification " + ", ".join(str(v) for v in scope.values() if v)
    with db.connect() as c:
        no = C.number("CNT", conn=c)
        cid = c.execute("INSERT INTO fa_counts (count_no, name, scope, opened_by) VALUES (%s,%s,%s,%s) RETURNING id", (no, name[:200], json.dumps(scope), by)).fetchone()[0]
        n = c.execute(f"INSERT INTO fa_count_lines (count_id, asset_id) SELECT %s, a.id FROM fa_assets a WHERE {' AND '.join(w)}", [cid] + a).rowcount
        c.execute("UPDATE fa_counts SET expected=%s WHERE id=%s", (n, cid))
    return get(cid)


def scan(tag: str, as_at: date | None = None) -> dict:
    """The card a phone shows when it scans a label."""
    cd = RG.card(tag)
    a = cd["asset"]
    v = cd["values"]
    counts_open = db.fetch_all("""SELECT c.id, c.count_no, c.name, l.result, l.expected FROM fa_counts c LEFT JOIN fa_count_lines l ON l.count_id=c.id AND l.asset_id=%s
                                  WHERE c.status='OPEN' ORDER BY c.id DESC""", (a["id"],))
    return {"asset": {k: a[k] for k in ("id", "asset_no", "name", "class_code", "class_name", "category", "serial_no", "make_model", "location_code",
                                         "location_name", "custodian", "department", "scheme", "zone", "acquired_on", "in_service_on", "status", "condition",
                                         "latitude", "longitude", "gis_layer", "gis_feature_id", "last_seen_at", "last_seen_by", "parent_no", "parent_name",
                                         "method", "life_months", "rate_pct", "supplier")},
            "cost": v["cost"], "accumulated": v["accdep"] + v["impairment"], "book_value": v["carrying"], "age": cd["age"],
            "life_left_months": (max(int(a["life_months"] or 0) - int(RG.value(a["id"])["months"]), 0) if a["method"] == "SL" else None),
            "maintenance": cd["maintenance"][:5], "maintenance_cost": cd["maintenance_cost"], "components": cd["components"], "counts": counts_open}


def verify(cid, body: dict, by) -> dict:
    """One asset seen on the ground: GPS and photo required; condition and note."""
    by = C.user(by)
    c = _count(cid)
    if c["status"] != "OPEN":
        raise HTTPException(409, f"{c['count_no']} is closed")
    a = RG.get(body.get("tag") or body.get("asset_no") or "")
    if a["status"] != "ACTIVE":
        raise HTTPException(409, f"{a['asset_no']} is {a['status'].lower()}: tell the asset office")
    lat, lon, acc = body.get("latitude"), body.get("longitude"), body.get("gps_accuracy")
    if lat in (None, "") or lon in (None, ""):
        raise HTTPException(400, "Wait for the GPS position (turn on location)")
    if not body.get("photo"):
        raise HTTPException(400, "Take a photo of the asset with its label")
    cond = (body.get("condition") or "GOOD").upper()
    if cond not in C.CONDITIONS:
        raise HTTPException(400, f"Condition: {', '.join(C.CONDITIONS)}")
    photo = _photo(body["photo"], a, c, by)
    dist = RG.distance_m(lat, lon, a["latitude"], a["longitude"]) if a["latitude"] is not None else None
    with db.connect() as conn:
        conn.execute("""INSERT INTO fa_count_lines (count_id, asset_id, expected) VALUES (%s,%s,FALSE) ON CONFLICT (count_id, asset_id) DO NOTHING""", (c["id"], a["id"]))
        conn.execute("""UPDATE fa_count_lines SET result='FOUND', condition=%s, latitude=%s, longitude=%s, gps_accuracy=%s, distance_m=%s, photo=%s, note=%s,
                            scanned_by=%s, scanned_at=now() WHERE count_id=%s AND asset_id=%s""",
                     (cond, lat, lon, acc, round(dist, 1) if dist is not None else None, photo, body.get("note"), by, c["id"], a["id"]))
        RG.touch_seen(a["id"], by, cond, lat, lon, acc, conn=conn)
    line = db.fetch_one("SELECT * FROM fa_count_lines WHERE count_id=%s AND asset_id=%s", (c["id"], a["id"]))
    tol = C.setting("gps_tolerance_m")
    return {"asset_no": a["asset_no"], "name": a["name"], "expected": line["expected"], "distance_m": line["distance_m"],
            "far": line["distance_m"] is not None and float(line["distance_m"]) > tol,
            "positioned": a["latitude"] is None and acc not in (None, "") and float(acc) <= C.setting("gps_fix_accuracy_m")}


def _photo(data: str, a: dict, c: dict, by: str) -> str:
    """The verification photo goes to the document library, on the asset's record: its id is kept on the count line."""
    raw = data.split(",", 1)[1] if "," in data else data
    try:
        img = base64.b64decode(raw, validate=False)
    except (ValueError, TypeError):
        raise HTTPException(400, "The photo could not be read: take it again") from None
    if img[:2] != b"\xff\xd8" and img[:8] != b"\x89PNG\r\n\x1a\n":
        raise HTTPException(400, "The photo must be a JPEG or PNG picture")
    if len(img) > 6_000_000:
        raise HTTPException(400, "Photo too large")
    ext = "jpg" if img[:2] == b"\xff\xd8" else "png"
    doc = dms.add(img, f"{a['asset_no']}-{c['count_no']}.{ext}", "FA_PHOTO", by, title=f"{a['asset_no']} seen in {c['count_no']}",
                  links=[("FA_ASSET", a["asset_no"])], doc_date=date.today())
    return str(doc["id"])


def close(cid, by) -> dict:
    by = C.user(by)
    c = _count(cid)
    if c["status"] != "OPEN":
        raise HTTPException(409, "Already closed")
    with db.connect() as conn:
        conn.execute("UPDATE fa_count_lines SET result='MISSING' WHERE count_id=%s AND result='PENDING'", (c["id"],))
    g = get(c["id"])
    summary = {k: g[k] for k in ("found", "missing", "unexpected", "far")}
    summary["expected"] = c["expected"]
    summary["missing_value"] = sum((RG.value(x["asset_id"])["carrying"] for x in g["lines"] if x["result"] == "MISSING"), Decimal(0))
    summary["conditions"] = {k: sum(1 for x in g["lines"] if x["condition"] == k) for k in C.CONDITIONS}
    db.execute("UPDATE fa_counts SET status='CLOSED', closed_by=%s, closed_at=now(), summary=%s WHERE id=%s", (by, json.dumps(summary, default=str), c["id"]))
    return get(c["id"])


# ------------------------------------------------------------------------------------------------ labels
def qr_link(base: str, asset_no: str) -> str:
    return f"{base.rstrip('/')}/?asset={asset_no}" if base else f"FA:{asset_no}"


def labels_pdf(ids: list[int], base: str, org: str = "") -> bytes:
    """A4 sheet of 3 × 8 labels (70 × 37 mm): QR code, asset number, name, class."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    if not ids:
        raise HTTPException(400, "Choose the assets to label")
    rows = db.fetch_all("SELECT asset_no, name, class_code, serial_no FROM fa_assets WHERE id = ANY(%s) ORDER BY asset_no", (ids,))
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.setTitle("Asset labels")
    W, H = A4
    lw, lh, cols, per = 70 * mm, 37 * mm, 3, 24
    for i, r in enumerate(rows):
        if i and i % per == 0:
            pdf.showPage()
        k = i % per
        x, y = (k % cols) * lw, H - (k // cols + 1) * lh - 4.5 * mm
        w = QrCodeWidget(qr_link(base, r["asset_no"]))
        b = w.getBounds()
        s = 30 * mm
        dr = Drawing(s, s, transform=[s / (b[2] - b[0]), 0, 0, s / (b[3] - b[1]), 0, 0])
        dr.add(w)
        renderPDF.draw(dr, pdf, x + 3 * mm, y + 3.5 * mm)
        tx = x + 35 * mm
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(tx, y + 27 * mm, r["asset_no"])
        pdf.setFont("Helvetica", 7.5)
        name = r["name"]
        for j, part in enumerate([name[:24], name[24:48]]):
            if part:
                pdf.drawString(tx, y + (22 - j * 3.6) * mm, part)
        pdf.setFont("Helvetica", 6.5)
        pdf.drawString(tx, y + 13 * mm, r["class_code"] + (f" · {r['serial_no']}"[:22] if r["serial_no"] else ""))
        pdf.setFont("Helvetica-Bold", 5)
        pdf.drawString(tx, y + 5 * mm, (org or "Property of the utility")[:42])
        pdf.setFont("Helvetica-Oblique", 5.5)
        pdf.drawString(tx, y + 2.2 * mm, "Do not remove. Report damage.")
    pdf.save()
    return buf.getvalue()
