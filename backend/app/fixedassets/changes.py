"""Changes in value that need a second person (asked by one, approved by another):

  revaluation   (approval fa_revaluation) to fair value at a date, by a named valuer; accumulated depreciation and impairment are
                eliminated against cost, so cost becomes the revalued amount. An increase first reverses losses this asset took to
                surplus or deficit before, the rest goes to its revaluation reserve; a decrease first uses up its reserve, the rest
                is a loss. Depreciation then spreads the new amount over the life left (or a new remaining life).
  impairment    (approval fa_impairment) the carrying amount above the recoverable amount: against the asset's reserve first,
                the rest a loss; a reversal never goes past the impairment taken.
  disposal      (approval fa_disposal) sale, auction, trade-in, scrap, write-off, loss or donation: depreciation for the months not
                yet charged (and the month it leaves, by the convention), then cost and accumulated depreciation are cleared,
                proceeds banked (a cash book receipt), the gain or loss posted and the reserve moved to accumulated surplus.
                A work made of components is disposed of component by component.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..cash import accounts as CA
from ..cash import book as CB
from ..gl import posting as P
from . import common as C
from . import depreciation as DEP
from . import register as RG

KIND_APPROVAL = {"REVALUE": "fa_revaluation", "IMPAIR": "fa_impairment", "DISPOSE": "fa_disposal"}


def get(rid) -> dict:
    r = db.fetch_one("""SELECT r.*, a.asset_no, a.name asset_name FROM fa_requests r JOIN fa_assets a ON a.id=r.asset_id
                        WHERE """ + ("r.id=%s" if str(rid).isdigit() else "r.req_no=%s"), (int(rid) if str(rid).isdigit() else rid,))
    if not r:
        raise HTTPException(404, "No such request")
    return r


def listing(status: str = "SUBMITTED") -> list[dict]:
    return db.fetch_all("""SELECT r.*, a.asset_no, a.name asset_name FROM fa_requests r JOIN fa_assets a ON a.id=r.asset_id
                           WHERE (%s = '' OR r.status=%s) ORDER BY r.id DESC LIMIT 500""", (status, status))


def _members(a: dict) -> list[dict]:
    if a["is_group"]:
        return db.fetch_all("""SELECT a.*, c.cost_account, c.accdep_account, c.expense_account FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code
                               WHERE a.parent_id=%s AND a.status='ACTIVE' ORDER BY a.asset_no""", (a["id"],))
    return [a]


def preview(kind: str, ref, body: dict) -> dict:
    """What the change would do, in figures, before anybody asks for it."""
    a = RG.get(ref)
    kind = kind.upper()
    on = C.as_date(body.get("on"), date.today())
    if kind == "DISPOSE":
        out, tot = [], {"cost": Decimal(0), "accdep": Decimal(0), "final_dep": Decimal(0), "reserve": Decimal(0)}
        for m in _members(a):
            v = RG.value(m["id"], on)
            fin = sum((s["amount"] for s in DEP.schedule(m, v, C.month1(on), leaving_on=on)), Decimal(0))
            out.append({"asset_no": m["asset_no"], "cost": v["cost"], "accdep": v["accdep"] + v["impairment"], "final_dep": fin,
                        "carrying": v["carrying"] - fin, "reserve": v["reserve"]})
            for k, x in (("cost", v["cost"]), ("accdep", v["accdep"] + v["impairment"]), ("final_dep", fin), ("reserve", v["reserve"])):
                tot[k] += x
        proceeds = C.d(body.get("proceeds") or 0)
        carrying = tot["cost"] - tot["accdep"] - tot["final_dep"]
        return {"components": out, **tot, "carrying": carrying, "proceeds": proceeds, "gain": proceeds - carrying}
    v = RG.value(a["id"], on)
    if kind == "REVALUE":
        fv = C.d(body.get("fair_value"))
        diff = fv - v["carrying"]
        if diff >= 0:
            pl = -min(diff, max(v["pl"], Decimal(0)))                    # reversal of earlier losses (a gain)
            res = diff + pl
        else:
            use = min(-diff, max(v["reserve"], Decimal(0)))
            res, pl = -use, -diff - use
        return {"carrying": v["carrying"], "fair_value": fv, "change": diff, "to_reserve": res, "to_surplus_deficit": -pl, "pl": pl,
                "cost_change": fv - v["cost"], "eliminated": v["accdep"] + v["impairment"]}
    if kind == "IMPAIR":
        rec = C.d(body.get("recoverable"))
        if rec < v["carrying"]:
            loss = v["carrying"] - rec
            use = min(loss, max(v["reserve"], Decimal(0)))
            return {"carrying": v["carrying"], "recoverable": rec, "impairment": loss, "from_reserve": use, "pl": loss - use}
        back = min(rec - v["carrying"], v["impairment"])
        return {"carrying": v["carrying"], "recoverable": rec, "impairment": -back, "from_reserve": Decimal(0), "pl": -back}
    raise HTTPException(400, "Kind: REVALUE, IMPAIR or DISPOSE")


def request(kind: str, ref, body: dict, by) -> dict:
    by = C.user(by)
    kind = kind.upper()
    a = RG.get(ref)
    if a["status"] != "ACTIVE":
        raise HTTPException(409, f"{a['asset_no']} is {a['status'].lower()}")
    if kind not in KIND_APPROVAL:
        raise HTTPException(400, "Kind: REVALUE, IMPAIR or DISPOSE")
    on = C.as_date(body.get("on"), date.today())
    if on > date.today():
        raise HTTPException(400, "Not a date in the future")
    if kind == "REVALUE":
        if a["is_group"]:
            raise HTTPException(400, "Revalue the components one by one")
        if C.d(body.get("fair_value")) < 0 or body.get("fair_value") in (None, ""):
            raise HTTPException(400, "The fair value")
        if not str(body.get("valuer") or "").strip():
            raise HTTPException(400, "Who valued it (the valuer and the valuation report)")
    elif kind == "IMPAIR":
        if a["is_group"]:
            raise HTTPException(400, "Impair the components one by one")
        if body.get("recoverable") in (None, "") or not str(body.get("reason") or "").strip():
            raise HTTPException(400, "The recoverable amount and the reason (the indication of impairment)")
    else:
        how = (body.get("how") or "").upper()
        if how not in C.DISPOSALS:
            raise HTTPException(400, f"How: {', '.join(C.DISPOSALS)}")
        if C.d(body.get("proceeds") or 0) > 0 and not body.get("cash_account"):
            raise HTTPException(400, "Proceeds: choose the account they were banked into")
        if not str(body.get("reason") or "").strip():
            raise HTTPException(400, "The reason and the board of survey / disposal committee reference")
        body["how"] = how
    for m in _members(a):
        if kind != "DISPOSE":
            DEP.through_check(m, on)
        else:
            dt = RG.value(m["id"])["dep_through"]
            if dt and dt > C.month1(on):
                raise HTTPException(409, f"{m['asset_no']} is depreciated to {dt:%B %Y}, after {on}: reverse the later run(s) or date the disposal later")
    pv = preview(kind, ref, {**body, "on": str(on)})
    body = {**body, "on": str(on), "preview": pv}
    if db.fetch_one("SELECT 1 FROM fa_requests WHERE asset_id=%s AND status='SUBMITTED'", (a["id"],)):
        raise HTTPException(409, f"{a['asset_no']} already has a change waiting for approval")
    r = db.fetch_one("""INSERT INTO fa_requests (req_no, kind, asset_id, body, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                     (C.number({"REVALUE": "REV", "IMPAIR": "IMP", "DISPOSE": "DSP"}[kind]), kind, a["id"], json.dumps(body, default=str), by))
    return get(r["id"])


def reject(rid, by, note: str) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(r["created_by"], by, "asked for it", KIND_APPROVAL[r["kind"]], r["req_no"])
    db.execute("UPDATE fa_requests SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), r["id"]))
    return get(r["id"])


def cancel(rid, by) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    if not S.same_person(r["created_by"], by):
        raise HTTPException(403, "Only the person who asked cancels it")
    db.execute("UPDATE fa_requests SET status='CANCELLED', decided_by=%s, decided_at=now() WHERE id=%s", (by, r["id"]))
    S.reset(KIND_APPROVAL[r["kind"]], r["req_no"], by, "cancelled")
    return get(r["id"])


def approve(rid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, f"The request is {r['status'].lower()}")
    body = r["body"]
    amount = abs(Decimal(str((body.get("preview") or {}).get("carrying") or 0)))

    def do():
        fn = {"REVALUE": _revalue, "IMPAIR": _impair, "DISPOSE": _dispose}[r["kind"]]
        out = fn(r, by)
        db.execute("UPDATE fa_requests SET status='DONE', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, r["id"]))
        return {**get(r["id"]), "result": out}
    return S.gated(KIND_APPROVAL[r["kind"]], r["req_no"], by, do, note, maker=r["created_by"], what="asked for it", amount=amount)


def _revalue(r: dict, by: str) -> dict:
    a = RG.get(r["asset_id"])
    body = r["body"]
    on = C.as_date(body["on"])
    DEP.through_check(a, on)
    pv = preview("REVALUE", a["id"], body)
    v = RG.value(a["id"], on)
    cost_ch, elim = pv["cost_change"], pv["eliminated"]
    lines = []
    if cost_ch:
        lines.append({"account_no": a["cost_account"], "debit": max(cost_ch, 0), "credit": max(-cost_ch, 0), "memo": f"{r['req_no']} revalued cost"})
    if elim:
        lines.append({"account_no": a["accdep_account"], "debit": elim, "credit": 0, "memo": f"{r['req_no']} accumulated depreciation eliminated"})
    if pv["to_reserve"]:
        x = pv["to_reserve"]
        lines.append({"account_no": C.setting("reserve_account"), "debit": max(-x, 0), "credit": max(x, 0), "memo": f"{r['req_no']} {a['asset_no']}"})
    if pv["pl"]:
        x = pv["pl"]
        lines.append({"account_no": C.setting("impairment_account"), "debit": max(x, 0), "credit": max(-x, 0), "department": a["department"],
                      "scheme": a["scheme"], "zone": a["zone"], "project": a["project"], "fund": a["fund"], "memo": f"{r['req_no']} {a['asset_no']}"})
    p = P.post_event(C.SOURCE, r["req_no"], 1, "FA_REVALUATION", on, lines, by, description=f"Revaluation of {a['asset_no']} {a['name']} by {body['valuer']}"[:300],
                     posting_date=on) if lines else {"id": None}
    with db.connect() as c:
        RG.event(c, a["id"], "REVALUE", on, by, cost=cost_ch, accdep=-v["accdep"], impairment=-v["impairment"], reserve=pv["to_reserve"],
                 detail={"fair_value": pv["fair_value"], "valuer": body["valuer"], "pl": pv["pl"], "request": r["req_no"]}, posting_id=p["id"])
        if body.get("remaining_life_months"):
            c.execute("UPDATE fa_assets SET life_months=%s WHERE id=%s", (int(Decimal(str(v["months"]))) + int(body["remaining_life_months"]), a["id"]))
    return {"posting_id": p["id"], **pv}


def _impair(r: dict, by: str) -> dict:
    a = RG.get(r["asset_id"])
    body = r["body"]
    on = C.as_date(body["on"])
    DEP.through_check(a, on)
    pv = preview("IMPAIR", a["id"], body)
    imp = pv["impairment"]
    if not imp:
        raise HTTPException(409, "Nothing to impair or reverse at that recoverable amount")
    dims = {k: a[k] for k in ("department", "scheme", "zone", "project", "fund")}
    if imp > 0:
        lines = [{"account_no": a["accdep_account"], "debit": 0, "credit": imp, "memo": f"{r['req_no']} impairment"}]
        if pv["from_reserve"]:
            lines.append({"account_no": C.setting("reserve_account"), "debit": pv["from_reserve"], "credit": 0, "memo": f"{r['req_no']} {a['asset_no']}"})
        if pv["pl"]:
            lines.append({"account_no": C.setting("impairment_account"), "debit": pv["pl"], "credit": 0, **dims, "memo": f"{r['req_no']} {a['asset_no']}"})
    else:
        lines = [{"account_no": a["accdep_account"], "debit": -imp, "credit": 0, "memo": f"{r['req_no']} impairment reversed"},
                 {"account_no": C.setting("impairment_account"), "debit": 0, "credit": -imp, **dims, "memo": f"{r['req_no']} {a['asset_no']}"}]
    p = P.post_event(C.SOURCE, r["req_no"], 1, "FA_IMPAIRMENT", on, lines, by, description=f"Impairment of {a['asset_no']} {a['name']}: {body['reason']}"[:300],
                     posting_date=on)
    with db.connect() as c:
        RG.event(c, a["id"], "IMPAIR" if imp > 0 else "IMPAIR_REVERSE", on, by, impairment=imp, reserve=-pv["from_reserve"],
                 detail={"recoverable": pv["recoverable"], "reason": body["reason"], "pl": pv["pl"], "request": r["req_no"]}, posting_id=p["id"])
    return {"posting_id": p["id"], **pv}


def _dispose(r: dict, by: str) -> dict:
    a = RG.get(r["asset_id"])
    body = r["body"]
    on = C.as_date(body["on"])
    members = _members(a)
    proceeds = C.d(body.get("proceeds") or 0)
    cash = CA.get(int(body["cash_account"])) if proceeds > 0 else None
    lines, rows = [], []
    tot_cost = tot_acc = tot_res = Decimal(0)
    for m in members:
        v = RG.value(m["id"], on)
        sch = DEP.schedule(m, v, C.month1(on), leaving_on=on)
        fin = sum((s["amount"] for s in sch), Decimal(0))
        dims = {k: m[k] for k in ("department", "scheme", "zone", "project", "fund")}
        if fin:
            lines.append({"account_no": m["expense_account"], "debit": fin, "credit": 0, **dims, "memo": f"{r['req_no']} depreciation to disposal"})
            lines.append({"account_no": m["accdep_account"], "debit": 0, "credit": fin, "memo": f"{r['req_no']} depreciation to disposal"})
        acc = v["accdep"] + v["impairment"] + fin
        if acc:
            lines.append({"account_no": m["accdep_account"], "debit": acc, "credit": 0, "memo": f"{r['req_no']} {m['asset_no']} cleared"})
        if v["cost"]:
            lines.append({"account_no": m["cost_account"], "debit": 0, "credit": v["cost"], "memo": f"{r['req_no']} {m['asset_no']} cleared"})
        if v["reserve"]:
            lines.append({"account_no": C.setting("reserve_account"), "debit": v["reserve"], "credit": 0, "memo": f"{r['req_no']} reserve realised"})
            lines.append({"account_no": C.setting("surplus_account"), "debit": 0, "credit": v["reserve"], "memo": f"{r['req_no']} reserve realised"})
        rows.append((m, v, fin, sum((s["fraction"] for s in sch), Decimal(0))))
        tot_cost += v["cost"]
        tot_acc += acc
        tot_res += v["reserve"]
    carrying = tot_cost - tot_acc
    gain = proceeds - carrying
    if proceeds:
        lines.append({"account_no": cash["gl_account_no"], "debit": proceeds, "credit": 0, "memo": f"{r['req_no']} proceeds"})
    if gain > 0:
        lines.append({"account_no": C.setting("gain_account"), "debit": 0, "credit": gain, "department": a["department"], "memo": f"{r['req_no']} gain on disposal"})
    elif gain < 0:
        lines.append({"account_no": C.setting("loss_account"), "debit": -gain, "credit": 0, "department": a["department"], "memo": f"{r['req_no']} loss on disposal"})
    how = C.DISPOSALS[body["how"]]
    p = P.post_event(C.SOURCE, r["req_no"], 1, "FA_DISPOSAL", on, lines, by, description=f"{how}: {a['asset_no']} {a['name']}"[:300], posting_date=on)
    if proceeds:
        CB.insert(cash["id"], on, proceeds, "OTHER_IN", "FIXEDASSETS", r["req_no"], by, ref=body.get("receipt_ref") or r["req_no"],
                  description=f"{how}: {a['asset_no']} {a['name']}"[:200], counterparty=body.get("buyer"), gl_account_no=C.setting("gain_account"), posting_id=p["id"])
    status = "WRITTEN_OFF" if body["how"] in ("WRITE_OFF", "LOSS", "SCRAP") else "DISPOSED"
    with db.connect() as c:
        for m, v, fin, fr in rows:
            if fin:
                RG.event(c, m["id"], "DEPRECIATE", on, by, accdep=fin, months=fr, detail={"to_disposal": r["req_no"]}, posting_id=p["id"])
            RG.event(c, m["id"], "DISPOSE", on, by, cost=-v["cost"], accdep=-(v["accdep"] + fin), impairment=-v["impairment"], reserve=-v["reserve"],
                     detail={"how": body["how"], "request": r["req_no"], "proceeds": proceeds if m is members[0] else 0, "buyer": body.get("buyer")}, posting_id=p["id"])
            c.execute("UPDATE fa_assets SET status=%s, disposed_on=%s WHERE id=%s", (status, on, m["id"]))
        if a["is_group"]:
            c.execute("UPDATE fa_assets SET status=%s, disposed_on=%s WHERE id=%s", (status, on, a["id"]))
    return {"posting_id": p["id"], "cost": tot_cost, "accumulated": tot_acc, "carrying": carrying, "proceeds": proceeds, "gain": gain, "reserve_realised": tot_res}
