"""Meter to cash (v4.1): the personal approvals inbox, the live cycle dashboard with its KPIs, and the Meter Data Gateway
for smart and radio meters."""
import statistics
from datetime import date, datetime, timezone

from fastapi import HTTPException

from .. import db, refdata
from .common import plain
from . import screening as SC

KPI_TARGETS = {"actual_read_rate": 95, "first_visit_success": 92, "auto_pass_rate": 70, "exception_turnaround_h": 24,
               "estimated_share": 3, "rule_precision": 60, "reader_accuracy": 99, "billing_on_time": 100, "disputes_per_1000": 2}


def _rights(username: str) -> dict:
    """v4.19: the user's own rights plus approve rights delegated to them today."""
    from ..approvals.delegation import rights_of
    return rights_of(username)


# ------------------------------------------------------------------ MyApprovals
def my_approvals(by: str) -> dict:
    """Only what this user's level and rights may decide, with SLA countdowns: readings, bill runs, invoice cancellations,
    credit / debit notes, policy changes, and the field jobs assigned to them."""
    s = SC.settings()
    lv = SC.user_level(by, s)
    rights = _rights(by)
    now = datetime.now(timezone.utc)
    items = []
    if lv:
        rows = db.fetch_all("""SELECT r.id, r.period, r.acc_no, c.name, c.zone, c.route, c.category, r.cur_rdg, r.prev_rdg, r.consumption, r.expected,
                                      r.risk_score, r.level, r.impact_kes, r.sla_due, r.reader, r.received_at, r.rule_hits, r.photo, r.source
                               FROM cis_readings r JOIN cis_accounts c USING (acc_no)
                               WHERE r.status='FLAGGED' AND coalesce(lower(r.reader),'') <> lower(%s)
                               ORDER BY r.sla_due NULLS LAST, r.risk_score DESC LIMIT 1000""", (by,))
        for x in rows:
            eff = SC.effective_level(x, now)
            need = min(int(x["level"] or 1), 3)
            if need <= lv or eff <= lv:
                items.append({"type": "READING", "ref": x["id"], "title": f"{x['acc_no']} {x['name']}", "level": x["level"], "escalated": eff > need,
                              "score": x["risk_score"], "impact": x["impact_kes"], "due": x["sla_due"], "detail": x})
    if "approve" in rights.get("cis_billing", []):
        for c in db.fetch_all("SELECT * FROM cis_cycles WHERE status='DRAFT'"):
            if (c["drafted_by"] or "").lower() != by.lower():
                items.append({"type": "BILL_RUN", "ref": str(c["period"]), "title": f"Bill run {c['period']:%B %Y}", "due": None,
                              "detail": {"drafted_by": c["drafted_by"], "drafted_at": c["drafted_at"], "controls_signed_by": c["controls_signed_by"]}})
    if "approve" in rights.get("cis_invoices", []):
        for i in db.fetch_all("SELECT invoice_no, acc_no, amount, cancel_reason, cancel_requested_by, cancel_requested_at FROM cis_invoices WHERE status='CANCEL_PENDING'"):
            if (i["cancel_requested_by"] or "").lower() != by.lower():
                items.append({"type": "INVOICE_CANCEL", "ref": i["invoice_no"], "title": f"Cancel {i['invoice_no']} ({i['acc_no']})", "due": None, "detail": i})
    if "approve" in rights.get("adjustments", []):
        for a in db.fetch_all("""SELECT id, adj_no, acc_no, kind, total, levels_done, levels_needed, created_by, created_at, particulars FROM cis_adjustments
                                 WHERE status='PENDING'"""):
            done = {d["by_user"].lower() for d in db.fetch_all("SELECT by_user FROM cis_approvals WHERE entity='adjustment' AND ref=%s", (a["adj_no"],))}
            if (a["created_by"] or "").lower() != by.lower() and by.lower() not in done:
                items.append({"type": "ADJUSTMENT", "ref": a["id"], "title": f"{a['adj_no']} {a['kind'].lower()} note, {a['acc_no']}", "due": None, "detail": a})
    if "approve" in rights.get("config", []):
        for ch in db.fetch_all("SELECT id, key, proposed_by, proposed_at, note FROM cis_setting_changes WHERE status='PENDING'"):
            if ch["proposed_by"].lower() != by.lower():
                items.append({"type": "SETTING", "ref": ch["id"], "title": f"Policy change: {ch['key']}", "due": None, "detail": ch})
    jobs = db.fetch_all("""SELECT j.*, c.name, c.landmark FROM cis_field_jobs j JOIN cis_accounts c USING (acc_no)
                           WHERE j.status='OPEN' AND lower(j.assigned_to)=lower(%s) ORDER BY j.due_at""", (by,))
    counts = {}
    for it in items:
        counts[it["type"]] = counts.get(it["type"], 0) + 1
    return {"level": lv, "items": plain(items), "jobs": plain(jobs), "counts": counts, "bulk_ceiling": s.get("bulk_ceiling", 35),
            "overdue": sum(1 for it in items if it.get("due") and it["due"] < now)}


# ------------------------------------------------------------------ dashboard
def dashboard(period: date) -> dict:
    bst, msv = refdata.status_codes("read_meter"), refdata.service_codes("metered")
    due = db.fetch_one("SELECT count(*) n FROM cis_accounts WHERE status = ANY(%s) AND service = ANY(%s) AND meter_role='NORMAL'", (bst, msv))["n"]
    r = db.fetch_one("""SELECT count(*) FILTER (WHERE status NOT IN ('SUPERSEDED','CANCELLED')) readings,
                               count(*) FILTER (WHERE status NOT IN ('SUPERSEDED','CANCELLED') AND cur_rdg IS NOT NULL) actual,
                               count(*) FILTER (WHERE status NOT IN ('SUPERSEDED','CANCELLED') AND cur_rdg IS NOT NULL AND coalesce(level,0)=0 AND decided_by IS NULL) auto,
                               count(*) FILTER (WHERE status='FLAGGED') flagged, count(*) FILTER (WHERE status='FLAGGED' AND sla_due < now()) overdue,
                               count(*) FILTER (WHERE status='FLAGGED' AND level >= 4) blocked,
                               count(*) FILTER (WHERE status IN ('ESTIMATE','SERVICE')) estimated, count(*) FILTER (WHERE status='HELD') held,
                               count(*) FILTER (WHERE source IN ('FIELD','REREAD')) field, count(*) FILTER (WHERE photo IS NOT NULL AND status NOT IN ('SUPERSEDED','CANCELLED')) photos,
                               count(*) FILTER (WHERE source='FIELD' AND cur_rdg IS NOT NULL AND status <> 'SUPERSEDED') first_visit_ok,
                               count(*) FILTER (WHERE source='FIELD') field_visits
                        FROM cis_readings WHERE period=%s""", (period,))
    tat = [float(x["h"]) for x in db.fetch_all("""SELECT extract(epoch from decided_at - received_at)/3600 h FROM cis_readings
                                                  WHERE period=%s AND decided_at IS NOT NULL AND coalesce(level,0) > 0 AND decided_by <> 'system'""", (period,))]
    jobs = db.fetch_one("""SELECT count(*) FILTER (WHERE status='DONE' AND outcome='CORRECTED') corrected, count(*) FILTER (WHERE status='DONE' AND outcome='CONFIRMED') confirmed,
                                  count(*) FILTER (WHERE status='DONE' AND kind='VERIFY' AND outcome NOT IN ('CONFIRMED','NO_ACCESS')) verify_upheld,
                                  count(*) FILTER (WHERE status='OPEN') open, count(*) FILTER (WHERE status='OPEN' AND due_at < now()) overdue
                           FROM cis_field_jobs WHERE period=%s""", (period,))
    reviewed = int(jobs["corrected"]) + int(jobs["confirmed"]) + int(jobs["verify_upheld"])
    readers = db.fetch_all("""SELECT r.reader, count(*) readings, count(*) FILTER (WHERE r.cur_rdg IS NOT NULL) read,
                                     count(*) FILTER (WHERE r.exception_code IS NOT NULL) failed,
                                     count(*) FILTER (WHERE EXISTS (SELECT 1 FROM cis_reading_versions v WHERE v.reading_id=r.id)
                                                      OR EXISTS (SELECT 1 FROM cis_field_jobs j WHERE j.reading_id=r.id AND j.outcome='CORRECTED')) corrected,
                                     round(avg(r.risk_score)::numeric, 1) avg_score,
                                     round((count(*) / greatest(extract(epoch from max(r.captured_at) - min(r.captured_at))/3600, 1))::numeric, 1) per_hour
                              FROM cis_readings r WHERE r.period=%s AND r.source IN ('FIELD','REREAD') AND r.reader IS NOT NULL
                              GROUP BY 1 ORDER BY 2 DESC LIMIT 50""", (period,))
    for x in readers:
        x["accuracy"] = round((int(x["readings"]) - int(x["corrected"])) * 100 / int(x["readings"]), 1) if x["readings"] else None
    by_rule = db.fetch_all("""SELECT h->>'rule' rule, count(*) n, sum((h->>'points')::int) points
                              FROM cis_readings r, jsonb_array_elements(coalesce(r.rule_hits, '[]'::jsonb)) h
                              WHERE r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED') GROUP BY 1 ORDER BY 2 DESC""", (period,))
    precision = db.fetch_all("""SELECT h->>'rule' rule, count(*) FILTER (WHERE j.outcome <> 'CONFIRMED') upheld, count(*) reviewed
                                FROM cis_field_jobs j JOIN cis_readings r ON r.id=j.reading_id, jsonb_array_elements(coalesce(r.rule_hits, '[]'::jsonb)) h
                                WHERE j.status='DONE' AND j.outcome IN ('CONFIRMED','CORRECTED','METER_FAULTY','LEAK','TAMPER') GROUP BY 1 ORDER BY 3 DESC""")
    for p in precision:
        p["precision"] = round(int(p["upheld"]) * 100 / int(p["reviewed"]), 1) if p["reviewed"] else None
    cyc = db.fetch_one("SELECT * FROM cis_cycles WHERE period=%s", (period,))
    cyc0 = db.fetch_one("SELECT status FROM cis_cycles WHERE period=%s", (period,))
    bills = db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE basis NOT IN ('ACTUAL','ASSESSED')) est FROM cis_invoices
                            WHERE period=%s AND kind='PERIODIC' AND status <> 'CANCELLED'""", (period,))
    if not cyc0 or cyc0["status"] != "BILLED":       # not posted yet: the drafts are this cycle's bills
        bills = db.fetch_one("""SELECT count(*) FILTER (WHERE total > 0) n, count(*) FILTER (WHERE total > 0 AND basis NOT IN ('ACTUAL','ASSESSED')) est
                                FROM cis_bill_drafts WHERE period=%s""", (period,))
    cal = SC.settings().get("calendar") or {}
    nxt = date(period.year + (period.month == 12), period.month % 12 + 1, 1)
    bill_date = nxt.replace(day=min(28, int(cal.get("bill_day", 12))))
    on_time = None
    if cyc and cyc.get("approved_at"):
        on_time = 100.0 if cyc["approved_at"].date() <= bill_date else 0.0
    disputes = db.fetch_one("""SELECT count(*) n FROM integration.events WHERE topic='TicketCreated' AND producer='crm'
                               AND payload->>'category' IN ('BIL-READ','BIL-HIGH','BIL-EST') AND at >= %s AND at < %s + interval '2 months'""", (period, period))["n"]
    pct = lambda a, b: round(int(a) * 100 / int(b), 1) if int(b or 0) else None   # noqa: E731
    kpi = {"actual_read_rate": pct(r["actual"], due), "first_visit_success": pct(r["first_visit_ok"], r["field_visits"]),
           "auto_pass_rate": pct(r["auto"], r["actual"]), "exception_turnaround_h": round(statistics.median(tat), 1) if tat else None,
           "estimated_share": pct(bills["est"], bills["n"]), "rule_precision": pct(int(jobs["corrected"]) + int(jobs["verify_upheld"]), reviewed),
           "reader_accuracy": pct(sum(int(x["readings"]) - int(x["corrected"]) for x in readers), sum(int(x["readings"]) for x in readers)),
           "billing_on_time": on_time, "disputes_per_1000": round(int(disputes) * 1000 / int(bills["n"]), 2) if int(bills["n"] or 0) else None,
           "photo_coverage": pct(r["photos"], r["readings"])}
    stages = [("Accounts due", due), ("Read", r["readings"]), ("Auto-passed", r["auto"]), ("Waiting for approval", r["flagged"]),
              ("Estimated", r["estimated"]), ("Billed", bills["n"])]
    return {"period": period.isoformat(), "cycle": plain(cyc), "due": due, "counts": plain(r), "jobs": plain(jobs), "kpi": kpi, "targets": KPI_TARGETS,
            "stages": [{"stage": a, "n": int(b or 0)} for a, b in stages], "readers": plain(readers), "by_rule": plain(by_rule),
            "precision": plain(precision), "bill_date": bill_date.isoformat(),
            "md_alerts": plain(db.fetch_all("""SELECT r.id, r.acc_no, r.risk_score, r.impact_kes, r.sla_due FROM cis_readings r
                                              WHERE r.period=%s AND r.status='FLAGGED' AND r.level=3 AND r.sla_due < now() ORDER BY r.sla_due LIMIT 20""", (period,)))}


# ------------------------------------------------------------------ Meter Data Gateway
ALERTS = {"LEAK": "Continuous flow (leak)", "REVERSE": "Reverse flow", "TAMPER": "Tamper", "MAGNET": "Magnet detected", "OPEN_CASE": "Case open",
          "LOW_BATTERY": "Low battery"}


def ingest(reads: list, vendor: str | None = None) -> dict:
    """Vendor-neutral intake: each read becomes one standard record (meter, time, register, unit, quality flags, source).
    The billing read is the register value nearest the cycle close; interval data drives alerts only."""
    from . import readings as R
    stored = billed = alerts = 0
    errors = []
    open_cycle = db.fetch_one("SELECT period FROM cis_cycles WHERE status='READING' ORDER BY period DESC LIMIT 1")
    for i, x in enumerate(reads or []):
        try:
            meter = str(x["meter_no"]).strip()
            at = datetime.fromisoformat(str(x["read_at"]).replace("Z", "+00:00"))
            val = float(x["value"])
            unit = (x.get("unit") or "m3").lower()
            if unit in ("l", "litre", "litres", "liters"):
                val = val / 1000
            src = (x.get("source") or "AMI").upper()
            if src not in ("AMI", "AMR"):
                raise ValueError("source must be AMI or AMR")
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"read {i}: {e}")
            continue
        acc = db.fetch_one("SELECT acc_no, meter_no FROM cis_accounts WHERE meter_no=%s", (meter,))
        flags = [f.upper() for f in (x.get("flags") or []) if f]
        with db.connect() as c:
            new = c.execute("""INSERT INTO cis_meter_reads (meter_no, acc_no, read_at, value, unit, flags, source, vendor) VALUES (%s,%s,%s,%s,'m3',%s,%s,%s)
                               ON CONFLICT (meter_no, read_at) DO NOTHING RETURNING id""",
                            (meter, acc and acc["acc_no"], at, val, flags, src, vendor or x.get("vendor"))).fetchone()
            if acc:
                c.execute("UPDATE cis_accounts SET read_source=%s WHERE acc_no=%s AND read_source='MANUAL'", (src, acc["acc_no"]))
                for f in flags:
                    if f in ALERTS and not c.execute("SELECT 1 FROM cis_service_requests WHERE acc_no=%s AND reason=%s AND status IN ('QUEUED','ASSIGNED')",
                                                     (acc["acc_no"], f"SMART_{f}")).fetchone():
                        c.execute("INSERT INTO cis_service_requests (acc_no, meter_no, reason, source, created_by) VALUES (%s,%s,%s,'GATEWAY','gateway')",
                                  (acc["acc_no"], meter, f"SMART_{f}"))
                        alerts += 1
        if not new:
            continue
        stored += 1
        if acc and open_cycle and at.date() >= open_cycle["period"]:
            latest = db.fetch_one("SELECT max(read_at) m FROM cis_meter_reads WHERE meter_no=%s", (meter,))["m"]
            if latest and at >= latest:
                try:
                    R.capture({"period": open_cycle["period"].isoformat(), "acc_no": acc["acc_no"], "cur_rdg": val, "rdg_date": at.date().isoformat(),
                               "captured_at": at.isoformat(), "reader": f"{src.lower()}:{vendor or 'gateway'}", "confirmed": True,
                               "client_uuid": f"{src}-{meter}-{at.isoformat()}"}, "gateway", src)
                    billed += 1
                except HTTPException as e:
                    errors.append(f"{meter}: {e.detail}")
    return {"stored": stored, "billing_reads": billed, "alerts": alerts, "errors": errors[:100]}
