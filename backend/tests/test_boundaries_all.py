"""v4.13: module boundaries for every package (baseline v4.12, fix 7).

Each table has one owning package (tests/boundaries_allow.json "owners"). A package that reads or writes another package's
table, or imports another package, is a crossing. Today's crossings are listed in the same file; the test fails when

  * a new crossing appears (call the owner's service instead, or add it to the list in review with a reason),
  * a listed crossing has gone (remove it from the list, so the list only ever shrinks), or
  * a table has no owner (declare one).

Regenerate the list after a deliberate change:  python tests/test_boundaries_all.py --write
"""
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ALLOW = Path(__file__).with_name("boundaries_allow.json")
SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE)\b")
DDL = re.compile(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+(?:\.[a-z_]+)?)", re.I)
WRITE = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([a-z_]+(?:\.[a-z_]+)?)", re.I)


def _pkg(f: Path) -> str:
    rel = f.relative_to(APP).parts
    return rel[0] if len(rel) > 1 else "core"


def _tables() -> list[str]:
    names = set(DDL.findall((APP / "schema.sql").read_text(encoding="utf-8")))
    for f in APP.rglob("*.py"):
        names |= set(DDL.findall(f.read_text(encoding="utf-8")))
    return sorted(n.lower() for n in names)


def scan():
    """(tables touched per package, written per package, packages imported per package)"""
    tables = _tables()
    pat = re.compile(r"(?<![\w.])(" + "|".join(sorted(map(re.escape, tables), key=len, reverse=True)) + r")\b")
    touch, writes, imports = defaultdict(set), defaultdict(lambda: defaultdict(int)), defaultdict(set)
    for f in sorted(APP.rglob("*.py")):
        p, nested = _pkg(f), len(f.relative_to(APP).parts) > 1
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.ImportFrom):
                parts = (n.module or "").split(".")
                tgts = []
                if n.module and n.module.startswith("app."):
                    tgts = [parts[1]]
                elif n.module and ((n.level >= 2 and nested) or (n.level == 1 and not nested)):
                    tgts = [parts[0]]
                elif not n.module and n.level >= 2 and nested:
                    tgts = [a.name for a in n.names]
                for t in tgts:
                    if (APP / t).is_dir() and t != p:
                        imports[p].add(t)
                    elif (APP / f"{t}.py").exists() and p != "core":
                        imports[p].add("core")
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and SQL.search(n.value):
                w = {x.lower() for x in WRITE.findall(n.value)}
                for m in pat.finditer(n.value):
                    t = m.group(1).lower()
                    touch[p].add(t)
                    if t in w:
                        writes[t][p] += 1
    return tables, touch, writes, imports


def current(owners: dict):
    tables, touch, _, imports = scan()
    cross = {p: sorted(t for t in ts if owners.get(t) and owners[t] != p) for p, ts in touch.items()}
    return tables, {p: v for p, v in sorted(cross.items()) if v}, {p: sorted(v) for p, v in sorted(imports.items()) if v}


def _write():
    old = json.loads(ALLOW.read_text()) if ALLOW.exists() else {}
    owners = dict(old.get("owners") or {})
    tables, _, writes, _ = scan()
    for t in tables:                                    # a new table belongs to the package that writes it most
        if t not in owners and writes.get(t):
            owners[t] = max(writes[t].items(), key=lambda kv: kv[1])[0]
    owners = {t: owners[t] for t in sorted(owners) if t in tables}
    _, cross, imports = current(owners)
    ALLOW.write_text(json.dumps({"owners": owners, "tables": cross, "imports": imports}, indent=1) + "\n")
    print(f"{ALLOW.name}: {len(owners)} owners, {sum(map(len, cross.values()))} table crossings, "
          f"{sum(map(len, imports.values()))} import edges")


def _allow():
    return json.loads(ALLOW.read_text())


def _diff(now: dict, allowed: dict, what: str):
    new = [f"{p} -> {x}" for p, xs in now.items() for x in xs if x not in allowed.get(p, [])]
    gone = [f"{p} -> {x}" for p, xs in allowed.items() for x in xs if x not in now.get(p, [])]
    msg = []
    if new:
        msg.append(f"New {what} (go through the owning package's service, or list it in {ALLOW.name}):\n  " + "\n  ".join(new))
    if gone:
        msg.append(f"These {what} are gone; remove them from {ALLOW.name} so the list only shrinks:\n  " + "\n  ".join(gone))
    return msg


def test_every_table_has_an_owner():
    a = _allow()
    tables, _, writes, _ = scan()
    missing = [t for t in tables if t not in a["owners"] and writes.get(t)]
    assert not missing, f"Declare the owning package of these tables in {ALLOW.name} 'owners': {missing}"


def test_no_new_table_crossings():
    a = _allow()
    _, cross, _ = current(a["owners"])
    msg = _diff(cross, a["tables"], "table crossings")
    assert not msg, "\n".join(msg)


def test_no_new_package_imports():
    a = _allow()
    _, _, imports = current(a["owners"])
    msg = _diff(imports, a["imports"], "package imports")
    assert not msg, "\n".join(msg)


if __name__ == "__main__" and "--write" in sys.argv:
    _write()
