"""Statements straight from the bank, through the integration hub (v4.22).

Connectors (Integrations screen; secrets in the vault, never in settings):
  bank_equity   Equity Bank Jenga API
  bank_kcb      KCB Buni
  bank_coop     Co-operative Bank (Co-op Connect)
  bank_ncba     NCBA
  bank_sim      a simulator: lines queued by tests or the demonstration
Each bank publishes its own statement API; the address, the path and the field names are settings, taken from the bank's
developer documentation when the account is set up (the defaults are placeholders, not a promise of the bank's API). Lines come
back as {date, amount (+ / −), ref, details, payer, balance} and go through the same import as a file: never doubled, continuity
checked, matched automatically.

The job cash_bank_pull runs every six hours for each active cash account with a connector: from the day after its last line
(at most 31 days back) to today.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import date, timedelta

from .. import db
from ..hub import core as hub
from ..hub import vault
from ..hub.core import Connector, Rejected, Unavailable
from . import accounts as A
from . import statements as ST

SIM_LINES: dict[str, list[dict]] = {}          # account number -> lines the simulator returns (tests, demonstration)

_FIELDS = {"base_url": "API address (from the bank's developer portal)", "statement_path": "Statement path (e.g. /accounts/statement)",
           "token_path": "Token path (OAuth client credentials), if the bank uses one", "lines_field": "Field holding the list of lines",
           "date_field": "Date field", "amount_field": "Amount field (signed)", "credit_field": "Credit field (if not signed)",
           "debit_field": "Debit field (if not signed)", "ref_field": "Reference field", "details_field": "Narrative field",
           "balance_field": "Running balance field"}
_DEF = {"lines_field": "transactions", "date_field": "date", "amount_field": "amount", "ref_field": "reference", "details_field": "narrative",
        "balance_field": "balance", "statement_path": "/statement"}


def _num(v) -> float:
    if v in (None, ""):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).replace(",", "").strip()
    neg = t.startswith("-") or t.endswith("-") or t.upper().endswith("DR")
    t = "".join(ch for ch in t if ch.isdigit() or ch == ".")
    return -float(t or 0) if neg else float(t or 0)


def _http(prefix: str):
    def send(c: Connector, s: dict, p: dict, op: str):
        if op != "statement":
            raise Rejected(f"{c.label} does not do {op}")
        base = (s.get("base_url") or "").rstrip("/")
        if not base:
            raise Unavailable(f"{c.label}: the API address is not set")
        key, secret = vault.get(f"{prefix}_API_KEY"), vault.get(f"{prefix}_API_SECRET")
        if not key:
            raise Unavailable(f"{c.label}: {prefix}_API_KEY is not set")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if s.get("token_path"):
            body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": key, "client_secret": secret or ""}).encode()
            tok = json.loads(urllib.request.urlopen(urllib.request.Request(base + s["token_path"], data=body,
                                                                         headers={"Content-Type": "application/x-www-form-urlencoded"}), timeout=20).read())
            headers["Authorization"] = "Bearer " + str(tok.get("access_token") or tok.get("accessToken") or "")
        else:
            headers["Authorization"] = "Bearer " + key
        q = json.dumps({"accountNumber": p["account_no"], "fromDate": p["from"], "toDate": p["to"]}).encode()
        res = json.loads(urllib.request.urlopen(urllib.request.Request(base + (s.get("statement_path") or "/statement"), data=q, headers=headers),
                                                timeout=30).read())
        rows = res
        for part in str(s.get("lines_field") or "transactions").split("."):
            rows = rows.get(part, []) if isinstance(rows, dict) else rows
        out = []
        for r in rows or []:
            if s.get("credit_field") or s.get("debit_field"):
                amt = _num(r.get(s.get("credit_field") or "")) - abs(_num(r.get(s.get("debit_field") or "")))
            else:
                amt = _num(r.get(s.get("amount_field") or "amount"))
            out.append({"date": str(r.get(s.get("date_field") or "date"))[:10], "amount": amt, "ref": r.get(s.get("ref_field") or "reference"),
                        "details": r.get(s.get("details_field") or "narrative"), "balance": r.get(s.get("balance_field") or "balance")})
        return {"lines": out}
    return send


def _sim(c: Connector, s: dict, p: dict, op: str):
    if s.get("simulate_down"):
        raise Unavailable("simulated outage")
    rows = [x for x in SIM_LINES.get(p["account_no"], []) if p["from"] <= str(x["date"])[:10] <= p["to"]]
    return {"lines": rows}


for key, label, prefix in (("bank_equity", "Equity Bank (Jenga API)", "EQUITY_JENGA"), ("bank_kcb", "KCB (Buni)", "KCB_BUNI"),
                           ("bank_coop", "Co-operative Bank (Co-op Connect)", "COOP_CONNECT"), ("bank_ncba", "NCBA", "NCBA_API")):
    hub.register(Connector(key, label, "BANKS", "bank_statements", "IN", secrets=(f"{prefix}_API_KEY", f"{prefix}_API_SECRET"),
                           settings=_FIELDS, defaults=_DEF, send=_http(prefix),
                           note="Statement lines pulled every six hours for the cash accounts that name this connector."))
hub.register(Connector("bank_sim", "Bank statement simulator", "BANKS", "bank_statements", "IN", settings={"simulate_down": "Simulate an outage"},
                       defaults={"simulate_down": False}, send=_sim, note="For tests and demonstrations: returns the lines queued for an account."))


def pull(aid: int, by: str = "system", d0: date | None = None, d1: date | None = None) -> dict:
    a = A.get(aid)
    if not a["connector"]:
        return {"skipped": "no connector"}
    last = db.fetch_one("SELECT max(book_date) d FROM cash_lines WHERE account_id=%s", (aid,))["d"]
    d1 = d1 or date.today()
    d0 = d0 or max(a["opening_date"], (last + timedelta(days=1)) if last else d1 - timedelta(days=31), d1 - timedelta(days=31))
    if d0 > d1:
        return {"skipped": "up to date"}
    try:
        res = hub.call(a["connector"], "statement", {"account_no": a["account_no"] or a["code"], "from": d0.isoformat(), "to": d1.isoformat()})
    except (Unavailable, Rejected) as e:
        return {"error": str(e)}
    lines = (res or {}).get("lines") or []
    # a pull for days already partly held: drop what is held (the same fingerprints) before the import
    return {"from": d0, "to": d1, **ST.import_lines(aid, lines, by, label=a["connector"].upper())}


@hub.job("cash_bank_pull", 6 * 3600, "Bank statements from the banks' APIs")
def _pull_job() -> dict:
    out = {}
    for a in db.fetch_all("SELECT id, code FROM cash_accounts WHERE active AND connector IS NOT NULL"):
        out[a["code"]] = pull(a["id"])
    return out


@hub.job("cash_receipts_sync", 3600, "Customer receipts into the cash book, then automatic matching")
def _sync_job() -> dict:
    from . import book, matching
    res = book.sync_all(7)
    for a in db.fetch_all("SELECT id, code FROM cash_accounts WHERE active AND receipts_channel IS NOT NULL"):
        res[a["code"]]["matched"] = matching.auto(a["id"], sync=False)["matched"]
    return res
