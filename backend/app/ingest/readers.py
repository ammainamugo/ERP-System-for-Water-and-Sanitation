"""Read CSV / Excel files into DataFrames with normalised headers.

Handles the shapes the billing system exports:
  * plain tables (header on row 1)
  * reports with a letterhead or title above the headings
    (ADJUSTMENT REPORT: 7 letterhead rows; SALES SUMMARY: one title row)
  * workbooks whose data is not on the first sheet (the 25.26 WARIS workbooks
    keep pivots first and the extract last) -> the data sheet is found automatically
Totals / GRAND rows are kept here; the loaders use them to reconcile, then drop them.
"""
import re
from pathlib import Path

import pandas as pd

HEADER_KEYS = {
    "ACC NO", "ACCOUNT NO", "ACCOUNT NUMBER", "ACC #", "OLD ACC#", "INVO CODE",
    "RCPT CODE", "ACCOUNT NAME", "BILLING METHOD",
}


def norm_header(h) -> str:
    """'Reading ' -> 'READING', 'Rcpt  Code' -> 'RCPT CODE'."""
    return re.sub(r"\s+", " ", str(h)).strip().upper()


def _dedupe(cols):
    seen, out = {}, []
    for c in cols:
        if c in seen:
            seen[c] += 1
            out.append(f"{c}.{seen[c]}")
        else:
            seen[c] = 0
            out.append(c)
    return out


def _is_header(values) -> bool:
    cells = {norm_header(v) for v in values if v is not None and str(v).strip() not in ("", "nan", "None")}
    return len(cells) >= 4 and bool(cells & HEADER_KEYS)


def find_header_row(rows, max_scan=20) -> int:
    for i, r in enumerate(rows[:max_scan]):
        if _is_header(list(r)):
            return i
    return 0


def _frame(raw: pd.DataFrame) -> pd.DataFrame:
    h = find_header_row(raw.head(20).values.tolist())
    header = _dedupe([norm_header(c) for c in raw.iloc[h].tolist()])
    df = raw.iloc[h + 1:].reset_index(drop=True)
    # GRAND / totals rows sit at the end; keep their raw cells (some values are under
    # columns without a heading, which are dropped below)
    tail = df.tail(5).values.tolist()
    df.attrs["grand_rows"] = [[str(c) for c in r if c is not None and str(c).strip() not in ("", "nan")]
                              for r in tail if any("GRAND" in str(c).upper() for c in r)]
    df.columns = header
    keep = [c for c in df.columns if c.split(".")[0] not in ("NONE", "NAN", "")]
    df = df.loc[:, keep]
    df.attrs["letterhead_rows"] = h
    return df


def _csv(path: Path, nrows=None) -> pd.DataFrame:
    raw = pd.read_csv(path, header=None, dtype=str, keep_default_na=False, na_values=[""],
                      nrows=nrows, encoding="utf-8-sig", encoding_errors="replace",
                      low_memory=False, skip_blank_lines=True)
    return _frame(raw)


def pick_sheet(path: Path):
    """Return the name of the sheet that holds the data table."""
    from python_calamine import CalamineWorkbook
    from .loaders import detect
    wb = CalamineWorkbook.from_path(str(path))
    best, best_rows = None, -1
    for name in wb.sheet_names:
        ws = wb.get_sheet_by_name(name)
        rows = ws.to_python(nrows=20)
        if not rows:
            continue
        h = find_header_row(rows)
        header = [norm_header(c) for c in rows[h]] if rows else []
        try:
            detect(header)
        except ValueError:
            continue
        if ws.height > best_rows:
            best, best_rows = name, ws.height
    return best if best is not None else wb.sheet_names[0]


def read_file(path: Path, nrows=None) -> pd.DataFrame:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".csv", ".txt"):
        df = _csv(path, nrows)
        df.attrs["sheet"] = None
        return df
    if suffix in (".xlsx", ".xlsm", ".xls"):
        sheet = pick_sheet(path)
        raw = pd.read_excel(path, sheet_name=sheet, header=None, engine="calamine",
                            nrows=(nrows + 20) if nrows else None, dtype=object)
        df = _frame(raw)
        df.attrs["sheet"] = sheet
        return df
    raise ValueError(f"Unsupported file type: {suffix}")
