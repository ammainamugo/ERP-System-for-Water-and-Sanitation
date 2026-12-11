"""How assets come into the register.

  from purchase orders / journals   a debit that another module (payables' goods received, a manual journal …) put on an asset
                                    class's cost account or on capital work in progress waits here until it is capitalised: into
                                    one asset, several identical ones (quantity), or the components of a larger work. A line on
                                    the class's own cost account needs no posting (it is already there); a line on work in progress
                                    or on another class moves: Dr the class's cost account, Cr where it was. A line is never
                                    capitalised twice.
  from projects                     capital work in progress is kept by project (the project dimension); when a work is finished
                                    its cost — all or part — is capitalised the same way, usually into components
                                    (componentisation: the civil works, the pumps, the electrics, the pipework, each with its own life).
  opening register                  the register the utility already keeps (cost and accumulated depreciation at the take-on date),
                                    from a spreadsheet: Dr cost, Cr accumulated depreciation, Cr the take-on account.
"""
from __future__ import annotations

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

from .. import db
from ..gl import coa
from ..gl import posting as P
from . import common as C
from . import register as RG


def _accounts() -> dict:
    """{cost account: [class codes]} plus work in progress."""
    out = defaultdict(list)
    for c in RG.classes():
        out[c["cost_account"]].append(c["code"])
    return out


def waiting(q: str = "") -> list[dict]:
    """Debits on asset accounts not yet in the register (other than work in progress, which waits by project)."""
    acc = _accounts()
    done = {(r["posting_id"], r["line"]) for r in db.fetch_all("SELECT posting_id, line FROM fa_capitalised")}
    rows = [r for r in P.debit_lines(list(acc), exclude_sources=(C.SOURCE,)) if (r["posting_id"], r["line"]) not in done]
    for r in rows:
        r["classes"] = acc.get(r["account_no"], [])
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in " ".join(str(r.get(k) or "") for k in ("source_id", "memo", "description", "account_no")).lower()]
    return rows


def projects() -> list[dict]:
    """Capital work in progress by project: what the ledger holds, what has been capitalised from it."""
    cw = C.setting("cwip_account")
    bal = P.account_balances([cw], by_dim="project")
    rows = [{"project": k[1] or "", "balance": v} for k, v in bal.items() if v]
    names = {v["code"]: v["name"] for dm in coa.dimensions() if dm["code"] == "project" for v in dm["values"]}
    capd = {r["project"]: r["n"] for r in db.fetch_all("SELECT project, count(*) n FROM fa_assets WHERE source='PROJECT' GROUP BY 1")}
    for r in rows:
        r["name"] = names.get(r["project"], "")
        r["assets"] = capd.get(r["project"], 0)
    return sorted(rows, key=lambda r: r["project"])


def _split(total: Decimal, n: int) -> list[Decimal]:
    each = C.d(total / n)
    out = [each] * (n - 1)
    return out + [total - sum(out, Decimal(0))]


def capitalise(body: dict, by) -> dict:
    """body: lines [{posting_id, line}] or project + amount; class_code, name, quantity, components [{name, class_code, amount,
    life_months}], in_service_on, location_code, custodian, department, scheme, zone, serial_nos, description."""
    by = C.user(by)
    acc = _accounts()
    cw = C.setting("cwip_account")
    sources: list[dict] = []
    if body.get("project") is not None:
        proj = str(body["project"])
        bal = P.account_balances([cw], by_dim="project").get((cw, proj or None), Decimal(0))
        amt = C.d(body.get("amount") or bal)
        if amt <= 0 or amt > bal:
            raise HTTPException(400, f"Project {proj} has KES {bal:,.2f} in work in progress: capitalise up to that")
        sources = [{"account_no": cw, "amount": amt, "project": proj or None, "key": None}]
        origin, ref = "PROJECT", proj or "work in progress"
    else:
        want = {(int(x["posting_id"]), int(x["line"])) for x in body.get("lines") or []}
        if not want:
            raise HTTPException(400, "Choose the ledger line(s) to capitalise, or a project")
        found = {(r["posting_id"], r["line"]): r for r in waiting()}
        miss = want - set(found)
        if miss:
            raise HTTPException(409, f"Line(s) {', '.join(f'{p}/{l}' for p, l in sorted(miss))} are not waiting (already capitalised, reversed or not on an asset account)")
        sources = [{**found[k], "key": k} for k in sorted(want)]
        origin = "ADDITION"
        ref = ", ".join(sorted({s["source_id"] for s in sources}))[:200]
    total = sum((C.d(s["amount"]) for s in sources), Decimal(0))
    comps = body.get("components") or []
    qty = int(body.get("quantity") or 1)
    if comps and qty != 1:
        raise HTTPException(400, "Components or a quantity, not both")
    if qty < 1 or qty > 500:
        raise HTTPException(400, "Quantity 1–500")
    if comps:
        parts = [{"name": x.get("name"), "class_code": x.get("class_code"), "amount": C.d(x.get("amount")), "life_months": x.get("life_months"),
                  "serial_no": x.get("serial_no")} for x in comps]
        if any(p["amount"] <= 0 for p in parts):
            raise HTTPException(400, "Every component needs an amount")
        if sum((p["amount"] for p in parts), Decimal(0)) != total:
            raise HTTPException(400, f"The components add up to {sum((p['amount'] for p in parts), Decimal(0)):,.2f}; the cost is {total:,.2f}")
    else:
        serials = body.get("serial_nos") or []
        parts = [{"name": body.get("name") if qty == 1 else f"{body.get('name')} ({i + 1} of {qty})", "class_code": body.get("class_code"), "amount": a,
                  "life_months": body.get("life_months"), "serial_no": serials[i] if i < len(serials) else (body.get("serial_no") if qty == 1 else None)}
                 for i, a in enumerate(_split(total, qty))]
    for p in parts:
        c = RG.cls(p["class_code"] or "")
        p["cls"] = c
        if c["threshold"] and p["amount"] < C.d(c["threshold"]) and not body.get("below_threshold_ok"):
            raise HTTPException(400, f"{p['name']}: KES {p['amount']:,.2f} is below the {c['name']} threshold ({c['threshold']:,.0f}): expense it, or confirm")
    on = C.as_date(body.get("in_service_on"), date.today())
    place = {k: body.get(k) for k in ("location_code", "custodian", "department", "scheme", "zone", "fund", "latitude", "longitude",
                                       "gis_layer", "gis_feature_id", "supplier", "make_model", "description")}
    if body.get("project"):
        place["project"] = body["project"]
    elif len({s.get("project") for s in sources}) == 1:
        place["project"] = sources[0].get("project")
    for k in ("department", "scheme", "zone", "fund"):
        if not place.get(k) and len({s.get(k) for s in sources}) == 1:
            place[k] = sources[0].get(k)
    acq = min([s.get("posting_date") or on for s in sources] + [on])         # bought before it came into use, or put to use before it was invoiced
    # the ledger: move what is not already on the right cost account
    moves = defaultdict(lambda: Decimal(0))
    src_left = [(s["account_no"], C.d(s["amount"]), s.get("project")) for s in sources]
    for p in parts:
        need, tgt = p["amount"], p["cls"]["cost_account"]
        for i, (a, left, pr) in enumerate(src_left):
            if need <= 0:
                break
            take = min(left, need)
            if take <= 0:
                continue
            if a != tgt:
                moves[(tgt, a, pr)] += take
            src_left[i] = (a, left - take, pr)
            need -= take
    cap_no = C.number("CAP")
    posting = None
    if moves:
        gl = []
        for (tgt, src, pr), v in sorted(moves.items(), key=str):
            gl.append({"account_no": tgt, "debit": v, "credit": 0, "project": pr, "memo": f"{cap_no} capitalised"})
            gl.append({"account_no": src, "debit": 0, "credit": v, "project": pr, "memo": f"{cap_no} from {'work in progress' if src == cw else src}"})
        posting = P.post_event(C.SOURCE, cap_no, 1, "FA_CAPITALISE", on, gl, by, description=f"Capitalised: {body.get('name') or parts[0]['name']} ({ref})"[:300],
                               posting_date=on)["id"]
    made = []
    with db.connect() as c:
        parent = None
        if comps:
            parent = RG.create(c, {**place, "class_code": parts[0]["class_code"], "name": body.get("name") or "Work", "acquired_on": acq, "in_service_on": on},
                               by, "GROUP", ref, is_group=True)
            made.append(parent)
        for p in parts:
            a = RG.create(c, {**place, "class_code": p["class_code"], "name": p["name"], "life_months": p["life_months"], "serial_no": p["serial_no"],
                              "acquired_on": acq, "in_service_on": on}, by, origin, ref, parent_id=parent["id"] if parent else None, cost=p["amount"])
            RG.event(c, a["id"], "ACQUIRE", on, by, cost=p["amount"], detail={"capitalisation": cap_no, "from": ref}, posting_id=posting)
            made.append(a)
        ids = [m["id"] for m in made]
        for s in sources:
            if s["key"]:
                c.execute("INSERT INTO fa_capitalised (posting_id, line, amount, asset_ids, created_by) VALUES (%s,%s,%s,%s,%s)",
                          (s["key"][0], s["key"][1], C.d(s["amount"]), ids, by))
    return {"capitalisation": cap_no, "posting_id": posting, "total": total, "assets": [RG.get(m["id"]) for m in made]}


def add_component(parent_ref, body: dict, by) -> dict:
    """A component replaced or added to a work later (a new pump in an old pump house): capitalised from waiting lines into the group."""
    p = RG.get(parent_ref)
    if not p["is_group"]:
        raise HTTPException(409, f"{p['asset_no']} is not made of components")
    out = capitalise({**body, "components": None, "quantity": 1}, by)
    db.execute("UPDATE fa_assets SET parent_id=%s WHERE id=%s", (p["id"], out["assets"][0]["id"]))
    return out


# ------------------------------------------------------------------------------------------------ opening register
COLUMNS = {"asset no": "asset_no", "asset number": "asset_no", "tag": "asset_no", "name": "name", "description": "name", "class": "class_code",
           "class code": "class_code", "category": "class_code", "acquired": "acquired_on", "acquisition date": "acquired_on", "date acquired": "acquired_on",
           "in service": "in_service_on", "in use from": "in_service_on", "cost": "cost", "accumulated depreciation": "accdep", "acc dep": "accdep",
           "location": "location_code", "serial": "serial_no", "serial no": "serial_no", "department": "department", "scheme": "scheme", "zone": "zone",
           "custodian": "custodian", "latitude": "latitude", "longitude": "longitude", "gis layer": "gis_layer", "gis id": "gis_feature_id",
           "gis feature id": "gis_feature_id", "life months": "life_months", "useful life (months)": "life_months", "residual": "residual",
           "make": "make_model", "model": "make_model", "make / model": "make_model", "supplier": "supplier"}


def _rows(content: bytes, filename: str | None) -> list[dict]:
    import csv
    import openpyxl
    if content[:2] == b"PK":
        ws = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
        raw = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        raw = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    hi = next((i for i, r in enumerate(raw[:10]) if any(str(c or "").strip().lower() in ("cost", "name") for c in r)), None)
    if hi is None:
        raise HTTPException(400, "No header row with Name and Cost in the first 10 rows (download the template)")
    head = [COLUMNS.get(str(c or "").strip().lower()) for c in raw[hi]]
    if "cost" not in head or "class_code" not in head:
        raise HTTPException(400, "The sheet needs Name, Class and Cost columns")
    out = []
    for n, r in enumerate(raw[hi + 1:], hi + 2):
        rec = {k: r[i] for i, k in enumerate(head) if k and i < len(r) and r[i] not in (None, "")}
        if rec:
            rec["_row"] = n
            out.append(rec)
    return out


def take_on(content: bytes, filename: str | None, as_at, by, commit: bool = False) -> dict:
    """The opening register: checked first (commit=False shows what would be loaded and every problem), then posted as one journal."""
    by = C.user(by)
    as_at = C.as_date(as_at)
    if not as_at:
        raise HTTPException(400, "The take-on date (the end of a month)")
    rows = _rows(content, filename)
    cls = {c["code"]: c for c in RG.classes()}
    locs = {r["code"] for r in RG.locations()}
    names = {c["name"].lower(): c["code"] for c in cls.values()}
    ok, errors = [], []
    seen = set()
    for r in rows:
        e = []
        code = str(r.get("class_code") or "").strip()
        code = code.upper() if code.upper() in cls else names.get(code.lower(), "")
        if not code:
            e.append(f"class {r.get('class_code')!r} unknown")
        try:
            cost = C.d(str(r.get("cost")).replace(",", ""))
            accdep = C.d(str(r.get("accdep") or 0).replace(",", ""))
        except Exception:  # noqa: BLE001
            cost, accdep = Decimal(0), Decimal(0)
            e.append("cost / accumulated depreciation not numbers")
        if cost <= 0:
            e.append("no cost")
        if accdep < 0 or accdep > cost:
            e.append("accumulated depreciation must be between 0 and the cost")
        try:
            acq = C.as_date(r["acquired_on"]) if not hasattr(r.get("acquired_on"), "date") else r["acquired_on"].date()
        except (KeyError, ValueError):
            acq = None
        if not acq or acq > as_at:
            e.append("acquisition date missing or after the take-on date")
        ins = r.get("in_service_on")
        ins = (ins.date() if hasattr(ins, "date") else C.as_date(ins)) if ins else acq
        loc = str(r.get("location_code") or "").strip().upper() or None
        if loc and loc not in locs:
            e.append(f"location {loc} unknown")
        no = str(r.get("asset_no") or "").strip().upper() or None
        if no and (no in seen or db.fetch_one("SELECT 1 FROM fa_assets WHERE upper(asset_no)=%s", (no,))):
            e.append(f"asset number {no} used twice")
        seen.add(no)
        if e:
            errors.append(f"row {r['_row']}: " + "; ".join(e))
            continue
        ok.append({**{k: r[k] for k in r if k not in ("_row", "cost", "accdep")}, "class_code": code, "asset_no": no, "acquired_on": acq,
                   "in_service_on": ins, "location_code": loc, "cost": cost, "accdep": accdep, "name": str(r.get("name") or "").strip() or code.title()})
    by_cls = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for x in ok:
        by_cls[x["class_code"]][0] += x["cost"]
        by_cls[x["class_code"]][1] += x["accdep"]
    out = {"rows": len(rows), "ok": len(ok), "errors": errors, "by_class": [{"class_code": k, "cost": v[0], "accdep": v[1], "carrying": v[0] - v[1]} for k, v in by_cls.items()],
           "cost": sum((x["cost"] for x in ok), Decimal(0)), "accdep": sum((x["accdep"] for x in ok), Decimal(0)), "committed": False}
    if not commit:
        return out
    if errors:
        raise HTTPException(400, f"{len(errors)} row(s) have problems: fix them first")
    if not ok:
        raise HTTPException(400, "Nothing to load")
    ref = C.number("TAKEON")
    dr, cr = defaultdict(lambda: Decimal(0)), defaultdict(lambda: Decimal(0))
    for x in ok:
        c = cls[x["class_code"]]
        dr[c["cost_account"]] += x["cost"]
        cr[c["accdep_account"]] += x["accdep"]
    net = sum(dr.values(), Decimal(0)) - sum(cr.values(), Decimal(0))
    gl = [{"account_no": k, "debit": v, "credit": 0, "memo": f"{ref} cost"} for k, v in dr.items()]
    gl += [{"account_no": k, "debit": 0, "credit": v, "memo": f"{ref} accumulated depreciation"} for k, v in cr.items() if v]
    gl.append({"account_no": C.setting("takeon_account"), "debit": 0, "credit": net, "memo": f"{ref} carrying amount"})
    pid = P.post_event(C.SOURCE, ref, 1, "FA_TAKEON", as_at, gl, by, description=f"Fixed asset register take-on at {as_at} ({len(ok)} assets)", posting_date=as_at)["id"]
    with db.connect() as conn:
        for x in ok:
            c = cls[x["class_code"]]
            a = RG.create(conn, x, by, "OPENING", ref, cost=x["cost"])
            start = x["in_service_on"]
            used = Decimal(0)
            if c["method"] == "SL" and start <= as_at:
                first = start.day == 1 or c["convention"] in ("FULL_MONTH",) or (c["convention"] == "HALF_MONTH" and start.day <= 15)
                used = Decimal(max(C.months_between(start, as_at) + (1 if first else 0), 0))
                if c["convention"] == "DAILY":
                    used = Decimal(C.months_between(start, as_at))
            RG.event(conn, a["id"], "OPENING", as_at, by, cost=x["cost"], accdep=x["accdep"], months=used, detail={"take_on": ref}, posting_id=pid)
    out.update({"committed": True, "reference": ref, "posting_id": pid})
    return out


def template() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Register"
    ws.append(["Asset no", "Name", "Class", "Acquired", "In service", "Cost", "Accumulated depreciation", "Location", "Serial", "Make / model",
               "Department", "Scheme", "Zone", "Custodian", "Latitude", "Longitude", "GIS layer", "GIS id", "Useful life (months)", "Residual"])
    ws.append(["", "Borehole pump 15 kW, Kabati", "PUMPS", "2019-07-15", "2019-08-01", 1450000, 420000, "", "GR-77812", "Grundfos SP 46-8",
               "WATER", "", "", "", -0.9512, 37.1301, "pumps", "PMP-0012", "", ""])
    ws2 = wb.create_sheet("Classes")
    ws2.append(["Code", "Name", "Method", "Life (months)", "Rate %", "Residual %"])
    for c in RG.classes(True):
        ws2.append([c["code"], c["name"], c["method"], c["life_months"], float(c["rate_pct"]) if c["rate_pct"] else None, float(c["residual_pct"])])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()
