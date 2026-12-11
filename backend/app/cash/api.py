"""/api/cash: cash and bank (v4.22). Access: cash (view, add = statements / matching / vouchers, edit = accounts and settings,
approve = sign-offs, transfers, vouchers, imprests). /api/cash/my: a member of staff's own imprests (module imprest)."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from .. import db
from . import accounts as A
from . import banks, book, feed, forecast, imprest, matching, petty, recon, statements, transfers  # noqa: F401  (feed registers the inbox)

router = APIRouter(prefix="/api/cash", tags=["cash"])


def _me(req: Request) -> dict:
    u = getattr(req.state, "user", None)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def _can(u: dict, action: str, module: str = "cash") -> bool:
    return action in ((u.get("rights") or {}).get(module) or [])


def plain(x):
    return json.loads(json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else float(v) if isinstance(v, Decimal) else str(v)))


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(400, f"{v} is not a date") from None


# ------------------------------------------------------------------------------------------------ overview and settings
@router.get("")
def overview():
    accs = A.listing()
    total = sum(float(a["book_balance"]) for a in accs)
    return plain({
        "accounts": accs, "total": total,
        "by_kind": {k: sum(float(a["book_balance"]) for a in accs if a["kind"] == k) for k in A.KINDS},
        "open_lines": sum(a["open_lines"] for a in accs), "open_entries": sum(a["open_entries"] for a in accs),
        "suspense": db.fetch_one("SELECT count(*) n, coalesce(sum(amount),0) s FROM cash_book WHERE kind='SUSPENSE' AND status='ACTIVE' AND cleared_at IS NULL"),
        "waiting": {"recons": db.fetch_one("SELECT count(*) n FROM cash_recons WHERE status='SUBMITTED'")["n"],
                    "transfers": db.fetch_one("SELECT count(*) n FROM cash_transfers WHERE status='REQUESTED'")["n"],
                    "petty": db.fetch_one("SELECT count(*) n FROM cash_petty_vouchers WHERE status='SUBMITTED'")["n"],
                    "imprests": db.fetch_one("SELECT count(*) n FROM cash_imprests WHERE status IN ('REQUESTED','SURRENDER_SUBMITTED')")["n"],
                    "to_issue": db.fetch_one("SELECT count(*) n FROM cash_imprests WHERE status='APPROVED'")["n"]},
        "imprests_overdue": imprest.overdue(),
        "unreconciled": [a["code"] for a in accs if a["kind"] != "PETTY_CASH" and (not a["last_recon"] or a["last_recon"]["status"] != "APPROVED"
                         or (date.today() - date.fromisoformat(a["last_recon"]["as_at"])).days > 35)],
        "kinds": A.KINDS, "connectors": [k for k, c in banks.hub.CONNECTORS.items() if c.job == "bank_statements"]})


@router.get("/settings")
def get_settings():
    return A.settings()


@router.put("/settings")
def put_settings(req: Request, body: dict = Body(...)):
    return A.save_settings(body, _me(req))


# ------------------------------------------------------------------------------------------------ accounts
@router.get("/accounts")
def accounts(all: bool = False):
    return plain(A.listing(all))


@router.post("/accounts")
def account_add(req: Request, body: dict = Body(...)):
    return plain(A.save(body, _me(req)))


@router.put("/accounts/{aid}")
def account_edit(req: Request, aid: int, body: dict = Body(...)):
    return plain(A.save(body, _me(req), aid))


@router.get("/accounts/{aid}")
def account(aid: int):
    a = A.get(aid)
    sb = A.statement_balance(aid)
    return plain({"account": a, "book_balance": A.book_balance(aid), "statement": sb, "gl": A.gl_check(aid),
                  "stats": matching.stats(aid), "statements": statements.statements(aid, 30), "locked_until": matching.locked_until(aid),
                  "recons": recon.listing(aid)[:12], "counts": recon.counts(aid)[:10] if a["kind"] == "PETTY_CASH" else []})


@router.post("/accounts/{aid}/statements")
async def statement_upload(req: Request, aid: int, file: UploadFile = File(...)):
    u = _me(req)
    return plain(statements.import_file(aid, await file.read(), file.filename or "statement", u))


@router.post("/accounts/{aid}/pull")
def statement_pull(req: Request, aid: int, body: dict = Body(default={})):
    u = _me(req)
    return plain(banks.pull(aid, u["username"], _date(body.get("from")), _date(body.get("to"))))


@router.get("/accounts/{aid}/lines")
def lines(aid: int, status: str = "", d0: str = "", d1: str = "", q: str = "", limit: int = 500):
    return plain(matching.lines(aid, status, _date(d0), _date(d1), q, max(1, min(limit, 5000))))


@router.get("/accounts/{aid}/book")
def cash_book(aid: int, status: str = "", d0: str = "", d1: str = "", q: str = "", limit: int = 500):
    return plain(book.book(aid, _date(d0), _date(d1), status, q, max(1, min(limit, 5000))))


@router.post("/accounts/{aid}/automatch")
def automatch(req: Request, aid: int):
    return plain(matching.auto(aid, _me(req)["username"]))


@router.post("/accounts/{aid}/sync")
def sync(req: Request, aid: int, body: dict = Body(default={})):
    u = _me(req)
    d1 = _date(body.get("to")) or date.today()
    d0 = _date(body.get("from")) or date.fromordinal(d1.toordinal() - 31)
    return plain(book.sync_receipts(aid, d0, d1, u["username"]))


@router.get("/accounts/{aid}/exceptions")
def exceptions(aid: int, older_than: int = 0):
    return plain(matching.exceptions(aid, max(0, older_than)))


@router.post("/accounts/{aid}/match")
def match(req: Request, aid: int, body: dict = Body(...)):
    return plain(matching.match(aid, body.get("line_ids") or [], body.get("entry_ids") or [], _me(req), body.get("note")))


@router.get("/matches/{grp}")
def match_group(grp: int):
    return plain(matching.group(grp))


@router.post("/matches/{grp}/undo")
def match_undo(req: Request, grp: int, body: dict = Body(default={})):
    return plain(matching.undo(grp, _me(req), body.get("reason") or ""))


@router.post("/lines/{lid}/resolve")
def line_resolve(req: Request, lid: int, body: dict = Body(...)):
    return plain(matching.resolve(lid, body, _me(req)))


@router.post("/lines/{lid}/restore")
def line_restore(req: Request, lid: int):
    return plain(matching.unignore(lid, _me(req)))


@router.post("/entries/{eid}/reverse")
def entry_reverse(req: Request, eid: int, body: dict = Body(default={})):
    u = _me(req)
    if not _can(u, "approve"):
        raise HTTPException(403, "Reversing a cash book entry needs the cash approve right")
    return plain(book.reverse(eid, u, body.get("reason") or ""))


@router.get("/suspense")
def suspense(all: bool = False):
    return plain(book.suspense(not all))


@router.post("/entries/{eid}/clear")
def entry_clear(req: Request, eid: int, body: dict = Body(...)):
    return plain(book.clear_suspense(eid, body, _me(req)))


# ------------------------------------------------------------------------------------------------ reconciliations
@router.get("/accounts/{aid}/reconciliation")
def reconciliation(aid: int, as_at: str = ""):
    return plain(recon.statement(aid, _date(as_at)))


@router.post("/accounts/{aid}/recons")
def recon_submit(req: Request, aid: int, body: dict = Body(...)):
    return plain(recon.submit(aid, _date(body.get("as_at")) or date.today(), body.get("note"), _me(req)))


@router.get("/accounts/{aid}/counts")
def counts(aid: int):
    return plain(recon.counts(aid))


@router.post("/accounts/{aid}/counts")
def count_add(req: Request, aid: int, body: dict = Body(...)):
    return plain(recon.count(aid, body, _me(req)))


@router.get("/recons")
def recons(account_id: int | None = None, status: str = ""):
    return plain(recon.listing(account_id, status.upper()))


@router.get("/recons/{rid}")
def recon_get(rid: int):
    return plain(recon.get(rid))


@router.get("/recons/{rid}/pdf")
def recon_pdf(rid: int):
    r = recon.get(rid)
    return Response(recon.render(rid), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="reconciliation-{r["account_code"]}-{r["as_at"]}.pdf"'})


@router.post("/recons/{rid}/approve")
def recon_approve(req: Request, rid: int, body: dict = Body(default={})):
    return plain(recon.approve(rid, _me(req), body.get("note")))


@router.post("/recons/{rid}/reject")
def recon_reject(req: Request, rid: int, body: dict = Body(...)):
    return plain(recon.reject(rid, _me(req), body.get("note") or ""))


# ------------------------------------------------------------------------------------------------ transfers
@router.get("/transfers")
def transfer_list(status: str = ""):
    return plain(transfers.listing(status.upper()))


@router.post("/transfers")
def transfer_add(req: Request, body: dict = Body(...)):
    return plain(transfers.request(body, _me(req)))


@router.post("/transfers/{tid}/approve")
def transfer_approve(req: Request, tid: int, body: dict = Body(default={})):
    return plain(transfers.approve(tid, _me(req), body.get("note")))


@router.post("/transfers/{tid}/reject")
def transfer_reject(req: Request, tid: int, body: dict = Body(...)):
    return plain(transfers.reject(tid, _me(req), body.get("note") or ""))


@router.post("/transfers/{tid}/cancel")
def transfer_cancel(req: Request, tid: int):
    return plain(transfers.cancel(tid, _me(req)))


# ------------------------------------------------------------------------------------------------ petty cash
@router.get("/petty")
def petty_list(account_id: int | None = None, status: str = ""):
    return plain(petty.listing(account_id, status.upper()))


@router.post("/petty")
def petty_add(req: Request, body: dict = Body(...)):
    return plain(petty.submit(body, _me(req)))


@router.get("/petty/box/{aid}")
def petty_box(aid: int):
    return plain(petty.box(aid))


@router.post("/petty/box/{aid}/top-up")
def petty_top_up(req: Request, aid: int, body: dict = Body(...)):
    return plain(petty.top_up(aid, int(body.get("from_account") or 0), _me(req)))


@router.get("/petty/{vid}")
def petty_get(vid: int):
    return plain(petty.get(vid))


@router.post("/petty/{vid}/approve")
def petty_approve(req: Request, vid: int, body: dict = Body(default={})):
    return plain(petty.approve(vid, _me(req), body.get("note")))


@router.post("/petty/{vid}/reject")
def petty_reject(req: Request, vid: int, body: dict = Body(...)):
    return plain(petty.reject(vid, _me(req), body.get("note") or ""))


# ------------------------------------------------------------------------------------------------ imprests (the cash office)
@router.get("/imprests")
def imprest_list(status: str = "", holder: str = ""):
    return plain(imprest.listing(status.upper(), holder))


@router.get("/imprests/{iid}")
def imprest_get(iid: int):
    return plain(imprest.get(iid))


@router.post("/imprests/{iid}/approve")
def imprest_approve(req: Request, iid: int, body: dict = Body(default={})):
    return plain(imprest.approve(iid, _me(req), body.get("note")))


@router.post("/imprests/{iid}/reject")
def imprest_reject(req: Request, iid: int, body: dict = Body(...)):
    return plain(imprest.reject(iid, _me(req), body.get("note") or ""))


@router.post("/imprests/{iid}/issue")
def imprest_issue(req: Request, iid: int, body: dict = Body(...)):
    return plain(imprest.issue(iid, body, _me(req)))


@router.post("/imprests/{iid}/surrender/approve")
def imprest_accept(req: Request, iid: int, body: dict = Body(default={})):
    return plain(imprest.accept(iid, _me(req), body.get("note")))


# ------------------------------------------------------------------------------------------------ my imprests (module imprest)
def _mine(req: Request, iid: int) -> dict:
    u = _me(req)
    i = imprest.get(iid)
    if not imprest.S.same_person(i["holder"], u["username"]):
        raise HTTPException(404, "Imprest not found")
    return i


@router.get("/my/imprests")
def my_imprests(req: Request):
    u = _me(req)
    return plain({"imprests": imprest.listing("", u["username"]), "one_at_a_time": A.setting("imprest_one_at_a_time"),
                  "receipts_required": A.setting("receipts_required")})


@router.post("/my/imprests")
def my_imprest_request(req: Request, body: dict = Body(...)):
    u = _me(req)
    return plain(imprest.request({**body, "holder": u["username"]}, u))


@router.get("/my/imprests/{iid}")
def my_imprest(req: Request, iid: int):
    return plain(_mine(req, iid))


@router.post("/my/imprests/{iid}/surrender")
def my_imprest_surrender(req: Request, iid: int, body: dict = Body(...)):
    _mine(req, iid)
    return plain(imprest.surrender(iid, body, _me(req)))


@router.post("/my/imprests/{iid}/cancel")
def my_imprest_cancel(req: Request, iid: int):
    _mine(req, iid)
    return plain(imprest.cancel(iid, _me(req)))


# ------------------------------------------------------------------------------------------------ forecast
@router.get("/forecast")
def cash_forecast(weeks: int = 13, collections_pct: float = 100):
    return plain(forecast.forecast(weeks, max(0.0, min(collections_pct, 200.0))))


@router.get("/forecast/items")
def forecast_items():
    return plain(forecast.items())


@router.post("/forecast/items")
def forecast_item_add(req: Request, body: dict = Body(...)):
    return plain(forecast.save_item(body, _me(req)))


@router.put("/forecast/items/{iid}")
def forecast_item_edit(req: Request, iid: int, body: dict = Body(...)):
    return plain(forecast.save_item(body, _me(req), iid))


@router.delete("/forecast/items/{iid}")
def forecast_item_delete(iid: int):
    return forecast.delete_item(iid)


# ------------------------------------------------------------------------------------------------ sample statements
SAMPLES = {
    "mt940": ("sample-statement.sta", "text/plain", ":20:STMT0001\n:25:0123456789\n:28C:1/1\n:60F:C260101KES100000,00\n"
              ":61:2601020102C2500,00NTRFQK7ABC1234//FT26002001\n:86:/ORDP/JANE WANJIKU/REMI/ACC 1002345\n"
              ":61:2601030103D150,00NCHGNONREF//CHG26003\n:86:LEDGER FEE\n:62F:C260103KES102350,00\n-"),
    "camt": ("sample-statement.xml", "application/xml",
             '<?xml version="1.0" encoding="UTF-8"?>\n<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt><Id>1</Id>'
             '<Acct><Id><Othr><Id>0123456789</Id></Othr></Id></Acct>'
             '<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="KES">100000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>'
             '<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="KES">102350.00</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>'
             '<Ntry><Amt Ccy="KES">2500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><BookgDt><Dt>2026-01-02</Dt></BookgDt><ValDt><Dt>2026-01-02</Dt></ValDt>'
             '<AcctSvcrRef>FT26002001</AcctSvcrRef><NtryDtls><TxDtls><RmtInf><Ustrd>ACC 1002345</Ustrd></RmtInf>'
             '<RltdPties><Dbtr><Nm>JANE WANJIKU</Nm></Dbtr></RltdPties></TxDtls></NtryDtls></Ntry>'
             '<Ntry><Amt Ccy="KES">150.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-01-03</Dt></BookgDt><AcctSvcrRef>CHG26003</AcctSvcrRef>'
             '<AddtlNtryInf>LEDGER FEE</AddtlNtryInf></Ntry></Stmt></BkToCstmrStmt></Document>'),
    "csv": ("sample-statement.csv", "text/csv", "Date,Reference,Details,Money In,Money Out,Balance\n02/01/2026,FT26002001,JANE WANJIKU ACC 1002345,2500,,102500\n"
            "03/01/2026,CHG26003,LEDGER FEE,,150,102350\n"),
}


@router.get("/template")
def template(format: str = "csv"):
    if format not in SAMPLES:
        raise HTTPException(404, "Formats: mt940, camt, csv")
    name, mime, body = SAMPLES[format]
    return Response(body.encode(), media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})
