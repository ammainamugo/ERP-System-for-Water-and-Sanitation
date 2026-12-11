"""Debt collection and disconnections.

Debt collection follows current practice in utility and consumer collections:
* segment debtors by value at risk (balance x a transparent risk score) so staff time goes to the accounts that
  need a person, while low-risk accounts get automated prompts and are left to pay ("self-cure");
* prompt the customer to pay in full or at least a stated part, with the paybill and account in the message, or an
  M-Pesa PIN prompt (STK push) for the amount chosen;
* promises to pay and "current bill + arrears" payment plans, monitored automatically against receipts;
* escalation: reminder -> overdue -> final notice -> disconnection order -> reconnection on payment or plan.
"""
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import config, db, refdata
from .common import balances, need_user, plain, save_setting, setting
from .messaging import mpesa_configured, phone254, queue_sms, sms_configured, stk_push

DEFAULT_DEBT = {
    "min_balance": 500,          # below this an account is not chased
    "partial_pct": 25,           # partial payment asked for: at least this % of the balance (or the current bill if more)
    "notice_days": 14,           # final notice period before a disconnection order
    "disconnect_months": 3,      # arrears (in months of average bill) that make an account a disconnection candidate
    "disconnect_no_pay_days": 60,
    "plan_max_months": 6,
    "plan_min_down_pct": 20,
    "reconnect_balance_max": 0,  # reconnect when the balance is at or below this (or a plan is active)
    "templates": {
        "reminder": "Dear {name}, your {company} water account {acc} has a balance of KES {balance}. Pay in full, or at least KES {partial} today, via M-Pesa Paybill {paybill}, account {acc}. Thank you.",
        "overdue": "{name}, account {acc} is overdue: KES {balance} ({months} months of bills). Please pay KES {balance}, or at least KES {partial} now, Paybill {paybill} acc {acc}. Call {phone} to agree a plan.",
        "final": "FINAL NOTICE: {name}, account {acc} owes KES {balance}. Water will be disconnected after {due} unless you pay (Paybill {paybill}, acc {acc}) or agree a payment plan. Call {phone}.",
        "plan_offer": "{name}, you can clear KES {balance} on account {acc} in monthly instalments of about KES {instalment} plus your monthly bill. Call {phone} or visit our office to agree.",
        "promise": "Thank you {name}. We have noted your promise to pay KES {amount} by {due} for account {acc}. Paybill {paybill}, account {acc}.",
        "plan": "{name}, your payment plan {plan} for account {acc} is active: KES {instalment} per month for {n} months, first due {first}, plus your monthly bill.",
        "reconnected": "{name}, payment received. Account {acc} is scheduled for reconnection.",
    },
}
# which statuses are chased, disconnected or closed comes from Settings → Account statuses


def settings():
    s = {**DEFAULT_DEBT, **(setting("debt") or {})}
    s["templates"] = {**DEFAULT_DEBT["templates"], **((setting("debt") or {}).get("templates") or {})}
    return s


def save_settings(body: dict, by):
    cur = settings()
    new = {k: body.get(k, cur[k]) for k in DEFAULT_DEBT}
    save_setting("debt", new, need_user(by))
    return settings()


def _fmt(v):
    return f"{float(v):,.0f}"


def render(tpl: str, **kw) -> str:
    c = config.COMPANY
    base = {"company": c["short"].title().replace("& ", "& ").split(" Company")[0], "paybill": c["paybill"], "phone": c["phone"]}
    try:
        return tpl.format(**{**base, **kw})
    except (KeyError, IndexError) as e:
        raise HTTPException(400, f"The message template uses an unknown field: {e}") from e


# ------------------------------------------------------------------ segmentation
SEGMENTS = {
    "PLAN": "On a plan or promise — monitor",
    "SELF_CURE": "Self-cure — automated reminder",
    "EARLY": "Early arrears — prompt to pay (full or part)",
    "LATE": "Late arrears — call / visit, offer a plan",
    "DISCONNECT": "Disconnection candidate",
    "DISCONNECTED": "Disconnected — recover",
    "INACTIVE": "Closed / dormant — recovery or write-off review",
}


def portfolio(segment: str = "", zone: str = "", q: str = "", limit: int = 500, only: list | None = None):
    """Every account owing at least the minimum, with arrears in months, risk score, value at risk and the
    recommended next action."""
    s = settings()
    bal = balances(only)
    owing = {a: b for a, b in bal.items() if float(b["balance"]) >= float(s["min_balance"]) or only}
    accs = {r["acc_no"]: r for r in db.fetch_all("""SELECT acc_no, name, status, zone, route, category, mobile, service FROM cis_accounts
                                                    WHERE acc_no = ANY(%s)""", (list(owing),))}
    # average monthly bill: last 6 periodic invoices here, else the last 6 listing months
    avg = {r["acc_no"]: float(r["a"]) for r in db.fetch_all(
        """SELECT acc_no, avg(t) a FROM (SELECT acc_no, period, coalesce(total_bill, water+sewer+sanitation_levy+coalesce(meter_rent,0)) t,
                  row_number() OVER (PARTITION BY acc_no ORDER BY period DESC) k FROM billing_listing
                  WHERE stage='POSTED' AND acc_no = ANY(%s)) x WHERE k <= 6 AND t > 0 GROUP BY 1""", (list(owing),))}
    for r in db.fetch_all("""SELECT acc_no, avg(amount) a FROM (SELECT acc_no, amount, row_number() OVER (PARTITION BY acc_no ORDER BY period DESC) k
                             FROM cis_invoices WHERE kind='PERIODIC' AND status <> 'CANCELLED' AND acc_no = ANY(%s)) x WHERE k <= 6 GROUP BY 1""",
                          (list(owing),)):
        avg[r["acc_no"]] = float(r["a"])
    since = date.today() - timedelta(days=183)
    paid_months = {r["acc_no"]: r["n"] for r in db.fetch_all(
        """SELECT acc_no, count(DISTINCT date_trunc('month', d)) n FROM (
             SELECT acc_no, rcpt_date d FROM collections WHERE rcpt_date >= %s AND acc_no = ANY(%s)
             UNION ALL SELECT acc_no, paid_at::date FROM cis_payments WHERE status='POSTED' AND amount > 0 AND paid_at >= %s AND acc_no = ANY(%s)) x
           GROUP BY 1""", (since, list(owing), since, list(owing)))}
    ever_paid = {r["acc_no"]: r["d"] for r in db.fetch_all(
        """SELECT acc_no, max(d) d FROM (SELECT acc_no, max(rcpt_date) d FROM collections WHERE acc_no = ANY(%s) GROUP BY 1
             UNION ALL SELECT acc_no, max(paid_at)::date FROM cis_payments WHERE status='POSTED' AND amount > 0 AND acc_no = ANY(%s) GROUP BY 1) x
           GROUP BY 1""", (list(owing), list(owing)))}
    broken = {r["acc_no"]: r["n"] for r in db.fetch_all(
        "SELECT acc_no, count(*) n FROM cis_promises WHERE status IN ('BROKEN','PARTIAL') AND created_at > now() - interval '12 months' GROUP BY 1")}
    on_plan = {r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_payment_plans WHERE status IN ('ACTIVE','PENDING')")} | \
              {r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_promises WHERE status='OPEN' AND due_date >= current_date")}
    disc = {r["acc_no"]: r["status"] for r in db.fetch_all("SELECT acc_no, status FROM cis_disconnections WHERE status IN ('NOTICE','ORDERED','DISCONNECTED','RECONNECT')")}
    last_action = {r["acc_no"]: r for r in db.fetch_all(
        "SELECT DISTINCT ON (acc_no) acc_no, kind, outcome, at FROM cis_debt_actions ORDER BY acc_no, at DESC")}
    today = date.today()
    out = []
    for acc, b in owing.items():
        a = accs.get(acc)
        if not a or (zone and a["zone"] != zone):
            continue
        if q and q.lower() not in f"{acc} {a['name']} {a['mobile'] or ''}".lower():
            continue
        balance = float(b["balance"])
        bill = avg.get(acc) or 0.0
        months = round(balance / bill, 1) if bill > 0 else None
        lp = ever_paid.get(acc) or b["last_paid"]
        days = (today - lp).days if lp else 999
        pm = paid_months.get(acc, 0)
        br = broken.get(acc, 0)
        risk = min(40, (months if months is not None else 6) * 6) + min(25, days / 6) + (6 - min(pm, 6)) * 3 + min(16, br * 8)
        if acc in on_plan:
            risk -= 10
        risk = int(max(0, min(100, round(risk))))
        status = (a["status"] or "").upper()
        st = refdata.status(status)
        if not st.get("pursue_debt"):
            seg = "INACTIVE"
        elif st.get("grp") == "DISCONNECTED" or disc.get(acc) == "DISCONNECTED":
            seg = "DISCONNECTED"
        elif acc in on_plan:
            seg = "PLAN"
        elif (months or 0) >= float(s["disconnect_months"]) and days >= int(s["disconnect_no_pay_days"]):
            seg = "DISCONNECT"
        elif (months is not None and months <= 1.5) and risk < 40:
            seg = "SELF_CURE"
        elif months is not None and months <= float(s["disconnect_months"]):
            seg = "EARLY"
        else:
            seg = "LATE"
        if segment and seg != segment:
            continue
        partial = max(bill, balance * float(s["partial_pct"]) / 100)
        partial = round(min(balance, partial) / 50) * 50 or round(balance)
        la = last_action.get(acc)
        out.append({"acc_no": acc, "name": a["name"], "status": a["status"], "zone": a["zone"], "route": a["route"], "category": a["category"],
                    "mobile": a["mobile"], "has_phone": bool(phone254(a["mobile"])), "balance": balance, "avg_bill": round(bill, 2),
                    "months": months, "last_paid": lp, "days_since_paid": None if days == 999 else days, "paid_months_6": pm,
                    "broken_promises": br, "risk": risk, "var": round(balance * risk / 100, 2), "segment": seg, "partial": partial,
                    "disconnection": disc.get(acc), "last_action": plain(la) if la else None})
    out.sort(key=lambda r: -r["var"])
    summary = {}
    for r in out:
        x = summary.setdefault(r["segment"], {"segment": r["segment"], "label": SEGMENTS[r["segment"]], "n": 0, "balance": 0.0, "var": 0.0})
        x["n"] += 1; x["balance"] += r["balance"]; x["var"] += r["var"]
    return {"rows": plain(out[:limit]), "total": len(out), "summary": sorted(summary.values(), key=lambda x: -x["var"]),
            "segments": SEGMENTS, "settings": s, "sms_configured": sms_configured(),
            "mpesa_configured": mpesa_configured()}


def account_debt(acc_no: str):
    from .accounts import balance
    s = settings()
    p = portfolio(limit=5, only=[acc_no])
    row = next((r for r in p["rows"] if r["acc_no"] == acc_no), None)
    return {"account": row, "balance": balance(acc_no),
            "actions": plain(db.fetch_all("SELECT * FROM cis_debt_actions WHERE acc_no=%s ORDER BY at DESC LIMIT 50", (acc_no,))),
            "promises": plain(db.fetch_all("SELECT * FROM cis_promises WHERE acc_no=%s ORDER BY id DESC LIMIT 20", (acc_no,))),
            "plans": plain(db.fetch_all("SELECT * FROM cis_payment_plans WHERE acc_no=%s ORDER BY id DESC LIMIT 10", (acc_no,))),
            "requests": plain(db.fetch_all("SELECT * FROM cis_payment_requests WHERE acc_no=%s ORDER BY id DESC LIMIT 10", (acc_no,))),
            "settings": s}


# ------------------------------------------------------------------ prompts
def prompt(body: dict, by):
    """Prompt customers to pay: SMS with full and partial amounts and/or an M-Pesa PIN prompt (STK push).
    body: accounts[{acc_no, amount?}] or acc_nos[], template, channel SMS|STK|BOTH, amount_kind FULL|PARTIAL|CUSTOM"""
    by = need_user(by)
    s = settings()
    tpl_key = body.get("template") or "reminder"
    tpl = body.get("message") or s["templates"].get(tpl_key)
    if not tpl:
        raise HTTPException(400, "Unknown message template")
    channel = (body.get("channel") or "SMS").upper()
    accs = body.get("accounts") or [{"acc_no": a} for a in body.get("acc_nos") or []]
    if not accs:
        raise HTTPException(400, "Choose the accounts")
    if len(accs) > 5000:
        raise HTTPException(400, "At most 5,000 accounts at a time")
    info = {r["acc_no"]: r for r in portfolio(limit=100000, only=[x["acc_no"] for x in accs])["rows"]}
    sms = stk = skipped = 0
    stk_results = []
    due = (date.today() + timedelta(days=int(s["notice_days"]))).strftime("%d %b %Y")
    with db.connect() as c:
        for x in accs:
            r = info.get(x["acc_no"])
            if not r:
                skipped += 1
                continue
            phone = phone254(x.get("phone") or r["mobile"])
            if not phone:
                skipped += 1
                c.execute("INSERT INTO cis_debt_actions (acc_no, kind, outcome, note, by_user, campaign) VALUES (%s,'SMS','NO_PHONE',%s,%s,%s)",
                          (r["acc_no"], "no valid mobile number", by, body.get("campaign")))
                continue
            kind = (body.get("amount_kind") or "FULL").upper()
            amount = float(x.get("amount") or (r["partial"] if kind == "PARTIAL" else r["balance"]))
            inst = round(r["balance"] / max(1, int(s["plan_max_months"])) / 50) * 50
            msg = render(tpl, name=(r["name"] or "Customer").split(" ")[0].title(), acc=r["acc_no"], balance=_fmt(r["balance"]),
                         partial=_fmt(r["partial"]), months=r["months"] or "-", due=due, instalment=_fmt(inst), amount=_fmt(amount))
            if channel in ("SMS", "BOTH"):
                queue_sms(c, phone, msg, r["acc_no"], tpl_key, by)
                c.execute("INSERT INTO cis_debt_actions (acc_no, kind, message, amount, outcome, by_user, campaign) VALUES (%s,'SMS',%s,%s,'SENT',%s,%s)",
                          (r["acc_no"], msg, r["balance"], by, body.get("campaign")))
                sms += 1
            if channel in ("STK", "BOTH"):
                res = _stk(c, r["acc_no"], phone, amount, kind, by)
                stk_results.append(res)
                stk += 1
    out = {"sms": sms, "stk": stk, "skipped": skipped}
    from .messaging import send_queued
    if sms and sms_configured():
        out["sent"] = send_queued()
    out["note"] = None if sms_configured() or not sms else "SMS is not configured yet: the messages are in the outbox (export them for your bulk-SMS portal, or set AT_USERNAME / AT_API_KEY)."
    if stk and not mpesa_configured():
        out["stk_note"] = "M-Pesa is not configured yet: payment prompts were recorded but not sent (set the MPESA_* values in .env)."
    return out


def _stk(c, acc, phone, amount, kind, by):
    rid = c.execute("INSERT INTO cis_payment_requests (acc_no, phone, amount, kind, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (acc, phone, amount, kind, by)).fetchone()[0]
    if not mpesa_configured():
        c.execute("UPDATE cis_payment_requests SET status='NOT_CONFIGURED', updated_at=now() WHERE id=%s", (rid,))
        c.execute("INSERT INTO cis_debt_actions (acc_no, kind, amount, outcome, note, by_user) VALUES (%s,'STK',%s,'NOT_SENT','M-Pesa not configured',%s)",
                  (acc, amount, by))
        return {"id": rid, "status": "NOT_CONFIGURED"}
    try:
        res = stk_push(phone, amount, acc)
        ok = str(res.get("ResponseCode")) == "0"
        c.execute("UPDATE cis_payment_requests SET status=%s, checkout_id=%s, result=%s, updated_at=now() WHERE id=%s",
                  ("SENT" if ok else "FAILED", res.get("CheckoutRequestID"), res.get("ResponseDescription") or str(res)[:300], rid))
        c.execute("INSERT INTO cis_debt_actions (acc_no, kind, amount, outcome, by_user) VALUES (%s,'STK',%s,%s,%s)", (acc, amount, "SENT" if ok else "FAILED", by))
        return {"id": rid, "status": "SENT" if ok else "FAILED", "detail": res.get("ResponseDescription")}
    except Exception as e:  # noqa: BLE001
        c.execute("UPDATE cis_payment_requests SET status='FAILED', result=%s, updated_at=now() WHERE id=%s", (str(e)[:300], rid))
        return {"id": rid, "status": "FAILED", "detail": str(e)[:200]}


def pay_prompt(body: dict, by):
    """One customer, now (office or phone app): M-Pesa PIN prompt for the full balance or a part."""
    by = need_user(by)
    acc = body.get("acc_no")
    phone = phone254(body.get("phone"))
    if not phone:
        raise HTTPException(400, "Enter a valid Safaricom number (07xx xxx xxx)")
    amount = float(body.get("amount") or 0)
    if amount < 1:
        raise HTTPException(400, "Enter the amount")
    with db.connect() as c:
        r = _stk(c, acc, phone, amount, body.get("kind") or "CUSTOM", by)
    if r["status"] == "NOT_CONFIGURED":
        r["message"] = (f"M-Pesa is not connected yet, so no prompt was sent. Ask the customer to pay via Paybill "
                        f"{config.COMPANY['paybill']}, account {acc}, KES {amount:,.0f}.")
    return r


def log_action(body: dict, by):
    by = need_user(by)
    if body.get("kind") not in ("CALL", "VISIT", "LETTER", "NOTE", "SMS", "WHATSAPP", "EMAIL"):
        raise HTTPException(400, "Choose the kind of contact")
    db.execute("INSERT INTO cis_debt_actions (acc_no, kind, message, outcome, note, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
               (body["acc_no"], body["kind"], body.get("message"), body.get("outcome"), body.get("note"), by))
    return {"ok": True}


# ------------------------------------------------------------------ promises and plans
def promise(body: dict, by):
    by = need_user(by)
    amt = float(body.get("amount") or 0)
    due = date.fromisoformat(str(body.get("due_date"))[:10]) if body.get("due_date") else None
    if amt <= 0 or not due:
        raise HTTPException(400, "Enter the amount and the date promised")
    if due < date.today() or due > date.today() + timedelta(days=45):
        raise HTTPException(400, "A promise must fall within the next 45 days")
    acc = db.fetch_one("SELECT name, mobile FROM cis_accounts WHERE acc_no=%s", (body["acc_no"],))
    if not acc:
        raise HTTPException(404, "Account not found")
    with db.connect() as c:
        pid = c.execute("INSERT INTO cis_promises (acc_no, amount, due_date, made_via, created_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                        (body["acc_no"], amt, due, body.get("made_via") or "CALL", by)).fetchone()[0]
        c.execute("INSERT INTO cis_debt_actions (acc_no, kind, amount, outcome, note, by_user) VALUES (%s,%s,%s,'PROMISED',%s,%s)",
                  (body["acc_no"], body.get("made_via") or "CALL", amt, f"promise to pay by {due}", by))
        if body.get("confirm_sms", True):
            queue_sms(c, acc["mobile"], render(settings()["templates"]["promise"], name=(acc["name"] or "").split(" ")[0].title(),
                                               amount=_fmt(amt), due=due.strftime("%d %b"), acc=body["acc_no"]), body["acc_no"], "promise", by)
    return {"id": pid}


def _paid_since(acc_no: str, since: datetime) -> float:
    a = db.fetch_one("SELECT coalesce(sum(amount),0) s FROM cis_payments WHERE acc_no=%s AND status='POSTED' AND amount > 0 AND paid_at >= %s",
                     (acc_no, since))["s"]
    b = db.fetch_one("""SELECT coalesce(sum(amount),0) s FROM collections WHERE acc_no=%s AND rcpt_date >= %s AND origin='FILE'
                        AND coalesce(rcpt_code,'') NOT IN (SELECT reference FROM cis_payments WHERE reference IS NOT NULL)""", (acc_no, since.date()))["s"]
    return float(a) + float(b)


def refresh_promises(acc_no: str | None = None):
    rows = db.fetch_all("SELECT * FROM cis_promises WHERE status='OPEN'" + (" AND acc_no=%s" if acc_no else ""), (acc_no,) if acc_no else None)
    for p in rows:
        paid = _paid_since(p["acc_no"], p["created_at"])
        if paid >= float(p["amount"]) - 0.5:
            st = "KEPT"
        elif p["due_date"] < date.today():
            st = "PARTIAL" if paid > 0 else "BROKEN"
        else:
            st = "OPEN"
        db.execute("UPDATE cis_promises SET status=%s, paid_amount=%s, checked_at=now() WHERE id=%s", (st, paid, p["id"]))


def plan_quote(acc_no: str, down: float | None, months: int | None):
    from .accounts import balance
    s = settings()
    bal = balance(acc_no)["balance"]
    if bal <= 0:
        raise HTTPException(400, "The account owes nothing")
    months = int(months or s["plan_max_months"])
    if months < 1 or months > int(s["plan_max_months"]):
        raise HTTPException(400, f"Plans run for 1 to {s['plan_max_months']} months")
    min_down = round(bal * float(s["plan_min_down_pct"]) / 100, 2)
    down = float(down if down not in (None, "") else min_down)
    if down < min_down - 0.5:
        raise HTTPException(400, f"The down payment must be at least KES {min_down:,.0f} ({s['plan_min_down_pct']}%)")
    inst = round((bal - down) / months, 2)
    return {"balance": bal, "down_payment": down, "min_down": min_down, "months": months, "instalment": inst}


def create_plan(body: dict, by):
    """v4.2: an arrangement is offered through the collections wizard (segment policy, customer acceptance, approval by amount)."""
    from .collections import arrangement_create
    return arrangement_create(body, by)


def decide_plan(pid: int, approve_: bool, note: str | None, by):
    from .collections import arrangement_decide
    return arrangement_decide(pid, approve_, note, by)


def refresh_plans(acc_no: str | None = None):
    """v4.2: arrangements are monitored by the collections module (grace days, warnings, default, earned waiver)."""
    from .collections import refresh_plans as rp
    return rp(acc_no)


def plans(status: str = ""):
    refresh_plans()
    w, a = ("p.status=%s", [status]) if status else ("TRUE", [])
    rows = db.fetch_all(f"""SELECT p.*, c.name, (SELECT coalesce(sum(paid),0) FROM cis_plan_installments i WHERE i.plan_id=p.id) paid,
                                   (SELECT count(*) FROM cis_plan_installments i WHERE i.plan_id=p.id AND i.status='LATE') late
                            FROM cis_payment_plans p LEFT JOIN cis_accounts c USING (acc_no) WHERE {w} ORDER BY p.id DESC LIMIT 300""", a)
    return plain(rows)


def promises(status: str = ""):
    refresh_promises()
    w, a = ("p.status=%s", [status]) if status else ("TRUE", [])
    return plain(db.fetch_all(f"""SELECT p.*, c.name, c.mobile FROM cis_promises p LEFT JOIN cis_accounts c USING (acc_no)
                                  WHERE {w} ORDER BY p.due_date DESC LIMIT 300""", a))


def plan_detail(pid: int):
    refresh_plans()
    p = db.fetch_one("SELECT p.*, c.name FROM cis_payment_plans p LEFT JOIN cis_accounts c USING (acc_no) WHERE p.id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Plan not found")
    return {"plan": plain(p), "installments": plain(db.fetch_all("SELECT * FROM cis_plan_installments WHERE plan_id=%s ORDER BY n", (pid,)))}


def outbox(status: str = "", limit: int = 500):
    w, a = ("status=%s", [status]) if status else ("TRUE", [])
    return plain(db.fetch_all(f"SELECT * FROM cis_sms_outbox WHERE {w} ORDER BY id DESC LIMIT %s", (*a, limit)))


# ------------------------------------------------------------------ disconnections
def disconnections(status: str = "", q: str = "", assigned_to: str = ""):
    w, a = ["TRUE"], []
    if status == "OPEN":
        w.append("d.status IN ('NOTICE','ORDERED','RECONNECT')")
    elif status:
        w.append("d.status=%s"); a.append(status)
    if assigned_to:
        w.append("lower(d.assigned_to)=lower(%s)"); a.append(assigned_to)
    if q:
        w.append("(d.acc_no ILIKE %s OR c.name ILIKE %s OR d.order_no ILIKE %s)"); a += [f"%{q}%"] * 3
    rows = db.fetch_all(f"""SELECT d.*, c.name, c.zone, c.route, c.plot_no, c.landmark, c.meter_no, c.mobile, c.latitude acc_lat, c.longitude acc_lon
                            FROM cis_disconnections d LEFT JOIN cis_accounts c USING (acc_no) WHERE {' AND '.join(w)} ORDER BY d.id DESC LIMIT 1000""", a)
    acc = [r["acc_no"] for r in rows]
    bal = balances(acc) if acc else {}
    for r in rows:
        r["balance_now"] = float(bal[r["acc_no"]]["balance"]) if r["acc_no"] in bal else None
    counts = db.fetch_all("SELECT status, count(*) n FROM cis_disconnections GROUP BY 1")
    return {"rows": plain(rows), "counts": {r["status"]: r["n"] for r in counts}}


def notices(body: dict, by):
    """v4.2: final notices are checked against the notice rules (collections.issue_notices)."""
    from .collections import issue_notices
    return issue_notices(body, by)


def order(body: dict, by):
    """v4.2: orders are re-checked for eligibility and the check is kept with the order."""
    from .collections import order_orders
    return order_orders(body, by)


def execute(did: int, body: dict, by):
    """v4.2: the field step lives in collections.field_execute (live re-check, seal, photos, geofence, outcome codes)."""
    from .collections import field_execute
    b = dict(body)
    if (b.get("action") or "").upper() == "NOT_DONE":
        b["action"] = "OUTCOME"
        b["outcome_code"] = b.get("outcome_code") or "NO_ACCESS"
    return field_execute(did, b, by)


def cancel_order(did: int, reason: str, by):
    from .collections import cancel
    return cancel(did, {"code": "OTHER", "note": reason}, by)


def request_reconnection(did: int, by, conn=None, auto=False):
    from .collections import request_reconnection as rr
    return rr(did, by, auto=auto)


def after_payment(acc_no: str, by):
    """Called on every receipt or arrangement: promises are re-checked, then the collections module cancels notices of
    accounts that paid, sends cleared disconnected accounts for reconnection (24-hour clock) and re-scores the case."""
    try:
        refresh_promises(acc_no)
        from .collections import after_payment as ap
        ap(acc_no, by)
    except Exception as e:  # noqa: BLE001  a receipt must never fail because of follow-up work
        import logging
        logging.getLogger("collections").warning("after_payment %s: %s", acc_no, e)


def mpesa_stk_callback(body: dict):
    """Daraja STK result: a successful payment is receipted automatically."""
    from .customers import receipt
    cb = (body.get("Body") or {}).get("stkCallback") or {}
    req = db.fetch_one("SELECT * FROM cis_payment_requests WHERE checkout_id=%s", (cb.get("CheckoutRequestID"),))
    if not req:
        return {"ResultCode": 0, "ResultDesc": "unknown request ignored"}
    if str(cb.get("ResultCode")) != "0":
        db.execute("UPDATE cis_payment_requests SET status='FAILED', result=%s, updated_at=now() WHERE id=%s", (cb.get("ResultDesc"), req["id"]))
        return {"ResultCode": 0, "ResultDesc": "noted"}
    if req["status"] == "PAID":                                   # Daraja retries: never receipt the same prompt twice
        return {"ResultCode": 0, "ResultDesc": "already receipted"}
    items = {i.get("Name"): i.get("Value") for i in ((cb.get("CallbackMetadata") or {}).get("Item") or [])}
    try:
        paid = float(items.get("Amount") if items.get("Amount") is not None else req["amount"])
    except (TypeError, ValueError):
        paid = -1.0
    if abs(paid - float(req["amount"] or 0)) > 0.5:               # v4.11.1: a prompt is paid for exactly what was asked
        from .exceptions import record
        record("MPESA_PROMPT", "AMOUNT_MISMATCH", items.get("Amount"), items.get("MpesaReceiptNumber"), None,
               str(items.get("PhoneNumber") or req["phone"]), req["acc_no"], None,
               f"prompt for KES {float(req['amount'] or 0):,.2f} answered with {items.get('Amount')}", body, "M-PESA")
        db.execute("UPDATE cis_payment_requests SET status='CHECK', result=%s, updated_at=now() WHERE id=%s",
                   (f"amount mismatch: {items.get('Amount')}", req["id"]))
        return {"ResultCode": 0, "ResultDesc": "Accepted (kept for reconciliation)"}
    ap = db.fetch_one("SELECT id, acc_no FROM cis_applications WHERE app_no=%s", (req["acc_no"],)) if str(req["acc_no"]).startswith("NC") else None
    try:
        receipt({"acc_no": ap["acc_no"] if ap else req["acc_no"], "application_id": ap["id"] if ap else None, "amount": items.get("Amount") or req["amount"], "method": "MPESA",
                 "reference": items.get("MpesaReceiptNumber"), "phone": str(items.get("PhoneNumber") or req["phone"]),
                 "note": "M-Pesa prompt"}, None, request_id=req["id"])
    except HTTPException as e:
        db.execute("UPDATE cis_payment_requests SET result=%s WHERE id=%s", (str(e.detail), req["id"]))
        if "already been receipted" not in str(e.detail):
            from .exceptions import record
            record("MPESA_PROMPT", "RECEIPT_FAILED", items.get("Amount") or req["amount"], items.get("MpesaReceiptNumber"), None,
                   str(items.get("PhoneNumber") or req["phone"]), req["acc_no"], None, str(e.detail), body, "M-PESA")
    db.execute("UPDATE cis_payment_requests SET status='PAID', result=%s, updated_at=now() WHERE id=%s", (items.get("MpesaReceiptNumber"), req["id"]))
    return {"ResultCode": 0, "ResultDesc": "Accepted"}


def _c2b_exception(body: dict, reason: str, detail: str):
    from .exceptions import record
    record("MPESA_PAYBILL", reason, body.get("TransAmount"), body.get("TransID"),
           " ".join(x for x in (body.get("FirstName"), body.get("MiddleName"), body.get("LastName")) if x) or None,
           body.get("MSISDN"), body.get("BillRefNumber"), None, detail, body, "M-PESA")
