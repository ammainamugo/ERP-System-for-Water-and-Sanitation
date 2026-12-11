"""Document number series (v4.1): BILL, SW, INV, CN and DN, each its own gapless sequence.

A number is taken only when a document is posted, inside the posting transaction (a rolled-back posting gives its number
back, so cancelled drafts leave no holes). Numbers are never reused (a cancelled invoice keeps its number and is reversed by a
credit note) and never reset yearly. Prefix, width and next number are settings, changed only through maker-checker.
The register's gap check lists any number missing since the series started in this system (it should always be empty).
"""
import json
import re

from fastapi import HTTPException

from .. import db
from .common import plain, setting

SERIES = {"BILL": "Water, and water + sewer bills (billing run)", "SW": "Sewer-only bills (billing run)",
          "INV": "Manual invoices (services, one-off charges, non-customers)", "CN": "Credit notes", "DN": "Debit notes"}
WIDTH = 8


def _legacy_max(prefix: str) -> int:
    rx = f"^{prefix}(\\d+)$"
    vals = [db.fetch_one(f"SELECT max((substring(invoice_code from '{rx}'))::bigint) m FROM sales WHERE invoice_code ~ '{rx}'")["m"],
            db.fetch_one(f"SELECT max((substring(invoice_no from '{rx}'))::bigint) m FROM cis_invoices WHERE invoice_no ~ '{rx}'")["m"],
            db.fetch_one(f"SELECT max((substring(credit_note_no from '{rx}'))::bigint) m FROM cis_invoices WHERE credit_note_no ~ '{rx}'")["m"],
            db.fetch_one(f"SELECT max((substring(doc_no from '{rx}'))::bigint) m FROM cis_adjustments WHERE doc_no ~ '{rx}'")["m"]]
    return max([int(v) for v in vals if v is not None] or [0])


def _initial() -> dict:
    """Each series continues from the last number of that prefix already issued (legacy system or earlier versions)."""
    out = {}
    for p in SERIES:
        n = _legacy_max(p) + 1
        out[p] = {"prefix": p, "width": WIDTH, "next": n, "start": n}
    return out


def current() -> dict:
    s = setting("series2")
    if not s:
        s = _initial()
        db.execute("INSERT INTO cis_settings (key, value) VALUES ('series2', %s) ON CONFLICT (key) DO NOTHING", (json.dumps(s),))
        return setting("series2")
    # legacy documents loaded after the series started (e.g. sales uploaded later) move an unused series forward, never back
    moved = False
    for code, cfg in s.items():
        if int(cfg["next"]) == int(cfg.get("start", 1)) and cfg["prefix"] == code:
            n = _legacy_max(code) + 1
            if n > int(cfg["next"]):
                cfg["next"] = cfg["start"] = n
                moved = True
    if moved:
        db.execute("UPDATE cis_settings SET value=%s, updated_at=now() WHERE key='series2'", (json.dumps(s),))
    return s


def take(conn, code: str) -> str:
    """The next number of a series, locked while the posting transaction runs."""
    code = code.upper()
    if code not in SERIES:
        raise HTTPException(400, f"Unknown series {code}")
    row = conn.execute("SELECT value FROM cis_settings WHERE key='series2' FOR UPDATE").fetchone()
    if not row:
        current()
        row = conn.execute("SELECT value FROM cis_settings WHERE key='series2' FOR UPDATE").fetchone()
    s = row[0] if isinstance(row[0], dict) else json.loads(row[0])
    cfg = s.get(code) or {"prefix": code, "width": WIDTH, "next": 1, "start": 1}
    n = int(cfg["next"])
    cfg["next"] = n + 1
    s[code] = cfg
    conn.execute("UPDATE cis_settings SET value=%s, updated_at=now() WHERE key='series2'", (json.dumps(s),))
    return f"{cfg['prefix']}{n:0{int(cfg.get('width', WIDTH))}d}"


def validate(new: dict) -> dict:
    cur = current()
    out = {}
    for code in SERIES:
        c = {**cur.get(code, {}), **(new.get(code) or {})}
        if not re.fullmatch(r"[A-Z]{1,6}", str(c.get("prefix", ""))):
            raise HTTPException(400, f"{code}: the prefix must be 1–6 capital letters")
        w = int(c.get("width", WIDTH))
        if not 6 <= w <= 12:
            raise HTTPException(400, f"{code}: width must be 6 to 12 digits")
        nxt = int(c.get("next", 1))
        if nxt < int(cur.get(code, {}).get("next", 1)) and c["prefix"] == cur.get(code, {}).get("prefix"):
            raise HTTPException(400, f"{code}: the next number cannot go back (numbers are never reused)")
        out[code] = {"prefix": c["prefix"], "width": w, "next": nxt, "start": int(cur.get(code, {}).get("start", nxt)) if c["prefix"] == cur.get(code, {}).get("prefix") else nxt}
    prefixes = [v["prefix"] for v in out.values()]
    if len(set(prefixes)) != len(prefixes):
        raise HTTPException(400, "Every series needs its own prefix")
    return out


def register(code: str = "", q: str = "", limit: int = 500) -> dict:
    """Invoice register by series, with the gap check."""
    s = current()
    docs = db.fetch_all("""SELECT invoice_no no, acc_no, period, inv_date dt, amount, status, kind, created_by FROM cis_invoices
                           UNION ALL SELECT credit_note_no, acc_no, period, cancelled_at::date, amount, 'CANCELLATION', 'CN', cancelled_by FROM cis_invoices WHERE credit_note_no IS NOT NULL
                           UNION ALL SELECT doc_no, acc_no, period_from, decided_at::date, total, status, kind, decided_by FROM cis_adjustments WHERE doc_no IS NOT NULL""")
    by = {k: [] for k in SERIES}
    for d in docs:
        for k, cfg in s.items():
            m = re.fullmatch(rf"{cfg['prefix']}(\d+)", d["no"] or "")
            if m:
                by[k].append((int(m.group(1)), d))
    summary, rows = [], []
    for k, cfg in s.items():
        nums = {n for n, _ in by.get(k, []) if n >= int(cfg.get("start", 1))}
        top = int(cfg["next"]) - 1
        gaps = [n for n in range(int(cfg.get("start", 1)), top + 1) if n not in nums][:200] if top >= int(cfg.get("start", 1)) else []
        summary.append({"series": k, "label": SERIES[k], "prefix": cfg["prefix"], "width": cfg.get("width", WIDTH), "next": cfg["next"],
                        "start": cfg.get("start"), "issued_here": len(nums), "gaps": [f"{cfg['prefix']}{n:0{int(cfg.get('width', WIDTH))}d}" for n in gaps]})
        if not code or code == k:
            rows += [{**plain(d), "series": k} for n, d in sorted(by.get(k, []), key=lambda x: -x[0])
                     if not q or q.lower() in (d["no"] or "").lower() or q.lower() in (d["acc_no"] or "").lower()][:limit]
    return {"series": summary, "rows": rows[:limit]}
