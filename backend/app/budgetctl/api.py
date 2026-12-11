"""/api/budget: budget control (module budget) and requisitions (/api/budget/requisitions, module requisitions)."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from ..perf import periods
from . import core as C
from . import feed, requisitions as RQ, statement  # noqa: F401  (feed registers the inbox)

router = APIRouter(prefix="/api/budget", tags=["budget control"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _can(u: dict, module: str, action: str) -> bool:
    return action in ((u.get("rights") or {}).get(module) or [])


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _fy(fy: int | None) -> int:
    return fy or periods.fy_of(date.today())


# ------------------------------------------------------------------------------------------------ votes and control
@router.get("/control")
def control(fy: int | None = None, dept: str = "", q: str = ""):
    fy = _fy(fy)
    vs = C.votes(fy, dept or None, q)
    tot = {k: sum(float(v[k]) for v in vs) for k in ("budget", "actual", "committed", "available")}
    return plain({"fy": fy, "label": periods.fy_label(fy), "votes": vs, "total": tot, "settings": C.settings(),
                  "depts": sorted({v["dept"] for v in C.votes(fy) if v["dept"]}),
                  "counts": {s: sum(1 for v in vs if v["status"] == s) for s in ("OK", "WARN", "OVER")},
                  "fys": sorted({fy, *[f for f in range(fy - 2, fy + 2) if C.budget_lines(f)]})})


@router.get("/control/votes/{code}")
def vote(code: str, fy: int | None = None):
    fy = _fy(fy)
    v = C.votes(fy, codes=[code])
    if not v:
        raise HTTPException(404, "Vote not found in the approved budget")
    return plain({**v[0], "commitments": C.commitments(fy, code, ""), "events": C.events(fy, code, 100)})


@router.post("/control/check")
def check(body: dict = Body(...)):
    on = date.fromisoformat(str(body.get("date") or date.today())[:10])
    if body.get("needs"):
        return plain(C.evaluate(periods.fy_of(on), {k: v for k, v in body["needs"].items()}, on))
    return plain(C.check_lines(body.get("lines") or [], on, body.get("source") or "journal", body.get("ref") or ""))


@router.get("/control/commitments")
def commitments(fy: int | None = None, status: str = "OPEN", source: str = ""):
    return plain(C.commitments(_fy(fy), None, status.upper(), source.upper()))


@router.get("/control/events")
def events(fy: int | None = None):
    return plain(C.events(_fy(fy)))


@router.get("/control/settings")
def get_settings():
    return C.settings()


@router.put("/control/settings")
def put_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


@router.get("/control/statement")
def psasb(fy: int | None = None, to: str = ""):
    return plain(statement.build(_fy(fy), date.fromisoformat(to[:10]) if to else None))


@router.get("/control/statement.xlsx")
def psasb_xlsx(fy: int | None = None, to: str = ""):
    fy = _fy(fy)
    data = statement.xlsx(fy, date.fromisoformat(to[:10]) if to else None)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="budget-vs-actual-FY{periods.fy_label(fy).replace("/", "-")}.xlsx"'})


# ------------------------------------------------------------------------------------------------ overrides
@router.get("/overrides")
def overrides(status: str = ""):
    return plain(C.overrides(status.upper()))


@router.post("/overrides")
def override_add(req: Request, body: dict = Body(...)):
    return plain(C.override_request(body, _me(req)))


@router.post("/overrides/{oid}/approve")
def override_approve(req: Request, oid: int, body: dict = Body(default={})):
    return plain(C.override_approve(oid, _me(req), body.get("note")))


@router.post("/overrides/{oid}/reject")
def override_reject(req: Request, oid: int, body: dict = Body(...)):
    return plain(C.override_reject(oid, _me(req), body.get("note") or ""))


# ------------------------------------------------------------------------------------------------ requisitions (module requisitions)
@router.get("/requisitions")
def requisitions(req: Request, status: str = "", dept: str = "", mine: bool = False, q: str = ""):
    u = _me(req)
    return plain(RQ.listing(status.upper(), dept, u["username"] if mine else "", q))


@router.get("/requisitions/votes")
def requisition_votes(fy: int | None = None, dept: str = "", q: str = ""):
    """The votes a requisition may charge, with what is left (for the requester, who may not see the whole budget)."""
    return plain([{k: v[k] for k in ("code", "name", "grp", "dept", "budget", "available", "pct", "status")} for v in C.votes(_fy(fy), dept or None, q)])


@router.post("/requisitions/check")
def requisition_check(body: dict = Body(...)):
    fy = int(body.get("fy") or periods.fy_of(date.today()))
    need: dict = {}
    for l in body.get("lines") or []:
        if l.get("code"):
            need[l["code"]] = need.get(l["code"], 0) + float(l.get("qty") or 1) * float(l.get("unit_cost") or 0)
    return plain(C.evaluate(fy, need, date.today()) if need else [])


@router.post("/requisitions")
def requisition_add(req: Request, body: dict = Body(...)):
    return plain(RQ.save(body, _me(req)))


@router.get("/requisitions/{rid}")
def requisition(rid: str):
    return plain(RQ.by_no(rid) if not rid.isdigit() else RQ.get(int(rid)))


@router.put("/requisitions/{rid}")
def requisition_edit(req: Request, rid: int, body: dict = Body(...)):
    return plain(RQ.save(body, _me(req), rid))


@router.post("/requisitions/{rid}/submit")
def requisition_submit(req: Request, rid: int):
    return plain(RQ.submit(rid, _me(req)))


@router.post("/requisitions/{rid}/approve")
def requisition_approve(req: Request, rid: int, body: dict = Body(default={})):
    return plain(RQ.approve(rid, _me(req), body.get("note")))


@router.post("/requisitions/{rid}/reject")
def requisition_reject(req: Request, rid: int, body: dict = Body(...)):
    return plain(RQ.reject(rid, _me(req), body.get("note") or ""))


@router.post("/requisitions/{rid}/cancel")
def requisition_cancel(req: Request, rid: int, body: dict = Body(default={})):
    u = _me(req)
    return plain(RQ.cancel(rid, u, body.get("reason") or "", _can(u, "requisitions", "approve")))


@router.post("/requisitions/{rid}/override")
def requisition_override(req: Request, rid: int, body: dict = Body(...)):
    """Ask for an override for one vote of a requisition (the requester, before sending it)."""
    r = RQ.get(rid, live=True)
    row = next((x for x in r.get("budget") or [] if x["code"] == body.get("code")), None)
    if not row or row["status"] != "OVER":
        raise HTTPException(400, "That vote is not over budget on this requisition")
    return plain(C.override_request({"code": row["code"], "source": RQ.SOURCE, "source_ref": r["req_no"], "fy": r["fy"],
                                     "amount": body.get("amount") or row["over_by"], "reason": body.get("reason"), "funding": body.get("funding")}, _me(req)))
