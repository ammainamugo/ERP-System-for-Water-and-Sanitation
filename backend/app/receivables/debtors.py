"""Debtors: who owes us, and on what terms. A staff debtor is tied to the member of staff (one each), so payroll can recover."""
from __future__ import annotations

from fastapi import HTTPException

from .. import db
from ..dms import core as dms
from . import common as C

KINDS = {"COUNTY": "County government", "GOVERNMENT": "National government / agency", "INSTITUTION": "Institution (school, hospital …)",
         "CONTRACTOR": "Contractor", "INSURER": "Insurance company", "STAFF": "Member of staff", "OTHER": "Other"}

dms.record("AR_DEBTOR", "Debtor", ("receivables", "view"), path=lambda r: f"/finance/receivables?tab=debtors&d={r}")


def get(did: int) -> dict:
    x = db.fetch_one("SELECT * FROM ar_debtors WHERE id=%s", (did,))
    if not x:
        raise HTTPException(404, "Debtor not found")
    x["kind_label"] = KINDS[x["kind"]]
    return x


def by_staff(username: str) -> dict | None:
    return db.fetch_one("SELECT * FROM ar_debtors WHERE lower(staff_username)=lower(%s)", (username,))


def control_account(x: dict) -> str:
    return C.setting("staff_account") if x["kind"] == "STAFF" else C.setting("debtors_account")


def listing(q: str = "", kind: str = "") -> list[dict]:
    return db.fetch_all("""SELECT x.*,
              coalesce((SELECT sum(CASE i.kind WHEN 'CREDIT_NOTE' THEN -1 ELSE 1 END * i.total) FROM ar_invoices i WHERE i.debtor_id=x.id AND i.status IN ('APPROVED','PARTLY_PAID','PAID')), 0)
            - coalesce((SELECT sum(r.amount) FROM ar_receipts r WHERE r.debtor_id=x.id AND r.status='POSTED'), 0)
            + coalesce((SELECT sum(a.principal - a.recovered) FROM ar_advances a WHERE a.debtor_id=x.id AND a.status='RECOVERING'), 0) balance
           FROM ar_debtors x WHERE (%(k)s='' OR x.kind=%(k)s) AND (%(q)s='' OR x.name ILIKE %(p)s OR x.code ILIKE %(p)s OR x.staff_username ILIKE %(p)s)
           ORDER BY x.name LIMIT 2000""", {"k": kind, "q": q, "p": f"%{q}%"})


def save(body: dict, by, did: int | None = None) -> dict:
    by = C.user(by)
    cur = get(did) if did else {}
    f = {**cur, **{k: v for k, v in body.items() if k in ("name", "kind", "pin", "staff_username", "staff_no", "email", "phone", "address", "contact", "terms_days",
                                                         "credit_limit", "interest_rate", "interest_grace", "interest_basis", "status", "note")}}
    if len((f.get("name") or "").strip()) < 3:
        raise HTTPException(400, "Give the debtor's name")
    if f.get("kind") not in KINDS:
        raise HTTPException(400, "Kind is one of " + ", ".join(KINDS))
    if f["kind"] == "STAFF":
        if not (f.get("staff_username") or "").strip():
            raise HTTPException(400, "A staff debtor is a member of staff: give their username")
        from ..approvals import directory
        if not directory.user(f["staff_username"]):
            raise HTTPException(400, f"No user {f['staff_username']}")
    else:
        f["staff_username"] = None
    if f.get("interest_rate") not in (None, "") and float(f["interest_rate"]) > 0 and len((f.get("interest_basis") or "").strip()) < 5:
        raise HTTPException(400, "Interest is charged only where the contract allows it: name the clause")
    vals = {"name": f["name"].strip(), "kind": f["kind"], "pin": (f.get("pin") or "").strip().upper() or None, "staff_username": f.get("staff_username"),
            "staff_no": f.get("staff_no"), "email": f.get("email"), "phone": f.get("phone"), "address": f.get("address"), "contact": f.get("contact"),
            "terms_days": int(f.get("terms_days") or 30), "credit_limit": f.get("credit_limit") or None,
            "interest_rate": f.get("interest_rate") or None, "interest_grace": int(f.get("interest_grace") or 0), "interest_basis": f.get("interest_basis"),
            "status": f.get("status") or "ACTIVE", "note": f.get("note"), "by": by}
    try:
        if did:
            db.execute("""UPDATE ar_debtors SET name=%(name)s, kind=%(kind)s, pin=%(pin)s, staff_username=%(staff_username)s, staff_no=%(staff_no)s, email=%(email)s,
                          phone=%(phone)s, address=%(address)s, contact=%(contact)s, terms_days=%(terms_days)s, credit_limit=%(credit_limit)s, interest_rate=%(interest_rate)s,
                          interest_grace=%(interest_grace)s, interest_basis=%(interest_basis)s, status=%(status)s, note=%(note)s WHERE id=%(id)s""", {**vals, "id": did})
        else:
            with db.connect() as c:
                n = c.execute("SELECT count(*) + 1 FROM ar_debtors").fetchone()[0]
                code = f"DR-{n:05d}"
                while c.execute("SELECT 1 FROM ar_debtors WHERE code=%s", (code,)).fetchone():
                    n += 1
                    code = f"DR-{n:05d}"
                did = c.execute("""INSERT INTO ar_debtors (code, name, kind, pin, staff_username, staff_no, email, phone, address, contact, terms_days, credit_limit,
                                   interest_rate, interest_grace, interest_basis, status, note, created_by) VALUES (%(code)s,%(name)s,%(kind)s,%(pin)s,%(staff_username)s,
                                   %(staff_no)s,%(email)s,%(phone)s,%(address)s,%(contact)s,%(terms_days)s,%(credit_limit)s,%(interest_rate)s,%(interest_grace)s,
                                   %(interest_basis)s,%(status)s,%(note)s,%(by)s) RETURNING id""", {**vals, "code": code}).fetchone()[0]
    except Exception as e:  # noqa: BLE001
        if "ux_ar_debtor_staff" in str(e):
            raise HTTPException(409, f"{f['staff_username']} is already a staff debtor") from None
        raise
    return get(did)


def staff_debtor(username: str, by: str) -> dict:
    """The member of staff's debtor record, made the first time it is needed."""
    x = by_staff(username)
    if x:
        return x
    from ..approvals import directory
    u = directory.user(username) or {}
    return save({"name": u.get("full_name") or username, "kind": "STAFF", "staff_username": username, "email": u.get("email"), "phone": u.get("phone")}, by)
