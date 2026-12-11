"""/api/procurement (module procurement): the plan, methods, prequalification, tenders from requisition to order, contracts,
AGPO and the exports for e-GP and PPRA. Members of a committee declare and score from here too (their right is checked as
committee membership, not as the procurement right)."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from . import common as C
from . import contracts as K
from . import feed  # noqa: F401
from . import plan as PL
from . import reports as RP
from . import suppliers as PQ
from . import tenders as T

router = APIRouter(prefix="/api/procurement", tags=["procurement"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _need(u: dict, action: str):
    if action not in ((u.get("rights") or {}).get("procurement") or []):
        raise HTTPException(403, f"This needs the procurement {action} right")


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _csv(raw: bytes, name: str) -> Response:
    return Response(raw, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("")
def overview(fy: int = 0):
    fy = fy or PL.current_fy()
    return plain({**RP.overview(fy), "methods": PL.methods(), "settings": C.settings(), "categories": C.CATEGORIES, "agpo_groups": C.AGPO})


@router.put("/settings")
def settings(req: Request, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return C.save_settings(body, u)


@router.put("/methods/{code}")
def method(req: Request, code: str, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return plain(PL.save_method(code.upper(), body, u))


@router.get("/methods/for")
def method_for(value: float):
    return plain(PL.method_for(value))


# ------------------------------------------------------------------------------------------------ plan
@router.get("/plan/{fy}")
def plan(fy: int):
    return plain(PL.get(fy))


@router.post("/plan/{fy}/lines")
def plan_line(req: Request, fy: int, body: dict = Body(...)):
    return plain(PL.add_line(fy, body, _me(req)))


@router.post("/plan/lines/{lid}/drop")
def plan_drop(req: Request, lid: int, body: dict = Body(...)):
    return plain(PL.drop_line(lid, _me(req), body.get("reason") or ""))


@router.post("/plan/{fy}/submit")
def plan_submit(req: Request, fy: int):
    return plain(PL.submit(fy, _me(req)))


@router.post("/plan/{fy}/approve")
def plan_approve(req: Request, fy: int, body: dict = Body(default={})):
    return plain(PL.approve(fy, _me(req), body.get("note")))


@router.get("/plan/{fy}/export.csv")
def plan_csv(fy: int):
    return _csv(PL.export_csv(fy), f"procurement-plan-{fy}.csv")


# ------------------------------------------------------------------------------------------------ suppliers
@router.get("/prequal")
def prequal(fy: int = 0, status: str = "", category: str = "", q: str = ""):
    return plain(PQ.listing(fy or PL.current_fy(), status.upper(), category.upper(), q))


@router.post("/prequal")
def prequal_apply(req: Request, body: dict = Body(...)):
    return plain(PQ.apply(body, _me(req)))


@router.post("/prequal/{pid}/approve")
def prequal_approve(req: Request, pid: int, body: dict = Body(default={})):
    return plain(PQ.decide(pid, True, _me(req), body.get("note")))


@router.post("/prequal/{pid}/reject")
def prequal_reject(req: Request, pid: int, body: dict = Body(default={})):
    return plain(PQ.decide(pid, False, _me(req), body.get("note")))


@router.get("/qualified")
def qualified(category: str, fy: int = 0, agpo: str = ""):
    return plain(PQ.qualified(fy or PL.current_fy(), category.upper(), agpo.upper() or None))


# ------------------------------------------------------------------------------------------------ tenders
@router.get("/tenders")
def tenders(status: str = "", fy: int = 0, q: str = ""):
    return plain(T.listing(status.upper(), fy or None, q))


@router.post("/tenders")
def tender_new(req: Request, body: dict = Body(...)):
    return plain(T.create(body, _me(req)))


@router.get("/tenders/{tid}")
def tender(tid: int):
    t = T.get(tid)
    t["results"] = T.results(t) if t["status"] in ("CLOSED", "EVALUATED", "OPINION", "AWARDED", "CONTRACTED") else None
    return plain(t)


@router.get("/tenders/{tid}/journey")
def journey(tid: int):
    return plain(T.journey(tid))


@router.post("/tenders/{tid}/criteria")
def criteria(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.set_criteria(tid, body.get("criteria") or [], _me(req)))


@router.post("/tenders/{tid}/invite")
def invite(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.invite(tid, body.get("supplier_ids") or [], _me(req)))


@router.post("/tenders/{tid}/publish")
def publish(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.publish(tid, body, _me(req)))


@router.post("/tenders/{tid}/notes")
def note(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.note(tid, body, _me(req)))


@router.post("/tenders/{tid}/bids")
def bid(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.receive_bid(tid, body, _me(req)))


@router.post("/tenders/{tid}/committee")
def committee(req: Request, tid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")                                    # the accounting officer appoints
    return plain(T.appoint(tid, body.get("kind") or "", body.get("members") or [], u))


@router.post("/tenders/{tid}/open")
def open_bids(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.open_bids(tid, body, _me(req)))


@router.get("/my-committees")
def my_committees(req: Request):
    """The tenders whose committees I sit on: to declare, score and sign — for any member of staff appointed."""
    u = _me(req)
    from .. import db
    out = []
    for r in db.fetch_all("""SELECT DISTINCT t.id FROM proc_committee c JOIN proc_tenders t ON t.id=c.tender_id
                             WHERE lower(c.username)=lower(%s) AND t.status IN ('PUBLISHED','CLOSED','EVALUATED') ORDER BY t.id DESC""", (u["username"],)):
        t = T.get(r["id"])
        mine = [c for c in t["committee"] if c["username"].lower() == u["username"].lower()]
        out.append({k: t[k] for k in ("id", "tender_no", "title", "status", "closing_at", "criteria", "declarations", "method", "tech_pass")}
                   | {"roles": mine, "bids": [{k: b[k] for k in ("id", "bid_no", "name", "amount", "late")} for b in t["bids"]] if t["status"] != "PUBLISHED" else [],
                      "my_scores": [s for s in t["scores"] if s["username"].lower() == u["username"].lower()],
                      "results": T.results(t) if t["status"] == "CLOSED" else None})
    return plain(out)


@router.post("/tenders/{tid}/declare")
def declare(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.declare(tid, body, _me(req)))


@router.post("/tenders/{tid}/scores")
def score(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.score(tid, body, _me(req)))


@router.post("/tenders/{tid}/evaluate")
def evaluate(req: Request, tid: int, body: dict = Body(default={})):
    return plain(T.evaluate(tid, _me(req), body.get("note")))


@router.post("/tenders/{tid}/opinion")
def opinion(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.opinion(tid, body, _me(req)))


@router.post("/tenders/{tid}/approve")
def award(req: Request, tid: int, body: dict = Body(default={})):
    return plain(T.award(tid, _me(req), body.get("note")))


@router.post("/tenders/{tid}/order")
def order(req: Request, tid: int, body: dict = Body(default={})):
    return plain(T.order(tid, _me(req), body))


@router.post("/tenders/{tid}/lpo")
def lpo(req: Request, tid: int):
    return plain(T.lpo_pdf(tid, _me(req)))


@router.post("/tenders/{tid}/cancel")
def cancel(req: Request, tid: int, body: dict = Body(...)):
    return plain(T.cancel(tid, body.get("reason") or "", _me(req)))


# ------------------------------------------------------------------------------------------------ contracts
@router.get("/contracts")
def contracts(status: str = "", q: str = ""):
    return plain(K.listing(status.upper(), q))


@router.post("/contracts")
def contract_new(req: Request, body: dict = Body(...)):
    return plain(K.create(body, _me(req)))


@router.get("/contracts/{cid}")
def contract(cid: str):
    return plain(K.get(cid))


@router.post("/contracts/{cid}/milestones/{n}/done")
def milestone(req: Request, cid: str, n: int):
    return plain(K.milestone_done(cid, n, _me(req)))


@router.post("/contracts/{cid}/variations")
def vary(req: Request, cid: str, body: dict = Body(...)):
    return plain(K.vary(cid, body, _me(req)))


@router.post("/variations/{var_no}/approve")
def var_approve(req: Request, var_no: str, body: dict = Body(default={})):
    return plain(K.decide_variation(var_no, True, _me(req), body.get("note")))


@router.post("/variations/{var_no}/reject")
def var_reject(req: Request, var_no: str, body: dict = Body(default={})):
    return plain(K.decide_variation(var_no, False, _me(req), body.get("note")))


@router.post("/contracts/{cid}/close")
def contract_close(req: Request, cid: str, body: dict = Body(...)):
    return plain(K.close(cid, body.get("status") or "", body.get("reason") or "", _me(req)))


# ------------------------------------------------------------------------------------------------ reports and exports
@router.get("/agpo/{fy}")
def agpo(fy: int):
    return plain(RP.agpo(fy))


@router.get("/export/awards/{fy}.csv")
def awards_csv(fy: int):
    return _csv(RP.awards_csv(fy), f"awards-{fy}.csv")


@router.get("/export/contracts.csv")
def contracts_csv():
    return _csv(RP.contracts_csv(), "contracts.csv")


@router.get("/trail/{subject:path}")
def trail(subject: str):
    return plain({"steps": C.trail(subject), "check": C.verify(subject)})
