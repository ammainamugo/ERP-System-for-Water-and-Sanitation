"""The valuation method: FIFO by default, weighted average selectable — changed only from the first day of a financial year.

IPSAS 12 lets an entity use FIFO or weighted average; IPSAS 3 treats a change as a change of accounting policy, applied
retrospectively. So a change is proposed for a whole financial year that has not started moving stock (a year with movements
already in it is refused: no switching mid-year), approved by another person, and then:
  * every store and item is revalued as if the new method had always applied (its whole history replayed under it);
  * the difference is one journal on the first day of the year: Dr/Cr inventory, Cr/Dr accumulated surplus;
  * the layers are rebuilt so the new method carries on from there;
  * the policy-change note for the financial statements (the reason, the effect, by store) is kept in the document library.
"""
from __future__ import annotations

import io
import json
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from ..perf import periods
from . import common as C
from . import ledger as L
from . import valuation as V

dms.record("INV_POLICY", "Inventory valuation policy", ("inventory", "view"), path=lambda r: "/finance/inventory?tab=valuation")


def history() -> list[dict]:
    return db.fetch_all("SELECT * FROM inv_policy ORDER BY fy DESC")


def current() -> dict:
    t = C.today()
    return {"method": C.method_for(t), "fy": periods.fy_of(t), "label": C.METHODS[C.method_for(t)], "default": C.setting("method"),
            "history": history()}


def _year_moved(fy: int) -> int:
    return db.fetch_one("SELECT count(*) n FROM inv_moves WHERE kind <> 'REVALUE' AND on_date BETWEEN %s AND %s",
                        (periods.fy_start(fy), periods.fy_end(fy)))["n"]


def _check(fy: int, method: str) -> None:
    if method not in C.METHODS:
        raise HTTPException(400, "The method is FIFO or WAC")
    n = _year_moved(fy)
    if n:
        raise HTTPException(409, f"FY {C.fy_label(fy)} has started: {n} stock movement(s) are already booked in it. The method changes only from "
                                 f"the first day of a financial year — propose it for FY {C.fy_label(fy + 1)}")
    before = C.method_for(periods.fy_start(fy) - timedelta(days=1))
    if before == method:
        raise HTTPException(400, f"{C.METHODS[method]} is already the method before FY {C.fy_label(fy)}")


def preview(fy: int, method: str) -> dict:
    """What each store and item would be worth under the method, against what it is worth now."""
    rows = []
    hist = defaultdict(list)
    for m in db.fetch_all("SELECT store, code, kind, qty, value, on_date FROM inv_moves WHERE kind <> 'REVALUE' ORDER BY id"):
        hist[(m["store"], m["code"])].append(m)
    bal = {(b["store"], b["code"]): b for b in db.fetch_all("SELECT * FROM inv_balances")}
    total = Decimal(0)
    for k, b in bal.items():
        if not hist.get(k):
            continue
        r = V.replay(hist[k], method)
        diff = r["value"] - Decimal(b["value"])
        rows.append({"store": k[0], "code": k[1], "qty": float(b["qty"]), "now": float(b["value"]), "new": float(r["value"]), "difference": float(diff)})
        total += diff
    return {"fy": fy, "method": method, "effective_from": periods.fy_start(fy), "difference": total,
            "rows": sorted([r for r in rows if r["difference"]], key=lambda r: -abs(r["difference"])), "items": len(rows)}


def propose(body: dict, by) -> dict:
    by = C.user(by)
    eff = C.as_date(body.get("effective_from"))
    fy = int(body.get("fy") or (periods.fy_of(eff) if eff else 0))
    if not fy:
        raise HTTPException(400, "Choose the financial year the change starts")
    if eff and eff != periods.fy_start(fy):
        raise HTTPException(409, f"The method changes only from the first day of a financial year ({periods.fy_start(fy):%d %B %Y}), not from {eff:%d %B %Y}")
    method = str(body.get("method") or "").upper()
    _check(fy, method)
    reason, note = (body.get("reason") or "").strip(), (body.get("note") or "").strip()
    if len(reason) < 10:
        raise HTTPException(400, "Give the reason for the change (why the new method gives more relevant or reliable information)")
    if len(note) < 20:
        raise HTTPException(400, "Write the policy-change note for the financial statements")
    if db.fetch_one("SELECT 1 FROM inv_policy WHERE fy=%s AND status IN ('PROPOSED','APPROVED')", (fy,)):
        raise HTTPException(409, f"FY {C.fy_label(fy)} already has a change of method")
    prev = C.method_for(periods.fy_start(fy) - timedelta(days=1))
    db.execute("""INSERT INTO inv_policy (fy, method, previous, effective_from, reason, note, proposed_by) VALUES (%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (fy) DO UPDATE SET method=EXCLUDED.method, previous=EXCLUDED.previous, status='PROPOSED', reason=EXCLUDED.reason,
                  note=EXCLUDED.note, proposed_by=EXCLUDED.proposed_by, proposed_at=now(), decided_by=NULL, decided_at=NULL, revaluation=NULL,
                  details=NULL, posting_id=NULL, doc_id=NULL""", (fy, method, prev, periods.fy_start(fy), reason, note, by))
    return {**get(fy), "preview": preview(fy, method)}


def get(fy: int) -> dict:
    r = db.fetch_one("SELECT * FROM inv_policy WHERE fy=%s", (fy,))
    if not r:
        raise HTTPException(404, f"No change of method for FY {C.fy_label(fy)}")
    return r


def approve(fy: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    p = get(fy)
    if p["status"] != "PROPOSED":
        raise HTTPException(409, f"The change is {p['status'].lower()}")

    def do():
        _check(fy, p["method"])
        eff = p["effective_from"]
        inv, surplus = C.setting("inventory_account"), C.setting("surplus_account")
        doc = f"POLICY-{fy}"
        total = Decimal(0)
        per_store: dict = defaultdict(Decimal)
        with db.connect() as c:
            c.execute("LOCK TABLE inv_balances IN SHARE ROW EXCLUSIVE MODE")
            hist = defaultdict(list)
            for m in c.execute("SELECT store, code, kind, qty, value, on_date FROM inv_moves WHERE kind <> 'REVALUE' ORDER BY id").fetchall():
                hist[(m[0], m[1])].append({"kind": m[2], "qty": m[3], "value": m[4], "on_date": m[5]})
            for store, code, qty, value in c.execute("SELECT store, code, qty, value FROM inv_balances").fetchall():
                h = hist.get((store, code))
                if not h:
                    continue
                r = V.replay(h, p["method"])
                if r["qty"] != Decimal(qty):
                    raise HTTPException(409, f"{store}/{code}: the movements do not add up to the balance; run the tie-out first")
                diff = r["value"] - Decimal(value)
                c.execute("DELETE FROM inv_layers WHERE store=%s AND code=%s AND qty_left > 0", (store, code))
                for l in r["layers"]:
                    c.execute("""INSERT INTO inv_layers (store, code, received_on, qty_in, qty_left, value_left, unit_cost)
                                 VALUES (%s,%s,%s,%s,%s,%s,%s)""", (store, code, l["received_on"] or eff, l["qty_left"], l["qty_left"], l["value_left"],
                                                                    l["unit_cost"]))
                if diff:
                    L.move(c, doc, "REVALUE", store, code, 0, diff, eff, by, p["method"], account_no=surplus,
                           note=f"{p['previous']} → {p['method']} from {eff:%d %b %Y}")
                    c.execute("UPDATE inv_balances SET value=value+%s WHERE store=%s AND code=%s", (diff, store, code))
                    total += diff
                    per_store[store] += diff
            pid = L.post(c, doc, "STOCK_POLICY", eff, [{"account_no": inv, "debit": total, "credit": 0, "memo": f"{doc} inventory restated"},
                                                       {"account_no": surplus, "debit": 0, "credit": total, "memo": f"{doc} change of inventory policy (IPSAS 3)"}],
                         by, f"{doc}: inventory valuation {p['previous']} → {p['method']} from {eff:%d %b %Y}, applied retrospectively")
            c.execute("""UPDATE inv_policy SET status='APPROVED', decided_by=%s, decided_at=now(), revaluation=%s, details=%s, posting_id=%s WHERE fy=%s""",
                      (by, total, json.dumps({k: float(v) for k, v in per_store.items()}), pid, fy))
        try:
            d = dms.add(note_pdf(fy), f"inventory_policy_{fy}.pdf", "INV_POLICY", by, title=f"Change of inventory valuation policy, FY {C.fy_label(fy)}",
                        links=[("INV_POLICY", str(fy))], doc_date=eff)
            db.execute("UPDATE inv_policy SET doc_id=%s WHERE fy=%s", (d["id"], fy))
        except HTTPException:
            pass
        return get(fy)
    return S.gated("inv_method", str(fy), by, do, note, maker=p["proposed_by"], what="proposed the change")


def reject(fy: int, by, note: str) -> dict:
    by = C.user(by)
    p = get(fy)
    if p["status"] != "PROPOSED":
        raise HTTPException(409, f"The change is {p['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(p["proposed_by"], by, "proposed the change", "inv_method", str(fy))
    db.execute("UPDATE inv_policy SET status='REJECTED', decided_by=%s, decided_at=now(), details=%s WHERE fy=%s",
               (by, json.dumps({"rejected": note.strip()}), fy))
    return get(fy)


def note_pdf(fy: int) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    p = get(fy)
    ss = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=20 * mm, bottomMargin=20 * mm,
                            title=f"Change of inventory valuation policy FY {C.fy_label(fy)}")
    rv = Decimal(p["revaluation"] or 0)
    eff = f"{p['effective_from']:%d %B %Y}"
    story = [Paragraph("Note: change in accounting policy — inventories", ss["Title"]),
             Paragraph(f"With effect from {eff} (FY {C.fy_label(fy)}) inventories are measured using the "
                       f"<b>{C.METHODS[p['method']].lower()}</b> cost formula (IPSAS 12.35), replacing {C.METHODS[p['previous']].lower()}.", ss["BodyText"]),
             Spacer(1, 4 * mm), Paragraph("<b>Reason for the change.</b> " + p["reason"], ss["BodyText"]), Spacer(1, 3 * mm),
             Paragraph(p["note"], ss["BodyText"]), Spacer(1, 3 * mm),
             Paragraph(f"<b>Effect.</b> The change has been applied retrospectively (IPSAS 3.24). Inventories at {eff} were restated by "
                       f"KES {rv:,.2f} ({'increase' if rv >= 0 else 'decrease'}), adjusted against accumulated surplus at the start of the year.", ss["BodyText"])]
    det = (p["details"] or {}) if p["status"] == "APPROVED" else {}
    for st, v in sorted(det.items()):
        if st != "rejected":
            story.append(Paragraph(f"Store {st}: KES {v:,.2f}", ss["BodyText"]))
    story += [Spacer(1, 6 * mm), Paragraph(f"Proposed by {p['proposed_by']} on {p['proposed_at']:%d %b %Y}"
                                           + (f"; approved by {p['decided_by']} on {p['decided_at']:%d %b %Y}" if p["decided_by"] else " (awaiting approval)"),
                                           ss["Italic"])]
    doc.build(story)
    return buf.getvalue()
