"""Tariff versions: stored rates, the date each takes effect, and which applies to a bill.

A billing month uses the approved tariff in force on the last day of that month (when
the month's bills are produced). A tariff effective 15 Nov 2026 is therefore first
used for the November 2026 bills; October bills keep the earlier tariff.
"""
import calendar
import json
from datetime import date

from . import db
from .engine.tariffs import DEFAULT_RATES, Tariff, validate_rates


class TariffError(ValueError):
    pass


def bill_date(period: date) -> date:
    """The date a billing month's bills are produced: the last day of the month."""
    return date(period.year, period.month, calendar.monthrange(period.year, period.month)[1])


def first_billing_month(effective: date) -> date:
    """First billing month whose bills fall on or after the effective date."""
    return date(effective.year, effective.month, 1)


def seed():
    """First installation: store the v5 tariff, in force for all history."""
    if db.fetch_one("SELECT count(*) n FROM tariffs")["n"] == 0:
        db.execute(
            "INSERT INTO tariffs (name, effective_from, status, rates, notes, approved_at) "
            "VALUES (%s, %s, 'APPROVED', %s, %s, now())",
            ("Tariff in use (from billing calculator v5)", date(2000, 1, 1), json.dumps(DEFAULT_RATES),
             "Loaded automatically from the billing calculator. Add a new version when a tariff change is approved."))


def _row(r):
    if not r:
        return None
    r = dict(r)
    for k in ("effective_from",):
        r[k] = r[k].isoformat()
    for k in ("approved_at", "created_at", "updated_at"):
        r[k] = r[k].isoformat() if r.get(k) else None
    return r


def list_all():
    rows = db.fetch_all(
        """SELECT t.id, t.name, t.effective_from, t.status, t.reference, t.notes, t.approved_at, t.created_at, t.drafted_by, t.approved_by,
                  t.updated_at, (SELECT count(*) FROM validation_runs v WHERE v.tariff_id = t.id) runs
           FROM tariffs t ORDER BY t.effective_from DESC, t.id DESC""")
    approved = sorted([r for r in rows if r["status"] == "APPROVED"], key=lambda r: r["effective_from"])
    out = []
    for r in rows:
        d = _row(r)
        d["first_billing_month"] = first_billing_month(r["effective_from"]).isoformat()
        if r["status"] == "APPROVED":
            nxt = [a for a in approved if a["effective_from"] > r["effective_from"]]
            d["until"] = nxt[0]["effective_from"].isoformat() if nxt else None
        today = date.today()
        cur = [a for a in approved if a["effective_from"] <= today]
        d["in_force_today"] = bool(cur) and cur[-1]["id"] == r["id"]
        out.append(d)
    return out


def get(tid: int):
    r = db.fetch_one("SELECT * FROM tariffs WHERE id=%s", (tid,))
    if not r:
        raise TariffError(f"Tariff {tid} not found")
    d = _row(r)
    d["first_billing_month"] = first_billing_month(r["effective_from"]).isoformat()
    d["runs"] = db.fetch_one("SELECT count(*) n FROM validation_runs WHERE tariff_id=%s", (tid,))["n"]
    return d


def for_period(period: date) -> tuple[Tariff, dict]:
    """The approved tariff that applies to a billing month's bills."""
    r = db.fetch_one(
        "SELECT * FROM tariffs WHERE status='APPROVED' AND effective_from <= %s "
        "ORDER BY effective_from DESC, id DESC LIMIT 1", (bill_date(period),))
    if not r:
        raise TariffError(f"No approved tariff is in force for {period:%B %Y} bills. "
                          f"Approve a tariff with an effective date on or before {bill_date(period):%d %b %Y}.")
    return Tariff.from_rates(r["rates"], id=r["id"], name=r["name"]), _row(r)


def _audit(conn, action, tid, before=None, after=None):
    conn.execute("INSERT INTO audit_log (action, dataset, record_id, before, after) VALUES (%s,'tariff',%s,%s,%s)",
                 (action, tid, json.dumps(before, default=str) if before else None,
                  json.dumps(after, default=str) if after else None))


def _check(body):
    name = (body.get("name") or "").strip()
    if not name:
        raise TariffError("Give the tariff a name")
    try:
        eff = date.fromisoformat(str(body.get("effective_from"))[:10])
    except ValueError:
        raise TariffError("Effective date is missing or not a date") from None
    errs = validate_rates(body.get("rates") or {})
    if errs:
        raise TariffError("; ".join(errs))
    return name, eff


def create(body: dict, by: str | None = None):
    """New draft. Rates default to a copy of another version (copy_from) or the latest approved one."""
    if not body.get("rates"):
        src = body.get("copy_from")
        r = db.fetch_one("SELECT rates FROM tariffs WHERE id=%s", (src,)) if src else db.fetch_one(
            "SELECT rates FROM tariffs WHERE status='APPROVED' ORDER BY effective_from DESC LIMIT 1")
        body["rates"] = r["rates"] if r else DEFAULT_RATES
    name, eff = _check(body)
    with db.connect() as conn:
        tid = conn.execute(
            "INSERT INTO tariffs (name, effective_from, status, rates, reference, notes, drafted_by) "
            "VALUES (%s,%s,'DRAFT',%s,%s,%s,%s) RETURNING id",
            (name, eff, json.dumps(body["rates"]), body.get("reference"), body.get("notes"), by)).fetchone()[0]
        _audit(conn, "create", tid, after={"name": name, "effective_from": eff})
    return get(tid)


def update(tid: int, body: dict, by: str | None = None):
    cur = get(tid)
    if cur["status"] == "APPROVED":
        # an approved tariff's rates and date are locked: only its labels can change
        changed = {k for k in ("rates", "effective_from") if k in body and body[k] != cur[k]}
        if changed:
            raise TariffError("This tariff is approved, so its rates and effective date are locked. "
                              "Withdraw the approval first (only possible before it has been used), "
                              "or add a new version.")
        with db.connect() as conn:
            conn.execute("UPDATE tariffs SET name=%s, reference=%s, notes=%s, updated_at=now() WHERE id=%s",
                         (body.get("name") or cur["name"], body.get("reference"), body.get("notes"), tid))
            _audit(conn, "update", tid, before={k: cur[k] for k in ("name", "reference", "notes")},
                   after={k: body.get(k) for k in ("name", "reference", "notes")})
        return get(tid)
    merged = {**cur, **body}
    name, eff = _check(merged)
    with db.connect() as conn:
        # whoever last changes a draft's content becomes its drafter, and cannot approve it (v4.17)
        conn.execute("UPDATE tariffs SET name=%s, effective_from=%s, rates=%s, reference=%s, notes=%s, updated_at=now(), "
                     "drafted_by=coalesce(%s, drafted_by) WHERE id=%s",
                     (name, eff, json.dumps(merged["rates"]), merged.get("reference"), merged.get("notes"), by, tid))
        _audit(conn, "update", tid, before={"name": cur["name"], "effective_from": cur["effective_from"], "rates": cur["rates"]},
               after={"name": name, "effective_from": eff, "rates": merged["rates"]})
    return get(tid)


def approve(tid: int, by: str | None = None):
    cur = get(tid)
    if cur["status"] == "APPROVED":
        return cur
    from .approvals import service as approvals
    if by:
        approvals.not_same(cur.get("drafted_by"), by, "drafted or last changed this tariff", "tariff", tid)
    _check(cur)
    clash = db.fetch_one("SELECT name FROM tariffs WHERE status='APPROVED' AND effective_from=%s AND id<>%s",
                         (cur["effective_from"], tid))
    if clash:
        raise TariffError(f"'{clash['name']}' is already approved from {cur['effective_from']}. "
                          "Choose another effective date or withdraw that one.")
    with db.connect() as conn:
        conn.execute("UPDATE tariffs SET status='APPROVED', approved_at=now(), approved_by=%s, updated_at=now() WHERE id=%s", (by, tid))
        _audit(conn, "approve", tid, after={"effective_from": cur["effective_from"], "approved_by": by, "drafted_by": cur.get("drafted_by")})
    return get(tid)


def withdraw(tid: int):
    cur = get(tid)
    if cur["status"] != "APPROVED":
        return cur
    if cur["runs"]:
        raise TariffError(f"This tariff was used by {cur['runs']} validation run(s), so it stays approved to keep "
                          "those results explainable. Add a new version instead.")
    if db.fetch_one("SELECT count(*) n FROM tariffs WHERE status='APPROVED'")["n"] <= 1:
        raise TariffError("This is the only approved tariff; approve another one before withdrawing it.")
    with db.connect() as conn:
        conn.execute("UPDATE tariffs SET status='DRAFT', approved_at=NULL, approved_by=NULL, updated_at=now() WHERE id=%s", (tid,))
        _audit(conn, "withdraw", tid)
    return get(tid)


def delete(tid: int):
    cur = get(tid)
    if cur["status"] == "APPROVED":
        raise TariffError("Approved tariffs cannot be deleted; withdraw the approval first.")
    with db.connect() as conn:
        conn.execute("DELETE FROM tariffs WHERE id=%s", (tid,))
        _audit(conn, "delete", tid, before={"name": cur["name"], "effective_from": cur["effective_from"]})


def calculate(tid: int | None, category: str, m3: float, service: str = "WATER_AND_SEWER"):
    """Bill for a volume under one tariff (used by the calculator on the Tariffs screen)."""
    from .engine import rules
    r = db.fetch_one("SELECT * FROM tariffs WHERE id=%s", (tid,))
    if not r:
        raise TariffError("Tariff not found")
    t = Tariff.from_rates(r["rates"], id=r["id"], name=r["name"])
    water = rules.compute_water_bill(category, m3, t) if "WATER" in service else 0.0
    sewer = rules.compute_water_bill(category, m3 * t.sewer_ratio, t) if "SEWE" in service else 0.0
    levy = rules.sanitation_levy(water, t)
    return {"tariff": r["name"], "water": water, "sewer": sewer, "levy": levy, "total": round(water + sewer + levy, 2)}


# ------------------------------------------------------------------------------------------------ the approvals inbox (v4.19)
from .approvals.inbox import provider as _inbox  # noqa: E402


@_inbox("tariff")
def _waiting(ctx):
    return [{"ref": t["id"], "title": f"Tariff {t['name']} from {t['effective_from']:%d %b %Y}", "maker": t["drafted_by"],
             "since": t["created_at"], "path": "/config/tariffs", "level": 1, "needed": 1}
            for t in db.fetch_all("SELECT id, name, effective_from, drafted_by, created_at FROM tariffs WHERE status='DRAFT' ORDER BY created_at")]
