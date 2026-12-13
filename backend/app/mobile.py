"""Employee mobile app (v4.4): one API for the phone, every feature switched on by the rights the administrator gives
the person's profile (and the 'Employee mobile app' right itself). Devices are registered and can be blocked."""
import json

from fastapi import APIRouter, Header, HTTPException, Request

from . import db
from .auth import core as auth
from .cis.common import plain

router = APIRouter(prefix="/api/mobile", tags=["employee mobile app"])
admin = APIRouter(prefix="/api/admin/mobile", tags=["employee mobile app: administration"])

# feature: (label, what it does, rights that switch it on — any one of them)
FEATURES = {
    "read": ("Meter reading", "My route book for the month, blind entry, photos, offline", [("cis_readings", "add")]),
    "reread": ("Re-reads & verifications", "Jobs the screening or a supervisor sent me", [("cis_readings", "add")]),
    "cases": ("Collection visits & calls", "My collection cases: call, visit, promise, M-Pesa prompt", [("debt", "add")]),
    "orders": ("Disconnections & reconnections", "My orders with the live check at the meter", [("disconnections", "edit")]),
    "tasks": ("Customer care tasks", "Tickets assigned to me: on the way, on site, done", [("crm_tickets", "edit")]),
    "jobs": ("Meter jobs", "Installations and replacements assigned to me", [("meters", "edit")]),
    "survey": ("Connection surveys", "New-connection site surveys", [("customers", "edit")]),
    "approvals": ("Approvals on the go", "Readings, money cases, arrangements and refunds at my level",
                  [("reading_l1", "approve"), ("reading_l2", "approve"), ("reading_l3", "approve"), ("payments", "approve"), ("refunds", "approve"),
                   ("revenue_l2", "approve"), ("debt", "approve"), ("collections_l2", "approve")]),
    "lookup": ("Account look-up", "Balance, bill and statement, directions", [("cis_accounts", "view")]),
    "receipt": ("Take a payment", "M-Pesa prompt to the customer's phone", [("debt", "add"), ("payments", "add")]),
    "map": ("Map", "Meters and work near me", [("map", "view")]),
    "materials": ("Materials", "Ask the store for fittings for a job; see what was issued and the job's cost", [("requisitions", "add")]),
    "stores": ("Stores", "Issue requests by scanning bin labels and meter serials; count a store", [("inventory", "add")]),
    "dashboard": ("Dashboard", "The numbers for my role at a glance: collections, NRW, production, payroll cost against budget, cash", [("dashboard", "view")]),
    "myhr": ("My HR", "My payslips, P9, leave balances and requests (with a relief officer), the team calendar, changes to my details", [("requisitions", "add")]),
    "plant": ("Plant log", "The daily log of a works or borehole (bulk meter, pump hours, power, chemicals) and water-quality tests", [("operations", "add")]),
    "work": ("Work", "My work orders (photos before and after, labour, findings) and exhauster trips (pickup and discharge with GPS and photos)", [("requisitions", "add")]),
    "trips": ("Trips", "Ask for a vehicle; drivers start and close their trips with the odometer", [("requisitions", "add")]),
    "assets": ("Assets", "Scan an asset's QR label: cost, age, book value, maintenance; verification counts with GPS and photo", [("fixed_assets", "view")]),
}


def features_for(rights: dict) -> dict:
    ok = lambda m, a: a in (rights or {}).get(m, [])  # noqa: E731
    if not ok("mobile_app", "view"):
        return {k: False for k in FEATURES}
    return {k: any(ok(m, a) for m, a in v[2]) for k, v in FEATURES.items()}


def _u(req: Request) -> dict:
    return req.scope.get("state", {}).get("user") or {}


@router.get("/home")
def home(req: Request):
    u = _u(req)
    me = u.get("username", "")
    f = features_for(u.get("rights") or {})
    cyc = db.fetch_one("SELECT period, status FROM cis_cycles ORDER BY period DESC LIMIT 1")
    out = {"user": {k: u.get(k) for k in ("username", "full_name", "profile", "zones")}, "features": f,
           "labels": {k: {"label": v[0], "about": v[1]} for k, v in FEATURES.items()}, "cycle": plain(cyc), "counts": {}}
    c = out["counts"]
    if f["read"] and cyc:
        rb = db.fetch_one("""SELECT count(*) routes, coalesce(sum(accounts),0) meters,
                                    (SELECT count(DISTINCT r.acc_no) FROM cis_readings r JOIN cis_accounts a USING (acc_no) JOIN cis_route_books b2 ON b2.route=a.route
                                     AND b2.period=%s AND lower(b2.reader)=lower(%s) WHERE r.period=%s AND r.status NOT IN ('SUPERSEDED','CANCELLED')) done
                             FROM cis_route_books WHERE period=%s AND lower(reader)=lower(%s)""", (cyc["period"], me, cyc["period"], cyc["period"], me))
        c["routes"] = plain(rb)
        c["rereads"] = db.fetch_one("SELECT count(*) n FROM cis_field_jobs WHERE status='OPEN' AND lower(assigned_to)=lower(%s)", (me,))["n"]
    if f["cases"]:
        c["cases"] = db.fetch_one("""SELECT count(*) n, coalesce(sum(overdue),0) overdue FROM cis_collection_cases WHERE status='OPEN' AND lower(owner)=lower(%s)
                                     AND next_action IN ('CALL','VISIT','RECOVERY_CALL','COLLECT_CONTACT','FINAL_NOTICE','SMS_STK','SMS_OVERDUE','SMS_REMINDER')
                                     AND NOT queued""", (me,))
    if f["orders"]:
        c["orders"] = {r["status"]: r["n"] for r in db.fetch_all("""SELECT status, count(*) n FROM cis_disconnections WHERE status IN ('ORDERED','RECONNECT')
                                                                    AND lower(assigned_to)=lower(%s) GROUP BY 1""", (me,))}
    if f["tasks"]:
        c["tasks"] = db.fetch_one("SELECT count(*) n FROM crm.task WHERE lower(assigned_to)=lower(%s) AND status NOT IN ('DONE','CANCELLED')", (me,))["n"]
    if f["jobs"]:
        c["jobs"] = db.fetch_one("SELECT count(*) n FROM cis_meter_jobs WHERE status='ASSIGNED' AND lower(technician)=lower(%s)", (me,))["n"]
    if f["survey"]:
        c["surveys"] = db.fetch_one("SELECT count(*) n FROM cis_applications WHERE status='SURVEY' AND lower(surveyor)=lower(%s)", (me,))["n"]
    if f["approvals"]:
        c["approvals"] = len(approvals(req)["items"])
    return out


@router.get("/routes")
def my_route_book(req: Request):
    """The reader's route book for the open month, with progress per route."""
    me = _u(req).get("username", "")
    cyc = db.fetch_one("SELECT period, status FROM cis_cycles ORDER BY period DESC LIMIT 1")
    if not cyc:
        return {"cycle": None, "routes": []}
    rows = db.fetch_all("""SELECT b.route, b.zone, b.accounts meters,
                                  (SELECT count(DISTINCT r.acc_no) FROM cis_readings r JOIN cis_accounts a USING (acc_no) WHERE a.route=b.route AND r.period=b.period
                                   AND r.status NOT IN ('SUPERSEDED','CANCELLED')) done
                           FROM cis_route_books b WHERE b.period=%s AND lower(b.reader)=lower(%s) ORDER BY b.zone, b.route""", (cyc["period"], me))
    booked = bool(db.fetch_one("SELECT 1 FROM cis_route_books WHERE period=%s", (cyc["period"],)))
    return {"cycle": plain(cyc), "routes": plain(rows), "booked": booked}


@router.get("/cases")
def my_cases(req: Request, limit: int = 100):
    """The collection officer's queue: today's calls and visits, highest priority first, with what they need on site."""
    me = _u(req).get("username", "")
    rows = db.fetch_all("""SELECT k.acc_no, a.name, a.mobile, a.zone, a.route, a.plot_no, a.landmark, a.latitude, a.longitude, k.balance, k.overdue, k.dpd,
                                  k.stage, k.band, k.score, k.next_action, k.next_action_at, k.holds, k.queued, k.reason_code,
                                  (SELECT max(at) FROM cis_debt_actions d WHERE d.acc_no=k.acc_no) last_contact
                           FROM cis_collection_cases k JOIN cis_accounts a USING (acc_no)
                           WHERE k.status='OPEN' AND lower(k.owner)=lower(%s) AND k.next_action NOT IN ('NONE','MONITOR_PLAN','MONITOR_PTP','HOLD')
                           ORDER BY k.queued, k.priority DESC LIMIT %s""", (me, limit))
    from .cis.collections import ACTIONS, DISPOSITIONS, REASONS
    return {"rows": plain(rows), "actions": ACTIONS, "dispositions": {k: v[0] for k, v in DISPOSITIONS.items()}, "reasons": REASONS}


@router.get("/approvals")
def approvals(req: Request):
    """Everything waiting for this person's decision that can sensibly be decided on a phone."""
    u = _u(req)
    me = u.get("username", "")
    rights = u.get("rights") or {}
    items = []
    from .cis import m2c
    try:
        for x in m2c.my_approvals(me)["items"]:
            if x["type"] == "READING":
                d = x["detail"]
                items.append({"type": "READING", "ref": x["ref"], "title": x["title"], "amount": x.get("impact"), "score": x.get("score"),
                              "detail": f"{d.get('prev_rdg')} → {d.get('cur_rdg')} ({d.get('consumption')} m³, expected {d.get('expected')}) · read by {d.get('reader')}",
                              "photo": d.get("photo"), "due": x.get("due")})
    except Exception:  # noqa: BLE001  the reading inbox is optional on the phone
        pass
    from .cis.integrity import LEVEL_RIGHT, cases
    for r in cases(status="OPEN")["rows"]:
        if r["status"] == "PENDING" and r["created_by"].lower() != me.lower():
            m, a = LEVEL_RIGHT.get(r["level"], ("payments", "approve"))
            if a in rights.get(m, []):
                items.append({"type": "MONEY_CASE", "ref": r["case_no"], "id": r["id"], "title": f"{r['case_no']} {r['kind'].lower()} {r['from_acc']}"
                              + (f" → {r['to_acc']}" if r["to_acc"] else ""), "amount": float(r["amount"]), "score": r["risk_score"],
                              "detail": f"{r['reason_code']} · consent {r['consent'].lower()} · {r['note'] or ''}"})
    from .cis.collections import LEVEL_RIGHT as PL
    for p in db.fetch_all("""SELECT id, plan_no, acc_no, arrears, installments, installment, approval_level, created_by, accepted_at FROM cis_payment_plans
                             WHERE status='PENDING' AND plan_type='ARREARS' AND approved_by IS NULL"""):
        m, a = PL.get(p["approval_level"] or "SUPERVISOR", ("debt", "approve"))
        if p["approval_level"] != "AUTO" and a in rights.get(m, []) and (p["created_by"] or "").lower() != me.lower():
            items.append({"type": "ARRANGEMENT", "ref": p["plan_no"], "id": p["id"], "title": f"{p['plan_no']} arrangement {p['acc_no']}",
                          "amount": float(p["arrears"]), "detail": f"{p['installments']} × KES {float(p['installment']):,.0f} · "
                          + ("accepted by the customer" if p["accepted_at"] else "customer has not accepted yet")})
    if "approve" in rights.get("refunds", []):
        for r in db.fetch_all("SELECT id, refund_no, acc_no, amount, reason, pay_to, risk_score, level, requested_by FROM cis_refunds WHERE status='REQUESTED'"):
            if (r["requested_by"] or "").lower() != me.lower() and (r["level"] in (None, "SUPERVISOR") or "approve" in rights.get(LEVEL_RIGHT.get(r["level"], ("x", "x"))[0], [])):
                items.append({"type": "REFUND", "ref": r["refund_no"], "id": r["id"], "title": f"{r['refund_no']} refund {r['acc_no'] or ''}",
                              "amount": float(r["amount"]), "score": r["risk_score"], "detail": f"{r['reason'].lower()} to {r['pay_to'] or '—'}"})
    # v4.19: ledger journals from the one approvals inbox, and how much else waits at the desk
    more = 0
    try:
        from .approvals import inbox
        box = inbox.collect(me, rights, u.get("profile"))
        for x in box["items"]:
            if x["key"] == "gl_journal":
                items.append({"type": "JOURNAL", "ref": x["title"].split(":")[0], "id": int(x["ref"]), "title": x["title"], "amount": x["amount"],
                              "detail": (x.get("detail") or "") + (f" · for {x['on_behalf_of']}" if x.get("on_behalf_of") else ""),
                              "due": x.get("due"), "step_up": x.get("step_up")})
        shown = {"gl_journal", "reading", "integrity_case", "arrangement", "refund"}
        more = sum(int(x["count"] or 1) for x in box["items"] if x["key"] not in shown)
    except Exception:  # noqa: BLE001  the desk inbox is optional on the phone
        pass
    return {"items": plain(items), "elsewhere": more}


@router.post("/device")
def device(req: Request, body: dict):
    """The phone introduces itself at sign-in; a blocked phone is refused."""
    me = _u(req).get("username", "")
    did = str(body.get("device_id") or "")[:80]
    if not did:
        raise HTTPException(400, "device_id missing")
    # v4.11.1: someone with a blocked phone cannot get round it with a new device id: the new phone starts blocked too,
    # until the administrator releases it (Workforce → Phones)
    r = db.fetch_one("""INSERT INTO sys_devices (username, device_id, label, platform, blocked, blocked_by)
                        SELECT %s, %s, %s, %s, b.held, CASE WHEN b.held THEN 'auto: user has a blocked phone' END
                        FROM (SELECT EXISTS (SELECT 1 FROM sys_devices WHERE username=%s AND blocked) held) b
                        ON CONFLICT (username, device_id) DO UPDATE SET last_seen=now(), label=coalesce(EXCLUDED.label, sys_devices.label)
                        RETURNING blocked, (xmax = 0) is_new""", (me, did, body.get("label"), body.get("platform"), me))
    if r["blocked"]:
        raise HTTPException(403, "This phone waits for the administrator: another phone of yours was blocked" if r["is_new"]
                            else "This phone has been blocked by the administrator")
    return {"ok": True}


# ------------------------------------------------------------------ administration
def _short(label: str) -> str:
    """'Reading approvals, level 1 (zone billing supervisor: …)' → 'Reading approvals, level 1'."""
    return label.split(" (")[0].split(":")[0].strip()


@admin.get("/matrix")
def matrix():
    """Which profile gets which feature of the phone app (from its rights)."""
    rows = []
    for p in db.fetch_all("SELECT id, name, rights, (SELECT count(*) FROM sys_users u WHERE u.profile_id=p.id AND u.active) users FROM sys_profiles p ORDER BY name"):
        r = p["rights"] if isinstance(p["rights"], dict) else json.loads(p["rights"] or "{}")
        rows.append({"id": p["id"], "profile": p["name"], "users": p["users"], "mobile": "view" in r.get("mobile_app", []), "features": features_for(r)})
    return {"rows": rows, "features": {k: {"label": v[0], "about": v[1], "rights": [f"{_short(auth.MODULES.get(m, (m,))[0])} ({a})" for m, a in v[2]]}
                                       for k, v in FEATURES.items()}}


@admin.put("/profiles/{pid}")
def set_mobile(pid: int, body: dict, x_user: str = Header(None)):
    """Switch the phone app on or off for a profile (the features then follow the profile's other rights)."""
    p = db.fetch_one("SELECT name, rights FROM sys_profiles WHERE id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Profile not found")
    r = p["rights"] if isinstance(p["rights"], dict) else json.loads(p["rights"] or "{}")
    if body.get("mobile"):
        r["mobile_app"] = ["view"]
    else:
        r.pop("mobile_app", None)
    db.execute("UPDATE sys_profiles SET rights=%s, updated_by=%s, updated_at=now() WHERE id=%s", (json.dumps(r), x_user, pid))
    return {"ok": True}


@admin.get("/devices")
def devices():
    return plain(db.fetch_all("""SELECT d.*, u.full_name FROM sys_devices d LEFT JOIN sys_users u ON u.username=d.username ORDER BY d.last_seen DESC LIMIT 300"""))


@admin.post("/devices/{did}/block")
def block(did: int, body: dict, x_user: str = Header(None)):
    if not db.fetch_one("SELECT 1 FROM sys_devices WHERE id=%s", (did,)):
        raise HTTPException(404, "Phone not found")
    db.execute("UPDATE sys_devices SET blocked=%s, blocked_by=%s WHERE id=%s", (bool(body.get("blocked", True)), x_user, did))
    if body.get("blocked", True):
        d = db.fetch_one("SELECT username FROM sys_devices WHERE id=%s", (did,))
        db.execute("UPDATE sys_sessions SET revoked=TRUE WHERE user_id=(SELECT id FROM sys_users WHERE username=%s)", (d["username"],))
    return {"ok": True}
