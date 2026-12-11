"""Customer documents as PDF: water bill, customer ledger, account statement.

Content follows the billing system's CUSTOMER_WATER_BILL, CUSTOMER_LEDGER and
ACCOUNT_STATEMENT printouts, laid out as formal documents (letterhead, boxed panels,
numbered pages, full dates, no clipped values). Figures come from the database:

  bill       one month's listing row (readings, charges, opening / closing balance),
             receipts and adjustments in that month, the month's invoice number
  ledger     one row per month: status, reading, balance b/f, consumption, total billed,
             meter rent, receipts, adjustments, balance c/f
  statement  every invoice (debit), receipt (credit) and adjustment in date order with a
             running balance that starts from the first month's opening balance
"""
import calendar
import re
import io
from datetime import date, datetime
from xml.sax.saxutils import escape as xml_escape
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
                                Table, TableStyle)
from reportlab.platypus.flowables import HRFlowable

from . import db, refdata
from .config import COMPANY

LOGO = Path(__file__).with_name("assets") / "logo.png"

# palette: one navy brand colour, one accent, neutral greys
NAVY = colors.HexColor("#17375E")
BLUE = colors.HexColor("#1E73BE")
TINT = colors.HexColor("#EEF3F9")
RULE = colors.HexColor("#C5D3E2")
MUTED = colors.HexColor("#5B6B7B")
INK = colors.HexColor("#1F2933")
ZEBRA = colors.HexColor("#F6F8FB")
LINE = RULE
GREY = MUTED

FONT, BOLD = "Helvetica", "Helvetica-Bold"


def _ps(name, size=8.5, font=FONT, color=INK, align=None, leading=None, **kw):
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading or size * 1.25, textColor=color,
                          alignment=align if align is not None else 0, **kw)


S = {
    "n": _ps("n"),
    "s": _ps("s", 7.5),
    "xs": _ps("xs", 6.8, color=MUTED),
    "b": _ps("b", font=BOLD),
    "r": _ps("r", align=TA_RIGHT),
    "c": _ps("c", align=TA_CENTER),
    "lbl": _ps("lbl", 6.8, color=MUTED),
    "val": _ps("val", 8.5),
    "valb": _ps("valb", 8.5, font=BOLD),
    "co": _ps("co", 10.5, font=BOLD, color=NAVY, leading=14),
    "addr": _ps("addr", 7.3, color=MUTED, leading=9.2),
    "doc": _ps("doc", 15, font=BOLD, color=NAVY, align=TA_RIGHT, leading=18),
    "sec": _ps("sec", 7.5, font=BOLD, color=NAVY, leading=9.5),
    "big": _ps("big", 17, font=BOLD, color=colors.white, align=TA_RIGHT, leading=21),
    "bigl": _ps("bigl", 7.5, color=colors.HexColor("#DCE7F3"), align=TA_RIGHT),
    "note": _ps("note", 7.3, color=MUTED, leading=9.5),
    "title": _ps("t", 13, font=BOLD, color=NAVY, align=TA_CENTER),
}


class NotFound(Exception):
    pass


# ------------------------------------------------------------------ helpers

def money(v, blank="0.00"):
    if v is None:
        return blank
    return f"{float(v):,.2f}"


def plain(v):
    """Readings and volumes: thousands separators, two decimals."""
    return "0.00" if v is None else f"{float(v):,.2f}"


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


_DATE_FORMATS = ("%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%b %d, %Y", "%d/%m/%Y")


def parse_date(v):
    """Reading dates arrive as text in several layouts (1-Apr-26, 2020-12-03 00:00:00, Jan 14, 2026)."""
    if not v:
        return None
    if isinstance(v, (date, datetime)):
        return v if isinstance(v, date) and not isinstance(v, datetime) else v.date()
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(str(v).strip(), f).date()
        except ValueError:
            pass
    return None


def fdate(d) -> str:
    """Unambiguous date: 22 Oct 2026."""
    if not d:
        return ""
    p = parse_date(d)
    return p.strftime("%d %b %Y") if p else str(d)


def _esc(s) -> str:
    return xml_escape(str(s or ""))


def _fit(table: Table, data, col_widths, font=FONT, size=8.5, pad=6, min_size=5.5, bold_rows=()):
    """Shrink the font of any plain-text cell that would not fit its column, so values
    are never clipped (long names, eight-digit balances, long meter numbers)."""
    cmds = []
    for r, row in enumerate(data):
        f = BOLD if r in bold_rows else font
        for c, v in enumerate(row):
            if not isinstance(v, str) or not v:
                continue
            avail = col_widths[c] - pad
            s = size
            while s > min_size and stringWidth(v, f, s) > avail:
                s -= 0.25
            if s < size:
                cmds.append(("FONTSIZE", (c, r), (c, r), s))
    if cmds:
        table.setStyle(TableStyle(cmds))
    return table


class _Canvas(canvas.Canvas):
    """Footer on every page with 'Page x of y'."""

    def __init__(self, *a, footer="", **kw):
        super().__init__(*a, **kw)
        self._pages = []
        self._footer = footer

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        n = len(self._pages)
        for st in self._pages:
            self.__dict__.update(st)
            self._draw_footer(n)
            super().showPage()
        super().save()

    def _draw_footer(self, n):
        w, _ = self._pagesize
        self.saveState()
        self.setStrokeColor(RULE)
        self.setLineWidth(0.6)
        self.line(12 * mm, 10 * mm, w - 12 * mm, 10 * mm)
        self.setFont(FONT, 6.8)
        self.setFillColor(MUTED)
        self.drawString(12 * mm, 6.5 * mm, self._footer)
        self.drawRightString(w - 12 * mm, 6.5 * mm, f"Page {self._pageNumber} of {n}")
        self.restoreState()


def _footer_text():
    c = COMPANY
    return (f'{c["name"].rstrip(".")}  ·  M-Pesa Paybill {c["paybill"]}  ·  {c["email"]}  ·  '
            f'Printed {date.today():%d %b %Y}')


def _build(doc, story):
    doc.build(story, canvasmaker=lambda *a, **kw: _Canvas(*a, footer=_footer_text(), **kw))


def _header(width, title, meta):
    """Logo and company block on the left; document title and key facts on the right."""
    c = COMPANY
    logo = Image(str(LOGO), width=19 * mm, height=19 * mm) if LOGO.exists() else ""
    company = [Paragraph(_esc(c["short"]), S["co"]),
               Paragraph(f'{_esc(c["po_box"])}, {_esc(c["town"].replace(",", ", "))}<br/>'
                         f'Tel {_esc(c["phone_2"])}  ·  Mobile {_esc(c["phone"])}<br/>'
                         f'{_esc(c["email"])}  ·  {_esc(c["website"].replace("https://", "").rstrip("/"))}',
                         S["addr"])]
    right_w = 72 * mm
    m = Table([[Paragraph(k, _ps("mk", 7.3, color=MUTED, align=TA_RIGHT)),
                Paragraph(f"<b>{_esc(v)}</b>", _ps("mv", 8, align=TA_RIGHT))] for k, v in meta],
              colWidths=[28 * mm, right_w - 28 * mm])
    m.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, -1), 0.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.6),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("LEFTPADDING", (0, 0), (-1, -1), 2)]))
    right = [Paragraph(_esc(title), S["doc"]), Spacer(1, 1.5 * mm), m]
    t = Table([[logo, company, right]], colWidths=[22 * mm, width - 22 * mm - right_w, right_w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("LINEBELOW", (0, 0), (-1, 0), 1.4, NAVY), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _panel(title, pairs, width, label_w=None):
    """A boxed panel: a tinted heading, then label / value rows (values wrap, never clip)."""
    label_w = label_w or min(30 * mm, width * 0.42)
    rows = [[Paragraph(_esc(title).upper(), S["sec"]), ""]]
    for k, v in pairs:
        rows.append([Paragraph(_esc(k), S["lbl"]),
                     v if not isinstance(v, str) else Paragraph(_esc(v) or "&nbsp;", S["val"])])
    t = Table(rows, colWidths=[label_w, width - label_w])
    t.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), TINT),
        ("BOX", (0, 0), (-1, -1), 0.6, RULE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 1.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
        ("TOPPADDING", (0, 0), (-1, 0), 3), ("BOTTOMPADDING", (0, 0), (-1, 0), 3),
    ]))
    return t


def _grid(data, col_widths, num_cols=(), head_rows=1, total_row=False, zebra=True, size=8):
    """Data table: navy heading row, light zebra, right-aligned numbers, optional total row."""
    t = Table(data, colWidths=col_widths, repeatRows=head_rows)
    st = [
        ("FONT", (0, 0), (-1, -1), FONT, size), ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("FONT", (0, 0), (-1, head_rows - 1), BOLD, size - 0.5),
        ("BACKGROUND", (0, 0), (-1, head_rows - 1), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, head_rows - 1), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("LINEBELOW", (0, head_rows), (-1, -1), 0.3, RULE),
        ("BOX", (0, 0), (-1, -1), 0.6, RULE),
    ]
    for c in num_cols:
        st.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
    last = len(data) - 1
    if zebra and last > head_rows:
        st.append(("ROWBACKGROUNDS", (0, head_rows), (-1, last - (1 if total_row else 0)), [colors.white, ZEBRA]))
    if total_row:
        st += [("FONT", (0, -1), (-1, -1), BOLD, size), ("BACKGROUND", (0, -1), (-1, -1), TINT),
               ("LINEABOVE", (0, -1), (-1, -1), 0.9, NAVY)]
    t.setStyle(TableStyle(st))
    return _fit(t, data, col_widths, size=size, bold_rows=tuple(range(head_rows)) + ((last,) if total_row else ()))


def _amount_box(width, label, amount, sub=""):
    rows = [[Paragraph(_esc(label).upper(), S["bigl"])], [Paragraph(f"KES {money(amount)}", S["big"])]]
    if sub:
        rows.append([Paragraph(sub, _ps("bs", 7, color=colors.HexColor("#DCE7F3"), align=TA_RIGHT))])
    t = Table(rows, colWidths=[width])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("TOPPADDING", (0, 0), (-1, -1), 3),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    # shrink the big figure if a very large balance would overflow the box
    s = 17
    while s > 9 and stringWidth(f"KES {money(amount)}", BOLD, s) > width - 12:
        s -= 0.5
    if s < 17:
        rows[1][0] = Paragraph(f"KES {money(amount)}", _ps("big2", s, font=BOLD, color=colors.white,
                                                            align=TA_RIGHT))
        t = Table(rows, colWidths=[width])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("TOPPADDING", (0, 0), (-1, -1), 3),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    return t


def _side_by_side(width, items, gap=4 * mm):
    """Lay flowables out in one row with gaps; items = [(flowable, width), ...]."""
    cells, widths = [], []
    for i, (f, w) in enumerate(items):
        if i:
            cells.append("")
            widths.append(gap)
        cells.append(f)
        widths.append(w)
    t = Table([cells], colWidths=widths)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _tidy(s):
    """Give category codes natural break points: 'Residential(individual)' -> 'Residential (individual)'."""
    s = re.sub(r"\s*\(\s*", " (", str(s or ""))
    s = re.sub(r"\s*/\s*", " / ", s)
    return s.replace("_", " ").strip()


def _status_label(s):
    from . import refdata  # labels from Settings → Account statuses
    return refdata.label_status(s) or ""


def _service_label(s):
    from . import refdata  # labels from Settings → Service types
    return refdata.label_service(s)


def _account(acc_no):
    a = db.fetch_one(
        """SELECT d.*, coalesce(z.scheme, '') AS region FROM account_dim d
           LEFT JOIN zone_map z ON z.zone = d.zone WHERE d.acc_no=%s""", (acc_no,))
    if not a:
        # not in the account details yet (e.g. added by hand since the last listing load):
        # take the latest listing row instead
        a = db.fetch_one(
            """SELECT l.acc_no, l.customer_name, l.zone, l.route, l.category, l.sub_category, l.service,
                      l.acc_status, l.meter_no, l.mobile, coalesce(z.scheme, '') AS region
               FROM billing_listing l LEFT JOIN zone_map z ON z.zone = l.zone
               WHERE l.acc_no=%s ORDER BY l.period DESC, (l.stage = 'POSTED') DESC LIMIT 1""", (acc_no,))
    if not a:
        raise NotFound(f"Account {acc_no} is not in any loaded billing listing")
    old = db.fetch_one("SELECT old_acc FROM sales WHERE acc_no=%s AND old_acc IS NOT NULL "
                       "ORDER BY period DESC LIMIT 1", (acc_no,))
    a["connection_no"] = (old["old_acc"].zfill(6) if old and old["old_acc"] and old["old_acc"].isdigit()
                          else (old or {}).get("old_acc") or "")
    return a


def _doc(buf, pagesize, title):
    return SimpleDocTemplate(buf, pagesize=pagesize, leftMargin=12 * mm, rightMargin=12 * mm,
                             topMargin=11 * mm, bottomMargin=15 * mm, title=title,
                             author=COMPANY["short"])


# ------------------------------------------------------------------ water bill

def _bill_story(acc_no, period: date, width):
    a = _account(acc_no)
    l = db.fetch_one(
        """SELECT * FROM billing_listing WHERE acc_no=%s AND period=%s
           ORDER BY (stage='POSTED') DESC LIMIT 1""", (acc_no, period))
    if not l:
        raise NotFound(f"No bill for account {acc_no} in {period:%B %Y}")
    paid = db.fetch_one("SELECT coalesce(sum(amount),0) v FROM collections WHERE acc_no=%s AND period=%s",
                        (acc_no, period))["v"]
    adj = db.fetch_one("SELECT coalesce(sum(amount),0) v FROM adjustments WHERE acc_no=%s AND period=%s",
                       (acc_no, period))["v"]
    inv = db.fetch_one(
        """SELECT invoice_code, min(invo_date) d FROM sales WHERE acc_no=%s AND period=%s
           AND bill_type IN ('Water Bill','Sewer Bill','Meter Rent','Sanitation Levy')
           GROUP BY 1 ORDER BY 2 LIMIT 1""", (acc_no, period))
    hist = db.fetch_all(
        """SELECT DISTINCT ON (period) period, consp, total_bill FROM billing_listing
           WHERE acc_no=%s AND period <= %s AND period > %s - interval '6 months'
           ORDER BY period, (stage='POSTED') DESC""", (acc_no, period, period))
    bill_no = inv["invoice_code"] if inv else f"BILL-{acc_no}-{period:%Y%m}"
    bill_date = inv["d"] if inv and inv["d"] else None
    rd = parse_date(l.get("rdg_date"))
    # a reading date far from the billing month is a later edit stamp, not the reading: use the bill date
    if rd and not (-45 <= (rd - period).days <= 75):
        rd = None
    rdg_date = fdate(rd or bill_date)
    acc_date = month_end(a["first_period"]) if a.get("first_period") else None
    due = l["closing_bal"] or Decimal(0)

    story = [_header(width, "WATER BILL", [
        ("Bill number", bill_no), ("Billing month", f"{period:%B %Y}"),
        ("Bill date", fdate(bill_date) or fdate(month_end(period))), ("Account number", acc_no)]),
        Spacer(1, 5 * mm)]

    # --- who / what / how much
    w1, w3 = width * 0.34, width * 0.28
    w2 = width - w1 - w3 - 8 * mm
    bill_to = _panel("Bill to", [
        ("Customer", a["customer_name"] or l["customer_name"] or ""),
        ("Service location", f'{l["zone"] or ""}  ·  {l["route"] or ""}'.strip(" ·")),
        ("Region", a.get("region") or ""), ("Mobile", l["mobile"] or a.get("mobile") or "")], w1, 24 * mm)
    acct = _panel("Account", [
        ("Account no.", acc_no), ("Connection no.", a["connection_no"]),
        ("Service", _service_label(l["service"])), ("Tariff", _tidy(l["category"])),
        ("Category", _tidy(l["sub_category"] or l["category"])),
        ("Status", _status_label(l["acc_status"])), ("Account opened", fdate(acc_date))], w2, 22 * mm)
    payable = _amount_box(w3, "Amount payable", due,
                          f'M-Pesa Paybill <b>{_esc(COMPANY["paybill"])}</b><br/>Account <b>{_esc(acc_no)}</b>')
    story += [_side_by_side(width, [(bill_to, w1), (acct, w2), (payable, w3)]), Spacer(1, 5 * mm)]

    # --- meter reading
    cw = [width * f for f in (0.2, 0.17, 0.16, 0.16, 0.16, 0.15)]
    data = [["Meter number", "Reading date", "Previous reading", "Present reading", "Consumption (m³)", "Reading type"],
            [l["meter_no"] or "—", rdg_date or "—", plain(l["prev_rdg"]), plain(l["cur_rdg"]), plain(l["consp"]),
             (l["reading"] or "").title() or "—"]]
    story += [Paragraph("METER READING", S["sec"]), Spacer(1, 1.5 * mm),
              _grid(data, cw, num_cols=(2, 3, 4), zebra=False), Spacer(1, 5 * mm)]
    story[-2].setStyle(TableStyle([("LEFTPADDING", (5, 0), (5, -1), 10)]))

    # --- charges and account summary
    half = (width - 6 * mm) / 2
    other = sum((l[k] or Decimal(0)) for k in ("fittings", "connection", "others"))
    core = [("Water", l["water"]), ("Sewer", l["sewer"]), ("Meter rent", l["meter_rent"]),
            ("Sanitation levy", l["sanitation_levy"])]
    core_sum = sum((v or Decimal(0)) for _, v in core)
    total = l["total_bill"] or Decimal(0)
    # connection / fittings charges are sometimes invoiced on their own, outside the monthly total
    separate = other and abs(core_sum + other - total) > Decimal("0.01")
    if not separate:
        core.append(("Other charges", other))
    ch = [["Charges this month", "KES"]]
    for k, v in core:
        if v:
            ch.append([k, money(v)])
    if len(ch) == 1:
        ch.append(["No charges", "0.00"])
    ch.append(["Total current charges", money(l["total_bill"])])
    charges = _grid(ch, [half * 0.62, half * 0.38], num_cols=(1,), total_row=True)

    paid_v = paid or Decimal(0)
    sm = [["Account summary", "KES"],
          ["Balance brought forward", money(l["opening_bal"])],
          ["Add: current charges", money(l["total_bill"])],
          ["Less: payments received", money(-paid_v) if paid_v else "0.00"],
          ["Adjustments", money(adj)],
          ["Surcharge", "0.00"],
          ["Amount payable", money(due)]]
    summary = _grid(sm, [half * 0.62, half * 0.38], num_cols=(1,), total_row=True)
    left = [charges]
    if separate:
        left += [Spacer(1, 1.5 * mm), Paragraph(
            f"Connection, fittings and other charges of KES {money(other)} were invoiced separately and are "
            "not part of this month's total.", S["xs"])]
    story += [_side_by_side(width, [(left, half), (summary, half)], 6 * mm), Spacer(1, 5 * mm)]

    # --- six-month history
    if hist:
        n = len(hist)
        lw = 30 * mm
        cwh = [lw] + [(width - lw) / n] * n
        hd = [["Month"] + [h["period"].strftime("%b %Y") for h in hist],
              ["Consumption (m³)"] + [plain(h["consp"]) for h in hist],
              ["Amount billed"] + [money(h["total_bill"]) for h in hist]]
        g = _grid(hd, cwh, num_cols=tuple(range(1, n + 1)), size=7.5)
        story += [Paragraph("CONSUMPTION HISTORY", S["sec"]), Spacer(1, 1.5 * mm), g, Spacer(1, 4 * mm)]

    story.append(Paragraph(
        "Please pay your water bill regularly to avoid disconnection. Pay through M-Pesa Paybill "
        f"<b>{_esc(COMPANY['paybill'])}</b> using your account number, or by crossed cheque payable to "
        f"<b>{_esc(COMPANY['short'])}</b> with the account number written on the back. "
        "Report leaks, bursts and meter faults to customer care.", S["note"]))

    # --- payment slip
    stub_cw = [width * f for f in (0.15, 0.31, 0.18, 0.14, 0.22)]
    stub = _grid([["Account no.", "Customer", "Zone / route", "Billing month", "Amount payable (KES)"],
                  [acc_no, Paragraph(_esc(a["customer_name"] or l["customer_name"]), S["s"]),
                   f'{l["zone"] or ""} / {l["route"] or ""}', f"{period:%b %Y}", money(due)]],
                 stub_cw, num_cols=(4,), zebra=False)
    stub.setStyle(TableStyle([("FONT", (4, 1), (4, 1), BOLD, 9)]))
    story += _etims_block(bill_no, width)
    story += [Spacer(1, 6 * mm),
              HRFlowable(width="100%", thickness=0.7, color=MUTED, dash=(3, 2), spaceAfter=1.5 * mm),
              Paragraph("PAYMENT SLIP  ·  detach and return with your payment",
                        _ps("cut", 6.8, color=MUTED, align=TA_CENTER)),
              Spacer(1, 2.5 * mm),
              KeepTogether([stub, Spacer(1, 1.5 * mm),
                            Paragraph(f'Connection no. {_esc(a["connection_no"]) or "—"}  ·  Bill {_esc(bill_no)}  ·  '
                                      f'Paybill {_esc(COMPANY["paybill"])}', S["xs"])])]
    return story


def _etims_block(bill_no: str, width) -> list:
    """v4.21: KRA eTIMS — the control unit, receipt number, signature and the QR code to check the bill on KRA's site."""
    try:
        from .etims import core as etims
        sig = etims.signature("CIS_INVOICE", bill_no) if etims.enabled() else None
    except Exception:  # noqa: BLE001 - a bill still prints
        sig = None
    if not sig:
        return []
    if sig["status"] != "SIGNED":
        return [Spacer(1, 3 * mm), Paragraph("KRA eTIMS: signature pending — this copy is for reference only.", _ps("etp", 7.5, color=MUTED))]
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    qr = QrCodeWidget(sig["qr"] or "")
    b = qr.getBounds()
    size = 22 * mm
    d = Drawing(size, size, transform=[size / (b[2] - b[0]), 0, 0, size / (b[3] - b[1]), 0, 0])
    d.add(qr)
    txt = Paragraph(f"<b>KRA eTIMS</b><br/>CU serial {_esc(sig['sdc_id'] or '')} · CU invoice {_esc(str(sig['rcpt_no'] or ''))} "
                    f"· invoice no. {_esc(str(sig['inv_no'] or ''))}<br/>Internal data {_esc(sig['intrl_data'] or '')}<br/>"
                    f"Receipt signature {_esc(sig['rcpt_sign'] or '')}<br/>Signed {sig['signed_at']:%d %b %Y %H:%M} · scan to verify with KRA",
                    _ps("etx", 7, color=MUTED))
    t = Table([[d, txt]], colWidths=[size + 3 * mm, width - size - 3 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return [Spacer(1, 3 * mm), t]


def water_bill(acc_no: str, period: date) -> bytes:
    buf = io.BytesIO()
    doc = _doc(buf, A4, f"Water bill {acc_no} {period:%B %Y}")
    _build(doc, _bill_story(acc_no, period, doc.width))
    return buf.getvalue()


def water_bills_batch(period: date, zone=None, route=None, limit=3000) -> bytes:
    """One bill per page for every active account in a zone / route for the month."""
    where, params = ["l.period=%(p)s", "l.stage='POSTED'", "l.acc_status = ANY(%(act)s)"], {"p": period, "act": refdata.status_codes("billed")}
    if zone:
        where.append("l.zone=%(z)s"); params["z"] = zone
    if route:
        where.append("l.route=%(r)s"); params["r"] = route
    accs = [r["acc_no"] for r in db.fetch_all(
        f"SELECT acc_no FROM billing_listing l WHERE {' AND '.join(where)} ORDER BY route, acc_no LIMIT {int(limit)}",
        params)]
    if not accs:
        raise NotFound("No active accounts for that month / zone / route")
    buf = io.BytesIO()
    doc = _doc(buf, A4, f"Water bills {period:%B %Y}")
    story = []
    for i, acc in enumerate(accs):
        if i:
            story.append(PageBreak())
        story += _bill_story(acc, period, doc.width)
    _build(doc, story)
    return buf.getvalue()


# ------------------------------------------------------------------ ledger

def ledger(acc_no: str, start: date, end: date) -> bytes:
    a = _account(acc_no)
    rows = db.fetch_all(
        """SELECT DISTINCT ON (period) * FROM billing_listing
           WHERE acc_no=%s AND period BETWEEN %s AND %s ORDER BY period, (stage='POSTED') DESC""",
        (acc_no, start, end))
    if not rows:
        raise NotFound(f"No billing for account {acc_no} between {start:%b %Y} and {end:%b %Y}")
    rec = {r["period"]: r["v"] for r in db.fetch_all(
        "SELECT period, sum(amount) v FROM collections WHERE acc_no=%s AND period BETWEEN %s AND %s GROUP BY 1",
        (acc_no, start, end))}
    adj = {r["period"]: r["v"] for r in db.fetch_all(
        "SELECT period, sum(amount) v FROM adjustments WHERE acc_no=%s AND period BETWEEN %s AND %s GROUP BY 1",
        (acc_no, start, end))}

    buf = io.BytesIO()
    doc = _doc(buf, landscape(A4), f"Customer ledger {acc_no}")
    W = doc.width
    last = rows[-1]
    p0, p1 = rows[0]["period"], last["period"]
    story = [_header(W, "CUSTOMER LEDGER", [("Account number", acc_no),
                                            ("Period", f"{p0:%b %Y} – {p1:%b %Y}"),
                                            ("Printed", f"{date.today():%d %b %Y}")]), Spacer(1, 4 * mm)]

    tot = dict(cons=Decimal(0), billed=Decimal(0), rent=Decimal(0), rec=Decimal(0), adj=Decimal(0))
    body = []
    for r in rows:
        p = r["period"]
        rent = r["meter_rent"] or Decimal(0)
        billed = (r["total_bill"] or Decimal(0)) - rent
        rc, ad = rec.get(p, Decimal(0)), adj.get(p, Decimal(0))
        tot["cons"] += r["consp"] or 0
        tot["billed"] += billed
        tot["rent"] += rent
        tot["rec"] += rc
        tot["adj"] += ad
        body.append([p.strftime("%b %Y"), r["acc_status"] or "", plain(r["cur_rdg"]), plain(r["consp"]),
                     (r["reading"] or "").title(), money(r["opening_bal"]), money(billed), money(rent),
                     money(rc), money(ad), "0.00", money(r["closing_bal"]),
                     Paragraph(_esc(r["category"]), S["s"])])

    pw = (W - 3 * 4 * mm) / 4
    story += [_side_by_side(W, [
        (_panel("Customer", [("Name", a["customer_name"] or last["customer_name"] or ""),
                             ("Account no.", acc_no), ("Connection no.", a["connection_no"]),
                             ("Mobile", last["mobile"] or a.get("mobile") or "")], pw, 22 * mm), pw),
        (_panel("Location", [("Region", a.get("region") or ""), ("Zone", last["zone"] or ""),
                             ("Route", last["route"] or "")], pw, 22 * mm), pw),
        (_panel("Service", [("Service", _service_label(last["service"])), ("Tariff", last["category"] or ""),
                            ("Meter no.", last["meter_no"] or ""), ("Last reading", plain(last["cur_rdg"]))],
                pw, 22 * mm), pw),
        (_panel("Summary (KES)", [("Balance b/f", money(rows[0]["opening_bal"])),
                                  ("Billed", money(tot["billed"] + tot["rent"])),
                                  ("Receipts", money(tot["rec"])), ("Adjustments", money(tot["adj"])),
                                  ("Balance c/f", money(last["closing_bal"]))], pw, 22 * mm), pw)]),
        Spacer(1, 5 * mm)]

    head = ["Month", "Status", "Reading", "Consumption (m³)", "Reading type", "Balance b/f", "Billed",
            "Meter rent", "Receipts", "Adjustments", "Surcharge", "Balance c/f", "Tariff"]
    body.append(["Totals", "", "", plain(tot["cons"]), "", "", money(tot["billed"]), money(tot["rent"]),
                 money(tot["rec"]), money(tot["adj"]), "0.00", money(last["closing_bal"]), ""])
    cw = [17, 13, 19, 21, 17, 25, 23, 18, 23, 23, 16, 25, 0]
    cw[-1] = W / mm - sum(cw)
    g = _grid([head] + body, [c * mm for c in cw], num_cols=tuple(range(2, 4)) + tuple(range(5, 12)),
              total_row=True, size=7.6)
    g.setStyle(TableStyle([("LEFTPADDING", (4, 0), (4, -1), 8), ("LEFTPADDING", (12, 0), (12, -1), 8)]))
    story.append(g)
    story += [Spacer(1, 3 * mm), Paragraph(
        "Billed excludes meter rent, which is shown separately. Receipts and adjustments are those posted in "
        "each billing month; negative adjustments are credits.", S["note"])]
    _build(doc, story)
    return buf.getvalue()


# ------------------------------------------------------------------ statement

def statement(acc_no: str, start: date, end: date) -> bytes:
    a = _account(acc_no)
    first = db.fetch_one(
        """SELECT opening_bal, period FROM billing_listing WHERE acc_no=%s AND period >= %s
           ORDER BY period, (stage='POSTED') DESC LIMIT 1""", (acc_no, start))
    opening = (first or {}).get("opening_bal") or Decimal(0)
    rdg = {r["period"]: r for r in db.fetch_all(
        """SELECT DISTINCT ON (period) period, prev_rdg, cur_rdg, consp, reading FROM billing_listing
           WHERE acc_no=%s AND period BETWEEN %s AND %s ORDER BY period, (stage='POSTED') DESC""",
        (acc_no, start, end))}
    tx = []   # (date, order, period, title, reference, detail, debit, credit)
    for r in db.fetch_all(
            """SELECT period, invoice_code, min(invo_date) d, sum(amount) amt,
                      string_agg(DISTINCT bill_type, ', ') types
               FROM sales WHERE acc_no=%s AND period BETWEEN %s AND %s GROUP BY 1, 2""",
            (acc_no, start, end)):
        g = rdg.get(r["period"])
        core = any(t in (r["types"] or "") for t in ("Water Bill", "Sewer Bill"))
        title = f"Monthly bill, {r['period']:%b %Y}" if core else (r["types"] or "Invoice")
        detail = ""
        if core and g:
            detail = (f"Readings {plain(g['prev_rdg'])} to {plain(g['cur_rdg'])}  ·  {plain(g['consp'])} m³"
                      f"{' (' + g['reading'].title() + ')' if g['reading'] else ''}")
        amt = r["amt"] or Decimal(0)
        tx.append((r["d"] or r["period"], 1, r["period"], title, r["invoice_code"] or "", detail,
                   amt if amt >= 0 else Decimal(0), -amt if amt < 0 else Decimal(0)))
    for r in db.fetch_all(
            """SELECT period, rcpt_code, reference, min(rcpt_date) d, sum(amount) amt FROM collections
               WHERE acc_no=%s AND period BETWEEN %s AND %s GROUP BY 1, 2, 3""", (acc_no, start, end)):
        amt = r["amt"] or Decimal(0)
        ref = " · ".join(x for x in (r["rcpt_code"], r["reference"]) if x)
        tx.append((r["d"] or r["period"], 2, r["period"], "Payment received", ref, "",
                   -amt if amt < 0 else Decimal(0), amt if amt >= 0 else Decimal(0)))
    for r in db.fetch_all(
            """SELECT period, adj_date, adj_type, amount, particulars FROM adjustments
               WHERE acc_no=%s AND period BETWEEN %s AND %s""", (acc_no, start, end)):
        amt = r["amount"] or Decimal(0)
        tx.append((r["adj_date"] or r["period"], 3, r["period"],
                   "Credit adjustment" if amt < 0 else "Debit adjustment", r["adj_type"] or "",
                   (r["particulars"] or ""), amt if amt > 0 else Decimal(0),
                   -amt if amt < 0 else Decimal(0)))
    tx.sort(key=lambda x: (x[0], x[1]))
    if not tx and not first:
        raise NotFound(f"No transactions for account {acc_no} between {start:%b %Y} and {end:%b %Y}")

    td = sum((t[6] for t in tx), Decimal(0))
    tc = sum((t[7] for t in tx), Decimal(0))
    closing = opening + td - tc

    buf = io.BytesIO()
    doc = _doc(buf, A4, f"Account statement {acc_no}")
    W = doc.width
    story = [_header(W, "ACCOUNT STATEMENT", [("Account number", acc_no),
                                              ("Statement period", f"{start:%b %Y} – {end:%b %Y}"),
                                              ("Printed", f"{date.today():%d %b %Y}")]), Spacer(1, 5 * mm)]
    half = (W - 5 * mm) / 2
    story += [_side_by_side(W, [
        (_panel("Customer", [("Name", a["customer_name"] or ""), ("Account no.", acc_no),
                             ("Connection no.", a["connection_no"]), ("Mobile", a.get("mobile") or ""),
                             ("Status", _status_label(a["acc_status"]))], half, 26 * mm), half),
        (_panel("Service", [("Service", _service_label(a["service"])),
                            ("Tariff", _tidy(a["category"])), ("Category", _tidy(a.get("sub_category"))),
                            ("Region / zone", " / ".join(x for x in (a.get("region"), a["zone"]) if x)),
                            ("Route", a["route"] or ""), ("Meter no.", a["meter_no"] or "")], half, 26 * mm), half)]),
        Spacer(1, 4 * mm)]

    # summary strip
    q = (W - 3 * 3 * mm) / 4

    def tile(label, v, hi=False):
        t = Table([[Paragraph(label.upper(), _ps("tl", 6.8, color=colors.HexColor("#DCE7F3") if hi else MUTED))],
                   [Paragraph(money(v), _ps("tv", 12, font=BOLD, color=colors.white if hi else NAVY))]],
                  colWidths=[q])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY if hi else TINT),
                               ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                               ("LEFTPADDING", (0, 0), (-1, -1), 6)]))
        return t
    story += [_side_by_side(W, [(tile("Opening balance (KES)", opening), q), (tile("Charges (debits)", td), q),
                                (tile("Payments & credits", tc), q), (tile("Closing balance (KES)", closing, True), q)],
                            3 * mm), Spacer(1, 5 * mm)]

    data = [["#", "Date", "Description", "Debit", "Credit", "Balance"],
            ["", fdate(first["period"]) if first else "", Paragraph("<b>Opening balance</b>", S["s"]), "", "",
             money(opening)]]
    bal = opening
    for i, (d, _, p, title, ref, detail, dr, cr) in enumerate(tx, 1):
        bal += dr - cr
        desc = f"<b>{_esc(title)}</b>" + (f"  <font color='#5B6B7B'>{_esc(ref)}</font>" if ref else "")
        if detail:
            desc += f"<br/><font size='6.6' color='#5B6B7B'>{_esc(detail)}</font>"
        data.append([str(i), fdate(d), Paragraph(desc, S["s"]), money(dr) if dr else "", money(cr) if cr else "",
                     money(bal)])
    data.append(["", "", "Closing balance", money(td), money(tc), money(closing)])
    cw = [8, 21, 0, 25, 25, 27]
    cw[2] = W / mm - sum(cw)
    story.append(_grid(data, [c * mm for c in cw], num_cols=(3, 4, 5), total_row=True, size=7.8))
    story += [Spacer(1, 3 * mm), Paragraph(
        "Debits are charges and debit adjustments; credits are payments and credit adjustments. A negative "
        "balance is money held to the customer's credit.",
        S["note"]), Spacer(1, 6 * mm),
        Paragraph(f"<i>{_esc(COMPANY['slogan'])}</i>", _ps("sl", 8.5, color=MUTED, align=TA_CENTER))]
    _build(doc, story)
    return buf.getvalue()
