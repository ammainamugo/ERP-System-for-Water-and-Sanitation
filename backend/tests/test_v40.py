"""v4.0 CRM: SLA clocks, the ticket state machine and the starter configuration."""
import re
from datetime import datetime, timezone

from app.crm import setup as S, sla
from app.crm.tickets import NEXT

CAL = {"hours": sla.DEFAULT_HOURS, "holidays": ["2026-12-12", "2026-12-25", "2026-12-26"]}


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_round_the_clock_and_calendar():
    a = utc(2026, 12, 4, 6, 0)
    assert sla.add_minutes(a, 720, "H24") == utc(2026, 12, 4, 18, 0)
    assert sla.minutes_between(a, utc(2026, 12, 7, 6, 0), "CALENDAR") == 3 * 1440
    assert sla.minutes_between(utc(2026, 12, 7), a, "H24") == 0


def test_business_clock_skips_nights_weekends_and_holidays():
    fri_4pm = datetime(2026, 12, 11, 16, 0, tzinfo=sla.EAT)       # Friday 16:00; Saturday 12th is Jamhuri Day
    due = sla.add_minutes(fri_4pm, 120, "BUSINESS", CAL)            # 1 h Friday + 1 h Monday
    assert due.astimezone(sla.EAT) == datetime(2026, 12, 14, 9, 0, tzinfo=sla.EAT)
    assert sla.minutes_between(fri_4pm, due, "BUSINESS", CAL) == 120
    sat = datetime(2026, 12, 19, 12, 0, tzinfo=sla.EAT)              # Saturday: office closes 13:00
    assert sla.add_minutes(sat, 90, "BUSINESS", CAL).astimezone(sla.EAT) == datetime(2026, 12, 21, 8, 30, tzinfo=sla.EAT)


def test_wasreb_ceiling_counts_business_days():
    start = datetime(2026, 12, 21, 10, 0, tzinfo=sla.EAT)            # Monday before Christmas
    end = sla.add_business_days(start, 14, CAL).astimezone(sla.EAT)
    assert end.date().isoformat() == "2027-01-11" and end.hour == 17   # weekends, 25th and 26th skipped
    assert sla.business_days_between(start, end, CAL) == 14


def test_state_machine_is_closed_and_reachable():
    states = set(S.STATUSES)
    assert set(NEXT) == states and all(set(v) <= states for v in NEXT.values())
    seen, todo = {"NEW"}, ["NEW"]
    while todo:
        for n in NEXT[todo.pop()]:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    assert seen == states
    assert NEXT["CANCELLED"] == () and "RESOLVED" not in NEXT["NEW"]          # a ticket is worked before it is resolved
    assert all(p in S.PENDING_REASONS for p in S.PAUSED)


def test_starter_categories_fit_their_policies():
    pols = {p[0]: p[2] for p in S.SLA_POLICIES}
    depts = {d[0] for d in S.DEPARTMENTS}
    codes = []
    for (pcode, _, _), subs in S.CATEGORIES.items():
        for code, name, pub, prio, dept, slacode, disp, docs, fields, stages, auto, svc, icon in subs:
            codes.append(code)
            assert code.startswith(pcode + "-") and prio in S.PRIORITIES and dept in depts
            assert slacode == "CHANNEL" or slacode in pols, code
            assert set(docs) <= set(S.DOC_TYPES), code
            if stages and slacode != "CHANNEL":
                assert sum(s["limit"] for s in stages) <= pols[slacode], f"{code}: stage limits exceed the policy"
            if stages and slacode == "CHANNEL":
                assert sum(s["limit"] for s in stages) <= min(pols["C12H"], pols["F3D"]) or code.startswith("BIL"), code
    assert len(codes) == len(set(codes))
    assert pols["C12H"] == 720 and pols["F3D"] == 4320 and pols["RC24"] == 1440 and pols["B36"] == 2160 and pols["NS10D"] == 14400


def test_templates_have_both_languages_and_known_placeholders():
    known = {"first_name", "ref", "short_category", "due_date", "ussd", "portal_link", "officer_first_name", "officer_phone_masked", "location",
             "what", "reason_public", "new_due", "resolution_public", "outage_type", "eta"}
    for ev, (en, sw) in S.TEMPLATES.items():
        assert en and sw and en != sw, ev
        for body in (en, sw):
            assert set(re.findall(r"{(\w+)}", body)) <= known, (ev, body)
            assert len(body) <= 320, ev
