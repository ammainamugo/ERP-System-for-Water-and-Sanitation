"""Payment vouchers, payment runs, bank files, M-Pesa payouts, withholding certificates and remittance advices.

  voucher   one supplier, the approved invoices it pays (all or part), the withholding taken from them, the net to pay; prepared
            by one person and approved by another (approval payment_voucher, levels by amount); an invoice without a valid eTIMS
            number, on hold or with an unaccepted variance is never on a voucher
  run       approved vouchers paid together from one cash account on one day. Before it can be approved every supplier's PIN and
            tax compliance certificate are checked at KRA (a check younger than check_days is reused); one approval (payment_run)
            then: the bank file is written (PesaLink bulk CSV, ISO 20022 pain.001 for host-to-host, or the bank's CSV), filed in the
            document library with its SHA-256; bank and cheque vouchers are posted at once — Dr trade payables, Cr the bank, Cr
            withholding tax, Cr withholding VAT — with a cash book entry for the bank statement to match; M-Pesa vouchers go to the
            payout connector and post when Safaricom confirms (a failure leaves the invoice owed and the voucher FAILED)
  after     a withholding certificate for each deduction (the internal advice: the iTax certificate number is recorded when the
            monthly return is filed) and a remittance advice emailed to the supplier with the certificates attached
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date, datetime
from xml.sax.saxutils import escape

from fastapi import HTTPException

from .. import config, db
from ..approvals import service as S
from ..cash import accounts as CA
from ..cash import book as CB
from ..dms import core as dms
from ..gl import posting as P
from ..hub import core as hub
from ..hub import email as mail
from ..hub import payouts
from . import common as C
from . import invoices as I
from . import suppliers as SUP

dms.record("AP_VOUCHER", "Payment voucher", ("payables", "view"), path=lambda r: f"/finance/payables?tab=vouchers&v={r}")
dms.record("AP_RUN", "Payment run", ("payables", "view"), path=lambda r: f"/finance/payables?tab=runs&r={r}")


# ------------------------------------------------------------------------------------------------ vouchers
def vget(vid: int) -> dict:
    v = db.fetch_one("SELECT v.*, s.name supplier_name, s.code supplier_code FROM ap_vouchers v JOIN ap_suppliers s ON s.id=v.supplier_id WHERE v.id=%s", (vid,))
    if not v:
        raise HTTPException(404, "Voucher not found")
    v["levels_given"] = S.pending("payment_voucher", v["voucher_no"])
    v["certs"] = db.fetch_all("SELECT id, cert_no, kind, taxable, rate, amount, dms_id FROM ap_wht_certs WHERE voucher_id=%s ORDER BY kind", (vid,))
    return v


def vlist(status: str = "", supplier_id: int | None = None, run_id: int | None = None) -> list[dict]:
    return db.fetch_all("""SELECT v.id, v.voucher_no, v.gross, v.wht, v.whvat, v.net, v.method, v.status, v.run_id, v.prepared_by, v.prepared_at, v.pay_ref,
                                  v.fail_reason, s.name supplier_name, s.id supplier_id FROM ap_vouchers v JOIN ap_suppliers s ON s.id=v.supplier_id
                           WHERE (%s='' OR v.status=%s) AND (%s::int IS NULL OR v.supplier_id=%s) AND (%s::bigint IS NULL OR v.run_id=%s)
                           ORDER BY v.prepared_at DESC LIMIT 1000""", (status, status, supplier_id, supplier_id, run_id, run_id))


def _held(invoice_id: int, exclude_voucher: int | None = None) -> C.Decimal:
    """What other live vouchers already hold of an invoice."""
    rows = db.fetch_all("""SELECT items FROM ap_vouchers WHERE status IN ('SUBMITTED','APPROVED','IN_RUN') AND id <> %s""", (exclude_voucher or 0,))
    return sum((C.d(it["amount"]) for r in rows for it in r["items"] if it["invoice_id"] == invoice_id), C.d(0))


def prepare(body: dict, by) -> dict:
    """A voucher for one supplier: the invoices (and credit notes) it pays, each in full unless an amount is given."""
    by = C.user(by)
    s = SUP.get(int(body.get("supplier_id") or 0))
    items = []
    gross = wht = whvat = C.d(0)
    for it in body.get("items") or [{"invoice_id": x["id"]} for x in I.listing("OPEN", s["id"])]:
        i = I.refresh(int(it["invoice_id"]))
        if i["supplier_id"] != s["id"]:
            raise HTTPException(400, f"{i['inv_no']} is not {s['name']}'s")
        if i["status"] not in ("APPROVED", "PARTLY_PAID"):
            raise HTTPException(400, f"{i['inv_no']} is {i['status'].lower()}: only approved invoices are paid")
        why = I.blocker(i)
        if why:
            raise HTTPException(409, f"{i['inv_no']} cannot be paid: {why}")
        left = C.d(i["total"]) - C.d(i["paid"]) - _held(i["id"])
        amt = C.d(it.get("amount")) if it.get("amount") not in (None, "") else left
        if amt <= 0 or amt > left:
            raise HTTPException(400, f"{i['inv_no']}: {left:,.2f} can still be paid")
        share = amt / C.d(i["total"]) if C.d(i["total"]) else C.Decimal(0)
        sign = 1 if i["kind"] == "INVOICE" else -1
        w, wv = C.d(C.d(i["wht"]) * share), C.d(C.d(i["whvat"]) * share)
        items.append({"invoice_id": i["id"], "inv_no": i["inv_no"], "supplier_ref": i["supplier_ref"], "kind": i["kind"], "amount": float(amt),
                      "wht": float(w), "whvat": float(wv), "sign": sign})
        gross += sign * amt
        wht += sign * w
        whvat += sign * wv
    if not items:
        raise HTTPException(400, f"{s['name']} has nothing approved to pay")
    net = gross - wht - whvat
    if net <= 0:
        raise HTTPException(400, "The credit notes cover the invoices: nothing to pay")
    with db.connect() as c:
        no = C.number("PV", c)
        vid = c.execute("""INSERT INTO ap_vouchers (voucher_no, supplier_id, items, gross, wht, whvat, net, method, prepared_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (no, s["id"], json.dumps(items), gross, wht, whvat, net, s["method"], by)).fetchone()[0]
    return vget(vid)


def vapprove(vid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    v = vget(vid)
    if v["status"] != "SUBMITTED":
        raise HTTPException(409, f"The voucher is {v['status'].lower()}")
    for it in v["items"]:
        why = I.blocker(I.refresh(it["invoice_id"]))
        if why:
            raise HTTPException(409, f"{it['inv_no']} cannot be paid: {why}")

    def do():
        db.execute("UPDATE ap_vouchers SET status='APPROVED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, vid))
        return vget(vid)
    return S.gated("payment_voucher", v["voucher_no"], by, do, note, maker=v["prepared_by"], what="prepared the voucher", amount=v["net"])


def vreject(vid: int, by, note: str) -> dict:
    by = C.user(by)
    v = vget(vid)
    if v["status"] not in ("SUBMITTED", "APPROVED"):
        raise HTTPException(409, f"The voucher is {v['status'].lower()}")
    if not (note or "").strip():
        raise HTTPException(400, "Say why")
    S.not_same(v["prepared_by"], by, "prepared the voucher", "payment_voucher", v["voucher_no"])
    db.execute("UPDATE ap_vouchers SET status='REJECTED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note.strip(), vid))
    S.reset("payment_voucher", v["voucher_no"], by, "rejected")
    return vget(vid)


# ------------------------------------------------------------------------------------------------ runs
def rget(rid: int) -> dict:
    r = db.fetch_one("SELECT * FROM ap_runs WHERE id=%s", (rid,))
    if not r:
        raise HTTPException(404, "Payment run not found")
    r["vouchers"] = vlist("", None, rid)
    r["account"] = CA.get(r["cash_account"])
    r["levels_given"] = S.pending("payment_run", r["run_no"])
    r["by_status"] = {s: sum(1 for v in r["vouchers"] if v["status"] == s) for s in ("IN_RUN", "PAID", "FAILED")}
    return r


def rlist() -> list[dict]:
    return [dict(x, account_code=CA.get(x["cash_account"])["code"]) for x in db.fetch_all("SELECT * FROM ap_runs ORDER BY created_at DESC LIMIT 200")]


def create_run(body: dict, by) -> dict:
    """A run of approved vouchers (those chosen, or every approved one) from one cash account."""
    by = C.user(by)
    acc = CA.get(int(body.get("cash_account") or 0))
    if acc["kind"] == "PETTY_CASH" or not acc["active"]:
        raise HTTPException(400, "Pay from an active bank or M-Pesa account")
    fmt = (body.get("format") or "PESALINK_CSV").upper()
    if fmt not in ("PESALINK_CSV", "PAIN001", "BANK_CSV"):
        raise HTTPException(400, "Format: PESALINK_CSV, PAIN001 or BANK_CSV")
    ids = [int(x) for x in body.get("voucher_ids") or []] or [v["id"] for v in vlist("APPROVED")]
    if not ids:
        raise HTTPException(400, "No approved vouchers to pay")
    with db.connect() as c:
        no = C.number("RUN", c)
        rid = c.execute("""INSERT INTO ap_runs (run_no, pay_date, cash_account, format, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                        (no, body.get("pay_date") or date.today(), acc["id"], fmt, by)).fetchone()[0]
        n = c.execute("UPDATE ap_vouchers SET status='IN_RUN', run_id=%s WHERE id = ANY(%s) AND status='APPROVED' RETURNING id", (rid, ids)).fetchall()
        if len(n) != len(set(ids)):
            raise HTTPException(409, "A voucher chosen is not approved (or is already in a run)")
        c.execute("UPDATE ap_runs SET total=(SELECT sum(net) FROM ap_vouchers WHERE run_id=%s), count=%s WHERE id=%s", (rid, len(n), rid))
    return rget(rid)


def remove_from_run(rid: int, vid: int, by) -> dict:
    by = C.user(by)
    r = rget(rid)
    if r["status"] not in ("DRAFT", "SUBMITTED"):
        raise HTTPException(409, "The run is decided")
    db.execute("UPDATE ap_vouchers SET status='APPROVED', run_id=NULL WHERE id=%s AND run_id=%s", (vid, rid))
    db.execute("UPDATE ap_runs SET total=coalesce((SELECT sum(net) FROM ap_vouchers WHERE run_id=%s),0), count=(SELECT count(*) FROM ap_vouchers WHERE run_id=%s), "
               "status='DRAFT' WHERE id=%s", (rid, rid, rid))
    S.reset("payment_run", r["run_no"], by, "changed")
    return rget(rid)


def check_run(rid: int, by) -> dict:
    """PIN and TCC of every supplier in the run, at KRA. Suppliers that fail stop the run until taken out of it."""
    by = C.user(by)
    r = rget(rid)
    cfg = C.settings()
    from ..etims import gava
    out = {}
    for sid in sorted({v["supplier_id"] for v in r["vouchers"]}):
        s = SUP.get(sid)
        why = SUP.payable(s)
        res = {"supplier": s["name"], "pin": s["pin"], "blocked": why}
        if s["pin"]:
            for k in ("PIN", "TCC"):
                last = gava.last(k, s["pin"])
                fresh = last and (datetime.now(last["checked_at"].tzinfo) - last["checked_at"]).days < float(cfg["check_days"])
                if not fresh:
                    try:
                        last = gava.check(k, s["pin"], by, s.get("tcc_no"))
                    except HTTPException as e:
                        res[k] = {"ok": None, "error": e.detail}
                        continue
                res[k] = {"ok": last["ok"], "at": str(last["checked_at"])}
        res["ok"] = not why and (not s["pin"] or (res.get("PIN", {}).get("ok") and (res.get("TCC", {}).get("ok") or not cfg["tcc_required"])))
        out[str(sid)] = res
    db.execute("UPDATE ap_runs SET checks=%s, status=CASE WHEN status='DRAFT' THEN 'SUBMITTED' ELSE status END WHERE id=%s", (json.dumps(out, default=str), rid))
    return rget(rid)


def approve_run(rid: int, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = rget(rid)
    if r["status"] != "SUBMITTED":
        raise HTTPException(409, "Check the suppliers at KRA first (the run is then submitted)")
    bad = [c["supplier"] for c in (r["checks"] or {}).values() if not c.get("ok")]
    if bad:
        raise HTTPException(409, "Not paid until KRA and the supplier record agree: " + ", ".join(bad) + ". Take them out of the run.")
    if {str(v["supplier_id"]) for v in r["vouchers"]} - set((r["checks"] or {}).keys()):
        raise HTTPException(409, "A supplier was added after the KRA checks: check again")

    def do():
        db.execute("UPDATE ap_runs SET status='APPROVED', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s", (by, note, rid))
        bank = [v for v in r["vouchers"] if v["method"] in ("BANK", "CHEQUE")]
        if any(v["method"] == "BANK" for v in bank):
            data = bank_file(rid)
            sha = hashlib.sha256(data).hexdigest()
            ext = "xml" if r["format"] == "PAIN001" else "csv"
            doc = dms.add(data, f"{r['run_no']}.{ext}", "PAYMENT_FILE", by, title=f"Bank file {r['run_no']}", links=[("AP_RUN", r["run_no"])], doc_date=r["pay_date"])
            db.execute("UPDATE ap_runs SET file_sha=%s, file_dms_id=%s WHERE id=%s", (sha, doc["id"], rid))
        for v in bank:
            pay(v["id"], by, f"{r['run_no']}/{v['voucher_no']}")
        for v in r["vouchers"]:
            if v["method"].startswith("MPESA"):
                _payout(v["id"], by)
        _complete(rid)
        return rget(rid)
    return S.gated("payment_run", r["run_no"], by, do, note, maker=r["created_by"], what="made up the run", amount=r["total"])


def _complete(rid: int):
    left = db.fetch_one("SELECT count(*) n FROM ap_vouchers WHERE run_id=%s AND status='IN_RUN'", (rid,))["n"]
    if not left:
        db.execute("UPDATE ap_runs SET status='COMPLETED' WHERE id=%s AND status='APPROVED'", (rid,))


# ------------------------------------------------------------------------------------------------ paying one voucher
def pay(vid: int, by: str, ref: str) -> dict:
    """Post the payment of a voucher (bank and cheque at the run's approval; M-Pesa on Safaricom's confirmation)."""
    v = vget(vid)
    if v["status"] == "PAID":
        return v
    r = rget(v["run_id"])
    acc = r["account"]
    cfg = C.settings()
    lines = [{"account_no": cfg["payables_account"], "debit": C.d(v["gross"]), "credit": 0, "memo": f"{v['voucher_no']} {v['supplier_name']}"[:200]},
             {"account_no": acc["gl_account_no"], "debit": 0, "credit": C.d(v["net"]), "memo": f"{v['voucher_no']} {ref}"[:200]}]
    if C.d(v["wht"]):
        lines.append({"account_no": cfg["wht_account"], "debit": 0, "credit": C.d(v["wht"]), "memo": f"{v['voucher_no']} withholding tax"})
    if C.d(v["whvat"]):
        lines.append({"account_no": cfg["whvat_account"], "debit": 0, "credit": C.d(v["whvat"]), "memo": f"{v['voucher_no']} withholding VAT"})
    p = P.post_event("payables", f"PAY/{v['voucher_no']}", 1, "AP_PAYMENT", r["pay_date"], lines, by,
                     description=f"Payment {v['voucher_no']} to {v['supplier_name']}"[:300], posting_date=r["pay_date"])
    e = CB.insert(acc["id"], r["pay_date"], -C.d(v["net"]), "PAYMENT", "PAYABLES", v["voucher_no"], by, ref=ref[:60],
                  description=f"Payment {v['voucher_no']} ({r['run_no']})", counterparty=v["supplier_name"], gl_account_no=cfg["payables_account"],
                  posting_id=p["id"])
    with db.connect() as c:
        c.execute("UPDATE ap_vouchers SET status='PAID', paid_at=now(), pay_ref=%s, posting_id=%s, cash_entry_id=%s WHERE id=%s", (ref, p["id"], e["id"], vid))
        for it in v["items"]:
            c.execute("""UPDATE ap_invoices SET paid = paid + %s, status = CASE WHEN paid + %s >= total THEN 'PAID' ELSE 'PARTLY_PAID' END WHERE id=%s""",
                      (C.d(it["amount"]), C.d(it["amount"]), it["invoice_id"]))
    certificates(vid)
    remittance(vid, by)
    return vget(vid)


def _payout(vid: int, by: str):
    v = vget(vid)
    s = SUP.get(v["supplier_id"])
    m = s["mpesa"] or {}
    op, p = ("B2C", {"phone": m.get("phone")}) if s["method"] == "MPESA_B2C" else \
        ("B2B", {"shortcode": m.get("paybill") or m.get("till"), "kind": "PAYBILL" if m.get("paybill") else "TILL", "account": m.get("account")})
    try:
        provider, res = hub.dispatch("payouts", op, {**p, "amount": float(v["net"]), "ref": v["voucher_no"], "remarks": f"Payment {v['voucher_no']}"})
    except (hub.Unavailable, hub.Rejected) as e:
        db.execute("UPDATE ap_vouchers SET status='FAILED', fail_reason=%s WHERE id=%s", (str(e)[:300], vid))
        return
    conv = (res or {}).get("conversation_id")
    if conv and db.fetch_one("SELECT status FROM ap_vouchers WHERE id=%s", (vid,))["status"] == "IN_RUN":
        db.execute("UPDATE ap_vouchers SET conversation=%s WHERE id=%s AND conversation IS NULL", (conv, vid))
        pend = PENDING.pop(conv, None)                         # the simulator answers before we know its id
        if pend:
            _on_result(conv, *pend)


PENDING: dict = {}


@payouts.on_result
def _on_result(conv: str, ok: bool, receipt: str | None, raw):
    v = db.fetch_one("SELECT id, run_id, status FROM ap_vouchers WHERE conversation=%s", (conv,))
    if not v:
        ref = (raw or {}).get("ref") if isinstance(raw, dict) else None
        v = db.fetch_one("SELECT id, run_id, status FROM ap_vouchers WHERE voucher_no=%s AND conversation IS NULL", (ref,)) if ref else None
        if v:
            PENDING[conv] = (ok, receipt, raw)
            return {"pending": True}
        return {"unknown": conv}
    if v["status"] != "IN_RUN":
        return {"already": v["status"]}
    if ok:
        pay(v["id"], "M-PESA", receipt or conv)
    else:
        db.execute("UPDATE ap_vouchers SET status='FAILED', fail_reason=%s WHERE id=%s", (json.dumps(raw, default=str)[:300] if raw else "failed", v["id"]))
    _complete(v["run_id"])
    return {"voucher": v["id"], "ok": ok}


def retry_failed(vid: int, by) -> dict:
    """A failed M-Pesa voucher goes back to approved, for the next run (check the number first)."""
    by = C.user(by)
    v = vget(vid)
    if v["status"] != "FAILED":
        raise HTTPException(409, "Only a failed voucher")
    db.execute("UPDATE ap_vouchers SET status='APPROVED', run_id=NULL, conversation=NULL WHERE id=%s", (vid,))
    return vget(vid)


# ------------------------------------------------------------------------------------------------ the bank file
def bank_file(rid: int) -> bytes:
    r = rget(rid)
    acc = r["account"]
    rows = []
    for v in r["vouchers"]:
        if v["method"] != "BANK" or v["status"] not in ("IN_RUN", "PAID"):
            continue
        s = SUP.get(v["supplier_id"])
        b = s["bank"] or {}
        rows.append({"ref": v["voucher_no"], "name": (b.get("account_name") or s["name"])[:70], "bank_code": b.get("bank_code") or "", "branch_code": b.get("branch_code") or "",
                     "account": b["account_no"], "amount": f"{C.d(v['net']):.2f}", "narrative": f"PAYMENT {v['voucher_no']}"[:35], "email": s.get("email") or "",
                     "swift": b.get("swift") or "", "bank": b.get("bank") or ""})
    if r["format"] == "PAIN001":
        return _pain001(r, acc, rows)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    if r["format"] == "PESALINK_CSV":
        w.writerow(["Beneficiary Name", "Bank Code", "Branch Code", "Account Number", "Amount", "Currency", "Payment Reference", "Narration", "Email"])
        for x in rows:
            w.writerow([x["name"], x["bank_code"], x["branch_code"], x["account"], x["amount"], "KES", x["ref"], x["narrative"], x["email"]])
    else:
        w.writerow(["Debit Account", "Value Date", "Beneficiary", "Bank", "Branch Code", "Account", "Amount", "Reference"])
        for x in rows:
            w.writerow([acc["account_no"], r["pay_date"], x["name"], x["bank"], x["branch_code"], x["account"], x["amount"], x["ref"]])
    return buf.getvalue().encode()


def _pain001(r: dict, acc: dict, rows: list[dict]) -> bytes:
    total = sum(C.d(x["amount"]) for x in rows)
    now = datetime.now().replace(microsecond=0).isoformat()
    org = escape(config.COMPANY.get("name") or "Water company")
    tx = "".join(f"""
      <CdtTrfTxInf><PmtId><EndToEndId>{escape(x['ref'])}</EndToEndId></PmtId><Amt><InstdAmt Ccy="KES">{x['amount']}</InstdAmt></Amt>
        <CdtrAgt><FinInstnId>{f"<BICFI>{escape(x['swift'])}</BICFI>" if x['swift'] else ""}<ClrSysMmbId><MmbId>{escape(x['bank_code'] + x['branch_code'])}</MmbId></ClrSysMmbId></FinInstnId></CdtrAgt>
        <Cdtr><Nm>{escape(x['name'])}</Nm></Cdtr><CdtrAcct><Id><Othr><Id>{escape(x['account'])}</Id></Othr></Id></CdtrAcct>
        <RmtInf><Ustrd>{escape(x['narrative'])}</Ustrd></RmtInf></CdtTrfTxInf>""" for x in rows)
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"><CstmrCdtTrfInitn>
  <GrpHdr><MsgId>{escape(r['run_no'])}</MsgId><CreDtTm>{now}</CreDtTm><NbOfTxs>{len(rows)}</NbOfTxs><CtrlSum>{total:.2f}</CtrlSum><InitgPty><Nm>{org}</Nm></InitgPty></GrpHdr>
  <PmtInf><PmtInfId>{escape(r['run_no'])}</PmtInfId><PmtMtd>TRF</PmtMtd><NbOfTxs>{len(rows)}</NbOfTxs><CtrlSum>{total:.2f}</CtrlSum><ReqdExctnDt>{r['pay_date']}</ReqdExctnDt>
    <Dbtr><Nm>{org}</Nm></Dbtr><DbtrAcct><Id><Othr><Id>{escape(acc.get('account_no') or '')}</Id></Othr></Id></DbtrAcct><DbtrAgt><FinInstnId><Nm>{escape(acc.get('bank') or '')}</Nm></FinInstnId></DbtrAgt>{tx}
  </PmtInf></CstmrCdtTrfInitn></Document>
"""
    return xml.encode()


# ------------------------------------------------------------------------------------------------ certificates and remittances
def certificates(vid: int) -> list[dict]:
    v = vget(vid)
    s = SUP.get(v["supplier_id"])
    out = []
    for kind, amt in (("WHT", C.d(v["wht"])), ("WHVAT", C.d(v["whvat"]))):
        if amt <= 0 or db.fetch_one("SELECT 1 FROM ap_wht_certs WHERE voucher_id=%s AND kind=%s", (vid, kind)):
            continue
        taxable = C.d(0)
        for it in v["items"]:
            inv = I.get(it["invoice_id"])
            share = C.d(it["amount"]) / C.d(inv["total"]) if C.d(inv["total"]) else 0
            if kind == "WHT":
                taxable += C.d(C.d(inv["subtotal"]) * share) * it["sign"]
            else:
                taxable += C.d(sum(C.d(C.d(l["qty"]) * C.d(l["unit_price"])) for l in inv["lines"] if float(l.get("vat_rate") or 0) > 0) * share) * it["sign"]
        rate = C.d(amt / taxable * 100) if taxable else C.d(0)
        with db.connect() as c:
            no = C.number("WHVAT" if kind == "WHVAT" else "WHT", c)
            cid = c.execute("""INSERT INTO ap_wht_certs (cert_no, kind, supplier_id, voucher_id, taxable, rate, amount, period) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                               RETURNING id""", (no, kind, s["id"], vid, taxable, rate, amt, date.today().replace(day=1))).fetchone()[0]
        pdf = _cert_pdf(no, kind, s, v, taxable, rate, amt)
        doc = dms.add(pdf, f"{no}.pdf", "WHT_CERTIFICATE", "system", title=f"{'Withholding VAT' if kind == 'WHVAT' else 'Withholding tax'} {no} — {s['name']}",
                      links=[("AP_VOUCHER", v["voucher_no"]), ("SUPPLIER", s["code"])])
        db.execute("UPDATE ap_wht_certs SET dms_id=%s WHERE id=%s", (doc["id"], cid))
        out.append({"cert_no": no, "kind": kind, "amount": amt})
    return out


def _pdf(title: str, rows: list[list], foot: list[str]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm, title=title, invariant=1)
    co = config.COMPANY
    t = Table(rows, colWidths=[60 * mm, 110 * mm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
    story = [Paragraph(co.get("name") or "", st["Title"]), Paragraph(f"{co.get('address') or ''} · PIN {co.get('pin') or ''}", st["Normal"]), Spacer(1, 4 * mm),
             Paragraph(title, st["Heading2"]), t, Spacer(1, 6 * mm)] + [Paragraph(x, st["Normal"]) for x in foot]
    doc.build(story)
    return buf.getvalue()


def _cert_pdf(no, kind, s, v, taxable, rate, amt) -> bytes:
    return _pdf(f"{'Withholding VAT' if kind == 'WHVAT' else 'Withholding income tax'} certificate {no}",
                [["Supplier", f"{s['name']} ({s['code']})"], ["KRA PIN", s["pin"] or "—"], ["Payment voucher", v["voucher_no"]],
                 ["Invoices", ", ".join(f"{it['supplier_ref']} ({it['inv_no']})" for it in v["items"])], ["Taxable amount", f"KES {taxable:,.2f}"],
                 ["Rate", f"{rate:,.2f} %"], ["Tax withheld", f"KES {amt:,.2f}"], ["Date", date.today().strftime("%d %B %Y")]],
                ["The tax is remitted to KRA by the 20th of the following month; the iTax certificate is issued when the return is filed."])


def remittance_pdf(vid: int) -> bytes:
    v = vget(vid)
    rows = [["Paid to", v["supplier_name"]], ["Voucher", v["voucher_no"]], ["Paid on", str((v["paid_at"] or datetime.now()).date())], ["Reference", v["pay_ref"] or ""]]
    rows += [[f"{'Credit note' if it['kind'] == 'CREDIT_NOTE' else 'Invoice'} {it['supplier_ref']}", f"KES {C.d(it['amount']) * it['sign']:,.2f}"] for it in v["items"]]
    rows += [["Gross", f"KES {C.d(v['gross']):,.2f}"], ["Less withholding tax", f"KES {C.d(v['wht']):,.2f}"], ["Less withholding VAT", f"KES {C.d(v['whvat']):,.2f}"],
             ["Paid", f"KES {C.d(v['net']):,.2f}"]]
    return _pdf(f"Remittance advice {v['voucher_no']}", rows, ["Please quote the voucher number in any query."])


@mail.attachments_from
def _attachment(a: dict):
    if a.get("dms_id"):
        f = dms.current_file(int(a["dms_id"]))
        with open(f["file"], "rb") as fh:
            data = fh.read()
        return a.get("name") or f.get("filename") or "document.pdf", f.get("mime") or "application/pdf", data
    if a.get("remittance"):
        return f"remittance-{a['remittance']}.pdf", "application/pdf", remittance_pdf(int(a["voucher_id"]))
    raise ValueError("unknown attachment")


def remittance(vid: int, by: str):
    v = vget(vid)
    s = SUP.get(v["supplier_id"])
    if not s.get("email"):
        return None
    att = [{"remittance": v["voucher_no"], "voucher_id": vid}] + [{"dms_id": c["dms_id"], "name": f"{c['cert_no']}.pdf"} for c in v["certs"] if c.get("dms_id")]
    text = (f"Dear {s['contact'] or s['name']},\n\nWe have paid KES {C.d(v['net']):,.2f} (voucher {v['voucher_no']}, reference {v['pay_ref']}) for:\n"
            + "\n".join(f"  {it['supplier_ref']}: KES {C.d(it['amount']) * it['sign']:,.2f}" for it in v["items"])
            + (f"\n\nWithholding tax KES {C.d(v['wht']):,.2f} and withholding VAT KES {C.d(v['whvat']):,.2f} were deducted; the certificates are attached."
               if C.d(v["wht"]) or C.d(v["whvat"]) else "") + f"\n\nRegards,\n{config.COMPANY.get('name') or ''} Finance")
    return mail.queue(s["email"], f"Remittance advice {v['voucher_no']}", text, att, key=f"remit:{v['voucher_no']}", ref_kind="AP_VOUCHER", ref=v["voucher_no"], by=by)
