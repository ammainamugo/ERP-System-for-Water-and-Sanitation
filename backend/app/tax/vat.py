"""The VAT return, built from the registers.

  sales register      every sale and credit note KRA signed in the month (eTIMS), by tax type: A exempt, B 16 %, C zero-rated,
                      D non-VAT, E 8 %. Sales to customers registered for VAT are listed one by one; the rest are one line a rate
                      (as the VAT3 return asks). A credit note carries its original invoice's KRA number and date.
  purchase register   approved supplier invoices and credit notes dated in the month (payables), by rate; input VAT is claimed
                      only on an invoice KRA signed (eTIMS valid); the rest are listed as not claimable.
  withholding credits VAT withheld from us by customers, certificate by certificate.
  computation         output VAT − input VAT − withholding credits − credit brought forward = payable (or a credit carried on).
  files               the return's sections as CSV files in the column order of iTax's VAT3 workbook, in one zip, with the
                      computation and the registers — what the accountant downloads on the 5th.
  reconciliation      sales against the eTIMS sales schedule from iTax (the eTIMS module), purchases against the purchases one.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..etims import core as E
from ..payables import reports as AP
from . import common as C

RATES = {"B": Decimal(16), "E": Decimal(8), "C": Decimal(0), "A": None, "D": None}


def sales(period: date) -> list[dict]:
    m = C.month1(period)
    return E.sales_register(m, C.month_end(m))


def purchases(period: date) -> list[dict]:
    m = C.month1(period)
    return AP.purchase_register(m, C.month_end(m))


def credits(period: date) -> list[dict]:
    return db.fetch_all("SELECT * FROM tax_whvat_received WHERE period=%s ORDER BY cert_date, cert_no", (C.month1(period),))


def _sum(rows, k) -> Decimal:
    return sum((C.d(r[k]) for r in rows), Decimal(0))


def brought_forward(period: date) -> tuple[Decimal, str | None]:
    """The credit last month's VAT return carried forward (a return is filed every month, nil or not). When last month's return
    was never prepared, nothing is brought forward and the computation says so."""
    prev = C.add_months(C.month1(period), -1)
    r = db.fetch_one("SELECT status, amount FROM tax_returns WHERE obligation='VAT' AND period=%s", (prev,))
    if not r or r["status"] == "OPEN" or r["amount"] is None:
        earlier = db.fetch_one("SELECT 1 FROM tax_returns WHERE obligation='VAT' AND period < %s AND status <> 'OPEN' LIMIT 1", (prev,))
        return Decimal(0), (f"the {C.label(prev)} VAT return is not prepared: any credit it carries is not brought forward yet" if earlier else None)
    return (max(-C.d(r["amount"]), Decimal(0)), None)


def compute(period: date) -> dict:
    """The VAT3 computation from the three registers."""
    m = C.month1(period)
    s, p, w = sales(m), purchases(m), credits(m)
    out = {"period": m}
    out["sales"] = {t: {"taxable": _sum(s, f"taxable_{t}"), "tax": _sum(s, f"tax_{t}")} for t in "ABCDE"}
    out["sales_documents"] = len(s)
    out["sales_credit_notes"] = sum(1 for r in s if r["kind"] == "CREDIT_NOTE")
    claim = [r for r in p if r["claimable"]]
    out["purchases"] = {"16": {"taxable": _sum(claim, "taxable_16"), "vat": _sum(claim, "vat_16")}, "8": {"taxable": _sum(claim, "taxable_8"), "vat": _sum(claim, "vat_8")},
                        "0": {"taxable": _sum(claim, "taxable_0"), "vat": Decimal(0)}}
    out["purchases_not_claimable"] = {"count": len(p) - len(claim), "vat": _sum([r for r in p if not r["claimable"]], "vat")}
    out["output_vat"] = out["sales"]["B"]["tax"] + out["sales"]["E"]["tax"]
    out["input_vat"] = out["purchases"]["16"]["vat"] + out["purchases"]["8"]["vat"]
    out["withholding_credits"] = _sum(w, "amount")
    out["credit_brought_forward"], out["warning"] = brought_forward(m)
    out["net"] = out["output_vat"] - out["input_vat"] - out["withholding_credits"] - out["credit_brought_forward"]
    out["payable"] = max(out["net"], Decimal(0))
    out["carry_forward"] = max(-out["net"], Decimal(0))
    out["exempt_sales"] = out["sales"]["A"]["taxable"]
    out["zero_rated_sales"] = out["sales"]["C"]["taxable"]
    return out


# ------------------------------------------------------------------------------------------------ the files
def _csv(head: list[str], rows: list[list]) -> str:
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\r\n")
    w.writerow(head)
    for r in rows:
        w.writerow(["" if v is None else (f"{v:.2f}" if isinstance(v, Decimal) else v) for v in r])
    return b.getvalue()


def _d8(x: date | None) -> str:
    return x.strftime("%d/%m/%Y") if x else ""


def files(period: date) -> tuple[str, bytes]:
    """The VAT3 sections for iTax as CSV (one per sheet of KRA's workbook) and the registers, zipped."""
    m = C.month1(period)
    c = compute(m)
    s, p, w = sales(m), purchases(m), credits(m)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        # Section B: sales and output tax, general rate (16 %); C: other rate (8 %) — registered customers one by one
        for sec, t in (("B_General_Rate_Sales", "B"), ("C_Other_Rate_Sales", "E")):
            reg = [r for r in s if C.d(r[f"taxable_{t}"]) and r["cust_pin"]]
            unreg = [r for r in s if C.d(r[f"taxable_{t}"]) and not r["cust_pin"]]
            rows = [[r["cust_pin"], r["cust_name"], r["sdc_id"], _d8(r["doc_date"]), r["inv_no"], r["item_names"] or r["source_ref"],
                     C.d(r[f"taxable_{t}"]) - C.d(r[f"tax_{t}"]), C.d(r[f"tax_{t}"]), r["orig_inv_no"] if r["kind"] == "CREDIT_NOTE" else "",
                     _d8(r["orig_date"]) if r["kind"] == "CREDIT_NOTE" else ""] for r in reg]
            if unreg:
                rows.append(["", "Sales to customers not registered for VAT", "", _d8(C.month_end(m)), "", f"{len(unreg)} invoices and notes",
                             _sum(unreg, f"taxable_{t}") - _sum(unreg, f"tax_{t}"), _sum(unreg, f"tax_{t}"), "", ""])
            zf.writestr(f"{sec}.csv", _csv(["PIN of Purchaser", "Name of Purchaser", "ETR / CU Serial Number", "Invoice Date", "Invoice Number",
                                            "Description of Goods / Services", "Taxable Value (Ksh)", "Amount of VAT (Ksh)", "Relevant Invoice Number",
                                            "Relevant Invoice Date"], rows))
        zf.writestr("D_Zero_Rated_Sales.csv", _csv(["PIN of Purchaser", "Name of Purchaser", "ETR / CU Serial Number", "Invoice Date", "Invoice Number",
                                                    "Description", "Sales Value (Ksh)"],
                                                   [[r["cust_pin"], r["cust_name"], r["sdc_id"], _d8(r["doc_date"]), r["inv_no"], r["item_names"], C.d(r["taxable_C"])]
                                                    for r in s if C.d(r["taxable_C"])]))
        zf.writestr("E_Exempt_Sales.csv", _csv(["Description", "Documents", "Sales Value (Ksh)"],
                                               [["Exempt supplies (water and sewerage services and other exempt items)", sum(1 for r in s if C.d(r["taxable_A"])), c["sales"]["A"]["taxable"]]]))
        # Section F: purchases and input tax (local, general rate); G: other rate
        for sec, k in (("F_General_Rate_Purchases", "16"), ("G_Other_Rate_Purchases", "8")):
            rows = [["Local", r["pin"], r["name"], r["etims_no"], _d8(r["inv_date"]), r["supplier_ref"], r["inv_no"], C.d(r[f"taxable_{k}"]), C.d(r[f"vat_{k}"]),
                     r["orig_etims"] if r["kind"] == "CREDIT_NOTE" else "", _d8(r["orig_date"]) if r["kind"] == "CREDIT_NOTE" else ""]
                    for r in p if r["claimable"] and C.d(r[f"taxable_{k}"])]
            zf.writestr(f"{sec}.csv", _csv(["Type of Purchase", "PIN of Supplier", "Name of Supplier", "ETR / CU Invoice Number", "Invoice Date",
                                            "Supplier Invoice Number", "Description", "Taxable Value (Ksh)", "Amount of VAT (Ksh)", "Relevant Invoice Number",
                                            "Relevant Invoice Date"], rows))
        zf.writestr("K_VAT_Withholding_Credits.csv", _csv(["PIN of Withholder", "Name of Withholder", "Withholding Certificate Number", "Certificate Date",
                                                           "Invoice Number", "VAT Withheld (Ksh)"],
                                                          [[r["customer_pin"], r["customer_name"], r["cert_no"], _d8(r["cert_date"]), r["invoice_ref"], C.d(r["amount"])] for r in w]))
        comp = [["Output VAT, standard rate (16 %)", c["sales"]["B"]["tax"]], ["Output VAT, reduced rate (8 %)", c["sales"]["E"]["tax"]],
                ["Total output VAT", c["output_vat"]], ["Input VAT, standard rate", c["purchases"]["16"]["vat"]], ["Input VAT, reduced rate", c["purchases"]["8"]["vat"]],
                ["Total input VAT", c["input_vat"]], ["VAT withholding credits", c["withholding_credits"]], ["Credit brought forward", c["credit_brought_forward"]],
                ["VAT payable", c["payable"]], ["Credit carried forward", c["carry_forward"]], ["Exempt sales", c["exempt_sales"]], ["Zero-rated sales", c["zero_rated_sales"]]]
        zf.writestr("M_Computation.csv", _csv(["Item", "Amount (Ksh)"], comp))
        zf.writestr("Register_Sales.csv", _csv(["Date", "KRA invoice", "Receipt", "Kind", "Our document", "Customer PIN", "Customer", "Exempt", "16% incl. VAT",
                                                "VAT 16%", "Zero rated", "8% incl. VAT", "VAT 8%", "Original KRA invoice"],
                                               [[r["doc_date"], r["inv_no"], r["rcpt_no"], r["kind"], f"{r['source']} {r['source_ref']}", r["cust_pin"], r["cust_name"],
                                                 r["taxable_A"], r["taxable_B"], r["tax_B"], r["taxable_C"], r["taxable_E"], r["tax_E"], r["orig_inv_no"]] for r in s]))
        zf.writestr("Register_Purchases.csv", _csv(["Date", "Our invoice", "Kind", "Supplier PIN", "Supplier", "Supplier invoice", "eTIMS number", "eTIMS",
                                                    "Taxable 16%", "VAT 16%", "Taxable 8%", "VAT 8%", "Zero / exempt", "Claimed"],
                                                   [[r["inv_date"], r["inv_no"], r["kind"], r["pin"], r["name"], r["supplier_ref"], r["etims_no"], r["etims_status"],
                                                     r["taxable_16"], r["vat_16"], r["taxable_8"], r["vat_8"], r["taxable_0"], "yes" if r["claimable"] else "no"] for r in p]))
        zf.writestr("README.txt", (f"VAT return for {C.label(m)} — PIN {C.setting('pin') or '(set the PIN)'}\r\n\r\n"
                                   "Open KRA's VAT3 return workbook (iTax: Returns > File Return > VAT) and paste each CSV into the sheet with the same letter, "
                                   "from its first data row, then validate and upload the generated zip on iTax.\r\n"
                                   "Section B / C: sales to customers registered for VAT one by one, the rest as one line per rate.\r\n"
                                   "Section F / G: input VAT only on supplier invoices KRA signed (eTIMS).\r\n"
                                   "M_Computation.csv is the return's summary; the Register files are the working papers.\r\n"))
    return f"VAT3_{m:%Y-%m}.zip", z.getvalue()


# ------------------------------------------------------------------------------------------------ purchases reconciliation
def reconcile_purchases(raw: bytes, filename: str, period, by: str) -> dict:
    """Our claimed purchases against the eTIMS purchases schedule from iTax: matched on supplier PIN and eTIMS invoice number,
    VAT to the shilling."""
    m = C.month1(period)
    rows = []
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        ws = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0]
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip().lower() for h in next(it)]
        rows = [dict(zip(head, r)) for r in it]
    else:
        rows = [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace")))]

    def pick(r, *names):
        for n in names:
            for k, v in r.items():
                if n in k and v not in (None, ""):
                    return v
        return None
    theirs = {}
    for r in rows:
        pin, no, vat = pick(r, "pin"), pick(r, "invoice no", "invoice number", "cu invoice", "invcno"), pick(r, "vat", "tax amount", "taxamt")
        if not pin or not no or vat is None:
            continue
        try:
            theirs[(str(pin).strip().upper(), str(no).strip().upper())] = C.d(str(vat).replace(",", ""))
        except Exception:  # noqa: BLE001 - a line that is not a figure
            continue
    ours = {((r["pin"] or "").upper(), (r["etims_no"] or "").upper()): r for r in purchases(m) if r["claimable"] and r["etims_no"]}
    only_ours = [{"pin": k[0], "inv_no": k[1], "vat": C.d(v["vat"]), "ours": v["inv_no"], "supplier": v["name"]} for k, v in ours.items() if k not in theirs]
    only_theirs = [{"pin": k[0], "inv_no": k[1], "vat": v} for k, v in theirs.items() if k not in ours]
    differ = [{"pin": k[0], "inv_no": k[1], "ours": C.d(ours[k]["vat"]), "itax": v, "supplier": ours[k]["name"]} for k, v in theirs.items()
              if k in ours and abs(abs(C.d(ours[k]["vat"])) - abs(v)) >= 1]
    res = {"period": m, "ours": len(ours), "itax": len(theirs), "matched": len(ours) - len(only_ours) - len(differ), "only_ours": only_ours,
           "only_itax": only_theirs, "differ": differ, "ours_vat": sum((C.d(v["vat"]) for v in ours.values()), Decimal(0)),
           "itax_vat": sum(theirs.values(), Decimal(0))}
    r = db.fetch_one("INSERT INTO tax_recons (period, kind, filename, result, uploaded_by) VALUES (%s,'PURCHASES',%s,%s,%s) RETURNING id",
                     (m, filename, json.dumps(res, default=str), by))
    return {"id": r["id"], **res}


def reconciliations(period: date | None = None) -> list[dict]:
    out = [{"kind": "PURCHASES", **r} for r in db.fetch_all("""SELECT id, period, filename, uploaded_by, uploaded_at, result FROM tax_recons
                                                              WHERE (%s::date IS NULL OR period=%s) ORDER BY id DESC LIMIT 24""", (period, period))]
    out += [{"kind": "SALES", **r} for r in E.reconciliations(period)]
    return sorted(out, key=lambda r: r["uploaded_at"], reverse=True)


def add_credit(body: dict, by) -> dict:
    """A withholding VAT certificate from a customer. Against one of our receivables invoices it also settles that much of the
    invoice; otherwise it is recorded for the return only (the receipt side booked where the money was)."""
    by = C.user(by)
    no = str(body.get("cert_no") or "").strip().upper()
    pin = str(body.get("customer_pin") or "").strip().upper()
    amt = C.d(body.get("amount"))
    if not no or not pin or amt <= 0:
        raise HTTPException(400, "The certificate number, the customer's PIN and the VAT withheld")
    on = date.fromisoformat(str(body.get("cert_date") or date.today())[:10])
    period = C.month1(body.get("period") or on)
    receipt = None
    name = body.get("customer_name")
    if body.get("invoice_ref") and str(body["invoice_ref"]).upper().startswith("SI-"):
        from ..receivables import receipts as AR
        rc = AR.withholding_credit(body["invoice_ref"], amt, no, on, C.setting("whvat_received_account"), by)
        receipt, name = rc["receipt_no"], name or rc["debtor_name"]
    try:
        r = db.fetch_one("""INSERT INTO tax_whvat_received (cert_no, customer_pin, customer_name, invoice_ref, cert_date, taxable, amount, period, receipt_no, created_by)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                         (no, pin, name, body.get("invoice_ref"), on, C.d(body["taxable"]) if body.get("taxable") else None, amt, period, receipt, by))
    except Exception as e:  # noqa: BLE001
        if "unique" in str(e).lower():
            raise HTTPException(409, f"Certificate {no} is already recorded") from None
        raise
    if db.fetch_one("SELECT 1 FROM tax_returns WHERE obligation='VAT' AND period=%s AND status IN ('APPROVED','FILED','PAID')", (period,)):
        r["warning"] = f"The {C.label(period)} VAT return is already approved: claim it in an open month or prepare that return again"
    return r
