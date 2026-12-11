"""Cash accounts: every bank account, M-Pesa paybill / till / B2C float and petty cash box, each tied to one ledger account.

Balances, always two:
  book       the opening balance + every cash book entry (what we say we have)
  statement  the opening balance + every statement line imported (what the bank says), with the bank's own running balance
             beside it, so a missing statement shows up as a gap
Settings (cash_settings): the ledger accounts for bank suspense, charges, interest and imprests, and the matching thresholds.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from ..gl import coa

KINDS = {"BANK": "Bank account", "MPESA_PAYBILL": "M-Pesa paybill", "MPESA_TILL": "M-Pesa till", "MPESA_B2C": "M-Pesa B2C (payouts)",
         "PETTY_CASH": "Petty cash"}
DEFAULTS = {
    "suspense_account": "P-2390",       # money in the bank no one has identified yet
    "charges_account": "P-6910",
    "interest_account": "P-4910",
    "imprest_account": "P-1250",
    "auto_accept": 90,                  # matches scored at or above this are made without a person (when there is one clear best)
    "suggest_from": 35,                 # candidates scored below this are not suggested (amount and day alone score 40)
    "date_window": 5,                   # days either side a statement line may be from its cash book entry
    "receipts_required": True,          # petty cash vouchers and imprest surrenders need their receipts attached
    "imprest_one_at_a_time": True,      # no second imprest while the first is not surrendered
    "minimum_cash": 0,                  # the forecast warns below this
}
CENT = Decimal("0.01")

dms.record("CASH_ACCOUNT", "Cash / bank account", ("cash", "view"), path=lambda r: f"/finance/cash?account={r}")
dms.record("CASH_RECON", "Bank / cash reconciliation", ("cash", "view"), path=lambda r: f"/finance/cash?tab=recons&r={r}")


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT)


def user(by) -> str:
    if isinstance(by, dict):
        by = by.get("username")
    if not by or not str(by).strip():
        raise HTTPException(400, "Enter your name (top right) first: every change is recorded against a person.")
    return str(by).strip()


# ------------------------------------------------------------------------------------------------ settings
def settings() -> dict:
    vals = {r["key"]: r["value"] for r in db.fetch_all("SELECT key, value FROM cash_settings")}
    return {k: vals.get(k, v) for k, v in DEFAULTS.items()}


def setting(key: str):
    return settings()[key]


def save_settings(body: dict, by) -> dict:
    by = user(by)
    for k, v in body.items():
        if k not in DEFAULTS:
            raise HTTPException(400, f"Unknown setting {k}")
        if k.endswith("_account"):
            a = coa.account(str(v))
            if a["kind"] != "POSTING" or a["blocked"]:
                raise HTTPException(400, f"{v} is not an open posting account")
        elif isinstance(DEFAULTS[k], bool):
            v = bool(v)
        else:
            v = float(v)
            if k in ("auto_accept", "suggest_from") and not 0 <= v <= 100:
                raise HTTPException(400, "Scores run from 0 to 100")
        db.execute("""INSERT INTO cash_settings (key, value, updated_by) VALUES (%s,%s,%s)
                      ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=now()""",
                   (k, json.dumps(v), by))
    return settings()


# ------------------------------------------------------------------------------------------------ accounts
def get(aid: int) -> dict:
    a = db.fetch_one("SELECT * FROM cash_accounts WHERE id=%s", (aid,))
    if not a:
        raise HTTPException(404, "Cash account not found")
    return a


def by_channel(channel: str) -> dict | None:
    return db.fetch_one("SELECT * FROM cash_accounts WHERE receipts_channel=%s AND active", (channel,))


def book_balance(aid: int, as_at: date | None = None) -> Decimal:
    a = get(aid)
    r = db.fetch_one("""SELECT coalesce(sum(amount), 0) s FROM cash_book WHERE account_id=%s AND status='ACTIVE' AND entry_date >= %s
                        AND (%s::date IS NULL OR entry_date <= %s)""", (aid, a["opening_date"], as_at, as_at))
    return _d(a["opening_balance"]) + _d(r["s"])


def statement_balance(aid: int, as_at: date | None = None) -> dict:
    """What the bank says: our sum of its lines, its own running balance on the last line, and whether they agree."""
    a = get(aid)
    r = db.fetch_one("""SELECT coalesce(sum(amount), 0) s, max(book_date) last FROM cash_lines WHERE account_id=%s AND book_date >= %s
                        AND status <> 'IGNORED' AND (%s::date IS NULL OR book_date <= %s)""", (aid, a["opening_date"], as_at, as_at))
    ours = _d(a["opening_balance"] if a["statement_opening"] is None else a["statement_opening"]) + _d(r["s"])
    base = _d(a["opening_balance"] if a["statement_opening"] is None else a["statement_opening"])
    last = db.fetch_one("""SELECT id, book_date, balance FROM cash_lines WHERE account_id=%s AND balance IS NOT NULL AND status <> 'IGNORED'
                           AND (%s::date IS NULL OR book_date <= %s) ORDER BY book_date DESC, id DESC LIMIT 1""", (aid, as_at, as_at))
    bank = upto = None
    if last:                       # the bank's balance on its last line, against our sum of the lines up to and including that line
        bank = _d(last["balance"])
        upto = base + _d(db.fetch_one("""SELECT coalesce(sum(amount),0) s FROM cash_lines WHERE account_id=%s AND status <> 'IGNORED' AND book_date >= %s
                                         AND (book_date, id) <= (%s, %s)""", (aid, a["opening_date"], last["book_date"], last["id"]))["s"])
    else:
        st = db.fetch_one("""SELECT closing, period_to FROM cash_statements WHERE account_id=%s AND closing IS NOT NULL AND (%s::date IS NULL OR period_to <= %s)
                             ORDER BY period_to DESC, id DESC LIMIT 1""", (aid, as_at, as_at))
        if st:
            bank = _d(st["closing"])
            upto = base + _d(db.fetch_one("""SELECT coalesce(sum(amount),0) s FROM cash_lines WHERE account_id=%s AND status <> 'IGNORED'
                                             AND book_date BETWEEN %s AND %s""", (aid, a["opening_date"], st["period_to"]))["s"])
    gap = (bank - upto) if bank is not None else None
    return {"balance": ours, "bank_reported": bank, "gap": gap or None, "last_line": r["last"]}


def gl_balance(aid: int, as_at: date | None = None) -> Decimal | None:
    """The ledger account's balance (every posting to it, whoever made it) up to the date."""
    from ..gl import posting
    return posting.account_balance(get(aid)["gl_account_no"], as_at)


def gl_check(aid: int, as_at: date | None = None) -> dict:
    """The cash book against the ledger: their movements since the account started here must agree (the opening balance reaches
    the ledger through the opening journal, not through the cash book)."""
    from datetime import timedelta
    a = get(aid)
    gl_now = gl_balance(aid, as_at)
    gl_move = gl_now - gl_balance(aid, a["opening_date"] - timedelta(days=1))
    book_move = book_balance(aid, as_at) - _d(a["opening_balance"])
    return {"gl_balance": gl_now, "gl_movement": gl_move, "book_movement": book_move, "difference": gl_move - book_move}


def listing(include_inactive: bool = False) -> list[dict]:
    rows = db.fetch_all("""
        SELECT a.*,
               (SELECT count(*) FROM cash_lines l WHERE l.account_id=a.id AND l.status='UNMATCHED') open_lines,
               (SELECT count(*) FROM cash_book b WHERE b.account_id=a.id AND b.status='ACTIVE' AND NOT b.matched) open_entries,
               (SELECT max(period_to) FROM cash_statements s WHERE s.account_id=a.id) last_statement,
               (SELECT row_to_json(r) FROM (SELECT id, as_at, status, difference FROM cash_recons r WHERE r.account_id=a.id
                                             ORDER BY as_at DESC, id DESC LIMIT 1) r) last_recon
        FROM cash_accounts a
        WHERE %s OR a.active ORDER BY a.active DESC, a.kind, a.code""", (include_inactive,))
    names = {g["account_no"]: g["name"] for g in coa.accounts(include_headings=False)} if rows else {}
    for a in rows:
        a["gl_name"] = names.get(a["gl_account_no"])
        a["book_balance"] = book_balance(a["id"])
        sb = statement_balance(a["id"])
        a["statement_balance"], a["bank_reported"], a["statement_gap"] = sb["balance"], sb["bank_reported"], sb["gap"]
        a["low"] = a["low_balance"] is not None and a["book_balance"] < _d(a["low_balance"])
        a["kind_label"] = KINDS.get(a["kind"], a["kind"])
    return rows


def save(body: dict, by, aid: int | None = None) -> dict:
    by = user(by)
    cur = get(aid) if aid else {}
    f = {**cur, **{k: v for k, v in body.items() if k in (
        "code", "name", "kind", "bank", "branch", "account_no", "currency", "gl_account_no", "receipts_channel", "connector", "custodian",
        "float_limit", "expense_limit", "low_balance", "opening_balance", "statement_opening", "opening_date", "active")}}
    f["code"] = (f.get("code") or "").strip().upper()
    if not f["code"] or not (f.get("name") or "").strip():
        raise HTTPException(400, "Give the account a code and a name")
    if f.get("kind") not in KINDS:
        raise HTTPException(400, "Kind is one of " + ", ".join(KINDS))
    g = coa.account(f.get("gl_account_no") or "")
    if g["kind"] != "POSTING" or g["class"] != "ASSET":
        raise HTTPException(400, f"{g['account_no']} must be an asset posting account (the ledger account this money sits in)")
    clash = db.fetch_one("SELECT code FROM cash_accounts WHERE gl_account_no=%s AND id <> %s AND active", (g["account_no"], aid or 0))
    if clash:
        raise HTTPException(409, f"{g['account_no']} is already the ledger account of {clash['code']}: each cash account has its own")
    f["receipts_channel"] = (f.get("receipts_channel") or None) and str(f["receipts_channel"]).upper()
    if f["receipts_channel"] and f["receipts_channel"] not in ("MPESA", "BANK"):
        raise HTTPException(400, "Customer receipts land in M-Pesa or bank")
    if f["kind"] == "PETTY_CASH":
        if not f.get("custodian") or not f.get("float_limit"):
            raise HTTPException(400, "Petty cash needs a custodian and a float")
        if f.get("expense_limit") and _d(f["expense_limit"]) > _d(f["float_limit"]):
            raise HTTPException(400, "The most one voucher may spend cannot be more than the float")
        f["receipts_channel"] = None
    if aid and (_d(cur["opening_balance"]) != _d(f.get("opening_balance")) or str(cur["opening_date"]) != str(f.get("opening_date"))[:10]
                or (cur["statement_opening"] is None) != (f.get("statement_opening") in (None, ""))
                or cur["statement_opening"] is not None and _d(cur["statement_opening"]) != _d(f.get("statement_opening"))):
        if db.fetch_one("SELECT 1 FROM cash_recons WHERE account_id=%s AND status='APPROVED'", (aid,)):
            raise HTTPException(409, "The opening balance cannot change after a reconciliation has been signed off")
    vals = (f["code"], f["name"].strip(), f["kind"], f.get("bank"), f.get("branch"), f.get("account_no"), f.get("currency") or "KES",
            g["account_no"], f["receipts_channel"], f.get("connector") or None, f.get("custodian"), f.get("float_limit") or None,
            f.get("expense_limit") or None, f.get("low_balance") or None, f.get("opening_balance") or 0,
            None if f.get("statement_opening") in (None, "") else f["statement_opening"], f.get("opening_date") or date.today(), bool(f.get("active", True)))
    try:
        if aid:
            db.execute("""UPDATE cash_accounts SET code=%s, name=%s, kind=%s, bank=%s, branch=%s, account_no=%s, currency=%s, gl_account_no=%s,
                          receipts_channel=%s, connector=%s, custodian=%s, float_limit=%s, expense_limit=%s, low_balance=%s, opening_balance=%s,
                          statement_opening=%s, opening_date=%s, active=%s WHERE id=%s""", vals + (aid,))
        else:
            aid = db.fetch_one("""INSERT INTO cash_accounts (code, name, kind, bank, branch, account_no, currency, gl_account_no, receipts_channel,
                                  connector, custodian, float_limit, expense_limit, low_balance, opening_balance, statement_opening, opening_date, active,
                                  created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", vals + (by,))["id"]
    except Exception as e:  # noqa: BLE001
        if "ux_cash_receipts_channel" in str(e):
            raise HTTPException(409, f"Another account already takes the customer receipts of {f['receipts_channel']}") from None
        if "cash_accounts_code_key" in str(e):
            raise HTTPException(409, f"{f['code']} is already used") from None
        raise
    return get(aid)
