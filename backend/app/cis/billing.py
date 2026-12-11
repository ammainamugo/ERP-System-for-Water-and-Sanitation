"""Billing cycle, invoices and cancellations.

Monthly cycle: READING (readings come in and are validated) -> DRAFT (bills computed for every billable account
from its accepted reading or estimate, with the billing calculator's rules and the tariff in force) -> BILLED
(a second person approves; numbered invoices are issued and the month becomes part of each account's history).

Invoices: periodic (water, sewer, sanitation levy, meter rent; series BILL, or SW for sewer-only accounts) and
manual invoices for the other bill types (series INV), for one account, many accounts or a non-customer.
Cancellation is requested with a reason and approved by a different person; a credit note number is issued.
Every step is in the audit trail.
"""
import io
import json
import re
from datetime import date

import pandas as pd
from fastapi import HTTPException

from .. import config, db, refdata, tariff_store
from ..engine import rules as E
from .common import audit, need_user, plain, rules, trail
from .readings import _history, estimate

PERIODIC = [("WATER", "Water Bill"), ("SEWER", "Sewer Bill"), ("LEVY", "Sanitation Levy"), ("METER_RENT", "Meter Rent")]


# ------------------------------------------------------------------ number series


def next_number(conn, prefix: str) -> str:
    """Next document number of a series (BILL, SW, INV, CN, DN — each its own gapless sequence since v4.1), taken inside the
    posting transaction."""
    from .series import take
    return take(conn, prefix)


def series_info():
    from .series import current
    s = current()
    return {"series": s, "examples": [f"{v['prefix']}{int(v['next']):0{int(v.get('width', 8))}d}" for v in s.values()],
            "next_document": s["BILL"]["next"], "next_credit_note": s["CN"]["next"]}


# ------------------------------------------------------------------ bill types (manual invoices)
def seed_bill_types():
    if db.fetch_one("SELECT 1 FROM cis_bill_types LIMIT 1"):
        return
    for code, name in PERIODIC:
        db.execute("INSERT INTO cis_bill_types (code, name, series, periodic) VALUES (%s,%s,'BILL',TRUE) ON CONFLICT DO NOTHING",
                   (code, name))
    rows = db.fetch_all("""SELECT trim(bill_type) bt, percentile_cont(0.5) WITHIN GROUP (ORDER BY amount) m, count(*) n FROM sales
                           WHERE period >= (SELECT max(period) FROM sales) - interval '12 months' AND amount > 0
                             AND lower(trim(bill_type)) NOT IN ('water bill', 'sewer bill', 'sanitation levy', 'meter rent')
                           GROUP BY 1 ORDER BY 3 DESC""")
    for r in rows:
        code = re.sub(r"[^A-Z0-9]+", "_", r["bt"].upper()).strip("_")[:40]
        db.execute("INSERT INTO cis_bill_types (code, name, series, default_amount) VALUES (%s,%s,'INV',%s) ON CONFLICT DO NOTHING",
                   (code, r["bt"], round(float(r["m"]), 2)))


def bill_types():
    seed_bill_types()
    return plain(db.fetch_all("SELECT * FROM cis_bill_types ORDER BY periodic DESC, name"))


def bill_types_full():
    from .charges import bill_types as bt
    return bt()


def save_bill_type(body: dict, by: str | None):
    by = need_user(by)
    code = re.sub(r"[^A-Z0-9]+", "_", str(body.get("code") or body["name"]).upper()).strip("_")[:40]
    db.execute("""INSERT INTO cis_bill_types (code, name, series, default_amount, active) VALUES (%s,%s,'INV',%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, default_amount=EXCLUDED.default_amount, active=EXCLUDED.active""",
               (code, body["name"], body.get("default_amount"), body.get("active", True)))
    audit("settings", f"bill_type:{code}", "SAVE", body, by)
    return {"code": code}


# ------------------------------------------------------------------ drafts
def _engine_inputs(period, hist):
    sewer = db.fetch_all("SELECT acc_no, billing_method FROM sewer_billing_method")
    l6, l3, lt = {}, {}, {}
    for acc, hs in hist.items():
        act = [h for h in hs if h["kind"] == "ACTUAL" and h["consumption"] is not None]
        if act:
            last6 = [float(h["consumption"]) for h in act[-6:]]
            l6[acc] = sum(last6) / len(last6)
            last3 = [float(h["consumption"]) for h in act[-3:]]
            l3[acc] = sum(last3) / len(last3)
            true = [float(h["cur_rdg"]) - float(h["prev_rdg"]) for h in act[-6:]
                    if h["cur_rdg"] is not None and h["prev_rdg"] is not None and float(h["cur_rdg"]) > float(h["prev_rdg"])]
            if true:
                lt[acc] = sum(true) / len(true)
    tariff, tmeta = tariff_store.for_period(period)
    return E.EngineInputs(billing_lookup={r["acc_no"]: (r["billing_method"] or "NAN").upper() for r in sewer},
                          history_lookup_6=l6, history_lookup_3=l3, history_lookup_6_true=lt, tariff=tariff), tmeta


def compute_drafts(period: date, by: str | None):
    by = need_user(by)
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    if not cyc:
        raise HTTPException(404, "No cycle for this month")
    if cyc["status"] == "BILLED":
        raise HTTPException(400, "This month is billed")
    # who is billed comes from Settings: statuses marked "billed", service types marked "billed by the billing run"
    accs = db.fetch_all("""SELECT * FROM cis_accounts WHERE status = ANY(%s) AND meter_role='NORMAL' AND service = ANY(%s)""",
                        (refdata.status_codes("billed"), refdata.service_codes("billing_run")))
    rdg = {r["acc_no"]: r for r in db.fetch_all("""SELECT DISTINCT ON (acc_no) * FROM cis_readings WHERE period=%s
                                                   AND status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY acc_no, id DESC""", (period,))}
    hist = _history([a["acc_no"] for a in accs], period)
    inp, tmeta = _engine_inputs(period, hist)
    from .recurring import for_billing
    recb = for_billing([a["acc_no"] for a in accs])
    r = rules()
    from .screening import settings as scr_settings
    sp = scr_settings()
    cdef = sp.get("category_default_m3") or {}
    from calendar import monthrange
    close = period.replace(day=monthrange(period.year, period.month)[1])
    rows, meta = [], {}
    for a in accs:
        x = rdg.get(a["acc_no"])
        h = hist.get(a["acc_no"], [])
        last = next((float(v["cur_rdg"]) for v in reversed(h) if v["cur_rdg"] is not None), float(a["last_reading"] or 0))
        policy, trueup = None, None
        installed = a.get("meter_installed_on") or a.get("opening_date")
        if x and x["status"] == "HELD":
            continue                     # held by an approver: not in this bill run
        if installed and (close - installed).days < int(sp.get("new_connection_days", 30)) and sp.get("new_connection_policy", "CARRY") == "CARRY" \
                and not any(v["kind"] == "ACTUAL" for v in h):
            continue                     # new connection: skipped and carried forward, so the first bill is on an actual reading
        if refdata.is_assessed(a["service"]) and not (x and x["status"] in ("OK", "ACCEPTED", "CORRECTED")):
            # sewer-only connections have no water meter: they carry the assessed volume (or houses) from month to month
            m3 = float(a["assessed_m3"]) if a.get("assessed_m3") is not None else \
                next((float(v["consumption"]) for v in reversed(h) if v["consumption"] is not None), 0.0)
            basis, prev, cur, reading, policy = "ASSESSED", last, last, "AVERAGE", "PER_HOUSE / METERED SOURCE"
        elif x and x["status"] in ("OK", "ACCEPTED", "CORRECTED") and x["billed_m3"] is not None:
            m3, basis = float(x["billed_m3"]), "ACTUAL"
            cur = float(x["cur_rdg"]) if x["cur_rdg"] is not None else last + m3
            # automatic true-up: volume since the last actual reading less what estimated bills already charged
            est_since = 0.0
            for v in reversed(h):
                if v["kind"] == "ESTIMATE":
                    est_since += float(v["consumption"] or 0)
                else:
                    break
            if est_since > 0:
                trueup = round(est_since, 3)
                m3 = round(m3 - est_since, 3)
                policy = "TRUE_UP" if m3 >= 0 else "TRUE_UP_CREDIT"
                m3 = max(m3, 0.0)
            prev, reading = cur - m3, "ACTUAL"
        elif x and x["status"] in ("ESTIMATE", "SERVICE") and x["billed_m3"] is not None:
            m3, basis, prev, cur, reading, policy = float(x["billed_m3"]), "ESTIMATE", last, last, "AVERAGE", "AVERAGE"
        else:
            m3 = estimate(h, r)
            policy = "AVERAGE"
            if not m3 and not any(v["kind"] == "ACTUAL" for v in h):
                cat = (a["category"] or "").upper()
                m3 = float(next((v for k, v in cdef.items() if k != "_default" and k.upper() in cat), cdef.get("_default", 0)) or 0)
                policy = "CATEGORY_DEFAULT"
                if installed and (close - installed).days < int(sp.get("new_connection_days", 30)):
                    m3, policy = round(m3 * max(0, (close - installed).days) / 30, 2), "NEW_PRORATED"
            basis = "UNDECIDED" if x and x["status"] in ("FLAGGED", "REREAD") else "NO_READING"
            prev, cur, reading = last, last, "AVERAGE"
        carry = float(a.get("carry_m3") or 0)
        if carry > 0 and basis != "ASSESSED":
            m3 += carry          # water used on a meter replaced this month (old meter's final reading)
            prev = cur - m3 if reading == "ACTUAL" else prev
        meta[a["acc_no"]] = (basis, x["id"] if x else None, m3, policy, trueup)
        rows.append({"ACCOUNT NO": a["acc_no"], "ACCOUNT STATUS": refdata.engine_status(a["status"]), "SERVICE": refdata.engine_service(a["service"]),
                     "CATEGORY": a["category"] or "", "PREVIOUS READING": prev, "CURRENT READING": cur, "CONSUMPTION": m3,
                     "NUMBER OF HOUSES": float(a["households"] or 0), "READING": reading, "EXEMPT TYPE": "",
                     "WATER BILL": 0, "SEWER BILL": 0, "SANITATION LEVY": 0, "OTHERS": 0,
                     "_RENT": 0.0 if recb.get(a["acc_no"], {}).get("rent_off") else float(a["meter_rent"] or 0)})
    df = E.run(pd.DataFrame(rows), inp) if rows else pd.DataFrame()
    with db.connect() as conn:
        conn.execute("DELETE FROM cis_bill_drafts WHERE period=%s", (period,))
        for rec in df.to_dict("records"):
            acc = rec["ACCOUNT NO"]
            basis, rid, m3, policy, trueup = meta[acc]
            w, s_, lv, rent = (round(float(rec["Computed Water Bill"]), 2), round(float(rec["Computed Sewer Bill"]), 2),
                               round(float(rec["Computed Levy"]), 2), round(float(rec["_RENT"]), 2))
            fixed = recb.get(acc, {}).get("fixed", [])
            oth = round(sum(x["amount"] for x in fixed), 2)
            conn.execute("""INSERT INTO cis_bill_drafts (period, acc_no, basis, reading_id, m3, water, sewer, levy, meter_rent, total, note, others, extras,
                                                         policy, trueup_m3)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                         (period, acc, basis, rid, m3, w, s_, lv, rent, round(w + s_ + lv + rent + oth, 2), rec["Billing Note"], oth,
                          json.dumps(fixed) if fixed else None, policy, trueup))
        conn.execute("""UPDATE cis_cycles SET status='DRAFT', drafted_by=%s, drafted_at=now(), tariff_id=%s, controls=NULL, controls_signed_by=NULL,
                        controls_signed_at=NULL, controls_note=NULL WHERE period=%s""", (by, tmeta.get("id"), period))
        audit("cycle", period.isoformat(), "DRAFT", {"accounts": len(rows), "tariff": tmeta.get("name")}, by, conn)
    return draft_summary(period)


def draft_summary(period: date):
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    tot = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE total > 0) billed, coalesce(sum(m3),0) m3, coalesce(sum(water),0) water,
                                 coalesce(sum(sewer),0) sewer, coalesce(sum(levy),0) levy, coalesce(sum(meter_rent),0) rent,
                                 coalesce(sum(total),0) total FROM cis_bill_drafts WHERE period=%s""", (period,))
    by_basis = db.fetch_all("""SELECT basis, count(*) n, sum(m3) m3, sum(total) total FROM cis_bill_drafts WHERE period=%s
                               GROUP BY 1 ORDER BY 3 DESC NULLS LAST""", (period,))
    by_cat = db.fetch_all("""SELECT a.category k, count(*) n, sum(d.m3) m3, sum(d.water) water, sum(d.sewer) sewer, sum(d.levy) levy,
                                    sum(d.total) total FROM cis_bill_drafts d JOIN cis_accounts a USING (acc_no) WHERE d.period=%s
                             GROUP BY 1 ORDER BY 7 DESC""", (period,))
    by_zone = db.fetch_all("""SELECT a.zone k, count(*) n, sum(d.m3) m3, sum(d.water) water, sum(d.sewer) sewer, sum(d.levy) levy,
                                     sum(d.total) total FROM cis_bill_drafts d JOIN cis_accounts a USING (acc_no) WHERE d.period=%s
                              GROUP BY 1 ORDER BY 7 DESC""", (period,))
    prevp = date(period.year - (period.month == 1), 12 if period.month == 1 else period.month - 1, 1)
    prev = db.fetch_one("""SELECT coalesce(sum(m3),0) m3, coalesce(sum(amount),0) total, 'issued here' src FROM cis_invoices
                           WHERE period=%s AND kind='PERIODIC' AND status <> 'CANCELLED'""", (prevp,))
    if not prev or not float(prev["total"]):
        prev = db.fetch_one("""SELECT coalesce(sum(coalesce(water_billed,0)),0) m3, coalesce(sum(water + sewer + sanitation_levy + meter_rent),0) total,
                                      CASE WHEN bool_or(stage='POSTED') THEN 'posted listing' ELSE 'pre-billing listing' END src
                               FROM billing_listing WHERE period=%s AND stage = (SELECT CASE WHEN bool_or(stage='POSTED') THEN 'POSTED' ELSE 'PRE' END
                                                                             FROM billing_listing WHERE period=%s)""", (prevp, prevp))
    undecided = db.fetch_one("SELECT count(*) n FROM cis_readings WHERE period=%s AND status IN ('FLAGGED','REREAD')", (period,))["n"]
    big = db.fetch_one("""SELECT count(*) n, coalesce(sum(total), 0) total FROM cis_bill_drafts WHERE period=%s
                          AND basis IN ('NO_READING', 'UNDECIDED') AND m3 >= %s""", (period, float(rules()["large_customer_m3"])))
    return {"large_unread": {**plain(big), "threshold": rules()["large_customer_m3"]}, "cycle": plain(cyc), "totals": plain(tot), "by_basis": plain(by_basis), "by_category": plain(by_cat),
            "by_zone": plain(by_zone), "previous": {**plain(prev), "period": prevp.isoformat()}, "undecided": undecided}


def _prev_period(period: date) -> date:
    return date(period.year - (period.month == 1), 12 if period.month == 1 else period.month - 1, 1)


def controls(period: date) -> dict:
    """Bill controls before approval (WASREB model billing system): this cycle's drafts against the last cycle — bill count,
    m³, KES and the estimated share — and the 20 biggest changes per account. A variance beyond the tolerance needs sign-off."""
    from .screening import settings as scr_settings
    tol = float(scr_settings().get("control_tolerance_pct", 10))
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    cur = db.fetch_one("""SELECT count(*) FILTER (WHERE total > 0) bills, coalesce(sum(m3),0) m3, coalesce(sum(total),0) kes,
                                 count(*) FILTER (WHERE total > 0 AND basis NOT IN ('ACTUAL','ASSESSED')) est FROM cis_bill_drafts WHERE period=%s""", (period,))
    pp = _prev_period(period)
    prev = db.fetch_one("""SELECT count(*) bills, coalesce(sum(m3),0) m3, coalesce(sum(amount),0) kes, count(*) FILTER (WHERE basis NOT IN ('ACTUAL','ASSESSED')) est
                           FROM cis_invoices WHERE period=%s AND kind='PERIODIC' AND status <> 'CANCELLED'""", (pp,))
    src = "bills issued here"
    if not prev or not int(prev["bills"]):
        prev = db.fetch_one("""SELECT count(*) bills, coalesce(sum(coalesce(water_billed,0)),0) m3, coalesce(sum(total_bill),0) kes,
                                      count(*) FILTER (WHERE upper(coalesce(reading,'')) NOT LIKE 'ACT%%') est
                               FROM billing_listing WHERE period=%s AND stage = (SELECT CASE WHEN bool_or(stage='POSTED') THEN 'POSTED' ELSE 'PRE' END
                                                                             FROM billing_listing WHERE period=%s)""", (pp, pp))
        src = "uploaded listing"

    def var(a, b):
        a, b = float(a or 0), float(b or 0)
        return None if not b else round((a - b) * 100 / b, 1)
    metrics = []
    for k, label in (("bills", "Number of bills"), ("m3", "Volume billed (m³)"), ("kes", "Amount billed (KES)")):
        v = var(cur[k], prev[k] if prev else 0)
        metrics.append({"key": k, "label": label, "this": float(cur[k] or 0), "last": float((prev or {}).get(k) or 0), "variance_pct": v,
                        "breach": v is not None and abs(v) > tol})
    est_now = round(int(cur["est"]) * 100 / int(cur["bills"]), 1) if int(cur["bills"] or 0) else 0
    est_last = round(int(prev["est"]) * 100 / int(prev["bills"]), 1) if prev and int(prev["bills"] or 0) else None
    metrics.append({"key": "est", "label": "Estimated bills (%)", "this": est_now, "last": est_last, "variance_pct": None,
                    "breach": est_now > float(scr_settings().get("estimated_share_alert", 3)) * 3})
    top = db.fetch_all("""SELECT d.acc_no, c.name, c.category, d.basis, d.m3, d.total, coalesce(i.amount, l.total_bill) last_total,
                                 d.total - coalesce(i.amount, l.total_bill, 0) change
                          FROM cis_bill_drafts d JOIN cis_accounts c USING (acc_no)
                          LEFT JOIN cis_invoices i ON i.acc_no=d.acc_no AND i.period=%s AND i.kind='PERIODIC' AND i.status <> 'CANCELLED'
                          LEFT JOIN billing_listing l ON l.acc_no=d.acc_no AND l.period=%s AND l.stage='POSTED'
                          WHERE d.period=%s ORDER BY abs(d.total - coalesce(i.amount, l.total_bill, 0)) DESC LIMIT 20""", (pp, pp, period))
    breach = any(m["breach"] for m in metrics)
    return {"period": period.isoformat(), "compared_with": pp.isoformat(), "source": src, "tolerance_pct": tol, "metrics": metrics,
            "top_changes": plain(top), "needs_signoff": breach,
            "signed": {"by": cyc and cyc.get("controls_signed_by"), "at": plain({"x": cyc and cyc.get("controls_signed_at")})["x"],
                       "note": cyc and cyc.get("controls_note")}}


def sign_controls(period: date, note: str, by: str | None):
    by = need_user(by)
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    if not cyc or cyc["status"] != "DRAFT":
        raise HTTPException(400, "Compute the draft bills first")
    if not (note or "").strip():
        raise HTTPException(400, "Explain the variances you are signing off")
    c = controls(period)
    db.execute("UPDATE cis_cycles SET controls=%s, controls_signed_by=%s, controls_signed_at=now(), controls_note=%s WHERE period=%s",
               (json.dumps(c, default=str), by, note, period))
    audit("cycle", period.isoformat(), "CONTROLS_SIGNED", {"note": note, "metrics": c["metrics"]}, by)
    return {"ok": True}


def dispatch(period: date, by: str | None, only_unsent: bool = True) -> dict:
    """Send the posted bills: SMS with the amount, due date and how to pay (email / app / PDF links come from Messaging)."""
    by = need_user(by)
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    if not cyc or cyc["status"] != "BILLED":
        raise HTTPException(400, "Post the bills first")
    from .messaging import queue_sms
    rows = db.fetch_all("""SELECT i.invoice_no, i.acc_no, i.amount, i.basis, c.mobile, r.exception_code, r.rdg_date
                           FROM cis_invoices i JOIN cis_accounts c USING (acc_no) LEFT JOIN cis_readings r ON r.id=i.reading_id
                           WHERE i.period=%s AND i.kind='PERIODIC' AND i.status='ISSUED' AND c.mobile IS NOT NULL""", (period,))
    paybill = config.COMPANY.get("paybill") if hasattr(config, "COMPANY") else None
    n = 0
    held = 0
    from ..etims import core as etims                 # v4.21: never send a bill KRA has not signed
    if etims.hold_bills():
        st = etims.signed_refs("CIS_INVOICE", [x["invoice_no"] for x in rows])
        keep = [x for x in rows if st.get(x["invoice_no"]) in ("SIGNED", "EXCLUDED")]
        held, rows = len(rows) - len(keep), keep
    with db.connect() as conn:
        for x in rows:
            if only_unsent and conn.execute("SELECT 1 FROM cis_sms_outbox WHERE acc_no=%s AND kind='bill' AND message LIKE %s",
                                            (x["acc_no"], f"%{x['invoice_no']}%")).fetchone():
                continue
            est = x["basis"] not in ("ACTUAL", "ASSESSED")
            why = f" (estimated: {str(x['exception_code']).replace('_', ' ').lower()})" if est and x["exception_code"] else (" (estimated)" if est else "")
            msg = (f"NAIVAWASCO bill {x['invoice_no']} for {period:%b %Y}, acc {x['acc_no']}: KES {float(x['amount']):,.0f}{why}. "
                   f"Pay via M-Pesa paybill {paybill or ''} account {x['acc_no']}." + (" Send us a meter photo in the app for an actual bill." if est else ""))
            if queue_sms(conn, x["mobile"], msg, x["acc_no"], "bill", by):
                n += 1
        conn.execute("UPDATE cis_cycles SET dispatched_at=now(), dispatched_by=%s WHERE period=%s", (by, period))
        audit("cycle", period.isoformat(), "DISPATCH", {"sms": n, "held_unsigned": held}, by, conn)
    try:                                    # v4.6: in-app bill and high-usage messages for customers using the portal / app
        from ..portal.selfservice import notify_bills
        app_msgs = notify_bills(period)
    except Exception:  # noqa: BLE001
        app_msgs = 0
    return {"sms": n, "app": app_msgs, "held_unsigned": held,
            **({"message": f"{held:,} bill(s) are waiting for their KRA eTIMS signature and were not sent: send again once signed"} if held else {})}


def drafts(period: date, basis: str = "", q: str = "", limit: int = 500, estimated: bool = False):
    w, a = ["d.period=%s"], [period]
    if estimated:
        w.append("(d.basis <> 'ACTUAL' OR d.policy LIKE 'TRUE_UP%%')")
    if basis:
        w.append("d.basis=%s"); a.append(basis)
    if q:
        w.append("(d.acc_no ILIKE %s OR c.name ILIKE %s)"); a += [f"%{q}%"] * 2
    return plain(db.fetch_all(f"""SELECT d.*, c.name, c.zone, c.route, c.category, c.service,
                                         (SELECT coalesce(r.exception_code, r.status) FROM cis_readings r WHERE r.id=d.reading_id) reason FROM cis_bill_drafts d
                                  JOIN cis_accounts c USING (acc_no) WHERE {' AND '.join(w)} ORDER BY d.total DESC LIMIT %s""",
                              (*a, limit)))


def approve(period: date, by: str | None, estimate_undecided: bool = False):
    """Second person approves the drafts: invoices are issued, history and last readings updated, month closed."""
    by = need_user(by)
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    if not cyc or cyc["status"] != "DRAFT":
        raise HTTPException(400, "Compute the draft bills first")
    if cyc["drafted_by"] and cyc["drafted_by"].strip().lower() == by.lower():
        raise HTTPException(403, f"The bills were drafted by {cyc['drafted_by']}: another person must approve them")
    ctl = controls(period)
    if ctl["needs_signoff"] and not cyc.get("controls_signed_by"):
        raise HTTPException(400, "The bill controls show variances beyond the tolerance: sign them off (with the reason) before approving")
    und = db.fetch_one("SELECT count(*) n FROM cis_readings WHERE period=%s AND status IN ('FLAGGED','REREAD')", (period,))["n"]
    if und and not estimate_undecided:
        raise HTTPException(400, f"{und} reading(s) are still waiting for a decision. Decide them, or approve with "
                                 "'bill undecided readings on average'.")
    rows = db.fetch_all("SELECT d.*, c.service FROM cis_bill_drafts d JOIN cis_accounts c USING (acc_no) WHERE d.period=%s", (period,))
    issued = 0
    with db.connect() as conn:
        for d in rows:
            if float(d["total"]) <= 0:
                continue
            prefix = "SW" if refdata.is_sewer_only(d["service"]) else "BILL"
            no = next_number(conn, prefix)
            iid = conn.execute("""INSERT INTO cis_invoices (invoice_no, acc_no, period, inv_date, kind, amount, basis, m3, reading_id, created_by)
                                  VALUES (%s,%s,%s,%s,'PERIODIC',%s,%s,%s,%s,%s) RETURNING id""",
                               (no, d["acc_no"], period, tariff_store.bill_date(period), d["total"], d["basis"], d["m3"],
                                d["reading_id"], by)).fetchone()[0]
            line = 0
            for code, amt, qty in (("WATER", d["water"], d["m3"]), ("SEWER", d["sewer"], None), ("LEVY", d["levy"], None),
                                   ("METER_RENT", d["meter_rent"], None)):
                if float(amt or 0) > 0:
                    line += 1
                    conn.execute("INSERT INTO cis_invoice_lines (invoice_id, line, bill_type, description, qty, rate, amount) "
                                 "VALUES (%s,%s,%s,%s,%s,%s,%s)", (iid, line, code, dict(PERIODIC)[code], qty or 1, None, amt))
            for x in (d.get("extras") or []):      # fixed recurring bills on the account
                line += 1
                conn.execute("INSERT INTO cis_invoice_lines (invoice_id, line, bill_type, description, qty, rate, amount) "
                             "VALUES (%s,%s,%s,%s,1,%s,%s)", (iid, line, x["code"], f"{x['description']} (monthly)", x["amount"], x["amount"]))
            issued += 1
        # the month becomes history; accepted readings become the accounts' last readings
        conn.execute("""INSERT INTO cis_history (acc_no, period, prev_rdg, cur_rdg, consumption, kind, source)
                        SELECT d.acc_no, d.period, r.prev_rdg, CASE WHEN d.basis = 'ACTUAL' THEN r.cur_rdg END,
                               CASE WHEN d.basis = 'ACTUAL' AND r.consumption IS NOT NULL THEN round(r.consumption / greatest(coalesce(r.months_spanned, 1), 1), 3)
                                    ELSE d.m3 END,
                               CASE WHEN d.basis = 'ACTUAL' THEN 'ACTUAL' WHEN d.m3 > 0 THEN 'ESTIMATE' ELSE 'NONE' END, 'CIS'
                        FROM cis_bill_drafts d LEFT JOIN cis_readings r ON r.id = d.reading_id WHERE d.period=%s
                        ON CONFLICT (acc_no, period) DO UPDATE SET prev_rdg=EXCLUDED.prev_rdg, cur_rdg=EXCLUDED.cur_rdg,
                            consumption=EXCLUDED.consumption, kind=EXCLUDED.kind, source='CIS'""", (period,))
        from .screening import settings as scr_settings
        nd = int(scr_settings().get("new_connection_days", 30))
        conn.execute("""UPDATE cis_readings r SET status='CARRIED', decision_note='new connection: carried forward so the first bill is on an actual reading'
                        FROM cis_accounts a WHERE a.acc_no=r.acc_no AND r.period=%s AND r.status IN ('OK','ACCEPTED','CORRECTED')
                          AND coalesce(a.meter_installed_on, a.opening_date) > (%s::date + interval '1 month' - interval '1 day' - make_interval(days => %s))
                          AND NOT EXISTS (SELECT 1 FROM cis_bill_drafts d WHERE d.period=r.period AND d.acc_no=r.acc_no)""", (period, period, nd))
        conn.execute("""UPDATE cis_accounts a SET last_reading = r.cur_rdg, last_reading_date = r.rdg_date
                        FROM cis_readings r WHERE r.acc_no = a.acc_no AND r.period=%s AND r.status IN ('OK','ACCEPTED','CORRECTED')
                          AND r.cur_rdg IS NOT NULL""", (period,))
        conn.execute("UPDATE cis_readings SET status='ESTIMATE', decided_by=%s, decided_at=now(), decision_note='billed on average at approval' "
                     "WHERE period=%s AND status IN ('FLAGGED','REREAD')", (by, period))
        conn.execute("""UPDATE cis_accounts a SET carry_m3=NULL FROM cis_bill_drafts d
                        WHERE d.acc_no=a.acc_no AND d.period=%s AND a.carry_m3 IS NOT NULL""", (period,))
        conn.execute("UPDATE cis_cycles SET status='BILLED', approved_by=%s, approved_at=now() WHERE period=%s", (by, period))
        trueups = [dict(d) for d in db.fetch_all("SELECT d.acc_no, d.trueup_m3, r.consumption FROM cis_bill_drafts d JOIN cis_readings r ON r.id=d.reading_id "
                                                 "WHERE d.period=%s AND d.policy='TRUE_UP_CREDIT'", (period,))]
        audit("cycle", period.isoformat(), "APPROVE", {"invoices": issued, "estimated_undecided": und if estimate_undecided else 0}, by, conn)
    try:                                    # v4.5: the month's billing listing for analysis, volumes and WASREB
        from .ledger import system_listing
        system_listing(period)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("system listing %s", period)
    credits = [_trueup_credit(t["acc_no"], period, float(t["trueup_m3"]) - float(t["consumption"] or 0)) for t in trueups]
    failed = [t["acc_no"] for t, c in zip(trueups, credits) if not c]
    from .connections import invoice_due_instalments
    inst = invoice_due_instalments(by)
    return {"invoices": issued, "material_instalments": inst["invoiced"], "trueup_credit_notes": [c for c in credits if c],
            "trueup_failed": failed}


def _trueup_credit(acc_no: str, period: date, excess_m3: float):
    """Estimated bills charged more than the meter shows: a credit note (through the adjustment approvals) takes the
    excess back from the estimated months, latest first, re-priced at each month's tariff."""
    if excess_m3 <= 0:
        return None
    from .adjustments import create
    est = db.fetch_all("""SELECT period, consumption FROM cis_history WHERE acc_no=%s AND period < %s ORDER BY period DESC LIMIT 24""", (acc_no, period))
    lines, left = [], excess_m3
    for h in est:
        if left <= 0:
            break
        if h.get("consumption") is None:
            continue
        kind = db.fetch_one("SELECT kind FROM cis_history WHERE acc_no=%s AND period=%s", (acc_no, h["period"]))["kind"]
        if kind != "ESTIMATE":
            break
        billed = float(h["consumption"])
        take = min(billed, left)
        lines.append({"bill_type": "WATER", "period": h["period"].isoformat(), "mode": "VOLUME", "billed_m3": billed, "correct_m3": round(billed - take, 3)})
        left -= take
    if not lines:
        return None
    try:
        r = create({"acc_no": acc_no, "kind": "CREDIT", "category": "ESTIMATE_REVERSAL", "lines": lines,
                    "particulars": f"True-up on the actual reading of {period:%b %Y}: estimated bills charged {excess_m3:,.1f} m³ more than the meter shows"},
                   "system")
        return r.get("adj_no")
    except HTTPException as e:
        audit("cycle", period.isoformat(), "TRUEUP_FAILED", {"acc_no": acc_no, "excess_m3": excess_m3, "error": e.detail}, "system")
        return None


# ------------------------------------------------------------------ invoices
def invoices(q: str = "", status: str = "", kind: str = "", period: str = "", limit: int = 300):
    w, a = ["TRUE"], []
    if q:
        w.append("(i.invoice_no ILIKE %s OR i.acc_no ILIKE %s OR coalesce(c.name, i.customer) ILIKE %s)"); a += [f"%{q}%"] * 3
    if status:
        w.append("i.status=%s"); a.append(status)
    if kind:
        w.append("i.kind=%s"); a.append(kind)
    if period:
        w.append("i.period=%s"); a.append(date.fromisoformat(period[:10]))
    rows = db.fetch_all(f"""SELECT i.*, coalesce(c.name, i.customer) name, c.zone, c.route,
                                   (SELECT string_agg(coalesce(bt.name, l.bill_type), ', ' ORDER BY l.line) FROM cis_invoice_lines l
                                    LEFT JOIN cis_bill_types bt ON bt.code = l.bill_type WHERE l.invoice_id = i.id) items
                            FROM cis_invoices i LEFT JOIN cis_accounts c USING (acc_no) WHERE {' AND '.join(w)}
                            ORDER BY i.created_at DESC LIMIT %s""", (*a, limit))
    pend = db.fetch_one("SELECT count(*) n FROM cis_invoices WHERE status='CANCEL_PENDING'")["n"]
    return {"rows": plain(rows), "cancel_pending": pend}


def invoice(no: str):
    i = db.fetch_one("SELECT i.*, coalesce(c.name, i.customer) name, c.zone, c.route, c.category, c.service, c.meter_no "
                     "FROM cis_invoices i LEFT JOIN cis_accounts c USING (acc_no) WHERE i.invoice_no=%s", (no,))
    if not i:
        raise HTTPException(404, "Invoice not found")
    lines = db.fetch_all("SELECT l.*, coalesce(bt.name, l.bill_type) name FROM cis_invoice_lines l LEFT JOIN cis_bill_types bt "
                         "ON bt.code=l.bill_type WHERE invoice_id=%s ORDER BY line", (i["id"],))
    rd = db.fetch_one("SELECT * FROM cis_readings WHERE id=%s", (i["reading_id"],)) if i["reading_id"] else None
    return {"invoice": plain(i), "lines": plain(lines), "reading": plain(rd), "trail": trail("invoice", no)}


def create_manual(body: dict, by: str | None):
    """One invoice per account (or one for a non-customer). body: acc_nos[] or customer, lines[{bill_type, qty, rate, description}]."""
    by = need_user(by)
    seed_bill_types()
    types = {t["code"]: t for t in db.fetch_all("SELECT * FROM cis_bill_types WHERE active")}
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(400, "Add at least one line")
    from .charges import charge as tariff_charge
    for ln in lines:
        if ln.get("bill_type") not in types or types[ln["bill_type"]]["periodic"]:
            raise HTTPException(400, f"Unknown or periodic bill type: {ln.get('bill_type')} (periodic charges come from the billing run)")
        t = types[ln["bill_type"]]
        ln["qty"] = float(ln.get("qty") or 1)
        ch = None
        if ln.get("charge_code"):           # v3.14: a charge from the tariff in force
            ch = tariff_charge(ln["charge_code"])
            if not ch or not ch.get("active", True):
                raise HTTPException(400, f"{ln['charge_code']} is not a charge in the tariff in force")
            if ch["bill_type"] != ln["bill_type"]:
                raise HTTPException(400, f"{ch['name']} is invoiced as {ch['bill_type']}, not {ln['bill_type']}")
            if ch["basis"] == "PERCENT_OF_COST":
                if ln.get("base_cost") in (None, "") or float(ln["base_cost"]) <= 0:
                    raise HTTPException(400, f"{ch['name']}: enter the cost it is a percentage of")
                std = round(float(ln["base_cost"]) * float(ch["percent"]) / 100, 2)
            else:
                std = float(ch["amount"])
            if ln.get("rate") in (None, ""):
                ln["rate"] = std
            elif abs(float(ln["rate"]) - std) > 0.005 and not (ln.get("description") or "").strip():
                raise HTTPException(400, f"{ch['name']}: the tariff rate is KES {std:,.2f}; write on the line why a different amount is charged")
            if not ln.get("description"):
                ln["description"] = ch["name"] + (f" ({ch['percent']}% of KES {float(ln['base_cost']):,.0f})" if ch["basis"] == "PERCENT_OF_COST" else "")
        elif t.get("needs_reason") and not (ln.get("description") or "").strip():
            raise HTTPException(400, f"{t['name']}: write what the charge is for")
        ln["rate"] = float(ln.get("rate") if ln.get("rate") not in (None, "") else t["default_amount"] or 0)
        if ln["rate"] <= 0:
            raise HTTPException(400, f"Enter the amount for {t['name']}")
    targets = [str(a).strip() for a in (body.get("acc_nos") or []) if str(a).strip()]
    if not targets and not (body.get("customer") or "").strip():
        raise HTTPException(400, "Choose the account(s), or enter the customer's name for a non-customer invoice")
    known = {r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_accounts WHERE acc_no = ANY(%s)", (targets,))}
    missing = [t for t in targets if t not in known]
    if missing:
        raise HTTPException(400, f"Unknown account(s): {', '.join(missing[:10])}")
    out = []
    with db.connect() as conn:
        for acc in (targets or [None]):
            no = next_number(conn, "INV")
            total = round(sum(ln["qty"] * ln["rate"] for ln in lines), 2)
            iid = conn.execute("""INSERT INTO cis_invoices (invoice_no, acc_no, customer, period, inv_date, kind, amount, note, created_by)
                                  VALUES (%s,%s,%s,%s,%s,'MANUAL',%s,%s,%s) RETURNING id""",
                               (no, acc, None if acc else body.get("customer"), date.today().replace(day=1),
                                body.get("inv_date") or date.today(), total, body.get("note"), by)).fetchone()[0]
            for k, ln in enumerate(lines, 1):
                conn.execute("INSERT INTO cis_invoice_lines (invoice_id, line, bill_type, description, qty, rate, amount, charge_code) "
                             "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (iid, k, ln["bill_type"], ln.get("description"), ln["qty"], ln["rate"],
                                                                round(ln["qty"] * ln["rate"], 2), ln.get("charge_code")))
            audit("invoice", no, "ISSUE", {"acc_no": acc, "customer": body.get("customer"), "lines": lines, "amount": total}, by, conn)
            out.append(no)
    return {"invoices": out}


def request_cancel(no: str, reason: str, by: str | None):
    by = need_user(by)
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason for cancelling")
    i = db.fetch_one("SELECT * FROM cis_invoices WHERE invoice_no=%s", (no,))
    if not i or i["status"] != "ISSUED":
        raise HTTPException(400, "Only an issued invoice can be cancelled")
    db.execute("UPDATE cis_invoices SET status='CANCEL_PENDING', cancel_reason=%s, cancel_requested_by=%s, cancel_requested_at=now() "
               "WHERE invoice_no=%s", (reason, by, no))
    audit("invoice", no, "CANCEL_REQUEST", {"reason": reason}, by)
    return {"ok": True}


def decide_cancel(no: str, approve_: bool, by: str | None, note: str | None = None):
    by = need_user(by)
    i = db.fetch_one("SELECT * FROM cis_invoices WHERE invoice_no=%s", (no,))
    if not i or i["status"] != "CANCEL_PENDING":
        raise HTTPException(400, "No cancellation is waiting for this invoice")
    if (i["cancel_requested_by"] or "").strip().lower() == by.lower():
        raise HTTPException(403, f"{i['cancel_requested_by']} asked for the cancellation: another person must approve it")
    with db.connect() as conn:
        if approve_:
            cn = next_number(conn, "CN")
            conn.execute("UPDATE cis_invoices SET status='CANCELLED', cancelled_by=%s, cancelled_at=now(), credit_note_no=%s "
                         "WHERE invoice_no=%s", (by, cn, no))
            audit("invoice", no, "CANCELLED", {"credit_note": cn, "note": note}, by, conn)
        else:
            conn.execute("UPDATE cis_invoices SET status='ISSUED' WHERE invoice_no=%s", (no,))
            audit("invoice", no, "CANCEL_REJECTED", {"note": note}, by, conn)
    return {"ok": True}


def rebill(acc_no: str, period: date, by: str | None):
    """After a periodic invoice was cancelled (e.g. a misread), bill the account again for that month from its
    current reading decision."""
    by = need_user(by)
    if db.fetch_one("SELECT 1 FROM cis_invoices WHERE acc_no=%s AND period=%s AND kind='PERIODIC' AND status <> 'CANCELLED'",
                    (acc_no, period)):
        raise HTTPException(400, "The account still has an active bill for this month: cancel it first")
    a = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    x = db.fetch_one("SELECT * FROM cis_readings WHERE acc_no=%s AND period=%s AND status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY id DESC LIMIT 1",
                     (acc_no, period))
    hist = _history([acc_no], period)
    inp, _ = _engine_inputs(period, hist)
    h = hist.get(acc_no, [])
    last = next((float(v["cur_rdg"]) for v in reversed(h) if v["cur_rdg"] is not None), 0.0)
    if refdata.is_assessed(a["service"]) and not (x and x["status"] in ("OK", "ACCEPTED", "CORRECTED")):
        m3 = float(a["assessed_m3"]) if a.get("assessed_m3") is not None else \
            next((float(v["consumption"]) for v in reversed(h) if v["consumption"] is not None), 0.0)
        basis, prev, cur, reading = "ASSESSED", last, last, "AVERAGE"
    elif x and x["status"] in ("OK", "ACCEPTED", "CORRECTED"):
        m3, basis, cur = float(x["billed_m3"]), "ACTUAL", float(x["cur_rdg"])
        prev, reading = cur - m3, "ACTUAL"
    else:
        m3, basis, prev, cur, reading = (float(x["billed_m3"]) if x and x["billed_m3"] is not None else estimate(h, rules())), \
            "ESTIMATE", last, last, "AVERAGE"
    df = E.run(pd.DataFrame([{"ACCOUNT NO": acc_no, "ACCOUNT STATUS": refdata.engine_status(a["status"]), "SERVICE": refdata.engine_service(a["service"]),
                              "CATEGORY": a["category"] or "", "PREVIOUS READING": prev, "CURRENT READING": cur, "CONSUMPTION": m3,
                              "NUMBER OF HOUSES": float(a["households"] or 0), "READING": reading, "EXEMPT TYPE": "",
                              "WATER BILL": 0, "SEWER BILL": 0, "SANITATION LEVY": 0, "OTHERS": 0}]), inp)
    rec = df.iloc[0]
    w, s_, lv, rent = (round(float(rec["Computed Water Bill"]), 2), round(float(rec["Computed Sewer Bill"]), 2),
                       round(float(rec["Computed Levy"]), 2), float(a["meter_rent"] or 0))
    total = round(w + s_ + lv + rent, 2)
    with db.connect() as conn:
        no = next_number(conn, "SW" if refdata.is_sewer_only(a["service"]) else "BILL")
        iid = conn.execute("""INSERT INTO cis_invoices (invoice_no, acc_no, period, inv_date, kind, amount, basis, m3, reading_id, created_by, note)
                              VALUES (%s,%s,%s,%s,'PERIODIC',%s,%s,%s,%s,%s,'re-bill') RETURNING id""",
                           (no, acc_no, period, date.today(), total, basis, m3, x["id"] if x else None, by)).fetchone()[0]
        k = 0
        for code, amt in (("WATER", w), ("SEWER", s_), ("LEVY", lv), ("METER_RENT", rent)):
            if amt > 0:
                k += 1
                conn.execute("INSERT INTO cis_invoice_lines (invoice_id, line, bill_type, description, qty, amount) VALUES (%s,%s,%s,%s,%s,%s)",
                             (iid, k, code, dict(PERIODIC)[code], m3 if code == "WATER" else 1, amt))
        conn.execute("""INSERT INTO cis_history (acc_no, period, prev_rdg, cur_rdg, consumption, kind, source) VALUES (%s,%s,%s,%s,%s,%s,'CIS')
                        ON CONFLICT (acc_no, period) DO UPDATE SET prev_rdg=EXCLUDED.prev_rdg, cur_rdg=EXCLUDED.cur_rdg,
                        consumption=EXCLUDED.consumption, kind=EXCLUDED.kind, source='CIS'""",
                     (acc_no, period, prev, cur if basis == "ACTUAL" else None, m3, "ACTUAL" if basis == "ACTUAL" else "ESTIMATE"))
        audit("invoice", no, "REBILL", {"acc_no": acc_no, "period": period, "m3": m3, "amount": total}, by, conn)
    return {"invoice_no": no, "amount": total}


def statement(acc_no: str):
    """Account statement since the opening date: system and uploaded invoices, receipts and adjustments (v4.5: one ledger)."""
    from .accounts import balance, get
    from .ledger import transactions
    a = get(acc_no)
    t = transactions(acc_no)
    rows = [{"ref": r["ref"], "d": r["date"], "t": r["kind"].title(), "amount": round(r["debit"] - r["credit"], 2), "status": "POSTED",
             "origin": r["origin"], "text": r["text"], "balance": r["balance"]} for r in t["rows"]]
    return {"account": a, "rows": rows, "balance": balance(acc_no)}


# ------------------------------------------------------------------ invoice PDF
def invoice_pdf(no: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from .. import documents as D
    d = invoice(no)
    i, lines = d["invoice"], d["lines"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=16 * mm,
                            title=f"Invoice {no}")
    W = A4[0] - 28 * mm
    status = {"CANCELLED": f"CANCELLED ({i.get('credit_note_no') or ''})", "CANCEL_PENDING": "Cancellation pending"}.get(i["status"], "")
    story = [D._header(W, "INVOICE", [("Invoice no", no), ("Date", D.fdate(i["inv_date"])),
                                      ("Period", date.fromisoformat(i["period"]).strftime("%B %Y") if i["period"] else ""),
                                      ("Account", i["acc_no"] or "Non-customer")] + ([("Status", status)] if status else [])),
             Spacer(1, 5 * mm)]
    cust = [("Customer", i["name"] or ""), ("Account no", i["acc_no"] or "–"), ("Zone / route", f"{i.get('zone') or ''} / {i.get('route') or ''}"),
            ("Category", i.get("category") or "")]
    rd = d["reading"]
    meter = [("Meter no", (rd or {}).get("meter_no") or i.get("meter_no") or "–"),
             ("Previous reading", D.plain(rd["prev_rdg"]) if rd and rd.get("prev_rdg") is not None else "–"),
             ("Current reading", D.plain(rd["cur_rdg"]) if rd and rd.get("cur_rdg") is not None else "–"),
             ("Billed volume", f"{D.plain(i['m3'])} m3 ({(i.get('basis') or '').replace('_', ' ').lower()})" if i.get("m3") is not None else "–")]
    half = (W - 4 * mm) / 2
    story.append(D._side_by_side(W, [(D._panel("Customer", cust, half), half), (D._panel("Meter and consumption", meter, half), half)]))
    story.append(Spacer(1, 5 * mm))
    data = [["#", "Item", "Qty", "Rate", "Amount (KES)"]]
    for ln in lines:
        data.append([str(ln["line"]), ln["name"] + (f" - {ln['description']}" if ln.get("description") and ln["description"] != ln["name"] else ""),
                     D.plain(ln["qty"]), D.money(ln["rate"]) if ln.get("rate") else "", D.money(ln["amount"])])
    data.append(["", "Total", "", "", D.money(i["amount"])])
    story.append(D._grid(data, [10 * mm, W - 90 * mm, 22 * mm, 26 * mm, 32 * mm], num_cols=(2, 3, 4), total_row=True, size=8.5))
    if i["status"] == "CANCELLED":
        story += [Spacer(1, 5 * mm), D._amount_box(70 * mm, "Cancelled - nothing due", 0, f"Credit note {i['credit_note_no']} for KES {D.money(i['amount'])}")]
    else:
        story += [Spacer(1, 5 * mm), D._amount_box(70 * mm, "Amount due", i["amount"], f"Pay via M-Pesa Paybill {config.COMPANY['paybill']}, account {i['acc_no'] or no}")]
    if i["status"] == "CANCELLED":
        story += [Spacer(1, 4 * mm), Paragraph(D._esc(f"Cancelled on {D.fdate(i['cancelled_at'][:10])} by {i['cancelled_by']} "
                                                       f"(credit note {i['credit_note_no']}). Reason: {i['cancel_reason']}"), D.S["note"])]
    D._build(doc, story)
    return buf.getvalue()


def compute_one(acc: dict, m3: float, prev: float, cur: float, reading: str, period: date):
    """Water, sewer and levy for one account and volume, with the billing calculator's rules."""
    hist = _history([acc["acc_no"]], period)
    inp, _ = _engine_inputs(period, hist)
    df = E.run(pd.DataFrame([{"ACCOUNT NO": acc["acc_no"], "ACCOUNT STATUS": "ON" if acc["status"] not in ("ON", "CONP") else acc["status"],
                              "SERVICE": refdata.engine_service(acc["service"]), "CATEGORY": acc["category"] or "", "PREVIOUS READING": prev,
                              "CURRENT READING": cur, "CONSUMPTION": m3, "NUMBER OF HOUSES": float(acc["households"] or 0),
                              "READING": reading, "EXEMPT TYPE": "", "WATER BILL": 0, "SEWER BILL": 0, "SANITATION LEVY": 0, "OTHERS": 0}]), inp)
    rec = df.iloc[0]
    return (round(float(rec["Computed Water Bill"]), 2), round(float(rec["Computed Sewer Bill"]), 2), round(float(rec["Computed Levy"]), 2))


def bill_final(acc_no: str, m3: float, final_reading: float, by: str) -> str:
    """Final bill when an account is closed: water used since the last billed reading."""
    acc = db.fetch_one("SELECT * FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    period = date.today().replace(day=1)
    w, s_, lv = compute_one(acc, m3, final_reading - m3, final_reading, "ACTUAL", period)
    total = round(w + s_ + lv, 2)
    with db.connect() as conn:
        no = next_number(conn, "SW" if refdata.is_sewer_only(acc["service"]) else "BILL")
        iid = conn.execute("""INSERT INTO cis_invoices (invoice_no, acc_no, period, inv_date, kind, amount, basis, m3, created_by, note)
                              VALUES (%s,%s,%s,%s,'PERIODIC',%s,'FINAL',%s,%s,'final bill') RETURNING id""",
                           (no, acc_no, period, date.today(), total, m3, by)).fetchone()[0]
        k = 0
        for code, amt in (("WATER", w), ("SEWER", s_), ("LEVY", lv)):
            if amt > 0:
                k += 1
                conn.execute("INSERT INTO cis_invoice_lines (invoice_id, line, bill_type, description, qty, amount) VALUES (%s,%s,%s,%s,%s,%s)",
                             (iid, k, code, f"final {dict(PERIODIC)[code].lower()}", m3 if code == "WATER" else 1, amt))
        conn.execute("UPDATE cis_accounts SET last_reading=%s, last_reading_date=current_date WHERE acc_no=%s", (final_reading, acc_no))
        audit("invoice", no, "FINAL_BILL", {"acc_no": acc_no, "m3": m3, "final_reading": final_reading, "amount": total}, by, conn)
    return no
