"""Tariff charges (v3.14): the gazetted miscellaneous charges and billing criteria, kept with each tariff version.

A tariff version (Tariffs screen) holds the water blocks and flat rates the billing run uses. From v3.14 it also holds
  rates["charges"]   every other charge in the gazette — deposits, connection fees, reconnection, services, exhauster,
                     penalties — each tied to a bill type, with the criteria that decide when it applies
                     (tariff class of the category, customer class, connection size, monthly volume, informal settlement)
  rates["criteria"]  the billing rules written in the gazette (sewer at 75%, KES 350 a dwelling, average of 3 months for
                     non-functional meters, sanitation levy 5% ring-fenced, indexation every July ...)
so a change of tariff is one new version with its own effective date, approved once, locked once approved.

Invoices raised by hand pick a charge for their bill type; new connection quotations take the connection fee from the
outlet size, the sewer connection fee from the category and the deposit from the deposit class.

Source of the seeded schedule: Kenya Gazette Vol. CXXVII No. 58, 21 March 2025, Gazette Notice No. 3553 — NAIVAWASCO
approved tariff structure 2024/2025 to 2028/2029 (one month's notice: in force from 21 April 2025).
"""
import json
from datetime import date

from fastapi import HTTPException

from .. import db
from .common import audit, need_user, plain

GAZETTE = "Kenya Gazette Vol. CXXVII No. 58 (21 Mar 2025), Gazette Notice No. 3553"
EFFECTIVE = date(2025, 4, 21)

GROUPS = {"DEPOSIT": "Water deposit", "CONNECTION": "New connection fees", "SEWER": "Sewer connection & services",
          "RECONNECTION": "Disconnection & reconnection", "SERVICE": "Services", "EXHAUSTER": "Exhauster services",
          "PENALTY": "Penalties"}
BASES = {"FIXED": "Fixed amount", "PER_UNIT": "Rate × quantity", "PERCENT_OF_COST": "% of a cost entered on the invoice"}
EXTRAS = {"DOUBLE_DEPOSIT": "plus double the deposit", "ESTIMATED_CONSUMPTION": "plus the estimated consumption during the illegality",
          "BACKDATE": "and billing backdated from the date of cut-off"}
CLASSES = {"domestic": "Domestic", "multi_dwelling": "Multi-dwelling units", "commercial": "Commercial / industrial / government",
           "school": "Schools, colleges & universities", "kiosk": "Water kiosks", "bulk": "Bulk water", "other": "Any other category"}
COST_CENTRES = {"WATER": "Water", "SEWER": "Sewer", "LEVY": "Sanitation levy (ring-fenced)", "OTHER": "Other / general"}
EXTRA_BILL_TYPES = {     # bill types the gazette needs that the old system did not have
    "WATER_TANKER": "Water tanker", "WATER_SALE_BOWSER": "Water sold at the bowsing point", "LEAK_DETECTION": "Leak detection",
    "STATEMENT_FEE": "Statement of account", "TURN_ON_FEE": "Turn on fee", "PRIVATE_EXHAUSTER_DUMPING": "Private exhauster dumping",
    "SELF_RECONNECTION_PENALTY": "Self-reconnection penalty", "METER_TAMPERING": "Meter tampering surcharge",
    "DIRECT_SUCTION": "Direct suction surcharge", "KIOSK_OVERCHARGING": "Kiosk overcharging penalty",
}
COST_CENTRE_OF = {"SEWER": "SEWER", "SEWER_CONNECTION": "SEWER", "RECONNECTION_FEE_SEWER": "SEWER", "SEWER_UNBLOCKING": "SEWER",
                  "EXHAUSTER": "SEWER", "EXHAUSTER_SERVICES": "SEWER", "PRIVATE_EXHAUSTER_DUMPING": "SEWER",
                  "ILLEGAL_CONNECTION_PENALTIES_SEWER_RELAT": "SEWER", "LEVY": "LEVY"}

DOM = ["domestic", "multi_dwelling"]
COM = ["commercial"]


def _c(code, name, group, bill_type, amount, unit="each", basis="FIXED", **kw):
    return {"code": code, "name": name, "group": group, "bill_type": bill_type, "basis": basis, "amount": amount, "unit": unit,
            "percent": kw.pop("percent", None), "classes": kw.pop("classes", []), "customer_class": kw.pop("customer_class", None),
            "size_min": kw.pop("size_min", None), "size_max": kw.pop("size_max", None), "m3_min": kw.pop("m3_min", None),
            "m3_max": kw.pop("m3_max", None), "informal": kw.pop("informal", None), "extras": kw.pop("extras", []),
            "non_customer": kw.pop("non_customer", False), "note": kw.pop("note", None), "active": True}


GAZETTE_CHARGES = [
    # 1.4 water deposit, by category of consumer
    _c("DEP_DOMESTIC", "Deposit — domestic", "DEPOSIT", "DEPOSIT", 2500, classes=DOM, customer_class="Domestic",
       note="Customers with only a sewer connection pay a deposit equal to a water connection's."),
    _c("DEP_RETAIL_S", "Deposit — retail shop, under 10 m³", "DEPOSIT", "DEPOSIT", 3000, classes=COM, customer_class="Retail shop", m3_max=10),
    _c("DEP_RETAIL_L", "Deposit — retail shop, over 10 m³", "DEPOSIT", "DEPOSIT", 3500, classes=COM, customer_class="Retail shop", m3_min=10),
    _c("DEP_BAR_S", "Deposit — bar & restaurant, under 15 m³", "DEPOSIT", "DEPOSIT", 4000, classes=COM, customer_class="Bar & restaurant", m3_max=15),
    _c("DEP_BAR_L", "Deposit — bar & restaurant, over 15 m³", "DEPOSIT", "DEPOSIT", 6000, classes=COM, customer_class="Bar & restaurant", m3_min=15),
    _c("DEP_HOTEL_AB_S", "Deposit — hotel class A & B, under 150 m³", "DEPOSIT", "DEPOSIT", 12000, classes=COM, customer_class="Hotel class A & B", m3_max=150),
    _c("DEP_HOTEL_AB_L", "Deposit — hotel class A & B, over 150 m³", "DEPOSIT", "DEPOSIT", 15000, classes=COM, customer_class="Hotel class A & B", m3_min=150),
    _c("DEP_HOTEL_CD_S", "Deposit — hotel class C & D, under 150 m³", "DEPOSIT", "DEPOSIT", 18000, classes=COM, customer_class="Hotel class C & D", m3_max=150),
    _c("DEP_HOTEL_CD_L", "Deposit — hotel class C & D, over 150 m³", "DEPOSIT", "DEPOSIT", 20000, classes=COM, customer_class="Hotel class C & D", m3_min=150),
    _c("DEP_HOSP_S", "Deposit — hospital / health centre, under 150 m³", "DEPOSIT", "DEPOSIT", 12000, classes=COM, customer_class="Hospital / health centre", m3_max=150),
    _c("DEP_HOSP_L", "Deposit — hospital / health centre, over 150 m³", "DEPOSIT", "DEPOSIT", 20000, classes=COM, customer_class="Hospital / health centre", m3_min=150),
    _c("DEP_SCHOOL_S", "Deposit — school / institution, under 200 m³", "DEPOSIT", "DEPOSIT", 10000, classes=["school", "commercial"], customer_class="School / institution", m3_max=200),
    _c("DEP_SCHOOL_L", "Deposit — school / institution, over 200 m³", "DEPOSIT", "DEPOSIT", 20000, classes=["school", "commercial"], customer_class="School / institution", m3_min=200),
    _c("DEP_CONSTR_MINOR", "Deposit — minor construction site (over 200 m³)", "DEPOSIT", "DEPOSIT", 15000, classes=COM, customer_class="Construction site", m3_min=200, m3_max=300),
    _c("DEP_CONSTR_MAJOR", "Deposit — major construction site (over 300 m³)", "DEPOSIT", "DEPOSIT", 50000, classes=COM, customer_class="Construction site", m3_min=300),
    _c("DEP_IND_LIGHT", "Deposit — light industry, under 200 m³", "DEPOSIT", "DEPOSIT", 30000, classes=COM, customer_class="Industry", m3_max=200),
    _c("DEP_IND_MEDIUM", "Deposit — medium industry, 200 to 300 m³", "DEPOSIT", "DEPOSIT", 50000, classes=COM, customer_class="Industry", m3_min=200, m3_max=300),
    _c("DEP_IND_HEAVY", "Deposit — heavy industry, over 300 m³", "DEPOSIT", "DEPOSIT", 100000, classes=COM, customer_class="Industry", m3_min=300),
    _c("DEP_KIOSK", "Deposit — water kiosk", "DEPOSIT", "DEPOSIT", 5000, classes=["kiosk"], customer_class="Water kiosk"),
    # other charges
    _c("NC_WATER_S", "New water connection — ½ to 1 inch", "CONNECTION", "NEW_CONNECTION_WATER", 2500, size_min=0.5, size_max=1),
    _c("NC_WATER_M", "New water connection — 1½ to 3 inches", "CONNECTION", "NEW_CONNECTION_WATER", 7500, size_min=1.5, size_max=3),
    _c("NC_WATER_L", "New water connection — above 3 inches", "CONNECTION", "NEW_CONNECTION_WATER", 15000, size_min=3.01),
    _c("RC_METER", "Water reconnection — at the meter point", "RECONNECTION", "RECONNECTION_FEE_WATER", 1000),
    _c("RC_MAINS", "Water reconnection — at the mains", "RECONNECTION", "RECONNECTION_FEE_WATER", 5000, extras=["DOUBLE_DEPOSIT"]),
    _c("TANKER_8K", "Water tanker — 8,000 litres", "SERVICE", "WATER_TANKER", 2500, unit="tanker", basis="PER_UNIT", non_customer=True,
       note="Within NAIVAWASCO's area, for all consumers."),
    _c("TANKER_16K", "Water tanker — 16,000 litres", "SERVICE", "WATER_TANKER", 5000, unit="tanker", basis="PER_UNIT", non_customer=True,
       note="Within NAIVAWASCO's area, for all consumers."),
    _c("BOWSER_M3", "Water sold at the bowsing point (own tanker)", "SERVICE", "WATER_SALE_BOWSER", 130, unit="m³", basis="PER_UNIT", non_customer=True),
    _c("METER_REPLACE", "Replacement of a stolen or damaged meter", "SERVICE", "STOLEN_METERS", None, basis="PERCENT_OF_COST", percent=100,
       note="100% of the market cost of the meter."),
    _c("METER_TEST", "Meter testing on request", "SERVICE", "METER_TEST", 500),
    _c("SC_DOMESTIC", "Sewer connection — residential / domestic", "SEWER", "SEWER_CONNECTION", 5000, classes=DOM),
    _c("SC_COMMERCIAL", "Sewer connection — commercial, government, schools, universities & colleges", "SEWER", "SEWER_CONNECTION", 7500,
       classes=["commercial", "school", "bulk", "kiosk", "other"]),
    _c("SC_INDUSTRIAL", "Sewer connection — industrial", "SEWER", "SEWER_CONNECTION", 15000, classes=COM, customer_class="Industry"),
    _c("SEWER_UNBLOCK", "Private sewer unblocking", "SEWER", "SEWER_UNBLOCKING", 2500),
    _c("LEAK_DETECT", "Leak detection services", "SERVICE", "LEAK_DETECTION", 1000),
    _c("RC_SEWER", "Sewer reconnection fee", "RECONNECTION", "RECONNECTION_FEE_SEWER", 1500,
       note="KES 1,500 as corrected by the Board (the gazette notice prints 15,000)."),
    _c("STATEMENT", "Statement of account", "SERVICE", "STATEMENT_FEE", 200),
    _c("TURN_OFF", "Cutting off the supply at the consumer's request", "RECONNECTION", "TURN_OFF_FEE", 200),
    _c("TURN_ON", "Turning on the supply (not a first connection)", "RECONNECTION", "TURN_ON_FEE", 200),
    _c("EXH_COMPANY", "Company exhauster — other customers", "EXHAUSTER", "EXHAUSTER_SERVICES", 5000, informal=False, non_customer=True),
    _c("EXH_COMPANY_INF", "Company exhauster — informal settlements", "EXHAUSTER", "EXHAUSTER_SERVICES", 4000, informal=True, non_customer=True),
    _c("EXH_PRIVATE", "Private exhauster dumping into the company's sewer", "EXHAUSTER", "PRIVATE_EXHAUSTER_DUMPING", 15000,
       unit="truck per month", basis="PER_UNIT", non_customer=True),
    # penalties
    _c("PEN_ILLEGAL_W_COM", "Illegal water connection — commercial, industry, construction (fraud)", "PENALTY",
       "ILLEGAL_CONNECTION_PENALTIES_WATER_RELAT", 100000, classes=["commercial", "school", "bulk", "kiosk", "other"], extras=["ESTIMATED_CONSUMPTION"]),
    _c("PEN_ILLEGAL_W_DOM", "Illegal water connection — domestic (fraud)", "PENALTY", "ILLEGAL_CONNECTION_PENALTIES_WATER_RELAT", 30000,
       classes=DOM, extras=["ESTIMATED_CONSUMPTION"]),
    _c("PEN_KIOSK_OVERCHARGE", "Overcharging at a water kiosk (fraud)", "PENALTY", "KIOSK_OVERCHARGING", 15000, classes=["kiosk"]),
    _c("PEN_ILLEGAL_S_COM", "Illegal sewer connection — commercial, industry, construction", "PENALTY",
       "ILLEGAL_CONNECTION_PENALTIES_SEWER_RELAT", 100000, classes=COM),
    _c("PEN_ILLEGAL_S_DOM", "Illegal sewer connection — domestic, government, schools, universities & colleges", "PENALTY",
       "ILLEGAL_CONNECTION_PENALTIES_SEWER_RELAT", 30000, classes=["domestic", "multi_dwelling", "school", "commercial"],
       note="Government accounts sit in the commercial tariff class: pick this one for government premises."),
    _c("PEN_SELF_RECON", "Self-reconnection after cut-off for non-payment", "PENALTY", "SELF_RECONNECTION_PENALTY", 5000, extras=["BACKDATE"]),
    _c("PEN_TAMPER", "Tampering with a meter (removal, reversing …)", "PENALTY", "METER_TAMPERING", 5000),
    _c("PEN_SUCTION", "Direct suction from the supply line with a pump", "PENALTY", "DIRECT_SUCTION", 10000),
]

GAZETTE_CRITERIA = {
    "source": GAZETTE,
    "non_functional_meter_months": 3,          # 1.1: billed on the average of the last three months' bills
    "sewer_ratio_with_water": 0.75,            # 1.2.1(a): 75% of the water volume at the water tariff
    "disconnected_sewer_months": 3,            # 1.2.1(b): average sewer charge of the 3 months before disconnection
    "sewer_per_dwelling_no_meter": 350,        # 1.2.2: domestic, no metered water source, per single dwelling unit a month
    "sewer_ratio_metered_source": 0.75,        # 1.2.2: all other: 75% of the metered source, boreholes included
    "sanitation_levy_rate": 0.05,              # 1.4: 5% of the water bill, ring-fenced account (condition vii)
    "levy_ring_fenced": True,
    "indexation_month": 7,                     # 1.3: every July, from July 2026
    "indexation_from": "2026-07",
    "kiosk_resale_per_20l": 5,                 # 3.0(i): resale at the kiosk, KES per 20 l jerry can
    "sewer_only_deposit_as_water": True,       # 1.4: customers with only a sewer connection pay a water deposit
    "separate_cost_centres": True,             # 3.0(vi): distinct water and sewer cost centres
}
CRITERIA_LABELS = {
    "non_functional_meter_months": "Non-functional meters: billed on the average of the last N months' bills",
    "sewer_ratio_with_water": "Sewer with a water connection: share of the water volume (at the water tariff)",
    "disconnected_sewer_months": "Disconnected water accounts: sewer = average sewer charge of the last N months before disconnection",
    "sewer_per_dwelling_no_meter": "Sewer only, domestic, no metered water source: KES per dwelling unit a month",
    "sewer_ratio_metered_source": "Sewer only, any other category: share of the metered source volume (boreholes included)",
    "sanitation_levy_rate": "Sanitation levy: share of the water bill",
    "levy_ring_fenced": "Sanitation levy kept in a dedicated (ring-fenced) account",
    "indexation_month": "Annual indexation takes effect in month",
    "indexation_from": "Indexation first applies from",
    "kiosk_resale_per_20l": "Kiosk resale price, KES per 20 l jerry can",
    "sewer_only_deposit_as_water": "Sewer-only customers pay the same deposit as a water connection",
    "separate_cost_centres": "Separate water and sewer cost centres",
}


# ------------------------------------------------------------------ validation (called from the tariff validator)
def validate(charges: list) -> list[str]:
    errs, seen = [], set()
    for i, c in enumerate(charges or []):
        lab = c.get("name") or c.get("code") or f"charge {i + 1}"
        code = str(c.get("code") or "").strip()
        if not code:
            errs.append(f"{lab}: needs a code")
        elif code in seen:
            errs.append(f"Two charges have the code {code}")
        seen.add(code)
        if not str(c.get("name") or "").strip():
            errs.append(f"{code}: needs a name")
        if not str(c.get("bill_type") or "").strip():
            errs.append(f"{lab}: choose the bill type it is invoiced under")
        if c.get("basis") not in BASES:
            errs.append(f"{lab}: unknown basis {c.get('basis')}")
        elif c["basis"] == "PERCENT_OF_COST":
            if c.get("percent") in (None, "") or float(c["percent"]) <= 0:
                errs.append(f"{lab}: enter the percentage of the cost")
        elif c.get("amount") in (None, "") or float(c["amount"]) < 0:
            errs.append(f"{lab}: enter an amount of 0 or more")
        for lo, hi, what in (("size_min", "size_max", "connection size"), ("m3_min", "m3_max", "monthly volume")):
            if c.get(lo) not in (None, "") and c.get(hi) not in (None, "") and float(c[lo]) > float(c[hi]):
                errs.append(f"{lab}: the {what} range is upside down")
        for x in c.get("extras") or []:
            if x not in EXTRAS:
                errs.append(f"{lab}: unknown addition {x}")
        for x in c.get("classes") or []:
            if x not in CLASSES:
                errs.append(f"{lab}: unknown tariff class {x}")
    return errs


# ------------------------------------------------------------------ seed: the gazetted tariff as a version
def seed():
    """Load Gazette Notice 3553 as an approved tariff version (once), and the bill types its charges need."""
    for code, name in EXTRA_BILL_TYPES.items():
        db.execute("INSERT INTO cis_bill_types (code, name, series) VALUES (%s,%s,'INV') ON CONFLICT DO NOTHING", (code, name))
    for code, cc in COST_CENTRE_OF.items():
        db.execute("UPDATE cis_bill_types SET cost_centre=%s WHERE code=%s AND cost_centre IS NULL", (cc, code))
    db.execute("UPDATE cis_bill_types SET cost_centre='WATER' WHERE cost_centre IS NULL")
    _board_corrections()
    if db.fetch_one("SELECT 1 FROM tariffs WHERE rates ? 'charges' LIMIT 1"):
        return None
    base = db.fetch_one("SELECT rates FROM tariffs WHERE status='APPROVED' ORDER BY effective_from DESC, id DESC LIMIT 1")
    if not base:
        return None
    rates = dict(base["rates"])
    # the gazette's water blocks (1.1): the same as the tariff in use; the sewer and levy rules (1.2, 1.4)
    rates["blocks"] = {**rates["blocks"], "domestic": [[6, 110], [14, 120], [30, 130], [50, 140], [200, 150], [None, 160]],
                       "commercial": [[50, 130], [50, 140], [200, 150], [None, 160]], "school": [[600, 120], [600, 140], [None, 160]]}
    rates["flat"] = {**rates["flat"], "multi_dwelling": 130.0, "kiosk": 100.0}
    rates.update(sewer_ratio=0.75, sanitation_levy_rate=0.05, sewer_per_house=350.0, charges=GAZETTE_CHARGES, criteria=GAZETTE_CRITERIA)
    from ..engine.tariffs import validate_rates
    errs = validate_rates(rates)
    if errs:
        raise RuntimeError("; ".join(errs))
    tid = db.fetch_one("""INSERT INTO tariffs (name, effective_from, status, rates, reference, notes, approved_at)
                          VALUES (%s,%s,'APPROVED',%s,%s,%s,now()) RETURNING id""",
                       ("NAIVAWASCO approved tariff 2024/25–2028/29", EFFECTIVE, json.dumps(rates), "Gazette Notice No. 3553",
                        f"{GAZETTE}. WASREB approval under s.72(1)(b) and (2) of the Water Act 2016; one month's notice, so in force from "
                        "21 April 2025. Water blocks unchanged; adds the schedule of miscellaneous charges, deposits, penalties and the "
                        "billing criteria."))["id"]
    db.execute("INSERT INTO audit_log (action, dataset, record_id, after) VALUES ('load gazette','tariff',%s,%s)",
               (tid, json.dumps({"charges": len(GAZETTE_CHARGES), "source": GAZETTE})))
    return tid


BOARD_CORRECTIONS = {"RC_SEWER": (15000, 1500, "KES 1,500 as corrected by the Board (the gazette notice prints 15,000).")}


def _board_corrections():
    """Corrections the Board made to the gazetted schedule, applied once to the loaded version (recorded in the change log)."""
    for t in db.fetch_all("SELECT id, rates FROM tariffs WHERE rates ? 'charges'"):
        rates, changed = t["rates"], []
        for c in rates["charges"]:
            fix = BOARD_CORRECTIONS.get(c["code"])
            if fix and c.get("amount") == fix[0]:
                c["amount"], c["note"] = fix[1], fix[2]
                changed.append({"code": c["code"], "from": fix[0], "to": fix[1]})
        if changed:
            db.execute("UPDATE tariffs SET rates=%s, updated_at=now() WHERE id=%s", (json.dumps(rates), t["id"]))
            db.execute("INSERT INTO audit_log (action, dataset, record_id, before, after) VALUES ('board correction','tariff',%s,NULL,%s)",
                       (t["id"], json.dumps(changed)))


# ------------------------------------------------------------------ lookups
def _version(on: date | None = None, tid: int | None = None):
    if tid:
        r = db.fetch_one("SELECT id, name, effective_from, status, reference, rates FROM tariffs WHERE id=%s", (tid,))
    else:
        r = db.fetch_one("""SELECT id, name, effective_from, status, reference, rates FROM tariffs WHERE status='APPROVED'
                            AND effective_from <= %s ORDER BY effective_from DESC, id DESC LIMIT 1""", (on or date.today(),))
    if not r:
        raise HTTPException(404, "No tariff version found")
    return r


def class_of(category: str | None, rates: dict) -> str:
    cat = str(category or "").strip()
    for k, cats in (rates.get("categories") or {}).items():
        if cat in cats or cat.upper() in [c.upper() for c in cats]:
            return k if k in CLASSES else "other"
    return "other"


def schedule(on: date | None = None, tid: int | None = None):
    r = _version(on, tid)
    rates = r["rates"]
    types = {t["code"]: t for t in db.fetch_all("SELECT code, name, cost_centre, active FROM cis_bill_types")}
    rows = []
    for c in rates.get("charges") or []:
        rows.append({**c, "bill_type_name": (types.get(c["bill_type"]) or {}).get("name"), "applies": describe(c),
                     "bill_type_missing": c["bill_type"] not in types})
    versions = plain(db.fetch_all("""SELECT id, name, effective_from, status, reference, (rates ? 'charges') has_charges,
                                            jsonb_array_length(coalesce(rates->'charges','[]'::jsonb)) n
                                     FROM tariffs ORDER BY effective_from DESC, id DESC"""))
    return {"tariff": {"id": r["id"], "name": r["name"], "effective_from": r["effective_from"].isoformat(), "status": r["status"],
                       "reference": r["reference"]},
            "charges": rows, "criteria": rates.get("criteria") or {}, "criteria_labels": CRITERIA_LABELS,
            "water": {"blocks": rates.get("blocks"), "flat": rates.get("flat"), "sewer_ratio": rates.get("sewer_ratio"),
                      "sanitation_levy_rate": rates.get("sanitation_levy_rate"), "sewer_per_house": rates.get("sewer_per_house")},
            "categories": rates.get("categories"), "versions": versions,
            "groups": GROUPS, "bases": BASES, "extras": EXTRAS, "classes": CLASSES, "cost_centres": COST_CENTRES}


def describe(c: dict) -> str:
    """Plain words for when a charge applies."""
    parts = []
    if c.get("classes"):
        parts.append(", ".join(CLASSES.get(x, x).lower() for x in c["classes"]))
    if c.get("customer_class"):
        parts.append(c["customer_class"].lower())
    if c.get("size_min") is not None or c.get("size_max") is not None:
        lo, hi = c.get("size_min"), c.get("size_max")
        parts.append(f'connection {lo}"–{hi}"' if lo is not None and hi is not None else f'connection above {lo}"' if lo is not None else f'connection up to {hi}"')
    if c.get("m3_min") is not None or c.get("m3_max") is not None:
        lo, hi = c.get("m3_min"), c.get("m3_max")
        parts.append(f"{lo}–{hi} m³ a month" if lo is not None and hi is not None else f"over {lo} m³ a month" if lo is not None else f"under {hi} m³ a month")
    if c.get("informal") is True:
        parts.append("informal settlements")
    elif c.get("informal") is False:
        parts.append("not informal settlements")
    if c.get("non_customer"):
        parts.append("also non-customers")
    return "; ".join(parts) or "everyone"


def matches(c: dict, ctx: dict) -> tuple[bool, list]:
    """Does a charge apply to this customer? ctx: cls, customer_class, size (inches), m3 (a month), informal."""
    why = []
    if c.get("classes") and ctx.get("cls") and ctx["cls"] not in c["classes"]:
        why.append(f"for {', '.join(CLASSES.get(x, x).lower() for x in c['classes'])}")
    if c.get("customer_class") and ctx.get("customer_class") and c["customer_class"] != ctx["customer_class"]:
        why.append(f"for {c['customer_class'].lower()}")
    s = ctx.get("size")
    if s is not None:
        if c.get("size_min") is not None and s < float(c["size_min"]):
            why.append(f'from {c["size_min"]}"')
        if c.get("size_max") is not None and s > float(c["size_max"]):
            why.append(f'up to {c["size_max"]}"')
    m = ctx.get("m3")
    if m is not None:
        if c.get("m3_min") is not None and m < float(c["m3_min"]):
            why.append(f"over {c['m3_min']} m³")
        if c.get("m3_max") is not None and m > float(c["m3_max"]):
            why.append(f"under {c['m3_max']} m³")
    if c.get("informal") is not None and ctx.get("informal") is not None and bool(c["informal"]) != bool(ctx["informal"]):
        why.append("informal settlements" if c["informal"] else "not informal settlements")
    return (not why), why


def for_invoice(bill_type: str = "", acc_no: str = "", on: date | None = None):
    """Charges an invoice line can use, with whether each fits the account."""
    r = _version(on)
    rates = r["rates"]
    ctx = {}
    if acc_no:
        a = db.fetch_one("SELECT category, meter_size, service FROM cis_accounts WHERE acc_no=%s", (acc_no,))
        if a:
            avg = db.fetch_one("""SELECT avg(consumption) m FROM (SELECT consumption FROM cis_readings WHERE acc_no=%s AND consumption IS NOT NULL
                                  AND status NOT IN ('SUPERSEDED','CANCELLED') ORDER BY period DESC LIMIT 6) x""", (acc_no,))
            ctx = {"cls": class_of(a["category"], rates), "size": _inches(a["meter_size"]), "m3": float(avg["m"]) if avg and avg["m"] is not None else None}
    out = []
    for c in rates.get("charges") or []:
        if not c.get("active", True) or (bill_type and c["bill_type"] != bill_type):
            continue
        ok, why = matches(c, ctx) if ctx else (True, [])
        out.append({**c, "applies": describe(c), "fits": ok, "why_not": why})
    out.sort(key=lambda x: (not x["fits"], x["group"], x["name"]))
    return {"tariff": {"id": r["id"], "name": r["name"], "reference": r["reference"]}, "context": ctx, "charges": out}


def charge(code: str, on: date | None = None) -> dict | None:
    r = _version(on)
    return next((c for c in r["rates"].get("charges") or [] if c["code"] == code), None)


def _inches(v) -> float | None:
    try:
        return float(str(v).replace('"', "").strip()) if v not in (None, "") else None
    except ValueError:
        return None


# ------------------------------------------------------------------ new connection fees from the tariff
def connection_fees(category: str | None, outlet, service_water: bool, service_sewer: bool, deposit_class: str | None = None,
                    customer_class: str | None = None) -> dict:
    """Connection fee by outlet size, sewer connection fee by category, deposit by deposit class (None where the tariff has none)."""
    try:
        r = _version()
    except HTTPException:
        return {}
    rates = r["rates"]
    ch = [c for c in rates.get("charges") or [] if c.get("active", True)]
    if not ch:
        return {}
    cls = class_of(category, rates)
    size = _inches(outlet) or 0.5
    out = {"tariff_id": r["id"]}
    if service_water:
        nc = [c for c in ch if c["group"] == "CONNECTION" and matches(c, {"size": size})[0]]
        if nc:
            out["connection_fee"] = (float(nc[0]["amount"]), nc[0]["code"])
    deps = [c for c in ch if c["group"] == "DEPOSIT"]
    pick = next((c for c in deps if c["code"] == deposit_class), None) if deposit_class else None
    if not pick:
        mine = [c for c in deps if matches(c, {"cls": cls})[0]]
        if len({c["customer_class"] for c in mine}) == 1 and mine:
            pick = min(mine, key=lambda c: float(c["amount"]))
    if pick:
        out["deposit"] = (float(pick["amount"]), pick["code"])
    customer_class = customer_class or (pick or {}).get("customer_class")
    if service_sewer:       # a class-specific fee (industrial) only for that customer class; otherwise the general one for the category
        sc = [c for c in ch if c["bill_type"] == "SEWER_CONNECTION" and matches(c, {"cls": cls})[0]
              and c.get("customer_class") in (None, customer_class)]
        sc.sort(key=lambda c: c.get("customer_class") is None)
        if sc:
            out["sewer_connection"] = (float(sc[0]["amount"]), sc[0]["code"])
    out["deposit_options"] = [{"code": c["code"], "name": c["name"], "amount": c["amount"], "customer_class": c["customer_class"]}
                              for c in deps if matches(c, {"cls": cls})[0]]
    return out


# ------------------------------------------------------------------ bill types
def bill_types():
    from .billing import seed_bill_types
    seed_bill_types()
    rows = plain(db.fetch_all("""SELECT b.*, (SELECT count(*) FROM cis_invoice_lines l WHERE l.bill_type=b.code) used,
                                        (SELECT max(i.inv_date) FROM cis_invoice_lines l JOIN cis_invoices i ON i.id=l.invoice_id WHERE l.bill_type=b.code) last_used
                                 FROM cis_bill_types b ORDER BY b.periodic DESC, b.name"""))
    try:
        ch = _version()["rates"].get("charges") or []
    except HTTPException:
        ch = []
    for r in rows:
        mine = [c for c in ch if c["bill_type"] == r["code"]]
        r["charges"] = [{"code": c["code"], "name": c["name"], "amount": c["amount"], "basis": c["basis"], "percent": c.get("percent")} for c in mine]
    return {"rows": rows, "cost_centres": COST_CENTRES}


def save_bill_type(body: dict, by):
    import re
    by = need_user(by)
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name the bill type")
    code = re.sub(r"[^A-Z0-9]+", "_", str(body.get("code") or name).upper()).strip("_")[:40]
    if body.get("cost_centre") and body["cost_centre"] not in COST_CENTRES:
        raise HTTPException(400, "Choose the cost centre")
    if body.get("default_amount") not in (None, "") and float(body["default_amount"]) < 0:
        raise HTTPException(400, "The default amount cannot be negative")
    cur = db.fetch_one("SELECT * FROM cis_bill_types WHERE code=%s", (code,))
    if cur and cur["periodic"] and body.get("active") is False:
        raise HTTPException(400, "Monthly bill types (water, sewer, levy, meter rent) cannot be switched off here")
    db.execute("""INSERT INTO cis_bill_types (code, name, series, default_amount, active, cost_centre, gl_code, description, needs_reason)
                  VALUES (%s,%s,'INV',%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, default_amount=EXCLUDED.default_amount, active=EXCLUDED.active,
                     cost_centre=EXCLUDED.cost_centre, gl_code=EXCLUDED.gl_code, description=EXCLUDED.description, needs_reason=EXCLUDED.needs_reason""",
               (code, name, body.get("default_amount") if body.get("default_amount") not in ("",) else None, body.get("active", True),
                body.get("cost_centre") or "OTHER", body.get("gl_code") or None, body.get("description") or None, bool(body.get("needs_reason"))))
    audit("settings", f"bill_type:{code}", "SAVE", {k: body.get(k) for k in ("name", "default_amount", "active", "cost_centre", "gl_code", "needs_reason")}, by)
    return {"code": code}
