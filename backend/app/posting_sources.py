"""What posts to the ledger, month by month (v4.14 billing; v4.15 receipts and adjustments).

Each source summarises one month of its table, matches every group to a posting rule and hands the month to the posting
engine as one event (source, "YYYY-MM"). The version goes up only when the summarised lines change, so re-posting an unchanged
month does nothing and a re-loaded month replaces its posting by reversal (gl.posting).

  billing      sales (every bill line)       Dr receivable          Cr income / deposits      by bill type, category, account
  receipts     collections (every receipt)   Dr M-Pesa / bank       Cr receivable             by channel (M-Pesa code or not)
  adjustments  adjustments (credit / debit)  Dr receivable          Cr billing adjustments    signed: a credit note is negative

Amounts keep their sign; the engine moves a negative amount to the other side of its line. Scheme, zone and department
(the bill type's cost centre) are carried on every line. Receipts take zone and scheme from the account.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Callable

from fastapi import HTTPException

from . import db
from .gl import posting as P
from .perf import periods

MPESA_RE = r"^[A-Z][A-Z0-9]{9}$"        # Safaricom transaction codes (as cis.ledger)

GROUP_COLS = "period, bill_type, category, scheme, zone, acc_no, channel"


def _sales(where: str) -> str:
    return f"""SELECT period, bill_type, category, scheme, zone, CASE WHEN acc_no = ANY(%(acc)s) THEN acc_no END acc_no, NULL::text channel,
                      sum(amount) amount, count(*) n
               FROM sales WHERE {where} AND amount <> 0 GROUP BY 1, 2, 3, 4, 5, 6"""


def _receipts(where: str) -> str:
    return f"""SELECT c.period, c.bill_type, c.category, z.scheme, d.zone, CASE WHEN c.acc_no = ANY(%(acc)s) THEN c.acc_no END acc_no,
                      CASE WHEN c.reference ~ '{MPESA_RE}' THEN 'MPESA' ELSE 'BANK' END channel, sum(c.amount) amount, count(*) n
               FROM collections c LEFT JOIN account_dim d ON d.acc_no = c.acc_no LEFT JOIN zone_map z ON z.zone = d.zone
               WHERE {where.replace('period', 'c.period')} AND c.amount <> 0 GROUP BY 1, 2, 3, 4, 5, 6, 7"""


def _adjustments(where: str) -> str:
    return f"""SELECT period, NULL::text bill_type, category, scheme, zone, CASE WHEN acc_no = ANY(%(acc)s) THEN acc_no END acc_no,
                      adj_type channel, sum(amount) amount, count(*) n
               FROM adjustments WHERE {where} AND amount <> 0 GROUP BY 1, 2, 3, 4, 5, 6, 7"""


@dataclass(frozen=True)
class Source:
    key: str            # gl_postings.source
    event: str          # posting_rules.event_type
    label: str
    unit: str           # what a row is, for the description
    sql: Callable[[str], str]


SOURCES = {s.key: s for s in (
    Source("billing", "BILLING", "Billing", "bill lines", _sales),
    Source("receipts", "RECEIPT", "Receipts", "receipts", _receipts),
    Source("adjustments", "ADJUSTMENT", "Adjustments", "adjustments", _adjustments),
)}


def source(key: str) -> Source:
    if key not in SOURCES:
        raise HTTPException(404, f"Unknown source '{key}': {', '.join(SOURCES)}")
    return SOURCES[key]


def _departments() -> dict[str, str]:
    from .cis import billing as cis_billing                 # the bill types belong to Billing (cis): read through its service
    return {r["name"].strip().lower(): r["cost_centre"] for r in cis_billing.bill_types()}


def _groups(src: Source, specific: set[str], period: date | None = None, since: date | None = None) -> list[dict]:
    where = "(%(p)s::date IS NULL OR period = %(p)s) AND (%(s)s::date IS NULL OR period >= %(s)s)"
    return db.fetch_all(src.sql(where), {"p": period, "s": since, "acc": sorted(specific)})


def _lines(src: Source, groups: list[dict], resolve, depts: dict) -> list[dict]:
    credit, debit = defaultdict(Decimal), defaultdict(Decimal)
    for g in groups:
        r = resolve(g["bill_type"], g["category"], g["acc_no"], g["channel"])
        if r is None:
            raise HTTPException(409, f"No {src.label.lower()} posting rule matches '{g['bill_type'] or g['channel'] or 'this group'}': "
                                     "add one, or a catch-all rule")
        dept = depts.get((g["bill_type"] or "").strip().lower())
        amt = Decimal(str(g["amount"]))
        credit[(r["credit_account"], g["scheme"], g["zone"], dept, g["bill_type"], r["id"])] += amt
        debit[(r["debit_account"], g["scheme"], g["zone"], dept, r["id"] if src.key == "receipts" else None)] += amt
    out = [{"account_no": a, "debit": 0, "credit": v, "scheme": s, "zone": z, "department": d, "bill_type": b, "rule_id": rid}
           for (a, s, z, d, b, rid), v in credit.items()]
    out += [{"account_no": a, "debit": v, "credit": 0, "scheme": s, "zone": z, "department": d, "bill_type": None, "rule_id": rid}
            for (a, s, z, d, rid), v in debit.items()]
    return sorted(out, key=lambda l: (l["debit"] == 0, l["account_no"], str(l["scheme"]), str(l["zone"]), str(l["department"]), str(l["bill_type"])))


def post_month(key: str, period: date, by: str) -> dict:
    src = source(key)
    period = periods.first_of(period)
    resolve, specific = P.resolver(src.event)
    groups = _groups(src, specific, period=period)
    lines = _lines(src, groups, resolve, _departments())
    mk = P.month_key(period)
    if not lines:
        raise HTTPException(404, f"There are no {src.unit} for {mk}")
    _, clean = P._check(lines)
    fp = P.fingerprint(clean)
    last = P.latest(src.key, mk)
    if last and last["status"] == "POSTED" and last["fingerprint"] == fp:
        return {"source": key, "period": period, "state": "UP_TO_DATE", "id": last["id"], "version": last["version"]}
    version = (last["version"] + 1) if last else 1
    n = sum(g["n"] for g in groups)
    r = P.post_event(src.key, mk, version, src.event, period, lines, by, description=f"{src.label} {period:%B %Y} ({n:,} {src.unit})",
                     reason=None if version == 1 else f"{src.label.lower()} changed since the last posting")
    return {"source": key, "period": period, "state": "POSTED", **r}


def default_since() -> date:
    """Status covers the current and the previous financial year unless asked for more."""
    return periods.fy_start(periods.fy_of(date.today()) - 1)


def status(key: str, since: date | None = None, period: date | None = None) -> list[dict]:
    """Every month of the source from `since` (or just `period`): its total, what the ledger holds, and whether it is up to date."""
    src = source(key)
    resolve, specific = P.resolver(src.event)
    depts = _departments()
    by_period = defaultdict(list)
    for g in _groups(src, specific, period=periods.first_of(period) if period else None,
                     since=periods.first_of(since) if since and not period else None):
        by_period[g["period"]].append(g)
    posted = P.standing(src.key)
    suspense = P.standing_on_account(src.key, "P-9999")
    closed = P.closed_periods()
    out = []
    for period in sorted(by_period, reverse=True):
        gs = by_period[period]
        last = posted.get(P.month_key(period))
        try:
            fp, problem = P.fingerprint(P._check(_lines(src, gs, resolve, depts))[1]), None
        except HTTPException as e:
            fp, problem = None, e.detail
        if not last:
            state = "NOT_POSTED"
        elif last["status"] != "POSTED":
            state = "REVERSED"
        else:
            state = "UP_TO_DATE" if last["fingerprint"] == fp else "CHANGED"
        out.append({"period": period, "amount": sum(Decimal(str(g["amount"])) for g in gs), "rows": sum(g["n"] for g in gs),
                    "state": state, "problem": problem,
                    "posted_total": last["total"] if last and last["status"] == "POSTED" else None,
                    "version": last["version"] if last else None, "posted_at": last["created_at"] if last else None,
                    "posted_by": last["created_by"] if last else None, "suspense": suspense.get(period) or 0,
                    "closed": period in closed})
    return out


def post_pending(key: str, by: str, since: date | None = None) -> dict:
    """Post every month of the source not posted or changed since `since`, skipping closed months."""
    done, skipped = [], []
    for s in status(key, since):
        if s["state"] in ("NOT_POSTED", "CHANGED", "REVERSED"):
            if s["closed"]:
                skipped.append({"period": s["period"], "why": "closed"})
                continue
            done.append(post_month(key, s["period"], by))
    return {"source": key, "posted": done, "skipped": skipped}


# ------------------------------------------------------------------------------------------------ after an upload (v4.16)
FILE_SOURCE = {"sales": "billing", "collections": "receipts", "adjustments": "adjustments"}


def after_upload(ftype: str, months: list[date], upload_id: int) -> list[str]:
    """Post the months an upload touched. Never raises: the upload has already loaded, so problems become a note on it
    (and the months show as changed / not posted on the posting screen)."""
    key = FILE_SOURCE.get(ftype)
    if not key or not months:
        return []
    try:
        cfg = P.auto_settings()
        if not cfg["auto_post"]:
            return ["not posted to the ledger (automatic posting is off)"]
        start, closed = cfg["from"], P.closed_periods()
        posted, same, old, shut, bad = [], [], 0, [], []
        for m in sorted({periods.first_of(x) for x in months}):
            if start and m < start:
                old += 1
                continue
            if m in closed:
                shut.append(m)
                continue
            try:
                r = post_month(key, m, f"auto: upload #{upload_id}")
                (posted if r["state"] == "POSTED" else same).append((m, r))
            except HTTPException as e:
                bad.append(f"{m:%b %Y}: {e.detail}")
        bits = []
        if posted:
            bits.append("posted " + ", ".join(f"{m:%b %Y}" + (f" (version {r['version']}, previous reversed)" if r.get("reversed") else "")
                                              for m, r in posted))
        if same:
            bits.append(f"{len(same)} month(s) already up to date")
        if old:
            bits.append(f"{old} month(s) before {start:%b %Y} not posted")
        if shut:
            bits.append("closed, not posted: " + ", ".join(f"{m:%b %Y}" for m in shut))
        if bad:
            bits.append("NOT posted: " + "; ".join(bad))
        return [f"ledger ({SOURCES[key].label.lower()}): " + "; ".join(bits)] if bits else []
    except Exception as e:  # noqa: BLE001 - never fail an upload that has loaded
        return [f"ledger: automatic posting failed ({e}); post from Budget -> Posting to the ledger"]


# ------------------------------------------------------------------------------------------------ drill-down (v4.18)
_DETAIL = {
    "billing": ("""SELECT s.invoice_code ref, s.invo_date at, s.acc_no, s.account_name name, s.bill_type, s.category, s.scheme, s.zone, s.amount
                   FROM sales s WHERE s.period=%(p)s AND s.amount <> 0""", "s"),
    "receipts": ("""SELECT c.rcpt_code ref, c.rcpt_date at, c.acc_no, c.account_name name, c.bill_type, c.category, z.scheme, d.zone, c.amount,
                           c.reference
                    FROM collections c LEFT JOIN account_dim d ON d.acc_no = c.acc_no LEFT JOIN zone_map z ON z.zone = d.zone
                    WHERE c.period=%(p)s AND c.amount <> 0""", None),
    "adjustments": ("""SELECT a.adj_no ref, a.adj_date at, a.acc_no, a.name, a.adj_type bill_type, a.category, a.scheme, a.zone, a.amount
                       FROM adjustments a WHERE a.period=%(p)s AND a.amount <> 0""", "a"),
}


def detail(key: str, period: date, bill_type: str | None = None, scheme: str | None = None, zone: str | None = None,
           limit: int = 500) -> dict:
    """The documents behind a posting line: the bill lines, receipts or adjustments of the month with the line's bill type,
    scheme and zone (the largest first), so a statement figure can be followed down to a customer's bill."""
    source(key)
    base, _ = _DETAIL[key]
    sql = f"SELECT * FROM ({base}) x WHERE (%(bt)s::text IS NULL OR lower(trim(x.bill_type)) = lower(trim(%(bt)s))) " \
          "AND (%(sc)s::text IS NULL OR x.scheme = %(sc)s) AND (%(zn)s::text IS NULL OR x.zone = %(zn)s)"
    args = {"p": periods.first_of(period), "bt": bill_type or None, "sc": scheme or None, "zn": zone or None, "n": limit}
    rows = db.fetch_all(sql + " ORDER BY abs(x.amount) DESC LIMIT %(n)s", args)
    tot = db.fetch_one(f"SELECT count(*) n, coalesce(sum(amount), 0) s FROM ({sql}) t", args)
    return {"source": key, "period": periods.first_of(period), "bill_type": bill_type, "scheme": scheme, "zone": zone,
            "count": tot["n"], "total": tot["s"], "rows": rows, "truncated": tot["n"] > len(rows)}
