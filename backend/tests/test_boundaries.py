"""v4.0: the CRM module talks to Billing only through its published interface.

Allowed: app.cis.port (Billing's read views and commands), app.cis.docs (the shared document store), app.cis.common (settings,
audit, numbering), app.cis.messaging (SMS outbox), the platform tables (sys_*, portal_*), the billing_api.* views and the
integration.* outbox. Anything else (Billing's own tables or modules) fails the build."""
import ast
import re
from pathlib import Path

CRM = Path(__file__).resolve().parents[1] / "app" / "crm"
ALLOWED_CIS = {"port", "docs", "common", "messaging"}
ALLOWED_TABLES = {"cis_documents"}          # the shared document store (files are owned by the documents service)
TABLE = re.compile(r"\b(cis_[a-z_]+|billing_listing|account_dim|sales|collections|adjustments|tariffs|cfg_[a-z_]+)\b")


def _files():
    return sorted(CRM.glob("*.py"))


def test_crm_imports_only_billing_interface():
    bad = []
    for f in _files():
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                mod = node.module
                if mod == "cis" and node.level == 2:
                    bad += [f"{f.name}: from ..cis import {a.name}" for a in node.names if a.name not in ALLOWED_CIS]
                elif mod.startswith("cis.") and node.level == 2 and mod.split(".")[1] not in ALLOWED_CIS:
                    bad.append(f"{f.name}: from ..{mod}")
                elif mod.startswith("app.cis.") and mod.split(".")[2] not in ALLOWED_CIS:
                    bad.append(f"{f.name}: from {mod}")
    assert not bad, "CRM reaches into Billing internals:\n" + "\n".join(bad)


def test_crm_sql_uses_no_billing_tables():
    """Every string literal in the CRM code (that is where the SQL lives) is checked for Billing's tables."""
    bad = []
    for f in _files():
        for node in ast.walk(ast.parse(f.read_text())):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            sql = node.value
            if not re.search(r"\b(SELECT|FROM|JOIN|INSERT|UPDATE|DELETE)\b", sql):
                continue
            for m in TABLE.finditer(sql):
                name = m.group(1)
                if name in ALLOWED_TABLES or re.search(rf"(crm|billing_api|integration)\.{name}\b", sql):
                    continue
                bad.append(f"{f.name}:{node.lineno}: {name}")
    assert not bad, "CRM SQL touches Billing tables (use app.cis.port / billing_api views):\n" + "\n".join(bad)


def test_port_reads_only_published_views():
    src = (Path(__file__).resolve().parents[1] / "app" / "cis" / "port.py").read_text()
    reads = re.findall(r"FROM\s+([a-z_\.]+)", src)
    assert reads and all(r.startswith("billing_api.") or r == "cis_materials" for r in reads), reads
