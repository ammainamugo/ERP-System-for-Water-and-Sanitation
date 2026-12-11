"""The integration hub (v4.21).

  connectors   every outside service the system talks to, with a mode (OFF, SIMULATOR, SANDBOX, LIVE), a priority among those
               doing the same job (provider fallback), non-secret settings and the names of its secrets (hub.vault)
  calls        every call to a provider is timed and logged (hub_calls); errors are redacted (no secret ever reaches a log)
  breakers     after repeated failures a provider is skipped for a cool-down (1, 2, 4 … up to 15 minutes), then tried again
  outbox       work for outside systems (sign an invoice, send a message): idempotent on a key, sent in order per job; while
               every provider is down nothing is attempted and nothing is lost (attempts are not spent on an outage)
  inbound      every callback is stored raw before it is processed; the same external reference again is kept as a DUPLICATE
               and answered with the first result; IP allow-lists and signatures are checked; any message can be replayed
  alerts, jobs, health   for the integration dashboard
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import HTTPException

from .. import db
from . import vault

log = logging.getLogger(__name__)


class Unavailable(Exception):
    """The provider (or every provider for the job) cannot be reached now: try again later, nothing is wrong with the work."""


class Rejected(Exception):
    """The provider refused this piece of work for a reason that retrying will not fix."""


@dataclass
class Connector:
    key: str
    label: str
    group: str                                   # PAYMENTS, MESSAGING, TAX, BANKS, METERS
    job: str                                     # what it does; connectors with the same job are fallbacks for each other
    direction: str = "OUT"                       # OUT, IN, BOTH
    secrets: tuple[str, ...] = ()
    settings: dict[str, str] = field(default_factory=dict)        # name -> label (non-secret)
    defaults: dict[str, Any] = field(default_factory=dict)
    send: Callable[["Connector", dict, dict, str], Any] | None = None   # (connector, settings, payload, operation) -> response
    test: Callable[["Connector", dict], dict] | None = None
    note: str = ""


CONNECTORS: dict[str, Connector] = {}
HANDLERS: dict[str, Callable[[dict], Any]] = {}          # outbox job -> handler(row) (raises Unavailable / Rejected / Exception)
INBOUND: dict[str, Callable[[dict, dict], Any]] = {}     # inbound connector -> processor(body, row)
JOBS: dict[str, tuple[int, Callable[[], dict], str]] = {}   # key -> (every seconds, fn, label)


def register(c: Connector) -> Connector:
    CONNECTORS[c.key] = c
    return c


def handler(job: str):
    def deco(fn):
        HANDLERS[job] = fn
        return fn
    return deco


def inbound(connector: str):
    def deco(fn):
        INBOUND[connector] = fn
        return fn
    return deco


def job(key: str, every_seconds: int, label: str):
    def deco(fn):
        JOBS[key] = (every_seconds, fn, label)
        return fn
    return deco


# ------------------------------------------------------------------------------------------------ settings
def state(key: str) -> dict:
    c = CONNECTORS.get(key)
    r = db.fetch_one("SELECT * FROM hub_connectors WHERE key=%s", (key,)) or {}
    s = {**(c.defaults if c else {}), **(r.get("settings") or {})}
    return {"key": key, "enabled": bool(r.get("enabled")), "mode": r.get("mode") or "OFF", "priority": r.get("priority") or 100,
            "settings": s, "updated_by": r.get("updated_by"), "updated_at": r.get("updated_at")}


def configure(key: str, body: dict, by: str) -> dict:
    c = CONNECTORS.get(key)
    if not c:
        raise HTTPException(404, "Unknown connector")
    cur = state(key)
    mode = (body.get("mode") or cur["mode"]).upper()
    if mode not in ("OFF", "SIMULATOR", "SANDBOX", "LIVE"):
        raise HTTPException(400, "Mode is OFF, SIMULATOR, SANDBOX or LIVE")
    settings = {**cur["settings"], **{k: v for k, v in (body.get("settings") or {}).items() if k in c.settings or k in c.defaults}}
    enabled = bool(body.get("enabled", cur["enabled"])) and mode != "OFF"
    db.execute("""INSERT INTO hub_connectors (key, enabled, mode, priority, settings, updated_by) VALUES (%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (key) DO UPDATE SET enabled=EXCLUDED.enabled, mode=EXCLUDED.mode, priority=EXCLUDED.priority,
                  settings=EXCLUDED.settings, updated_by=EXCLUDED.updated_by, updated_at=now()""",
               (key, enabled, mode, int(body.get("priority", cur["priority"])), json.dumps(settings), by))
    audit(by, "SETTINGS", key, {"before": {k: cur[k] for k in ("enabled", "mode", "priority")}, "after": {"enabled": enabled, "mode": mode},
                                "settings": settings})
    if mode == "LIVE":
        missing = [s for s in c.secrets if not vault.get(s)]
        if missing:
            raise_alert("SECRETS_MISSING", key, "WARN", f"{c.label} is live but {len(missing)} secret(s) are not set")
    return state(key)


def audit(by: str, action: str, connector: str | None, detail: dict | None = None):
    db.execute("INSERT INTO hub_log (by_user, action, connector, detail) VALUES (%s,%s,%s,%s)",
               (by, action, connector, json.dumps(redact_obj(detail), default=str) if detail else None))


# ------------------------------------------------------------------------------------------------ redaction
_SECRETS: list[str] | None = None
_PATTERNS = [re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{8,}"),
             re.compile(r'(?i)("?(?:api[_-]?key|apikey|password|passkey|secret|token|cmckey|consumer[_-]?secret|authorization)"?\s*[:=]\s*"?)([^",&\s}]{4,})')]


def forget_secrets():
    global _SECRETS
    _SECRETS = None


def redact(text: Any) -> Any:
    """Mask every known secret value and anything that looks like a credential."""
    global _SECRETS
    if text is None:
        return None
    s = str(text)
    if _SECRETS is None:
        try:
            _SECRETS = sorted(vault.all_values(), key=len, reverse=True)
        except Exception:  # noqa: BLE001 - before the tables exist
            _SECRETS = []
    for v in _SECRETS:
        if v and v in s:
            s = s.replace(v, "***")
    s = _PATTERNS[0].sub(r"\1***", s)
    s = _PATTERNS[1].sub(lambda m: m.group(1) + "***", s)
    return s


def redact_obj(o):
    if o is None:
        return None
    return json.loads(redact(json.dumps(o, default=str)))


class RedactingFilter(logging.Filter):
    """On every log handler: secrets never appear in logs, whatever a library prints."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            red = redact(msg)
            if red != msg:
                record.msg, record.args = red, ()
        except Exception:  # noqa: BLE001 - never stop a log line
            pass
        return True


def install_log_redaction():
    f = RedactingFilter()
    root = logging.getLogger()
    if not any(isinstance(x, RedactingFilter) for x in root.filters):
        root.addFilter(f)
    for h in root.handlers:
        if not any(isinstance(x, RedactingFilter) for x in h.filters):
            h.addFilter(f)


# ------------------------------------------------------------------------------------------------ breakers and calls
THRESHOLD = 3


def breaker(key: str) -> dict:
    return db.fetch_one("SELECT * FROM hub_breakers WHERE connector=%s", (key,)) or {"connector": key, "state": "CLOSED", "failures": 0}


def allowed(key: str) -> bool:
    b = breaker(key)
    if b["state"] == "CLOSED":
        return True
    if b["retry_at"] and b["retry_at"] <= datetime.now(timezone.utc):
        db.execute("UPDATE hub_breakers SET state='HALF_OPEN' WHERE connector=%s", (key,))
        return True
    return b["state"] == "HALF_OPEN"


def _success(key: str):
    b = breaker(key)
    if b["state"] != "CLOSED" or b["failures"]:
        db.execute("""INSERT INTO hub_breakers (connector, state, failures) VALUES (%s,'CLOSED',0)
                      ON CONFLICT (connector) DO UPDATE SET state='CLOSED', failures=0, opened_at=NULL, retry_at=NULL""", (key,))
        resolve_alert("PROVIDER_DOWN", key, "system")


def _failure(key: str, err: str):
    b = breaker(key)
    n = int(b.get("failures") or 0) + 1
    if n >= THRESHOLD or b["state"] == "HALF_OPEN":
        trips = max(0, n - THRESHOLD)
        cool = min(60 * (2 ** trips), 900)
        db.execute("""INSERT INTO hub_breakers (connector, state, failures, opened_at, retry_at) VALUES (%s,'OPEN',%s,now(),now() + make_interval(secs => %s))
                      ON CONFLICT (connector) DO UPDATE SET state='OPEN', failures=EXCLUDED.failures, opened_at=coalesce(hub_breakers.opened_at, now()),
                      retry_at=EXCLUDED.retry_at""", (key, n, cool))
        c = CONNECTORS.get(key)
        raise_alert("PROVIDER_DOWN", key, "CRITICAL", f"{c.label if c else key} is not answering ({redact(err)[:160]}); work is queued and will be sent when it returns")
    else:
        db.execute("""INSERT INTO hub_breakers (connector, state, failures) VALUES (%s,'CLOSED',%s)
                      ON CONFLICT (connector) DO UPDATE SET failures=EXCLUDED.failures""", (key, n))


def call(key: str, operation: str, payload: dict, outbox_id: int | None = None, inbound_id: int | None = None):
    """One timed, logged call to a provider. Unavailable and other errors count against its breaker; Rejected does not."""
    c = CONNECTORS[key]
    st = state(key)
    if not st["enabled"] or not c.send:
        raise Unavailable(f"{c.label} is not switched on")
    t0 = time.monotonic()
    try:
        out = c.send(c, {**st["settings"], "_mode": st["mode"]}, payload, operation)
    except Rejected as e:
        _log_call(key, operation, t0, True, None, f"rejected: {e}", outbox_id, inbound_id)
        _success(key)
        raise
    except Exception as e:  # noqa: BLE001 - every other failure is the provider's
        status = getattr(e, "code", None) if isinstance(getattr(e, "code", None), int) else None
        _log_call(key, operation, t0, False, status, str(e), outbox_id, inbound_id)
        _failure(key, str(e))
        raise Unavailable(redact(str(e))) from None
    _log_call(key, operation, t0, True, 200, None, outbox_id, inbound_id)
    _success(key)
    return out


def _log_call(key, operation, t0, ok, status, err, outbox_id, inbound_id):
    db.execute("INSERT INTO hub_calls (connector, operation, ms, ok, http_status, error, outbox_id, inbound_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
               (key, operation, int((time.monotonic() - t0) * 1000), ok, status, redact(err)[:500] if err else None, outbox_id, inbound_id))


def providers(job_name: str) -> list[Connector]:
    rows = {r["key"]: r for r in db.fetch_all("SELECT key, enabled, mode, priority FROM hub_connectors WHERE enabled AND mode <> 'OFF'")}
    out = [c for c in CONNECTORS.values() if c.job == job_name and c.key in rows]
    return sorted(out, key=lambda c: (rows[c.key]["priority"], c.key))


def dispatch(job_name: str, operation: str, payload: dict, outbox_id: int | None = None, prefer: str | None = None) -> tuple[str, Any]:
    """Try the providers for a job in priority order (the preferred one first), skipping those whose breaker is open.
    Returns (provider key, response); raises Unavailable when none can take it, Rejected when the work itself is refused."""
    ps = providers(job_name)
    if prefer:
        ps.sort(key=lambda c: c.key != prefer)
    if not ps:
        raise Unavailable(f"No provider is switched on for {job_name}")
    last = None
    for c in ps:
        if not allowed(c.key):
            last = f"{c.label} is paused after repeated failures"
            continue
        try:
            return c.key, call(c.key, operation, payload, outbox_id)
        except Unavailable as e:
            last = str(e)
            continue
    raise Unavailable(last or f"No provider for {job_name} is answering")


# ------------------------------------------------------------------------------------------------ outbox
def enqueue(job_name: str, operation: str, payload: dict, idem_key: str | None = None, ref_kind: str | None = None, ref: str | None = None,
            by: str = "system", conn=None, status: str = "QUEUED") -> int:
    sql = """INSERT INTO hub_outbox (connector, operation, idem_key, payload, ref_kind, ref, created_by, status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
             ON CONFLICT (idem_key) DO NOTHING RETURNING id"""
    args = (job_name, operation, idem_key, json.dumps(payload, default=str), ref_kind, ref, by, status)
    if conn is not None:
        r = conn.execute(sql, args).fetchone()
        if r:
            return r[0]
        return conn.execute("SELECT id FROM hub_outbox WHERE idem_key=%s", (idem_key,)).fetchone()[0]
    r = db.fetch_one(sql, args)
    return r["id"] if r else db.fetch_one("SELECT id FROM hub_outbox WHERE idem_key=%s", (idem_key,))["id"]


MAX_ATTEMPTS = 8


def process(job_name: str | None = None, limit: int = 500) -> dict:
    """Send what is due, oldest first per job. On an outage the job stops (order kept, attempts not spent); a failure of one
    piece of work is retried with back-off (1, 2, 4 … 64 minutes) and stops the job for this round; a refusal is final."""
    jobs = [job_name] if job_name else sorted(HANDLERS)
    out = {}
    for j in jobs:
        if j not in HANDLERS:
            continue
        sent = failed = dead = 0
        paused = None
        rows = db.fetch_all("""SELECT * FROM hub_outbox WHERE connector=%s AND status IN ('QUEUED','RETRYING') AND next_attempt_at <= now()
                               ORDER BY id LIMIT %s""", (j, limit))
        for r in rows:
            try:
                res = HANDLERS[j](r)
            except Unavailable as e:
                paused = str(e)
                db.execute("UPDATE hub_outbox SET last_error=%s WHERE id=%s", (redact(paused)[:500], r["id"]))
                break
            except Rejected as e:
                db.execute("UPDATE hub_outbox SET status='DEAD', last_error=%s, attempts=attempts+1 WHERE id=%s", (redact(str(e))[:500], r["id"]))
                dead += 1
                continue
            except Exception as e:  # noqa: BLE001
                n = r["attempts"] + 1
                db.execute("""UPDATE hub_outbox SET status=%s, attempts=%s, last_error=%s, next_attempt_at=now() + make_interval(mins => %s) WHERE id=%s""",
                           ("DEAD" if n >= MAX_ATTEMPTS else "RETRYING", n, redact(str(e))[:500], 2 ** min(n - 1, 6), r["id"]))
                failed += 1
                log.warning("hub: %s #%s failed (%s)", j, r["id"], redact(str(e))[:200])
                break
            provider = res.get("provider") if isinstance(res, dict) else None
            db.execute("""UPDATE hub_outbox SET status='SENT', sent_at=now(), attempts=attempts+1, last_error=NULL, provider=%s, response=%s WHERE id=%s""",
                       (provider, json.dumps(redact_obj(res), default=str) if res is not None else None, r["id"]))
            sent += 1
        out[j] = {"sent": sent, "failed": failed, "dead": dead, "paused": paused}
        if dead:
            raise_alert("DEAD_LETTERS", j, "WARN", f"{dead} {j} item(s) were refused and need attention")
    return out


def waiting(ref_kind: str, refs: list[str]) -> set[str]:
    """v4.27: which of these references still have work waiting in the outbox (queued, retrying or held) — not sent, not dead."""
    return {r["ref"] for r in db.fetch_all("""SELECT DISTINCT ref FROM hub_outbox WHERE ref_kind=%s AND ref = ANY(%s)
                                              AND status IN ('QUEUED','RETRYING','HELD')""", (ref_kind, refs))}


def retry(oid: int, by: str) -> dict:
    r = db.fetch_one("SELECT * FROM hub_outbox WHERE id=%s", (oid,))
    if not r:
        raise HTTPException(404, "Not found")
    if r["status"] not in ("DEAD", "RETRYING", "HELD", "CANCELLED"):
        raise HTTPException(400, "Only failed, held or cancelled items can be sent again")
    db.execute("UPDATE hub_outbox SET status='QUEUED', next_attempt_at=now(), attempts=0 WHERE id=%s", (oid,))
    audit(by, "RETRY", r["connector"], {"outbox": oid})
    return db.fetch_one("SELECT * FROM hub_outbox WHERE id=%s", (oid,))


def cancel(oid: int, by: str, why: str) -> dict:
    r = db.fetch_one("SELECT * FROM hub_outbox WHERE id=%s", (oid,))
    if not r:
        raise HTTPException(404, "Not found")
    if r["status"] == "SENT":
        raise HTTPException(400, "Already sent")
    if not (why or "").strip():
        raise HTTPException(400, "Say why it is cancelled")
    db.execute("UPDATE hub_outbox SET status='CANCELLED', last_error=%s WHERE id=%s", (f"cancelled by {by}: {why}", oid))
    audit(by, "CANCEL", r["connector"], {"outbox": oid, "why": why})
    return db.fetch_one("SELECT * FROM hub_outbox WHERE id=%s", (oid,))


# ------------------------------------------------------------------------------------------------ inbound
def ip_ok(key: str, ip: str | None) -> bool:
    st = state(key)["settings"]
    allow = [x.strip() for x in (st.get("ip_allowlist") or []) if str(x).strip()] if isinstance(st.get("ip_allowlist"), list) else \
        [x.strip() for x in str(st.get("ip_allowlist") or "").split(",") if x.strip()]
    if not st.get("enforce_ip_allowlist") or not allow:
        return True
    try:
        a = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return any(a in ipaddress.ip_network(n, strict=False) for n in allow)


def receive(key: str, external_ref: str | None, body: dict | None, raw: str | None = None, ip: str | None = None, headers: dict | None = None,
            signature_ok: bool | None = None) -> dict:
    """Store the callback raw, then process it once. Returns {"inbound": row, "result": …, "duplicate": bool}."""
    hdrs = redact_obj({k: v for k, v in (headers or {}).items() if k.lower() not in ("cookie",)})
    body_r = redact_obj(body)
    if not ip_ok(key, ip) or signature_ok is False:
        why = "address not on the allow-list" if not ip_ok(key, ip) else "signature does not match"
        r = db.fetch_one("""INSERT INTO hub_inbound (connector, external_ref, status, ip, headers, body, raw, signature_ok, error)
                            VALUES (%s,%s,'REJECTED',%s,%s,%s,%s,%s,%s) RETURNING id""",
                         (key, external_ref, ip, json.dumps(hdrs), json.dumps(body_r), redact(raw), signature_ok, why))
        raise_alert("INBOUND_REJECTED", key, "WARN", f"a call to {key} was refused: {why} ({ip})")
        raise HTTPException(403, "Refused")
    first = db.fetch_one("""SELECT * FROM hub_inbound WHERE connector=%s AND external_ref=%s AND status NOT IN ('DUPLICATE','REJECTED')""",
                         (key, external_ref)) if external_ref else None
    if first:
        db.execute("""INSERT INTO hub_inbound (connector, external_ref, status, ip, headers, body, raw, signature_ok, duplicate_of, result)
                      VALUES (%s,%s,'DUPLICATE',%s,%s,%s,%s,%s,%s,%s)""",
                   (key, external_ref, ip, json.dumps(hdrs), json.dumps(body_r), redact(raw), signature_ok, first["id"],
                    json.dumps(first["result"], default=str) if first["result"] is not None else None))
        return {"inbound": first, "result": first["result"], "duplicate": True}
    row = db.fetch_one("""INSERT INTO hub_inbound (connector, external_ref, status, ip, headers, body, raw, signature_ok)
                          VALUES (%s,%s,'RECEIVED',%s,%s,%s,%s,%s) RETURNING *""",
                       (key, external_ref, ip, json.dumps(hdrs), json.dumps(body_r), redact(raw), signature_ok))
    return {"inbound": row, "result": _run_inbound(key, row, body), "duplicate": False}


def _run_inbound(key: str, row: dict, body: dict | None):
    fn = INBOUND.get(key)
    if not fn:
        return None
    t0 = time.monotonic()
    try:
        res = fn(body or {}, row)
    except Exception as e:  # noqa: BLE001 - kept for replay
        db.execute("UPDATE hub_inbound SET status='FAILED', error=%s, attempts=attempts+1 WHERE id=%s", (redact(str(e))[:500], row["id"]))
        _log_call(key, "inbound", t0, False, None, str(e), None, row["id"])
        raise_alert("INBOUND_FAILED", key, "WARN", f"a {key} message could not be processed: replay it from the hub")
        raise
    db.execute("UPDATE hub_inbound SET status='PROCESSED', result=%s, processed_at=now(), attempts=attempts+1, error=NULL WHERE id=%s",
               (json.dumps(res, default=str) if res is not None else None, row["id"]))
    _log_call(key, "inbound", t0, True, 200, None, None, row["id"])
    return res


def replay(iid: int, by: str) -> dict:
    row = db.fetch_one("SELECT * FROM hub_inbound WHERE id=%s", (iid,))
    if not row:
        raise HTTPException(404, "Not found")
    if row["status"] in ("DUPLICATE", "REJECTED"):
        raise HTTPException(400, "Replay the first message, not a duplicate or a refused one")
    if row["connector"] not in INBOUND:
        raise HTTPException(400, "Nothing processes this kind of message")
    db.execute("UPDATE hub_inbound SET replayed_by=%s, replayed_at=now() WHERE id=%s", (by, iid))
    audit(by, "REPLAY", row["connector"], {"inbound": iid, "external_ref": row["external_ref"]})
    try:
        res = _run_inbound(row["connector"], row, row["body"])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Replayed, but it failed again: {redact(str(e))[:200]}") from None
    return {"inbound": db.fetch_one("SELECT * FROM hub_inbound WHERE id=%s", (iid,)), "result": res}


# ------------------------------------------------------------------------------------------------ alerts and jobs
def raise_alert(code: str, connector: str | None, severity: str, message: str):
    db.execute("""INSERT INTO hub_alerts (code, connector, severity, message) VALUES (%s,%s,%s,%s)
                  ON CONFLICT (code, coalesce(connector, '')) WHERE resolved_at IS NULL
                  DO UPDATE SET count=hub_alerts.count+1, last_at=now(), message=EXCLUDED.message, severity=EXCLUDED.severity""",
               (code, connector, severity, redact(message)[:500]))


def resolve_alert(code: str, connector: str | None, by: str):
    db.execute("UPDATE hub_alerts SET resolved_at=now(), resolved_by=%s WHERE code=%s AND coalesce(connector,'')=coalesce(%s,'') AND resolved_at IS NULL",
               (by, code, connector))


def run_job(key: str) -> dict:
    every, fn, label = JOBS[key]
    try:
        res = fn() or {}
        ok = True
    except Exception as e:  # noqa: BLE001
        res, ok = {"error": redact(str(e))[:300]}, False
    db.execute("""INSERT INTO hub_jobs (key, last_run, last_ok, last_result, runs) VALUES (%s, now(), %s, %s, 1)
                  ON CONFLICT (key) DO UPDATE SET last_run=now(), last_ok=EXCLUDED.last_ok, last_result=EXCLUDED.last_result, runs=hub_jobs.runs+1""",
               (key, ok, json.dumps(res, default=str)))
    return {"key": key, "ok": ok, "result": res}


def due_jobs() -> list[str]:
    last = {r["key"]: r["last_run"] for r in db.fetch_all("SELECT key, last_run FROM hub_jobs")}
    now = datetime.now(timezone.utc)
    return [k for k, (every, _, _) in JOBS.items() if not last.get(k) or (now - last[k]).total_seconds() >= every]


def start_worker(every_seconds: int = 15):
    def loop():
        while True:
            try:
                process()
                for k in due_jobs():
                    run_job(k)
            except Exception as e:  # noqa: BLE001 - try again next time
                log.warning("hub worker: %s", redact(str(e))[:200])
            time.sleep(every_seconds)
    threading.Thread(target=loop, daemon=True, name="hub-worker").start()


# ------------------------------------------------------------------------------------------------ the dashboard
def health() -> dict:
    stats = {r["connector"]: r for r in db.fetch_all("""SELECT connector, count(*) calls, count(*) FILTER (WHERE ok) ok,
                                                               percentile_cont(0.5) WITHIN GROUP (ORDER BY ms) p50,
                                                               percentile_cont(0.95) WITHIN GROUP (ORDER BY ms) p95,
                                                               max(at) FILTER (WHERE ok) last_ok, max(at) FILTER (WHERE NOT ok) last_fail
                                                        FROM hub_calls WHERE at > now() - interval '24 hours' GROUP BY 1""")}
    queue = {r["connector"]: r for r in db.fetch_all("""SELECT connector, count(*) FILTER (WHERE status IN ('QUEUED','RETRYING')) waiting,
                                                               count(*) FILTER (WHERE status='DEAD') dead, count(*) FILTER (WHERE status='HELD') held,
                                                               min(created_at) FILTER (WHERE status IN ('QUEUED','RETRYING')) oldest
                                                        FROM hub_outbox GROUP BY 1""")}
    inb = {r["connector"]: r for r in db.fetch_all("""SELECT connector, count(*) n, count(*) FILTER (WHERE status='DUPLICATE') duplicates,
                                                             count(*) FILTER (WHERE status='FAILED') failed, count(*) FILTER (WHERE status='REJECTED') rejected,
                                                             max(received_at) last
                                                      FROM hub_inbound WHERE received_at > now() - interval '24 hours' GROUP BY 1""")}
    brk = {r["connector"]: r for r in db.fetch_all("SELECT * FROM hub_breakers")}
    rows = []
    for c in CONNECTORS.values():
        st = state(c.key)
        s = stats.get(c.key, {})
        rows.append({"key": c.key, "label": c.label, "group": c.group, "job": c.job, "direction": c.direction, "note": c.note,
                     "enabled": st["enabled"], "mode": st["mode"], "priority": st["priority"], "settings": st["settings"],
                     "settings_labels": c.settings, "secrets": {n: vault.where(n) for n in c.secrets},
                     "breaker": brk.get(c.key, {"state": "CLOSED", "failures": 0}), "calls_24h": s.get("calls", 0), "ok_24h": s.get("ok", 0),
                     "p50_ms": s.get("p50"), "p95_ms": s.get("p95"), "last_ok": s.get("last_ok"), "last_fail": s.get("last_fail"),
                     "queue": queue.get(c.job, {}), "inbound": inb.get(c.key, {})})
    alerts = db.fetch_all("SELECT * FROM hub_alerts WHERE resolved_at IS NULL ORDER BY severity='CRITICAL' DESC, last_at DESC")
    jobs = [{"key": k, "label": lab, "every": ev, **(db.fetch_one("SELECT last_run, last_ok, last_result, runs FROM hub_jobs WHERE key=%s", (k,)) or {})}
            for k, (ev, _, lab) in JOBS.items()]
    return {"connectors": rows, "alerts": alerts, "jobs": jobs, "vault": vault.available()}
