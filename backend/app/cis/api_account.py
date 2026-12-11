"""Customer account view: one endpoint per tab, so each tab loads only what it shows."""
from fastapi import APIRouter, Body, Header, Request
from fastapi.responses import Response

from .. import db
from . import account360 as X, outbound as O, recurring as RB
from .accounts import balance, get, history
from .common import audit, plain, rules

router = APIRouter(prefix="/api/cis/accounts", tags=["customer account view"])
public = APIRouter(prefix="/api/public", tags=["document links"])


@router.get("/{acc_no}/overview")
def overview(acc_no: str):
    a = get(acc_no)
    open_promise = db.fetch_one("SELECT amount, due_date FROM cis_promises WHERE acc_no=%s AND status='OPEN' ORDER BY due_date LIMIT 1", (acc_no,))
    plan = db.fetch_one("""SELECT plan_no, installment, status FROM cis_payment_plans WHERE acc_no=%s AND status IN ('PENDING','ACTIVE')
                           AND coalesce(plan_type,'ARREARS')='ARREARS' ORDER BY id DESC LIMIT 1""", (acc_no,))
    disc = db.fetch_one("""SELECT order_no, status FROM cis_disconnections WHERE acc_no=%s AND status NOT IN ('RECONNECTED','CANCELLED')
                           ORDER BY id DESC LIMIT 1""", (acc_no,))
    rec = plain(db.fetch_all("SELECT code, description, basis, amount, percent FROM cis_recurring_bills WHERE acc_no=%s AND active ORDER BY code", (acc_no,)))
    from .requests import addable_service
    add_svc, add_why = addable_service(a.get("service"))
    return {"add_service": add_svc, "add_service_why": add_why, "account": a, "balance": balance(acc_no), "history": history(acc_no), "rules": rules(), "counts": X.counts(acc_no),
            "promise": plain(open_promise), "plan": plain(plan), "open_disconnection": plain(disc), "recurring": rec}


@router.get("/{acc_no}/readings")
def tab_readings(acc_no: str):
    return X.readings(acc_no)


@router.get("/{acc_no}/bills")
def tab_bills(acc_no: str):
    return X.bills(acc_no)


@router.get("/{acc_no}/materials")
def tab_materials(acc_no: str):
    return X.materials(acc_no)


@router.get("/{acc_no}/payments")
def tab_payments(acc_no: str):
    return X.payments(acc_no)


@router.get("/{acc_no}/ledger")
def tab_ledger(acc_no: str):
    return X.ledger(acc_no)


@router.get("/{acc_no}/disconnections")
def tab_disconnections(acc_no: str):
    return X.disconnections(acc_no)


@router.get("/{acc_no}/commitments")
def tab_commitments(acc_no: str):
    return X.commitments(acc_no)


@router.get("/{acc_no}/location")
def tab_location(acc_no: str):
    return X.location(acc_no)


@router.get("/{acc_no}/messages")
def tab_messages(acc_no: str):
    return X.messages(acc_no)


@router.get("/{acc_no}/audit")
def tab_audit(acc_no: str):
    return X.audit_trail(acc_no)


@router.get("/{acc_no}/recurring")
def tab_recurring(acc_no: str):
    return RB.listing(acc_no)


@router.put("/{acc_no}/recurring/{rid}")
def recurring_toggle(acc_no: str, rid: int, body: dict, x_user: str = Header(None)):
    return RB.toggle(acc_no, rid, bool(body.get("active")), body.get("reason", ""), x_user)


@router.post("/{acc_no}/recurring")
def recurring_add(acc_no: str, body: dict, x_user: str = Header(None)):
    return RB.add(acc_no, body, x_user)


@router.get("/{acc_no}/send/options")
def send_options(acc_no: str):
    return O.options(acc_no)


@router.post("/{acc_no}/send")
def send(acc_no: str, request: Request, body: dict = Body(...), x_user: str = Header(None)):
    return O.send(acc_no, {**body, "_base": str(request.base_url)}, x_user)


@router.get("/{acc_no}/pdf")
def account_pdf(acc_no: str, kind: str, period: str | None = None, invoice_no: str | None = None, start: str | None = None,
                end: str | None = None, download: bool = False):
    """View / print / download a bill, statement or ledger (the browser's PDF viewer prints it)."""
    p = O._doc_params({"kind": kind, "period": period, "invoice_no": invoice_no, "start": start, "end": end}, acc_no)
    pdf, name = O.render(kind.upper(), acc_no, p)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"', "Cache-Control": "private, no-store"})


@public.get("/d/{token}")
def open_link(token: str, request: Request):
    """A document link sent to the customer (SMS, WhatsApp, email, app). Signed and time-limited; no sign-in."""
    d = O.read_token(token)
    pdf, name = O.render(d["k"], d["a"], d["p"])
    audit("account", d["a"], "LINK_OPENED", {"acc_no": d["a"], "doc": d["k"], "ip": request.client.host if request.client else None}, "customer")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"})
