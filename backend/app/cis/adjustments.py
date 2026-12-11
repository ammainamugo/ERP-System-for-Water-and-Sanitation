"""Account adjustments: credit notes and debit notes (v3.16).

An adjustment corrects what an account owes. It has line items, one per bill type and month affected, and each kind of
line is worked out its own way:
  WATER       VOLUME: billed m³ vs correct m³ for that month, priced with the tariff in force then and the account's
              category (graduated blocks); the sewer (75% of the volume, water-and-sewer accounts) and the sanitation levy
              (5% of the water) follow automatically unless switched off — or AMOUNT
  SEWER       VOLUME (on the water volumes) · HOUSES (houses × the per-house charge × months) · AMOUNT
  LEVY        AMOUNT (normally it follows a water line)
  METER_RENT  MONTHS × the monthly rent
  any other   AMOUNT (qty × rate), optionally against an invoice: a credit cannot exceed what is left of that invoice's lines
A CREDIT note reduces the balance, a DEBIT note increases it. It is approved by the number of people set in Settings →
Approval levels (default 2), never by the person who raised it; on the last approval it gets its CN / DN number and is posted
to the account (it then shows in the balance, ledger, statement and the adjustments reports). An approved adjustment is
undone by a reversal, itself approved the same way.
"""
from datetime import date

from fastapi import HTTPException

from .. import db, refdata, tariff_store
from ..engine import rules
from .common import audit, balances, need_user, next_ref, plain

KINDS = {"CREDIT": "Credit note (reduces the balance)", "DEBIT": "Debit note (adds to the balance)"}
CATEGORIES = {
    "METER_OVER_REGISTRATION": "Meter over-registration / faulty meter", "WRONG_READING": "Wrong reading captured",
    "ESTIMATE_REVERSAL": "Estimated / average bill corrected", "DISCONNECTED_BILLED": "Billed while disconnected",
    "SEWER_NOT_CONNECTED": "Sewer billed but not connected", "SEWER_UNDERBILLED": "Sewer under-billed",
    "WRONG_TARIFF": "Wrong tariff / category", "DUPLICATE_CHARGE": "Duplicate charge", "CHARGE_NOT_DUE": "Charge not due (service not done)",
    "UNDERBILLING": "Under-billing recovered", "LEAK_WAIVER": "Leak allowance / waiver", "PENALTY": "Penalty / surcharge",
    "WRITE_OFF": "Bad debt written off (collections policy)", "WAIVER": "Earned waiver (arrangement kept)",
    "GUARANTEE": "Service guarantee credit (customer charter)",
    "OTHER": "Other",
}
MODES = {"VOLUME": "By volume (m³)", "HOUSES": "By houses", "MONTHS": "By months", "AMOUNT": "By amount"}
PERIODIC = ("WATER", "SEWER", "LEVY", "METER_RENT")


def _m(p) -> date | None:
    if p in (None, ""):
        return None
    d = p if isinstance(p, date) else date.fromisoformat(str(p)[:10])
    return d.replace(day=1)


def _account(acc_no: str) -> dict:
    a = db.fetch_one("SELECT acc_no, name, category, service, status, scheme, zone, route, legacy_acc, households, meter_rent FROM cis_accounts WHERE acc_no=%s",
                     (acc_no,))
    if not a:
        raise HTTPException(404, "Account not found")
    return a


def options():
    types = db.fetch_all("SELECT code, name, periodic, cost_centre FROM cis_bill_types WHERE active ORDER BY periodic DESC, name")
    from .levels import levels
    return {"kinds": KINDS, "categories": CATEGORIES, "modes": MODES, "bill_types": plain(types), "levels": levels("adjustment")}


# ------------------------------------------------------------------ what was billed in a month
def bill(acc_no: str, period) -> dict:
    """The month's bill: from the billing run (invoices) once live, otherwise the uploaded billing listing."""
    p = _m(period)
    inv = db.fetch_one("SELECT id, invoice_no FROM cis_invoices WHERE acc_no=%s AND kind='PERIODIC' AND period=%s AND status<>'CANCELLED' ORDER BY id DESC LIMIT 1",
                       (acc_no, p))
    if inv:
        ls = {r["bill_type"]: r for r in db.fetch_all("SELECT bill_type, qty, amount FROM cis_invoice_lines WHERE invoice_id=%s", (inv["id"],))}
        w = ls.get("WATER")
        return {"source": "BILLING", "invoice_no": inv["invoice_no"], "period": p.isoformat(),
                "m3": float(w["qty"]) if w and w["qty"] is not None else None,
                **{k.lower(): float(ls[k]["amount"]) if k in ls else 0.0 for k in PERIODIC}}
    r = db.fetch_one("""SELECT consp, water, sewer, sanitation_levy, meter_rent FROM billing_listing WHERE acc_no=%s AND period=%s AND stage='POSTED'
                        ORDER BY id DESC LIMIT 1""", (acc_no, p))
    if r:
        return {"source": "LISTING", "invoice_no": None, "period": p.isoformat(), "m3": float(r["consp"]) if r["consp"] is not None else None,
                "water": float(r["water"] or 0), "sewer": float(r["sewer"] or 0), "levy": float(r["sanitation_levy"] or 0), "meter_rent": float(r["meter_rent"] or 0)}
    return {"source": None, "period": p.isoformat(), "m3": None, "water": 0.0, "sewer": 0.0, "levy": 0.0, "meter_rent": 0.0}


def invoices(acc_no: str, bill_type: str = ""):
    """Invoice lines of the account (for a line adjusted against an invoice), with what is still open to credit."""
    rows = db.fetch_all("""SELECT i.invoice_no, i.inv_date, i.period, i.kind, l.bill_type, l.description, l.amount,
                                  coalesce((SELECT sum(x.amount) FROM cis_adjustment_lines x JOIN cis_adjustments h ON h.id=x.adj_id
                                            WHERE x.invoice_no=i.invoice_no AND x.bill_type=l.bill_type AND h.kind='CREDIT'
                                              AND h.status IN ('PENDING','APPROVED')), 0) credited
                           FROM cis_invoices i JOIN cis_invoice_lines l ON l.invoice_id=i.id
                           WHERE i.acc_no=%s AND i.status<>'CANCELLED' AND (%s = '' OR l.bill_type=%s)
                           ORDER BY i.inv_date DESC, i.id DESC LIMIT 200""", (acc_no, bill_type, bill_type))
    out = plain(rows)
    for r in out:
        r["open"] = round(float(r["amount"]) - float(r["credited"]), 2)
    return out


# ------------------------------------------------------------------ working out the lines
def calc(acc_no: str, kind: str, lines: list) -> dict:
    """Price each line the way its bill type is billed; water lines bring their sewer and levy along (auto lines)."""
    if kind not in KINDS:
        raise HTTPException(400, "Choose credit note or debit note")
    a = _account(acc_no)
    sv = refdata.service(a["service"])
    out, notes = [], []
    for i, ln in enumerate(lines or [], 1):
        bt = str(ln.get("bill_type") or "").upper()
        mode = str(ln.get("mode") or "AMOUNT").upper()
        if not bt:
            raise HTTPException(400, f"Line {i}: choose the bill type")
        if mode not in MODES:
            raise HTTPException(400, f"Line {i}: unknown way of working it out")
        p = _m(ln.get("period"))
        if bt in PERIODIC and not p:
            raise HTTPException(400, f"Line {i}: choose the month affected")
        base = {"bill_type": bt, "period": p.isoformat() if p else None, "mode": mode, "invoice_no": ln.get("invoice_no") or None,
                "description": (ln.get("description") or "").strip() or None, "auto": False, "billed_m3": None, "correct_m3": None}
        if mode == "VOLUME":
            if bt not in ("WATER", "SEWER"):
                raise HTTPException(400, f"Line {i}: only water and sewer lines are worked out by volume")
            if ln.get("billed_m3") in (None, "") or ln.get("correct_m3") in (None, ""):
                raise HTTPException(400, f"Line {i}: enter the volume billed and the correct volume")
            b, c = float(ln["billed_m3"]), float(ln["correct_m3"])
            if b < 0 or c < 0:
                raise HTTPException(400, f"Line {i}: volumes cannot be negative")
            if (kind == "CREDIT" and c >= b) or (kind == "DEBIT" and c <= b):
                raise HTTPException(400, f"Line {i}: for a {'credit' if kind == 'CREDIT' else 'debit'} note the correct volume must be "
                                         f"{'lower' if kind == 'CREDIT' else 'higher'} than the volume billed")
            t, meta = tariff_store.for_period(p)
            cat = a["category"]
            wb, wc = rules.compute_water_bill(cat, b, t), rules.compute_water_bill(cat, c, t)
            tag = f"{p:%b %Y}: billed {b:g} m³, correct {c:g} m³ ({meta['name']})"
            if bt == "WATER":
                amt = round(abs(wb - wc), 2)
                out.append({**base, "billed_m3": b, "correct_m3": c, "qty": abs(b - c), "rate": round(amt / abs(b - c), 4) if b != c else 0,
                            "amount": amt, "description": base["description"] or f"Water {tag}"})
                if ln.get("follow", True):
                    if sv.get("water") and sv.get("sewer"):
                        sb, sc = rules.compute_water_bill(cat, b * t.sewer_ratio, t), rules.compute_water_bill(cat, c * t.sewer_ratio, t)
                        out.append({**base, "bill_type": "SEWER", "billed_m3": round(b * t.sewer_ratio, 3), "correct_m3": round(c * t.sewer_ratio, 3),
                                    "qty": round(abs(b - c) * t.sewer_ratio, 3), "rate": None, "amount": round(abs(sb - sc), 2), "auto": True,
                                    "description": f"Sewer {round(t.sewer_ratio * 100)}% of the water volume, {p:%b %Y}"})
                    lv = round(abs(rules.sanitation_levy(wb, t) - rules.sanitation_levy(wc, t)), 2)
                    if lv > 0:
                        out.append({**base, "bill_type": "LEVY", "mode": "AMOUNT", "qty": 1, "rate": lv, "amount": lv, "auto": True,
                                    "description": f"Sanitation levy {round(t.sanitation_levy_rate * 100)}% of the water, {p:%b %Y}"})
            else:       # sewer on the water volumes
                sb, sc = rules.compute_water_bill(cat, b * t.sewer_ratio, t), rules.compute_water_bill(cat, c * t.sewer_ratio, t)
                amt = round(abs(sb - sc), 2)
                out.append({**base, "billed_m3": b, "correct_m3": c, "qty": round(abs(b - c) * t.sewer_ratio, 3), "rate": None, "amount": amt,
                            "description": base["description"] or f"Sewer {tag}"})
        elif mode == "HOUSES":
            if bt != "SEWER":
                raise HTTPException(400, f"Line {i}: only sewer is worked out by houses")
            t, _ = tariff_store.for_period(p)
            h, months = float(ln.get("houses") or 0), float(ln.get("months") or 1)
            if h <= 0 or months <= 0:
                raise HTTPException(400, f"Line {i}: enter the number of houses and months")
            amt = round(h * months * float(t.sewer_per_house), 2)
            out.append({**base, "qty": h * months, "rate": float(t.sewer_per_house), "amount": amt,
                        "description": base["description"] or f"Sewer {h:g} house(s) × {months:g} month(s) from {p:%b %Y} at KES {t.sewer_per_house:,.0f}"})
        elif mode == "MONTHS":
            months = float(ln.get("months") or 0)
            rate = float(ln.get("rate") or a.get("meter_rent") or 0)
            if months <= 0 or rate <= 0:
                raise HTTPException(400, f"Line {i}: enter the months and the monthly amount")
            out.append({**base, "qty": months, "rate": rate, "amount": round(months * rate, 2),
                        "description": base["description"] or f"{bt.replace('_', ' ').title()} {months:g} month(s) from {p:%b %Y}" if p else None})
        else:
            q = float(ln.get("qty") or 1)
            r = float(ln.get("rate") if ln.get("rate") not in (None, "") else ln.get("amount") or 0)
            if q <= 0 or r <= 0:
                raise HTTPException(400, f"Line {i}: enter the amount")
            out.append({**base, "qty": q, "rate": r, "amount": round(q * r, 2)})
    for ln in out:
        if not ln["description"]:
            ln["description"] = ln["bill_type"].replace("_", " ").title() + (f" {date.fromisoformat(ln['period']):%b %Y}" if ln["period"] else "")
    # a credit against an invoice cannot be more than what is left of that invoice's lines
    if kind == "CREDIT":
        want: dict = {}
        for ln in out:
            if ln["invoice_no"]:
                want[(ln["invoice_no"], ln["bill_type"])] = want.get((ln["invoice_no"], ln["bill_type"]), 0) + ln["amount"]
        if want:
            avail = {(r["invoice_no"], r["bill_type"]): r["open"] for r in invoices(acc_no)}
            for (no, bt), v in want.items():
                if (no, bt) not in avail:
                    raise HTTPException(400, f"{no} has no {bt.replace('_', ' ').lower()} line on this account")
                if v > avail[(no, bt)] + 0.005:
                    raise HTTPException(400, f"{no}: only KES {avail[(no, bt)]:,.2f} of {bt.replace('_', ' ').lower()} is left to credit")
        # a monthly charge cannot be credited beyond what was billed for it that month (less earlier credits)
        per: dict = {}
        for ln in out:
            if ln["bill_type"] in PERIODIC and ln["period"] and not ln["invoice_no"]:
                per[(ln["period"], ln["bill_type"])] = per.get((ln["period"], ln["bill_type"]), 0) + ln["amount"]
        for (pd, bt), v in per.items():
            bb = bill(acc_no, pd)
            billed = bb.get(bt.lower()) or 0.0
            prior = float(db.fetch_one("""SELECT coalesce(sum(x.amount),0) s FROM cis_adjustment_lines x JOIN cis_adjustments h ON h.id=x.adj_id
                                          WHERE h.acc_no=%s AND h.kind='CREDIT' AND h.status IN ('PENDING','APPROVED') AND x.bill_type=%s AND x.period=%s""",
                                       (acc_no, bt, pd))["s"])
            if bb.get("source") and v > billed - prior + 0.5:
                raise HTTPException(400, f"{bt.replace('_', ' ').title()} {date.fromisoformat(pd):%b %Y}: billed KES {billed:,.2f}"
                                         + (f", already credited KES {prior:,.2f}" if prior else "") + f" — the credit cannot be KES {v:,.2f}")
    total = round(sum(ln["amount"] for ln in out), 2)
    bal = float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)
    after = round(bal - total if kind == "CREDIT" else bal + total, 2)
    if kind == "CREDIT" and after < -0.5:
        notes.append(f"The account will be in credit by KES {-after:,.2f}")
    return {"lines": out, "total": total, "balance_before": bal, "balance_after": after, "notes": notes}


# ------------------------------------------------------------------ raise, approve, reject, reverse
def create(body: dict, by, reversal_of: int | None = None) -> dict:
    by = need_user(by)
    acc = str(body.get("acc_no") or "").strip()
    _account(acc)                                   # 404 when the account does not exist
    kind = str(body.get("kind") or "").upper()
    cat = str(body.get("category") or "").upper()
    if cat not in CATEGORIES and cat != "REVERSAL":
        raise HTTPException(400, "Choose the reason (category) of the adjustment")
    if not (body.get("particulars") or "").strip():
        raise HTTPException(400, "Write the particulars: what is being corrected and why (they print on the note)")
    r = calc(acc, kind, body.get("lines") or [])
    if not r["lines"] or r["total"] <= 0:
        raise HTTPException(400, "Add at least one line with an amount")
    periods = [date.fromisoformat(ln["period"]) for ln in r["lines"] if ln["period"]]
    from .levels import levels
    need = levels("adjustment", r["total"])         # v4.19: the amount band can ask for more approvers
    with db.connect() as c:
        no = next_ref(c, "ADJ")
        aid = c.execute("""INSERT INTO cis_adjustments (adj_no, acc_no, kind, category, period_from, period_to, related_ref, ticket_ref, remarks, particulars,
                               total, levels_needed, created_by, reversal_of) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, acc, kind, cat, min(periods) if periods else None, max(periods) if periods else None, body.get("related_ref") or None,
                         body.get("ticket_ref") or None, body.get("remarks") or None, body["particulars"].strip(), r["total"], need, by,
                         reversal_of)).fetchone()[0]
        for k, ln in enumerate(r["lines"], 1):
            c.execute("""INSERT INTO cis_adjustment_lines (adj_id, line, bill_type, period, mode, invoice_no, billed_m3, correct_m3, qty, rate, amount, description, auto)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (aid, k, ln["bill_type"], ln["period"], ln["mode"], ln["invoice_no"], ln["billed_m3"], ln["correct_m3"], ln["qty"], ln["rate"],
                       ln["amount"], ln["description"], ln["auto"]))
        from . import docs
        docs.save_many("ADJUSTMENT", no, body.get("documents") or [], by, c)
        audit("adjustment", no, "RAISE", {"acc_no": acc, "kind": kind, "category": cat, "total": r["total"], "lines": len(r["lines"]),
                                         "reversal_of": reversal_of}, by, c)
    return {"id": aid, "adj_no": no, "total": r["total"], "levels": need}


def _get(aid: int) -> dict:
    h = db.fetch_one("SELECT * FROM cis_adjustments WHERE id=%s", (aid,))
    if not h:
        raise HTTPException(404, "Adjustment not found")
    return h


def decide(aid: int, approve: bool, note: str | None, by) -> dict:
    by = need_user(by)
    h = _get(aid)
    if h["status"] != "PENDING":
        raise HTTPException(400, "This adjustment has been decided")
    if h["created_by"].lower() == by.lower():
        raise HTTPException(403, "You raised this adjustment: another person must approve it")
    if not (note or "").strip():
        raise HTTPException(400, "Write your remarks" if approve else "Write why it is rejected")
    done = db.fetch_all("SELECT by_user FROM cis_approvals WHERE entity='adjustment' AND ref=%s AND decision='APPROVED'", (h["adj_no"],))
    if any(d["by_user"].lower() == by.lower() for d in done):
        raise HTTPException(403, "You have already approved this adjustment: the next level needs another person")
    level = len(done) + 1
    if approve:      # v4.19: the chain's roles for this level, delegation, step-up above the amount set
        from ..approvals import service as approvals
        ok = approvals.authorise("adjustment", h["adj_no"], by, level, float(h["total"]), h["created_by"], "raised this adjustment")
        approvals.record("adjustment", h["adj_no"], level, by, note, ok["on_behalf_of"], float(h["total"]))
    with db.connect() as c:
        c.execute("INSERT INTO cis_approvals (entity, ref, level, decision, by_user, note) VALUES ('adjustment',%s,%s,%s,%s,%s)",
                  (h["adj_no"], level, "APPROVED" if approve else "REJECTED", by, note))
        if not approve:
            c.execute("UPDATE cis_adjustments SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, aid))
            audit("adjustment", h["adj_no"], "REJECT", {"level": level, "note": note}, by, c)
            return {"status": "REJECTED"}
        if level < h["levels_needed"]:
            c.execute("UPDATE cis_adjustments SET levels_done=%s WHERE id=%s", (level, aid))
            audit("adjustment", h["adj_no"], f"APPROVE_L{level}", {"note": note}, by, c)
            return {"status": "PENDING", "level": level, "needed": h["levels_needed"]}
    return _post(h, level, note, by, [d["by_user"] for d in done] + [by])


def _post(h: dict, level: int, note, by, approvers: list) -> dict:
    """Last approval: number the note and post it to the account."""
    from .billing import next_number
    a = _account(h["acc_no"])
    before = float((balances([h["acc_no"]]).get(h["acc_no"]) or {}).get("balance") or 0)
    signed = -float(h["total"]) if h["kind"] == "CREDIT" else float(h["total"])
    today = date.today()
    with db.connect() as c:
        doc = next_number(c, "CN" if h["kind"] == "CREDIT" else "DN")
        pid = c.execute("""INSERT INTO adjustments (old_acc, acc_no, name, adj_date, requested_by, adj_type, amount, approver_1, approver_2, approved_date,
                               particulars, scheme, zone, route, category, service, period, adj_no, source)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'CIS') RETURNING id""",
                        (a.get("legacy_acc"), a["acc_no"], a["name"], today, h["created_by"], "CR" if h["kind"] == "CREDIT" else "DR", signed,
                         approvers[0] if approvers else by, approvers[-1] if len(approvers) > 1 else None, today,
                         f"{doc} {h['particulars']}"[:500], a["scheme"], a["zone"], a["route"], a["category"], a["service"], today.replace(day=1), doc)).fetchone()[0]
        c.execute("""UPDATE cis_adjustments SET status='APPROVED', levels_done=%s, doc_no=%s, decided_by=%s, decided_at=now(), decision_note=%s,
                     balance_before=%s, balance_after=%s, posted_id=%s WHERE id=%s""",
                  (level, doc, by, note, before, round(before + signed, 2), pid, h["id"]))
        if h["reversal_of"]:
            c.execute("UPDATE cis_adjustments SET status='REVERSED', reversed_by=%s WHERE id=%s", (h["id"], h["reversal_of"]))
        audit("adjustment", h["adj_no"], "APPROVE", {"doc_no": doc, "amount": signed, "balance_after": round(before + signed, 2)}, by, c)
    return {"status": "APPROVED", "doc_no": doc, "balance_before": before, "balance_after": round(before + signed, 2)}


def cancel(aid: int, reason: str, by) -> dict:
    by = need_user(by)
    h = _get(aid)
    if h["status"] != "PENDING":
        raise HTTPException(400, "Only a pending adjustment can be withdrawn")
    if h["created_by"].lower() != by.lower():
        raise HTTPException(403, "Only the person who raised it can withdraw it (others reject it)")
    db.execute("UPDATE cis_adjustments SET status='CANCELLED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, reason, aid))
    audit("adjustment", h["adj_no"], "WITHDRAW", {"reason": reason}, by)
    return {"status": "CANCELLED"}


def reverse(aid: int, reason: str, by) -> dict:
    """Raise the opposite note for an approved adjustment (approved like any other)."""
    by = need_user(by)
    h = _get(aid)
    if h["status"] != "APPROVED":
        raise HTTPException(400, "Only an approved adjustment can be reversed")
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for the reversal")
    if db.fetch_one("SELECT adj_no FROM cis_adjustments WHERE reversal_of=%s AND status='PENDING'", (aid,)):
        raise HTTPException(400, "A reversal of this adjustment is already waiting for approval")
    lines = [{"bill_type": ln["bill_type"], "period": ln["period"], "mode": "AMOUNT", "qty": 1, "rate": float(ln["amount"]),
              "description": f"Reversal: {ln['description'] or ''}"[:300]}
             for ln in db.fetch_all("SELECT * FROM cis_adjustment_lines WHERE adj_id=%s ORDER BY line", (aid,))]
    return create({"acc_no": h["acc_no"], "kind": "DEBIT" if h["kind"] == "CREDIT" else "CREDIT", "category": "REVERSAL",
                   "related_ref": h["doc_no"], "particulars": f"Reversal of {h['doc_no']}: {reason}", "lines": lines}, by, reversal_of=aid)


# ------------------------------------------------------------------ lists
def listing(status: str = "", q: str = "", kind: str = "", category: str = "", acc_no: str = "", mine: str = "", limit: int = 500):
    w, a = ["TRUE"], []
    if status == "PENDING_1":
        w.append("h.status='PENDING' AND h.levels_done=0")
    elif status == "PENDING_2":
        w.append("h.status='PENDING' AND h.levels_done>=1")
    elif status:
        w.append("h.status=%s"); a.append(status)
    if kind:
        w.append("h.kind=%s"); a.append(kind)
    if category:
        w.append("h.category=%s"); a.append(category)
    if acc_no:
        w.append("h.acc_no=%s"); a.append(acc_no)
    if mine:
        w.append("lower(h.created_by)=lower(%s)"); a.append(mine)
    if q:
        w.append("(h.adj_no ILIKE %s OR h.doc_no ILIKE %s OR h.acc_no ILIKE %s OR x.name ILIKE %s OR h.particulars ILIKE %s OR x.legacy_acc ILIKE %s)")
        a += [f"%{q}%"] * 6
    rows = db.fetch_all(f"""SELECT h.*, x.name, x.legacy_acc, x.category acc_category,
                                   (SELECT string_agg(DISTINCT l.bill_type, ', ') FROM cis_adjustment_lines l WHERE l.adj_id=h.id) bill_types,
                                   (SELECT count(*) FROM cis_documents d WHERE d.owner_type='ADJUSTMENT' AND d.owner_ref=h.adj_no) docs
                            FROM cis_adjustments h LEFT JOIN cis_accounts x ON x.acc_no=h.acc_no WHERE {' AND '.join(w)}
                            ORDER BY h.id DESC LIMIT %s""", (*a, limit))
    counts = {r["k"]: r["n"] for r in db.fetch_all("""SELECT CASE WHEN status='PENDING' AND levels_done=0 THEN 'PENDING_1'
                                                                   WHEN status='PENDING' THEN 'PENDING_2' ELSE status END k, count(*) n
                                                            FROM cis_adjustments GROUP BY 1""")}
    totals = db.fetch_one("""SELECT coalesce(sum(total) FILTER (WHERE kind='CREDIT' AND status='APPROVED' AND decided_at >= date_trunc('month', now())),0) cr,
                                    coalesce(sum(total) FILTER (WHERE kind='DEBIT' AND status='APPROVED' AND decided_at >= date_trunc('month', now())),0) dr,
                                    coalesce(sum(total) FILTER (WHERE status='PENDING'),0) pending FROM cis_adjustments""")
    return {"rows": plain(rows), "counts": counts, "totals": plain(totals), "categories": CATEGORIES}


def detail(aid: int):
    from . import docs
    h = _get(aid)
    acc = _account(h["acc_no"])
    return {"adjustment": plain(h), "account": plain(acc),
            "lines": plain(db.fetch_all("SELECT * FROM cis_adjustment_lines WHERE adj_id=%s ORDER BY line", (aid,))),
            "approvals": plain(db.fetch_all("SELECT level, decision, by_user, note, at FROM cis_approvals WHERE entity='adjustment' AND ref=%s ORDER BY at",
                                            (h["adj_no"],))),
            "documents": docs.listing("ADJUSTMENT", h["adj_no"]),
            "reversal": plain(db.fetch_one("SELECT id, adj_no, doc_no, status FROM cis_adjustments WHERE reversal_of=%s ORDER BY id DESC LIMIT 1", (aid,))),
            "original": plain(db.fetch_one("SELECT id, adj_no, doc_no, status FROM cis_adjustments WHERE id=%s", (h["reversal_of"],))) if h["reversal_of"] else None,
            "balance_now": float((balances([h["acc_no"]]).get(h["acc_no"]) or {}).get("balance") or 0),
            "trail": plain(db.fetch_all("SELECT * FROM cis_audit WHERE entity='adjustment' AND ref=%s ORDER BY at", (h["adj_no"],))),
            "categories": CATEGORIES}


def previous_system(acc_no: str):
    """Adjustments uploaded from the previous billing system for the account."""
    return plain(db.fetch_all("""SELECT id, adj_date, period, adj_type, amount, particulars, requested_by, approver_1, approver_2, approved_date
                                 FROM adjustments WHERE acc_no=%s AND source IS NULL ORDER BY coalesce(adj_date, period) DESC LIMIT 200""", (acc_no,)))


def note_pdf(aid: int) -> bytes:
    """The credit / debit note document."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from .. import documents as D
    d = detail(aid)
    h, a = d["adjustment"], d["account"]
    title = ("CREDIT NOTE" if h["kind"] == "CREDIT" else "DEBIT NOTE") + ("" if h["status"] == "APPROVED" else f" ({h['status'].lower()} — not valid)")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=16 * mm, title=h["doc_no"] or h["adj_no"])
    W = A4[0] - 28 * mm
    story = [D._header(W, title, [("Number", h["doc_no"] or h["adj_no"]), ("Date", D.fdate(date.fromisoformat(str(h["decided_at"] or h["created_at"])[:10]))),
                                  ("Account", a["acc_no"])]), Spacer(1, 4 * mm),
             D._panel("Customer", [("Name", a["name"] or ""), ("Account", a["acc_no"]), ("Premises", f"{a['zone'] or ''} / {a['route'] or ''}"),
                                   ("Reason", CATEGORIES.get(h["category"], h["category"].replace("_", " ").title()))], W), Spacer(1, 4 * mm)]
    data = [["#", "Bill type", "Month", "Details", "Amount (KES)"]] + [
        [str(ln["line"]), ln["bill_type"].replace("_", " ").title(), (ln["period"] or "")[:7], ln["description"] or "", D.money(ln["amount"])] for ln in d["lines"]]
    data.append(["", "", "", "Total " + ("credited" if h["kind"] == "CREDIT" else "debited"), D.money(h["total"])])
    story.append(D._grid(data, [8 * mm, 28 * mm, 18 * mm, W - 94 * mm, 40 * mm], num_cols=(4,), total_row=True))
    story += [Spacer(1, 3 * mm), Paragraph(D._esc(f"Particulars: {h['particulars']}"), D.S["note"])]
    if h["balance_before"] is not None:
        story.append(Paragraph(D._esc(f"Balance before KES {D.money(h['balance_before'])} · after KES {D.money(h['balance_after'])}"), D.S["note"]))
    appr = [x for x in d["approvals"] if x["decision"] == "APPROVED"]
    story.append(Paragraph(D._esc(f"Raised by {h['created_by']}. Approved by {', '.join(x['by_user'] for x in appr) or '—'}."), D.S["note"]))
    D._build(doc, story)
    return buf.getvalue()
