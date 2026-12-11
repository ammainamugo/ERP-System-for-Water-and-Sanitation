"""Suppliers: who we pay, how, and whether KRA says they may be paid.

Payment details (bank account, M-Pesa number, paybill, till) are the classic route for fraud, so they never take effect on one
person's word: a new or changed set waits in pending_bank until a second person approves it (approval supplier_bank); a supplier
with details waiting is not paid. The KRA PIN is checked when the supplier is registered and the PIN and tax compliance certificate
before every payment run (GavaConnect, through etims.gava).
"""
from __future__ import annotations

import json
import re
from datetime import date

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..dms import core as dms
from . import common as C

PIN = re.compile(r"^[AP]\d{9}[A-Z]$")
TYPES = ("COMPANY", "INDIVIDUAL", "PARTNERSHIP", "GOVERNMENT", "NON_RESIDENT")
METHODS = ("BANK", "MPESA_B2C", "MPESA_PAYBILL", "MPESA_TILL", "CHEQUE")

dms.record("SUPPLIER", "Supplier", ("payables", "view"), path=lambda r: f"/finance/payables?tab=suppliers&s={r}")


def get(sid: int) -> dict:
    s = db.fetch_one("SELECT * FROM ap_suppliers WHERE id=%s", (sid,))
    if not s:
        raise HTTPException(404, "Supplier not found")
    s["levels_given"] = S.pending("supplier_bank", s["code"]) if s["pending_bank"] else []
    s["last_pin"] = _last("PIN", s["pin"]) if s["pin"] else None
    s["last_tcc"] = _last("TCC", s["pin"]) if s["pin"] else None
    s["documents"] = dms.count("SUPPLIER", s["code"])
    return s


def _last(kind: str, pin: str):
    from ..etims import gava
    return gava.last(kind, pin)


def listing(q: str = "", status: str = "") -> list[dict]:
    rows = db.fetch_all("""SELECT s.*, (SELECT coalesce(sum(i.total - i.paid) FILTER (WHERE i.kind='INVOICE'), 0) - coalesce(sum(i.total - i.paid) FILTER (WHERE i.kind='CREDIT_NOTE'), 0)
                                        FROM ap_invoices i WHERE i.supplier_id=s.id AND i.status IN ('APPROVED','PARTLY_PAID')) owed
                           FROM ap_suppliers s WHERE (%(s)s='' OR s.status=%(s)s)
                           AND (%(q)s='' OR s.name ILIKE %(p)s OR s.code ILIKE %(p)s OR s.pin ILIKE %(p)s) ORDER BY s.name LIMIT 1000""",
                        {"s": status, "q": q, "p": f"%{q}%"})
    return rows


def _pay_details(method: str, body: dict) -> tuple[dict | None, dict | None]:
    if method == "BANK":
        b = {k: (str(body.get("bank", {}).get(k) or "").strip() or None) for k in ("bank", "bank_code", "branch", "branch_code", "account_no", "account_name", "swift")}
        if not b["bank"] or not b["account_no"] or not b["account_name"]:
            raise HTTPException(400, "Bank payments need the bank, the account number and the account name")
        if not re.fullmatch(r"[0-9A-Za-z\-]{5,34}", b["account_no"]):
            raise HTTPException(400, "The account number looks wrong")
        return b, None
    m = body.get("mpesa") or {}
    if method == "MPESA_B2C":
        ph = re.sub(r"\D", "", str(m.get("phone") or ""))
        ph = "254" + ph[1:] if ph.startswith("0") and len(ph) == 10 else ph
        if not re.fullmatch(r"254[17]\d{8}", ph):
            raise HTTPException(400, "Give the supplier's M-Pesa number")
        return None, {"phone": ph}
    if method == "MPESA_PAYBILL":
        if not str(m.get("paybill") or "").isdigit():
            raise HTTPException(400, "Give the paybill number (and the account the supplier wants)")
        return None, {"paybill": str(m["paybill"]), "account": (m.get("account") or "").strip()[:13] or None}
    if method == "MPESA_TILL":
        if not str(m.get("till") or "").isdigit():
            raise HTTPException(400, "Give the till number")
        return None, {"till": str(m["till"])}
    return None, None


def save(body: dict, by, sid: int | None = None) -> dict:
    by = C.user(by)
    cur = get(sid) if sid else None
    name = (body.get("name") or (cur or {}).get("name") or "").strip()
    if len(name) < 3:
        raise HTTPException(400, "Give the supplier's registered name")
    pin = (body.get("pin") if "pin" in body else (cur or {}).get("pin") or "")
    pin = (pin or "").strip().upper() or None
    stype = (body.get("supplier_type") or (cur or {}).get("supplier_type") or "COMPANY").upper()
    if stype not in TYPES:
        raise HTTPException(400, "Type is one of " + ", ".join(TYPES))
    if pin and not PIN.match(pin):
        raise HTTPException(400, "A KRA PIN is a letter (A or P), nine digits and a letter, e.g. P051234567X")
    if not pin and stype not in ("NON_RESIDENT", "GOVERNMENT"):
        raise HTTPException(400, "A resident supplier has a KRA PIN")
    wht = (body.get("wht_class") if "wht_class" in body else (cur or {}).get("wht_class")) or "NONE"
    if not db.fetch_one("SELECT 1 FROM ap_wht_rates WHERE wht_class=%s", (wht,)):
        raise HTTPException(400, f"Unknown withholding class {wht}")
    method = (body.get("method") or (cur or {}).get("method") or "BANK").upper()
    if method not in METHODS:
        raise HTTPException(400, "Method is one of " + ", ".join(METHODS))
    pay_given = "bank" in body or "mpesa" in body or (cur and method != cur["method"])
    fields = {"name": name, "pin": pin, "supplier_type": stype, "vat_registered": bool(body.get("vat_registered", (cur or {}).get("vat_registered", True))),
              "wht_class": wht, "whvat_exempt": bool(body.get("whvat_exempt", (cur or {}).get("whvat_exempt", False))),
              "etims_exempt": (body.get("etims_exempt") if "etims_exempt" in body else (cur or {}).get("etims_exempt")) or None,
              "terms_days": int(body.get("terms_days") or (cur or {}).get("terms_days") or 30), "email": body.get("email", (cur or {}).get("email")),
              "phone": body.get("phone", (cur or {}).get("phone")), "address": body.get("address", (cur or {}).get("address")),
              "contact": body.get("contact", (cur or {}).get("contact")), "category": body.get("category", (cur or {}).get("category")),
              "tcc_no": ((body.get("tcc_no") if "tcc_no" in body else (cur or {}).get("tcc_no")) or "").strip().upper() or None}
    if stype == "NON_RESIDENT" and not fields["etims_exempt"]:
        fields["etims_exempt"] = "Non-resident: no eTIMS invoice"
    try:
        if sid:
            db.execute("""UPDATE ap_suppliers SET name=%(name)s, pin=%(pin)s, supplier_type=%(supplier_type)s, vat_registered=%(vat_registered)s,
                          wht_class=%(wht_class)s, whvat_exempt=%(whvat_exempt)s, etims_exempt=%(etims_exempt)s, terms_days=%(terms_days)s, email=%(email)s,
                          phone=%(phone)s, address=%(address)s, contact=%(contact)s, category=%(category)s, tcc_no=%(tcc_no)s, updated_by=%(by)s, updated_at=now()
                          WHERE id=%(id)s""",
                       {**fields, "by": by, "id": sid})
        else:
            with db.connect() as c:
                n = c.execute("SELECT count(*) + 1 FROM ap_suppliers").fetchone()[0]
                code = f"SUP-{n:05d}"
                while c.execute("SELECT 1 FROM ap_suppliers WHERE code=%s", (code,)).fetchone():
                    n += 1
                    code = f"SUP-{n:05d}"
                sid = c.execute("""INSERT INTO ap_suppliers (code, name, pin, supplier_type, vat_registered, wht_class, whvat_exempt, etims_exempt, terms_days,
                                   method, email, phone, address, contact, category, tcc_no, created_by) VALUES (%(code)s,%(name)s,%(pin)s,%(supplier_type)s,
                                   %(vat_registered)s,%(wht_class)s,%(whvat_exempt)s,%(etims_exempt)s,%(terms_days)s,%(method)s,%(email)s,%(phone)s,%(address)s,
                                   %(contact)s,%(category)s,%(tcc_no)s,%(by)s) RETURNING id""", {**fields, "code": code, "method": method, "by": by}).fetchone()[0]
    except Exception as e:  # noqa: BLE001
        if "ux_ap_supplier_pin" in str(e):
            raise HTTPException(409, f"A supplier with PIN {pin} is already registered") from None
        raise
    if pay_given:
        propose_payment(sid, {"method": method, "bank": body.get("bank"), "mpesa": body.get("mpesa")}, by)
    return get(sid)


def propose_payment(sid: int, body: dict, by) -> dict:
    """New payment details wait for a second person."""
    by = C.user(by)
    method = (body.get("method") or "BANK").upper()
    if method not in METHODS:
        raise HTTPException(400, "Unknown method")
    bank, mpesa = _pay_details(method, body)
    db.execute("UPDATE ap_suppliers SET pending_bank=%s, pending_by=%s, pending_at=now() WHERE id=%s",
               (json.dumps({"method": method, "bank": bank, "mpesa": mpesa}), by, sid))
    S.reset("supplier_bank", get(sid)["code"], by, "new details proposed")
    return get(sid)


def approve_payment(sid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    s = get(sid)
    if not s["pending_bank"]:
        raise HTTPException(409, "No payment details are waiting")

    def do():
        p = s["pending_bank"]
        db.execute("""UPDATE ap_suppliers SET method=%s, bank=%s, mpesa=%s, pending_bank=NULL, pending_by=NULL, pending_at=NULL, updated_by=%s, updated_at=now()
                      WHERE id=%s""", (p["method"], json.dumps(p["bank"]) if p["bank"] else None, json.dumps(p["mpesa"]) if p["mpesa"] else None, by, sid))
        S.log("supplier_bank", s["code"], "APPROVED", by, {"method": p["method"], "account": (p.get("bank") or {}).get("account_no") or p.get("mpesa")})
        return get(sid)
    return S.gated("supplier_bank", s["code"], by, do, note, maker=s["pending_by"], what="entered the payment details")


def reject_payment(sid: int, by, note: str) -> dict:
    by = C.user(by)
    s = get(sid)
    if not s["pending_bank"]:
        raise HTTPException(409, "No payment details are waiting")
    S.not_same(s["pending_by"], by, "entered the payment details", "supplier_bank", s["code"])
    db.execute("UPDATE ap_suppliers SET pending_bank=NULL, pending_by=NULL, pending_at=NULL WHERE id=%s", (sid,))
    S.log("supplier_bank", s["code"], "REJECTED", by, {"note": note})
    return get(sid)


def set_status(sid: int, status: str, reason: str, by) -> dict:
    by = C.user(by)
    if status not in ("ACTIVE", "BLOCKED", "INACTIVE"):
        raise HTTPException(400, "Status is ACTIVE, BLOCKED or INACTIVE")
    if status != "ACTIVE" and len((reason or "").strip()) < 5:
        raise HTTPException(400, "Say why")
    db.execute("UPDATE ap_suppliers SET status=%s, block_reason=%s, updated_by=%s, updated_at=now() WHERE id=%s", (status, reason or None, by, sid))
    return get(sid)


def kra_check(sid: int, by, kinds=("PIN", "TCC")) -> dict:
    """Ask KRA (GavaConnect) about the supplier's PIN and tax compliance certificate."""
    from ..etims import gava
    by = C.user(by)
    s = get(sid)
    if not s["pin"]:
        return {"skipped": "no PIN (non-resident / government)"}
    out = {}
    for k in kinds:
        r = gava.check(k, s["pin"], by, s.get("tcc_no"))
        out[k] = {"ok": r["ok"], "at": r["checked_at"], "result": r["result"]}
        if k == "TCC" and r["ok"]:
            res = r["result"] if isinstance(r["result"], dict) else {}
            exp = res.get("expiry") or res.get("ExpiryDate") or res.get("TCCExpiryDate")
            if exp:
                try:
                    db.execute("UPDATE ap_suppliers SET tcc_expiry=%s WHERE id=%s", (date.fromisoformat(str(exp)[:10]), sid))
                except ValueError:
                    pass
    return out


def payable(s: dict) -> str | None:
    """Why the supplier cannot be paid now, or None."""
    if s["status"] != "ACTIVE":
        return f"the supplier is {s['status'].lower()}" + (f" ({s['block_reason']})" if s.get("block_reason") else "")
    if s["pending_bank"]:
        return "new payment details are waiting for approval"
    if s["method"] == "BANK" and not (s.get("bank") or {}).get("account_no"):
        return "no approved bank details"
    if s["method"].startswith("MPESA") and not s.get("mpesa"):
        return "no approved M-Pesa details"
    return None
