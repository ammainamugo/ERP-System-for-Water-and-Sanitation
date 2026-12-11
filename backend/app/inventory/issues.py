"""Requests, issues at cost, returns and transfers between stores.

  Request   anyone asks the store for materials for a job, a repair, a project, an asset or a department (on the phone too).
  Issue     the storekeeper (never the person who asked) issues by scanning: each line leaves at cost under the method in force —
            Dr the job / repair / project (capital work in progress, by project) / asset maintenance / department, Cr inventory — and the
            job's cost is there at once. Meters leave by serial.
  Return    what comes back from an issue goes in at the cost it went out at, the posting turned round.
  Transfer  sent from one store (out at cost, in transit) and received by another person at the other store, keeping each
            receipt layer's cost and date. No posting: both stores are on the same inventory account; in transit counts in the tie-out.
"""
from __future__ import annotations

import json
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..cis import ops as CO
from ..gl import coa
from . import common as C
from . import ledger as L


def _account(kind: str, item: dict | None = None) -> str:
    if kind in ("WORK", "DEPT") and item and item.get("issue_account"):
        return item["issue_account"]
    return C.setting({"JOB": "job_account", "WORK": "work_account", "ASSET": "work_account", "DEPT": "dept_account", "PROJECT": "project_account"}[kind])


def check_target(kind: str, target: str, department: str | None = None) -> tuple[str, dict]:
    """The job / project / asset / department must exist. Returns (the canonical reference, GL dimensions for the posting)."""
    kind, t = (kind or "").upper(), (target or "").strip()
    if kind not in C.TARGETS:
        raise HTTPException(400, f"Issue to: {', '.join(C.TARGETS)}")
    if not t:
        raise HTTPException(400, f"Say which {C.TARGETS[kind].lower()}")
    dims = {"department": department or None}
    if kind == "JOB":
        j = CO.job_by_no(t)
        if not j:
            raise HTTPException(404, f"No meter job {t}")
        if j["status"] in ("CANCELLED", "REJECTED"):
            raise HTTPException(409, f"{j['job_no']} is {j['status'].lower()}")
        return j["job_no"], dims
    if kind == "PROJECT":
        vals = {v["code"].upper(): v for dm in coa.dimensions() if dm["code"] == "project" for v in dm["values"]}
        v = vals.get(t.upper())
        if not v:
            raise HTTPException(404, f"{t} is not on the list of projects (General ledger → dimensions)")
        return v["code"].upper(), {**dims, "project": v["code"]}
    if kind == "ASSET":
        from ..fixedassets import register as RG
        return RG.get(t)["asset_no"].upper(), dims
    if kind == "DEPT":
        if not department and not t:
            raise HTTPException(400, "Say which department")
        return t.upper(), {"department": department or t}
    return t.upper()[:60], dims


# ------------------------------------------------------------------------------------------------ requests
def create_request(body: dict, by) -> dict:
    by = C.user(by)
    st = C.store(body.get("store") or C.setting("default_store"))
    kind = (body.get("target_kind") or "JOB").upper()
    target, _ = check_target(kind, body.get("target"), body.get("department"))
    lines = []
    for l in body.get("lines") or []:
        qty = C.q(l.get("qty"))
        if qty <= 0:
            continue
        m = C.item(l.get("code"))
        if not m["active"]:
            raise HTTPException(400, f"{m['code']} is no longer stocked")
        lines.append({"code": m["code"], "name": m["name"], "unit": m["unit"], "qty": float(qty), "issued": 0.0, "returned": 0.0})
    if not lines:
        raise HTTPException(400, "Add what you need and how many")
    with db.connect() as c:
        no = C.number("MRQ", c)
        rid = c.execute("""INSERT INTO inv_requests (req_no, store, target_kind, target, department, purpose, lines, requested_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, st["code"], kind, target, body.get("department") or None, (body.get("purpose") or "").strip()[:300] or None,
                         json.dumps(lines), by)).fetchone()[0]
    return get_request(rid)


def get_request(rid) -> dict:
    r = db.fetch_one("SELECT * FROM inv_requests WHERE " + ("id=%s" if str(rid).isdigit() else "req_no=%s"), (int(rid) if str(rid).isdigit() else rid,))
    if not r:
        raise HTTPException(404, "No such request")
    stock = {x["code"]: x for x in L.balances(r["store"])}
    for l in r["lines"]:
        b = stock.get(l["code"])
        l["in_store"] = float(b["qty"]) if b else 0.0
        l["unit_cost"] = float(b["unit_cost"]) if b and b["unit_cost"] is not None else None
        l["serialised"] = bool(C.item(l["code"])["serialised"])
    r["cost"] = L.job_cost(r["target_kind"], r["target"]) if r["status"] == "ISSUED" else None
    r["moves"] = L.moves(doc=r["doc_no"]) if r["doc_no"] else []
    return r


def requests(status: str = "", store: str = "", mine: str = "", target: str = "") -> list[dict]:
    w, a = ["TRUE"], []
    if status:
        w.append("status=%s"); a.append(status.upper())
    if store:
        w.append("store=%s"); a.append(store.upper())
    if mine:
        w.append("lower(requested_by)=lower(%s)"); a.append(mine)
    if target:
        w.append("target=%s"); a.append(target.upper())
    return db.fetch_all(f"SELECT * FROM inv_requests WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT 300", a)


def cancel_request(rid, by, reason: str) -> dict:
    by = C.user(by)
    r = get_request(rid)
    if r["status"] != "REQUESTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    db.execute("UPDATE inv_requests SET status='CANCELLED', purpose=coalesce(purpose || ' — ', '') || %s WHERE id=%s",
               (f"cancelled by {by}: {reason or 'no reason given'}"[:200], r["id"]))
    return get_request(r["id"])


# ------------------------------------------------------------------------------------------------ issue
def book_issue(c, store: str, kind: str, target: str, dims: dict, lines: list[dict], by: str, on, issued_to: str | None,
               note: str | None = None, serials_done: bool = False) -> dict:
    """Inside the caller's transaction: every line out at cost, meters by serial, one posting. Returns {doc_no, value, lines}."""
    L.guard_store(c, store)
    doc = C.number("ISS", c, on)
    inv = C.setting("inventory_account")
    post, total, out = [], Decimal(0), []
    for l in lines:
        m = C.item(l["code"])
        qty = C.q(l["qty"])
        if qty <= 0:
            continue
        ser = [s.strip().upper() for s in (l.get("serials") or []) if s and s.strip()]
        if m["serialised"]:
            if len(ser) != qty or len(set(ser)) != len(ser):
                raise HTTPException(400, f"{m['code']} is issued by serial: scan {qty:g} serial(s)")
            for s in ser:
                x = CO.serial(s)
                if not x or (x.get("item") or "") != m["code"]:
                    raise HTTPException(400, f"{s} is not a {m['code']} in the meter register")
                if (x.get("store") or store) != store:
                    raise HTTPException(409, f"{s} is in store {x['store']}, not {store}")
                if not serials_done and x["status"] != "IN_STORE":
                    raise HTTPException(409, f"{s} is {x['status'].lower().replace('_', ' ')}")
        cost, _, method = L.take(c, store, m["code"], qty, on)
        acc = _account(kind, m)
        L.move(c, doc, "ISSUE", store, m["code"], -qty, -cost, on, by, method, target_kind=kind, target=target, account_no=acc,
               serial=",".join(ser) or None, note=note)
        if ser and not serials_done:
            CO.move_serials(ser, "ISSUED", by, ref=f"{kind}:{target}", conn=c, expect=("IN_STORE",))
        post.append({"account_no": acc, "debit": cost, "credit": 0, "memo": f"{doc} {m['code']} × {qty:g} to {kind.lower()} {target}"[:200], **dims})
        total += cost
        out.append({"code": m["code"], "qty": float(qty), "value": cost, "serials": ser})
    if not out:
        raise HTTPException(400, "Nothing to issue")
    post.append({"account_no": inv, "debit": 0, "credit": total, "memo": f"{doc} out of {store}"})
    L.post(c, doc, "STOCK_ISSUE", on, post, by, f"{doc}: stores issue to {C.TARGETS[kind].lower()} {target}" + (f" ({issued_to})" if issued_to else ""))
    return {"doc_no": doc, "value": total, "lines": out}


def issue(rid, body: dict, by) -> dict:
    """The storekeeper issues a request (the scanned lines; what is not issued stays recorded as short)."""
    by = C.user(by)
    r = get_request(rid)
    if r["status"] != "REQUESTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    if S.same_person(r["requested_by"], by):
        raise HTTPException(403, "You asked for these materials: another person (the storekeeper) issues them")
    on = C.as_date(body.get("on"), C.today())
    asked = {l["code"]: l for l in r["lines"]}
    got = body.get("lines")
    if got is None:                                         # everything as asked
        got = [{"code": l["code"], "qty": l["qty"]} for l in r["lines"]]
    for g in got:
        g["code"] = str(g.get("code") or "").upper()
        if g["code"] not in asked:
            raise HTTPException(400, f"{g['code']} was not asked for: the requester adds it to a new request")
        if C.q(g.get("qty")) > C.q(asked[g["code"]]["qty"]):
            raise HTTPException(400, f"{g['code']}: {asked[g['code']]['qty']:g} asked for, {C.q(g.get('qty')):g} is more")
    _, dims = check_target(r["target_kind"], r["target"], r["department"])
    issued_to = (body.get("issued_to") or r["requested_by"]).strip()
    with db.connect() as c:
        if c.execute("SELECT status FROM inv_requests WHERE id=%s FOR UPDATE", (r["id"],)).fetchone()[0] != "REQUESTED":
            raise HTTPException(409, "Already issued")
        res = book_issue(c, r["store"], r["target_kind"], r["target"], dims, got, by, on, issued_to, note=r["req_no"])
        done = {x["code"]: x["qty"] for x in res["lines"]}
        for l in r["lines"]:
            l["issued"] = done.get(l["code"], 0.0)
            for k in ("in_store", "unit_cost", "serialised"):
                l.pop(k, None)
        c.execute("""UPDATE inv_requests SET status='ISSUED', issued_by=%s, issued_at=now(), issued_to=%s, doc_no=%s, value=%s, lines=%s WHERE id=%s""",
                  (by, issued_to, res["doc_no"], res["value"], json.dumps(r["lines"]), r["id"]))
    if r["target_kind"] == "ASSET":
        _asset_maintenance(r["target"], res, by)
    out = get_request(r["id"])
    out["issue"] = res
    return out


def issue_now(body: dict, by) -> dict:
    """Over the counter: the request and the issue in one go, to the person collecting (who must not be the storekeeper)."""
    by = C.user(by)
    to = (body.get("issued_to") or "").strip()
    if not to:
        raise HTTPException(400, "Who is collecting the materials?")
    if S.same_person(to, by):
        raise HTTPException(403, "You cannot issue to yourself: another storekeeper issues to you")
    r = create_request({**body, "purpose": body.get("purpose") or "over the counter"}, to)
    return issue(r["id"], {"lines": body.get("lines"), "issued_to": to, "on": body.get("on")}, by)


def _asset_maintenance(asset_no: str, res: dict, by: str) -> None:
    from ..fixedassets import register as RG
    try:
        RG.record_maintenance(asset_no, {"kind": "CORRECTIVE", "ref": res["doc_no"], "cost": res["value"],
                                         "description": "Materials from the stores: " + ", ".join(f"{x['code']} × {x['qty']:g}" for x in res["lines"])},
                              by, source="STORES")
    except HTTPException:
        pass                                                # the history is a convenience; the posting already stands


# ------------------------------------------------------------------------------------------------ returns
def returnable(doc_no: str) -> list[dict]:
    rows = db.fetch_all("""SELECT i.id, i.store, i.code, -i.qty qty, -i.value value, i.target_kind, i.target, i.account_no, i.serial,
                                  coalesce((SELECT sum(r.qty) FROM inv_moves r WHERE r.issue_id=i.id), 0) back_qty,
                                  coalesce((SELECT sum(r.value) FROM inv_moves r WHERE r.issue_id=i.id), 0) back_value, m.name, m.unit
                           FROM inv_moves i JOIN cis_materials m ON m.code=i.code WHERE i.doc_no=%s AND i.kind='ISSUE' ORDER BY i.id""", (doc_no.upper(),))
    if not rows:
        raise HTTPException(404, f"No issue {doc_no}")
    return rows


def return_items(doc_no: str, body: dict, by) -> dict:
    """Materials not used come back to the store they left, at the cost they went out at."""
    by = C.user(by)
    on = C.as_date(body.get("on"), C.today())
    reason = (body.get("reason") or "").strip()
    if len(reason) < 3:
        raise HTTPException(400, "Say why the materials came back")
    src = {r["code"]: r for r in returnable(doc_no)}
    inv = C.setting("inventory_account")
    total, post, out = Decimal(0), [], []
    with db.connect() as c:
        doc = C.number("RTN", c, on)
        for l in body.get("lines") or []:
            code, qty = str(l.get("code") or "").upper(), C.q(l.get("qty"))
            if qty <= 0:
                continue
            i = src.get(code)
            if not i:
                raise HTTPException(400, f"{code} was not on {doc_no}")
            left_q, left_v = Decimal(i["qty"]) - Decimal(i["back_qty"]), Decimal(i["value"]) - Decimal(i["back_value"])
            if qty > left_q:
                raise HTTPException(400, f"{code}: {left_q:g} can still come back from {doc_no}")
            value = left_v if qty == left_q else C.d(Decimal(i["value"]) * qty / Decimal(i["qty"]))
            L.guard_store(c, i["store"])
            ser = [s.strip().upper() for s in (l.get("serials") or []) if s and s.strip()]
            if C.item(code)["serialised"]:
                issued = set((i["serial"] or "").split(","))
                if len(ser) != qty or not set(ser) <= issued:
                    raise HTTPException(400, f"{code}: give the serial(s) coming back, from {', '.join(sorted(issued))}")
                CO.move_serials(ser, "IN_STORE", by, ref=doc, store=i["store"], conn=c, expect=("ISSUED", "ASSIGNED"))
            mid = L.move(c, doc, "RETURN", i["store"], code, qty, value, on, by, None, target_kind=i["target_kind"], target=i["target"],
                         account_no=i["account_no"], issue_id=i["id"], serial=",".join(ser) or None, note=reason[:200])
            meth = L.put(c, i["store"], code, qty, value, on, mid)
            c.execute("UPDATE inv_moves SET method=%s WHERE id=%s", (meth, mid))
            _, dims = check_target(i["target_kind"], i["target"])
            post.append({"account_no": i["account_no"], "debit": 0, "credit": value, "memo": f"{doc} {code} back from {i['target']}"[:200], **dims})
            total += value
            out.append({"code": code, "qty": float(qty), "value": value})
        if not out:
            raise HTTPException(400, "Enter what came back")
        post.append({"account_no": inv, "debit": total, "credit": 0, "memo": f"{doc} back into the store"})
        L.post(c, doc, "STOCK_RETURN", on, post, by, f"{doc}: returned from {doc_no} ({reason})")
    return {"doc_no": doc, "value": total, "lines": out}


# ------------------------------------------------------------------------------------------------ transfers
def send(body: dict, by) -> dict:
    by = C.user(by)
    a, b = C.store(body.get("from_store"))["code"], C.store(body.get("to_store"))["code"]
    if a == b:
        raise HTTPException(400, "Choose two different stores")
    on = C.as_date(body.get("on"), C.today())
    out, total = [], Decimal(0)
    with db.connect() as c:
        L.guard_store(c, b)
        L.guard_store(c, a)
        no = C.number("TRF", c, on)
        for l in body.get("lines") or []:
            m = C.item(l.get("code"))
            qty = C.q(l.get("qty"))
            if qty <= 0:
                continue
            ser = [s.strip().upper() for s in (l.get("serials") or []) if s and s.strip()]
            if m["serialised"]:
                if len(ser) != qty:
                    raise HTTPException(400, f"{m['code']} moves by serial: give {qty:g} serial(s)")
                for s in ser:
                    x = CO.serial(s)
                    if not x or x.get("item") != m["code"] or (x.get("store") or a) != a or x["status"] != "IN_STORE":
                        raise HTTPException(409, f"{s} is not a {m['code']} in store {a}")
            cost, slices, method = L.take(c, a, m["code"], qty, on)
            L.move(c, no, "TRANSFER_OUT", a, m["code"], -qty, -cost, on, by, method, target_kind="STORE", target=b, serial=",".join(ser) or None)
            out.append({"code": m["code"], "name": m["name"], "unit": m["unit"], "qty": float(qty), "value": float(cost), "serials": ser,
                        "slices": [[float(s["qty"]), float(s["value"])] for s in slices]})
            total += cost
        if not out:
            raise HTTPException(400, "Add what is being sent")
        tid = c.execute("""INSERT INTO inv_transfers (tr_no, from_store, to_store, lines, value, note, sent_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (no, a, b, json.dumps(out), total, (body.get("note") or "").strip() or None, by)).fetchone()[0]
    return get_transfer(tid)


def receive_transfer(tid: int, body: dict, by) -> dict:
    by = C.user(by)
    t = get_transfer(tid)
    if t["status"] != "IN_TRANSIT":
        raise HTTPException(409, "Already received")
    if S.same_person(t["sent_by"], by):
        raise HTTPException(403, "You sent it: the receiving store confirms what arrived")
    on = C.as_date(body.get("on"), C.today())
    with db.connect() as c:
        if c.execute("SELECT status FROM inv_transfers WHERE id=%s FOR UPDATE", (tid,)).fetchone()[0] != "IN_TRANSIT":
            raise HTTPException(409, "Already received")
        L.guard_store(c, t["to_store"])
        for l in t["lines"]:
            mid = L.move(c, t["tr_no"], "TRANSFER_IN", t["to_store"], l["code"], l["qty"], l["value"], on, by, None, target_kind="STORE",
                         target=t["from_store"], serial=",".join(l.get("serials") or []) or None)
            meth = L.put(c, t["to_store"], l["code"], Decimal(str(l["qty"])), Decimal(str(l["value"])), on, mid,
                         slices=[{"qty": s[0], "value": s[1]} for s in l["slices"]])
            c.execute("UPDATE inv_moves SET method=%s WHERE id=%s", (meth, mid))
            if l.get("serials"):
                CO.move_serials(l["serials"], "IN_STORE", by, ref=t["tr_no"], store=t["to_store"], conn=c)
        c.execute("UPDATE inv_transfers SET status='RECEIVED', received_by=%s, received_at=now() WHERE id=%s", (by, tid))
    return get_transfer(tid)


def get_transfer(tid: int) -> dict:
    t = db.fetch_one("SELECT * FROM inv_transfers WHERE id=%s", (tid,))
    if not t:
        raise HTTPException(404, "No such transfer")
    return t


def transfers(status: str = "") -> list[dict]:
    return db.fetch_all("SELECT * FROM inv_transfers" + (" WHERE status=%s" if status else "") + " ORDER BY id DESC LIMIT 300",
                        (status.upper(),) if status else ())
