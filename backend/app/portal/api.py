"""Customer portal (/api/portal): customers sign up with their phone number (one-time code by SMS), link their
accounts, and see balances, bills, statements, readings, payments and payment plans; pay; raise requests, complaints,
incident reports and new connection applications with documents and the GPS point of the premises.

Separate from staff sign-in: its own users, sessions (cookie "psid") and rate limits. Every action is written to
the staff audit trail as "portal:<phone>".
"""
import hashlib
import os
import secrets
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import config, db, documents, refdata
from ..auth.core import audit_write, check_password, hash_password
from ..cis import connections as N
from ..cis import docs as DOC
from ..cis import requests as RQ
from ..cis.common import balances, plain
from ..cis.messaging import phone254, queue_sms, sms_configured  # noqa: F401

router = APIRouter(prefix="/api/portal", tags=["customer portal"])
COOKIE = "psid"


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _ip(req: Request):
    from ..ratelimit import client_ip
    return client_ip(req)


def _phone(p) -> str:
    x = phone254(p)
    if not x:
        raise HTTPException(400, "Enter a valid Kenyan mobile number, e.g. 0712 345 678")
    return x


def _pw_ok(pw: str):
    if len(pw or "") < 8 or not any(c.isdigit() for c in pw) or not any(c.isalpha() for c in pw):
        raise HTTPException(400, "Use at least 8 characters with letters and a number")


def _log(req, user, action, detail=None, status=200):
    audit_write(user["id"] if user else None, f"portal:{user['phone'] if user else '-'}", action, "portal", req.method, req.url.path,
                None, status, None, _ip(req), req.headers.get("user-agent"), detail)


# ------------------------------------------------------------------ one-time codes
# ------------------------------------------------------------------ sessions
def _start(user_id: int, req: Request, trust: bool = False):
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO portal_sessions (token_hash, user_id, expires_at) VALUES (%s,%s,now() + interval '30 days')", (_h(token), user_id))
    db.execute("UPDATE portal_users SET last_login=now(), failed=0, locked_until=NULL WHERE id=%s", (user_id,))
    resp = JSONResponse({"ok": True})
    secure = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(COOKIE, token, max_age=30 * 86400, httponly=True, samesite="lax", path="/", secure=secure)
    if trust:                                   # v4.9: remember this phone / computer: no code at the next sign-in for 90 days
        from .security import DEVICE_COOKIE, DEVICE_DAYS, trust_device
        resp.set_cookie(DEVICE_COOKIE, trust_device(user_id, req.headers.get("user-agent")), max_age=DEVICE_DAYS * 86400, httponly=True,
                        samesite="strict", path="/api/portal/auth", secure=secure)
    return resp


def me(req: Request) -> dict:
    tok = req.cookies.get(COOKIE)
    if not tok:
        raise HTTPException(401, "Please sign in")
    r = db.fetch_one("""SELECT u.*, s.id sid FROM portal_sessions s JOIN portal_users u ON u.id=s.user_id
                        WHERE s.token_hash=%s AND NOT s.revoked AND s.expires_at > now() AND u.active""", (_h(tok),))
    if not r:
        raise HTTPException(401, "Please sign in")
    return r


def closed_grace_days() -> int:
    from ..cis.common import setting
    return int((setting("portal") or {}).get("closed_grace_days", 90))


def access(user_id: int, acc_no: str) -> str:
    """v4.10 closed accounts on the customer apps: FULL (open account), READONLY (closed; statements and receipts only) or HIDDEN.
    A closed account stays readable while anything is unsettled (money owed either way, refund not yet paid, closure still
    running) and for a grace period after closing, so the customer can see the final bill, refund and statement; after that
    only if the customer still has another open account with us (it shows as history). Otherwise it is no longer shown."""
    a = db.fetch_one("SELECT status, closed_on FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not a:
        return "HIDDEN"
    if refdata.status(a["status"]).get("grp") != "CLOSED":
        return "FULL"
    bal = float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)
    pending = db.fetch_one("""SELECT 1 FROM cis_terminations t LEFT JOIN cis_refunds r ON r.id=t.refund_id
                              WHERE t.acc_no=%s AND (t.stage IN ('FINAL_READING','METER_REMOVAL','DEPOSIT','AWAITING_CODE','APPROVAL')
                                    OR (r.id IS NOT NULL AND r.status NOT IN ('PAID','REJECTED'))) LIMIT 1""", (acc_no,))
    recent = a["closed_on"] is None or (date.today() - a["closed_on"]).days <= closed_grace_days()
    if abs(bal) > 0.5 or pending or recent:
        return "READONLY"
    others = db.fetch_all("""SELECT c.status FROM portal_accounts p JOIN cis_accounts c USING (acc_no)
                             WHERE p.user_id=%s AND p.status='LINKED' AND p.acc_no <> %s""", (user_id, acc_no))
    return "READONLY" if any(refdata.status(o["status"]).get("grp") != "CLOSED" for o in others) else "HIDDEN"


def _mine(user, acc_no: str, write: bool = False):
    if not db.fetch_one("SELECT 1 FROM portal_accounts WHERE user_id=%s AND acc_no=%s AND status='LINKED'", (user["id"], acc_no)):
        raise HTTPException(403, "This account is not linked to your profile")
    ac = access(user["id"], acc_no)
    if ac == "HIDDEN":
        raise HTTPException(403, "This account is closed and its records are no longer shown here. Contact us for a statement.")
    if write and ac != "FULL":
        raise HTTPException(403, "This account is closed: you can view its statement, bills and receipts, but not change it")


# ------------------------------------------------------------------ sign up / in (v4.9: verified by a code to the phone)
from . import security as SEC  # noqa: E402


def _ticket(vid: str, phone: str) -> str:
    exp = int((datetime.now(timezone.utc) + timedelta(minutes=15)).timestamp())
    return f"{vid}.{exp}.{SEC._mac('ticket', vid, phone, exp)}"


def _ticket_phone(ticket: str) -> str:
    try:
        vid, exp, sig = str(ticket).split(".")
    except ValueError:
        raise HTTPException(400, "Start again: verify your number first") from None
    r = db.fetch_one("SELECT phone FROM portal_otps WHERE vid=%s AND used AND purpose='REGISTER'", (vid,))
    if not r or int(exp) < datetime.now(timezone.utc).timestamp() or not secrets.compare_digest(sig, SEC._mac("ticket", vid, r["phone"], exp)):
        raise HTTPException(400, "This step has expired: verify your number again")
    return r["phone"]


def accounts_for_phone(phone: str) -> list:
    """Accounts whose registered mobile (main or second number) is this number."""
    nine = phone[-9:]
    return db.fetch_all("""SELECT acc_no, name, status, zone, service FROM cis_accounts
                           WHERE right(regexp_replace(coalesce(mobile,''),'\\D','','g'),9) = %s
                              OR right(regexp_replace(coalesce(mobile2,''),'\\D','','g'),9) = %s ORDER BY acc_no""", (nine, nine))


def sync_accounts(uid: int, phone: str) -> dict:
    """Every account registered to the customer's verified number is linked; links made because of that number end when the
    account's number changes (e.g. the property was sold)."""
    found = accounts_for_phone(phone)
    keep = {a["acc_no"] for a in found}
    added = 0
    for a in found:
        added += db.execute("""INSERT INTO portal_accounts (user_id, acc_no, status, method, decided_by, decided_at)
                               VALUES (%s,%s,'LINKED','PHONE','auto: registered mobile (code verified)',now())
                               ON CONFLICT (user_id, acc_no) DO UPDATE SET status='LINKED', method=coalesce(portal_accounts.method,'PHONE'),
                                   decided_by=CASE WHEN portal_accounts.status='LINKED' THEN portal_accounts.decided_by ELSE EXCLUDED.decided_by END,
                                   decided_at=CASE WHEN portal_accounts.status='LINKED' THEN portal_accounts.decided_at ELSE now() END,
                                   revoked_reason=NULL
                               WHERE portal_accounts.status <> 'LINKED' OR portal_accounts.method IS NULL""", (uid, a["acc_no"])) or 0
    gone = db.execute("""UPDATE portal_accounts SET status='REVOKED', revoked_reason='the account''s registered phone number changed', decided_at=now(),
                                decided_by='system'
                         WHERE user_id=%s AND status='LINKED' AND method='PHONE' AND NOT (acc_no = ANY(%s))""", (uid, list(keep))) or 0
    return {"found": [plain(a) for a in found], "added": added, "removed": gone}


def _host(req: Request):
    """The site name for the WebOTP line in the SMS. Taken only from configuration: a Host / X-Forwarded-Host header is
    chosen by the caller and would let anyone put another site's name in a code sent to a customer."""
    from urllib.parse import urlparse
    base = os.getenv("PORTAL_URL") or os.getenv("PUBLIC_BASE_URL") or ""
    return urlparse(base).hostname if base else None


@router.get("/auth/challenge")
def human_challenge():
    """The human check: a proof-of-work puzzle the browser solves while the person slides."""
    return SEC.challenge()


@router.post("/auth/start")
def start(req: Request, body: dict):
    """Continue with your phone number: works for new customers and for forgotten passwords alike. A code goes to the number;
    nothing about accounts or registration is revealed until the code proves the number is yours."""
    SEC.check_human(body.get("human"), body.get("website"))
    phone = _phone(body.get("phone"))
    out = SEC.issue(phone, "REGISTER", _ip(req), _host(req))
    _log(req, {"id": None, "phone": phone}, "PORTAL_CODE_SENT", "REGISTER")
    return out


@router.post("/auth/verify")
def verify_phone(req: Request, body: dict):
    """The code proves the number: returns what we found for it and a short-lived ticket to finish."""
    r = SEC.verify(body.get("verification_id"), body.get("code"), "REGISTER")
    phone = r["phone"]
    u = db.fetch_one("SELECT id, name FROM portal_users WHERE phone=%s", (phone,))
    found = accounts_for_phone(phone)
    _log(req, {"id": u["id"] if u else None, "phone": phone}, "PORTAL_PHONE_VERIFIED", f"{len(found)} account(s)")
    return {"ticket": _ticket(r["vid"], phone), "existing": bool(u), "name": u["name"] if u else None,
            "accounts": [{"acc_no": a["acc_no"], "name": a["name"], "zone": a["zone"], "status": a["status"]} for a in found]}


@router.post("/auth/complete")
def complete(req: Request, body: dict):
    """Set the password (new customer, or a forgotten password) and sign in on this device; all the number's accounts are linked."""
    phone = _ticket_phone(body.get("ticket"))
    _pw_ok(body.get("password"))
    u = db.fetch_one("SELECT * FROM portal_users WHERE phone=%s", (phone,))
    if u:
        db.execute("UPDATE portal_users SET pw_hash=%s, failed=0, locked_until=NULL, verified=TRUE WHERE id=%s", (hash_password(body["password"]), u["id"]))
        db.execute("UPDATE portal_sessions SET revoked=TRUE WHERE user_id=%s", (u["id"],))
        uid, action = u["id"], "PORTAL_PASSWORD_RESET"
    else:
        name = (body.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "Enter your name")
        uid = db.fetch_one("""INSERT INTO portal_users (phone, name, email, id_no, pw_hash, verified) VALUES (%s,%s,%s,%s,%s,TRUE) RETURNING id""",
                           (phone, name, body.get("email"), body.get("id_no"), hash_password(body["password"])))["id"]
        action = "PORTAL_REGISTER"
    sync = sync_accounts(uid, phone)
    _log(req, {"id": uid, "phone": phone}, action, f"accounts {len(sync['found'])}")
    db.execute("UPDATE portal_otps SET vid = vid || ':done' WHERE vid=%s", (str(body.get("ticket")).split(".")[0],))   # a ticket finishes once
    return _start(uid, req, trust=bool(body.get("remember", True)))


@router.post("/auth/login")
def login(req: Request, body: dict):
    """Password, then — on a phone or computer not used before — a code to the registered number (second factor)."""
    SEC.check_human(body.get("human"), body.get("website"))
    phone = _phone(body.get("phone"))
    u = db.fetch_one("SELECT * FROM portal_users WHERE phone=%s", (phone,))
    now = datetime.now(timezone.utc)
    if u and u["locked_until"] and u["locked_until"] > now:
        raise HTTPException(423, "Too many wrong passwords. Try again in 15 minutes or use 'Forgot password'.")
    if not u or not u["active"] or not check_password(body.get("password") or "", u["pw_hash"]):
        if u:
            f = u["failed"] + 1
            db.execute("UPDATE portal_users SET failed=%s, locked_until=%s WHERE id=%s", (0 if f >= 5 else f, now + timedelta(minutes=15) if f >= 5 else None, u["id"]))
        _log(req, {"id": u["id"] if u else None, "phone": phone}, "PORTAL_LOGIN_FAILED", status=401)
        raise HTTPException(401, "Wrong phone number or password")
    if not SEC.device_trusted(u["id"], req.cookies.get(SEC.DEVICE_COOKIE)):
        out = SEC.issue(phone, "LOGIN", _ip(req), _host(req), user_id=u["id"])
        _log(req, u, "PORTAL_LOGIN_NEW_DEVICE")
        return {"otp_required": True, **out}
    _log(req, u, "PORTAL_LOGIN")
    return _start(u["id"], req)


@router.post("/auth/login/verify")
def login_verify(req: Request, body: dict):
    r = SEC.verify(body.get("verification_id"), body.get("code"), "LOGIN")
    u = db.fetch_one("SELECT * FROM portal_users WHERE id=%s AND active", (r["user_id"],))
    if not u:
        raise HTTPException(400, "Sign in again")
    _log(req, u, "PORTAL_LOGIN", "new device verified by code")
    return _start(u["id"], req, trust=bool(body.get("remember", True)))


@router.post("/auth/code")
def code_retired(body: dict):
    raise HTTPException(410, "Update the app: sign-up now starts with 'Continue with your phone number'")


@router.post("/auth/logout")
def logout(req: Request):
    tok = req.cookies.get(COOKIE)
    if tok:
        db.execute("UPDATE portal_sessions SET revoked=TRUE WHERE token_hash=%s", (_h(tok),))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@router.get("/me")
def profile(u=Depends(me)):
    sync_accounts(u["id"], u["phone"])       # v4.9: accounts registered to the number appear (and leave) by themselves
    accs = db.fetch_all("""SELECT p.acc_no, p.status, c.name, c.status acc_status, c.zone, c.route, c.category, c.service, c.meter_no
                           FROM portal_accounts p LEFT JOIN cis_accounts c USING (acc_no) WHERE p.user_id=%s ORDER BY p.requested_at""", (u["id"],))
    for a in accs:                           # v4.10: closed accounts read-only, or no longer shown (see access())
        a["access"] = access(u["id"], a["acc_no"]) if a["status"] == "LINKED" else None
    hidden = sum(1 for a in accs if a["access"] == "HIDDEN")
    accs = [a for a in accs if a["access"] != "HIDDEN"]
    linked = [a["acc_no"] for a in accs if a["status"] == "LINKED"]
    bal = balances(linked) if linked else {}
    for a in accs:
        if a["acc_no"] in bal:
            a["balance"] = float(bal[a["acc_no"]]["balance"])
    return {"user": {k: u[k] for k in ("id", "phone", "name", "email", "id_no")}, "accounts": plain(accs), "closed_hidden": hidden,
            "closed_grace_days": closed_grace_days(),
            "company": {k: config.COMPANY[k] for k in ("name", "short", "phone", "email", "paybill")},
            "kinds": RQ.KINDS, "complaint_categories": RQ.COMPLAINT_CATS, "incident_categories": RQ.INCIDENT_CATS,
            "updatable": {k: v for k, v in RQ.UPDATABLE.items() if k not in ("scheme", "zone", "route", "latitude", "longitude")},
            "document_kinds": DOC.KINDS, "finance_max_months": N.settings()["finance_max_months"],
            "services": [{"code": r["code"], "label": r["label"]} for r in refdata.services() if (r.get("water") or r.get("sewer")) and r["code"] != "SEWER_METERED"],
            "opening_reasons": N.settings()["opening_reasons"], "genders": N.GENDERS,
            "categories": ["Residential(individual)", "MULTI DWELLING UNITS", "COMMERCIAL/INDUSTRIAL", "GOVERNMENT", "SCHOOLS < 600 M3 PER"]}


@router.post("/accounts/link")
def link(req: Request, body: dict, u=Depends(me)):
    """Add an account: straight away if it is registered to your number; otherwise a code goes to the phone registered on the account
    (whoever has that phone can approve); with no phone on record, our office checks your ID."""
    acc = str(body.get("acc_no") or "").strip()
    a = db.fetch_one("SELECT acc_no, mobile, mobile2 FROM cis_accounts WHERE acc_no=%s", (acc,))
    if not a:
        raise HTTPException(404, "No account with this number: check the account number on your bill")
    if db.fetch_one("SELECT 1 FROM portal_accounts WHERE user_id=%s AND acc_no=%s AND status='LINKED'", (u["id"], acc)):
        return {"status": "LINKED", "message": "This account is already on your profile."}
    nums = [p for p in (phone254(a["mobile"]), phone254(a["mobile2"])) if p]
    if u["phone"] in nums or any(p[-9:] == u["phone"][-9:] for p in nums):
        db.execute("""INSERT INTO portal_accounts (user_id, acc_no, status, method, decided_by, decided_at) VALUES (%s,%s,'LINKED','PHONE','auto: registered mobile',now())
                      ON CONFLICT (user_id, acc_no) DO UPDATE SET status='LINKED', method='PHONE', decided_at=now(), revoked_reason=NULL""", (u["id"], acc))
        _log(req, u, "PORTAL_LINK", f"{acc} PHONE")
        return {"status": "LINKED", "message": "Added: this account is registered to your number."}
    if nums:
        out = SEC.issue(nums[0], "LINK", _ip(req), _host(req), acc_no=acc, user_id=u["id"])
        _log(req, u, "PORTAL_LINK_CODE", f"{acc} -> {SEC.mask(nums[0])}")
        return {"status": "CODE_SENT", **out,
                "message": f"This account is registered to another number ({out['sent_to']}). We sent a code to that phone: enter it to add the account. "
                           "If the number on the account is wrong or no longer yours, visit our office with your ID."}
    db.execute("""INSERT INTO portal_accounts (user_id, acc_no, status, method) VALUES (%s,%s,'PENDING','STAFF')
                  ON CONFLICT (user_id, acc_no) DO UPDATE SET status=CASE WHEN portal_accounts.status='LINKED' THEN 'LINKED' ELSE 'PENDING' END""", (u["id"], acc))
    _log(req, u, "PORTAL_LINK", f"{acc} PENDING (no phone on record)")
    return {"status": "PENDING", "message": "This account has no phone number on record. Visit our office with your ID (or call us) and we will add it."}


@router.post("/accounts/link/verify")
def link_verify(req: Request, body: dict, u=Depends(me)):
    r = SEC.verify(body.get("verification_id"), body.get("code"), "LINK")
    if r["user_id"] != u["id"]:
        raise HTTPException(403, "This code was not requested by you")
    db.execute("""INSERT INTO portal_accounts (user_id, acc_no, status, method, decided_by, decided_at) VALUES (%s,%s,'LINKED','OWNER_CODE',%s,now())
                  ON CONFLICT (user_id, acc_no) DO UPDATE SET status='LINKED', method='OWNER_CODE', decided_by=EXCLUDED.decided_by, decided_at=now(), revoked_reason=NULL""",
               (u["id"], r["acc_no"], f"code to the account's phone {SEC.mask(r['phone'])}"))
    _log(req, u, "PORTAL_LINK", f"{r['acc_no']} OWNER_CODE")
    return {"status": "LINKED", "acc_no": r["acc_no"], "message": "Added to your profile."}


@router.get("/accounts/{acc_no}")
def account(acc_no: str, u=Depends(me)):
    return _account(acc_no, u)


@router.get("/accounts/{acc_no}/addable")
def account_addable(acc_no: str, u=Depends(me)):
    from ..cis.requests import addable_service
    _mine(u, acc_no)
    a = db.fetch_one("SELECT service FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    svc, why = addable_service(a["service"] if a else None)
    return {"service": svc, "why": why, "current": a["service"] if a else None}


def _account(acc_no: str, u):
    from ..cis.accounts import balance, get, history
    _mine(u, acc_no)
    a = get(acc_no)
    keep = ("acc_no", "name", "status", "service", "category", "zone", "route", "meter_no", "plot_no", "landmark", "mobile", "email",
            "id_no", "latitude", "longitude", "created_on")
    return {"account": {k: a.get(k) for k in keep}, "balance": balance(acc_no),
            "history": [h for h in history(acc_no, 24)],
            "invoices": plain(db.fetch_all("SELECT invoice_no, inv_date, period, amount, status, kind, m3 FROM cis_invoices WHERE acc_no=%s "
                                           "AND status <> 'CANCEL_PENDING' ORDER BY inv_date DESC, id DESC LIMIT 36", (acc_no,))),
            "bills": plain(db.fetch_all("""SELECT period, water_billed m3, coalesce(total_bill, water+sewer+sanitation_levy) amount FROM billing_listing
                                           WHERE acc_no=%s AND stage='POSTED' ORDER BY period DESC LIMIT 24""", (acc_no,))),
            "payments": plain(db.fetch_all("""SELECT * FROM (SELECT receipt_no ref, paid_at::date d, amount, method FROM cis_payments WHERE acc_no=%s AND status='POSTED'
                                              UNION ALL SELECT rcpt_code, rcpt_date, amount, 'M-PESA/BANK' FROM collections WHERE acc_no=%s AND origin='FILE') x
                                              ORDER BY d DESC LIMIT 36""", (acc_no, acc_no))),
            "plans": plain(db.fetch_all("""SELECT p.plan_no, p.plan_type, p.arrears, p.installments, p.installment, p.status, p.start_date,
                                              (SELECT json_agg(json_build_object('n', i.n, 'due', i.due_date, 'amount', i.amount, 'status', i.status) ORDER BY i.n)
                                               FROM cis_plan_installments i WHERE i.plan_id=p.id) schedule
                                           FROM cis_payment_plans p WHERE acc_no=%s ORDER BY id DESC""", (acc_no,))),
            "paybill": config.COMPANY["paybill"]}


@router.get("/accounts/{acc_no}/statement.pdf")
def statement(req: Request, acc_no: str, months: int = 12, u=Depends(me)):
    _mine(u, acc_no)
    end = date.today()
    start = (end.replace(day=1) - timedelta(days=31 * (min(months, 36) - 1))).replace(day=1)
    _log(req, u, "PORTAL_STATEMENT", acc_no)
    return Response(documents.statement(acc_no, start, end), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="statement_{acc_no}.pdf"'})


@router.get("/accounts/{acc_no}/bill.pdf")
def bill(acc_no: str, period: str = "", u=Depends(me)):
    _mine(u, acc_no)
    if period:
        try:
            per = date.fromisoformat(period[:10])
        except ValueError:
            raise HTTPException(400, "period is YYYY-MM-DD") from None
        return Response(documents.water_bill(acc_no, per), media_type="application/pdf")
    p = db.fetch_one("SELECT max(period) p FROM billing_listing WHERE acc_no=%s", (acc_no,))
    if not p or not p["p"]:
        raise HTTPException(404, "No bill yet")
    return Response(documents.water_bill(acc_no, p["p"]), media_type="application/pdf")


# v4.6: paying moved to selfservice.py (prompt → live status → receipt)


@router.get("/requests")
def my_requests(u=Depends(me)):
    linked = [r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM portal_accounts WHERE user_id=%s AND status='LINKED'", (u["id"],))]
    rows = db.fetch_all("""SELECT ref, kind, category, acc_no, subject, status, created_at, updated_at, resolution FROM cis_requests
                           WHERE portal_user_id=%s OR acc_no = ANY(%s) ORDER BY id DESC LIMIT 100""", (u["id"], linked))
    return plain(rows)


@router.post("/requests")
def new_request(req: Request, body: dict, u=Depends(me)):
    if body.get("acc_no"):
        _mine(u, body["acc_no"], write=(body.get("kind") or "").upper() not in ("COMPLAINT",))
    if (body.get("kind") or "").upper() in ("COMPLAINT", "INCIDENT"):      # v4.0: complaints and incidents are CRM tickets
        from ..crm import tickets as CRM
        r = CRM.from_legacy({**body, "contact_phone": u["phone"], "contact_name": u["name"]}, f"portal:{u['phone']}", "PORTAL", u["id"])
    else:
        r = RQ.create(body, f"portal:{u['phone']}", "PORTAL", u["id"])
    _log(req, u, "PORTAL_REQUEST", f"{r['ref']} {body.get('kind')}")
    return r


def _my_request(u, ref):
    r = db.fetch_one("SELECT * FROM cis_requests WHERE ref=%s", (ref,))
    if not r:
        raise HTTPException(404, "Not found")
    if r["portal_user_id"] != u["id"]:
        if not r["acc_no"]:
            raise HTTPException(403, "Not yours")
        _mine(u, r["acc_no"])
    return r


@router.get("/requests/{ref}")
def request_detail(ref: str, u=Depends(me)):
    _my_request(u, ref)
    return RQ.detail(ref, customer_view=True)


@router.post("/requests/{ref}/notes")
def request_note(req: Request, ref: str, body: dict, u=Depends(me)):
    _my_request(u, ref)
    return RQ.note(ref, body.get("note", ""), f"portal:{u['phone']}", from_customer=True)


@router.put("/requests/{ref}/cancel")
def request_cancel(ref: str, body: dict, u=Depends(me)):
    _my_request(u, ref)
    return RQ.cancel(ref, body.get("reason", ""), f"portal:{u['phone']}", customer=True)


@router.get("/documents/{doc_id}")
def document(doc_id: int, u=Depends(me)):
    d, p = DOC.get(doc_id)
    if d["owner_type"] == "REQUEST":
        _my_request(u, d["owner_ref"])
    elif d["owner_type"] == "CRM":
        from ..crm.api import _mine as crm_mine
        crm_mine(u, d["owner_ref"])
    elif d["owner_type"] == "APPLICATION":
        if not db.fetch_one("SELECT 1 FROM cis_applications WHERE app_no=%s AND portal_user_id=%s", (d["owner_ref"], u["id"])):
            raise HTTPException(403, "Not yours")
    else:
        _mine(u, d["owner_ref"])
    return FileResponse(p, media_type=d["mime"], filename=d["filename"])


# ------------------------------------------------------------------ new connections
@router.get("/connections")
def my_connections(u=Depends(me)):
    return N.listing("", portal_user_id=u["id"])["rows"]


@router.post("/connections")
def apply(req: Request, body: dict, u=Depends(me)):
    body = {k: v for k, v in body.items() if k not in ("surveyor", "send_message", "survey_type", "survey_fee", "lead_id", "zone", "route", "scheme")}
    r = N.register({**body, "phone": body.get("phone") or "0" + u["phone"][3:]}, f"portal:{u['phone']}", "PORTAL", u["id"])
    _log(req, u, "PORTAL_CONNECTION", r["ref"])
    return r


def _my_app(u, aid):
    a = db.fetch_one("SELECT id FROM cis_applications WHERE id=%s AND portal_user_id=%s", (aid, u["id"]))
    if not a:
        raise HTTPException(404, "Not found")


@router.get("/connections/{aid}")
def connection(aid: int, u=Depends(me)):
    _my_app(u, aid)
    return N.detail(aid, customer_view=True)


@router.post("/connections/{aid}/documents")
def connection_docs(aid: int, body: dict, u=Depends(me)):
    _my_app(u, aid)
    return N.add_documents(aid, body.get("files") or [], f"portal:{u['phone']}")


@router.get("/connections/{aid}/quotation.pdf")
def quotation(aid: int, u=Depends(me)):
    _my_app(u, aid)
    return Response(N.proforma_pdf(aid), media_type="application/pdf")


@router.post("/connections/{aid}/pay")
def pay_connection(aid: int, body: dict, u=Depends(me)):
    from ..cis.messaging import mpesa_configured, stk_push
    _my_app(u, aid)
    a = db.fetch_one("SELECT * FROM cis_applications WHERE id=%s", (aid,))
    if a["status"] != "APPROVED":
        raise HTTPException(400, "Payment opens once the application is approved")
    phone = _phone(body.get("phone") or u["phone"])
    due = float(a["upfront_amount"] or 0)
    try:
        amount = round(float(body.get("amount") or due), 2)
    except (TypeError, ValueError):
        raise HTTPException(400, "Enter the amount to pay") from None
    if not 10 <= amount <= max(due, 10):
        raise HTTPException(400, f"Enter an amount between KES 10 and KES {max(due, 10):,.0f}")
    from ..ratelimit import limit                            # v4.11.1: no prompt bombing of a phone from the portal
    limit(f"portal-stk:{u['id']}", 3, 600, "Several payment prompts were sent recently: please wait a few minutes")
    limit(f"portal-stk-phone:{phone}", 3, 600, "Several payment prompts were sent to this phone recently: please wait a few minutes")
    if not mpesa_configured():
        return {"status": "NOT_CONFIGURED", "message": f"Pay KES {amount:,.0f} via M-Pesa Paybill {config.COMPANY['paybill']}, account {a['app_no']}."}
    res = stk_push(phone, amount, a["app_no"], "Connection")
    db.execute("INSERT INTO cis_payment_requests (acc_no, phone, amount, kind, status, checkout_id, created_by) VALUES (%s,%s,%s,'CONNECTION',%s,%s,%s)",
               (a["app_no"], phone, amount, "SENT" if str(res.get("ResponseCode")) == "0" else "FAILED", res.get("CheckoutRequestID"), f"portal:{u['phone']}"))
    return {"status": "SENT" if str(res.get("ResponseCode")) == "0" else "FAILED", "message": res.get("CustomerMessage") or res.get("ResponseDescription")}


@router.put("/connections/{aid}/cancel")
def cancel_connection(aid: int, body: dict, u=Depends(me)):
    _my_app(u, aid)
    return N.cancel(aid, body.get("reason", ""), f"portal:{u['phone']}", customer=True)


# ------------------------------------------------------------------ app inbox and push devices (iPhone / Android)
@router.get("/notifications")
def notifications(u=Depends(me)):
    rows = db.fetch_all("""SELECT id, acc_no, title, body, link, created_at, read_at FROM portal_notifications WHERE user_id=%s
                           ORDER BY created_at DESC LIMIT 100""", (u["id"],))
    return {"rows": [dict(r, created_at=r["created_at"].isoformat(), read_at=r["read_at"].isoformat() if r["read_at"] else None) for r in rows],
            "unread": sum(1 for r in rows if not r["read_at"])}


@router.post("/notifications/read")
def notifications_read(body: dict = None, u=Depends(me)):
    ids = (body or {}).get("ids")
    if ids:
        db.execute("UPDATE portal_notifications SET read_at=now() WHERE user_id=%s AND id = ANY(%s) AND read_at IS NULL", (u["id"], [int(i) for i in ids if str(i).isdigit()]))
    else:
        db.execute("UPDATE portal_notifications SET read_at=now() WHERE user_id=%s AND read_at IS NULL", (u["id"],))
    return {"ok": True}


@router.post("/devices")
def register_device(body: dict, u=Depends(me)):
    """The mobile app registers its push token after sign-in (Expo / FCM / APNs token)."""
    tok = str(body.get("token") or "").strip()
    if not tok or len(tok) > 400:
        raise HTTPException(400, "A device token is required")
    plat = str(body.get("platform") or "").lower()[:20] or None
    db.execute("""INSERT INTO portal_devices (user_id, token, platform, app_version, last_seen) VALUES (%s,%s,%s,%s,now())
                  ON CONFLICT (token) DO UPDATE SET user_id=EXCLUDED.user_id, platform=EXCLUDED.platform, app_version=EXCLUDED.app_version,
                  last_seen=now(), active=TRUE""", (u["id"], tok, plat, str(body.get("app_version") or "")[:20] or None))
    return {"ok": True}


@router.delete("/devices/{token}")
def unregister_device(token: str, u=Depends(me)):
    db.execute("UPDATE portal_devices SET active=FALSE WHERE user_id=%s AND token=%s", (u["id"], token))
    return {"ok": True}


# ------------------------------------------------------------------ v4.2 self-service payment arrangement
@router.get("/accounts/{acc_no}/arrangement")
def arrangement_quote(acc_no: str, months: int | None = None, down: float | None = None, u=Depends(me)):
    """What the customer can agree online: the policy for their segment, the down payment and the schedule."""
    from ..cis.collections import arrangement_quote as q
    _mine(u, acc_no)
    r = q(acc_no, None, down, months)
    r.pop("segments", None)
    return r


@router.post("/accounts/{acc_no}/arrangement")
def arrangement_request(req: Request, acc_no: str, body: dict, u=Depends(me)):
    """Signed in = accepted. Within the automatic limit it starts at once; above it, it waits for approval."""
    from ..cis.collections import arrangement_create
    _mine(u, acc_no)
    if not body.get("agree"):
        raise HTTPException(400, "Tick that you agree to the schedule")
    r = arrangement_create({"acc_no": acc_no, "months": body.get("months"), "down_payment": body.get("down_payment"), "phone": u["phone"],
                            "reason_code": body.get("reason_code"), "note": "requested on the customer portal"}, f"portal:{u['phone']}", channel="PORTAL")
    _log(req, u, "PORTAL_ARRANGEMENT", f"{acc_no} {r['plan_no']}")
    r.pop("dev_code", None)
    return r
