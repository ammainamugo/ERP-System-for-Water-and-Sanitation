"""Reading trial balances.

Three layouts are recognised automatically:

  BC_TB         Dynamics 365 Business Central "Trial Balance": No., Name, Net Change (Debit, Credit),
                Balance (Debit, Credit), with the period in the heading ("Period: 07/01/26..10/31/26").
  BC_TB_PERIOD  Business Central "Trial Balance by Period": one column for the balance at the start
                ("..C06/30/25") and one per month ("07/01/25 07/31/25"), signed (debit +, credit -).
  TEMPLATE      this system's template: Account No, Account Name, Opening balance, then one column
                per month (Jul 2026 ... Jun 2027), signed (debit +, credit -).

The ERP lists total and heading accounts between the posting accounts. They are recognised by
name ("Total ..."), by having no figures, or by their indentation and figures: a line indented less
than the lines just above it whose figures equal the sum of those lines is a total.
"""
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import openpyxl

from ..perf import periods

CLASS_BY_FIRST_DIGIT = {"1": "INCOME", "2": "EXPENSE", "3": "EXPENSE", "4": "EXPENSE", "5": "EXPENSE",
                        "6": "ASSET", "7": "ASSET", "8": "LIABILITY", "9": "EQUITY"}


def class_of(account_no: str) -> str:
    return CLASS_BY_FIRST_DIGIT.get(str(account_no).strip()[:1], "EXPENSE")


@dataclass
class Row:
    no: str
    name: str
    indent: int
    values: dict            # column key -> signed amount (debit +); keys: 'net', 'bal', 'open', or month index
    kind: str = "POSTING"


@dataclass
class Parsed:
    format: str
    period_from: date
    period_to: date
    rows: list = field(default_factory=list)
    has_balance: bool = False           # closing balances given (BC_TB) or derivable (opening given)
    months: list = field(default_factory=list)     # month indexes with their own column (by-period layouts)
    notes: list = field(default_factory=list)
    filtered: bool = False              # the ERP export left out accounts without movement
    skipped: list = field(default_factory=list)    # rows with figures that were not read as accounts
    filters: dict = field(default_factory=dict)     # ERP report filters found in the heading (scope of the file)
    dropped: list = field(default_factory=list)     # period columns left out (no figures / month not ended)


def to_json(p: "Parsed") -> dict:
    return {"format": p.format, "period_from": p.period_from.isoformat(), "period_to": p.period_to.isoformat(),
            "has_balance": p.has_balance, "months": p.months, "filtered": p.filtered, "skipped": p.skipped,
            "filters": p.filters, "dropped": p.dropped,
            "rows": [{"no": r.no, "name": r.name, "indent": r.indent, "kind": r.kind,
                      "values": {str(k): v for k, v in r.values.items()}} for r in p.rows]}


def from_json(d: dict) -> "Parsed":
    def key(k):
        return int(k) if k.isdigit() else k
    rows = [Row(r["no"], r["name"], r["indent"], {key(k): v for k, v in r["values"].items()}, r["kind"]) for r in d["rows"]]
    return Parsed(d["format"], date.fromisoformat(d["period_from"]), date.fromisoformat(d["period_to"]), rows,
                  has_balance=d["has_balance"], months=d["months"], filtered=d["filtered"], skipped=d.get("skipped", []),
                  filters=d.get("filters", {}), dropped=d.get("dropped", []))


def _code_name(r):
    """(account no, name, indent) from a row: 'No.  Name' in the first cell, or the number in its own cell
    (text or a number) and the name in the next filled cell."""
    if not r:
        return None
    sp = _split_code_name(r[0]) if isinstance(r[0], str) else None
    if sp:
        return sp
    c0 = r[0]
    if isinstance(c0, float) and c0.is_integer():
        c0 = int(c0)
    no = str(c0 if c0 is not None else "").strip()
    if not re.match(r"^\d{4,}$", no):
        return None
    for c in r[1:4]:
        if isinstance(c, str) and c.strip():
            return no, c.strip(), len(c) - len(c.lstrip())
    return no, "", 0


def _skip(rows, i, r, out):
    """Remember a row with figures that is not an account (shown on the reconciliation page)."""
    nums = [x for x in r if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if nums and len(out) < 200:
        text = " ".join(str(c).strip() for c in r if isinstance(c, str) and c.strip())[:120]
        out.append({"row": i + 1, "text": text, "figures": [round(float(x), 2) for x in nums[:14]]})


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        x = float(s)
    except ValueError:
        return None
    return -x if neg else x


def _us_date(s: str) -> date:
    m, d, y = s.split("/")
    y = int(y)
    return date(2000 + y if y < 100 else y, int(m), int(d))


def _cells(ws):
    return [list(r) for r in ws.iter_rows(values_only=True)]


def parse(content: bytes, filename: str = "") -> Parsed:
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    errors = []
    for ws in wb.worksheets:
        rows = _cells(ws)
        if not rows:
            continue
        text = " ".join(str(c) for r in rows[:25] for c in r if c not in (None, ""))
        try:
            p = _dispatch(rows, text)
            if p:
                _scope(p, text)
                return p
        except ValueError as ex:
            errors.append(f"{ws.title}: {ex}")
    raise ValueError("Not a trial balance this system can read. Export the 'Trial Balance' or 'Trial Balance by "
                     "Period' report from Business Central to Excel, or use the template." +
                     (" " + "; ".join(errors) if errors else ""))


def _dispatch(rows, text):
    if "Trial Balance by Period" in text or any(isinstance(c, str) and re.match(r"^\.\.C?\d\d/\d\d/\d\d$", c.strip())
                                                 for r in rows[:15] for c in r):
        return _by_period(rows)
    if re.search(r"Net Change", text) and re.search(r"\bNo\.", text):
        return _bc_tb(rows, text)
    if any(isinstance(c, str) and c.strip().lower().startswith("account no") for r in rows[:10] for c in r):
        return _template(rows)
    return None


def _scope(p: Parsed, text: str, today: date | None = None):
    """Read the ERP report's filters from the heading, and leave out period columns with no figures or for a
    month that had not ended when the file was exported (its figures are still moving)."""
    t = re.sub(r"\s+", " ", text)
    m = re.search(r"Income/Balance:\s*(Income Statement|Balance Sheet)", t, re.I)
    if m:
        p.filters["income_balance"] = m.group(1).title()
    m = re.search(r"Indentation Level\s*:\s*(\d+)", t, re.I)
    if m:
        p.filters["indentation"] = int(m.group(1))
    if re.search(r"Net Change:?\s*<>\s*0", t, re.I):
        p.filters["net_change"] = "<>0"
    m = re.search(r"No\.:\s*([0-9.|*]+)", t)
    if m:
        p.filters["accounts"] = m.group(1)
    if not p.months:
        return p
    today = today or date.today()
    keep = []
    for mi in p.months:
        has = any(abs(r.values.get(mi) or 0) > 0.004 for r in p.rows if r.kind != "TOTAL")
        end = periods.month_end(periods.months(periods.fy_of(p.period_from))[mi])
        if not has:
            p.dropped.append({"month": mi, "reason": "no figures"})
        elif end >= today:
            p.dropped.append({"month": mi, "reason": f"month not ended on {today:%d %b %Y} (figures still moving)"})
        else:
            keep.append(mi)
    if not keep:
        raise ValueError("the file has no figures for a month that has ended")
    for r in p.rows:
        for d in p.dropped:
            r.values.pop(d["month"], None)
        if r.kind == "POSTING" and not r.values:
            r.kind = "HEADING"
    p.months = keep
    fy = periods.fy_of(p.period_from)
    p.period_from = periods.months(fy)[min(keep)]
    p.period_to = periods.month_end(periods.months(fy)[max(keep)])
    return p


def _split_code_name(cell: str):
    m = re.match(r"^(\d{4,})(\s+)(.*)$", str(cell or ""))
    if not m:
        return None
    return m.group(1), m.group(3).rstrip(), len(m.group(2))


def _bc_tb(rows, text) -> Parsed:
    m = re.search(r"(\d\d/\d\d/\d\d)\.\.(\d\d/\d\d/\d\d)", text)
    if not m:
        raise ValueError("the period (e.g. 'Period: 07/01/26..10/31/26') was not found in the heading")
    p_from, p_to = _us_date(m.group(1)), _us_date(m.group(2))
    h = next((i for i, r in enumerate(rows) if r and str(r[0] or "").strip() == "No."), None)
    if h is None:
        raise ValueError("the header row 'No. / Name / Debit / Credit' was not found")
    groups = {}
    for i in range(max(0, h - 3), h):
        for c, v in enumerate(rows[i]):
            if isinstance(v, str) and v.strip() in ("Net Change", "Balance"):
                groups[c] = "net" if v.strip() == "Net Change" else "bal"
    cols = {}
    for c, v in enumerate(rows[h]):
        if isinstance(v, str) and v.strip() in ("Debit", "Credit"):
            g = groups[max(k for k in groups if k <= c)] if any(k <= c for k in groups) else "net"
            cols[(g, v.strip())] = c
    if ("net", "Debit") not in cols:
        raise ValueError("Net Change debit/credit columns not found")
    out, skipped = [], []
    for i, r in enumerate(rows[h + 1:], h + 1):
        cn = _code_name(r)
        if not cn:
            _skip(rows, i, r, skipped)
            continue
        no = cn[0]
        raw = str(r[1] or "") if isinstance(r[1], str) and r[1].strip() else (" " * cn[2] + cn[1])
        vals = {}
        for g in ("net", "bal"):
            if (g, "Debit") in cols:
                d = _num(r[cols[(g, "Debit")]]) if cols[(g, "Debit")] < len(r) else None
                cr = _num(r[cols[(g, "Credit")]]) if cols.get((g, "Credit")) is not None and cols[(g, "Credit")] < len(r) else None
                if d is not None or cr is not None:
                    vals[g] = (d or 0.0) - (cr or 0.0)
        out.append(Row(no, raw.strip(), len(raw) - len(raw.lstrip()), vals))
    p = Parsed("BC_TB", p_from, p_to, out, has_balance=("bal", "Debit") in cols, skipped=skipped)
    p.filtered = "<>0" in text.replace(" ", "")
    _mark_totals(out, ["net", "bal"])
    return p


def _by_period(rows) -> Parsed:
    h = None
    for i, r in enumerate(rows[:20]):
        if any(isinstance(c, str) and re.match(r"^\d\d/\d\d/\d\d\s+\d\d/\d\d/\d\d$", c.strip()) for c in r):
            h = i
            break
    if h is None:
        raise ValueError("no month columns ('07/01/25 07/31/25') found")
    open_col, month_cols = None, []
    for c, v in enumerate(rows[h]):
        if not isinstance(v, str):
            continue
        s = v.strip()
        if re.match(r"^\.\.C?\d\d/\d\d/\d\d$", s):
            open_col = (c, _us_date(s.lstrip(".C")))
        mm = re.match(r"^(\d\d/\d\d/\d\d)\s+(\d\d/\d\d/\d\d)$", s)
        if mm:
            month_cols.append((c, _us_date(mm.group(1)), _us_date(mm.group(2))))
    if not month_cols:
        raise ValueError("no month columns found")
    first, last = month_cols[0][1], month_cols[-1][2]
    fy = periods.fy_of(first)
    if periods.fy_of(last) != fy:
        raise ValueError("the months run into another financial year - export one financial year at a time")

    label_cols = {c for c, *_ in month_cols} | ({open_col[0]} if open_col else set())

    def val(r, c):
        for cc in (c, c + 1, c - 1):
            if cc != c and cc in label_cols:
                continue                      # never borrow the figure of a neighbouring period
            if 0 <= cc < len(r):
                x = _num(r[cc])
                if x is not None:
                    return x
        return None
    out, skipped = [], []
    for i, r in enumerate(rows[h + 1:], h + 1):
        sp = _code_name(r)
        if not sp:
            _skip(rows, i, r, skipped)
            continue
        no, name, gap = sp
        vals = {}
        if open_col:
            x = val(r, open_col[0])
            if x is not None:
                vals["open"] = x
        for c, a, _ in month_cols:
            x = val(r, c)
            if x is not None:
                vals[periods.month_index(a)] = x
        out.append(Row(no, name, gap, vals))
    p = Parsed("BC_TB_PERIOD", first, last, out, has_balance=open_col is not None,
               months=[periods.month_index(c[1]) for c in month_cols], skipped=skipped)
    _mark_totals(out, ["open"] + p.months)
    return p


def _template(rows) -> Parsed:
    h = next(i for i, r in enumerate(rows[:10]) if any(isinstance(c, str) and c.strip().lower().startswith("account no") for c in r))
    head = rows[h]
    open_col, mcols = None, []
    for c, v in enumerate(head):
        if isinstance(v, (date, datetime)):
            d = v.date() if isinstance(v, datetime) else v
            mcols.append((c, date(d.year, d.month, 1)))
            continue
        s = str(v or "").strip()
        if s.lower().startswith("opening"):
            open_col = c
        else:
            try:
                d = datetime.strptime(s, "%b %Y").date()
                mcols.append((c, d))
            except ValueError:
                pass
    if not mcols:
        raise ValueError("the template has no month columns")
    fy = periods.fy_of(mcols[0][1])
    out = []
    for r in rows[h + 1:]:
        no = str(r[0] or "").strip()
        if not no or not re.match(r"^[\w.-]+$", no):
            continue
        vals = {}
        if open_col is not None and open_col < len(r):
            x = _num(r[open_col])
            if x is not None:
                vals["open"] = x
        for c, d in mcols:
            x = _num(r[c]) if c < len(r) else None
            if x is not None:
                vals[periods.month_index(d)] = x
        out.append(Row(no, str(r[1] or "").strip(), 0, vals))
    filled = {k for r in out for k in r.values if k != "open"}
    ms = [periods.month_index(d) for _, d in mcols if periods.fy_of(d) == fy and periods.month_index(d) in filled]
    if not ms:
        raise ValueError("the template has no figures in its month columns")
    return Parsed("TEMPLATE", periods.months(fy)[min(ms)], periods.month_end(periods.months(fy)[max(ms)]), out,
                  has_balance=open_col is not None, months=sorted(ms))


def _mark_totals(rows, keys):
    """Flag headings (no figures) and totals (name 'Total ...', or indented less than the lines just above
    and equal to their sum in some column)."""
    for i, r in enumerate(rows):
        if not r.values:
            r.kind = "HEADING"
            continue
        if r.name.lower().startswith("total"):
            r.kind = "TOTAL"
            continue
        if i and rows[i - 1].indent > r.indent:
            # try the lines just above, growing upwards while they are indented more than this line:
            # a total equals the sum of the lines at the shallowest indent of some such run
            j = i - 1
            found = False
            while j >= 0 and rows[j].indent > r.indent and not found:
                run = rows[j:i]
                top = min(x.indent for x in run)
                kids = [x for x in run if x.indent == top and x.kind != "HEADING"]
                for k in keys:
                    if k in r.values and abs(r.values[k]) > 0.005:
                        s_ = sum(x.values.get(k, 0.0) for x in kids)
                        if abs(s_ - r.values[k]) < 0.5:
                            found = True
                            break
                j -= 1
            if found:
                r.kind = "TOTAL"


def template_xlsx(fy: int, accounts: list, opening: dict | None = None) -> bytes:
    """Blank monthly trial-balance template: one row per account, the opening balance (debit +, credit -) and
    the net movement of each month. Fill only the months being loaded."""
    import io
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet("Trial balance")
    hd = wb.add_format({"bold": True, "bg_color": "#1F3A5F", "font_color": "white", "border": 1, "text_wrap": True})
    lk = wb.add_format({"bg_color": "#EEEEEE"})
    num = wb.add_format({"num_format": "#,##0.00;(#,##0.00)"})
    note = wb.add_format({"italic": True, "font_color": "#555555"})
    ws.write(0, 0, f"Monthly trial balance - {periods.fy_label(fy)}", wb.add_format({"bold": True, "font_size": 13}))
    ws.write(1, 0, "Net change per month: debit positive, credit negative. Opening = balance at 1 July (optional, needed "
                   "only for the first year loaded). Leave months not yet closed empty. Totals and headings are not needed.", note)
    head = ["Account No", "Name", "Class", "Opening balance"] + [m.strftime("%b %Y") for m in periods.months(fy)]
    for c, h in enumerate(head):
        ws.write(3, c, h, hd)
    ws.set_column(0, 0, 12)
    ws.set_column(1, 1, 38)
    ws.set_column(2, 2, 10)
    ws.set_column(3, 15, 15, num)
    r = 4
    for a in accounts:
        if a.get("kind") not in (None, "POSTING"):
            continue
        ws.write_string(r, 0, a["account_no"], lk)
        ws.write(r, 1, a["name"], lk)
        ws.write(r, 2, a.get("class") or class_of(a["account_no"]), lk)
        if opening and a["account_no"] in opening:
            ws.write_number(r, 3, opening[a["account_no"]], num)
        r += 1
    ws.freeze_panes(4, 2)
    ws.autofilter(3, 0, max(r - 1, 4), len(head) - 1)
    wb.close()
    return buf.getvalue()
