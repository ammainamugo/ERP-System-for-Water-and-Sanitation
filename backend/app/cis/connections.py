"""New connections (v2).

SUBMITTED   registered from the portal, the counter or a marketing lead, with the premises' GPS point and documents;
            gets a tracking reference (NC2600001) that is also the paybill account number until a real account exists
SURVEY      assigned to a plumber for ground verification (phone app)
SURVEYED    survey done: outlet size, distance from the main, scheme/zone/route checked, elevation and pressure,
            road crossing, materials (bill of quantities); the quotation (proforma) is worked out
APPROVED    after the set number of approvals by different people; the customer gets an SMS with the amount payable,
            the paybill and the reference.  REJECTED also gets an SMS.
PAID        the amount due now is paid (connection fee + deposit + materials, or the first materials instalment when
            the customer pays materials over up to 6 months): the permanent account number is created, the invoice
            is issued (only now is it a sale), a meter job and a store requisition (meter + materials) are raised
INSTALLING  the store issues the meter and materials and a plumber is assigned (Meter management); a sewer connection goes
            to Sewer works (crew assigned, ground installation with photos and GPS)
ACTIVE      installed (every part: water meter and / or sewer): the account is ON

v3.13
- the application reference is the payment tag (pay_tag): survey fee, connection fee, deposit and materials are paid with it
  until the account number exists, and payments with it still reach the account afterwards
- documents by applicant type: ID and proof of ownership (title deed, sale agreement or allotment letter) always; a tenant adds
  the landlord's consent, the tenancy agreement and the landlord's ID (the ownership document is then the landlord's);
  a sewer connection adds the technical drawing; sewer billed on a borehole adds the borehole permit
- approvals per part: water and sewer are approved separately, each by people holding that part's level 1 / level 2 right
- stage: where the connection is (initiated, pending survey, pending approval 1 / 2, pending payment, store issuing,
  ground installation, sewer installation, metered / connected)
- sewer billing basis: % of the water meter, number of houses, average (assessed) volume, own sewer meter, metered borehole
"""
import io
import json
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import config, db, refdata
from . import docs
from .common import audit, need_user, next_ref, plain, setting, save_setting

FLOW = ["SUBMITTED", "SURVEY", "SURVEYED", "APPROVED", "PAID", "INSTALLING", "ACTIVE"]
OUTLETS = ["0.5", "0.75", "1", "1.5", "2", "3", "4"]
REQUIRED_DOCS = ("ID",)
OPENING_REASONS = ["New connection", "Additional connection on the same plot", "Change of ownership", "Re-opening a closed account",
                   "Sewer connection only", "Temporary / construction supply"]
SURVEY_TYPES = [{"code": "NEW_WATER", "label": "New water connection", "fee": 0}, {"code": "NEW_SEWER", "label": "New sewer connection", "fee": 0},
                {"code": "WATER_SEWER", "label": "Water and sewer connection", "fee": 0}, {"code": "RELOCATION", "label": "Meter / connection relocation", "fee": 0},
                {"code": "UPSIZE", "label": "Bigger outlet / meter", "fee": 0}]
GENDERS = {"MALE": "Male", "FEMALE": "Female", "OTHER": "Other / not stated", "COMPANY": "Company / institution"}
APPLICANT_TYPES = {"OWNER": "Owner of the property", "TENANT": "Tenant (with the landlord's consent)", "COMPANY": "Company / institution",
                   "GOVERNMENT": "Government agency"}
OWNERSHIP_PROOF = ("TITLE_DEED", "SALE_AGREEMENT", "ALLOTMENT_LETTER")
SEWER_BASIS = {"WATER_METER": "Percentage of the water meter reading", "HOUSES": "Number of houses / units",
               "AVERAGE": "Average (assessed) monthly volume", "OWN_METER": "Own sewer meter (read monthly)",
               "BOREHOLE": "Metered borehole / other water source"}
METERED_SEWER = ("OWN_METER", "BOREHOLE")
STAGES = {"INITIATED": "Initiated", "PENDING_SURVEY": "Pending survey", "PENDING_APPROVAL_1": "Pending approval 1",
          "PENDING_APPROVAL_2": "Pending approval 2", "PENDING_PAYMENT": "Pending payment", "STORE_ISSUING": "Store issuing",
          "GROUND_INSTALLATION": "Ground installation", "SEWER_INSTALLATION": "Sewer installation", "METERED": "Metered",
          "CONNECTED": "Connected", "REJECTED": "Rejected", "CANCELLED": "Cancelled"}
OPEN_STAGES = [k for k in STAGES if k not in ("METERED", "CONNECTED", "REJECTED", "CANCELLED")]


def components(a: dict) -> list:
    """The parts of a connection that are approved separately: WATER, SEWER (or both). A change of ownership that adds a
    service only approves (and charges for) the part being added."""
    sv = refdata.service(a.get("service"))
    out = [c for c, f in (("WATER", "water"), ("SEWER", "sewer")) if sv.get(f)]
    if a.get("purpose") == "OWNERSHIP" and a.get("existing_service"):
        had = refdata.service(a["existing_service"])
        out = [c for c in out if not had.get(c.lower())] or out
    return out or ["WATER"]


# ------------------------------------------------------------------ applications linked to an existing account (v3.15)
PURPOSES = {"NEW": "New connection", "ADDITIONAL": "Additional connection on the same plot (new account)",
            "OWNERSHIP": "Change of ownership of an existing account", "REOPEN": "Re-opening a closed account"}
LINKED = ("ADDITIONAL", "OWNERSHIP", "REOPEN")
REOPENABLE_GROUPS = ("CLOSED", "DORMANT")


def purpose_of(reason: str | None) -> str:
    """What an account opening reason means (Settings can map each reason; otherwise read from its words)."""
    m = (setting("connections") or {}).get("reason_purpose") or {}
    if reason and m.get(reason) in PURPOSES:
        return m[reason]
    r = (reason or "").lower()
    if "additional" in r or "same plot" in r:
        return "ADDITIONAL"
    if "ownership" in r:
        return "OWNERSHIP"
    if "re-open" in r or "reopen" in r or "re open" in r:
        return "REOPEN"
    return "NEW"


EXISTING_FIELDS = ("acc_no", "name", "mobile", "mobile2", "email", "id_no", "kra_pin", "plot_no", "landmark", "scheme", "zone", "route",
                   "category", "service", "households", "latitude", "longitude", "meter_no", "meter_size", "status", "sewer_basis")


def existing(acc_no: str, purpose: str) -> dict:
    """Look up the account an application refers to; say what it can be used for and what the form is pre-filled with."""
    from .common import balances
    from .requests import addable_service
    acc_no = str(acc_no or "").strip()
    a = db.fetch_one(f"SELECT {', '.join(EXISTING_FIELDS)} FROM cis_accounts WHERE acc_no=%s", (acc_no,))
    if not a:
        raise HTTPException(404, f"Account {acc_no} not found in the customer database")
    a = plain(a)
    grp = refdata.status(a["status"]).get("grp")
    bal = float((balances([acc_no]).get(acc_no) or {}).get("balance") or 0)
    problems, notes = [], []
    if purpose == "REOPEN" and grp not in REOPENABLE_GROUPS:
        problems.append(f"Account {acc_no} is {refdata.status(a['status']).get('label') or a['status']}, not closed: only a closed (or dormant) account can be re-opened")
    if purpose == "OWNERSHIP" and grp == "CLOSED":
        problems.append("The account is closed: use “Re-opening a closed account” for the new owner")
    if bal > 0.5:
        notes.append(f"Outstanding balance KES {bal:,.2f}" + (": the new owner takes it over or it is cleared before approval" if purpose == "OWNERSHIP"
                                                           else ": to be cleared (or agreed) before the account is re-opened" if purpose == "REOPEN" else ""))
    have = sorted({d["kind"] for d in db.fetch_all("SELECT kind FROM cis_documents WHERE owner_type='ACCOUNT' AND owner_ref=%s", (acc_no,))})
    add, why = addable_service(a["service"])
    if purpose == "OWNERSHIP":      # the new owner's details are entered; the premises come from the account
        prefill = {k: a[k] for k in ("plot_no", "landmark", "scheme", "zone", "route", "category", "service", "households", "latitude", "longitude")}
        notes.append("The previous owner's personal details and documents are archived for "
                     f"{(setting('connections') or {}).get('archive_days', 90)} days, then deleted (Data Protection Act).")
    else:
        prefill = {"name": a["name"], "phone": a["mobile"], "email": a["email"], "id_no": a["id_no"], "kra_pin": a["kra_pin"],
                   **{k: a[k] for k in ("plot_no", "landmark", "scheme", "zone", "route", "category", "service", "households", "latitude", "longitude")}}
        if purpose == "ADDITIONAL":
            prefill["service"] = None       # the new connection's service is chosen afresh
    with_both = next((r["code"] for r in refdata.services() if r.get("water") and r.get("sewer")), "WATER_AND_SEWER")
    return {"account": a, "status_group": grp, "status_label": refdata.status(a["status"]).get("label"), "balance": bal, "docs_on_file": have,
            "prefill": prefill, "problems": problems, "notes": notes, "purpose": purpose,
            "add_service": add, "add_service_why": why, "service_with_addition": with_both if add else None,
            "docs_count": purpose in ("ADDITIONAL", "REOPEN")}


def _ownership_request(body: dict, ex: dict, files: list, by: str, channel: str, portal_user_id) -> dict:
    """Change of ownership without a new service: a change of account details, approved under Requests (levels in Settings)."""
    from . import requests as RQ
    acc = ex["account"]["acc_no"]
    kra = body.get("tenant_kra_pin") if body.get("applicant_type") == "TENANT" else body.get("kra_pin")
    details = {"name": body["name"].strip(), "mobile": body["phone"], "email": body.get("email"), "id_no": body.get("id_no"), "kra_pin": kra}
    for k in ("plot_no", "landmark", "households", "zone", "route", "latitude", "longitude", "category"):
        if body.get(k) not in (None, "") and str(body.get(k)) != str(ex["account"].get(k) if ex["account"].get(k) is not None else ""):
            details[k] = body[k]
    r = RQ.create({"kind": "DETAILS_UPDATE", "acc_no": acc, "details": details, "documents": files, "subject": "Change of ownership",
                   "description": f"New owner {details['name']} (ID {details['id_no']}). {body.get('reason') or ''}".strip()},
                  by, "PORTAL" if channel == "PORTAL" else "WALK_IN", portal_user_id)
    extra = {"ownership_change": True, "applicant_type": body.get("applicant_type"), "landlord_name": body.get("landlord_name"),
             "landlord_phone": body.get("landlord_phone"), "landlord_id_no": body.get("landlord_id_no"), "postal_address": body.get("postal_address")}
    db.execute("UPDATE cis_requests SET details = details || %s::jsonb WHERE ref=%s", (json.dumps({k: v for k, v in extra.items() if v not in (None, "")}), r["ref"]))
    audit("request", r["ref"], "OWNERSHIP_CHANGE", {"acc_no": acc, "new_owner": details["name"]}, by)
    from .requests import approvals_needed
    return {"kind": "REQUEST", "ref": r["ref"], "id": r["id"], "acc_no": acc, "levels": approvals_needed("DETAILS_UPDATE"),
            "message": "Same service: sent as a change of account details (change of ownership) for approval under Requests"}


def approval_module(component: str, level: int) -> str:
    return f"nc_{component.lower()}_{1 if level <= 1 else 2}"


def approvals_done(a: dict, counts: dict | None) -> dict:
    """Approvals given per part; approvals from before v3.13 (no part) count for the first part."""
    comps = components(a)
    counts = counts or {}
    return {c: int(counts.get(c, 0)) + (int(counts.get("*", 0)) if c == comps[0] else 0) for c in comps}


def stage(r: dict) -> str:
    s = r.get("status")
    if s in ("REJECTED", "CANCELLED"):
        return s
    if s == "SUBMITTED":
        return "INITIATED"
    if s == "SURVEY":
        return "PENDING_SURVEY"
    if s == "SURVEYED":
        done = approvals_done(r, r.get("appr"))
        return "PENDING_APPROVAL_1" if min(done.values()) == 0 else "PENDING_APPROVAL_2"
    if s == "APPROVED":
        return "PENDING_PAYMENT"
    if s in ("PAID", "INSTALLING"):
        if r.get("rq_status") == "RAISED":
            return "STORE_ISSUING"
        if r.get("mj_status") and r["mj_status"] not in ("INSTALLED", "CANCELLED"):
            return "GROUND_INSTALLATION"
        if r.get("sj_status") and r["sj_status"] not in ("INSTALLED", "CANCELLED"):
            return "SEWER_INSTALLATION"
        return "GROUND_INSTALLATION"
    if s == "ACTIVE":
        return "METERED" if r.get("job_id") else "CONNECTED"
    return "INITIATED"


def required_docs(a: dict) -> list:
    """What must be attached, as (code, label). OWNERSHIP is any of the title deed, sale agreement or allotment letter."""
    tenant = (a.get("applicant_type") or "OWNER") == "TENANT"
    out = [("ID", "Tenant's ID / passport" if tenant else "Applicant's ID / passport"),
           ("OWNERSHIP", "Landlord's proof of ownership (title deed, sale agreement or allotment letter)" if tenant
            else "Proof of ownership (title deed, sale agreement or allotment letter)")]
    if tenant:
        out += [("CONSENT", "Landlord's consent"), ("LEASE", "Tenancy agreement"), ("LANDLORD_ID", "Landlord's ID / passport")]
    if refdata.service(a.get("service")).get("sewer"):
        out.append(("DRAWING", "Technical drawing of the sewer connection (plan, ground and invert levels)"))
    if a.get("sewer_basis") == "BOREHOLE":
        out.append(("BOREHOLE_PERMIT", "Borehole permit / WRA approval"))
    return out


def docs_missing(a: dict, have: set) -> list:
    out = []
    for k, label in required_docs(a):
        if k == "OWNERSHIP":
            if settings()["require_ownership_doc"] and not have & set(OWNERSHIP_PROOF):
                out.append(k)
        elif k not in have:
            out.append(k)
    return out


def _deposit_class(code):
    """A deposit charge code from the tariff in force (customer class and volume), or None."""
    if not code:
        return None
    from .charges import charge
    c = charge(code)
    if not c or c.get("group") != "DEPOSIT":
        raise HTTPException(400, "Choose the deposit class from the tariff's list")
    return code


def _deposit_options(a):
    try:
        from .charges import connection_fees
        return connection_fees(a.get("category"), None, False, False, a.get("deposit_class")).get("deposit_options", [])
    except Exception:       # noqa: BLE001 - display only
        return []


def check_sewer_basis(svc: str, basis: str | None, houses, avg, source) -> str | None:
    """Validate how a sewer connection will be billed; returns the basis (None when there is no sewer)."""
    sv = refdata.service(svc)
    if not sv.get("sewer"):
        return None
    if sv.get("water"):
        if basis not in (None, "", "WATER_METER"):
            raise HTTPException(400, "Water and sewer connections are billed on the water meter (a percentage of the water volume)")
        return "WATER_METER"
    if basis not in SEWER_BASIS or basis == "WATER_METER":
        raise HTTPException(400, "Choose how the sewer will be billed: number of houses, average volume, own sewer meter or metered borehole")
    if basis == "HOUSES" and not int(houses or 0) >= 1:
        raise HTTPException(400, "Enter the number of houses / units connected to the sewer")
    if basis == "AVERAGE" and not float(avg or 0) > 0:
        raise HTTPException(400, "Enter the average monthly volume (m³) to bill")
    if basis == "BOREHOLE" and not str(source or "").strip():
        raise HTTPException(400, "Enter the borehole permit number or the borehole meter account")
    return basis


def user_rights(username: str | None) -> dict:
    """v4.19: the user's own rights plus approve rights delegated to them today."""
    from ..approvals.delegation import rights_of
    return rights_of(username)


def settings():
    from .customers import fees
    from .requests import settings as appr
    s = setting("connections") or {}
    return {"fees": fees(), "approvals": appr()["connection"], "finance_max_months": int(s.get("finance_max_months", 6)),
            "require_ownership_doc": bool(s.get("require_ownership_doc", True)), "outlets": OUTLETS,
            "opening_reasons": s.get("opening_reasons") or OPENING_REASONS, "survey_types": s.get("survey_types") or SURVEY_TYPES, "genders": GENDERS,
            "docs_at_registration": bool(s.get("docs_at_registration", True)), "fees_from_tariff": bool(s.get("fees_from_tariff", True)), "applicant_types": APPLICANT_TYPES,
            "sewer_basis": SEWER_BASIS, "stages": STAGES, "doc_kinds": docs.KINDS, "ownership_proof": list(OWNERSHIP_PROOF),
            "archive_days": int(s.get("archive_days", 90)), "purposes": PURPOSES,
            "reason_purpose": {r: purpose_of(r) for r in (s.get("opening_reasons") or OPENING_REASONS)}}


def save_settings(body: dict, by):
    from .customers import save_fees
    from .requests import save_settings as save_appr
    by = need_user(by)
    if "fees" in body:
        save_fees(body["fees"], by)
    if "approvals" in body:
        save_appr({"connection": body["approvals"]}, by)
    cur = setting("connections") or {}
    if "opening_reasons" in body:
        body["opening_reasons"] = [str(x).strip() for x in body["opening_reasons"] if str(x).strip()]
        if not body["opening_reasons"]:
            raise HTTPException(400, "Keep at least one account opening reason")
    if "survey_types" in body:
        st = []
        for t in body["survey_types"]:
            code = str(t.get("code") or "").strip().upper().replace(" ", "_")
            if not code or not str(t.get("label") or "").strip():
                raise HTTPException(400, "Each survey type needs a code and a name")
            if float(t.get("fee") or 0) < 0:
                raise HTTPException(400, "A survey fee cannot be negative")
            st.append({"code": code, "label": str(t["label"]).strip(), "fee": float(t.get("fee") or 0)})
        if len({t["code"] for t in st}) != len(st):
            raise HTTPException(400, "Two survey types have the same code")
        body["survey_types"] = st
    if "archive_days" in body and not 30 <= int(body["archive_days"]) <= 365:
        raise HTTPException(400, "Keep the previous owner's data between 30 and 365 days")
    if "reason_purpose" in body:
        body["reason_purpose"] = {k: v for k, v in (body["reason_purpose"] or {}).items() if v in PURPOSES}
    for k in ("finance_max_months", "require_ownership_doc", "opening_reasons", "survey_types", "docs_at_registration", "fees_from_tariff",
              "archive_days", "reason_purpose"):
        if k in body:
            cur[k] = body[k]
    save_setting("connections", cur, by)
    return settings()


def _ref(c) -> str:
    n = next_ref(c, "NC")            # NC2026-00001 -> NC2600001 (easy to type as a paybill account)
    return "NC" + n[4:6] + n.split("-")[1]


# ------------------------------------------------------------------ register
def register(body: dict, by: str, channel: str = "WALK_IN", portal_user_id: int | None = None):
    for k, label in (("name", "the applicant's name"), ("phone", "a phone number"), ("id_no", "the ID / passport number"),
                     ("category", "the category"), ("service", "the service")):
        if not str(body.get(k) or "").strip():
            raise HTTPException(400, f"Enter {label}")
    svc = refdata.canonical_service(body["service"])
    if not svc or svc not in [r["code"] for r in refdata.services()]:
        raise HTTPException(400, f"Unknown service type {body['service']}: choose one set under Settings → Service types")
    body = {**body, "service": svc}
    if body.get("zone") and body.get("scheme") is None:
        body["scheme"] = refdata.scheme_of(body["zone"])
    if body.get("latitude") in (None, "") or body.get("longitude") in (None, ""):
        raise HTTPException(400, "The GPS point of the premises is required: use the phone's location or pick it on the map")
    lat, lon = float(body["latitude"]), float(body["longitude"])
    if not (-5 <= lat <= 5.5 and 33.5 <= lon <= 42):
        raise HTTPException(400, "The GPS point is outside Kenya: check it")
    files = body.get("documents") or []
    kinds = {f.get("kind") for f in files if f.get("data")}
    st = settings()
    # who is applying: the owner, a tenant (landlord's consent) or a company
    atype = (body.get("applicant_type") or ("COMPANY" if body.get("gender") == "COMPANY" else "OWNER")).upper()
    if atype not in APPLICANT_TYPES:
        raise HTTPException(400, "Choose whether the applicant is the owner, a tenant, a company / institution or a government agency")
    if body.get("same_as_landlord"):           # v4.10: the customer is the landlord: the landlord's details are the customer's
        if atype == "TENANT":
            raise HTTPException(400, "A tenant is not the landlord: untick “customer is the landlord”")
        for c_, l_ in (("name", "landlord_name"), ("phone", "landlord_phone"), ("id_no", "landlord_id_no"), ("kra_pin", "landlord_kra_pin"), ("email", "landlord_email")):
            body[l_] = body.get(c_) or body.get(l_)
    if atype == "TENANT":
        for k, label in (("landlord_name", "the landlord's name"), ("landlord_phone", "the landlord's phone"), ("landlord_id_no", "the landlord's ID number")):
            if not str(body.get(k) or "").strip():
                raise HTTPException(400, f"For a tenant, enter {label}")
    # v3.15: an application tied to an existing account (additional connection on the plot, change of ownership, re-opening)
    purpose = purpose_of(body.get("opening_reason"))
    ex = None
    if purpose in LINKED:
        if not str(body.get("existing_acc_no") or "").strip():
            raise HTTPException(400, f"{PURPOSES[purpose]}: enter the existing account number and look it up")
        ex = existing(body["existing_acc_no"], purpose)
        if ex["problems"]:
            raise HTTPException(400, ex["problems"][0])
        if channel == "PORTAL" and not (portal_user_id and db.fetch_one(
                "SELECT 1 FROM portal_accounts WHERE user_id=%s AND acc_no=%s AND status='LINKED'", (portal_user_id, ex["account"]["acc_no"]))):
            ex["docs_count"] = False    # someone else's account: its documents are never copied to a portal applicant
        if ex["docs_count"]:            # documents already on the account count (attach only what is missing or out of date)
            kinds |= set(ex["docs_on_file"])
        if purpose == "OWNERSHIP" and svc != refdata.canonical_service(ex["account"]["service"]):
            if not ex["add_service"] or svc != ex["service_with_addition"]:
                raise HTTPException(400, ex["add_service_why"] or f"This account ({ex['account']['service'].replace('_', ' ').lower()}) can only "
                                                                  f"add {(ex['add_service'] or '').lower()}: choose {ex['service_with_addition']}")
    if purpose == "OWNERSHIP" and svc == refdata.canonical_service(ex["account"]["service"]):
        basis = None        # nothing to connect: the billing basis stays as it is on the account
    else:
        basis = check_sewer_basis(svc, (body.get("sewer_basis") or "").upper() or None, body.get("sewer_houses"), body.get("sewer_avg_m3"),
                                  body.get("sewer_source_acc"))
    probe = {"applicant_type": atype, "service": svc, "sewer_basis": basis}
    if purpose == "OWNERSHIP" and svc == refdata.canonical_service(ex["account"]["service"]):
        probe["service"] = "WATER_ONLY"     # no drawing needed when no sewer is being connected
    if channel == "PORTAL" or st["docs_at_registration"]:
        miss = docs_missing(probe, kinds)
        if miss:
            labels = dict(required_docs(probe))
            raise HTTPException(400, "Attach: " + "; ".join(labels[m] for m in miss))
    if purpose == "OWNERSHIP" and svc == refdata.canonical_service(ex["account"]["service"]):
        return _ownership_request(body, ex, files, by, channel, portal_user_id)
    if channel != "PORTAL":     # the counter form: same required fields as the survey registration form
        for k, label in (("opening_reason", "the account opening reason"), ("plot_no", "the plot number"),
                         ("postal_address", "the postal address"), ("zone", "the zone")):
            if not str(body.get(k) or "").strip():
                raise HTTPException(400, f"Enter {label}")
    if body.get("opening_reason") and body["opening_reason"] not in st["opening_reasons"]:
        raise HTTPException(400, "Choose an account opening reason from the list (Settings tab)")
    if body.get("gender") and body["gender"] not in GENDERS:
        raise HTTPException(400, "Unknown gender value")
    n_acc = int(body.get("accounts_requested") or 1)
    if not 1 <= n_acc <= 500:
        raise HTTPException(400, "Number of accounts must be between 1 and 500")
    stype = next((t for t in st["survey_types"] if t["code"] == body.get("survey_type")), None) if body.get("survey_type") else None
    if body.get("survey_type") and not stype:
        raise HTTPException(400, "Choose a survey type from the list")
    sfee = body.get("survey_fee")
    sfee = float(sfee) if sfee not in (None, "") else (stype["fee"] if stype else 0.0)
    if sfee < 0:
        raise HTTPException(400, "The survey fee cannot be negative")
    if body.get("zone") or body.get("route"):
        from .schemes import check
        if body.get("route"):
            body["scheme"] = check(body.get("scheme"), body.get("zone"), body.get("route"))
        else:
            zs = refdata.scheme_of(body["zone"])
            if not zs:
                raise HTTPException(400, f"Zone {body['zone']} is not defined under Settings → Schemes, zones & routes")
            if body.get("scheme") and body["scheme"] != zs:
                raise HTTPException(400, f"Zone {body['zone']} belongs to scheme {zs}, not {body['scheme']}")
            body["scheme"] = zs
    surveyor = (body.get("surveyor") or "").strip() or None
    if surveyor:
        if not db.fetch_one("SELECT 1 FROM sys_users WHERE username=%s AND active", (surveyor,)):
            raise HTTPException(400, f"{surveyor} is not an active user")
        miss = docs_missing(probe, kinds)
        if miss:
            labels = dict(required_docs(probe))
            raise HTTPException(400, "To send the survey now, attach: " + "; ".join(labels[m] for m in miss) + " (or leave the surveyor empty)")
    months = int(body.get("finance_months") or 0) if body.get("finance_materials") else None
    if months and not 2 <= months <= settings()["finance_max_months"]:
        raise HTTPException(400, f"Materials can be paid over 2 to {settings()['finance_max_months']} months")
    cols = {"name": body["name"].strip(), "id_no": body.get("id_no"), "kra_pin": body.get("kra_pin"), "phone": body["phone"],
            "email": body.get("email"), "plot_no": body.get("plot_no"), "landmark": body.get("landmark"), "scheme": body.get("scheme") or None,
            "zone": body.get("zone") or None, "route": body.get("route") or None, "category": body["category"], "service": body["service"],
            "households": body.get("households") or 1, "latitude": lat, "longitude": lon, "lead_id": body.get("lead_id"),
            "source": channel if not body.get("lead_id") else "LEAD", "portal_user_id": portal_user_id, "ownership": body.get("ownership"),
            "finance_materials": bool(months), "finance_months": months,
            "opening_reason": body.get("opening_reason") or None, "accounts_requested": n_acc, "gender": body.get("gender") or None,
            "postal_address": body.get("postal_address") or None, "landlord_name": body.get("landlord_name") or None,
            "landlord_phone": body.get("landlord_phone") or None, "survey_type": body.get("survey_type") or None, "survey_fee": sfee,
            "reason": body.get("reason") or None, "applicant_type": atype,
            "ownership_doc": next((k for k in OWNERSHIP_PROOF if k in kinds), None) or body.get("ownership_doc") or None,
            "landlord_id_no": body.get("landlord_id_no") or None, "landlord_kra_pin": body.get("landlord_kra_pin") or None,
            "landlord_email": body.get("landlord_email") or None, "same_as_landlord": bool(body.get("same_as_landlord")),
            "tenant_kra_pin": (body.get("tenant_kra_pin") or None) if atype == "TENANT" else None,
            "sewer_basis": basis, "sewer_houses": int(body["sewer_houses"]) if basis == "HOUSES" else None,
            "sewer_avg_m3": float(body["sewer_avg_m3"]) if basis == "AVERAGE" else None,
            "sewer_source_acc": (body.get("sewer_source_acc") or None) if basis in METERED_SEWER else None,
            "campaign_id": body.get("campaign_id") or None, "crm_id": body.get("crm_id") or None,
            "deposit_class": _deposit_class(body.get("deposit_class")), "purpose": purpose,
            "existing_acc_no": ex["account"]["acc_no"] if ex else None, "existing_service": ex["account"]["service"] if ex else None}
    if body.get("lead_id") and not cols["campaign_id"]:
        ld = db.fetch_one("SELECT campaign_id FROM cis_leads WHERE id=%s", (body["lead_id"],))
        cols["campaign_id"] = ld and ld["campaign_id"]
    if surveyor:
        cols |= {"status": "SURVEY", "surveyor": surveyor, "survey_assigned_by": by}
    with db.connect() as c:
        ref = _ref(c)
        aid = c.execute(f"INSERT INTO cis_applications (app_no, pay_tag, created_by, {', '.join(cols)}) VALUES (%s,%s,%s,{', '.join(['%s'] * len(cols))}) RETURNING id",
                        (ref, ref, by, *cols.values())).fetchone()[0]
        docs.save_many("APPLICATION", ref, files, by, c)
        if ex and ex["docs_count"]:     # the account's documents on file go with the application (same files)
            c.execute("""INSERT INTO cis_documents (owner_type, owner_ref, kind, filename, stored, mime, size, uploaded_by)
                         SELECT 'APPLICATION', %s, kind, filename, stored, mime, size, uploaded_by FROM cis_documents
                         WHERE owner_type='ACCOUNT' AND owner_ref=%s""", (ref, ex["account"]["acc_no"]))
        if body.get("lead_id"):
            c.execute("UPDATE cis_leads SET status='APPLIED', application_id=%s, updated_at=now() WHERE id=%s", (aid, body["lead_id"]))
            c.execute("INSERT INTO cis_lead_activities (lead_id, kind, outcome, note, by_user) VALUES (%s,'STATUS','APPLIED',%s,%s)",
                      (body["lead_id"], f"application {ref}", by))
        from .marketing import emit
        emit(c, "application.submitted", "application", ref, {"ref": ref, "pay_tag": ref, "name": cols["name"], "phone": cols["phone"],
                                                              "service": svc, "channel": channel, "lead_id": body.get("lead_id"),
                                                              "crm_id": cols["crm_id"], "stage": "PENDING_SURVEY" if surveyor else "INITIATED"})
        audit("application", ref, "SUBMIT", {k: v for k, v in cols.items() if k not in ("latitude", "longitude")} | {"channel": channel}, by, c)
        _sms(c, cols["phone"], f"Thank you {cols['name'].split()[0].title()}. Your new connection reference is {ref}. "
                               f"Use it as the account number to pay any fee (Paybill {config.COMPANY['paybill']}) until your account number is issued.")
        if surveyor:
            c.execute("UPDATE cis_applications SET survey_assigned_at=now() WHERE id=%s", (aid,))
            audit("application", ref, "ASSIGN_SURVEY", {"surveyor": surveyor, "sms": bool(body.get("send_message"))}, by, c)
            if body.get("send_message", True):
                _sms_surveyor(c, surveyor, ref, cols)
    return {"id": aid, "ref": ref}


def _sms_surveyor(c, surveyor, ref, a, extra=""):
    """Tell the plumber / surveyor about the job (the survey is also on their phone app)."""
    u = c.execute("SELECT phone FROM sys_users WHERE username=%s", (surveyor,)).fetchone()
    if not (u and u[0]):
        return False
    where = " ".join(x for x in (a.get("plot_no"), a.get("landmark"), a.get("zone"), a.get("route")) if x)
    gps = f" https://maps.google.com/?q={a['latitude']},{a['longitude']}" if a.get("latitude") is not None else ""
    _sms(c, u[0], f"Survey {ref}: {a.get('name')} {a.get('phone') or ''}, {where}.{gps} {extra}".strip())
    return True


def _sms(c, phone, text, acc=None):
    from .messaging import queue_sms
    queue_sms(c, phone, text, acc, "connection", "system")


def _app(aid: int):
    a = db.fetch_one("SELECT * FROM cis_applications WHERE id=%s", (aid,))
    if not a:
        raise HTTPException(404, "Application not found")
    return a


def missing_docs(a) -> list:
    return docs_missing(a, {d["kind"] for d in docs.listing("APPLICATION", a["app_no"])})


def add_documents(aid: int, files: list, by: str):
    a = _app(aid)
    ids = docs.save_many("APPLICATION", a["app_no"], files, by)
    audit("application", a["app_no"], "DOCUMENTS", {"count": len(ids)}, by)
    return {"added": len(ids)}


# ------------------------------------------------------------------ lists
LIST_SQL = """SELECT ap.*, (SELECT coalesce(sum(amount),0) FROM cis_payments p WHERE p.application_id=ap.id AND p.status='POSTED') paid,
                     (SELECT count(*) FROM cis_approvals x WHERE x.entity='application' AND x.ref=ap.app_no AND x.decision='APPROVED') approvals,
                     (SELECT json_object_agg(k, n) FROM (SELECT coalesce(x.component,'*') k, count(*) n FROM cis_approvals x
                        WHERE x.entity='application' AND x.ref=ap.app_no AND x.decision='APPROVED' GROUP BY 1) z) appr,
                     (SELECT count(*) FROM cis_documents d WHERE d.owner_type='APPLICATION' AND d.owner_ref=ap.app_no) docs,
                     rq.status rq_status, rq.req_no, mj.status mj_status, mj.job_no, sj.status sj_status, sj.job_no sewer_job_no, sj.crew sewer_crew,
                     cp.name campaign_name
              FROM cis_applications ap LEFT JOIN cis_store_requisitions rq ON rq.id=ap.requisition_id
                   LEFT JOIN cis_meter_jobs mj ON mj.id=ap.job_id LEFT JOIN cis_sewer_jobs sj ON sj.id=ap.sewer_job_id
                   LEFT JOIN cis_campaigns cp ON cp.id=ap.campaign_id"""


def _decorate(rows: list) -> list:
    rows = plain(rows)
    for r in rows:
        r["stage"] = stage(r)
        r["stage_label"] = STAGES[r["stage"]]
        r["components"] = components(r)
        r["approvals_by_part"] = approvals_done(r, r.get("appr"))
    return rows


def listing(status: str = "", q: str = "", surveyor: str = "", portal_user_id: int | None = None, limit: int = 500, stage_: str = "",
            service: str = ""):
    w, a = ["TRUE"], []
    if service == "SEWER":
        w.append("ap.service = ANY(%s)"); a.append(refdata.service_codes("sewer"))
    elif service == "WATER":
        w.append("ap.service = ANY(%s)"); a.append(refdata.service_codes("water"))
    if status == "OPEN":
        w.append("ap.status NOT IN ('ACTIVE','REJECTED','CANCELLED')")
    elif status:
        w.append("ap.status=%s"); a.append(status)
    if surveyor:
        w.append("lower(ap.surveyor)=lower(%s)"); a.append(surveyor)
    if portal_user_id is not None:
        w.append("ap.portal_user_id=%s"); a.append(portal_user_id)
    if q:
        w.append("(ap.name ILIKE %s OR ap.phone ILIKE %s OR ap.app_no ILIKE %s OR ap.acc_no ILIKE %s OR ap.id_no ILIKE %s)"); a += [f"%{q}%"] * 5
    rows = _decorate(db.fetch_all(f"{LIST_SQL} WHERE {' AND '.join(w)} ORDER BY ap.id DESC LIMIT %s", (*a, limit if not stage_ else 5000)))
    stage_counts: dict = {}
    for r in rows:
        stage_counts[r["stage"]] = stage_counts.get(r["stage"], 0) + 1
    if stage_ == "OPEN":
        rows = [r for r in rows if r["stage"] in OPEN_STAGES]
    elif stage_:
        rows = [r for r in rows if r["stage"] == stage_]
    counts = {r["status"]: r["n"] for r in db.fetch_all("SELECT status, count(*) n FROM cis_applications GROUP BY 1")}
    return {"rows": rows[:limit], "counts": counts, "stage_counts": stage_counts, "stages": STAGES, "flow": FLOW,
            "approvals_needed": settings()["approvals"]}


def approval_queue(by: str, scope: str = "MINE"):
    """Applications waiting for approval. Level 1 and level 2 approvers share this list; each sees what their water / sewer
    rights let them decide (scope MINE), or everything pending (scope ALL) if they hold any approval right."""
    rights = user_rights(by)
    mods = {m for m, acts in rights.items() if m.startswith("nc_") and "approve" in acts}
    if not mods:
        raise HTTPException(403, "Your profile has no new-connection approval rights (water or sewer, level 1 or 2)")
    need = settings()["approvals"]
    rows = _decorate(db.fetch_all(f"{LIST_SQL} WHERE ap.status='SURVEYED' ORDER BY ap.survey_at NULLS LAST, ap.id"))
    approved_by = {}
    for x in db.fetch_all("""SELECT ref, coalesce(component,'*') component, lower(by_user) u FROM cis_approvals
                             WHERE entity='application' AND decision='APPROVED' AND ref = ANY(%s)""", ([r["app_no"] for r in rows],)):
        approved_by.setdefault(x["ref"], []).append(x)
    out = []
    for r in rows:
        acts, waiting = [], []
        comps = r["components"]
        for c in comps:
            done = r["approvals_by_part"][c]
            if done >= need:
                continue
            lvl = done + 1
            m = approval_module(c, lvl)
            mine = [x for x in approved_by.get(r["app_no"], []) if x["component"] in (c, "*" if c == comps[0] else c)]
            conflict = any(u and u.lower() == by.lower() for u in (r.get("survey_by"), r.get("created_by") if r.get("source") != "PORTAL" else None))
            if m in mods and not conflict and not any(x["u"] == by.lower() for x in mine):
                acts.append({"component": c, "level": lvl})
            else:
                waiting.append({"component": c, "level": lvl, "right": m})
        r["my_actions"], r["waiting"] = acts, waiting
        if scope == "ALL" or acts:
            out.append(r)
    return {"rows": out, "needed": need, "my_rights": sorted(mods)}


def detail(aid: int, customer_view: bool = False):
    a = _app(aid)
    pays = db.fetch_all("SELECT receipt_no, paid_at, amount, method, reference, status FROM cis_payments WHERE application_id=%s ORDER BY id", (aid,))
    paid = sum(float(p["amount"]) for p in pays if p["status"] == "POSTED")
    out = {"application": plain(a), "documents": docs.listing("APPLICATION", a["app_no"]), "payments": plain(pays), "paid": paid,
           "quote": quote(a) if a["survey"] else None, "flow": FLOW, "missing_docs": missing_docs(a),
           "approvals": plain(db.fetch_all("SELECT level, component, decision, by_user, note, changes, at FROM cis_approvals WHERE entity='application' AND ref=%s ORDER BY at",
                                           (a["app_no"],))),
           "required_docs": [{"code": k, "label": l} for k, l in required_docs(a)],
           "stage": _decorate(db.fetch_all(f"{LIST_SQL} WHERE ap.id=%s", (aid,)))[0],
           "approvals_needed": a["approvals_needed"] or settings()["approvals"],
           "charges": charges(a) if a["survey"] else None,
           "deposit_options": _deposit_options(a),
           "company": {"paybill": config.COMPANY["paybill"], "name": config.COMPANY["name"]}}
    if customer_view:
        out["stage"] = {k: out["stage"][k] for k in ("stage", "stage_label")}
        out["application"] = {k: out["application"][k] for k in ("id", "app_no", "pay_tag", "name", "status", "category", "service", "plot_no", "landmark",
                                                                  "zone", "route", "created_at", "acc_no", "upfront_amount", "quote_amount",
                                                                  "finance_materials", "finance_months", "decision_note", "latitude", "longitude")}
        out.pop("approvals")
        return out
    out["job"] = plain(db.fetch_one("SELECT * FROM cis_meter_jobs WHERE id=%s", (a["job_id"],))) if a["job_id"] else None
    out["requisition"] = plain(db.fetch_one("SELECT * FROM cis_store_requisitions WHERE id=%s", (a["requisition_id"],))) if a["requisition_id"] else None
    out["plan"] = plain(db.fetch_one("SELECT * FROM cis_payment_plans WHERE application_id=%s AND plan_type='MATERIALS'", (aid,)))
    if a.get("existing_acc_no"):
        try:
            e = existing(a["existing_acc_no"], a.get("purpose") or "ADDITIONAL")
            out["existing"] = {k: e[k] for k in ("account", "status_label", "balance", "docs_on_file", "notes")}
        except HTTPException:
            out["existing"] = None
    out["sewer_job"] = plain(db.fetch_one("SELECT * FROM cis_sewer_jobs WHERE id=%s", (a["sewer_job_id"],))) if a.get("sewer_job_id") else None
    out["trail"] = plain(db.fetch_all("SELECT * FROM cis_audit WHERE entity='application' AND ref=%s ORDER BY at", (a["app_no"],)))
    return out


# ------------------------------------------------------------------ survey
def assign_survey(aid: int, surveyor: str, by, send_message: bool = True):
    by = need_user(by)
    a = _app(aid)
    if a["status"] not in ("SUBMITTED", "SURVEY"):
        raise HTTPException(400, "The survey has already been done")
    miss = missing_docs(a)
    if miss:
        raise HTTPException(400, f"Documents missing: {', '.join(m.replace('_', ' ').lower() for m in miss)}. Attach them before the survey.")
    from ..auth.workload import require_active
    if not surveyor:
        raise HTTPException(400, "Choose the surveyor")
    require_active(surveyor, "surveyor")
    with db.connect() as c:
        c.execute("UPDATE cis_applications SET status='SURVEY', surveyor=%s, survey_assigned_by=%s, survey_assigned_at=now() WHERE id=%s", (surveyor, by, aid))
        sent = _sms_surveyor(c, surveyor, a["app_no"], a) if send_message else False
        audit("application", a["app_no"], "ASSIGN_SURVEY", {"surveyor": surveyor, "sms": sent}, by, c)
    return {"ok": True, "sms": sent}


SURVEY_FIELDS = ["feasible", "outlet_size", "main_size", "main_material", "distance_m", "service_pipe", "road_crossing", "crossing_length_m",
                 "elevation_m", "relative_to_main", "pressure_ok", "storage_tank", "meter_location", "sewer_manhole_distance_m",
                 "sewer_invert_depth_m", "soil", "existing_connection", "notes", "gps_accuracy",
                 "sewer_line_size", "sewer_gradient_ok", "drawing_matches", "inspection_chamber", "road_reserve_permit"]


def submit_survey(aid: int, body: dict, by):
    from .readings import _save_photo
    from .schemes import check
    by = need_user(by)
    a = _app(aid)
    if a["status"] not in ("SURVEY", "SURVEYED"):
        raise HTTPException(400, "This application is not waiting for a survey")
    if a["status"] == "SURVEYED" and db.fetch_one("SELECT 1 FROM cis_approvals WHERE entity='application' AND ref=%s AND decision='APPROVED'", (a["app_no"],)):
        raise HTTPException(400, "Approval has started: the survey can no longer be changed")
    if a["surveyor"] and a["surveyor"].lower() != by.lower() and not body.get("on_behalf"):
        raise HTTPException(403, f"This survey is assigned to {a['surveyor']}")
    feasible = bool(body.get("feasible", True))
    if feasible:
        if str(body.get("outlet_size") or "") not in OUTLETS:
            raise HTTPException(400, "Choose the outlet (connection) size")
        if body.get("distance_m") in (None, ""):
            raise HTTPException(400, "Enter the distance from the main line")
        if not (body.get("zone") and body.get("route")):
            raise HTTPException(400, "Confirm the zone and route")
    scheme = check(body.get("scheme"), body.get("zone"), body.get("route")) if feasible else a["scheme"]
    bom = [{"code": b["code"], "qty": float(b["qty"])} for b in (body.get("bom") or []) if b.get("code") and float(b.get("qty") or 0) > 0]
    mats = {m["code"]: m for m in db.fetch_all("SELECT * FROM cis_materials WHERE code = ANY(%s)", ([b["code"] for b in bom],))}
    unknown = [b["code"] for b in bom if b["code"] not in mats]
    if unknown:
        raise HTTPException(400, f"Unknown material(s): {', '.join(unknown)}")
    for b in bom:
        m = mats[b["code"]]
        b.update(name=m["name"], unit=m["unit"], unit_price=float(m["unit_price"]), amount=round(b["qty"] * float(m["unit_price"]), 2))
    photos = [p for p in (_save_photo(x) for x in (body.get("photos") or [])[:4]) if p]
    survey = {k: body.get(k) for k in SURVEY_FIELDS if k in body} | {"photos": photos, "surveyed_by": by, "surveyed_at": datetime.now().isoformat(),
                                                                      "lat": body.get("latitude"), "lon": body.get("longitude")}
    if not feasible and not (body.get("notes") or "").strip():
        raise HTTPException(400, "Explain why the connection is not feasible")
    db.execute("""UPDATE cis_applications SET status='SURVEYED', survey=%s, bom=%s, feasible=%s, distance_m=%s, pipe_size=%s, survey_by=%s, survey_at=now(),
                  survey_note=%s, scheme=coalesce(%s, scheme), zone=coalesce(%s, zone), route=coalesce(%s, route),
                  latitude=coalesce(%s, latitude), longitude=coalesce(%s, longitude), approvals_needed=%s,
                  fee_overrides = CASE WHEN fee_overrides ? 'materials' THEN fee_overrides - 'materials' ELSE fee_overrides END WHERE id=%s""",
               (json.dumps(survey), json.dumps(bom), feasible, body.get("distance_m") or 0, body.get("outlet_size"), by, body.get("notes"),
                scheme, body.get("zone") or None, body.get("route") or None, body.get("latitude") or None, body.get("longitude") or None,
                settings()["approvals"], aid))
    a = _app(aid)
    q = quote(a)
    db.execute("UPDATE cis_applications SET quote=%s, quote_amount=%s, upfront_amount=%s WHERE id=%s",
               (json.dumps(q["lines"]), q["total"], q["upfront"], aid))
    audit("application", a["app_no"], "SURVEY", {"feasible": feasible, "outlet": body.get("outlet_size"), "distance_m": body.get("distance_m"),
                                                 "materials": len(bom), "total": q["total"]}, by)
    return {"ok": True, "quote": q}


def quote(a: dict) -> dict:
    """Proforma: what the connection will cost and what must be paid before the account is opened."""
    fx = charges(a)
    names = {}
    if fx.get("tariff_codes"):        # descriptions from the tariff's charges (e.g. "New water connection — 1½ to 3 inches")
        from .charges import charge
        names = {k: (charge(code) or {}).get("name") for k, code in fx["tariff_codes"].items()}
    lines = []
    if float(a.get("survey_fee") or 0) > 0:
        lines.append({"bill_type": "SURVEY_FEE", "description": "Survey fee", "qty": 1, "rate": float(a["survey_fee"])})
    if fx["connection_fee"] is not None:
        lines.append({"bill_type": "NEW_CONNECTION_WATER", "description": names.get("connection_fee") or "Water connection fee", "qty": 1, "rate": fx["connection_fee"]})
    if fx["sewer_connection"] is not None:
        lines.append({"bill_type": "SEWER_CONNECTION", "description": names.get("sewer_connection") or "Sewer connection fee", "qty": 1, "rate": fx["sewer_connection"]})
    lines.append({"bill_type": "DEPOSIT", "description": names.get("deposit") or f"Deposit ({a['category']})", "qty": 1, "rate": fx["deposit"]})
    bom = a["bom"] or []
    materials = fx["materials"]
    if materials > 0:
        lines.append({"bill_type": "MATERIAL_FITTINGS", "description": "Materials and fittings" + (f" ({len(bom)} items)" if bom else ""),
                      "qty": 1, "rate": materials, "materials": True})
    total = round(sum(l["qty"] * l["rate"] for l in lines), 2)
    months = int(a["finance_months"] or 0) if a["finance_materials"] else 0
    inst = round(materials / months, 2) if months and materials > 0 else 0.0
    upfront = round(total - materials + inst, 2) if months and materials > 0 else total
    return {"lines": lines, "materials": materials, "bom": bom, "total": total, "upfront": upfront, "finance_months": months or None,
            "instalment": inst or None, "later": round(materials - inst, 2) if inst else 0.0}


def charges(a: dict) -> dict:
    """Fees for this application: the standard charges, unless an approver changed them (Deposit, Connection fee, Fittings fee)."""
    st = settings()
    f = st["fees"]
    ov = a.get("fee_overrides") or {}
    sv = refdata.service(a["service"])
    bom = a.get("bom") or []
    std_mat = round(sum(float(b["amount"]) for b in bom), 2) if bom else \
        round(max(0.0, float(a.get("distance_m") or 0) - float(f["free_metres"])) * float(f["per_metre"]), 2)
    parts = components(a)
    std = {"connection_fee": float(f["connection_fee"]) if sv.get("water") and "WATER" in parts else None,
           "sewer_connection": float(f["sewer_connection"]) if sv.get("sewer") and "SEWER" in parts else None,
           "deposit": float(f["deposit"].get(a.get("category") or "", f["deposit"].get("_default", 2500))),
           "materials": std_mat}
    src = {}
    if st.get("fees_from_tariff"):      # v3.14: the gazetted charges of the tariff in force
        from .charges import connection_fees
        tf = connection_fees(a.get("category"), (a.get("survey") or {}).get("outlet_size") or a.get("pipe_size"), "WATER" in parts and bool(sv.get("water")),
                             "SEWER" in parts and bool(sv.get("sewer")), a.get("deposit_class"))
        for k in ("connection_fee", "sewer_connection", "deposit"):
            if k in tf and std[k] is not None:
                std[k], src[k] = tf[k]
    out = {k: (float(ov[k]) if k in ov and v is not None else v) for k, v in std.items()}
    out["standard"] = std
    out["tariff_codes"] = src
    return out


def set_finance(aid: int, months: int | None, by):
    by = need_user(by)
    a = _app(aid)
    if a["status"] not in ("SUBMITTED", "SURVEY", "SURVEYED", "APPROVED") or a["paid_at"]:
        raise HTTPException(400, "Payment terms can no longer be changed")
    mx = settings()["finance_max_months"]
    if months and not 2 <= int(months) <= mx:
        raise HTTPException(400, f"Materials can be paid over 2 to {mx} months")
    db.execute("UPDATE cis_applications SET finance_materials=%s, finance_months=%s WHERE id=%s", (bool(months), months or None, aid))
    a = _app(aid)
    if a["survey"]:
        q = quote(a)
        db.execute("UPDATE cis_applications SET quote_amount=%s, upfront_amount=%s, quote=%s WHERE id=%s", (q["total"], q["upfront"], json.dumps(q["lines"]), aid))
    audit("application", a["app_no"], "PAYMENT_TERMS", {"finance_months": months}, by)
    return {"ok": True}


# ------------------------------------------------------------------ approvals
FEE_KEYS = {"deposit": "Deposit", "connection_fee": "Connection fee", "sewer_connection": "Sewer connection fee", "materials": "Fittings fee"}


def _apply_changes(c, a: dict, ch: dict, by) -> dict:
    """Approver's corrections on the approval form: scheme / zone / route and the fees. Returns what changed."""
    from .schemes import check
    diff = {}
    zone, route = (ch.get("zone") or a["zone"]), (ch.get("route") or a["route"])
    if (zone, route) != (a["zone"], a["route"]):
        scheme = check(ch.get("scheme"), zone, route)
        diff["location"] = {"from": f"{a['scheme']}/{a['zone']}/{a['route']}", "to": f"{scheme}/{zone}/{route}"}
        c.execute("UPDATE cis_applications SET scheme=%s, zone=%s, route=%s WHERE id=%s", (scheme, zone, route, a["id"]))
    if ch.get("deposit_class") and ch["deposit_class"] != a.get("deposit_class"):
        _deposit_class(ch["deposit_class"])
        diff["deposit_class"] = {"from": a.get("deposit_class"), "to": ch["deposit_class"]}
        c.execute("UPDATE cis_applications SET deposit_class=%s WHERE id=%s", (ch["deposit_class"], a["id"]))
        a = {**a, "deposit_class": ch["deposit_class"]}
        ch = {k: v for k, v in ch.items() if k != "deposit"}       # the class sets the deposit
    cur = charges(a)
    ov = dict(a.get("fee_overrides") or {})
    for k in FEE_KEYS:
        if k in ch and ch[k] not in (None, "") and cur[k] is not None:
            v = round(float(ch[k]), 2)
            if v < 0:
                raise HTTPException(400, f"{FEE_KEYS[k]} cannot be negative")
            if abs(v - cur[k]) > 0.005:
                diff[k] = {"from": cur[k], "to": v}
                ov[k] = v
    if any(k in diff for k in FEE_KEYS) or "deposit_class" in diff:
        c.execute("UPDATE cis_applications SET fee_overrides=%s WHERE id=%s", (json.dumps(ov), a["id"]))
    return diff


def _requote(c, aid):
    cur = c.execute("SELECT * FROM cis_applications WHERE id=%s", (aid,))
    a = dict(zip([d.name for d in cur.description], cur.fetchone()))
    q = quote(a)
    c.execute("UPDATE cis_applications SET quote=%s, quote_amount=%s, upfront_amount=%s WHERE id=%s", (json.dumps(q["lines"]), q["total"], q["upfront"], aid))
    return a | {"quote_amount": q["total"], "upfront_amount": q["upfront"]}


def return_to_survey(aid: int, note: str, by, send_message: bool = True):
    """Approver sends the application back to the plumber; approvals given so far no longer count."""
    by = need_user(by)
    a = _app(aid)
    if a["status"] != "SURVEYED":
        raise HTTPException(400, "Only a surveyed application waiting for approval can be returned to survey")
    if not (note or "").strip():
        raise HTTPException(400, "Write what the surveyor must check again")
    _need_any_approval_right(by)
    with db.connect() as c:
        c.execute("UPDATE cis_approvals SET decision='SUPERSEDED' WHERE entity='application' AND ref=%s AND decision='APPROVED'", (a["app_no"],))
        c.execute("INSERT INTO cis_approvals (entity, ref, level, decision, by_user, note) VALUES ('application',%s,0,'RETURNED',%s,%s)", (a["app_no"], by, note))
        c.execute("UPDATE cis_applications SET status='SURVEY', returned_count=returned_count+1 WHERE id=%s", (aid,))
        sent = _sms_surveyor(c, a["surveyor"] or a["survey_by"], a["app_no"], a, f"RETURNED: {note}") if send_message and (a["surveyor"] or a["survey_by"]) else False
        audit("application", a["app_no"], "RETURN_TO_SURVEY", {"note": note, "sms": sent}, by, c)
    return {"status": "SURVEY"}


def _need_any_approval_right(by):
    if not any(m.startswith("nc_") and "approve" in acts for m, acts in user_rights(by).items()):
        raise HTTPException(403, "Your profile has no new-connection approval rights")


def decide(aid: int, approve: bool, note: str | None, by, changes: dict | None = None, component: str | None = None):
    """One approval (or rejection) of one part (WATER / SEWER) at its next level. Water and sewer are approved separately, by
    people holding that part's level 1 / level 2 right; the application is approved when every part has the levels needed."""
    from ..auth.core import MODULES
    by = need_user(by)
    a = _app(aid)
    if a["status"] != "SURVEYED":
        raise HTTPException(400, "Only a surveyed application can be approved or rejected")
    changes = changes or {}
    if approve and changes.get("connectable") is False:
        raise HTTPException(400, "Marked not connectable: return it to survey or close the ticket")
    if not (note or "").strip():
        raise HTTPException(400, "Write your remarks" if approve else "Write the reason for closing (it goes to the customer)")
    for who, what in ((a["survey_by"], "did the survey"), (a["created_by"] if a["source"] != "PORTAL" else None, "registered this application")):
        if who and who.lower() == by.lower():
            raise HTTPException(403, f"You {what}: another person must approve it")
    comps = components(a)
    need = a["approvals_needed"] or settings()["approvals"]
    rows = db.fetch_all("SELECT component, by_user FROM cis_approvals WHERE entity='application' AND ref=%s AND decision='APPROVED'", (a["app_no"],))
    done = {c: [r["by_user"] for r in rows if (r["component"] or comps[0]) == c] for c in comps}
    pending = [c for c in comps if len(done[c]) < need]
    if component:
        component = component.upper()
        if component not in comps:
            raise HTTPException(400, f"This application has no {component.lower()} part")
        if component not in pending:
            raise HTTPException(400, f"The {component.lower()} part is already fully approved")
    rights = user_rights(by)
    pick, why = None, []
    for c in ([component] if component else pending):
        lvl = len(done[c]) + 1
        m = approval_module(c, lvl)
        if "approve" not in rights.get(m, []):
            why.append(f"the {c.lower()} part is at level {lvl}, which needs the right “{MODULES[m][0]}”")
        elif any(u.lower() == by.lower() for u in done[c]):
            why.append(f"you already approved the {c.lower()} part: the next level needs another person")
        else:
            pick = c
            break
    if not pick:
        raise HTTPException(403, "You cannot decide this application now: " + "; ".join(why))
    level = len(done[pick]) + 1
    if approve:      # v4.19: the chain's roles for this level, delegation from the registrar, step-up on the quote
        from ..approvals import service as approvals
        approvals.authorise("connection", a["app_no"], by, level, a.get("quote_amount"),
                            a["created_by"] if a["source"] != "PORTAL" else None, "registered this application")
    with db.connect() as c:
        diff = _apply_changes(c, a, changes, by) if approve else {}
        restarted = False
        if diff:
            a = _requote(c, aid)
            if rows:    # earlier approvals were for different figures: every part is approved again
                c.execute("UPDATE cis_approvals SET decision='SUPERSEDED' WHERE entity='application' AND ref=%s AND decision='APPROVED'", (a["app_no"],))
                done = {k: [] for k in comps}
                level, restarted = 1, True
        c.execute("INSERT INTO cis_approvals (entity, ref, level, component, decision, by_user, note, changes) VALUES ('application',%s,%s,%s,%s,%s,%s,%s)",
                  (a["app_no"], level, pick, "APPROVED" if approve else "REJECTED", by, note, json.dumps(diff) if diff else None))
        if not approve:
            c.execute("UPDATE cis_applications SET status='REJECTED', decision_note=%s, approved_by=%s, approved_at=now() WHERE id=%s", (note, by, aid))
            audit("application", a["app_no"], "REJECT", {"part": pick, "level": level, "note": note}, by, c)
            _sms(c, a["phone"], f"Your new connection application {a['app_no']} was not approved. {note or ''} Call {config.COMPANY['phone']} for help.".strip())
            from .marketing import emit
            emit(c, "application.stage", "application", a["app_no"], {"ref": a["app_no"], "stage": "REJECTED", "note": note})
            return {"status": "REJECTED"}
        done[pick].append(by)
        progress = {k: len(v) for k, v in done.items()}
        if any(n < need for n in progress.values()):
            audit("application", a["app_no"], f"APPROVE_{pick}_L{level}", {"note": note, "changes": diff or None}, by, c)
            return {"status": "SURVEYED", "part": pick, "level": level, "needed": need, "progress": progress, "changed": list(diff), "restarted": restarted}
        c.execute("UPDATE cis_applications SET status='APPROVED', approved_by=%s, approved_at=now(), decision_note=%s WHERE id=%s", (by, note, aid))
        audit("application", a["app_no"], "APPROVE", {"part": pick, "level": level, "upfront": a["upfront_amount"], "total": a["quote_amount"],
                                                      "changes": diff or None}, by, c)
        terms = f" (materials balance over {a['finance_months']} months)" if a["finance_materials"] else ""
        _sms(c, a["phone"], f"Your new connection {a['app_no']} is approved. Pay KES {float(a['upfront_amount']):,.0f}{terms} via M-Pesa Paybill "
                            f"{config.COMPANY['paybill']}, account {a['app_no']}. Your account number is issued once paid.")
        from .marketing import emit
        emit(c, "application.stage", "application", a["app_no"], {"ref": a["app_no"], "stage": "PENDING_PAYMENT", "amount_due": float(a["upfront_amount"] or 0)})
    return {"status": "APPROVED", "part": pick, "level": level}


# ------------------------------------------------------------------ payment -> permanent account
def check_paid(aid: int, by: str):
    """Called after every receipt against an application: once the amount due now is paid, the account is opened."""
    a = _app(aid)
    if a["status"] != "APPROVED" or a["paid_at"]:
        return None
    paid = float(db.fetch_one("SELECT coalesce(sum(amount),0) s FROM cis_payments WHERE application_id=%s AND status='POSTED'", (aid,))["s"])
    if paid + 0.5 < float(a["upfront_amount"] or 0):
        return None
    return open_account(aid, by or "system")


def account_service(a: dict) -> str:
    """Service type the new account gets: a sewer-only connection billed on a meter (own meter or borehole) is SEWER_METERED."""
    if refdata.is_sewer_only(a["service"]) and a.get("sewer_basis") in METERED_SEWER:
        return "SEWER_METERED"
    return a["service"]


def write_sewer_method(c, acc: str, basis: str | None, houses=None, category=None, service=None):
    """Keep the sewer billing method register (used by the billing engine for sewer-only accounts) in step with the basis."""
    method = {"HOUSES": "HOUSES", "AVERAGE": "AVERAGE", "OWN_METER": "ACTUAL", "BOREHOLE": "ACTUAL"}.get(basis or "")
    if not method:
        c.execute("DELETE FROM sewer_billing_method WHERE acc_no=%s", (acc,))
        return
    c.execute("""INSERT INTO sewer_billing_method (acc_no, category, service, billing_method, houses, reading, updated_at)
                 VALUES (%s,%s,%s,%s,%s,%s,now())
                 ON CONFLICT (acc_no) DO UPDATE SET billing_method=EXCLUDED.billing_method, houses=EXCLUDED.houses, category=EXCLUDED.category,
                     service=EXCLUDED.service, reading=EXCLUDED.reading, updated_at=now()""",
              (acc, category, service, method, houses if basis == "HOUSES" else None, "ACTUAL" if method == "ACTUAL" else "AVERAGE"))


def open_account(aid: int, by: str):
    from .billing import create_manual
    from .customers import _ensure_bill_types, _next_account
    from .ops import requisition
    from .store import raise_requisition
    a = _app(aid)
    q = quote(a)
    reuse = a.get("purpose") in ("OWNERSHIP", "REOPEN") and a.get("existing_acc_no")
    acc = a["existing_acc_no"] if reuse else _next_account(a["zone"], a["route"])
    svc = account_service(a)
    sv = refdata.service(svc)
    parts = components(a)
    needs_meter = ("WATER" in parts and bool(sv.get("water"))) or (a.get("sewer_basis") in METERED_SEWER and "SEWER" in parts)
    kra = a["tenant_kra_pin"] if a.get("applicant_type") == "TENANT" and a.get("tenant_kra_pin") else a["kra_pin"]
    houses = a["sewer_houses"] if a.get("sewer_basis") == "HOUSES" else a["households"]
    with db.connect() as c:
        _ensure_bill_types(c)
        if reuse:
            _reuse_account(c, a, acc, svc, kra, houses, by)
        else:
            c.execute("""INSERT INTO cis_accounts (acc_no, name, status, meter_role, service, category, scheme, zone, route, households, mobile, email,
                         plot_no, landmark, latitude, longitude, id_no, kra_pin, application_id, created_on, opening_balance, opening_date, source, updated_by,
                         meter_size, sewer_basis, sewer_source_acc, assessed_m3)
                     VALUES (%s,%s,'PENDING_INSTALL','NORMAL',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,current_date,0,current_date,'APPLICATION',%s,%s,%s,%s,%s)""",
                  (acc, a["name"], svc, a["category"], a["scheme"], a["zone"], a["route"], houses, a["phone"], a["email"],
                   a["plot_no"], a["landmark"], a["latitude"], a["longitude"], a["id_no"], kra, aid, by, (a["survey"] or {}).get("outlet_size"),
                   a.get("sewer_basis"), a.get("sewer_source_acc"), a.get("sewer_avg_m3") if a.get("sewer_basis") == "AVERAGE" else None))
        if sv.get("sewer") and not sv.get("water") and a.get("sewer_basis"):
            write_sewer_method(c, acc, a.get("sewer_basis"), houses, a["category"], svc)
        c.execute("UPDATE cis_payments SET acc_no=%s WHERE application_id=%s", (acc, aid))
        from .recurring import sync_service
        sync_service(c, acc, svc, "APPLICATION", a["app_no"], by)
        c.execute("""INSERT INTO cis_documents (owner_type, owner_ref, kind, filename, stored, mime, size, uploaded_by)
                     SELECT 'ACCOUNT', %s, d.kind, d.filename, d.stored, d.mime, d.size, d.uploaded_by FROM cis_documents d
                     WHERE d.owner_type='APPLICATION' AND d.owner_ref=%s
                       AND NOT EXISTS (SELECT 1 FROM cis_documents x WHERE x.owner_type='ACCOUNT' AND x.owner_ref=%s AND x.stored=d.stored)""",
                  (acc, a["app_no"], acc))
    # the sale is recognised now that it is paid: invoice what is due now (materials in full, or the first instalment)
    lines = []
    for l in q["lines"]:
        if l.get("materials") and q["finance_months"]:
            lines.append({"bill_type": "MATERIAL_FITTINGS", "qty": 1, "rate": q["instalment"], "description": f"Materials instalment 1 of {q['finance_months']}"})
        else:
            lines.append({k: l[k] for k in ("bill_type", "qty", "rate", "description")})
    inv = create_manual({"acc_nos": [acc], "lines": lines, "note": f"new connection {a['app_no']}"}, by)["invoices"][0]
    job, rq, sj = None, None, None
    with db.connect() as c:
        if q["finance_months"]:
            no = next_ref(c, "PP")
            pid = c.execute("""INSERT INTO cis_payment_plans (plan_no, acc_no, arrears, down_payment, installments, installment, start_date, status,
                                   created_by, approved_by, approved_at, plan_type, application_id, note)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,'ACTIVE',%s,%s,now(),'MATERIALS',%s,%s) RETURNING id""",
                            (no, acc, q["materials"], q["instalment"], q["finance_months"], q["instalment"], date.today(), by, by, aid,
                             f"materials for {a['app_no']}")).fetchone()[0]
            d = date.today()
            for n in range(1, q["finance_months"] + 1):
                amt = q["instalment"] if n < q["finance_months"] else round(q["materials"] - q["instalment"] * (q["finance_months"] - 1), 2)
                c.execute("INSERT INTO cis_plan_installments (plan_id, n, due_date, amount, paid, status, invoice_no) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                          (pid, n, d, amt, amt if n == 1 else 0, "PAID" if n == 1 else "DUE", inv if n == 1 else None))
                d = (d.replace(day=1) + timedelta(days=32)).replace(day=min(date.today().day, 28))
        if needs_meter:     # water (or a metered sewer): Meter management issues the meter and the materials
            job = requisition({"kind": "NEW_CONNECTION", "application_id": aid, "reason": f"New connection {a['app_no']} for {acc}"}, by, conn=c)
            c.execute("UPDATE cis_meter_jobs SET acc_no=%s, status='APPROVED', approved_by='system', approved_at=now(), "
                      "decision_note='approved with the application' WHERE id=%s", (acc, job["id"]))
            rq = raise_requisition(c, job["id"], aid, acc, (a["survey"] or {}).get("outlet_size"), a["bom"] or [], by)
        if sv.get("sewer") and "SEWER" in parts:  # sewer: Sewer works assigns a crew and records the ground installation
            sno = next_ref(c, "SJ")
            sj = c.execute("INSERT INTO cis_sewer_jobs (job_no, application_id, acc_no, created_by) VALUES (%s,%s,%s,%s) RETURNING id",
                           (sno, aid, acc, by)).fetchone()[0]
        c.execute("""UPDATE cis_applications SET status=%s, acc_no=%s, paid_at=now(), invoice_no=%s, job_id=%s, requisition_id=%s, sewer_job_id=%s
                     WHERE id=%s""", ("PAID" if needs_meter else "INSTALLING", acc, inv, job and job["id"], rq, sj, aid))
        if a["portal_user_id"]:
            c.execute("""INSERT INTO portal_accounts (user_id, acc_no, status, decided_by, decided_at) VALUES (%s,%s,'LINKED','auto: own application',now())
                         ON CONFLICT DO NOTHING""", (a["portal_user_id"], acc))
        audit("application", a["app_no"], "PAID", {"acc_no": acc, "invoice": inv, "job": job and job["job_no"], "sewer_job": sj}, by, c)
        _sms(c, a["phone"], f"Payment received for {a['app_no']}. Your account number is {acc}{' (your existing account)' if reuse else ''}. "
                            + ("Our plumber will contact you to install the meter." if needs_meter else "Our sewer team will contact you to make the connection."), acc)
        from .marketing import emit
        emit(c, "account.opened", "application", a["app_no"], {"ref": a["app_no"], "acc_no": acc, "invoice_no": inv, "crm_id": a.get("crm_id"),
                                                              "lead_id": a.get("lead_id")})
    return {"acc_no": acc, "invoice_no": inv, "job_no": job and job["job_no"], "sewer_job_id": sj}


def _reuse_account(c, a: dict, acc: str, svc: str, kra, houses, by: str):
    """Change of ownership (with a service added) or re-opening: the existing account number is kept and brought up to date."""
    from .archive import archive_owner
    cur = c.execute("SELECT name, mobile, email, id_no, kra_pin, status, service, category, plot_no, landmark, zone, route, households FROM cis_accounts WHERE acc_no=%s",
                    (acc,))
    old = dict(zip([d.name for d in cur.description], cur.fetchone()))
    arc = archive_owner(c, acc, a["app_no"], by) if a["purpose"] == "OWNERSHIP" else None
    new = {"name": a["name"], "mobile": a["phone"], "email": a["email"], "id_no": a["id_no"], "kra_pin": kra, "service": svc, "category": a["category"],
           "plot_no": a["plot_no"], "landmark": a["landmark"], "scheme": a["scheme"], "zone": a["zone"], "route": a["route"], "households": houses,
           "latitude": a["latitude"], "longitude": a["longitude"], "application_id": a["id"]}
    if a.get("sewer_basis") and "SEWER" in components(a):
        new |= {"sewer_basis": a["sewer_basis"], "sewer_source_acc": a.get("sewer_source_acc"),
                "assessed_m3": a.get("sewer_avg_m3") if a.get("sewer_basis") == "AVERAGE" else None}
    if a["purpose"] == "REOPEN":
        new["status"] = "PENDING_INSTALL"
    c.execute(f"UPDATE cis_accounts SET {', '.join(f'{k}=%s' for k in new)}, updated_by=%s, updated_at=now() WHERE acc_no=%s", (*new.values(), by, acc))
    personal = {"name", "mobile", "email", "id_no", "kra_pin"}
    for k, v in new.items():
        if k in old and str(old[k] if old[k] is not None else "") != str(v if v is not None else ""):
            o = f"(archived {arc})" if arc and k in personal else old[k]       # the old owner's details live only in the archive
            c.execute("INSERT INTO cis_account_changes (acc_no, field, old, new, reason, by_user) VALUES (%s,%s,%s,%s,%s,%s)",
                      (acc, k, None if o is None else str(o), None if v is None else str(v), f"{PURPOSES[a['purpose']].lower()} {a['app_no']}", by))


def invoice_due_instalments(by: str):
    """Materials instalments that have fallen due are invoiced to the account (run with each billing approval)."""
    from .billing import create_manual
    rows = db.fetch_all("""SELECT i.*, p.acc_no, p.installments, p.plan_no FROM cis_plan_installments i JOIN cis_payment_plans p ON p.id=i.plan_id
                           WHERE p.plan_type='MATERIALS' AND p.status='ACTIVE' AND i.invoice_no IS NULL AND i.due_date <= current_date ORDER BY i.due_date""")
    out = []
    for r in rows:
        inv = create_manual({"acc_nos": [r["acc_no"]], "lines": [{"bill_type": "MATERIAL_FITTINGS", "qty": 1, "rate": float(r["amount"]),
                                                                  "description": f"Materials instalment {r['n']} of {r['installments']} ({r['plan_no']})"}]}, by)["invoices"][0]
        db.execute("UPDATE cis_plan_installments SET invoice_no=%s, status='INVOICED' WHERE plan_id=%s AND n=%s", (inv, r["plan_id"], r["n"]))
        out.append(inv)
    db.execute("""UPDATE cis_payment_plans p SET status='COMPLETED' WHERE plan_type='MATERIALS' AND status='ACTIVE'
                  AND NOT EXISTS (SELECT 1 FROM cis_plan_installments i WHERE i.plan_id=p.id AND i.invoice_no IS NULL)""")
    return {"invoiced": len(out), "invoices": out}


def cancel(aid: int, reason: str, by, customer: bool = False):
    a = _app(aid)
    if a["status"] not in ("SUBMITTED", "SURVEY", "SURVEYED", "APPROVED") or a["paid_at"]:
        raise HTTPException(400, "This application can no longer be cancelled")
    db.execute("UPDATE cis_applications SET status='CANCELLED', decision_note=%s WHERE id=%s",
               (("withdrawn by the applicant: " if customer else "") + (reason or ""), aid))
    audit("application", a["app_no"], "CANCEL", {"reason": reason}, by)
    return {"ok": True}


def proforma_pdf(aid: int) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from .. import documents as D
    a = _app(aid)
    if not a["survey"]:
        raise HTTPException(400, "The quotation is ready after the survey")
    q = quote(a)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=16 * mm, title=f"Quotation {a['app_no']}")
    W = A4[0] - 28 * mm
    story = [D._header(W, "QUOTATION (PROFORMA)", [("Reference", a["app_no"]), ("Date", D.fdate(date.today())), ("Status", a["status"].title())]),
             Spacer(1, 4 * mm),
             D._panel("Applicant", [("Name", a["name"]), ("ID", a["id_no"] or ""), ("Phone", a["phone"] or ""),
                                    ("Premises", f"{a['plot_no'] or ''} {a['landmark'] or ''} · {a['zone'] or ''} / {a['route'] or ''}"),
                                    ("Connection", f"{a['category']} · {(a['service'] or '').replace('_', ' ').lower()} · outlet {a['pipe_size'] or '-'}\"")], W),
             Spacer(1, 4 * mm)]
    data = [["#", "Item", "Amount (KES)"]] + [[str(i), l["description"], D.money(l["qty"] * l["rate"])] for i, l in enumerate(q["lines"], 1)]
    data.append(["", "Total", D.money(q["total"])])
    story.append(D._grid(data, [10 * mm, W - 50 * mm, 40 * mm], num_cols=(2,), total_row=True))
    if q["bom"]:
        story += [Spacer(1, 3 * mm), Paragraph("Materials and fittings", D.S["h3"] if "h3" in D.S else D.S["note"])]
        bd = [["Item", "Qty", "Unit", "Rate", "Amount"]] + [[b["name"], D.plain(b["qty"]), b["unit"], D.money(b["unit_price"]), D.money(b["amount"])] for b in q["bom"]]
        story.append(D._grid(bd, [W - 110 * mm, 20 * mm, 20 * mm, 32 * mm, 38 * mm], num_cols=(1, 3, 4), size=8))
    terms = (f"Materials (KES {D.money(q['materials'])}) are paid over {q['finance_months']} months: KES {D.money(q['instalment'])} now and the rest "
             "monthly with your water bill." if q["finance_months"] else "")
    story += [Spacer(1, 4 * mm), D._amount_box(80 * mm, "Pay now", q["upfront"], f"M-Pesa Paybill {config.COMPANY['paybill']}, account {a['app_no']}"),
              Spacer(1, 3 * mm), Paragraph(D._esc("This quotation is not a tax invoice. The invoice and your permanent account number are issued "
                                                  "when payment is received. " + terms), D.S["note"])]
    D._build(doc, story)
    return buf.getvalue()
