"""CRM dashboards and reports: agent, supervisor and management views, SLA compliance, the WASREB complaints return, escalations."""
import io
from datetime import date, timedelta

from openpyxl import Workbook
from openpyxl.styles import Font

from .. import db
from ..cis.common import plain
from .setup import CHANNELS, OPEN, PAUSED
from .tickets import can, depts_of, sla_state

RESOLVED = ("RESOLVED", "CLOSED")
GROUPS = {"category": "p.name", "subcategory": "s.name", "dept": "coalesce(t.dept,'(none)')", "zone": "coalesce(t.zone,'(none)')",
          "channel": "t.channel", "priority": "t.priority", "officer": "coalesce(t.assigned_to,'(unassigned)')"}


def _restrict(by):
    return "" if can(by, "crm_restricted", "view") else " AND NOT s.restricted"


def dashboard(by: str, days: int = 30) -> dict:
    a = {"open": list(OPEN), "res": list(RESOLVED), "days": days, "me": by, "paused": list(PAUSED)}
    r = _restrict(by)
    base = f"FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id WHERE TRUE{r}"
    kpi = db.fetch_one(f"""SELECT count(*) FILTER (WHERE t.status = ANY(%(open)s)) open_now,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.breached) breached_open,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.warned AND NOT t.breached) at_risk,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.assigned_to IS NULL) unassigned,
            count(*) FILTER (WHERE t.status = ANY(%(paused)s)) awaiting,
            count(*) FILTER (WHERE t.created_at > now() - make_interval(days => %(days)s)) received,
            count(*) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s)) resolved,
            count(*) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s) AND t.resolved_at <= t.resolution_due) resolved_in_time,
            count(*) FILTER (WHERE t.created_at > now() - make_interval(days => %(days)s) AND t.first_response_at IS NOT NULL
                             AND t.first_response_at <= t.first_response_due) fr_in_time,
            count(*) FILTER (WHERE t.created_at > now() - make_interval(days => %(days)s) AND t.first_response_at IS NOT NULL) fr_total,
            count(*) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s) AND t.resolution_code='FIRST_CONTACT') first_contact,
            round(avg(extract(epoch from t.resolved_at - t.created_at)/3600) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s))::numeric, 1) avg_hours,
            round(avg(t.csat_score) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s))::numeric, 2) csat,
            count(*) FILTER (WHERE t.csat_score IS NOT NULL AND t.resolved_at > now() - make_interval(days => %(days)s)) csat_n,
            count(*) FILTER (WHERE t.reopened_count > 0 AND t.resolved_at > now() - make_interval(days => %(days)s)) reopened,
            count(*) FILTER (WHERE lower(t.assigned_to)=lower(%(me)s) AND t.status = ANY(%(open)s)) mine_open,
            count(*) FILTER (WHERE lower(t.assigned_to)=lower(%(me)s) AND t.status = ANY(%(open)s) AND t.breached) mine_breached,
            count(*) FILTER (WHERE lower(t.assigned_to)=lower(%(me)s) AND t.resolved_at > now() - interval '7 days') mine_resolved_7d
            {base}""", a)
    k = plain(kpi)
    k["sla_pct"] = round(k["resolved_in_time"] * 100 / k["resolved"], 1) if k["resolved"] else None
    k["fr_pct"] = round(k["fr_in_time"] * 100 / k["fr_total"], 1) if k["fr_total"] else None
    k["fcr_pct"] = round(k["first_contact"] * 100 / k["resolved"], 1) if k["resolved"] else None
    trend = db.fetch_all(f"""WITH d AS (SELECT generate_series(current_date - (%(days)s - 1), current_date, '1 day')::date d)
        SELECT d.d AS day, (SELECT count(*) {base} AND t.created_at::date = d.d) received,
                        (SELECT count(*) {base} AND t.resolved_at::date = d.d) resolved,
                        (SELECT count(*) {base} AND t.resolved_at::date = d.d AND t.resolved_at <= t.resolution_due) in_time
        FROM d ORDER BY d.d""", a)
    by_cat = db.fetch_all(f"""SELECT p.name category, count(*) FILTER (WHERE t.status = ANY(%(open)s)) open,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.breached) breached,
            count(*) FILTER (WHERE t.created_at > now() - make_interval(days => %(days)s)) received {base} GROUP BY 1 ORDER BY 4 DESC, 1""", a)
    by_dept = db.fetch_all(f"""SELECT coalesce(t.dept,'(none)') dept, count(*) FILTER (WHERE t.status = ANY(%(open)s)) open,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.breached) breached,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.assigned_to IS NULL) unassigned {base} GROUP BY 1 ORDER BY 2 DESC""", a)
    by_channel = db.fetch_all(f"""SELECT t.channel, count(*) n {base} AND t.created_at > now() - make_interval(days => %(days)s) GROUP BY 1 ORDER BY 2 DESC""", a)
    for x in by_channel:
        x["label"] = CHANNELS.get(x["channel"], x["channel"])
    ageing = db.fetch_one(f"""SELECT count(*) FILTER (WHERE now() - t.created_at < interval '1 day') d0,
            count(*) FILTER (WHERE now() - t.created_at >= interval '1 day' AND now() - t.created_at < interval '3 days') d1,
            count(*) FILTER (WHERE now() - t.created_at >= interval '3 days' AND now() - t.created_at < interval '7 days') d3,
            count(*) FILTER (WHERE now() - t.created_at >= interval '7 days' AND now() - t.created_at < interval '14 days') d7,
            count(*) FILTER (WHERE now() - t.created_at >= interval '14 days') d14 {base} AND t.status = ANY(%(open)s)""", a)
    esc = db.fetch_all(f"""SELECT t.escalation_level level, count(*) n {base} AND t.status = ANY(%(open)s) AND t.escalation_level > 0 GROUP BY 1 ORDER BY 1""", a)
    officers = db.fetch_all(f"""SELECT t.assigned_to officer, count(*) FILTER (WHERE t.status = ANY(%(open)s)) open,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.breached) breached,
            count(*) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s)) resolved,
            count(*) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s) AND t.resolved_at <= t.resolution_due) in_time,
            round(avg(t.csat_score) FILTER (WHERE t.resolved_at > now() - make_interval(days => %(days)s))::numeric, 2) csat
            {base} AND t.assigned_to IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 30""", a)
    return {"kpi": k, "trend": plain(trend), "by_category": plain(by_cat), "by_dept": plain(by_dept), "by_channel": plain(by_channel),
            "ageing": plain(ageing), "escalations": plain(esc), "officers": plain(officers), "days": days,
            "supervisor": can(by, "crm_supervise", "view") or can(by, "crm_reports", "view"), "my_depts": depts_of(by)}


def sla_report(by: str, start: date, end: date, group: str = "category") -> dict:
    col = GROUPS.get(group, GROUPS["category"])
    rows = db.fetch_all(f"""SELECT {col} label, count(*) received,
            count(*) FILTER (WHERE t.status = ANY(%(res)s)) resolved,
            count(*) FILTER (WHERE t.status = ANY(%(res)s) AND t.resolved_at <= t.resolution_due) in_time,
            count(*) FILTER (WHERE t.status = ANY(%(open)s)) still_open,
            count(*) FILTER (WHERE t.status = ANY(%(open)s) AND t.breached) open_breached,
            count(*) FILTER (WHERE t.status = 'CANCELLED') cancelled,
            round(avg(extract(epoch from t.resolved_at - t.created_at)/3600)::numeric, 1) avg_hours,
            round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch from t.resolved_at - t.created_at)/3600))::numeric, 1) median_hours,
            round(avg(t.csat_score)::numeric, 2) csat, count(*) FILTER (WHERE t.reopened_count > 0) reopened
        FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id
        WHERE t.created_at::date BETWEEN %(s)s AND %(e)s{_restrict(by)} GROUP BY 1 ORDER BY 2 DESC""",
                        {"res": list(RESOLVED), "open": list(OPEN), "s": start, "e": end})
    for r in rows:
        r["pct"] = round(r["in_time"] * 100 / r["resolved"], 1) if r["resolved"] else None
    tot = {k: sum((r[k] or 0) for r in rows) for k in ("received", "resolved", "in_time", "still_open", "open_breached", "cancelled", "reopened")}
    tot["pct"] = round(tot["in_time"] * 100 / tot["resolved"], 1) if tot["resolved"] else None
    return {"rows": plain(rows), "total": tot, "start": start.isoformat(), "end": end.isoformat(), "group": group, "groups": list(GROUPS)}


def regulator(by: str, start: date, end: date) -> dict:
    """WASREB customer-complaints return: complaints received, resolved and resolved within the charter time, by month and type."""
    rows = db.fetch_all("""SELECT to_char(date_trunc('month', t.created_at), 'YYYY-MM') AS month, p.name category,
            count(*) received, count(*) FILTER (WHERE t.status = ANY(%(res)s)) resolved,
            count(*) FILTER (WHERE t.status = ANY(%(res)s) AND t.resolved_at <= t.resolution_due) in_time,
            count(*) FILTER (WHERE t.status = ANY(%(res)s) AND t.resolved_at > t.created_at + interval '14 days') over_14_days
        FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id
        WHERE t.kind IN ('COMPLAINT','SERVICE') AND t.status <> 'CANCELLED' AND t.created_at::date BETWEEN %(s)s AND %(e)s
        GROUP BY 1, 2 ORDER BY 1, 2""", {"res": list(RESOLVED), "s": start, "e": end})
    months = {}
    for r in rows:
        m = months.setdefault(r["month"], {"month": r["month"], "received": 0, "resolved": 0, "in_time": 0, "over_14_days": 0})
        for k in ("received", "resolved", "in_time", "over_14_days"):
            m[k] += r[k]
    for m in months.values():
        m["pct_resolved"] = round(m["resolved"] * 100 / m["received"], 1) if m["received"] else None
        m["pct_in_time"] = round(m["in_time"] * 100 / m["received"], 1) if m["received"] else None
    return {"rows": plain(rows), "months": list(months.values()), "start": start.isoformat(), "end": end.isoformat(),
            "note": "WASREB indicator: complaints resolved within the service-charter time as a share of complaints received (enquiries excluded)."}


def escalation_log(by: str, days: int = 30) -> list:
    rows = db.fetch_all(f"""SELECT e.*, t.ref, t.priority, t.status, t.assigned_to, t.dept, s.name sub_name FROM crm.escalation e
            JOIN crm.ticket t ON t.id=e.ticket_id JOIN crm.category s ON s.id=t.subcategory_id
            WHERE e.at > now() - make_interval(days => %s){_restrict(by)} ORDER BY e.at DESC LIMIT 500""", (days,))
    return plain(rows)


def acknowledge(esc_id: int, action: str, by: str):
    db.execute("UPDATE crm.escalation SET acknowledged_by=%s, acknowledged_at=now(), action_taken=%s WHERE id=%s", (by, action, esc_id))
    return {"ok": True}


def tickets_xlsx(by: str, start: date, end: date) -> bytes:
    rows = db.fetch_all(f"""SELECT t.ref, t.created_at, t.channel, p.name category, s.name subcategory, t.priority, t.status, t.acc_no, t.contact_name,
            t.contact_phone, t.zone, t.dept, t.assigned_to, t.resolution_due, t.resolved_at, t.breached, t.resolution_code, t.csat_score,
            t.reopened_count, t.escalation_level, t.short_message, t.created_at, t.clock, t.paused_at
        FROM crm.ticket t JOIN crm.category s ON s.id=t.subcategory_id JOIN crm.category p ON p.id=t.category_id
        WHERE t.created_at::date BETWEEN %s AND %s{_restrict(by)} ORDER BY t.id""", (start, end))
    wb = Workbook()
    ws = wb.active
    ws.title = "Tickets"
    cols = ["ref", "created_at", "channel", "category", "subcategory", "priority", "status", "acc_no", "contact_name", "contact_phone", "zone", "dept",
            "assigned_to", "resolution_due", "resolved_at", "breached", "resolution_code", "csat_score", "reopened_count", "escalation_level", "short_message"]
    ws.append([c.replace("_", " ").capitalize() for c in cols] + ["SLA used %"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        vals = [r[c].replace(tzinfo=None) if hasattr(r[c], "tzinfo") and r[c] and r[c].tzinfo else r[c] for c in cols]
        ws.append(vals + [sla_state({**r, "status": r["status"]}).get("pct")])
    for col, w in zip("ABCDEFGHIJKLMNOPQRSTUV", (16, 18, 10, 18, 26, 8, 14, 12, 22, 14, 12, 14, 14, 18, 18, 9, 14, 8, 8, 8, 50, 9)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def default_range():
    e = date.today()
    return e - timedelta(days=89), e
