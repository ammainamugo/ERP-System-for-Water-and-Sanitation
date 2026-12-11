"""Recurring bills: charges billed every month on top of water, with where each one came from.

  SEWER        basis SERVICE   the sewer charge (a % of the water volume set in the tariff, e.g. 75%). It exists while the
                               account's service type includes sewer, so switching it off or on changes the service type
                               (water and sewer <-> water only) and the change is recorded on the account.
  METER_RENT   basis ACCOUNT   the account's monthly meter rent.
  other codes  basis FIXED     a fixed monthly amount (a bill type set up under Billing settings), e.g. a hydrant charge.

Where they come from (source): MIGRATION (the account's service / meter rent in the billing listing), ADD_SERVICE (a
customer request to add sewer, carried out on the ground), APPLICATION (a new connection opened with sewer),
ACCOUNT_CHANGE (service changed on the account), MANUAL (added on the account screen).
Switching a recurring bill on or off needs the "recurring" right and a reason; it applies from the next billing run.
"""
from datetime import date

from fastapi import HTTPException

from .. import db, refdata, tariff_store
from .common import audit, need_user, plain

SOURCE_LABEL = {"MIGRATION": "Billing listing (migrated)", "ADD_SERVICE": "Request to add sewer", "APPLICATION": "New connection",
                "ACCOUNT_CHANGE": "Account change", "MANUAL": "Added on the account"}


def _sewer_percent() -> float:
    try:
        t, _ = tariff_store.for_period(date.today().replace(day=1))
        return round(float(t.sewer_ratio) * 100, 1)
    except Exception:       # noqa: BLE001 - display only
        return 75.0


def seed(by: str = "system") -> int:
    """Create the recurring bills implied by the accounts' service type and meter rent (once per account and code)."""
    if not db.fetch_one("SELECT 1 FROM cis_accounts LIMIT 1"):
        return 0
    pct = _sewer_percent()
    ws = refdata.service_codes_exact(True, True)
    with db.connect() as c:
        n = c.execute("""INSERT INTO cis_recurring_bills (acc_no, code, description, basis, percent, active, source_type, note, created_by)
                         SELECT acc_no, 'SEWER', 'Sewer charge', 'SERVICE', %s, TRUE, 'MIGRATION', 'service type ' || service, %s
                         FROM cis_accounts WHERE service = ANY(%s)
                         ON CONFLICT (acc_no, code) DO NOTHING""", (pct, by, ws)).rowcount
        n2 = c.execute("""INSERT INTO cis_recurring_bills (acc_no, code, description, basis, amount, active, source_type, created_by)
                          SELECT acc_no, 'METER_RENT', 'Meter rent', 'ACCOUNT', meter_rent, TRUE, 'MIGRATION', %s
                          FROM cis_accounts WHERE coalesce(meter_rent, 0) > 0
                          ON CONFLICT (acc_no, code) DO NOTHING""", (by,)).rowcount
    return (n or 0) + (n2 or 0)


def sync_service(conn, acc_no: str, service: str, source_type: str, source_ref: str | None, by: str | None):
    """Keep the SEWER recurring bill in step with the account's service type (called whenever the service changes)."""
    sv = refdata.service(service)
    has_sewer = bool(sv.get("sewer")) and bool(sv.get("water"))
    row = conn.execute("SELECT id, active FROM cis_recurring_bills WHERE acc_no=%s AND code='SEWER'", (acc_no,)).fetchone()
    if has_sewer and not row:
        conn.execute("""INSERT INTO cis_recurring_bills (acc_no, code, description, basis, percent, active, start_period, source_type, source_ref, created_by)
                        VALUES (%s,'SEWER','Sewer charge','SERVICE',%s,TRUE,%s,%s,%s,%s)""",
                     (acc_no, _sewer_percent(), date.today().replace(day=1), source_type, source_ref, by))
    elif row and bool(row[1]) != has_sewer:
        conn.execute("""UPDATE cis_recurring_bills SET active=%s, changed_by=%s, changed_at=now(), change_reason=%s,
                        source_type=CASE WHEN %s THEN %s ELSE source_type END, source_ref=CASE WHEN %s THEN %s ELSE source_ref END,
                        start_period=CASE WHEN %s THEN %s ELSE start_period END, end_period=CASE WHEN %s THEN NULL ELSE %s END
                        WHERE id=%s""",
                     (has_sewer, by, f"service changed to {service}", has_sewer, source_type, has_sewer, source_ref,
                      has_sewer, date.today().replace(day=1), has_sewer, date.today().replace(day=1), row[0]))


def listing(acc_no: str):
    rows = plain(db.fetch_all("SELECT * FROM cis_recurring_bills WHERE acc_no=%s ORDER BY active DESC, code", (acc_no,)))
    for r in rows:
        r["source_label"] = SOURCE_LABEL.get(r["source_type"], r["source_type"])
    # material instalments are recurring too, but come from the new-connection plan (read-only here)
    plans = plain(db.fetch_all("""SELECT p.plan_no, p.status, p.installment, p.installments, p.start_date, a.app_no,
                                         (SELECT count(*) FROM cis_plan_installments i WHERE i.plan_id=p.id AND i.status='PAID') paid_n
                                  FROM cis_payment_plans p LEFT JOIN cis_applications a ON a.id=p.application_id
                                  WHERE p.acc_no=%s AND p.plan_type='MATERIALS' ORDER BY p.id DESC""", (acc_no,)))
    types = plain(db.fetch_all("SELECT code, name, default_amount FROM cis_bill_types WHERE active AND NOT periodic ORDER BY name"))
    return {"rows": rows, "material_plans": plans, "bill_types": types, "sources": SOURCE_LABEL, "sewer_percent": _sewer_percent()}


def toggle(acc_no: str, rid: int, active: bool, reason: str, by):
    from .accounts import update as account_update
    by = need_user(by)
    if not (reason or "").strip():
        raise HTTPException(400, "Give the reason (it is kept on the account)")
    r = db.fetch_one("SELECT * FROM cis_recurring_bills WHERE id=%s AND acc_no=%s", (rid, acc_no))
    if not r:
        raise HTTPException(404, "Recurring bill not found")
    if bool(r["active"]) == active:
        return {"ok": True, "unchanged": True}
    if r["code"] == "SEWER":
        a = db.fetch_one("SELECT service FROM cis_accounts WHERE acc_no=%s", (acc_no,))
        water = bool(refdata.service(a["service"]).get("water"))
        new = refdata.service_with(water, active)
        if not new:
            raise HTTPException(400, "No service type is defined for this combination (Settings → Service types)")
        account_update(acc_no, {"service": new}, f"sewer recurring bill switched {'on' if active else 'off'}: {reason}", by)
    with db.connect() as c:
        c.execute("""UPDATE cis_recurring_bills SET active=%s, changed_by=%s, changed_at=now(), change_reason=%s,
                     end_period=CASE WHEN %s THEN NULL ELSE %s END, start_period=CASE WHEN %s THEN %s ELSE start_period END WHERE id=%s""",
                  (active, by, reason, active, date.today().replace(day=1), active, date.today().replace(day=1), rid))
        audit("account", acc_no, "RECURRING_ON" if active else "RECURRING_OFF", {"acc_no": acc_no, "code": r["code"], "reason": reason}, by, c)
    return {"ok": True}


def add(acc_no: str, body: dict, by):
    by = need_user(by)
    code = str(body.get("code") or "").strip().upper()
    t = db.fetch_one("SELECT code, name, periodic FROM cis_bill_types WHERE code=%s AND active", (code,))
    if not t or t["periodic"]:
        raise HTTPException(400, "Choose a one-off bill type to charge every month (Billing settings → bill types)")
    amt = float(body.get("amount") or 0)
    if amt <= 0:
        raise HTTPException(400, "Enter the monthly amount")
    if not (body.get("reason") or "").strip():
        raise HTTPException(400, "Give the reason")
    if not db.fetch_one("SELECT 1 FROM cis_accounts WHERE acc_no=%s", (acc_no,)):
        raise HTTPException(404, "Account not found")
    with db.connect() as c:
        if c.execute("SELECT 1 FROM cis_recurring_bills WHERE acc_no=%s AND code=%s", (acc_no, code)).fetchone():
            raise HTTPException(400, f"{t['name']} is already set up on this account: switch it on or off instead")
        c.execute("""INSERT INTO cis_recurring_bills (acc_no, code, description, basis, amount, active, start_period, source_type, source_ref, note, created_by)
                     VALUES (%s,%s,%s,'FIXED',%s,TRUE,%s,'MANUAL',%s,%s,%s)""",
                  (acc_no, code, body.get("description") or t["name"], amt, date.today().replace(day=1), body.get("source_ref"), body["reason"], by))
        audit("account", acc_no, "RECURRING_ADD", {"acc_no": acc_no, "code": code, "amount": amt, "reason": body["reason"]}, by, c)
    return {"ok": True}


def for_billing(acc_nos: list[str]) -> dict:
    """{acc_no: {"rent_off": bool, "fixed": [{code, description, amount}]}} for the billing run."""
    out: dict = {}
    for r in db.fetch_all("SELECT acc_no, code, description, basis, amount, active FROM cis_recurring_bills WHERE acc_no = ANY(%s)", (acc_nos,)):
        x = out.setdefault(r["acc_no"], {"rent_off": False, "fixed": []})
        if r["code"] == "METER_RENT" and not r["active"]:
            x["rent_off"] = True
        elif r["basis"] == "FIXED" and r["active"] and float(r["amount"] or 0) > 0:
            x["fixed"].append({"code": r["code"], "description": r["description"], "amount": round(float(r["amount"]), 2)})
    return out
