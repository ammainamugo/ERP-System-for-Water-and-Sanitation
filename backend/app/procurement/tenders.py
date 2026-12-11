"""A procurement, from the approved requisition to the signed order (PPADA 2015 and its 2020 Regulations).

  start        from approved requisitions (their budget is already committed) on an approved plan line with room; the method must
               allow the value (thresholds are parameters); direct procurement needs a written justification; a line reserved for
               AGPO invites only AGPO-certified suppliers.
  invite       RFQ and restricted tenders go to prequalified suppliers only (at least the method's minimum).
  publish      with a closing time at least the method's advert days away; clarifications and addenda go to every bidder, and an
               addendum within 7 days of closing moves the closing time.
  bids         received and timed; a bid after closing is late and returned unopened.
  opening      after closing, before the opening committee (three members at least), prices read out into the register.
  evaluation   committee members declare conflicts of interest first: one who declares a conflict cannot score that tender.
               Preliminary criteria pass or fail, technical criteria are scored; the lowest-priced bid among those that pass is
               recommended.
  opinion      the head of procurement's professional opinion — someone outside the evaluation committee.
  award        by the accounting officer (approval proc_award); every bidder is notified (award and regret letters, with the winner
               and price); the standstill period runs before an order can be raised.
  order        an LPO for goods and works, an LSO for services, raised in payables against the requisition's commitment.
Every step is signed into the trail (common.sign)."""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..budgetctl import core as BC
from ..budgetctl import requisitions as RQ
from ..dms import core as dms
from ..hub import email as EM
from ..payables import orders as OR
from ..payables import suppliers as SUP
from ..perf import periods
from . import common as C
from . import plan as PL
from . import suppliers as PQ

dms.record("TENDER", "Tender", ("procurement", "view"), path=lambda r: f"/procurement?tab=tenders&t={r}")
LIVE = ("DRAFT", "PUBLISHED", "CLOSED", "EVALUATED", "OPINION", "AWARDED")


def _t(tid) -> dict:
    t = db.fetch_one("SELECT * FROM proc_tenders WHERE " + ("id=%s" if str(tid).isdigit() else "tender_no=%s"), (int(tid) if str(tid).isdigit() else tid,))
    if not t:
        raise HTTPException(404, "No such procurement")
    return t


def subject(t: dict) -> str:
    return f"TENDER:{t['tender_no']}"


def get(tid) -> dict:
    t = _t(tid)
    t["method_info"] = PL.method(t["method"])
    t["bids"] = db.fetch_all("""SELECT b.*, s.name, s.pin, s.email FROM proc_bids b JOIN ap_suppliers s ON s.id=b.supplier_id WHERE b.tender_id=%s ORDER BY b.bid_no""", (t["id"],))
    t["invites"] = db.fetch_all("SELECT i.*, s.name FROM proc_invites i JOIN ap_suppliers s ON s.id=i.supplier_id WHERE i.tender_id=%s ORDER BY s.name", (t["id"],))
    t["committee"] = db.fetch_all("SELECT * FROM proc_committee WHERE tender_id=%s ORDER BY kind, role, username", (t["id"],))
    t["declarations"] = db.fetch_all("SELECT * FROM proc_declarations WHERE tender_id=%s ORDER BY declared_at", (t["id"],))
    t["criteria"] = db.fetch_all("SELECT * FROM proc_criteria WHERE tender_id=%s ORDER BY stage DESC, n", (t["id"],))
    t["notes"] = db.fetch_all("SELECT * FROM proc_notes WHERE tender_id=%s ORDER BY issued_at", (t["id"],))
    t["scores"] = db.fetch_all("""SELECT s.* FROM proc_scores s JOIN proc_bids b ON b.id=s.bid_id WHERE b.tender_id=%s""", (t["id"],))
    t["plan_line"] = PL.line(t["plan_line_id"]) if t["plan_line_id"] else None
    t["requisitions"] = [RQ.by_no(n) for n in t["req_nos"]]
    t["levels_given"] = S.pending("proc_award", t["tender_no"])
    t["trail_check"] = C.verify(subject(t))
    t["documents"] = dms.count("TENDER", t["tender_no"])
    return t


def listing(status: str = "", fy: int | None = None, q: str = "") -> list[dict]:
    return db.fetch_all("""SELECT t.id, t.tender_no, t.title, t.category, t.method, t.fy, t.estimate, t.status, t.closing_at, t.award_value, t.agpo, t.po_no,
                                  t.created_by, t.created_at, s.name awardee,
                                  (SELECT count(*) FROM proc_bids b WHERE b.tender_id=t.id AND NOT b.late) bids
                           FROM proc_tenders t LEFT JOIN proc_bids b ON b.id=t.awarded_bid LEFT JOIN ap_suppliers s ON s.id=b.supplier_id
                           WHERE (%s='' OR t.status=%s) AND (%s::int IS NULL OR t.fy=%s) AND (%s='' OR t.title ILIKE %s OR t.tender_no ILIKE %s)
                           ORDER BY t.id DESC LIMIT 500""", (status, status, fy, fy, q, f"%{q}%", f"%{q}%"))


def _member(t: dict, by: str, kind: str) -> dict | None:
    return db.fetch_one("SELECT * FROM proc_committee WHERE tender_id=%s AND kind=%s AND lower(username)=lower(%s)", (t["id"], kind, by))


def _need(t: dict, *status):
    if t["status"] not in status:
        raise HTTPException(409, f"{t['tender_no']} is {t['status'].lower()}")


# ------------------------------------------------------------------------------------------------ start
def create(body: dict, by) -> dict:
    by = C.user(by)
    reqs = [RQ.by_no(n) for n in dict.fromkeys(body.get("req_nos") or [])]
    if not reqs:
        raise HTTPException(400, "Start from the approved requisition(s): their budget is what the procurement spends")
    for r in reqs:
        if r["status"] != "APPROVED":
            raise HTTPException(409, f"Requisition {r['req_no']} is {r['status'].lower()}: only an approved one is procured")
        other = db.fetch_one("SELECT tender_no FROM proc_tenders WHERE %s = ANY(req_nos) AND status <> 'CANCELLED'", (r["req_no"],))
        if other:
            raise HTTPException(409, f"Requisition {r['req_no']} is already in {other['tender_no']}")
    fy = reqs[0]["fy"]
    if any(r["fy"] != fy for r in reqs):
        raise HTTPException(400, "Requisitions of one financial year at a time")
    est = C.d(body.get("estimate") or sum((C.d(r["total"]) for r in reqs), Decimal(0)))
    m = PL.method((body.get("method") or "").upper())
    if not m["active"]:
        raise HTTPException(409, f"{m['name']} is not in use")
    if C.d(m["min_value"]) > est or (m["max_value"] is not None and est > C.d(m["max_value"])):
        raise HTTPException(409, f"{m['name']} is not allowed for KES {est:,.2f}: the thresholds allow {', '.join(x['name'] for x in PL.method_for(est))}")
    if m["justification"] and not str(body.get("justification") or "").strip():
        raise HTTPException(400, f"{m['name']} needs a written justification (the conditions of the Act it relies on)")
    cat = (body.get("category") or "GOODS").upper()
    if cat not in C.CATEGORIES:
        raise HTTPException(400, f"Category: {', '.join(C.CATEGORIES)}")
    pl = None
    if body.get("plan_line_id"):
        pl = PL.line(int(body["plan_line_id"]))
        if pl["status"] != "APPROVED":
            raise HTTPException(409, f"Plan line {pl['ref']} is not approved: procurement outside the approved plan is not allowed")
        if pl["fy"] != fy:
            raise HTTPException(409, f"Plan line {pl['ref']} is for FY {pl['fy']}")
        if C.d(pl["in_procurement"]) + est > C.d(pl["estimate"]):
            raise HTTPException(409, f"Plan line {pl['ref']} has KES {C.d(pl['estimate']) - C.d(pl['in_procurement']):,.2f} left: amend the plan first")
        if pl["method"] != m["code"] and not body.get("method_change_reason"):
            raise HTTPException(400, f"The plan says {pl['method']}: give the reason for using {m['code']}")
    elif m["code"] != "LOW_VALUE":
        raise HTTPException(400, "Choose the approved plan line this procurement comes from")
    agpo = bool(pl and pl["agpo"]) or bool(body.get("agpo"))
    with db.connect() as c:
        seq = c.execute("SELECT nextval('proc_seq')").fetchone()[0]
        no = f"{C.setting('entity_code')}/{m['code'][:3]}/{fy}-{str(fy + 1)[2:]}/{seq:03d}"
        tid = c.execute("""INSERT INTO proc_tenders (tender_no, title, category, method, fy, plan_line_id, req_nos, estimate, agpo, agpo_group, justification,
                                                     tech_pass, created_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, (body.get("title") or reqs[0]["title"]).strip()[:300], cat, m["code"], fy, pl["id"] if pl else None, [r["req_no"] for r in reqs], est,
                         agpo, (pl or {}).get("agpo_group") or body.get("agpo_group") if agpo else None, body.get("justification"),
                         C.d(body.get("tech_pass") or 70), by)).fetchone()[0]
        C.sign(f"TENDER:{no}", "STARTED", by, {"method": m["code"], "estimate": est, "requisitions": [r["req_no"] for r in reqs], "plan_line": (pl or {}).get("ref"),
                                               "agpo": agpo, "justification": body.get("justification"), "method_change_reason": body.get("method_change_reason")}, conn=c)
    return get(tid)


def set_criteria(tid, items: list[dict], by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "DRAFT", "PUBLISHED")
    if t["status"] == "PUBLISHED" and t["closing_at"] and datetime.now(timezone.utc) > t["closing_at"]:
        raise HTTPException(409, "The criteria are fixed once bids are in")
    with db.connect() as c:
        c.execute("DELETE FROM proc_criteria WHERE tender_id=%s", (t["id"],))
        n = {"PRELIMINARY": 0, "TECHNICAL": 0}
        for it in items:
            st = (it.get("stage") or "PRELIMINARY").upper()
            if st not in n or not str(it.get("text") or "").strip():
                raise HTTPException(400, "Each criterion: a stage (PRELIMINARY or TECHNICAL) and its text")
            mx = C.d(it.get("max_score")) if st == "TECHNICAL" else None
            if st == "TECHNICAL" and (not mx or mx <= 0):
                raise HTTPException(400, f"Technical criterion '{it['text']}' needs its maximum score")
            n[st] += 1
            c.execute("INSERT INTO proc_criteria (tender_id, stage, n, text, max_score) VALUES (%s,%s,%s,%s,%s)", (t["id"], st, n[st], it["text"].strip()[:300], mx))
        C.sign(subject(t), "CRITERIA SET", by, {"criteria": [{"stage": i.get("stage"), "text": i.get("text"), "max": i.get("max_score")} for i in items]}, conn=c)
    return get(t["id"])


def invite(tid, supplier_ids: list[int], by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "DRAFT", "PUBLISHED")
    m = PL.method(t["method"])
    ok = {q["supplier_id"]: q for q in PQ.qualified(t["fy"], t["category"], t["agpo_group"] if t["agpo"] else None)}
    for sid in supplier_ids:
        if not m["open_call"] and int(sid) not in ok:
            s = SUP.get(int(sid))
            raise HTTPException(409, f"{s['name']} is not prequalified for {t['category'].lower()} in FY {t['fy']}" + (" (AGPO)" if t["agpo"] else ""))
        db.execute("INSERT INTO proc_invites (tender_id, supplier_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (t["id"], int(sid)))
    C.sign(subject(t), "INVITED", by, {"suppliers": [SUP.get(int(s))["name"] for s in supplier_ids]})
    return get(t["id"])


def publish(tid, body: dict, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "DRAFT")
    m = PL.method(t["method"])
    closing = datetime.fromisoformat(str(body.get("closing_at"))).astimezone(timezone.utc) if body.get("closing_at") else None
    if not closing:
        raise HTTPException(400, "The closing date and time")
    today = date.today()
    if closing.date() < today + timedelta(days=m["advert_days"]):
        raise HTTPException(409, f"{m['name']}: at least {m['advert_days']} days between publication and closing")
    n_inv = db.fetch_one("SELECT count(*) n FROM proc_invites WHERE tender_id=%s", (t["id"],))["n"]
    if not m["open_call"] and n_inv < m["min_bidders"]:
        raise HTTPException(409, f"{m['name']}: invite at least {m['min_bidders']} prequalified suppliers ({n_inv} so far)")
    if m["committee"] and not db.fetch_one("SELECT 1 FROM proc_criteria WHERE tender_id=%s", (t["id"],)):
        raise HTTPException(409, "Set the evaluation criteria before publishing: bidders must know how they will be judged")
    db.execute("UPDATE proc_tenders SET status='PUBLISHED', published_on=%s, closing_at=%s WHERE id=%s", (today, closing, t["id"]))
    C.sign(subject(t), "PUBLISHED", by, {"closing_at": closing, "invited": n_inv, "advert": body.get("advert")})
    return get(t["id"])


def note(tid, body: dict, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "PUBLISHED")
    kind = (body.get("kind") or "CLARIFICATION").upper()
    if kind not in ("CLARIFICATION", "ADDENDUM") or not str(body.get("answer") or "").strip():
        raise HTTPException(400, "A clarification (question and answer) or an addendum (its text)")
    now = datetime.now(timezone.utc)
    if now > t["closing_at"]:
        raise HTTPException(409, "The tender has closed")
    new = datetime.fromisoformat(str(body["new_closing"])).astimezone(timezone.utc) if body.get("new_closing") else None
    if kind == "ADDENDUM" and (t["closing_at"] - now) < timedelta(days=7) and (not new or new - now < timedelta(days=7)):
        raise HTTPException(409, "An addendum within 7 days of closing must move the closing time at least 7 days out")
    with db.connect() as c:
        c.execute("INSERT INTO proc_notes (tender_id, kind, question, answer, new_closing, issued_by) VALUES (%s,%s,%s,%s,%s,%s)",
                  (t["id"], kind, body.get("question"), body["answer"].strip(), new, by))
        if new:
            c.execute("UPDATE proc_tenders SET closing_at=%s WHERE id=%s", (new, t["id"]))
        C.sign(subject(t), kind, by, {"question": body.get("question"), "answer": body["answer"][:500], "new_closing": new}, conn=c)
    for s in db.fetch_all("""SELECT DISTINCT s.email, s.name FROM ap_suppliers s WHERE s.email IS NOT NULL AND s.id IN
                             (SELECT supplier_id FROM proc_invites WHERE tender_id=%s UNION SELECT supplier_id FROM proc_bids WHERE tender_id=%s)""", (t["id"], t["id"])):
        EM.queue(s["email"], f"{kind.title()}: {t['tender_no']} {t['title']}", f"{body.get('question') or ''}\n\n{body['answer']}"
                 + (f"\n\nThe closing time is now {new:%d %B %Y %H:%M}." if new else ""), key=f"procnote:{t['id']}:{s['email']}:{now.timestamp()}",
                 ref_kind="TENDER", ref=t["tender_no"])
    return get(t["id"])


def receive_bid(tid, body: dict, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "PUBLISHED")
    s = SUP.get(int(body.get("supplier_id") or 0))
    m = PL.method(t["method"])
    if not m["open_call"] and not db.fetch_one("SELECT 1 FROM proc_invites WHERE tender_id=%s AND supplier_id=%s", (t["id"], s["id"])):
        raise HTTPException(409, f"{s['name']} was not invited")
    now = datetime.now(timezone.utc)
    at = datetime.fromisoformat(str(body["received_at"])).astimezone(timezone.utc) if body.get("received_at") else now
    late = at > t["closing_at"]
    with db.connect() as c:
        n = c.execute("SELECT coalesce(max(bid_no), 0) + 1 FROM proc_bids WHERE tender_id=%s", (t["id"],)).fetchone()[0]
        try:
            bid = c.execute("""INSERT INTO proc_bids (tender_id, supplier_id, bid_no, received_at, security, security_ref, late, received_by)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                            (t["id"], s["id"], n, at, C.d(body["security"]) if body.get("security") else None, body.get("security_ref"), late, by)).fetchone()[0]
        except Exception as e:  # noqa: BLE001
            if "unique" in str(e).lower():
                raise HTTPException(409, f"{s['name']} has already bid") from None
            raise
        C.sign(subject(t), "BID RECEIVED LATE" if late else "BID RECEIVED", by, {"bid_no": n, "supplier": s["name"], "at": at}, conn=c)
    return {"bid_id": bid, "bid_no": n, "late": late}


def appoint(tid, kind: str, members: list[dict], by) -> dict:
    """The accounting officer appoints the committees (three members at least, one chair)."""
    by = C.user(by)
    t = _t(tid)
    _need(t, "DRAFT", "PUBLISHED", "CLOSED")
    kind = kind.upper()
    if kind not in ("OPENING", "EVALUATION", "INSPECTION"):
        raise HTTPException(400, "Committee: OPENING, EVALUATION or INSPECTION")
    if len(members) < 3 or sum(1 for x in members if (x.get("role") or "").upper() == "CHAIR") != 1:
        raise HTTPException(400, "Three members at least, one of them the chair")
    if kind == "EVALUATION" and any(S.same_person(x["username"], t["created_by"]) for x in members):
        raise HTTPException(409, "The person who started the procurement does not evaluate it")
    with db.connect() as c:
        c.execute("DELETE FROM proc_committee WHERE tender_id=%s AND kind=%s", (t["id"], kind))
        for x in members:
            c.execute("INSERT INTO proc_committee (tender_id, kind, username, role, appointed_by) VALUES (%s,%s,%s,%s,%s)",
                      (t["id"], kind, x["username"].strip(), (x.get("role") or "MEMBER").upper(), by))
        C.sign(subject(t), f"{kind} COMMITTEE APPOINTED", by, {"members": members}, conn=c)
    return get(t["id"])


def open_bids(tid, body: dict, by) -> dict:
    """The opening: after closing, before at least three members of the opening committee, prices read out into the register."""
    by = C.user(by)
    t = _t(tid)
    _need(t, "PUBLISHED")
    if datetime.now(timezone.utc) < t["closing_at"]:
        raise HTTPException(409, f"The tender closes at {t['closing_at']:%d %b %Y %H:%M}")
    m = PL.method(t["method"])
    present = [p.strip() for p in body.get("present") or []]
    if m["committee"]:
        members = {r["username"].lower() for r in db.fetch_all("SELECT username FROM proc_committee WHERE tender_id=%s AND kind='OPENING'", (t["id"],))}
        if len({p.lower() for p in present} & members) < 3:
            raise HTTPException(409, "Three members of the opening committee must be present (appoint the committee first)")
    amounts = {int(k): v for k, v in (body.get("amounts") or {}).items()}
    bids = db.fetch_all("SELECT b.*, s.name FROM proc_bids b JOIN ap_suppliers s ON s.id=b.supplier_id WHERE b.tender_id=%s ORDER BY b.bid_no", (t["id"],))
    register = []
    with db.connect() as c:
        for b in bids:
            if b["late"] or b["withdrawn"]:
                register.append({"bid_no": b["bid_no"], "supplier": b["name"], "late": b["late"], "returned_unopened": True})
                continue
            if b["id"] not in amounts:
                raise HTTPException(400, f"Read out the price of bid {b['bid_no']} ({b['name']})")
            a = C.d(amounts[b["id"]])
            c.execute("UPDATE proc_bids SET amount=%s, line_prices=%s WHERE id=%s", (a, __import__("json").dumps((body.get("line_prices") or {}).get(str(b["id"]))), b["id"]))
            register.append({"bid_no": b["bid_no"], "supplier": b["name"], "amount": a, "security": b["security"], "security_ref": b["security_ref"]})
        c.execute("UPDATE proc_tenders SET status='CLOSED', opened_at=now() WHERE id=%s", (t["id"],))
        C.sign(subject(t), "BIDS OPENED", by, {"present": present, "register": register}, conn=c)
    return get(t["id"])


# ------------------------------------------------------------------------------------------------ evaluation
def declare(tid, body: dict, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "PUBLISHED", "CLOSED")
    if not _member(t, by, "EVALUATION"):
        raise HTTPException(403, "Only a member of the evaluation committee declares for this tender")
    conflict = bool(body.get("conflict"))
    if conflict and not str(body.get("detail") or "").strip():
        raise HTTPException(400, "Say what the conflict is (which bidder, what interest)")
    if db.fetch_one("SELECT 1 FROM proc_declarations WHERE tender_id=%s AND lower(username)=lower(%s)", (t["id"], by)):
        raise HTTPException(409, "Already declared: a declaration is not changed (write to the chair)")
    db.execute("INSERT INTO proc_declarations (tender_id, username, conflict, detail) VALUES (%s,%s,%s,%s)", (t["id"], by, conflict, body.get("detail")))
    C.sign(subject(t), "CONFLICT DECLARED" if conflict else "NO CONFLICT DECLARED", by, {"detail": body.get("detail")})
    return get(t["id"])


def score(tid, body: dict, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "CLOSED")
    if not _member(t, by, "EVALUATION"):
        raise HTTPException(403, "Only members of the evaluation committee score")
    dec = db.fetch_one("SELECT * FROM proc_declarations WHERE tender_id=%s AND lower(username)=lower(%s)", (t["id"], by))
    if not dec:
        raise HTTPException(409, "Declare any conflict of interest before scoring")
    if dec["conflict"]:
        raise HTTPException(403, "You declared a conflict of interest on this tender: you cannot score it")
    bid = db.fetch_one("SELECT * FROM proc_bids WHERE id=%s AND tender_id=%s", (int(body.get("bid_id") or 0), t["id"]))
    crit = db.fetch_one("SELECT * FROM proc_criteria WHERE id=%s AND tender_id=%s", (int(body.get("criterion_id") or 0), t["id"]))
    if not bid or not crit:
        raise HTTPException(404, "No such bid or criterion on this tender")
    if bid["late"] or bid["withdrawn"]:
        raise HTTPException(409, "That bid was not opened")
    passed, sc = None, None
    if crit["stage"] == "PRELIMINARY":
        if body.get("passed") is None:
            raise HTTPException(400, "Pass or fail")
        passed = bool(body["passed"])
    else:
        sc = C.d(body.get("score"))
        if sc < 0 or sc > C.d(crit["max_score"]):
            raise HTTPException(400, f"A score from 0 to {crit['max_score']}")
    db.execute("""INSERT INTO proc_scores (bid_id, criterion_id, username, passed, score, note) VALUES (%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (bid_id, criterion_id, username) DO UPDATE SET passed=EXCLUDED.passed, score=EXCLUDED.score, note=EXCLUDED.note, scored_at=now()""",
               (bid["id"], crit["id"], by, passed, sc, body.get("note")))
    return {"bid_id": bid["id"], "criterion_id": crit["id"], "passed": passed, "score": sc}


def results(t: dict) -> dict:
    """The committee's results: who passed the preliminary stage (a majority of scorers on every criterion), technical scores
    (the mean of members, as a % of the maximum), the ranking by price among those who pass, and what is missing."""
    bids = [b for b in db.fetch_all("SELECT b.*, s.name FROM proc_bids b JOIN ap_suppliers s ON s.id=b.supplier_id WHERE b.tender_id=%s ORDER BY b.bid_no", (t["id"],))
            if not b["late"] and not b["withdrawn"]]
    crit = db.fetch_all("SELECT * FROM proc_criteria WHERE tender_id=%s ORDER BY stage DESC, n", (t["id"],))
    scorers = [r["username"] for r in db.fetch_all("""SELECT c.username FROM proc_committee c LEFT JOIN proc_declarations d ON d.tender_id=c.tender_id
                                                     AND lower(d.username)=lower(c.username) WHERE c.tender_id=%s AND c.kind='EVALUATION' AND NOT coalesce(d.conflict, FALSE)""",
                                                  (t["id"],))]
    sc = {(r["bid_id"], r["criterion_id"], r["username"].lower()): r for r in db.fetch_all(
        "SELECT s.* FROM proc_scores s JOIN proc_bids b ON b.id=s.bid_id WHERE b.tender_id=%s", (t["id"],))}
    committee = PL.method(t["method"])["committee"]
    missing, rows = [], []
    tech_max = sum((C.d(c["max_score"]) for c in crit if c["stage"] == "TECHNICAL"), Decimal(0))
    for b in bids:
        r = {"bid_id": b["id"], "bid_no": b["bid_no"], "supplier": b["name"], "supplier_id": b["supplier_id"], "amount": b["amount"], "fails": [], "technical": None}
        for c in crit:
            got = [sc.get((b["id"], c["id"], u.lower())) for u in scorers] if committee else []
            if committee and any(g is None for g in got):
                missing += [f"{u}: bid {b['bid_no']} / {c['stage'].lower()} {c['n']}" for u, g in zip(scorers, got) if g is None]
                continue
            if c["stage"] == "PRELIMINARY" and committee:
                if sum(1 for g in got if g["passed"]) * 2 <= len(got):
                    r["fails"].append(c["text"])
        if tech_max and committee and not r["fails"]:
            tot = Decimal(0)
            for c in crit:
                if c["stage"] == "TECHNICAL":
                    vals = [C.d(sc[(b["id"], c["id"], u.lower())]["score"]) for u in scorers if (b["id"], c["id"], u.lower()) in sc]
                    tot += sum(vals, Decimal(0)) / len(vals) if vals else Decimal(0)
            r["technical"] = round(tot / tech_max * 100, 2)
        r["responsive"] = not r["fails"] and (r["technical"] is None or r["technical"] >= C.d(t["tech_pass"]))
        rows.append(r)
    ranked = sorted([r for r in rows if r["responsive"] and r["amount"] is not None], key=lambda r: (C.d(r["amount"]), r["bid_no"]))
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    return {"bids": rows, "ranked": [r["bid_id"] for r in ranked], "recommended": ranked[0] if ranked else None, "missing": missing, "scorers": scorers,
            "excluded_conflict": [d["username"] for d in db.fetch_all("SELECT username FROM proc_declarations WHERE tender_id=%s AND conflict", (t["id"],))]}


def evaluate(tid, by, note: str | None = None) -> dict:
    """The evaluation report, signed by the chair or secretary of the evaluation committee (by the procurement officer where the
    method has no committee)."""
    by = C.user(by)
    t = _t(tid)
    _need(t, "CLOSED")
    m = PL.method(t["method"])
    if m["committee"]:
        mem = _member(t, by, "EVALUATION")
        if not mem or mem["role"] not in ("CHAIR", "SECRETARY"):
            raise HTTPException(403, "The chair or secretary of the evaluation committee signs the report")
        if len(db.fetch_all("SELECT 1 FROM proc_declarations WHERE tender_id=%s", (t["id"],))) < \
                len(db.fetch_all("SELECT 1 FROM proc_committee WHERE tender_id=%s AND kind='EVALUATION'", (t["id"],))):
            raise HTTPException(409, "Every member of the evaluation committee declares first")
    res = results(t)
    if res["missing"]:
        raise HTTPException(409, f"Scores missing: {'; '.join(res['missing'][:6])}{' …' if len(res['missing']) > 6 else ''}")
    if not res["recommended"]:
        raise HTTPException(409, "No responsive bid: cancel the tender and start again (or re-advertise)")
    db.execute("UPDATE proc_tenders SET status=%s, evaluation=%s, recommended_bid=%s WHERE id=%s",
               ("EVALUATED" if m["opinion"] else "OPINION", __import__("json").dumps({**res, "note": note}, default=str), res["recommended"]["bid_id"], t["id"]))
    C.sign(subject(t), "EVALUATION REPORT SIGNED", by, {"recommended": res["recommended"]["supplier"], "amount": res["recommended"]["amount"],
                                                       "ranking": [(r["supplier"], r["amount"], r.get("technical")) for r in res["bids"] if r.get("rank")],
                                                       "non_responsive": [(r["supplier"], r["fails"]) for r in res["bids"] if not r["responsive"]], "note": note})
    return get(t["id"])


def opinion(tid, body: dict, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "EVALUATED")
    if _member(t, by, "EVALUATION"):
        raise HTTPException(403, "The professional opinion comes from outside the evaluation committee")
    text = str(body.get("text") or "").strip()
    if len(text) < 20:
        raise HTTPException(400, "Write the opinion: whether the process followed the Act, and the recommendation")
    concurs = body.get("concurs", True) is not False
    db.execute("UPDATE proc_tenders SET status='OPINION', opinion=%s, opinion_concurs=%s, opinion_by=%s, opinion_at=now() WHERE id=%s", (text, concurs, by, t["id"]))
    C.sign(subject(t), "PROFESSIONAL OPINION", by, {"concurs": concurs, "text": text[:1500]})
    return get(t["id"])


# ------------------------------------------------------------------------------------------------ award, notification, order
def award(tid, by, note: str | None = None) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, "OPINION")
    if t["opinion_concurs"] is False and not (note or "").strip():
        raise HTTPException(400, "The professional opinion does not concur: the accounting officer records the reasons")
    bid = db.fetch_one("SELECT b.*, s.name FROM proc_bids b JOIN ap_suppliers s ON s.id=b.supplier_id WHERE b.id=%s", (t["recommended_bid"],))
    maker = t["opinion_by"] or t["created_by"]

    def do():
        days = PL.method(t["method"])["standstill_days"]
        until = date.today() + timedelta(days=days)
        with db.connect() as c:
            c.execute("""UPDATE proc_tenders SET status='AWARDED', awarded_bid=%s, award_value=%s, awarded_by=%s, awarded_at=now(), standstill_until=%s
                         WHERE id=%s""", (bid["id"], bid["amount"], by, until, t["id"]))
            C.sign(subject(t), "AWARDED", by, {"supplier": bid["name"], "amount": bid["amount"], "note": note, "standstill_until": until}, conn=c)
        notify(t["id"], by)
        return get(t["id"])
    return S.gated("proc_award", t["tender_no"], by, do, note, maker=maker, what="gave the professional opinion", amount=bid["amount"])


def _letter(t: dict, b: dict, win: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from ..config import COMPANY
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    y = H - 25 * mm
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(20 * mm, y, COMPANY["name"])
    y -= 12 * mm
    pdf.setFont("Helvetica", 10)
    for ln in [f"Date: {date.today():%d %B %Y}", f"To: {b['name']}", "", f"RE: {t['tender_no']} — {t['title']}", ""]:
        pdf.drawString(20 * mm, y, ln)
        y -= 6 * mm
    if b["id"] == win["id"]:
        body = [f"We are pleased to notify you that your bid of KES {C.d(b['amount']):,.2f} has been accepted.",
                f"The contract / order will be issued after the standstill period ends on {t['standstill_until']:%d %B %Y}",
                "(Public Procurement and Asset Disposal Act 2015, s.87 and s.135). Please confirm acceptance in writing within 7 days."]
    else:
        reasons = next((r["fails"] for r in (t["evaluation"] or {}).get("bids", []) if r["bid_id"] == b["id"]), [])
        body = ["We regret to inform you that your bid was not successful.",
                f"Reason: {'; '.join(reasons) if reasons else 'it was not the lowest evaluated responsive bid'}.",
                f"The successful bidder is {win['name']} at KES {C.d(win['amount']):,.2f}.",
                f"You may seek administrative review before {t['standstill_until']:%d %B %Y} (PPADA s.167)."]
    for ln in body:
        pdf.drawString(20 * mm, y, ln[:110])
        y -= 6 * mm
    y -= 10 * mm
    pdf.drawString(20 * mm, y, "Accounting Officer")
    pdf.setFont("Helvetica-Oblique", 7)
    pdf.drawString(20 * mm, 15 * mm, f"Trail {C.verify(subject(t)).get('last_hash', '')[:24]} …")
    pdf.save()
    return buf.getvalue()


def notify(tid, by) -> dict:
    """Award to the winner, regret (with reasons, the winner and the price) to the others — kept and sent."""
    t = get(tid)
    win = next(b for b in t["bids"] if b["id"] == t["awarded_bid"])
    sent = []
    for b in t["bids"]:
        if b["late"] or b["withdrawn"]:
            continue
        pdf = _letter(t, b, win)
        kind = "Notification of award" if b["id"] == win["id"] else "Notification of the outcome (regret)"
        dms.add(pdf, f"{t['tender_no'].replace('/', '-')}-{b['bid_no']}.pdf", "PROC_LETTER", by, title=f"{kind}: {b['name']}", links=[("TENDER", t["tender_no"])])
        if b.get("email"):
            EM.queue(b["email"], f"{kind}: {t['tender_no']}", f"Please find attached the {kind.lower()} for {t['title']}.", key=f"procaward:{t['id']}:{b['id']}",
                     ref_kind="TENDER", ref=t["tender_no"])
        sent.append(b["name"])
    db.execute("UPDATE proc_tenders SET notified_at=now() WHERE id=%s", (t["id"],))
    C.sign(subject(t), "BIDDERS NOTIFIED", by, {"letters": sent, "standstill_until": t["standstill_until"]})
    return {"notified": sent}


def order(tid, by, body: dict | None = None) -> dict:
    """The LPO (goods, works) or LSO (services), in payables, once the standstill has run."""
    by = C.user(by)
    t = get(tid)
    _need(t, "AWARDED")
    if t["standstill_until"] and date.today() < t["standstill_until"]:
        raise HTTPException(409, f"The standstill period runs to {t['standstill_until']:%d %B %Y}: no order before then")
    bid = next(b for b in t["bids"] if b["id"] == t["awarded_bid"])
    kind = "LSO" if t["category"] in ("SERVICES", "CONSULTANCY") else "LPO"
    req_lines = [(r, ln) for r in t["requisitions"] for ln in r["lines"]]
    prices = {int(p["n"]): C.d(p["unit_price"]) for p in (bid["line_prices"] or [])}
    est = sum((C.d(ln["amount"]) for _, ln in req_lines), Decimal(0)) or Decimal(1)
    factor = C.d(t["award_value"]) / est
    lines, acc = [], Decimal(0)
    for i, (r, ln) in enumerate(req_lines, 1):
        up = prices.get(i) or C.d(C.d(ln["unit_cost"]) * factor)
        lines.append({"description": ln["description"], "qty": ln["qty"], "unit": ln.get("unit"), "unit_price": up, "code": ln["code"],
                      "account_no": ln.get("account_no"), "vat_rate": 0, "department": r.get("dept")})
        acc += C.d(up * C.d(ln["qty"]))
    if not prices and lines and acc != C.d(t["award_value"]):                       # rounding: the last line takes the cents
        last = lines[-1]
        last["unit_price"] = C.d((C.d(last["unit_price"]) * C.d(last["qty"]) + C.d(t["award_value"]) - acc) / C.d(last["qty"]))
    single = t["req_nos"][0] if len(t["req_nos"]) == 1 else None
    if not single:                                                                  # several requisitions: their reservations give way to the order's
        for n in t["req_nos"]:
            BC.release("REQ", n, by, f"consolidated into {t['tender_no']}")
    o = OR.create({"supplier_id": bid["supplier_id"], "req_no": single, "lines": lines, "order_kind": kind, "tender_no": t["tender_no"],
                   "deliver_by": (body or {}).get("deliver_by"), "notes": f"{t['tender_no']}: {t['title']}"}, by)
    OR.submit(o["id"], by)
    if not single:
        for n in t["req_nos"]:
            RQ.mark_ordered(n)
    with db.connect() as c:
        c.execute("UPDATE proc_tenders SET po_no=%s, status='CONTRACTED' WHERE id=%s", (o["po_no"], t["id"]))
        C.sign(subject(t), f"{kind} RAISED", by, {"po_no": o["po_no"], "supplier": bid["name"], "amount": o["total"]}, conn=c)
    return {**get(t["id"]), "order": OR.by_no(o["po_no"])}


def cancel(tid, reason: str, by) -> dict:
    by = C.user(by)
    t = _t(tid)
    _need(t, *LIVE)
    if not (reason or "").strip():
        raise HTTPException(400, "The reason (PPADA s.63: termination of procurement proceedings)")
    db.execute("UPDATE proc_tenders SET status='CANCELLED', cancel_reason=%s WHERE id=%s", (reason, t["id"]))
    C.sign(subject(t), "CANCELLED", by, {"reason": reason})
    return get(t["id"])


# ------------------------------------------------------------------------------------------------ the trail on one screen
def journey(tid) -> dict:
    """From the approved requisition to the signed order, every step dated and signed, in order."""
    t = get(tid)
    steps = []
    for r in t["requisitions"]:
        steps.append({"at": r["requested_at"], "by": r["requested_by"], "step": f"Requisition {r['req_no']} raised", "detail": f"{r['title']} · KES {C.d(r['total']):,.2f}", "source": "requisition"})
        if r.get("submitted_at"):
            steps.append({"at": r["submitted_at"], "by": r["requested_by"], "step": f"Requisition {r['req_no']} submitted", "detail": "budget checked", "source": "requisition"})
        if r.get("decided_at"):
            steps.append({"at": r["decided_at"], "by": r["decided_by"], "step": f"Requisition {r['req_no']} {r['status'].lower()}" if r["status"] != "ORDERED" else f"Requisition {r['req_no']} approved",
                          "detail": "budget committed", "source": "requisition"})
    for e in C.trail(subject(t)):
        name = e["step"].capitalize().replace("Lpo ", "LPO ").replace("Lso ", "LSO ")
        steps.append({"at": e["at"], "by": e["by_user"], "step": name, "detail": e["detail"], "source": "tender", "hash": e["hash"]})
    if t["po_no"]:
        o = OR.by_no(t["po_no"])
        steps.append({"at": o["created_at"], "by": o["created_by"], "step": f"{o.get('order_kind') or 'LPO'} {o['po_no']} drafted", "detail": f"KES {C.d(o['total']):,.2f}", "source": "order"})
        for lv in o["levels_given"] or []:
            steps.append({"at": lv["at"], "by": lv["by_user"], "step": f"{o['po_no']} approval, level {lv['level']}", "detail": None, "source": "order"})
        if o["decided_at"]:
            steps.append({"at": o["decided_at"], "by": o["decided_by"], "step": f"{o.get('order_kind') or 'LPO'} {o['po_no']} {o['status'].lower()} and signed", "detail": "commitment taken over from the requisition",
                          "source": "order"})
    if t["contract_no"]:
        k = db.fetch_one("SELECT * FROM proc_contracts WHERE contract_no=%s", (t["contract_no"],))
        steps.append({"at": k["created_at"], "by": k["created_by"], "step": f"Contract {k['contract_no']} signed", "detail": f"KES {C.d(k['value']):,.2f}", "source": "contract"})
    steps.sort(key=lambda s: (s["at"] is None, s["at"]))
    return {"tender": {k: t[k] for k in ("id", "tender_no", "title", "status", "method", "award_value", "po_no")}, "steps": steps, "trail": t["trail_check"]}


# ------------------------------------------------------------------------------------------------ orders outside procurement
@OR.gate
def _gate(req_no: str, body: dict):
    """Payables may raise an order for a requisition only through its procurement, or under the direct-order limit."""
    t = db.fetch_one("SELECT tender_no FROM proc_tenders WHERE %s = ANY(req_nos) AND status <> 'CANCELLED'", (req_no,))
    if t and body.get("tender_no") != t["tender_no"]:
        raise HTTPException(409, f"Requisition {req_no} is being procured under {t['tender_no']}: the order comes from its award")
    lim = C.d(C.setting("direct_po_limit"))
    if not t and lim > 0:
        r = RQ.by_no(req_no)
        if C.d(r["total"]) > lim:
            raise HTTPException(409, f"KES {C.d(r['total']):,.2f} is above the KES {lim:,.0f} direct-order limit: procure it (RFQ or tender) first")


def fy_now() -> int:
    return periods.fy_of(date.today())


def lpo_pdf(tid, by) -> dict:
    """The order as signed: lines, the requisition, the award, every approval and the trail's last hash; kept in the library."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from ..config import COMPANY
    t = get(tid)
    if not t["po_no"]:
        raise HTTPException(409, "No order yet")
    o = OR.by_no(t["po_no"])
    if o["status"] not in ("APPROVED", "PARTLY_RECEIVED", "RECEIVED", "CLOSED"):
        raise HTTPException(409, f"{o['po_no']} is {o['status'].lower()}: it is signed when approved")
    kind = o.get("order_kind") or "LPO"
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    y = H - 20 * mm
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(18 * mm, y, COMPANY["name"])
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawRightString(W - 18 * mm, y, ("LOCAL SERVICE ORDER" if kind == "LSO" else "LOCAL PURCHASE ORDER") + f"  {o['po_no']}")
    y -= 10 * mm
    pdf.setFont("Helvetica", 9)
    for ln in [f"Supplier: {o['supplier_name']} ({o['supplier_code']})", f"Date: {o['order_date']}    Deliver by: {o.get('deliver_by') or '—'}",
               f"Procurement: {t['tender_no']} ({t['method_info']['name']})    Requisition(s): {', '.join(t['req_nos'])}"]:
        pdf.drawString(18 * mm, y, ln)
        y -= 5.5 * mm
    y -= 4 * mm
    pdf.setFont("Helvetica-Bold", 9)
    for x, h in ((18, "#"), (26, "Description"), (120, "Qty"), (140, "Unit price"), (172, "Amount")):
        pdf.drawString(x * mm, y, h)
    y -= 5 * mm
    pdf.setFont("Helvetica", 9)
    for ln in o["lines"]:
        amt = C.d(C.d(ln["qty"]) * C.d(ln["unit_price"]))
        pdf.drawString(18 * mm, y, str(ln.get("n", "")))
        pdf.drawString(26 * mm, y, str(ln["description"])[:55])
        pdf.drawRightString(132 * mm, y, f"{C.d(ln['qty']):,.2f}")
        pdf.drawRightString(165 * mm, y, f"{C.d(ln['unit_price']):,.2f}")
        pdf.drawRightString(W - 18 * mm, y, f"{amt:,.2f}")
        y -= 5 * mm
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawRightString(W - 18 * mm, y - 2 * mm, f"Total KES {C.d(o['total']):,.2f}")
    y -= 16 * mm
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawString(18 * mm, y, "Signed")
    y -= 6 * mm
    pdf.setFont("Helvetica", 8.5)
    for s in journey(t["id"])["steps"]:
        if y < 30 * mm:
            pdf.showPage()
            y = H - 20 * mm
            pdf.setFont("Helvetica", 8.5)
        pdf.drawString(18 * mm, y, f"{str(s['at'])[:16]}  {s['by'] or ''}")
        pdf.drawString(70 * mm, y, str(s["step"])[:80])
        y -= 4.6 * mm
    pdf.setFont("Helvetica-Oblique", 7)
    pdf.drawString(18 * mm, 15 * mm, f"Trail {t['trail_check'].get('last_hash', '')} — verify at Procurement → {t['tender_no']}")
    pdf.save()
    doc = dms.add(buf.getvalue(), f"{o['po_no']}.pdf", "PROC_LPO", by, title=f"{kind} {o['po_no']} (signed): {o['supplier_name']}",
                  links=[("TENDER", t["tender_no"])], doc_date=o["order_date"])
    return {"po_no": o["po_no"], "doc_id": doc["id"], "doc_no": doc["doc_no"]}
