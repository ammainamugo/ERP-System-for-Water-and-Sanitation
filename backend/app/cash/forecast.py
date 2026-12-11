"""The 13-week cash-flow forecast: where the cash will be, week by week, for the next quarter.

  opening      the cash book balance of every active account today
  in / out     from sources other modules register (the customer system's expected collections; payables' due payments once
               Payables is in), the known commitments here (approved imprests not yet paid, petty cash top-ups waiting), and the
               items finance keeps (payroll, power, loan repayments, taxes: weekly, monthly or once)
  scenario     collections at a percentage (a stress test: what if only 80 % comes in?)
The lowest week is pointed out, and every week that falls below the minimum cash setting.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Callable

from fastapi import HTTPException

from .. import db
from . import accounts as A

SOURCES: dict[str, tuple[str, Callable[[date, date], list[dict]]]] = {}   # key -> (label, fn(d0, d1) -> [{date, amount (+ in, − out), label, category}])
CATEGORIES = {"COLLECTIONS": "Customer collections", "PAYROLL": "Payroll", "POWER": "Power", "SUPPLIERS": "Suppliers", "LOANS": "Loans",
              "TAXES": "Taxes", "IMPREST": "Imprests", "OTHER": "Other"}


def source(key: str, label: str):
    def deco(fn):
        SOURCES[key] = (label, fn)
        return fn
    return deco


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _expand(item: dict, d0: date, d1: date) -> list[date]:
    start = item["on_date"] or d0
    until = min(item["until"] or d1, d1)
    if item["schedule"] == "ONCE":
        return [start] if d0 <= start <= d1 else []
    out = []
    if item["schedule"] == "WEEKLY":
        d = start
        while d < d0:
            d += timedelta(days=7)
        while d <= until:
            out.append(d)
            d += timedelta(days=7)
        return out
    y, m = d0.year, d0.month                       # MONTHLY: the same day each month (the last day in a shorter month)
    while date(y, m, 1) <= until:
        d = date(y, m, min(start.day, calendar.monthrange(y, m)[1]))
        if d0 <= d <= until and d >= start:
            out.append(d)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def items() -> list[dict]:
    return db.fetch_all("SELECT * FROM cash_forecast_items ORDER BY active DESC, direction, category, label")


def save_item(body: dict, by, iid: int | None = None) -> dict:
    by = A.user(by)
    label = (body.get("label") or "").strip()
    if not label:
        raise HTTPException(400, "Name the item")
    if body.get("direction") not in ("IN", "OUT") or body.get("schedule") not in ("ONCE", "WEEKLY", "MONTHLY"):
        raise HTTPException(400, "Direction is IN or OUT; schedule ONCE, WEEKLY or MONTHLY")
    amt = A._d(body.get("amount"))
    if amt <= 0:
        raise HTTPException(400, "The amount must be more than zero")
    cat = (body.get("category") or "OTHER").upper()
    if cat not in CATEGORIES:
        raise HTTPException(400, "Unknown category")
    vals = (label, body["direction"], amt, body["schedule"], body.get("on_date") or None, body.get("until") or None, cat, bool(body.get("active", True)), by)
    if iid:
        db.execute("""UPDATE cash_forecast_items SET label=%s, direction=%s, amount=%s, schedule=%s, on_date=%s, until=%s, category=%s, active=%s,
                      updated_by=%s, updated_at=now() WHERE id=%s""", vals + (iid,))
    else:
        iid = db.fetch_one("""INSERT INTO cash_forecast_items (label, direction, amount, schedule, on_date, until, category, active, updated_by)
                              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", vals)["id"]
    return db.fetch_one("SELECT * FROM cash_forecast_items WHERE id=%s", (iid,))


def delete_item(iid: int) -> dict:
    db.execute("DELETE FROM cash_forecast_items WHERE id=%s", (iid,))
    return {"ok": True}


def forecast(weeks: int = 13, collections_pct: float = 100.0, start: date | None = None) -> dict:
    weeks = max(1, min(int(weeks), 26))
    w0 = _monday(start or date.today())
    d1 = w0 + timedelta(days=7 * weeks - 1)
    flows: list[dict] = []
    for key, (label, fn) in SOURCES.items():
        try:
            for f in fn(w0, d1):
                f = {**f, "source": key}
                if f.get("category") == "COLLECTIONS":
                    f["amount"] = float(f["amount"]) * collections_pct / 100
                flows.append(f)
        except Exception as e:  # noqa: BLE001  a source that fails is reported, never breaks the forecast
            flows.append({"date": w0, "amount": 0, "label": f"{label}: not available ({str(e)[:80]})", "category": "OTHER", "source": key, "error": True})
    for it in db.fetch_all("SELECT * FROM cash_forecast_items WHERE active"):
        for d in _expand(it, w0, d1):
            flows.append({"date": d, "amount": float(it["amount"]) * (1 if it["direction"] == "IN" else -1), "label": it["label"],
                          "category": it["category"], "source": "items"})
    for i in db.fetch_all("SELECT imprest_no, holder, amount FROM cash_imprests WHERE status='APPROVED'"):
        flows.append({"date": max(date.today(), w0), "amount": -float(i["amount"]), "label": f"Imprest {i['imprest_no']} ({i['holder']})",
                      "category": "IMPREST", "source": "imprests"})
    opening = sum((A.book_balance(a["id"]) for a in db.fetch_all("SELECT id FROM cash_accounts WHERE active")), A._d(0))
    minimum = float(A.setting("minimum_cash") or 0)
    out, bal = [], float(opening)
    for k in range(weeks):
        ws, we = w0 + timedelta(days=7 * k), w0 + timedelta(days=7 * k + 6)
        wk = [f for f in flows if ws <= f["date"] <= we]
        cin: dict[str, float] = {}
        cout: dict[str, float] = {}
        for f in wk:
            tgt = cin if f["amount"] >= 0 else cout
            tgt[f["category"]] = round(tgt.get(f["category"], 0) + abs(float(f["amount"])), 2)
        net = round(sum(cin.values()) - sum(cout.values()), 2)
        open_ = bal
        bal = round(bal + net, 2)
        out.append({"week": k + 1, "from": ws, "to": we, "opening": round(open_, 2), "in": cin, "out": cout, "total_in": round(sum(cin.values()), 2),
                    "total_out": round(sum(cout.values()), 2), "net": net, "closing": bal, "below_minimum": bal < minimum,
                    "items": sorted(({"date": f["date"], "label": f["label"], "amount": round(float(f["amount"]), 2), "category": f["category"]}
                                     for f in wk if abs(float(f["amount"])) >= 0.01 and f.get("source") != "collections_daily"),
                                    key=lambda x: (x["date"], x["amount"]))[:60]})
    low = min(out, key=lambda w: w["closing"])
    return {"opening": float(opening), "weeks": out, "lowest": {"week": low["week"], "from": low["from"], "closing": low["closing"]},
            "minimum": minimum, "below_minimum": [w["week"] for w in out if w["below_minimum"]], "collections_pct": collections_pct,
            "categories": CATEGORIES, "sources": {k: v[0] for k, v in SOURCES.items()},
            "errors": [f["label"] for f in flows if f.get("error")]}
