"""The chart of accounts and dimensions, kept in the ERP (v4.18, general ledger module).

Accounts first came from Business Central trial balances (gl_accounts, origin BC); finance can now add accounts here
(origin ERP), block an account, mark a control account (direct_posting = FALSE: only the posting engine's sources post to
it, never a manual journal) and point a provisional account (P-xxxx) at its real number.

Dimensions: scheme, zone, department, fund, project and two that finance names (dim6, dim7). Each can be switched off or
limited to a closed list of values. Per account a dimension is REQUIRED, BLOCKED or (no rule) optional. check_lines() applies
all of this to every line the engine posts, so a rule holds for billing, receipts and manual journals alike.
"""
from __future__ import annotations

import re

from fastapi import HTTPException

from .. import db

DIMENSIONS = ("scheme", "zone", "department", "fund", "project", "dim6", "dim7")
CLASSES = ("ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE")
NO_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-./]{1,19}$")


def _user(by: str | None) -> str:
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


# ------------------------------------------------------------------------------------------------ accounts
def accounts(q: str | None = None, include_headings: bool = True) -> list[dict]:
    rows = db.fetch_all("""
        SELECT a.account_no, a.name, a.indent, a.kind, a.class, a.sort, a.provisional, a.blocked, a.direct_posting, a.origin,
               a.replaced_by, a.note, a.updated_by, a.updated_at,
               coalesce((SELECT jsonb_object_agg(d.dimension, d.rule) FROM gl_account_dims d WHERE d.account_no=a.account_no), '{}'::jsonb) dims,
               (SELECT count(*) FROM gl_posting_lines l WHERE l.account_no=a.account_no) lines
        FROM gl_accounts a
        WHERE (%(q)s::text IS NULL OR a.account_no ILIKE %(p)s OR a.name ILIKE %(p)s) AND (%(h)s OR a.kind='POSTING')
        ORDER BY a.sort, a.account_no""", {"q": q or None, "p": f"%{q or ''}%", "h": include_headings})
    return rows


def account(no: str) -> dict:
    a = db.fetch_one("SELECT * FROM gl_accounts WHERE account_no=%s", (no,))
    if not a:
        raise HTTPException(404, f"Account {no} is not in the chart of accounts")
    a["dims"] = {r["dimension"]: r["rule"] for r in db.fetch_all("SELECT dimension, rule FROM gl_account_dims WHERE account_no=%s", (no,))}
    return a


def save_account(body: dict, by: str | None) -> dict:
    """Add an account (origin ERP) or change one. The number of an existing account never changes."""
    by = _user(by)
    no = (body.get("account_no") or "").strip()
    existing = db.fetch_one("SELECT * FROM gl_accounts WHERE account_no=%s", (no,)) if no else None
    name = (body.get("name") or (existing or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Give the account a name")
    cls = (body.get("class") or (existing or {}).get("class") or "").upper()
    if cls not in CLASSES:
        raise HTTPException(400, f"Class is one of {', '.join(CLASSES)}")
    kind = (body.get("kind") or (existing or {}).get("kind") or "POSTING").upper()
    if kind not in ("POSTING", "HEADING", "TOTAL"):
        raise HTTPException(400, "Kind is POSTING, HEADING or TOTAL")
    if existing is None:
        if not NO_RX.match(no):
            raise HTTPException(400, "Account number: 2 to 20 letters, digits, dot, slash or dash")
        if no.upper().startswith("P-"):
            raise HTTPException(400, "Numbers starting P- are kept for the provisional accounts the system makes")
        sort = int(body.get("sort") or (db.fetch_one("SELECT coalesce(max(sort), 0) + 1 s FROM gl_accounts WHERE sort < 9000")["s"]))
        db.execute("""INSERT INTO gl_accounts (account_no, name, indent, kind, class, class_set, sort, origin, blocked, direct_posting, note, updated_by)
                      VALUES (%s,%s,%s,%s,%s,TRUE,%s,'ERP',%s,%s,%s,%s)""",
                   (no, name, int(body.get("indent") or 0), kind, cls, sort, bool(body.get("blocked", False)),
                    bool(body.get("direct_posting", True)), body.get("note"), by))
        _audit(by, "GL_ACCOUNT_ADD", no, None, {"name": name, "class": cls, "kind": kind})
        return account(no)
    if kind != existing["kind"] and _has_lines(no):
        raise HTTPException(409, f"{no} has ledger lines: it stays a {existing['kind'].lower()} account")
    if cls != existing["class"] and _has_lines(no):
        raise HTTPException(409, f"{no} has ledger lines: changing its class would move posted amounts between statements. "
                                 "Open a new account and move the balance with a journal.")
    rep = (body.get("replaced_by") or "").strip() or None
    if rep:
        r = db.fetch_one("SELECT kind, provisional FROM gl_accounts WHERE account_no=%s", (rep,))
        if not r or r["kind"] != "POSTING" or r["provisional"] or rep == no:
            raise HTTPException(400, f"{rep} is not a real posting account")
    new = {"name": name, "class": cls, "kind": kind, "blocked": bool(body.get("blocked", existing["blocked"])),
           "direct_posting": bool(body.get("direct_posting", existing["direct_posting"])), "note": body.get("note", existing["note"]),
           "replaced_by": rep if "replaced_by" in body else existing["replaced_by"]}
    db.execute("""UPDATE gl_accounts SET name=%(name)s, class=%(class)s, class_set=TRUE, kind=%(kind)s, blocked=%(blocked)s,
                  direct_posting=%(direct_posting)s, note=%(note)s, replaced_by=%(replaced_by)s, updated_by=%(by)s, updated_at=now()
                  WHERE account_no=%(no)s""", {**new, "by": by, "no": no})
    changed = {k: [existing.get(k), v] for k, v in new.items() if existing.get(k) != v}
    if changed:
        _audit(by, "GL_ACCOUNT_EDIT", no, None, changed)
    return account(no)


def add_account(body: dict, by: str | None) -> dict:
    if db.fetch_one("SELECT 1 x FROM gl_accounts WHERE account_no=%s", ((body.get("account_no") or "").strip(),)):
        raise HTTPException(409, "That account number is already in the chart")
    return save_account(body, by)


def _has_lines(no: str) -> bool:
    return bool(db.fetch_one("SELECT 1 x FROM gl_posting_lines WHERE account_no=%s LIMIT 1", (no,)))


def replace_provisional(no: str, real: str, by: str | None) -> dict:
    """Point the posting rules that use a provisional account at its real number, and remember the link. Lines already
    posted stay where they are (they are permanent); move their balance with a journal if finance wants it moved."""
    by = _user(by)
    a = account(no)
    if not a["provisional"]:
        raise HTTPException(400, f"{no} is not a provisional account")
    save_account({"account_no": no, "replaced_by": real}, by)
    n1 = db.execute("UPDATE posting_rules SET debit_account=%s, updated_by=%s, updated_at=now() WHERE debit_account=%s", (real, by, no))
    n2 = db.execute("UPDATE posting_rules SET credit_account=%s, updated_by=%s, updated_at=now() WHERE credit_account=%s", (real, by, no))
    bal = db.fetch_one("SELECT coalesce(sum(debit - credit), 0) b FROM gl_posting_lines WHERE account_no=%s", (no,))["b"]
    _audit(by, "GL_ACCOUNT_REPLACE", no, None, {"real": real, "rules": (n1 or 0) + (n2 or 0)})
    return {"account_no": no, "replaced_by": real, "rules_changed": (n1 or 0) + (n2 or 0), "balance_left": bal}


def set_account_dims(no: str, rules: dict, by: str | None) -> dict:
    """rules: {dimension: 'REQUIRED' | 'BLOCKED' | 'OPTIONAL'}."""
    by = _user(by)
    account(no)
    for d, r in rules.items():
        if d not in DIMENSIONS:
            raise HTTPException(400, f"Unknown dimension {d}")
        r = (r or "OPTIONAL").upper()
        if r == "OPTIONAL":
            db.execute("DELETE FROM gl_account_dims WHERE account_no=%s AND dimension=%s", (no, d))
        elif r in ("REQUIRED", "BLOCKED"):
            db.execute("""INSERT INTO gl_account_dims (account_no, dimension, rule, updated_by) VALUES (%s,%s,%s,%s)
                          ON CONFLICT (account_no, dimension) DO UPDATE SET rule=EXCLUDED.rule, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                       (no, d, r, by))
        else:
            raise HTTPException(400, "A dimension rule is REQUIRED, OPTIONAL or BLOCKED")
    _audit(by, "GL_ACCOUNT_DIMS", no, None, rules)
    return account(no)


# ------------------------------------------------------------------------------------------------ dimensions
def dimensions() -> list[dict]:
    dims = db.fetch_all("SELECT * FROM gl_dimensions ORDER BY sort")
    vals = {}
    for r in db.fetch_all("SELECT * FROM gl_dimension_values ORDER BY dimension, code"):
        vals.setdefault(r["dimension"], []).append(r)
    used = {r["d"]: r["n"] for r in db.fetch_all(
        "SELECT d, count(*) n FROM gl_account_dims a, LATERAL (SELECT a.dimension d) x WHERE a.rule='REQUIRED' GROUP BY 1")}
    for d in dims:
        d["values"] = vals.get(d["code"], [])
        d["required_on"] = used.get(d["code"], 0)
    return dims


def save_dimension(code: str, body: dict, by: str | None) -> dict:
    by = _user(by)
    if code not in DIMENSIONS:
        raise HTTPException(404, f"Unknown dimension {code}")
    cur = db.fetch_one("SELECT * FROM gl_dimensions WHERE code=%s", (code,))
    label = (body.get("label") or cur["label"]).strip()
    closed = bool(body.get("closed_list", cur["closed_list"]))
    if closed and not db.fetch_one("SELECT 1 x FROM gl_dimension_values WHERE dimension=%s AND active LIMIT 1", (code,)):
        raise HTTPException(400, f"Add values to {label} before limiting it to a closed list")
    db.execute("UPDATE gl_dimensions SET label=%s, active=%s, closed_list=%s, updated_by=%s, updated_at=now() WHERE code=%s",
               (label, bool(body.get("active", cur["active"])), closed, by, code))
    _audit(by, "GL_DIMENSION", code, None, {"label": label, "active": body.get("active", cur["active"]), "closed_list": closed})
    return next(d for d in dimensions() if d["code"] == code)


def save_value(dim: str, body: dict, by: str | None) -> dict:
    by = _user(by)
    if dim not in DIMENSIONS:
        raise HTTPException(404, f"Unknown dimension {dim}")
    code = (body.get("code") or "").strip()
    if not code:
        raise HTTPException(400, "Give the value a code")
    db.execute("""INSERT INTO gl_dimension_values (dimension, code, name, active, updated_by) VALUES (%s,%s,%s,%s,%s)
                  ON CONFLICT (dimension, code) DO UPDATE SET name=EXCLUDED.name, active=EXCLUDED.active, updated_by=EXCLUDED.updated_by, updated_at=now()""",
               (dim, code, body.get("name") or code, bool(body.get("active", True)), by))
    return {"dimension": dim, "code": code}


def sync_values(by: str | None) -> dict:
    """Add every value already used on ledger lines (scheme, zone, department from billing ...) to its list."""
    by = _user(by)
    added = 0
    for d in DIMENSIONS:
        n = db.execute(f"""INSERT INTO gl_dimension_values (dimension, code, name, updated_by)
                           SELECT DISTINCT %s, {d}, {d}, %s FROM gl_posting_lines WHERE {d} IS NOT NULL AND {d} <> ''
                           ON CONFLICT DO NOTHING""", (d, by))
        added += n or 0
    return {"added": added}


# ------------------------------------------------------------------------------------------------ checking lines
def check_lines(lines: list[dict], manual: bool = False, allow_controls: bool = False):
    """Every rule of the chart on the lines of one event. Raises 400 naming the first lines that break a rule.
    manual: a manual journal (control accounts refused unless allow_controls, for opening balances and year-end)."""
    nos = sorted({l["account_no"] for l in lines})
    accts = {a["account_no"]: a for a in db.fetch_all(
        "SELECT account_no, name, kind, blocked, direct_posting FROM gl_accounts WHERE account_no = ANY(%s)", (nos,))}
    rules: dict[str, dict[str, str]] = {}
    for r in db.fetch_all("SELECT account_no, dimension, rule FROM gl_account_dims WHERE account_no = ANY(%s)", (nos,)):
        rules.setdefault(r["account_no"], {})[r["dimension"]] = r["rule"]
    dims = {d["code"]: d for d in db.fetch_all("SELECT code, label, active, closed_list FROM gl_dimensions")}
    closed = {d for d, x in dims.items() if x["closed_list"]}
    values = {}
    if closed:
        for r in db.fetch_all("SELECT dimension, code FROM gl_dimension_values WHERE active AND dimension = ANY(%s)", (sorted(closed),)):
            values.setdefault(r["dimension"], set()).add(r["code"])
    errors = []
    for i, l in enumerate(lines, 1):
        no = l["account_no"]
        a = accts.get(no)
        if not a:
            errors.append(f"line {i}: account {no} is not in the chart of accounts")
            continue
        if a["kind"] != "POSTING":
            errors.append(f"line {i}: {no} ({a['name']}) is a {a['kind'].lower()} line, not a posting account")
        if a["blocked"]:
            errors.append(f"line {i}: {no} ({a['name']}) is blocked")
        if manual and not allow_controls and not a["direct_posting"]:
            errors.append(f"line {i}: {no} ({a['name']}) is a control account: only its source module posts to it")
        for d, x in dims.items():
            v = (l.get(d) or "").strip() if isinstance(l.get(d), str) else l.get(d)
            r = rules.get(no, {}).get(d)
            if r == "REQUIRED" and x["active"] and not v:
                errors.append(f"line {i}: {no} needs a {x['label'].lower()}")
            if r == "BLOCKED" and v:
                errors.append(f"line {i}: {no} takes no {x['label'].lower()}")
            if v and not x["active"]:
                errors.append(f"line {i}: {x['label']} is switched off")
            if v and d in closed and v not in values.get(d, set()):
                errors.append(f"line {i}: {v} is not on the list of {x['label'].lower()} values")
        if len(errors) >= 8:
            break
    if errors:
        raise HTTPException(400, "; ".join(errors[:8]))


def labels() -> dict:
    return {d["code"]: d["label"] for d in db.fetch_all("SELECT code, label FROM gl_dimensions WHERE active ORDER BY sort")}


# ------------------------------------------------------------------------------------------------ settings
SETTING_DEFAULTS = {"retained_earnings": "P-3000", "opening_difference": "P-9998"}


def setting(key: str) -> str:
    r = db.fetch_one("SELECT value FROM gl_settings WHERE key=%s", (f"account:{key}",))
    return (r["value"] if r else None) or SETTING_DEFAULTS[key]


def account_settings() -> dict:
    return {k: setting(k) for k in SETTING_DEFAULTS}


def save_account_settings(body: dict, by: str | None) -> dict:
    import json
    by = _user(by)
    for k, v in body.items():
        if k not in SETTING_DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        a = account(v)
        if a["kind"] != "POSTING" or a["class"] != "EQUITY":
            raise HTTPException(400, f"{v} must be an equity posting account")
        db.execute("""INSERT INTO gl_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                   (f"account:{k}", json.dumps(v), by))
    return account_settings()


def _audit(by, action, entity, period, detail):
    log(by, action, entity, detail)


def log(by: str, action: str, entity: str | None, detail=None):
    """The ledger's change log (gl_change_log): what changed, by whom, old and new values."""
    import json
    db.execute("INSERT INTO gl_change_log (by_user, action, entity, detail) VALUES (%s,%s,%s,%s)",
               (by, action, entity, json.dumps(detail, default=str) if detail is not None else None))


def change_log(entity: str | None = None, limit: int = 200) -> list[dict]:
    return db.fetch_all("""SELECT * FROM gl_change_log WHERE (%(e)s::text IS NULL OR entity=%(e)s) ORDER BY id DESC LIMIT %(n)s""",
                        {"e": entity, "n": limit})
