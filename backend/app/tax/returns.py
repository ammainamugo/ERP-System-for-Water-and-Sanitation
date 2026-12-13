"""Tax returns, month by month, from the calendar to the bank.

  calendar    every obligation (VAT, withholding income tax, withholding VAT by the 20th; PAYE, SHIF, housing levy, NSSF and NITA by
              the 9th) has a return for every month; the due date moves to the working day before when it falls on a weekend
              or a public holiday. Reminders go out the set number of days before (5 and 1 by default), and an overdue return
              raises an alert until it is filed.
  prepare     VAT from the registers (vat.compute), withholding from payables' certificates; payroll's obligations take the
              amount payroll gives (typed until the payroll module comes); a month with nothing is a nil return.
  approve     by another person (approval tax_return): the return as approved, with its files, is kept in the document library.
  file        the iTax acknowledgement number. VAT is settled in the ledger at filing: Dr output VAT, Cr input VAT, Cr VAT
              withheld by customers, the difference to VAT payable to KRA (a debit when a credit is carried forward).
  slip        a payment registration number through GavaConnect where KRA offers it (or typed from iTax), with the slip as a PDF.
  pay         the payment from a bank account: Dr the obligation's liability, Cr the bank, and the cash book line the statement matches.
"""
from __future__ import annotations

import csv
import io
import zipfile
from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..approvals import service as S
from ..cash import accounts as CA
from ..cash import book as CB
from ..dms import core as dms
from ..etims import gava
from ..gl import posting as P
from ..hub import core as hub
from ..hub import email as EM
from ..payables import reports as AP
from . import common as C
from . import vat as V

dms.record("TAX_RETURN", "Tax return", ("tax", "view"), path=lambda r: f"/finance/tax?tab=returns&r={r}")
DONE = ("FILED", "PAID", "NIL")


def obligations(active_only: bool = False) -> list[dict]:
    return db.fetch_all("SELECT * FROM tax_obligations" + (" WHERE active" if active_only else "") + " ORDER BY due_day, code")


def save_obligation(code: str, body: dict, by) -> dict:
    by = C.user(by)
    o = db.fetch_one("SELECT * FROM tax_obligations WHERE code=%s", (code,))
    if not o:
        raise HTTPException(404, f"No obligation {code}")
    sets = {}
    if "due_day" in body:
        dd = int(body["due_day"])
        if not 1 <= dd <= 28:
            raise HTTPException(400, "Due day 1–28")
        sets["due_day"] = dd
    if "reminder_days" in body:
        sets["reminder_days"] = sorted({int(x) for x in body["reminder_days"] if 0 <= int(x) <= 30}, reverse=True)
    for k in ("notify", "active", "note"):
        if k in body:
            sets[k] = body[k]
    if sets:
        db.execute("UPDATE tax_obligations SET " + ", ".join(f"{k}=%s" for k in sets) + ", updated_by=%s, updated_at=now() WHERE code=%s",
                   list(sets.values()) + [by, code])
    return db.fetch_one("SELECT * FROM tax_obligations WHERE code=%s", (code,))


def ensure(through: date | None = None, months_back: int = 12) -> int:
    """A return row for each active obligation and month, from a year back to the month now running."""
    end = C.month1(through or date.today())
    first = C.setting("first_period")
    if not first:                                    # the first time: last month's returns are the first the system keeps
        first = C.add_months(C.month1(date.today()), -1).isoformat()
        C.save_settings({"first_period": first}, "system")
    start = max(C.add_months(end, -months_back), C.month1(first))
    n = 0
    for o in obligations(True):
        m = start
        while m <= end:
            if not o["months"] or C.add_months(m, 1).month in o["months"]:
                n += db.execute("""INSERT INTO tax_returns (obligation, period, due_date) VALUES (%s,%s,%s) ON CONFLICT (obligation, period) DO NOTHING""",
                                (o["code"], m, C.due_date(m, o["due_day"])))
            m = C.add_months(m, 1)
    return n


def get(rid) -> dict:
    r = db.fetch_one("""SELECT r.*, o.name, o.tax_head, o.return_kind, o.liability_account, o.due_day FROM tax_returns r JOIN tax_obligations o ON o.code=r.obligation
                        WHERE r.id=%s""", (int(rid),))
    if not r:
        raise HTTPException(404, "No such return")
    r["days_left"] = (r["due_date"] - date.today()).days
    r["overdue"] = r["status"] not in DONE and r["days_left"] < 0
    r["ref"] = f"{r['obligation']}-{r['period']:%Y-%m}"
    return r


def find(obligation: str, period) -> dict:
    ensure(C.month1(period))
    r = db.fetch_one("SELECT id FROM tax_returns WHERE obligation=%s AND period=%s", (obligation.upper(), C.month1(period)))
    if not r:
        raise HTTPException(404, f"No {obligation} return for {period}")
    return get(r["id"])


def calendar(d0: date | None = None, d1: date | None = None) -> list[dict]:
    ensure()
    d0 = d0 or C.add_months(C.month1(date.today()), -2)
    d1 = d1 or C.add_months(C.month1(date.today()), 2)
    rows = db.fetch_all("""SELECT r.id FROM tax_returns r JOIN tax_obligations o ON o.code=r.obligation
                           WHERE r.due_date BETWEEN %s AND %s OR (r.status NOT IN ('FILED','PAID','NIL') AND r.due_date < current_date)
                           ORDER BY r.due_date, o.due_day, r.obligation""", (d0, d1))
    return [get(r["id"]) for r in rows]


# ------------------------------------------------------------------------------------------------ prepare
def prepare(rid, body: dict, by) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] in ("APPROVED",) + DONE:
        raise HTTPException(409, f"The return is {r['status'].lower()}")
    kind = r["return_kind"]
    if kind == "VAT3":
        c = V.compute(r["period"])
        figures, amount = c, c["net"]
    elif kind in ("WHT", "WHVAT"):
        w = AP.wht_return(r["period"], kind)
        figures = {"certificates": len(w["rows"]), "total": w["total"], "by_supplier": [{"pin": x["pin"], "name": x["name"], "cert_no": x["cert_no"],
                                                                                          "taxable": x["taxable"], "amount": x["amount"]} for x in w["rows"]]}
        amount = w["total"]
    else:
        from ..people import payroll as PAY                                 # v4.31: the approved payroll gives the figure
        pt = PAY.statutory_totals(r["period"]) if body.get("amount") in (None, "") else None
        if pt and r["obligation"] in pt:
            amount = C.d(pt[r["obligation"]])
            figures = {"payroll": pt["run_no"], "amount": amount, "source": "payroll"}
        elif body.get("amount") in (None, ""):
            raise HTTPException(400, f"Enter the {r['name']} for {C.label(r['period'])}, or approve the payroll for the month first")
        else:
            amount = C.d(body["amount"])
            figures = {"entered": amount, "source": body.get("source") or "entered"}
    db.execute("""UPDATE tax_returns SET status='PREPARED', amount=%s, figures=%s, prepared_by=%s, prepared_at=now(), approved_by=NULL, approved_at=NULL
                  WHERE id=%s""", (C.d(amount), _json(figures), by, r["id"]))
    S.reset("tax_return", r["ref"], by, "prepared again")
    return get(r["id"])


def _json(x) -> str:
    import json
    return json.dumps(x, default=lambda v: v.isoformat() if isinstance(v, (date, datetime)) else str(v))


def approve(rid, by, note: str | None = None) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "PREPARED":
        raise HTTPException(409, "Prepare the return first" if r["status"] == "OPEN" else f"The return is {r['status'].lower()}")

    def do():
        name, raw = return_files(r)
        if name.endswith(".zip"):                        # the library keeps documents, not archives: one workbook, a sheet per file
            name, raw = name[:-4] + ".xlsx", _workbook(raw)
        doc = dms.add(raw, name, "TAX_RETURN", by, title=f"{r['name']} {C.label(r['period'])} (as approved)", links=[("TAX_RETURN", r["ref"])],
                      doc_date=C.month_end(r["period"]))
        db.execute("UPDATE tax_returns SET status='APPROVED', approved_by=%s, approved_at=now() WHERE id=%s", (by, r["id"]))
        return {**get(r["id"]), "document": doc["doc_no"]}
    return S.gated("tax_return", r["ref"], by, do, note, maker=r["prepared_by"], what="prepared the return", amount=abs(C.d(r["amount"])))


def _workbook(zipped: bytes) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    with zipfile.ZipFile(io.BytesIO(zipped)) as z:
        for n in z.namelist():
            ws = wb.create_sheet(n.rsplit(".", 1)[0][:31])
            text = z.read(n).decode("utf-8-sig")
            rows = list(csv.reader(io.StringIO(text))) if n.endswith(".csv") else [[ln] for ln in text.splitlines()]
            for row in rows:
                ws.append(row)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def return_files(r: dict) -> tuple[str, bytes]:
    if r["return_kind"] == "VAT3":
        return V.files(r["period"])
    if r["return_kind"] in ("WHT", "WHVAT"):
        return withholding_files(r["period"])
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\r\n")
    w.writerow(["Obligation", "Period", "Amount (Ksh)", "Prepared by"])
    w.writerow([r["name"], C.label(r["period"]), f"{C.d(r['amount']):.2f}", r["prepared_by"]])
    return f"{r['obligation']}_{r['period']:%Y-%m}.csv", b.getvalue().encode()


def withholding_files(period: date) -> tuple[str, bytes]:
    """The month's withholding income tax and withholding VAT returns (iTax CSV) and the list of certificates, zipped."""
    m = C.month1(period)
    z = io.BytesIO()
    certs = AP.wht_certificates(m, C.month_end(m))
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for kind in ("WHT", "WHVAT"):
            w = AP.wht_return(m, kind)
            zf.writestr(f"{'Withholding_Income_Tax' if kind == 'WHT' else 'Withholding_VAT'}_{m:%Y-%m}.csv", w["csv"])
        b = io.StringIO()
        cw = csv.writer(b, lineterminator="\r\n")
        cw.writerow(["Kind", "Certificate", "Issued", "Supplier PIN", "Supplier", "Voucher", "Taxable", "Rate %", "Withheld", "iTax reference"])
        for c in certs:
            cw.writerow([c["kind"], c["cert_no"], c["issued_on"], c["pin"], c["name"], c["voucher_no"], f"{C.d(c['taxable']):.2f}", f"{C.d(c['rate']):.2f}",
                         f"{C.d(c['amount']):.2f}", c["filed_ref"] or ""])
        zf.writestr(f"Certificates_{m:%Y-%m}.csv", b.getvalue())
        zf.writestr("README.txt", (f"Withholding returns for {C.label(m)}.\r\n"
                                   "Load each return CSV into iTax (Returns > Withholding Tax / Withholding VAT > upload), pay with the slip, "
                                   "then record the iTax certificate numbers here so suppliers' certificates show them.\r\n"))
    return f"Withholding_{m:%Y-%m}.zip", z.getvalue()


# ------------------------------------------------------------------------------------------------ file, slip, pay
def file(rid, body: dict, by) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "APPROVED":
        raise HTTPException(409, "Only an approved return is filed" if r["status"] in ("OPEN", "PREPARED") else f"The return is {r['status'].lower()}")
    ack = str(body.get("ack") or "").strip()
    if not ack:
        raise HTTPException(400, "The iTax acknowledgement number")
    posting = None
    if r["return_kind"] == "VAT3":
        f = r["figures"]
        out, inp, wh = C.d(f["output_vat"]), C.d(f["input_vat"]), C.d(f["withholding_credits"])
        net = out - inp - wh                                     # before the credit brought forward, which already sits in VAT payable
        lines = []
        if out:
            lines.append({"account_no": C.setting("output_vat_account"), "debit": out, "credit": 0, "memo": f"VAT {r['period']:%Y-%m} output"})
        if inp:
            lines.append({"account_no": C.setting("input_vat_account"), "debit": 0, "credit": inp, "memo": f"VAT {r['period']:%Y-%m} input"})
        if wh:
            lines.append({"account_no": C.setting("whvat_received_account"), "debit": 0, "credit": wh, "memo": f"VAT {r['period']:%Y-%m} withholding credits"})
        if net:
            lines.append({"account_no": C.setting("vat_payable_account"), "debit": max(-net, Decimal(0)), "credit": max(net, Decimal(0)),
                          "memo": f"VAT {r['period']:%Y-%m} {'payable' if net > 0 else 'credit'}"})
        if lines:
            posting = P.post_event(C.SOURCE, r["ref"], 1, "TAX_VAT_SETTLE", C.month_end(r["period"]), lines, by,
                                   description=f"VAT return {C.label(r['period'])} (iTax {ack})", posting_date=C.month_end(r["period"]))["id"]
    if r["return_kind"] in ("WHT", "WHVAT"):
        for c in (r["figures"] or {}).get("by_supplier") or []:
            AP.record_filed(c["cert_no"], ack)
    nil = C.d(r["amount"]) <= 0
    db.execute("UPDATE tax_returns SET status=%s, filed_ref=%s, filed_by=%s, filed_at=now(), settle_posting_id=%s WHERE id=%s",
               ("NIL" if nil else "FILED", ack, by, posting, r["id"]))
    hub.resolve_alert(f"TAX_OVERDUE_{r['obligation']}", None, by)
    return get(r["id"])


def slip(rid, body: dict, by) -> dict:
    """The payment registration number: from GavaConnect, or typed from the slip generated on iTax."""
    by = C.user(by)
    r = get(rid)
    if r["status"] not in ("APPROVED", "FILED"):
        raise HTTPException(409, "A payment slip is for an approved or filed return with something to pay")
    amt = C.d(r["amount"])
    if amt <= 0:
        raise HTTPException(409, "Nothing to pay on this return")
    if body.get("prn"):
        no, expiry = str(body["prn"]).strip(), None
    else:
        pin = C.setting("pin")
        if not pin:
            raise HTTPException(400, "Set our KRA PIN (Tax → Settings) first")
        res = gava.prn(pin, r["tax_head"], f"{r['period']:%m/%Y}", amt, by)
        no, expiry = res["prn"], res.get("expiry")
    pdf = _slip_pdf(r, no, amt, expiry)
    doc = dms.add(pdf, f"PRN-{no}.pdf", "TAX_SLIP", by, title=f"Payment slip {no}: {r['name']} {C.label(r['period'])}", links=[("TAX_RETURN", r["ref"])])
    db.execute("UPDATE tax_returns SET prn=%s, prn_amount=%s, prn_at=now(), prn_doc_id=%s WHERE id=%s", (no, amt, doc["id"], r["id"]))
    return get(r["id"])


def _slip_pdf(r: dict, prn: str, amt: Decimal, expiry) -> bytes:
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from ..config import COMPANY
    b = io.BytesIO()
    pdf = canvas.Canvas(b, pagesize=A5)
    W, H = A5
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(15 * mm, H - 20 * mm, "KRA payment slip")
    pdf.setFont("Helvetica", 9)
    pdf.drawString(15 * mm, H - 27 * mm, COMPANY["name"])
    rows = [("Payment registration number", prn), ("KRA PIN", C.setting("pin")), ("Tax", r["tax_head"]), ("Period", C.label(r["period"])),
            ("Amount (Ksh)", f"{amt:,.2f}"), ("Due", f"{r['due_date']:%d %B %Y}"), ("Slip valid until", str(expiry or "see iTax")),
            ("iTax return", r["filed_ref"] or "(to be filed)")]
    y = H - 42 * mm
    for k, v in rows:
        pdf.setFont("Helvetica", 9)
        pdf.drawString(15 * mm, y, k)
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(70 * mm, y, str(v))
        y -= 7 * mm
    w = QrCodeWidget(f"PRN:{prn};AMT:{amt};PIN:{C.setting('pin')}")
    bb = w.getBounds()
    s = 32 * mm
    dr = Drawing(s, s, transform=[s / (bb[2] - bb[0]), 0, 0, s / (bb[3] - bb[1]), 0, 0])
    dr.add(w)
    renderPDF.draw(dr, pdf, W - 47 * mm, H - 60 * mm)
    pdf.setFont("Helvetica", 8)
    pdf.drawString(15 * mm, 20 * mm, "Pay at any KRA agent bank, by RTGS, or M-Pesa paybill 572572 with the PRN as the account number.")
    pdf.save()
    return b.getvalue()


def pay(rid, body: dict, by) -> dict:
    by = C.user(by)
    r = get(rid)
    if r["status"] != "FILED":
        raise HTTPException(409, "File the return first" if r["status"] in ("OPEN", "PREPARED", "APPROVED") else f"The return is {r['status'].lower()}")
    if not r["prn"]:
        raise HTTPException(409, "Generate the payment slip first: the bank needs its PRN")
    acc = CA.get(int(body.get("cash_account") or 0))
    on = date.fromisoformat(str(body.get("paid_on") or date.today())[:10])
    amt = C.d(r["amount"])
    ref = str(body.get("ref") or r["prn"]).strip()
    p = P.post_event(C.SOURCE, f"{r['ref']}/PAY", 1, "TAX_PAYMENT", on, [
        {"account_no": r["liability_account"], "debit": amt, "credit": 0, "memo": f"{r['name']} {r['period']:%Y-%m} PRN {r['prn']}"},
        {"account_no": acc["gl_account_no"], "debit": 0, "credit": amt, "memo": f"KRA {r['obligation']} {r['period']:%Y-%m}"}], by,
        description=f"{r['name']} {C.label(r['period'])} paid to KRA (PRN {r['prn']})", posting_date=on)
    CB.insert(acc["id"], on, -amt, "PAYMENT", "TAX", r["ref"], by, ref=ref[:60], description=f"KRA {r['obligation']} {r['period']:%Y-%m} PRN {r['prn']}",
              counterparty="Kenya Revenue Authority", gl_account_no=r["liability_account"], posting_id=p["id"])
    db.execute("UPDATE tax_returns SET status='PAID', paid_on=%s, paid_ref=%s, paid_account=%s, paid_by=%s, pay_posting_id=%s WHERE id=%s",
               (on, ref, acc["id"], by, p["id"], r["id"]))
    return get(r["id"])


# ------------------------------------------------------------------------------------------------ reminders
def _recipients(o: dict) -> list[str]:
    raw = ",".join(x for x in (o.get("notify") or "", C.setting("notify") or "") if x)
    return sorted({x.strip() for x in raw.split(",") if "@" in x})


@hub.job("tax_reminders", 3600, "Tax: reminders before the 9th and the 20th, alerts when a return is overdue")
def reminders(today: date | None = None) -> dict:
    today = today or date.today()
    ensure(today)
    sent, overdue = 0, 0
    for r in db.fetch_all("""SELECT r.id, r.obligation, r.period, r.due_date, r.status, o.name, o.reminder_days, o.notify FROM tax_returns r
                             JOIN tax_obligations o ON o.code=r.obligation WHERE o.active AND r.status NOT IN ('FILED','PAID','NIL')
                             AND r.due_date >= %s - 60 ORDER BY r.due_date""", (today,)):
        left = (r["due_date"] - today).days
        if left < 0:
            overdue += 1
            hub.raise_alert(f"TAX_OVERDUE_{r['obligation']}", None, "CRITICAL",
                            f"{r['name']} for {C.label(r['period'])} was due on {r['due_date']:%d %B} and is not filed")
            continue
        due_now = [x for x in (r["reminder_days"] or []) if left <= x]
        if not due_now:
            continue
        days = min(due_now)                              # the nearest reminder; the earlier ones are then counted as given
        if db.fetch_one("SELECT 1 FROM tax_reminders WHERE return_id=%s AND days_before=%s", (r["id"], days)):
            continue
        to = _recipients(r)
        text = (f"{r['name']} for {C.label(r['period'])} is due on {r['due_date']:%A %d %B %Y} ({left} day{'s' if left != 1 else ''}). "
                f"Status: {r['status'].lower()}. Tax → Returns.")
        for t in to:
            EM.queue(t, f"Due in {left} day(s): {r['name']} {C.label(r['period'])}", text, key=f"taxrem:{r['id']}:{days}:{t}", ref_kind="TAX_RETURN",
                     ref=f"{r['obligation']}-{r['period']:%Y-%m}")
        for x in due_now:
            db.execute("INSERT INTO tax_reminders (return_id, days_before, sent_to) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (r["id"], x, ", ".join(to) or None))
        sent += 1
    return {"reminders": sent, "overdue": overdue}
