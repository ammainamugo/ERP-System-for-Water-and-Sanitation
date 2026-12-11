"""PSASB reporting templates as versioned frameworks.

PSASB issues the IFRS reporting templates for public water companies as Word documents, revised
most years (quarterly and annual). Between issues lines are reworded ("Trade and receivable" ->
"Trade and Other Receivables"), notes renumbered (PPE 20 -> 19), lines added (current and
non-current investments) or dropped.

A template is read into a framework: the statements (profit or loss, financial position, cash flows,
comparison of budget and actual) and the line items of the notes behind them, each line with a
stable key. When a new issue is loaded it is compared with the framework in force: a line that
matches an earlier one (same statement and section, same or similar wording) keeps that line's key,
so the accounts mapped to it carry over; new, reworded and renumbered lines are marked for review.
"""
import difflib
import io
import re

from fastapi import HTTPException

from .. import db

STATEMENTS = [
    ("SOPL", re.compile(r"statement of (comprehensive income|profit or loss)", re.I)),
    ("SOFP", re.compile(r"statement of financial position", re.I)),
    ("SOCE", re.compile(r"statement of changes in equity", re.I)),
    ("SOCF", re.compile(r"statement of cash ?flows", re.I)),
    ("BUDGET", re.compile(r"comparison of budget", re.I)),
]
SECTION_CODES = {
    "revenue": "REV", "expenses": "EXP", "other comprehensive income": "OCI",
    "non-current assets": "NCA", "current assets": "CA", "capital and reserves": "EQ",
    "non-current liabilities": "NCL", "current liabilities": "CL", "assets": "A", "equity and liabilities": "EL",
    "cash flows from operating activities": "OPS", "receipts": "REC", "payments": "PAY",
    "cash flows from investing activities": "INV", "cash flows from financing activities": "FIN",
    "expenses ": "EXP",
}
SECTION_CODES = {re.sub(r"[^a-z0-9 ]", "", k.strip()): v for k, v in SECTION_CODES.items()}
SECTION_NAME = {v: k for k, v in SECTION_CODES.items()}
NATURE = {"REV": "INCOME", "EXP": "EXPENSE", "NCA": "ASSET", "CA": "ASSET", "EQ": "EQUITY", "NCL": "LIABILITY",
          "CL": "LIABILITY"}


def slug(s: str) -> str:
    s = re.sub(r"\(.*?\)", "", s or "")
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    return s[:60] or "LINE"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", (s or "").lower().replace("&", "and"))).strip()


def _blocks(document):
    """Paragraph texts and tables in document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for el in document.element.body.iterchildren():
        tag = el.tag.split("}")[1]
        if tag == "p":
            t = Paragraph(el, document).text.strip()
            if t:
                yield "p", t
        elif tag == "tbl":
            yield "t", Table(el, document)


def _rows(table):
    out = []
    for r in table.rows:
        cells = []
        for c in r.cells:
            t = c.text.strip().replace("\n", " ")
            if not cells or cells[-1] != t:
                cells.append(t)
        out.append(cells)
    return out


def parse_docx(content: bytes):
    """Lines of the main statements and their notes: [{key, statement, label, note_ref, parent_key, kind, nature,
    formula, sort}]."""
    try:
        import docx
    except ImportError:  # pragma: no cover
        raise HTTPException(500, "Reading PSASB Word templates needs the python-docx package (pip install python-docx).") from None
    d = docx.Document(io.BytesIO(content))
    lines, sort = [], 0
    recent = []
    stmt_lines = {}             # normalized label -> statement line (for matching notes)
    in_notes = False
    for kind, obj in _blocks(d):
        if kind == "p":
            recent = (recent + [obj])[-4:]
            if re.match(r"^notes to the (quarterly )?financial statements", obj, re.I):
                in_notes = True
            continue
        rows = _rows(obj)
        heading = " ".join(recent[-2:])
        st = next((code for code, rx in STATEMENTS if rx.search(heading)), None)
        if st and not in_notes and not any(l["statement"] == st for l in lines):
            got = _statement(st, rows, sort)
            lines += got
            sort += len(got) + 1
            for l in got:
                if l["kind"] == "LINE" and st in ("SOPL", "SOFP"):
                    stmt_lines.setdefault(norm(l["label"]), l)
        elif in_notes and recent:
            title = re.sub(r"^\d+\s*(\([a-z]\)|[a-z]\))?\.?\s*", "", recent[-1]).strip()
            parent = _match_statement_line(title, stmt_lines)
            if parent and not any(l.get("parent_key") == parent["key"] for l in lines):
                got = _note(parent, title, rows, sort)
                lines += got
                sort += len(got) + 1
        recent = []
    if not any(l["statement"] == "SOPL" for l in lines) or not any(l["statement"] == "SOFP" for l in lines):
        raise HTTPException(400, "This document does not look like a PSASB reporting template: the statement of profit or "
                                 "loss and the statement of financial position were not found.")
    return lines


def _match_statement_line(title, stmt_lines):
    t = norm(title)
    if not t or len(t) < 4:
        return None
    if t in stmt_lines:
        return stmt_lines[t]
    best = difflib.get_close_matches(t, list(stmt_lines), n=1, cutoff=0.82)
    return stmt_lines[best[0]] if best else None


def _is_amount(s):
    return bool(re.match(r"^\(?x+\)?%?$|^-$|^[a-c]$|^c=a\+b$", (s or "").strip().lower()))


def _statement(st, rows, sort0):
    out, section, section_lines, totals_in_group = [], "", [], []
    seen = set()
    for r in rows:
        if not r or not r[0].strip():
            continue
        label = r[0].strip()
        rest = [c for c in r[1:] if c.strip()]
        low = norm(label)
        if low in ("kshs", "description", "notes", "note"):
            continue
        note = next((c for c in r[1:2] if re.match(r"^\d{1,2}\s*[a-z]?$|^\d{1,2}\s*\([a-z]\)$", c.strip())), None)
        has_amount = any(_is_amount(c) for c in rest) or bool(note)
        code = SECTION_CODES.get(low)
        if code and not has_amount:
            if code in ("A", "EL"):
                totals_in_group = []
            section, section_lines = code, []
            out.append(dict(key=f"{st}.{code}", statement=st, label=label, note_ref=None, kind="HEADING",
                            nature=NATURE.get(code), formula=None))
            continue
        if not has_amount and not label.lower().startswith(("total", "profit", "increase", "cash")):
            out.append(dict(key=f"{st}.{section}.H_{slug(label)}", statement=st, label=label, note_ref=None, kind="HEADING",
                            nature=NATURE.get(section), formula=None))
            continue
        key = f"{st}.{section or 'X'}.{slug(label)}"
        while key in seen:
            key += "_2"
        seen.add(key)
        kind, formula = "LINE", None
        if low.startswith("total") or (section and SECTION_NAME.get(section) == low):
            kind = "TOTAL"
            if low in ("total assets", "total equity and liabilities"):
                formula = "+".join(totals_in_group)
            else:
                formula = "+".join(section_lines) or None
                totals_in_group.append(key)
            section_lines = []
        elif re.match(r"profit\s*/?\s*\(?loss\)?\s*before tax", low) or low.startswith("profit or loss") and st == "BUDGET":
            kind = "TOTAL"
            rev = next((l["key"] for l in out if l["kind"] == "TOTAL" and ".REV." in l["key"]), None)
            exp = next((l["key"] for l in out if l["kind"] == "TOTAL" and ".EXP." in l["key"]), None)
            formula = f"{rev}-{exp}" if rev and exp else None
        elif re.match(r"profit\s*/?\s*\(?loss\)?\s*after tax", low):
            kind = "TOTAL"
            pbt = next((l["key"] for l in out if re.search(r"BEFORE_TAX", l["key"])), None)
            tax = next((l["key"] for l in out if "INCOME_TAX" in l["key"]), None)
            pat = next((l["key"] for l in out if re.search(r"AFTER_TAX", l["key"])), None)
            formula = pat if pat else (f"{pbt}-{tax}" if pbt and tax else pbt)
            section_lines.append(key)
        elif low.startswith("total comprehensive income"):
            kind, formula = "TOTAL", "+".join(section_lines) or None
        elif st == "SOCF" and low.startswith(("net cash", "increase", "cash and cash equivalents at end", "cash & cash equivalents at end")):
            kind = "TOTAL"
        else:
            section_lines.append(key)
        out.append(dict(key=key, statement=st, label=label, note_ref=(note or "").replace(" ", "") or None,
                        kind=kind, nature=NATURE.get(section), formula=formula))
    for i, l in enumerate(out):
        l["sort"] = sort0 + i
        l.setdefault("parent_key", None)
    return out


def _note(parent, title, rows, sort0):
    out, seen = [], set()
    for r in rows:
        if not r:
            continue
        label = r[0].strip() or (r[1].strip() if len(r) > 1 else "")
        low = norm(label)
        if not label or low in ("description", "kshs", "") or low.startswith(("total", "[", "net ")) or label.startswith("["):
            continue
        if re.match(r"^(current|previous|comparative)\s+(year|period)|^(period|year) ended|^as at", low) or "20xx" in low \
                or len(label) > 90 or low in ("xxx", "x"):
            continue
        key = f"N.{parent['key']}.{slug(label)}"
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(key=key, statement="NOTE", label=label, note_ref=parent.get("note_ref"), parent_key=parent["key"],
                        kind="LINE", nature=parent.get("nature"), formula=None, sort=sort0 + len(out)))
    return out


# ------------------------------------------------------------------ store, compare, activate
def frameworks():
    return db.fetch_all("""SELECT f.*, (SELECT count(*) FROM rf_lines l WHERE l.framework_id = f.id) lines,
                                  (SELECT count(*) FROM rf_lines l WHERE l.framework_id = f.id AND l.change IS NOT NULL) changes
                           FROM rf_frameworks f ORDER BY from_fy DESC, kind, id DESC""")


def framework(fid: int):
    f = db.fetch_one("SELECT * FROM rf_frameworks WHERE id=%s", (fid,))
    if not f:
        raise HTTPException(404, "Reporting template not found")
    f["lines"] = db.fetch_all("SELECT * FROM rf_lines WHERE framework_id=%s ORDER BY sort", (fid,))
    return f


def active(kind: str, fy: int):
    return db.fetch_one("SELECT * FROM rf_frameworks WHERE kind=%s AND status='ACTIVE' AND from_fy <= %s "
                        "ORDER BY from_fy DESC, id DESC LIMIT 1", (kind, fy))


def load(content: bytes, filename: str, kind: str, from_fy: int, name: str | None, by: str | None, based_on: int | None = None):
    lines = parse_docx(content)
    base = based_on or (active(kind, from_fy) or active("ANNUAL" if kind == "QUARTERLY" else "QUARTERLY", from_fy) or {}).get("id")
    if base:
        lines = carry_keys(lines, framework(base)["lines"])
    code = f"PSASB-WSP-{kind}-{from_fy}-{str(from_fy + 1)[2:]}"
    n = 1
    while db.fetch_one("SELECT 1 FROM rf_frameworks WHERE code=%s", (code if n == 1 else f"{code}-v{n}",)):
        n += 1
    code = code if n == 1 else f"{code}-v{n}"
    with db.connect() as conn:
        fid = conn.execute(
            "INSERT INTO rf_frameworks (code, name, kind, from_fy, status, source_file, based_on, created_by) "
            "VALUES (%s,%s,%s,%s,'DRAFT',%s,%s,%s) RETURNING id",
            (code, name or f"PSASB {kind.title()} IFRS template - water services providers FY{from_fy}/{str(from_fy + 1)[2:]}",
             kind, from_fy, filename, base, by)).fetchone()[0]
        for l in lines:
            conn.execute("INSERT INTO rf_lines (framework_id, key, statement, label, note_ref, parent_key, kind, nature, sort, change) "
                         "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                         (fid, l["key"], l["statement"], l["label"], l.get("note_ref"), l.get("parent_key"), l["kind"],
                          l.get("nature"), l["sort"], l.get("change")))
    _store_formulas(fid, lines)
    if base:
        carry_entity_lines(base, fid)
    return framework(fid)


def carry_entity_lines(base: int, fid: int):
    """Lines the organisation added to the earlier template come along, after the same line as before and
    included in the same total."""
    old = framework(base)["lines"]
    new_keys = {l["key"] for l in framework(fid)["lines"]}
    for i, l in enumerate(old):
        if l["change"] != "ENTITY" or l["key"] in new_keys:
            continue
        prev = next((o["key"] for o in reversed(old[:i]) if o["key"] in new_keys and o["statement"] == l["statement"]
                     and o["kind"] != "HEADING"), None)
        add_line(fid, {"label": l["label"], "statement": l["statement"], "parent_key": l["parent_key"],
                       "note_ref": l["note_ref"], "after": prev if l["statement"] != "NOTE" else None})
        new_keys.add(l["key"])


def _store_formulas(fid, lines):
    db.execute("CREATE TABLE IF NOT EXISTS rf_formulas (framework_id INTEGER, key TEXT, formula TEXT, PRIMARY KEY (framework_id, key))")
    for l in lines:
        if l.get("formula"):
            db.execute("INSERT INTO rf_formulas VALUES (%s,%s,%s) ON CONFLICT (framework_id, key) DO UPDATE SET formula=EXCLUDED.formula",
                       (fid, l["key"], l["formula"]))


def formulas(fid: int) -> dict:
    db.execute("CREATE TABLE IF NOT EXISTS rf_formulas (framework_id INTEGER, key TEXT, formula TEXT, PRIMARY KEY (framework_id, key))")
    return {r["key"]: r["formula"] for r in db.fetch_all("SELECT key, formula FROM rf_formulas WHERE framework_id=%s", (fid,))}


def carry_keys(new, old):
    """Give each new line the key of the matching line of the earlier framework and mark the differences."""
    by_stmt = {}
    for o in old:
        by_stmt.setdefault((o["statement"], o["key"].rsplit(".", 1)[0] if o["statement"] != "NOTE" else o["parent_key"]), []).append(o)
    remap = {}
    used = set()
    for n in new:
        group = n["key"].rsplit(".", 1)[0] if n["statement"] != "NOTE" else remap.get(n["parent_key"], n["parent_key"])
        cands = [o for o in by_stmt.get((n["statement"], group), []) if o["key"] not in used and o["kind"] == n["kind"]]
        exact = next((o for o in cands if norm(o["label"]) == norm(n["label"])), None)
        match = exact
        if not match and cands:
            labels = [norm(o["label"]) for o in cands]
            best = difflib.get_close_matches(norm(n["label"]), labels, n=1, cutoff=0.6)
            match = cands[labels.index(best[0])] if best else None
        if not match and n["kind"] != "HEADING":
            # moved to another section (e.g. 'Receipts' renamed 'Revenue'): same statement, same wording
            match = next((o for o in old if o["statement"] == n["statement"] and o["kind"] == n["kind"] and o["key"] not in used
                          and norm(o["label"]) == norm(n["label"]) and n["statement"] != "NOTE"), None)
            if match:
                n["change"] = "MOVED"
        old_key = n["key"]
        if n["statement"] == "NOTE" and n["parent_key"] in remap:
            n["parent_key"] = remap[n["parent_key"]]
        if match:
            used.add(match["key"])
            n["key"] = match["key"]
            if n.get("change") == "MOVED":
                pass
            elif not exact:
                n["change"] = "RENAMED"
            elif (match.get("note_ref") or "") != (n.get("note_ref") or "") and n["kind"] == "LINE" and n["statement"] != "NOTE":
                n["change"] = "RENUMBERED"
        elif n["kind"] != "HEADING":
            n["change"] = "NEW"
            if n["statement"] == "NOTE":
                n["key"] = f"N.{n['parent_key']}.{old_key.rsplit('.', 1)[1]}"
        remap[old_key] = n["key"]
    # formulas referring to renamed keys
    for n in new:
        if n.get("formula"):
            n["formula"] = re.sub(r"[A-Z]+(?:\.[A-Z0-9_]+)+", lambda m: remap.get(m.group(0), m.group(0)), n["formula"])
    return new


def compare(fid: int):
    f = framework(fid)
    if not f["based_on"]:
        return {"framework": f, "based_on": None, "new": [], "renamed": [], "renumbered": [], "removed": []}
    old = framework(f["based_on"])
    old_by = {l["key"]: l for l in old["lines"]}
    new_keys = {l["key"] for l in f["lines"]}
    mapped = {r["line_key"] for r in db.fetch_all("SELECT DISTINCT line_key FROM rf_map")}
    out = {"framework": {k: f[k] for k in ("id", "code", "name", "status", "from_fy", "kind")},
           "based_on": {k: old[k] for k in ("id", "code", "name")}, "new": [], "renamed": [], "renumbered": [], "removed": []}
    for l in f["lines"]:
        if l["change"] == "NEW":
            out["new"].append(l)
        elif l["change"] in ("RENAMED", "MOVED"):
            out["renamed"].append({**l, "old_label": old_by.get(l["key"], {}).get("label")})
        elif l["change"] == "RENUMBERED":
            out["renumbered"].append({**l, "old_note": old_by.get(l["key"], {}).get("note_ref")})
    for l in old["lines"]:
        if l["key"] not in new_keys and l["kind"] != "HEADING":
            out["removed"].append({**l, "had_accounts": l["key"] in mapped})
    return out


def activate(fid: int, by: str | None):
    f = framework(fid)
    db.execute("UPDATE rf_frameworks SET status='RETIRED' WHERE kind=%s AND status='ACTIVE' AND from_fy >= %s AND id <> %s",
               (f["kind"], f["from_fy"], fid))
    db.execute("UPDATE rf_frameworks SET status='ACTIVE' WHERE id=%s", (fid,))
    return framework(fid)


def add_line(fid: int, data: dict):
    """An entity-specific line (e.g. 'Capital grants and reserves' under Capital and Reserves)."""
    f = framework(fid)
    after = next((l for l in f["lines"] if l["key"] == data.get("after")), None)
    st = data.get("statement") or (after or {}).get("statement") or "SOFP"
    parent = data.get("parent_key")
    if st == "NOTE" and not after:
        kids = [l for l in f["lines"] if l["parent_key"] == parent]
        after = kids[-1] if kids else next((l for l in f["lines"] if l["key"] == parent), None)
    if st == "NOTE":
        key = f"N.{parent}.{slug(data['label'])}"
        if any(l["key"] == key for l in f["lines"]):
            return key
    else:
        sec = (after["key"].split(".")[1] if after else "X")
        key = f"{st}.{sec}.{slug(data['label'])}"
    sort = (after["sort"] + 0.5) if after else 9999
    db.execute("UPDATE rf_lines SET sort = sort + 1 WHERE framework_id=%s AND sort > %s", (fid, int(sort)))
    db.execute("INSERT INTO rf_lines (framework_id, key, statement, label, note_ref, parent_key, kind, nature, sort, change) "
               "VALUES (%s,%s,%s,%s,%s,%s,'LINE',%s,%s,'ENTITY')",
               (fid, key, st, data["label"], data.get("note_ref"), parent, (after or {}).get("nature"), int(sort) + 1))
    if st == "NOTE":
        return key
    # include it in its section total
    fm = formulas(fid)
    if st != "NOTE" and after:
        sec_prefix = ".".join(after["key"].split(".")[:2]) + "."
        for k, v in fm.items():
            if k.startswith(sec_prefix) and v and after["key"] in v.split("+"):
                db.execute("UPDATE rf_formulas SET formula=%s WHERE framework_id=%s AND key=%s", (v + "+" + key, fid, k))
    return key


BUILTIN = [("ANNUAL", 2025, "Annual-IFRS-template-FY2025-26.docx",
            "PSASB Annual IFRS reporting template - public water companies FY2025/26"),
           ("QUARTERLY", 2026, "Quarterly-IFRS-template-FY2026-27.docx",
            "PSASB Quarterly IFRS reporting template - water services providers FY2026/27")]


def seed_builtin(by="system"):
    """Load the PSASB templates shipped with the system the first time (annual FY2025/26, quarterly FY2026/27)."""
    from pathlib import Path
    from . import mapping
    if db.fetch_one("SELECT 1 FROM rf_frameworks LIMIT 1"):
        return False
    base = None
    folder = Path(__file__).resolve().parent.parent / "assets" / "psasb"
    for kind, fy, fn, name in BUILTIN:
        f = load((folder / fn).read_bytes(), fn, kind, fy, name, by, based_on=base)
        mapping.ensure_entity_lines(f["id"])
        activate(f["id"], by)
        base = f["id"]
    mapping.seed_audited(by)
    return True
