"""Closing a month and the health of the ledger (v4.18, general ledger module).

It sits in core because it reads every source that posts (posting_sources: billing, receipts, adjustments; later payables,
payroll ...) as well as the ledger itself.

checklist(month)  what must be true before a month closes; 'bad' items stop the close unless an approver forces it with a reason
close(month)      checks, then closes (no posting of any kind can then land in the month)
reopen(month)     needs a reason; both are logged in the ledger's change log
year(fy)          the twelve months of a financial year with their state, opening balances and year-end journals
health()          one screen of what needs attention across the ledger
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException

from . import posting_sources as S
from .gl import coa, journals, reports
from .gl import posting as P
from .perf import periods


def _item(key: str, level: str, text: str, link: str | None = None, count: int | None = None) -> dict:
    return {"key": key, "level": level, "text": text, "link": link, "count": count}


def checklist(month: date) -> dict:
    m = periods.first_of(month)
    mk = P.month_key(m)
    items = []
    # 1. every source posted and up to date
    for key, src in S.SOURCES.items():
        st = S.status(key, period=m)
        if not st:
            items.append(_item(f"src:{key}", "info", f"{src.label}: nothing this month"))
            continue
        s = st[0]
        lvl = {"UP_TO_DATE": "ok", "CHANGED": "bad", "NOT_POSTED": "bad", "REVERSED": "bad"}[s["state"]]
        txt = {"UP_TO_DATE": f"{src.label}: posted (version {s['version']}) and up to date",
               "CHANGED": f"{src.label}: changed since it was posted: post it again",
               "NOT_POSTED": f"{src.label}: not posted",
               "REVERSED": f"{src.label}: the posting was reversed and not replaced"}[s["state"]]
        if s.get("problem"):
            txt += f" ({s['problem']})"
        items.append(_item(f"src:{key}", lvl, txt, f"/budget/posting?tab=months&src={key}"))
        if s["suspense"]:
            items.append(_item(f"suspense:{key}", "warn", f"{src.label}: KES {s['suspense']:,.2f} went to suspense (no posting rule)",
                               "/budget/posting?tab=rules"))
    # 2. manual journals of the month still open
    open_j = reports.open_journals(m)
    for st, n in open_j.items():
        lvl = "bad" if st == "SUBMITTED" else "warn"
        items.append(_item(f"journals:{st}", lvl, f"{n} journal(s) {st.lower()} for {mk}" +
                           (": approve or send back before closing" if st == "SUBMITTED" else ": submit or cancel them"),
                           f"/finance/ledger?tab=journals&month={mk}&status={st}", n))
    if not open_j:
        items.append(_item("journals", "ok", "No manual journal waiting for this month"))
    # 3. recurring journals due
    due = [t["name"] for t in journals.templates() if m.isoformat() in t["due"]]
    if due:
        items.append(_item("recurring", "warn", f"Recurring journal(s) not made for {mk}: {', '.join(due)}", "/finance/ledger?tab=recurring", len(due)))
    # 4. accruals of the month before reverse into this month (shown so the reversal is expected)
    acc = reports.accruals_posted(_prev(m))
    if acc:
        items.append(_item("accruals", "info", f"{acc} accrual(s) of {P.month_key(_prev(m))} reversed into this month"))
    # 5. earlier months still open
    earlier = _open_before(m)
    if earlier:
        items.append(_item("order", "warn", f"{len(earlier)} earlier month(s) still open (from {P.month_key(earlier[0])}): close months in order",
                           None, len(earlier)))
    # 6. balances to clear
    for no, what in (("P-9999", "Posting suspense"), (coa.setting("opening_difference"), "Opening balance difference")):
        b = reports.balance(no, m)
        if round(b, 2):
            items.append(_item(f"balance:{no}", "warn", f"{what} ({no}) holds KES {b:,.2f} at the end of {mk}",
                               f"/finance/ledger?tab=ledger&account={no}"))
    # 7. the ledger balances
    bal = reports.check_balanced()
    items.append(_item("balanced", "ok" if bal["balanced"] else "bad",
                       "The ledger balances (debits equal credits)" if bal["balanced"] else "The ledger does not balance: call ICT"))
    status = P.period_status(m)
    return {"period": m, "month": mk, "status": status, "items": items,
            "bad": sum(1 for i in items if i["level"] == "bad"), "warn": sum(1 for i in items if i["level"] == "warn")}


def _open_before(m: date) -> list[date]:
    return reports.open_months_before(m)


def _prev(m: date) -> date:
    return date(m.year - (m.month == 1), (m.month - 2) % 12 + 1, 1)


def _months(a: date, b: date) -> list[date]:
    out = []
    while a <= b:
        out.append(a)
        a = date(a.year + (a.month == 12), a.month % 12 + 1, 1)
    return out


def close(month: date, by: str | None, note: str | None = None, force: bool = False) -> dict:
    by = coa._user(by)
    m = periods.first_of(month)
    if P.period_status(m) == "CLOSED":
        raise HTTPException(409, f"{P.month_key(m)} is already closed")
    c = checklist(m)
    if c["bad"] and not force:
        raise HTTPException(409, {"message": f"{c['bad']} item(s) must be cleared before {c['month']} closes", "checklist": c})
    if force and c["bad"] and not (note or "").strip():
        raise HTTPException(400, "Closing with open items needs a reason")
    P.set_period(m, "CLOSED", by, note)
    coa.log(by, "PERIOD_CLOSE", f"period:{c['month']}", {"note": note, "forced": bool(force and c["bad"]),
                                                          "open_items": [i["text"] for i in c["items"] if i["level"] in ("bad", "warn")]})
    return checklist(m)


def reopen(month: date, by: str | None, note: str | None) -> dict:
    by = coa._user(by)
    if not (note or "").strip():
        raise HTTPException(400, "Say why the month is reopened")
    m = periods.first_of(month)
    if P.period_status(m) != "CLOSED":
        raise HTTPException(409, f"{P.month_key(m)} is not closed")
    P.set_period(m, "OPEN", by, note)
    coa.log(by, "PERIOD_REOPEN", f"period:{P.month_key(m)}", {"note": note})
    return checklist(m)


def year(fy: int) -> dict:
    f = reports.year_facts(fy)
    pl = journals.pl_balances(fy)
    return {"fy": fy, "label": periods.fy_label(fy), "months": f["months"], "opening_and_close": f["special"],
            "pl_open": sum(float(r["net"]) for r in pl), "pl_accounts_open": len({r["account_no"] for r in pl}),
            "settings": coa.account_settings(), "bc_opening_loaded": f["bc_opening_loaded"]}


def health() -> dict:
    """What needs attention across the ledger, most urgent first."""
    items = []
    bal = reports.check_balanced()
    items.append(_item("balanced", "ok" if bal["balanced"] else "bad",
                       f"Ledger balances: debits KES {bal['debit']:,.2f} = credits KES {bal['credit']:,.2f}" if bal["balanced"]
                       else "The ledger does not balance: call ICT"))
    for key, src in S.SOURCES.items():
        st = S.status(key, S.default_since())
        bad = [s for s in st if s["state"] != "UP_TO_DATE" and not s["closed"]]
        items.append(_item(f"src:{key}", "warn" if bad else "ok",
                           f"{src.label}: {len(bad)} month(s) not posted or changed ({', '.join(P.month_key(s['period']) for s in bad[:6])})" if bad
                           else f"{src.label}: every month posted and up to date", f"/budget/posting?tab=months&src={key}", len(bad)))
        bad_rules = [s for s in st if s.get("problem")]
        if bad_rules:
            items.append(_item(f"problem:{key}", "bad", f"{src.label}: {len(bad_rules)} month(s) cannot post: {bad_rules[0]['problem']}",
                               f"/budget/posting?tab=months&src={key}", len(bad_rules)))
    for st, n in reports.open_journals().items():
        items.append(_item(f"journals:{st}", "warn" if st == "SUBMITTED" else "info",
                           f"{n} journal(s) {st.lower()}", f"/finance/ledger?tab=journals&status={st}", n))
    due = sum(len(t["due"]) for t in journals.templates())
    if due:
        items.append(_item("recurring", "warn", f"{due} recurring journal(s) due and not made", "/finance/ledger?tab=recurring", due))
    for no, what in (("P-9999", "Posting suspense"), (coa.setting("opening_difference"), "Opening balance difference")):
        b = reports.balance(no)
        if round(b, 2):
            items.append(_item(f"balance:{no}", "warn", f"{what} ({no}) holds KES {b:,.2f}", f"/finance/ledger?tab=ledger&account={no}"))
    used = reports.provisional_in_use()
    if used:
        items.append(_item("provisional", "info", f"{len(used)} provisional account(s) still used by posting rules: " +
                           ", ".join(f"{p['account_no']} {p['name'].replace(' (provisional)', '')}" for p in used[:6]) +
                           ". Give each its Business Central number.", "/finance/ledger?tab=chart", len(used)))
    unmapped = reports.unmapped_with_postings()
    if unmapped:
        items.append(_item("unmapped", "warn", f"{len(unmapped)} account(s) with postings have no PSASB line: {', '.join(unmapped[:8])}",
                           "/budget/gl", len(unmapped)))
    today = periods.first_of(date.today())
    old_open = _open_before(_prev(today))
    if old_open:
        items.append(_item("periods", "info", f"{len(old_open)} month(s) more than a month old are still open (from {P.month_key(old_open[0])})",
                           "/finance/ledger?tab=close", len(old_open)))
    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    items.sort(key=lambda i: order[i["level"]])
    tot = reports.summary()
    return {"items": items, "summary": tot, "bad": sum(1 for i in items if i["level"] == "bad"), "warn": sum(1 for i in items if i["level"] == "warn")}
