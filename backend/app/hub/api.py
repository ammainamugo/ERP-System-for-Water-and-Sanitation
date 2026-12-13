"""/api/hub: the integration dashboard — connectors (mode, settings, secrets), the outbox, callbacks received, alerts, jobs (v4.21).
Access: integrations (view to see; edit to change settings; approve for secrets, replays and retries). Secret values are never
returned: only whether they are set, where, a hint and who set them."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

from .. import db
from . import core, vault

router = APIRouter(prefix="/api/hub", tags=["integration hub"])
public = APIRouter(prefix="/api/public/hub", tags=["call-backs"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _need(u: dict, action: str):
    if action not in ((u.get("rights") or {}).get("integrations") or []):
        raise HTTPException(403, f"This needs the integrations {action} right")


def _plain(x):
    import json
    from datetime import date, datetime
    from decimal import Decimal
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal)
                                 else None if isinstance(v, (bytes, memoryview)) else str(v)))


@router.get("")
def dashboard():
    return _plain(core.health())


@router.put("/connectors/{key}")
def connector(req: Request, key: str, body: dict = Body(...)):
    u = _me(req)
    _need(u, "edit")
    return _plain(core.configure(key, body, u["username"]))


@router.post("/connectors/{key}/test")
def connector_test(req: Request, key: str):
    u = _me(req)
    _need(u, "edit")
    c = core.CONNECTORS.get(key)
    if not c:
        raise HTTPException(404, "Unknown connector")
    core.audit(u["username"], "TEST", key)
    if c.test:
        try:
            return {"ok": True, "result": c.test(c, {"user": u})}
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": core.redact(str(e))}
    return {"ok": None, "note": "nothing to test for an inbound connector: watch for its next call"}


@router.put("/secrets/{name}")
def secret_set(req: Request, name: str, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    known = {s: c.key for c in core.CONNECTORS.values() for s in c.secrets}
    if name not in known:
        raise HTTPException(404, "No connector uses a secret of that name")
    vault.put(name, str(body.get("value") or ""), u["username"], known[name])
    core.audit(u["username"], "SECRET_SET", known[name], {"name": name})
    return {"name": name, **vault.where(name)}


@router.delete("/secrets/{name}")
def secret_clear(req: Request, name: str):
    u = _me(req)
    _need(u, "approve")
    vault.clear(name)
    core.audit(u["username"], "SECRET_CLEARED", None, {"name": name})
    return {"name": name, **vault.where(name)}


@router.get("/master-key")
def master_key(req: Request):
    """A fresh key to paste into .env as HUB_MASTER_KEY (only when none is set). It is shown once and kept nowhere."""
    u = _me(req)
    _need(u, "approve")
    if vault.available():
        raise HTTPException(400, "A master key is already set")
    return {"HUB_MASTER_KEY": vault.new_master_key(), "note": "Put this in the server's .env, restart, and keep a copy in the safe: without it the stored secrets cannot be read."}


@router.get("/outbox")
def outbox(job: str = "", status: str = "", limit: int = 200):
    w, a = ["TRUE"], []
    if job:
        w.append("connector=%s"); a.append(job)
    if status:
        w.append("status=%s"); a.append(status.upper())
    return _plain(db.fetch_all(f"""SELECT id, connector, operation, status, attempts, next_attempt_at, last_error, provider, ref_kind, ref, created_by, created_at, sent_at
                                   FROM hub_outbox WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT %s""", (*a, max(1, min(1000, limit)))))


@router.post("/outbox/{oid}/retry")
def outbox_retry(req: Request, oid: int):
    u = _me(req)
    _need(u, "approve")
    return _plain(core.retry(oid, u["username"]))


@router.post("/outbox/{oid}/cancel")
def outbox_cancel(req: Request, oid: int, body: dict = Body(...)):
    u = _me(req)
    _need(u, "approve")
    return _plain(core.cancel(oid, u["username"], body.get("why") or ""))


@router.post("/outbox/run")
def outbox_run(req: Request, job: str = ""):
    _need(_me(req), "edit")
    return core.process(job or None)


@router.get("/inbound")
def inbound(connector: str = "", status: str = "", q: str = "", limit: int = 200):
    w, a = ["TRUE"], []
    if connector:
        w.append("connector=%s"); a.append(connector)
    if status:
        w.append("status=%s"); a.append(status.upper())
    if q:
        w.append("(external_ref ILIKE %s OR raw ILIKE %s)"); a += [f"%{q}%"] * 2
    return _plain(db.fetch_all(f"""SELECT id, connector, external_ref, status, ip, signature_ok, attempts, error, duplicate_of, received_at, processed_at,
                                          replayed_by, replayed_at, result FROM hub_inbound WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT %s""",
                                (*a, max(1, min(1000, limit)))))


@router.get("/inbound/{iid}")
def inbound_one(iid: int):
    r = db.fetch_one("SELECT * FROM hub_inbound WHERE id=%s", (iid,))
    if not r:
        raise HTTPException(404, "Not found")
    r["duplicates"] = db.fetch_all("SELECT id, ip, received_at FROM hub_inbound WHERE duplicate_of=%s ORDER BY id", (iid,))
    return _plain(r)


@router.post("/inbound/{iid}/replay")
def inbound_replay(req: Request, iid: int):
    u = _me(req)
    _need(u, "approve")
    return _plain(core.replay(iid, u["username"]))


@router.post("/alerts/{aid}/resolve")
def alert_resolve(req: Request, aid: int):
    u = _me(req)
    _need(u, "edit")
    a = db.fetch_one("SELECT * FROM hub_alerts WHERE id=%s", (aid,))
    if not a:
        raise HTTPException(404, "Not found")
    core.resolve_alert(a["code"], a["connector"], u["username"])
    core.audit(u["username"], "RESOLVE", a["connector"], {"alert": a["code"]})
    return {"ok": True}


@router.post("/jobs/{key}/run")
def job_run(req: Request, key: str):
    _need(_me(req), "edit")
    if key not in core.JOBS:
        raise HTTPException(404, "Unknown job")
    return _plain(core.run_job(key))


@router.get("/integration-guide")
def integration_guide():
    """v4.32: the integration guide (markdown), written from the running application: every partner and call-back endpoint and every connector."""
    from fastapi.responses import PlainTextResponse
    from .. import integration_docs
    return PlainTextResponse(integration_docs.markdown(), media_type="text/markdown")


@router.get("/calls")
def calls(connector: str = "", limit: int = 200):
    return _plain(db.fetch_all(f"""SELECT * FROM hub_calls {'WHERE connector=%s' if connector else ''} ORDER BY id DESC LIMIT %s""",
                               ((connector, limit) if connector else (limit,))))


@router.get("/log")
def changes(limit: int = 200):
    return _plain(db.fetch_all("SELECT * FROM hub_log ORDER BY id DESC LIMIT %s", (limit,)))


@public.post("/{connector}")
async def generic_inbound(connector: str, req: Request):
    """For banks, meter head-ends and other partners: a signed JSON callback (X-Signature: hex HMAC-SHA256 of the body with the
    connector's secret <CONNECTOR>_WEBHOOK_SECRET; X-Event-Id: the sender's id for de-duplication). Public, answered after the
    message is stored."""
    raw = await req.body()
    c = core.CONNECTORS.get(connector)
    if not c or c.direction not in ("IN", "BOTH"):
        raise HTTPException(404, "Not found")
    import hashlib
    import hmac
    import json as _j
    secret = vault.get(f"{connector.upper()}_WEBHOOK_SECRET")
    sig_ok = None
    if secret:
        want = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        sig_ok = hmac.compare_digest(want, (req.headers.get("x-signature") or "").lower())
    try:
        body = _j.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "JSON expected") from None
    from ..ratelimit import client_ip
    out = core.receive(connector, req.headers.get("x-event-id") or body.get("id") or ((body.get("Result") or {}).get("ConversationID") if isinstance(body, dict) else None), body, raw.decode(errors="replace")[:20000],
                       client_ip(req), dict(req.headers), sig_ok if secret else None)
    return {"ok": True, "duplicate": out["duplicate"], "id": out["inbound"]["id"]}
