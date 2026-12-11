"""Shared pieces of procurement: settings, numbering, money, people, and the signed trail.

The trail: every step of a plan, tender or contract is written once, with the person and the time, and chained — each entry's
hash covers the entry before it — so a step cannot be changed or removed afterwards without the chain showing it."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from .. import db

CENT = Decimal("0.01")
DEFAULTS = {
    "agpo_min_pct": 30,                    # Access to Government Procurement Opportunities: the legal minimum share (PPADA s.157, Reg. 2020)
    "variation_cap_pct": 25,               # cumulative variations a contract may take (PPADA s.139)
    "security_alert_days": 30,             # warn this long before a performance security expires
    "direct_po_limit": 50000,              # an order above this needs a procurement (RFQ, tender …); 0 = no limit
    "entity_code": "NWSC",                 # in tender numbers
}
CATEGORIES = ("GOODS", "WORKS", "SERVICES", "CONSULTANCY")
AGPO = {"YOUTH": "Youth", "WOMEN": "Women", "PWD": "Persons with disabilities", "ANY": "Any AGPO group"}


def d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, ROUND_HALF_UP)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every step is signed by a person.")
    return str(by).strip()


def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM proc_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def setting(k: str):
    return settings()[k]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k != "entity_code":
            v = float(v or 0)
        db.execute("""INSERT INTO proc_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""", (k, json.dumps(v), by))
    return settings()


def number(prefix: str, conn=None, width: int = 4) -> str:
    sql = "SELECT nextval('proc_seq')"
    n = conn.execute(sql).fetchone()[0] if conn is not None else db.fetch_one(sql)["nextval"]
    return f"{prefix}-{date.today().year}-{n:0{width}d}"


def _plain(x):
    return json.dumps(x, sort_keys=True, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else str(v))


def _hash(prev: str | None, subject: str, step: str, by: str, at: datetime, detail) -> str:
    raw = "|".join([prev or "", subject, step, by, at.isoformat(), _plain(detail or {})])
    return hashlib.sha256(raw.encode()).hexdigest()


def sign(subject: str, step: str, by: str, detail: dict | None = None, conn=None) -> dict:
    """Write a step to the trail, chained to the last step of the same subject."""
    def run(c):
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"proc_trail:{subject}",))
        prev = c.execute("SELECT hash FROM proc_trail WHERE subject=%s ORDER BY id DESC LIMIT 1", (subject,)).fetchone()
        at = c.execute("SELECT now()").fetchone()[0]
        h = _hash(prev[0] if prev else None, subject, step, by, at, detail)
        rid = c.execute("INSERT INTO proc_trail (subject, step, detail, by_user, at, prev_hash, hash) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                        (subject, step, _plain(detail or {}), by, at, prev[0] if prev else None, h)).fetchone()[0]
        return {"id": rid, "hash": h, "at": at}
    if conn is not None:
        return run(conn)
    with db.connect() as c:
        return run(c)


def trail(subject: str) -> list[dict]:
    return db.fetch_all("SELECT id, subject, step, detail, by_user, at, prev_hash, hash FROM proc_trail WHERE subject=%s ORDER BY id", (subject,))


def verify(subject: str) -> dict:
    """Recompute the chain: any step changed, removed or inserted shows as a break."""
    prev, n = None, 0
    for r in trail(subject):
        n += 1
        if r["prev_hash"] != prev or _hash(prev, r["subject"], r["step"], r["by_user"], r["at"], r["detail"]) != r["hash"]:
            return {"intact": False, "steps": n, "broken_at": r["id"], "step": r["step"]}
        prev = r["hash"]
    return {"intact": True, "steps": n, "last_hash": prev}
