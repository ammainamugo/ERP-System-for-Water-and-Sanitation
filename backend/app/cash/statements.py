"""Bank and M-Pesa statements in (v4.22).

Readers:
  MT940 / MT942     SWIFT customer statements (every Kenyan bank's host-to-host service): :60F: opening, :61: lines with :86:
                    narratives, :62F: closing, :25: the account
  camt.053 / .052   ISO 20022 XML statements (Bal OPBD / CLBD, Ntry with AcctSvcrRef, EndToEndId, remittance and related parties)
  CSV / Excel       any bank's export, found by its column headings (moved here from the revenue reconciliation, which still
                    uses it): Safaricom's organisation portal, Finacle-style (Equity, Co-op, NCBA, Family), KCB, signed amounts
  API               lines pulled from the bank through the integration hub (banks.py)

Importing never doubles a line: a file already imported is refused (its SHA-256), and each line has a fingerprint (account,
date, amount, reference, narrative, and its occurrence within the file for identical lines), so overlapping statements —
yesterday's MT942 and today's MT940, or a re-downloaded month — add only the lines not yet held. Each statement is checked for
continuity: its opening balance against the closing balance already held, and the bank's running balance line by line.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal

import pandas as pd
from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from . import accounts as A

SYN = {
    "date": ("COMPLETION TIME", "TRAN DATE", "TXN DATE", "TRANSACTION DATE", "POSTING DATE", "BOOKING DATE", "TRANS TIME", "DATE", "VALUE DATE"),
    "ref": ("RECEIPT NO", "TRANSACTION ID", "TRANS ID", "TRAN ID", "BANK REFERENCE", "REFERENCE NO", "REFERENCE NUMBER", "REFERENCE",
            "INSTRUMENT ID", "CHEQUE NO", "REF NO", "REF"),
    "details": ("DETAILS", "TRAN PARTICULARS", "NARRATIVE", "NARRATION", "DESCRIPTION", "TRANSACTION DETAILS", "PARTICULARS", "REMARKS"),
    "credit": ("PAID IN", "MONEY IN", "CREDIT", "CREDITS", "CREDIT AMOUNT", "DEPOSITS", "DEPOSIT", "AMOUNT IN", "CR"),
    "debit": ("WITHDRAWN", "MONEY OUT", "DEBIT", "DEBITS", "DEBIT AMOUNT", "WITHDRAWALS", "WITHDRAWAL", "AMOUNT OUT", "DR"),
    "amount": ("AMOUNT", "TRANS AMOUNT", "TRANSACTION AMOUNT"),
    "balance": ("BALANCE", "LEDGER BALANCE", "RUNNING BALANCE", "BOOK BALANCE", "CLOSING BALANCE"),
    "status": ("TRANSACTION STATUS", "STATUS"),
    "account": ("CUSTOMER ACCOUNT", "A/C NO", "BILL REF", "BILLREFNUMBER", "ACCOUNT REFERENCE", "ACC NO"),
    "payer": ("OTHER PARTY INFO", "PAYER", "PAYER NAME", "CUSTOMER NAME", "NAME", "DEPOSITOR"),
    "reason": ("REASON TYPE",),
}


def _norm(h) -> str:
    return re.sub(r"[^A-Z0-9/ ]", "", str(h or "").upper()).strip()


def _find(cols: list[str], key: str):
    for want in SYN[key]:
        for i, c in enumerate(cols):
            if c == want or c == want + " NO" or (len(want) > 3 and c.startswith(want + " ")) or c.replace(".", "") == want:
                return i
    return None


def _num(v) -> float:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).replace(",", "").replace("KES", "").replace("KSH", "").strip()
    neg = t.startswith("(") and t.endswith(")") or t.endswith("-") or t.upper().endswith("DR")
    t = re.sub(r"[^0-9.\-]", "", t.strip("()"))
    try:
        x = float(t) if t not in ("", "-", ".") else 0.0
    except ValueError:
        return 0.0
    return -abs(x) if neg else x


def _date(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date() if not pd.isna(v) else None
    if isinstance(v, date):
        return v
    t = str(v).strip()
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y", "%d/%m/%Y",
              "%d %b %Y", "%d-%b-%Y", "%d-%b-%y", "%d %B %Y", "%d.%m.%Y", "%Y%m%d%H%M%S", "%m/%d/%Y"):
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            continue
    try:
        return pd.to_datetime(t, dayfirst=True).date()
    except Exception:  # noqa: BLE001
        return None


def parse_tabular(content: bytes, file_name: str) -> dict:
    """Statement file → {format, lines[], opening, closing}. Each line: date, ref, details, payer, account, credit, debit, status."""
    name = (file_name or "").lower()
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        raw = pd.read_excel(io.BytesIO(content), header=None, dtype=object)
    else:
        txt = content.decode("utf-8-sig", errors="replace")
        import csv as _csv
        sep = "\t" if txt.count("\t") > txt.count(",") else ("；" if False else ";" if txt.count(";") > txt.count(",") else ",")
        rows = list(_csv.reader(io.StringIO(txt), delimiter=sep))      # title lines above the table have fewer cells: pad them
        width = max((len(r) for r in rows), default=0)
        raw = pd.DataFrame([r + [None] * (width - len(r)) for r in rows], dtype=object)
    head_i, ix = None, {}
    for i in range(min(40, len(raw))):
        cols = [_norm(x) for x in raw.iloc[i].tolist()]
        cand = {k: _find(cols, k) for k in SYN}
        has_money = cand["credit"] is not None or cand["amount"] is not None
        if cand["date"] is not None and has_money and (cand["ref"] is not None or cand["details"] is not None):
            head_i, ix = i, cand
            break
    if head_i is None:
        raise HTTPException(400, "Could not find the statement's column headings. It needs a date, an amount (paid in / credit) and a "
                                 "reference or details column — download the template if your bank's export is different.")
    cols = [_norm(x) for x in raw.iloc[head_i].tolist()]
    fmt = ("MPESA_PORTAL" if "PAID IN" in cols and _find(cols, "ref") is not None else
           "FINACLE" if "TRAN PARTICULARS" in cols else "KCB" if "MONEY IN" in cols else
           "TEMPLATE_BANK" if "CUSTOMER ACCOUNT" in cols else "SIGNED_AMOUNT" if ix["credit"] is None else "GENERIC")
    lines, carry = [], None
    for n, row in enumerate(raw.iloc[head_i + 1:].itertuples(index=False), start=1):
        vals = list(row)

        def g(k):
            return vals[ix[k]] if ix.get(k) is not None and ix[k] < len(vals) else None
        d = _date(g("date"))
        det = str(g("details") or "").strip() if g("details") is not None and not (isinstance(g("details"), float) and pd.isna(g("details"))) else ""
        if d is None:
            # wrapped narrative on the next row (PDF-to-Excel exports): add it to the previous line
            if carry is not None and det and not any(_num(g(k)) for k in ("credit", "debit", "amount")):
                carry["details"] = (carry["details"] + " " + det).strip()
            continue
        if ix["credit"] is not None:
            credit, debit = _num(g("credit")), abs(_num(g("debit")))
            if credit < 0:
                credit, debit = 0.0, abs(credit)
        else:
            amt = _num(g("amount"))
            credit, debit = (amt, 0.0) if amt > 0 else (0.0, -amt)
        ref = str(g("ref") or "").strip().upper()
        ref = "" if ref in ("NAN", "NONE") else ref
        lines.append(carry := {"n": n, "date": d, "ref": ref, "details": det, "payer": str(g("payer") or "").strip()[:120] if g("payer") is not None else "",
                               "account": str(g("account") or "").strip().upper() if g("account") is not None else "",
                               "credit": round(credit, 2), "debit": round(debit, 2), "status": str(g("status") or "").strip().upper(),
                               "reason": str(g("reason") or "").strip().upper(), "balance": _num(g("balance")) if g("balance") is not None else None})
    for x in lines:
        for k in ("payer", "account"):
            if x[k] in ("NAN", "nan", "NONE"):
                x[k] = ""
    bal = [x["balance"] for x in lines if x["balance"] is not None]
    return {"format": fmt, "lines": lines, "opening": bal[0] if bal else None, "closing": bal[-1] if bal else None}


# ------------------------------------------------------------------------------------------------ MT940 / MT942
_TAG = re.compile(r"^:(\d{2}[A-Z]?):", re.M)
_61 = re.compile(r"^(?P<vd>\d{6})(?P<ed>\d{4})?(?P<mark>R?[CD])(?P<fund>[A-Z])?(?P<amt>[\d,.]+)(?P<type>[A-Z][A-Z0-9]{3})?(?P<cref>[^/\n]*)"
                 r"(?://(?P<bref>[^\n]*))?(?:\n(?P<extra>.*))?", re.S)
_BAL = re.compile(r"^(?P<mark>[CD])(?P<d>\d{6})(?P<ccy>[A-Z]{3})(?P<amt>[\d,.]+)")


def _swift_amt(t: str) -> float:
    return float(t.replace(",", ".").rstrip(".") or 0)


def _yymmdd(t: str) -> date:
    return datetime.strptime(t, "%y%m%d").date()


def parse_mt940(text: str) -> dict:
    blocks = list(_TAG.finditer(text))
    fields = []
    for i, m in enumerate(blocks):
        tag, start = m.group(1), m.end()
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(text)
        val = text[start:end].strip()
        val = re.sub(r"\n-}.*$|\n-$", "", val, flags=re.S).strip()
        fields.append((tag, val))
    lines, opening, closing, acct, kind, cur = [], None, None, None, "MT940", None
    for tag, val in fields:
        if tag == "25":
            acct = val.split("/")[-1].strip()
        elif tag in ("60F", "60M") and opening is None:
            m = _BAL.match(val)
            if m:
                opening = _swift_amt(m["amt"]) * (-1 if m["mark"] == "D" else 1)
        elif tag in ("62F", "62M"):
            m = _BAL.match(val)
            if m:
                closing = _swift_amt(m["amt"]) * (-1 if m["mark"] == "D" else 1)
        elif tag in ("34F", "13D"):
            kind = "MT942"
        elif tag == "61":
            m = _61.match(val)
            if not m:
                continue
            vd = _yymmdd(m["vd"])
            bd = vd
            if m["ed"]:
                try:
                    bd = date(vd.year, int(m["ed"][:2]), int(m["ed"][2:]))
                    if (bd - vd).days > 180:
                        bd = date(vd.year - 1, bd.month, bd.day)
                    elif (vd - bd).days > 180:
                        bd = date(vd.year + 1, bd.month, bd.day)
                except ValueError:
                    bd = vd
            amt = _swift_amt(m["amt"])
            sign = -1 if m["mark"] in ("D", "RC") else 1
            cref = (m["cref"] or "").strip()
            ref = (m["bref"] or "").strip() or ("" if cref.upper() == "NONREF" else cref)
            cur = {"n": len(lines) + 1, "date": bd, "value_date": vd, "amount": round(sign * amt, 2), "ref": ref.upper()[:60],
                   "details": (m["extra"] or "").strip(), "payer": "", "balance": None, "customer_ref": cref}
            lines.append(cur)
        elif tag == "86" and cur is not None:
            txt = " ".join(x.strip() for x in val.splitlines())
            cur["details"] = (cur["details"] + " " + txt).strip()
            pm = re.search(r"/(?:ORDP|NAME|ORDP/NAME)/([^/]+)", txt)
            if pm:
                cur["payer"] = pm.group(1).strip()[:120]
    return {"format": kind, "lines": lines, "opening": opening, "closing": closing, "account": acct}


# ------------------------------------------------------------------------------------------------ camt.053 / camt.052
def _xml(content: bytes):
    try:
        from defusedxml import ElementTree as ET     # statements come from outside: no entity tricks
    except ImportError:  # pragma: no cover
        import xml.etree.ElementTree as ET
    root = ET.fromstring(content)
    for el in root.iter():                           # drop the namespaces: camt.053.001.02 … .08 read the same
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _t(el, path: str) -> str:
    x = el.find(path) if el is not None else None
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_camt(content: bytes) -> dict:
    root = _xml(content)
    stmt = root.find(".//Stmt")
    if stmt is None:
        stmt = root.find(".//Rpt")
    if stmt is None:
        raise HTTPException(400, "This XML is not a camt.053 / camt.052 statement")
    fmt = "CAMT053" if root.find(".//Stmt") is not None else "CAMT052"
    acct = _t(stmt, "Acct/Id/IBAN") or _t(stmt, "Acct/Id/Othr/Id")
    opening = closing = None
    for b in stmt.findall("Bal"):
        code = _t(b, "Tp/CdOrPrtry/Cd")
        amt = float(_t(b, "Amt") or 0) * (-1 if _t(b, "CdtDbtInd") == "DBIT" else 1)
        if code in ("OPBD", "PRCD") and opening is None:
            opening = amt
        elif code in ("CLBD", "CLAV") and (closing is None or code == "CLBD"):
            closing = amt
    lines = []
    for e in stmt.findall("Ntry"):
        if _t(e, "Sts") in ("PDNG", "INFO") or _t(e, "Sts/Cd") in ("PDNG", "INFO"):
            continue
        amt = float(_t(e, "Amt") or 0) * (-1 if _t(e, "CdtDbtInd") == "DBIT" else 1)
        if _t(e, "RvslInd").lower() == "true":
            amt = -amt
        bd = _t(e, "BookgDt/Dt") or _t(e, "BookgDt/DtTm")[:10]
        vd = _t(e, "ValDt/Dt") or _t(e, "ValDt/DtTm")[:10] or bd
        tx = e.find("NtryDtls/TxDtls")
        ref = _t(e, "AcctSvcrRef") or _t(tx, "Refs/AcctSvcrRef") or _t(tx, "Refs/EndToEndId") or _t(e, "NtryRef")
        ref = "" if ref.upper() == "NOTPROVIDED" else ref
        rmt = " ".join(x.text.strip() for x in (tx.findall("RmtInf/Ustrd") if tx is not None else []) if x.text)
        payer = (_t(tx, "RltdPties/Dbtr/Nm") or _t(tx, "RltdPties/Dbtr/Pty/Nm")) if amt > 0 else (_t(tx, "RltdPties/Cdtr/Nm") or _t(tx, "RltdPties/Cdtr/Pty/Nm"))
        details = " ".join(x for x in (_t(e, "AddtlNtryInf"), rmt, _t(tx, "Refs/EndToEndId")) if x and x.upper() != "NOTPROVIDED")
        lines.append({"n": len(lines) + 1, "date": date.fromisoformat(bd), "value_date": date.fromisoformat(vd), "amount": round(amt, 2),
                      "ref": ref.upper()[:60], "details": details.strip(), "payer": payer[:120], "balance": None})
    return {"format": fmt, "lines": lines, "opening": opening, "closing": closing, "account": acct}


# ------------------------------------------------------------------------------------------------ one reader for all
def read(content: bytes, file_name: str) -> dict:
    """Any statement file → {format, lines: [{n, date, value_date, amount (+ in, − out), ref, details, payer, balance}], opening,
    closing, account}."""
    head = content[:4000].lstrip(b"\xef\xbb\xbf").lstrip()
    name = (file_name or "").lower()
    if head.startswith(b"<") and (b"camt.05" in head or b"<BkToCstmr" in head or name.endswith(".xml")):
        return parse_camt(content)
    if not name.endswith((".xlsx", ".xlsm", ".xls")):
        txt = content.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        if re.search(r"^:20:", txt, re.M) and re.search(r"^:61:", txt, re.M) or re.search(r"^:60F:", txt, re.M):
            return parse_mt940(txt)
    p = parse_tabular(content, file_name)
    return {"format": p["format"], "opening": p["opening"], "closing": p["closing"], "account": None,
            "lines": [{"n": x["n"], "date": x["date"], "value_date": x["date"], "amount": round(x["credit"] - x["debit"], 2), "ref": x["ref"],
                       "details": x["details"], "payer": x["payer"], "balance": x["balance"], "account_ref": x["account"],
                       "status": x["status"]} for x in p["lines"]
                      if not (x["status"] and x["status"] not in ("COMPLETED", "COMPLETE", "SUCCESS", "SUCCESSFUL", "POSTED"))]}


def _norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").upper()).strip()[:200]


def fingerprints(aid: int, lines: list[dict]) -> list[str]:
    """One per line: the same line in two statements gets the same print; two identical lines in one statement differ by their
    occurrence (1st, 2nd …)."""
    seen: dict[str, int] = {}
    out = []
    for x in lines:
        base = f"{aid}|{x['date']}|{Decimal(str(x['amount'])).quantize(A.CENT)}|{(x.get('ref') or '').upper()}|{_norm_text(x.get('details'))}"
        seen[base] = seen.get(base, 0) + 1
        out.append(hashlib.sha256(f"{base}|{seen[base]}".encode()).hexdigest()[:40])
    return out


def _digits(t) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(t or "").upper())


def store(aid: int, parsed: dict, by: str, file_name: str | None, sha: str, source: str = "FILE", raw: bytes | None = None) -> dict:
    """Keep a parsed statement: new lines only, continuity checked, the file filed in the document library."""
    a = A.get(aid)
    lines = [x for x in parsed["lines"] if x.get("date")]
    if not lines and parsed.get("closing") is None:
        raise HTTPException(400, "No transactions found in the statement")
    warnings = []
    if parsed.get("account") and a.get("account_no") and _digits(a["account_no"])[-6:] not in _digits(parsed["account"]):
        raise HTTPException(400, f"This statement is for account {parsed['account']}, not {a['code']} ({a['account_no']})")
    if any(x["date"] < a["opening_date"] for x in lines):
        early = sum(1 for x in lines if x["date"] < a["opening_date"])
        warnings.append(f"{early} line(s) before the account's opening date {a['opening_date']} were left out")
        lines = [x for x in lines if x["date"] >= a["opening_date"]]
    d0 = min((x["date"] for x in lines), default=None)
    d1 = max((x["date"] for x in lines), default=None)
    # continuity: this statement's opening against the balance we hold the day before it starts
    if parsed.get("opening") is not None and d0:
        prior = db.fetch_one("SELECT count(*) n FROM cash_lines WHERE account_id=%s AND book_date < %s", (aid, d0))["n"]
        if prior:
            held = A.statement_balance(aid, date.fromordinal(d0.toordinal() - 1))["balance"]
            if abs(held - A._d(parsed["opening"])) >= Decimal("0.01"):
                warnings.append(f"The statement opens at {A._d(parsed['opening']):,.2f} but the lines held up to {d0} add up to {held:,.2f}: "
                                "a statement may be missing in between")
    # the bank's running balance, line by line
    run = None
    for x in lines:
        if x.get("balance") is not None and run is not None and abs(Decimal(str(x["balance"])) - (run + Decimal(str(x["amount"])))) >= Decimal("0.01"):
            warnings.append(f"Line {x['n']}: the bank's running balance does not follow from the line before (check the export is complete)")
            break
        run = Decimal(str(x["balance"])) if x.get("balance") is not None else (run + Decimal(str(x["amount"])) if run is not None else None)
    if parsed.get("opening") is not None and parsed.get("closing") is not None:
        calc = A._d(parsed["opening"]) + sum(A._d(x["amount"]) for x in lines)
        if abs(calc - A._d(parsed["closing"])) >= Decimal("0.01"):
            warnings.append(f"Opening {A._d(parsed['opening']):,.2f} + lines = {calc:,.2f}, but the statement closes at {A._d(parsed['closing']):,.2f}")
    fps = fingerprints(aid, lines)
    with db.connect() as c:
        prev = c.execute("SELECT id, imported_at FROM cash_statements WHERE account_id=%s AND file_sha=%s", (aid, sha)).fetchone()
        if prev:
            raise HTTPException(409, f"This statement was already imported (statement {prev[0]}, {prev[1]:%d %b %Y %H:%M}): nothing was added")
        sid = c.execute("""INSERT INTO cash_statements (account_id, file_name, file_sha, format, source, period_from, period_to, opening, closing,
                                                        lines, imported_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (aid, file_name, sha, parsed["format"], source, d0, d1, parsed.get("opening"), parsed.get("closing"), len(lines), by)).fetchone()[0]
        new = 0
        for x, fp in zip(lines, fps):
            r = c.execute("""INSERT INTO cash_lines (account_id, statement_id, book_date, value_date, amount, ref, details, payer, balance, fingerprint)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (account_id, fingerprint) DO NOTHING RETURNING id""",
                          (aid, sid, x["date"], x.get("value_date") or x["date"], x["amount"], x.get("ref") or None, (x.get("details") or "")[:1000] or None,
                           (x.get("payer") or "")[:120] or None, x.get("balance"), fp)).fetchone()
            new += 1 if r else 0
        c.execute("UPDATE cash_statements SET new_lines=%s, duplicates=%s, warnings=%s WHERE id=%s",
                  (new, len(lines) - new, json.dumps(warnings), sid))
    if raw is not None:
        try:
            doc = dms.add(raw, file_name or f"statement-{sid}.txt", "BANK_STATEMENT", by,
                          title=f"{a['code']} statement {d0 or ''} to {d1 or ''}", links=[("CASH_ACCOUNT", str(aid))], doc_date=d1)
            db.execute("UPDATE cash_statements SET dms_id=%s WHERE id=%s", (doc["id"], sid))
        except HTTPException:
            warnings.append("The file could not be filed in the document library")
    return {"id": sid, "format": parsed["format"], "lines": len(lines), "new_lines": new, "duplicates": len(lines) - new, "warnings": warnings,
            "period_from": d0, "period_to": d1, "opening": parsed.get("opening"), "closing": parsed.get("closing")}


def import_file(aid: int, content: bytes, file_name: str, by) -> dict:
    by = A.user(by)
    if not content:
        raise HTTPException(400, "The file is empty")
    sha = hashlib.sha256(content).hexdigest()
    if db.fetch_one("SELECT 1 FROM cash_statements WHERE account_id=%s AND file_sha=%s", (aid, sha)):
        prev = db.fetch_one("SELECT id, imported_at FROM cash_statements WHERE account_id=%s AND file_sha=%s", (aid, sha))
        raise HTTPException(409, f"This statement was already imported (statement {prev['id']}, {prev['imported_at']:%d %b %Y %H:%M}): nothing was added")
    if A.get(aid)["kind"] == "PETTY_CASH":
        raise HTTPException(400, "Petty cash has no statement: count the cash instead")
    parsed = read(content, file_name)
    out = store(aid, parsed, by, file_name, sha, "FILE", content)
    from . import matching
    out["matched"] = matching.auto(aid, by="system")["matched"]
    return out


def import_lines(aid: int, lines: list[dict], by: str, opening=None, closing=None, label: str = "API") -> dict:
    """Lines pulled from the bank's API (banks.py): the same checks, no file."""
    norm = [{"n": i + 1, "date": x["date"] if isinstance(x["date"], date) else date.fromisoformat(str(x["date"])[:10]),
             "value_date": None, "amount": float(x["amount"]), "ref": str(x.get("ref") or "").upper(), "details": x.get("details") or "",
             "payer": x.get("payer") or "", "balance": x.get("balance")} for i, x in enumerate(lines)]
    sha = hashlib.sha256(json.dumps([[str(x["date"]), x["amount"], x["ref"], x["details"]] for x in norm]).encode()).hexdigest()
    if db.fetch_one("SELECT 1 FROM cash_statements WHERE account_id=%s AND file_sha=%s", (aid, sha)):
        return {"lines": len(norm), "new_lines": 0, "duplicates": len(norm), "already": True}
    if not norm:
        return {"lines": 0, "new_lines": 0, "duplicates": 0}
    out = store(aid, {"format": label, "lines": norm, "opening": opening, "closing": closing}, by, None, sha, "API")
    from . import matching
    out["matched"] = matching.auto(aid, by="system")["matched"]
    return out


def statements(aid: int, limit: int = 100) -> list[dict]:
    return db.fetch_all("SELECT * FROM cash_statements WHERE account_id=%s ORDER BY coalesce(period_to, imported_at::date) DESC, id DESC LIMIT %s",
                        (aid, limit))
