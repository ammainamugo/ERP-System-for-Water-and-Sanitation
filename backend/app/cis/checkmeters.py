"""Check meters (v4.12): a check (or master) meter measures what flows to a group of sub-meters. Its consumption is compared
with the sum of its sub-meters each month; a difference beyond the tolerance (default 10 %) is a leak, an unmetered draw
or a faulty meter to look at. Sub-meters are linked through cis_accounts.parent_acc; suggestions come from the same plot,
the same name and the same route."""
import re
from datetime import date

from fastapi import HTTPException

from .. import db
from .common import audit, need_user, plain, rules

STOP = {"LTD", "LIMITED", "THE", "AND", "OF", "CO", "COMPANY", "MR", "MRS", "MS", "DR", "ESTATE", "HOUSE", "PLOT", "METER", "CHECK",
        "MASTER", "BLOCK", "APARTMENTS", "APARTMENT", "FLATS", "NAIVASHA", "WATER", "MAIN", "TANK"}


def _words(name: str | None) -> list[str]:
    return [w for w in re.findall(r"[A-Z0-9]+", (name or "").upper()) if len(w) >= 4 and w not in STOP]


def _volumes(period: date, accs: list[str]) -> dict:
    """acc_no -> m³ this month: the reading taken here (billed volume, else consumption), else the posted listing."""
    out = {}
    if not accs:
        return out
    for r in db.fetch_all("""SELECT acc_no, consp FROM billing_listing WHERE period=%s AND stage='POSTED' AND acc_no = ANY(%s)""", (period, accs)):
        out[r["acc_no"]] = float(r["consp"]) if r["consp"] is not None else None
    for r in db.fetch_all("""SELECT DISTINCT ON (acc_no) acc_no, coalesce(billed_m3, consumption) m3 FROM cis_readings
                             WHERE period=%s AND acc_no = ANY(%s) AND status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY acc_no, id DESC""",
                          (period, accs)):
        if r["m3"] is not None:
            out[r["acc_no"]] = float(r["m3"])
    return out


def overview(period: date) -> dict:
    tol = float(rules().get("check_meter_tolerance_pct", 10))
    checks = db.fetch_all("""SELECT acc_no, name, meter_no, meter_role, status, zone, route, plot_no FROM cis_accounts
                             WHERE meter_role IN ('CHECK','MASTER') OR status='CHECK METER' ORDER BY zone, name""")
    subs = db.fetch_all("SELECT acc_no, name, parent_acc, status, meter_no FROM cis_accounts WHERE parent_acc = ANY(%s) ORDER BY acc_no",
                        ([c["acc_no"] for c in checks],))
    vol = _volumes(period, [c["acc_no"] for c in checks] + [s["acc_no"] for s in subs])
    rows = []
    for c in checks:
        mine = [s for s in subs if s["parent_acc"] == c["acc_no"]]
        main = vol.get(c["acc_no"])
        known = [vol.get(s["acc_no"]) for s in mine if vol.get(s["acc_no"]) is not None]
        total = round(sum(known), 2) if known else None
        var = round((main - total) * 100 / main, 1) if main and total is not None else None
        rows.append({**c, "m3": main, "subs": [{**s, "m3": vol.get(s["acc_no"])} for s in mine], "sub_count": len(mine),
                     "sub_m3": total, "sub_missing": len(mine) - len(known), "difference_m3": None if main is None or total is None else round(main - total, 2),
                     "variance_pct": var, "breach": var is not None and abs(var) > tol})
    return {"period": period.isoformat(), "tolerance_pct": tol, "rows": plain(rows),
            "unmapped": sum(1 for r in rows if not r["sub_count"]), "breaches": sum(1 for r in rows if r["breach"])}


def suggest(acc_no: str) -> dict:
    """Accounts that look like sub-meters of this check meter: same plot, same name words, same route."""
    c = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not c:
        raise HTTPException(404, f"Account {acc_no} not found")
    words = _words(c["name"])
    plot = (c.get("plot_no") or "").strip()
    conds, args = [], []
    if plot:
        conds.append("upper(trim(coalesce(plot_no,''))) = upper(%s)"); args.append(plot)
    for w in words[:4]:
        conds.append("upper(name) LIKE %s"); args.append(f"%{w}%")
    if not conds:
        return {"check": plain(c), "suggestions": []}
    rows = db.fetch_all(f"""SELECT acc_no, name, plot_no, zone, route, status, meter_no, parent_acc FROM cis_accounts
                            WHERE acc_no <> %s AND meter_role = 'NORMAL' AND ({' OR '.join(conds)}) LIMIT 300""", [acc_no, *args])
    out = []
    for r in rows:
        why, score = [], 0
        if plot and (r["plot_no"] or "").strip().upper() == plot.upper():
            why.append("same plot"); score += 3
        common = set(_words(r["name"])) & set(words)
        if common:
            why.append("name: " + ", ".join(sorted(common))); score += 2 * len(common)
        if r["route"] and r["route"] == c["route"]:
            why.append("same route"); score += 1
        if r["zone"] and r["zone"] == c["zone"]:
            score += 1
        out.append({**r, "why": "; ".join(why), "score": score, "linked": r["parent_acc"] == acc_no})
    out.sort(key=lambda x: (-x["score"], x["acc_no"]))
    return {"check": plain(c), "suggestions": plain(out[:60])}


def link(check_acc: str, body: dict, by: str | None) -> dict:
    """Set (add) or clear (remove) the sub-meters of a check meter."""
    by = need_user(by)
    c = db.fetch_one("SELECT acc_no, meter_role, status FROM cis_accounts WHERE acc_no=%s", (check_acc,))
    if not c:
        raise HTTPException(404, f"Account {check_acc} not found")
    if c["meter_role"] not in ("CHECK", "MASTER") and c["status"] != "CHECK METER":
        raise HTTPException(400, f"{check_acc} is not a check or master meter (Accounts → meter role)")
    add = [str(a).strip() for a in body.get("add") or [] if str(a).strip() and str(a).strip() != check_acc]
    rem = [str(a).strip() for a in body.get("remove") or [] if str(a).strip()]
    if add:
        found = {r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_accounts WHERE acc_no = ANY(%s)", (add,))}
        missing = [a for a in add if a not in found]
        if missing:
            raise HTTPException(404, "No such account: " + ", ".join(missing))
    with db.connect() as conn:
        if add:
            conn.execute("UPDATE cis_accounts SET parent_acc=%s WHERE acc_no = ANY(%s)", (check_acc, add))
        if rem:
            conn.execute("UPDATE cis_accounts SET parent_acc=NULL WHERE acc_no = ANY(%s) AND parent_acc=%s", (rem, check_acc))
        audit("account", check_acc, "CHECK_METER_LINK", {"add": add, "remove": rem}, by, conn)
    return {"ok": True, "added": len(add), "removed": len(rem)}
