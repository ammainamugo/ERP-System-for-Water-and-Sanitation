"""Chart-of-accounts mapping: each ERP account to a budget line and to a PSASB reporting line.

Mappings are kept by line *key*, not by template version, so they survive a new PSASB template:
a renamed line keeps its key, and only new or removed lines need attention.

Seeds: the mapping NAIVAWASCO used in the FY2025/26 financial statements workbook ('LINKING TB' and
NOTES sheets), the budget lines of the FY2026/27 budget, and rules by account number and name for
accounts that the workbook did not list. Every suggestion can be changed on the Chart of accounts page.
"""
import difflib
import json
import re
from pathlib import Path

from .. import db
from . import frameworks as F

SEED = Path(__file__).resolve().parent.parent / "assets" / "gl_seed.json"

# ------------------------------------------------------------------ budget lines
BUDGET_RULES = [  # (account number or prefix, budget line code)
    ("1001110", "R-WATER"), ("1001120", "R-WATER"), ("1001150", "R-WATER"), ("1001132", "R-KIOSK"), ("1001270", "R-KIOSK"),
    ("1001135", "R-BULK"), ("1001200", "R-SEWER"), ("1001205", "R-SEWER"), ("1001260", "R-LEVY"),
    ("1001180", "R-CONN-W"), ("1001220", "R-CONN-S"), ("1001171", "R-RECON-W"), ("1001172", "R-RECON-S"),
    ("1001210", "R-UNBLOCK"), ("1001240", "R-EXH-CU"), ("1001160", "R-MISC"), ("1001230", "R-MISC"), ("1001235", "R-MISC"),
    ("1001266", "R-MISC"), ("1001278", "R-MISC"), ("1001279", "R-MISC"), ("1001140", "O-METERTEST"),
    ("1001245", "O-SURCH"), ("1001277", "O-SURCH"), ("1001281", "O-RENT"), ("1001275", "O-INTEREST"),
    ("1001250", "O-MATERIAL"), ("1001282", "O-ADJUST"), ("100128", "O-GRANTS"), ("100129", "O-GRANTS"), ("1002000", "O-RENT"),
    ("6000110", "C-FURNITURE"), ("6000255", "C-ICT"), ("6000620", "C-MOTORBIKES"), ("1002", "O-RENT"),
    ("2001000", "E-ELEC-W"), ("2001050", "E-ELEC-S"), ("2002000", "E-CHEM"), ("2004401", "E-ABSTRACT"),
    ("2004402", "E-EFFLUENT"), ("2004200", "E-CHEM"), ("2100010", "E-RM-PROD"), ("2100020", "E-RM-STP"),
    ("2100030", "E-SEWERLINES"), ("2100040", "E-RM-DIST"), ("2100100", "E-MAT"), ("2100900", "E-FUELGEN"),
    ("3001100", "E-SAL"), ("3001200", "E-CASUAL"), ("3001201", "E-INTERN"), ("3001301", "E-NSSF"), ("3001302", "E-PENSION"),
    ("3001304", "E-HOUSING"), ("3001303", "E-BONUS"), ("3001305", "E-BONUS"), ("3002010", "E-LEAVE"), ("3002", "E-ALLOW"),
    ("3003100", "E-OT"), ("3003300", "E-GRATUITY"), ("3100101", "E-TRAINING"), ("3100103", "E-INTWATER"),
    ("3100205", "E-AGM"), ("31002", "E-BOARD"), ("3100301", "E-CONF"), ("3100303", "E-TRAVEL"), ("3100305", "E-ENTERTAIN"),
    ("3100401", "E-ELEC-OFF"), ("3100402", "E-RENT"), ("3100403", "E-SECURITY"), ("3100404", "E-INSURANCE"),
    ("3100405", "E-STATIONERY"), ("3100407", "E-WELFARE"), ("3100408", "E-RM-OFF"), ("3100409", "E-CSR"),
    ("3100410", "E-TARIFF"), ("3100421", "E-POSTAGE"), ("310042", "E-TEL"), ("31005", "E-COMPUTER"),
    ("3100602", "E-ENFORCE"), ("3100603", "E-ENFORCE"), ("3100605", "E-ADVERT"), ("3100608", "E-SMS"),
    ("3100609", "E-MARKETING"), ("3100701", "E-AUDIT"), ("3100702", "E-LEGAL"), ("3100703", "E-LEGAL"),
    ("3100801", "E-REGLEVY"), ("3100802", "E-SUBS"), ("3100804", "E-WASREB"), ("3100805", "E-MEMBER"),
    ("310091", "E-MV"), ("310092", "E-MCYCLE"), ("310095", "E-EXH-OPS"), ("3101050", "E-WELFARE"),
    ("3103115", "E-PROJECT"), ("3103120", "E-RAPLANDS"), ("4100", "E-DEPREC"), ("4200100", "E-BANK"),
    ("42002", "E-BANK"), ("4200300", "E-INTEREST"), ("4300100", "E-PROV-BD"), ("4300205", "E-PROV-VAT"),
    ("4300155", "E-ENFORCE"),
]


def budget_suggest(no: str, name: str, codes: dict, cls: str = "EXPENSE") -> str | None:
    for pre, code in sorted(BUDGET_RULES, key=lambda r: -len(r[0])):
        if no.startswith(pre) and code in codes:
            return code
    if cls not in ("INCOME", "EXPENSE"):
        return None     # balance-sheet accounts only by explicit rule (capital expenditure)
    # by name against the budget line names
    names = {F.norm(v): k for k, v in codes.items()}
    best = difflib.get_close_matches(F.norm(name), list(names), n=1, cutoff=0.75)
    return names[best[0]] if best else None


# ------------------------------------------------------------------ PSASB lines
# (prefix, statement-line slug words, note-line words) - the note line is looked for under the statement line
PSASB_RULES = [
    ("10011", "OPERATING_REVENUE", None), ("100128", "GRANTS_INCOME", None), ("100129", "GRANTS_INCOME", None), ("1001275", "FINANCE_INCOME", None),
    ("1001250", "OTHER_INCOME", None), ("1001281", "OTHER_INCOME", "rental income"), ("1001245", "OTHER_INCOME", None),
    ("1001277", "OTHER_INCOME", None), ("1001282", "OPERATING_REVENUE", None), ("1002", "OTHER_INCOME", None),
    ("1001", "OPERATING_REVENUE", None),
    ("20", "GENERAL_AND_OPERATIONS_EXPENSES", None), ("21", "MAINTENANCE_EXPENSES", None), ("2100100", "GENERAL_AND_OPERATIONS_EXPENSES", None),
    ("2100900", "GENERAL_AND_OPERATIONS_EXPENSES", "fuel oil lubricants and gases"),
    ("300", "STAFF_COSTS", None), ("31002", "BOARD_EXPENSES", None), ("3100408", "MAINTENANCE_EXPENSES", None),
    ("31005", "MAINTENANCE_EXPENSES", None), ("3100914", "MAINTENANCE_EXPENSES", None), ("3100922", "MAINTENANCE_EXPENSES", None),
    ("3100958", "MAINTENANCE_EXPENSES", None), ("31", "GENERAL_AND_OPERATIONS_EXPENSES", None),
    ("4100", "DEPRECIATION_AND_AMORTIZATION_EXPENSES", None), ("42", "FINANCE_COSTS", None),
    ("4300", "GENERAL_AND_OPERATIONS_EXPENSES", None), ("4", "GENERAL_AND_OPERATIONS_EXPENSES", None),
    ("60", "PROPERTY_PLANT_AND_EQUIPMENT", None),
    ("7000250", "BANK_AND_CASH_BALANCES", "cash in hand"),
    # fixed deposits and the unit trust are cash equivalents in NAIVAWASCO's audited statements
    ("7000461", "BANK_AND_CASH_BALANCES", "fixed deposit"), ("7000459", "BANK_AND_CASH_BALANCES", "fixed deposit"),
    ("7000466", "BANK_AND_CASH_BALANCES", None),
    ("7000350", "TRADE", "staff receivables"), ("7000610", "TRADE", "staff receivables"), ("7000480", "TRADE", "trade receivables"),
    ("7000496", "TRADE", "other receivables"), ("7000600", "TRADE", "deposits and prepayments"), ("7000200", "TRADE", "other receivables"),
    ("7000620", "TRADE", "deposits and prepayments"), ("70004", "BANK_AND_CASH_BALANCES", "cash at bank"), ("70001", "BANK_AND_CASH_BALANCES", "cash at bank"),
    ("70003", "BANK_AND_CASH_BALANCES", "cash at bank"), ("7", "TRADE", "other receivables"),
    ("8000260", "TRADE", "provision"), ("80001", "REFUNDABLE_DEPOSITS", "customer deposits"), ("8000280", "REFUNDABLE_DEPOSITS", "prepayments by customers"),
    ("8000195", "REFUNDABLE_DEPOSITS", "retention"), ("8000302", "TAXATION", None), ("8000302", "TRADE_AND_OTHER_PAYABLES", "other payables"),
    ("8000301", "TRADE_AND_OTHER_PAYABLES", "other payables"), ("8000255", "TRADE_AND_OTHER_PAYABLES", "other payables"), ("8000800", "NCL.BORROWINGS", None),
    ("80003", "TRADE_AND_OTHER_PAYABLES", "employee payables"), ("8000401", "TRADE_AND_OTHER_PAYABLES", "employee payables"),
    ("8000751", "TRADE_AND_OTHER_PAYABLES", "employee payables"), ("8000900", "TRADE_AND_OTHER_PAYABLES", "employee payables"),
    ("8000200", "TRADE_AND_OTHER_PAYABLES", "trade payables"), ("8000270", "TRADE_AND_OTHER_PAYABLES", "accrued expenses"),
    ("8", "TRADE_AND_OTHER_PAYABLES", "other payables"),
    ("9", "CAPITAL_GRANTS", None),
]
CAPITAL_GRANTS = "Capital grants and reserves"


def _line_index(fid):
    lines = F.framework(fid)["lines"]
    stmt = [l for l in lines if l["statement"] in ("SOPL", "SOFP") and l["kind"] == "LINE"]
    notes = {}
    for l in lines:
        if l["statement"] == "NOTE":
            notes.setdefault(l["parent_key"], []).append(l)
    return stmt, notes


def _find_stmt(stmt, words):
    if "." in words:
        sec, w = words.split(".")
        return next((l for l in stmt if l["key"].split(".")[1] == sec and w in l["key"]), None)
    return next((l for l in stmt if words in l["key"]), None)


def _note_line(notes, parent, text, strict=False):
    cands = notes.get(parent["key"], [])
    if not cands or not text:
        return None
    labels = [F.norm(c["label"]) for c in cands]
    t = F.norm(text)
    if strict:
        return next((c for c, lb in zip(cands, labels) if lb == t or lb.startswith(t + " ")), None)
    hit = next((c for c, lb in zip(cands, labels) if lb.startswith(t) or t in lb), None)
    if hit:
        return hit
    best = difflib.get_close_matches(t, labels, n=1, cutoff=0.72)
    return cands[labels.index(best[0])] if best else None


def psasb_suggest(no: str, name: str, fid: int, idx=None):
    stmt, notes = idx or _line_index(fid)
    for pre, words, note in sorted(PSASB_RULES, key=lambda r: -len(r[0])):
        if not no.startswith(pre):
            continue
        parent = _find_stmt(stmt, words)
        if not parent:
            continue
        nl = _note_line(notes, parent, note or name)
        return (nl or parent)["key"]
    return None


def ensure_entity_lines(fid: int):
    """Lines NAIVAWASCO reports that PSASB's template does not have (added as entity lines)."""
    f = F.framework(fid)
    keys = {l["key"] for l in f["lines"]}
    have = {F.norm(l["label"]) for l in f["lines"]}
    if F.norm(CAPITAL_GRANTS) not in have:
        after = next((l["key"] for l in f["lines"] if l["key"].endswith("ORDINARY_SHARE_CAPITAL")), None)
        F.add_line(fid, {"label": CAPITAL_GRANTS, "statement": "SOFP", "after": after})
    if "capital grants received" not in have:
        after = next((l["key"] for l in f["lines"] if l["statement"] == "SOCF" and "BORROWINGS" in l["key"]), None)
        if after:
            F.add_line(fid, {"label": "Capital grants received", "statement": "SOCF", "after": after})
    return keys


# ------------------------------------------------------------------ store
def maps(account_no: str | None = None):
    return db.fetch_all("SELECT * FROM rf_map" + (" WHERE account_no=%s" if account_no else "") + " ORDER BY account_no",
                        (account_no,) if account_no else None)


def set_map(account_no: str, line_key: str | None, by: str | None):
    db.execute("DELETE FROM rf_map WHERE account_no=%s", (account_no,))
    if line_key:
        db.execute("INSERT INTO rf_map (account_no, line_key, share, updated_by) VALUES (%s,%s,1,%s)", (account_no, line_key, by))


def set_budget_line(account_no: str, code: str | None, by: str | None):
    db.execute("UPDATE gl_accounts SET budget_line=%s, updated_by=%s, updated_at=now() WHERE account_no=%s", (code or None, by, account_no))


def set_class(account_no: str, cls: str | None, by: str | None):
    from .tb import class_of
    if cls:
        db.execute("UPDATE gl_accounts SET class=%s, class_set=TRUE, updated_by=%s WHERE account_no=%s", (cls, by, account_no))
    else:
        db.execute("UPDATE gl_accounts SET class=%s, class_set=FALSE WHERE account_no=%s", (class_of(account_no), account_no))


def _seed():
    try:
        return json.loads(SEED.read_text())
    except Exception:
        return {}


def auto_map(by="system", only_missing=True, fy: int | None = None):
    """Fill missing mappings: the FY2025/26 workbook seed first, then the rules."""
    from ..perf import budget
    fw = F.active("QUARTERLY", fy or 9999) or F.active("ANNUAL", fy or 9999)
    seed = _seed()
    accts = db.fetch_all("SELECT * FROM gl_accounts WHERE kind='POSTING'")
    mapped = {r["account_no"] for r in maps()}
    v = budget.current(fy) if fy else db.fetch_one("SELECT * FROM budget_versions ORDER BY fy DESC, id DESC LIMIT 1")
    codes = {ln["code"]: ln["name"] for ln in budget.lines(v["id"])} if v else {}
    idx = _line_index(fw["id"]) if fw else None
    n_b = n_p = 0
    for a in accts:
        no = a["account_no"]
        if codes and (not a["budget_line"] or not only_missing):
            code = budget_suggest(no, a["name"], codes, a["class"])
            if code:
                set_budget_line(no, code, by)
                n_b += 1
        if fw and (no not in mapped or not only_missing):
            key = None
            s = seed.get("psasb", {}).get(no)
            if s:
                key = _from_seed(s, idx, fw["id"])
            key = key or psasb_suggest(no, a["name"], fw["id"], idx)
            if key:
                set_map(no, key, by)
                n_p += 1
    return {"budget_lines": n_b, "psasb_lines": n_p}


def _from_seed(s, idx, fid=None):
    """s = [note title, line label] from the FY2025/26 workbook. A note line NAIVAWASCO reports that the PSASB
    template does not list (e.g. 'Reconnection fees', each bank account) is added as an entity line."""
    stmt, notes = idx
    title = re.sub(r"^\d+\.?\s*", "", s[0])
    labels = [F.norm(l["label"]) for l in stmt]
    best = difflib.get_close_matches(F.norm(title), labels, n=1, cutoff=0.6)
    if not best:
        return None
    parent = stmt[labels.index(best[0])]
    nl = _note_line(notes, parent, s[1], strict=True)
    if not nl and fid and s[1] and F.norm(s[1]) != F.norm(parent["label"]):
        key = F.add_line(fid, {"label": s[1].strip(" ."), "statement": "NOTE", "parent_key": parent["key"],
                               "note_ref": parent.get("note_ref")})
        nl = {"key": key, "label": s[1], "parent_key": parent["key"]}
        notes.setdefault(parent["key"], []).append(nl)
    return (nl or parent)["key"]


# ------------------------------------------------------------------ audited figures (anchors and comparatives)
def audited(fy: int):
    return {r["line_key"]: float(r["amount"]) for r in db.fetch_all("SELECT * FROM rf_audited WHERE fy=%s", (fy,))}


def set_audited(fy: int, values: dict, source: str, by: str | None):
    with db.connect() as conn:
        for k, v in values.items():
            if v is None or v == "":
                conn.execute("DELETE FROM rf_audited WHERE fy=%s AND line_key=%s", (fy, k))
            else:
                conn.execute("INSERT INTO rf_audited (fy, line_key, amount, source, updated_by) VALUES (%s,%s,%s,%s,%s) "
                             "ON CONFLICT (fy, line_key) DO UPDATE SET amount=EXCLUDED.amount, source=EXCLUDED.source, "
                             "updated_by=EXCLUDED.updated_by, updated_at=now()", (fy, k, float(v), source, by))


def seed_audited(by="system"):
    """Audited FY2024/25 and FY2025/26 statement figures from the reviewed FY2025/26 financial statements."""
    fw = F.active("ANNUAL", 2025) or F.active("QUARTERLY", 2026)
    if not fw:
        return 0
    lines = [l for l in F.framework(fw["id"])["lines"] if l["statement"] in ("SOPL", "SOFP")]
    n = 0
    for fy, rows in _seed().get("audited", {}).items():
        vals = {}
        for st, label, amount in rows:
            cands = [l for l in lines if l["statement"] == st]
            key = _label_key(cands, label)
            if key:
                vals[key] = vals.get(key, 0) + amount
        set_audited(int(fy), vals, "FS FY2025/26 (reviewed)", by)
        n += len(vals)
    return n


def _label_key(cands, label):
    """label may carry a section prefix 'CL|Borrowings'."""
    sec = None
    if "|" in label:
        sec, label = label.split("|")
        cands = [l for l in cands if l["key"].split(".")[1] == sec]
    labels = [F.norm(l["label"]) for l in cands]
    t = F.norm(label)
    if t in labels:
        return cands[labels.index(t)]["key"]
    best = difflib.get_close_matches(t, labels, n=1, cutoff=0.6)
    return cands[labels.index(best[0])]["key"] if best else None
