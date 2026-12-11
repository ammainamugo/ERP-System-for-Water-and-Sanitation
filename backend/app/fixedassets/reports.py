"""Reports: the register at any date, the movement schedule for the financial statements (the property, plant and equipment note:
opening, additions, revaluations, impairment, depreciation, disposals, closing, by category), and the tie-out of the register to
the ledger, account by account — with every difference explained (debits on an asset account not yet capitalised)."""
from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .. import db
from ..gl import coa
from ..gl import posting as P
from . import capitalise as CAP
from . import common as C
from . import register as RG


def summary(as_at: date | None = None) -> dict:
    rows = RG.listing(status="", as_at=as_at)
    live = [r for r in rows if r["status"] == "ACTIVE" or r["cost"]]
    by = defaultdict(lambda: {"assets": 0, "cost": Decimal(0), "accdep": Decimal(0), "impairment": Decimal(0), "carrying": Decimal(0)})
    for r in live:
        if r["status"] != "ACTIVE":
            continue
        b = by[r["category"]]
        b["assets"] += 1
        for k in ("cost", "accdep", "impairment", "carrying"):
            b[k] += r[k]
    cats = [{"category": k, **v} for k, v in sorted(by.items())]
    tot = {k: sum((c[k] for c in cats), Decimal(0)) for k in ("cost", "accdep", "impairment", "carrying")}
    tot["assets"] = sum(c["assets"] for c in cats)
    return {"as_at": as_at or date.today(), "categories": cats, "total": tot}


def movement(d0: date, d1: date) -> dict:
    """The PPE note between two dates, by category."""
    open_v = RG.values(None, d0 - timedelta(days=1))
    close_v = RG.values(None, d1)
    cat = {r["id"]: r["category"] for r in db.fetch_all("SELECT a.id, c.category FROM fa_assets a JOIN fa_classes c ON c.code=a.class_code")}
    ev = db.fetch_all("""SELECT asset_id, kind, sum(cost) cost, sum(accdep) accdep, sum(impairment) impairment, sum(reserve) reserve FROM fa_events
                         WHERE status='POSTED' AND event_date BETWEEN %s AND %s GROUP BY 1, 2""", (d0, d1))
    keys = ("opening", "additions", "revaluation", "impairment", "depreciation", "disposals", "closing")
    cost = defaultdict(lambda: {k: Decimal(0) for k in keys})
    acc = defaultdict(lambda: {k: Decimal(0) for k in keys})
    for i, v in open_v.items():
        cost[cat[i]]["opening"] += v["cost"]
        acc[cat[i]]["opening"] += v["accdep"] + v["impairment"]
    for i, v in close_v.items():
        cost[cat[i]]["closing"] += v["cost"]
        acc[cat[i]]["closing"] += v["accdep"] + v["impairment"]
    where = {"OPENING": "additions", "ACQUIRE": "additions", "REVALUE": "revaluation", "IMPAIR": "impairment", "IMPAIR_REVERSE": "impairment",
             "DEPRECIATE": "depreciation", "DISPOSE": "disposals", "TRANSFER": None, "RECLASS": "additions"}
    for e in ev:
        k = where.get(e["kind"])
        if not k:
            continue
        g = cat[e["asset_id"]]
        cost[g][k] += C.d(e["cost"])
        acc[g][k] += C.d(e["accdep"]) + C.d(e["impairment"])
    cats = sorted(set(cost) | set(acc))
    rows = [{"category": g, "cost": cost[g], "accumulated": acc[g], "carrying_open": cost[g]["opening"] - acc[g]["opening"],
             "carrying_close": cost[g]["closing"] - acc[g]["closing"]} for g in cats]
    tot = {"cost": {k: sum((r["cost"][k] for r in rows), Decimal(0)) for k in keys}, "accumulated": {k: sum((r["accumulated"][k] for r in rows), Decimal(0)) for k in keys}}
    tot["carrying_open"] = tot["cost"]["opening"] - tot["accumulated"]["opening"]
    tot["carrying_close"] = tot["cost"]["closing"] - tot["accumulated"]["closing"]
    for r in rows + [tot]:
        r["check"] = all(r[s]["opening"] + sum(r[s][k] for k in keys[1:-1]) == r[s]["closing"] for s in ("cost", "accumulated"))
    return {"from": d0, "to": d1, "keys": keys, "categories": rows, "total": tot}


def tie_out(as_at: date | None = None) -> dict:
    """Register = ledger, account by account."""
    classes = RG.classes()
    cost_acc = {c["code"]: c["cost_account"] for c in classes}
    dep_acc = {c["code"]: c["accdep_account"] for c in classes}
    reg_cost, reg_dep = defaultdict(lambda: Decimal(0)), defaultdict(lambda: Decimal(0))
    cls_of = {r["id"]: r["class_code"] for r in db.fetch_all("SELECT id, class_code FROM fa_assets")}
    vals = RG.values(None, as_at)
    reserve = Decimal(0)
    for i, v in vals.items():
        reg_cost[cost_acc[cls_of[i]]] += v["cost"]
        reg_dep[dep_acc[cls_of[i]]] += v["accdep"] + v["impairment"]
        reserve += v["reserve"]
    waiting = defaultdict(lambda: Decimal(0))
    for w in CAP.waiting():
        if not as_at or w["posting_date"] <= as_at:
            waiting[w["account_no"]] += C.d(w["amount"])
    accounts = sorted(set(cost_acc.values()) | set(dep_acc.values()))
    resv = C.setting("reserve_account")
    gl = P.account_balances(accounts + [resv, C.setting("cwip_account")], as_at)
    names = {a: coa.account(a)["name"] for a in accounts + [resv]}
    rows = []
    for a in accounts:
        is_cost = a in set(cost_acc.values())
        reg = reg_cost[a] if is_cost else reg_dep[a]
        led = gl.get(a, Decimal(0)) if is_cost else -gl.get(a, Decimal(0))
        w = waiting[a] if is_cost else Decimal(0)
        rows.append({"account_no": a, "name": names.get(a, ""), "kind": "cost" if is_cost else "accumulated depreciation", "register": reg, "ledger": led,
                     "waiting": w, "difference": led - reg - w})
    rows.append({"account_no": resv, "name": names.get(resv, ""), "kind": "revaluation reserve", "register": reserve, "ledger": -gl.get(resv, Decimal(0)),
                 "waiting": Decimal(0), "difference": -gl.get(resv, Decimal(0)) - reserve})
    reg_total = sum((r["register"] if r["kind"] == "cost" else -r["register"] for r in rows if r["kind"] != "revaluation reserve"), Decimal(0))
    led_total = sum((r["ledger"] if r["kind"] == "cost" else -r["ledger"] for r in rows if r["kind"] != "revaluation reserve"), Decimal(0))
    return {"as_at": as_at or date.today(), "rows": rows, "register_carrying": reg_total, "ledger_carrying": led_total,
            "waiting": sum(waiting.values(), Decimal(0)), "cwip": gl.get(C.setting("cwip_account"), Decimal(0)),
            "agrees": all(r["difference"] == 0 for r in rows), "projects": CAP.projects()}


def register_xlsx(as_at: date | None = None) -> bytes:
    import xlsxwriter
    rows = RG.listing(status="", as_at=as_at)
    b = io.BytesIO()
    wb = xlsxwriter.Workbook(b, {"in_memory": True})
    ws = wb.add_worksheet("Register")
    bold = wb.add_format({"bold": True, "bg_color": "#E8EEF4", "border": 1})
    money = wb.add_format({"num_format": "#,##0.00"})
    dt = wb.add_format({"num_format": "yyyy-mm-dd"})
    head = ["Asset no", "Name", "Class", "Category", "Location", "Custodian", "Department", "Serial", "Acquired", "In service", "Status", "Cost",
            "Accumulated depreciation", "Impairment", "Carrying amount", "Age", "GIS id", "Latitude", "Longitude", "Last seen", "Condition", "Component of"]
    ws.write_row(0, 0, head, bold)
    for i, r in enumerate(rows, 1):
        vals = [r["asset_no"], r["name"], r["class_code"], r["category"], r["location_name"] or r["location_code"], r["custodian"], r["department"],
                r["serial_no"], r["acquired_on"], r["in_service_on"], r["status"], float(r["cost"]), float(r["accdep"]), float(r["impairment"]),
                float(r["carrying"]), r["age"], r["gis_feature_id"], float(r["latitude"]) if r["latitude"] is not None else None,
                float(r["longitude"]) if r["longitude"] is not None else None, str(r["last_seen_at"] or "")[:16], r["condition"], r["parent_no"]]
        for j, v in enumerate(vals):
            if v is None:
                continue
            if isinstance(v, date):
                ws.write_datetime(i, j, __import__("datetime").datetime(v.year, v.month, v.day), dt)
            elif isinstance(v, float) and 11 <= j <= 14:
                ws.write_number(i, j, v, money)
            else:
                ws.write(i, j, v)
    ws.freeze_panes(1, 2)
    ws.autofilter(0, 0, len(rows), len(head) - 1)
    ws.set_column(0, 0, 11)
    ws.set_column(1, 1, 36)
    ws.set_column(11, 14, 16)
    m = movement(date((as_at or date.today()).year - (1 if (as_at or date.today()).month < 7 else 0), 7, 1), as_at or date.today())
    ws2 = wb.add_worksheet("Movement")
    ws2.write_row(0, 0, ["Category", "Line"] + [k.title() for k in m["keys"]], bold)
    i = 1
    for r in m["categories"] + [{**m["total"], "category": "Total"}]:
        for line in ("cost", "accumulated"):
            ws2.write_row(i, 0, [r["category"], "Cost" if line == "cost" else "Accumulated depreciation and impairment"] + [float(r[line][k]) for k in m["keys"]])
            i += 1
    ws2.set_column(0, 1, 30)
    ws2.set_column(2, 9, 16, money)
    wb.close()
    return b.getvalue()
