"""/api/inventory (module inventory). /my/… is for everyone (the requisitions right): asking the store for materials on the phone,
and signing an inspection one sits on. The staff app also reaches /scan, /requests (storekeepers issue there) and /counts."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from ..cis import ops as CO
from . import common as C
from . import counts as CT
from . import feed  # noqa: F401
from . import grn as G
from . import issues as I
from . import ledger as L
from . import policy as POL
from . import reports as RP

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _d(v):
    return date.fromisoformat(str(v)[:10]) if v else None


def _pdf(raw: bytes, name: str) -> Response:
    return Response(raw, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


# ------------------------------------------------------------------------------------------------ overview, settings, catalogue
@router.get("")
def overview():
    return plain({**RP.overview(), "methods": C.METHODS, "targets": C.TARGETS})


@router.get("/settings")
def settings():
    return C.settings()


@router.put("/settings")
def save_settings(req: Request, body: dict = Body(...)):
    return C.save_settings(body, _me(req))


@router.get("/stores")
def stores():
    return plain(RP.stores())


@router.post("/stores")
def save_store(req: Request, body: dict = Body(...)):
    return plain(RP.save_store(body, _me(req)))


@router.get("/items")
def items(q: str = "", category: str = "", active: bool = False):
    return plain(RP.items(q, category, active))


@router.post("/items")
def save_item(req: Request, body: dict = Body(...)):
    return plain(RP.save_item(body, _me(req)))


@router.get("/balances")
def balances(store: str = "", q: str = "", stock: bool = False):
    return plain(L.balances(store, q, stock))


@router.get("/moves")
def moves(store: str = "", code: str = "", kind: str = "", doc: str = "", target: str = "", since: str = "", until: str = "", limit: int = 500):
    return plain(L.moves(store, code, kind, doc, target, since, until, limit))


@router.get("/tie-out")
def tie_out():
    return plain(L.tie_out())


@router.get("/scan/{code}")
def scan(code: str, store: str = ""):
    return plain(RP.scan(code, store))


@router.post("/take-on")
def take_on(req: Request, body: dict = Body(...)):
    if body.get("lines"):
        return plain(L.receive_direct(body, _me(req), kind="TAKE_ON"))
    return plain(L.take_on_legacy(body.get("store"), body.get("codes"), _me(req)))


@router.post("/receipts")
def receipt(req: Request, body: dict = Body(...)):
    return plain(L.receive_direct(body, _me(req)))


# ------------------------------------------------------------------------------------------------ receiving
@router.get("/receiving/due")
def due():
    return plain(G.due())


@router.get("/inspections")
def inspections(status: str = ""):
    return plain(G.listing(status))


@router.post("/inspections")
def new_inspection(req: Request, body: dict = Body(...)):
    return plain(G.create(body, _me(req)))


@router.get("/inspections/{iid}")
def inspection(iid: str):
    return plain(G.get(iid))


@router.post("/inspections/{iid}/sign")
def sign(iid: str, req: Request, body: dict = Body(...)):
    return plain(G.sign(iid, body, _me(req)))


@router.post("/inspections/{iid}/cancel")
def cancel_inspection(iid: str, req: Request, body: dict = Body(...)):
    return plain(G.cancel(iid, _me(req), body.get("reason")))


@router.get("/inspections/{iid}/certificate.pdf")
def certificate(iid: str):
    return _pdf(G.certificate_pdf(iid), f"inspection_{iid}.pdf")


# ------------------------------------------------------------------------------------------------ requests, issues, returns
@router.get("/requests")
def requests(status: str = "", store: str = "", target: str = ""):
    return plain(I.requests(status, store, target=target))


@router.post("/requests")
def new_request(req: Request, body: dict = Body(...)):
    return plain(I.create_request(body, _me(req)))


@router.get("/requests/{rid}")
def request(rid: str):
    return plain(I.get_request(rid))


@router.post("/requests/{rid}/issue")
def issue(rid: str, req: Request, body: dict = Body(default={})):
    return plain(I.issue(rid, body, _me(req)))


@router.post("/requests/{rid}/cancel")
def cancel_request(rid: str, req: Request, body: dict = Body(...)):
    return plain(I.cancel_request(rid, _me(req), body.get("reason")))


@router.post("/issue-now")
def issue_now(req: Request, body: dict = Body(...)):
    return plain(I.issue_now(body, _me(req)))


@router.get("/issues/{doc}")
def returnable(doc: str):
    return plain(I.returnable(doc))


@router.post("/issues/{doc}/returns")
def give_back(doc: str, req: Request, body: dict = Body(...)):
    return plain(I.return_items(doc, body, _me(req)))


@router.get("/costs")
def costs(kind: str, ref: str):
    return plain(L.job_cost(kind, ref))


# ------------------------------------------------------------------------------------------------ transfers
@router.get("/transfers")
def transfers(status: str = ""):
    return plain(I.transfers(status))


@router.post("/transfers")
def send(req: Request, body: dict = Body(...)):
    return plain(I.send(body, _me(req)))


@router.post("/transfers/{tid}/receive")
def receive_transfer(tid: int, req: Request, body: dict = Body(default={})):
    return plain(I.receive_transfer(tid, body, _me(req)))


# ------------------------------------------------------------------------------------------------ stock takes
@router.get("/counts")
def counts(status: str = ""):
    return plain(CT.counts(status))


@router.post("/counts")
def start_count(req: Request, body: dict = Body(...)):
    return plain(CT.start(body, _me(req)))


@router.get("/counts/{cid}")
def count(cid: str, req: Request):
    u = _me(req)
    return plain(CT.get(cid, reveal="approve" in ((u.get("rights") or {}).get("inventory") or [])))


@router.post("/counts/{cid}/lines")
def count_lines(cid: int, req: Request, body: dict = Body(...)):
    return plain(CT.record(cid, body, _me(req)))


@router.post("/counts/{cid}/submit")
def submit_count(cid: int, req: Request, body: dict = Body(default={})):
    return plain(CT.submit(cid, body, _me(req)))


@router.post("/counts/{cid}/approve")
def approve_count(cid: int, req: Request, body: dict = Body(default={})):
    return plain(CT.approve(cid, _me(req), body.get("note")))


@router.post("/counts/{cid}/reject")
def reject_count(cid: int, req: Request, body: dict = Body(...)):
    return plain(CT.reject(cid, _me(req), body.get("note")))


@router.post("/counts/{cid}/cancel")
def cancel_count(cid: int, req: Request, body: dict = Body(...)):
    return plain(CT.cancel(cid, _me(req), body.get("reason")))


@router.get("/counts/{cid}/sheet.pdf")
def count_sheet(cid: str):
    return _pdf(CT.sheet_pdf(cid), f"stock_take_{cid}.pdf")


# ------------------------------------------------------------------------------------------------ valuation and the method
@router.get("/valuation")
def valuation(store: str = ""):
    return plain({"policy": POL.current(), "balances": L.balances(store, only_stock=True), "tie_out": L.tie_out()})


@router.post("/policy/preview")
def policy_preview(body: dict = Body(...)):
    return plain(POL.preview(int(body.get("fy") or 0), str(body.get("method") or "").upper()))


@router.post("/policy")
def propose(req: Request, body: dict = Body(...)):
    return plain(POL.propose(body, _me(req)))


@router.post("/policy/{fy}/approve")
def approve_policy(fy: int, req: Request, body: dict = Body(default={})):
    return plain(POL.approve(fy, _me(req), body.get("note")))


@router.post("/policy/{fy}/reject")
def reject_policy(fy: int, req: Request, body: dict = Body(...)):
    return plain(POL.reject(fy, _me(req), body.get("note")))


@router.get("/policy/{fy}/note.pdf")
def policy_note(fy: int):
    return _pdf(POL.note_pdf(fy), f"inventory_policy_{fy}.pdf")


# ------------------------------------------------------------------------------------------------ reorder, reports, labels
@router.get("/reorder")
def reorder(store: str = ""):
    return plain(RP.reorder(store))


@router.post("/reorder/requisition")
def reorder_requisition(req: Request, body: dict = Body(...)):
    return plain(RP.raise_requisition(body, _me(req)))


@router.get("/reports/movement")
def movement(date_from: str = "", date_to: str = "", store: str = ""):
    d1 = _d(date_to) or C.today()
    return plain(RP.movement(_d(date_from) or d1.replace(day=1), d1, store))


@router.get("/reports/ageing")
def ageing(store: str = ""):
    return plain(RP.ageing(store))


@router.get("/meters")
def meters():
    return plain(RP.meters())


@router.get("/meters/serials")
def meter_serials(item: str = "", store: str = "", status: str = ""):
    return plain(CO.serials(item or None, store or None, status or None))


@router.get("/export/{kind}")
def export(kind: str, date_from: str = "", date_to: str = ""):
    return Response(RP.export_xlsx(kind, _d(date_from), _d(date_to)), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="inventory_{kind}.xlsx"'})


@router.get("/labels.pdf")
def labels(codes: str, store: str = ""):
    return _pdf(RP.labels_pdf([c for c in codes.split(",") if c.strip()], store), "bin_labels.pdf")


# ------------------------------------------------------------------------------------------------ everyone: on the phone
@router.get("/my/requests")
def my_requests(req: Request):
    u = _me(req)
    rows = I.requests(mine=u["username"])
    for r in rows:
        r["cost"] = L.job_cost(r["target_kind"], r["target"])["total"] if r["status"] == "ISSUED" else None
    return plain(rows)


@router.post("/my/requests")
def my_new_request(req: Request, body: dict = Body(...)):
    return plain(I.create_request(body, _me(req)))


@router.get("/my/requests/{rid}")
def my_request(rid: str, req: Request):
    r = I.get_request(rid)
    if r["requested_by"].lower() != _me(req)["username"].lower():
        raise HTTPException(403, "Not your request")
    return plain(r)


@router.get("/my/options")
def my_options(req: Request, q: str = ""):
    return plain({"jobs": CO.my_jobs(_me(req)["username"]), "stores": [s for s in RP.stores() if s["active"]], "targets": C.TARGETS,
                  "items": [{"code": m["code"], "name": m["name"], "unit": m["unit"], "on_hand": m["on_hand"]} for m in RP.items(q, active_only=True)][:200],
                  "default_store": C.setting("default_store")})


@router.get("/my/inspections")
def my_inspections(req: Request):
    return plain(G.listing(member=_me(req)["username"]))


@router.get("/my/inspections/{iid}")
def my_inspection(iid: str, req: Request):
    r = G.get(iid)
    if not any(u.lower() == _me(req)["username"].lower() for u in r["committee"]):
        raise HTTPException(403, "You are not on this inspection committee")
    return plain(r)


@router.post("/my/inspections/{iid}/sign")
def my_sign(iid: str, req: Request, body: dict = Body(...)):
    return plain(G.sign(iid, body, _me(req)))
