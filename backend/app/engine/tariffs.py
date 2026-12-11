"""Tariffs and account classifications used by the billing rules.

The rates themselves are stored in the database as tariff versions, each with the
date it takes effect (see app/tariff_store.py) and edited on the Tariffs screen.
DEFAULT_RATES below is the tariff from billing_analysis_calculator_v5.py; it seeds
the first version on a new installation and is what the unit tests use.
"""
from dataclasses import dataclass

INACTIVE_STATUSES = [
    "CA", "CANCELLED", "DORMANT", "NAWC", "PENDING_PAYMENT", "TERMINATED", "CHECK METER",
]
CONP_STATUS = "CONP"
ACTIVE_STATUS = "ON"

WATER_ONLY = "WATER_ONLY"
SEWER_ONLY = "SEWER_ONLY"
WATER_AND_SEWER = "WATER_AND_SEWER"
WATER_AND_SEWE = "WATER_AND_SEWE"

BILLING_HOUSES = "HOUSES"
BILLING_AVERAGE = "AVERAGE"
BILLING_ACTUAL = "ACTUAL"
BILLING_NO_BILL = "NO BILL - INACTIVE ACCOUNT"
SEWER_METHODS = [BILLING_HOUSES, BILLING_AVERAGE, BILLING_ACTUAL, "ESTIMATE", BILLING_NO_BILL]

INF = float("inf")

# Rates as stored. Blocks are [size m3, KES per m3]; a size of null = everything above.
DEFAULT_RATES = {
    "blocks": {
        "domestic": [[6, 110], [14, 120], [30, 130], [50, 140], [200, 150], [None, 160]],
        "commercial": [[50, 130], [50, 140], [200, 150], [None, 160]],
        "school": [[600, 120], [600, 140], [None, 160]],
        "default": [[50, 130], [50, 140], [200, 150], [None, 160]],
    },
    "flat": {"multi_dwelling": 130.0, "kiosk": 100.0, "bulk": 130.0},
    "categories": {
        "domestic": ["Residential(individual)"],
        "commercial": ["COMMERCIAL/INDUSTRIAL", "COMMERCIAL/INDUSTRIA", "GOVERNMENT"],
        "school": ["SCHOOLS < 600 M3 PER"],
        "multi_dwelling": ["MULTI DWELLING UNITS"],
        "kiosk": ["WATER KIOSKS", "WATER KIOSKS (prepaid)"],
        "bulk": ["BULK WATER ACCOUNT"],
        "exhauster": ["EXHAUSTER"],
    },
    "sewer_ratio": 0.75,            # sewer volume = 75% of water volume
    "sanitation_levy_rate": 0.05,   # 5% of the water bill
    "sewer_per_house": 350.0,       # sewer-only accounts billed by houses
    "sewer_flat_zero_cons": 350.0,  # domestic ON sewer accounts with no billable volume
    "exhauster_charge": 15000.0,
}

BLOCK_LABELS = {"domestic": "Domestic", "commercial": "Commercial & government", "school": "Schools",
                "default": "All other categories"}
FLAT_LABELS = {"multi_dwelling": "Multi dwelling units", "kiosk": "Water kiosks", "bulk": "Bulk water"}
CATEGORY_LABELS = {"domestic": "Domestic (graduated)", "commercial": "Commercial & government (graduated)",
                   "school": "Schools (graduated)", "multi_dwelling": "Multi dwelling (flat rate)",
                   "kiosk": "Kiosks (flat rate)", "bulk": "Bulk water (flat rate)", "exhauster": "Exhauster (fixed charge)"}


def _blocks(rows):
    return [(INF if size in (None, "", "inf") else float(size), float(rate)) for size, rate in rows]


@dataclass(frozen=True)
class Tariff:
    """One tariff version, in the shape the rules engine uses."""
    id: int | None
    name: str
    domestic_blocks: list
    commercial_blocks: list
    school_blocks: list
    default_blocks: list
    multi_dwelling_flat: float
    kiosk_flat: float
    bulk_flat: float
    domestic_categories: list
    commercial_categories: list
    school_categories: list
    multi_dwelling: list
    kiosk_categories: list
    bulk_categories: list
    exhauster_categories: list
    sewer_ratio: float
    sanitation_levy_rate: float
    sewer_per_house: float
    sewer_flat_zero_cons: float
    exhauster_charge: float

    @classmethod
    def from_rates(cls, rates: dict, id: int | None = None, name: str = "Default") -> "Tariff":
        b, f, c = rates["blocks"], rates["flat"], rates["categories"]
        return cls(
            id=id, name=name,
            domestic_blocks=_blocks(b["domestic"]), commercial_blocks=_blocks(b["commercial"]),
            school_blocks=_blocks(b["school"]), default_blocks=_blocks(b["default"]),
            multi_dwelling_flat=float(f["multi_dwelling"]), kiosk_flat=float(f["kiosk"]), bulk_flat=float(f["bulk"]),
            domestic_categories=list(c["domestic"]), commercial_categories=list(c["commercial"]),
            school_categories=list(c["school"]), multi_dwelling=list(c["multi_dwelling"]),
            kiosk_categories=list(c["kiosk"]), bulk_categories=list(c["bulk"]),
            exhauster_categories=[x.upper() for x in c["exhauster"]],
            sewer_ratio=float(rates["sewer_ratio"]), sanitation_levy_rate=float(rates["sanitation_levy_rate"]),
            sewer_per_house=float(rates["sewer_per_house"]), sewer_flat_zero_cons=float(rates["sewer_flat_zero_cons"]),
            exhauster_charge=float(rates["exhauster_charge"]),
        )


DEFAULT = Tariff.from_rates(DEFAULT_RATES, name="v5 tariff")


def validate_rates(rates: dict) -> list[str]:
    """Problems that would stop a tariff being used (empty list = fine)."""
    errs = []
    try:
        for key, label in BLOCK_LABELS.items():
            rows = rates["blocks"][key]
            if not rows:
                errs.append(f"{label}: at least one block is needed")
                continue
            for i, (size, rate) in enumerate(rows):
                last = i == len(rows) - 1
                if last and size not in (None, ""):
                    errs.append(f"{label}: the last block must have no upper size (it covers everything above)")
                if not last and (size in (None, "") or float(size) <= 0):
                    errs.append(f"{label}: block {i + 1} needs a size above 0")
                if rate in (None, "") or float(rate) < 0:
                    errs.append(f"{label}: block {i + 1} needs a rate of 0 or more")
        for key, label in FLAT_LABELS.items():
            if rates["flat"][key] in (None, "") or float(rates["flat"][key]) < 0:
                errs.append(f"{label}: rate must be 0 or more")
        for key in ("sewer_ratio", "sanitation_levy_rate"):
            v = float(rates[key])
            if not 0 <= v <= 5:
                errs.append(f"{key.replace('_', ' ')} must be between 0 and 5 (e.g. 0.75 for 75%)")
        for key in ("sewer_per_house", "sewer_flat_zero_cons", "exhauster_charge"):
            if float(rates[key]) < 0:
                errs.append(f"{key.replace('_', ' ')} must be 0 or more")
        seen = {}
        for key, cats in rates["categories"].items():
            for cat in cats:
                if cat in seen:
                    errs.append(f"Category '{cat}' is in both {CATEGORY_LABELS.get(seen[cat], seen[cat])} and {CATEGORY_LABELS.get(key, key)}")
                seen[cat] = key
    except (KeyError, TypeError, ValueError) as e:
        errs.append(f"Tariff is incomplete or has a non-number: {e}")
    if rates.get("charges") is not None:        # v3.14: gazetted miscellaneous charges kept with the version
        try:
            from ..cis.charges import validate as _vc
            errs += _vc(rates["charges"])
        except (TypeError, ValueError) as e:
            errs.append(f"Charges: {e}")
    return errs


def as_dict(t: Tariff = DEFAULT):
    """Kept for the old /api/settings/tariffs endpoint."""
    def blocks(b):
        out, start = [], 0
        for size, rate in b:
            end = None if size == INF else start + size
            out.append({"from": start, "to": end, "rate": rate})
            start = end if end is not None else start
        return out
    return {
        "name": t.name,
        "graduated": {
            ", ".join(t.domestic_categories): blocks(t.domestic_blocks),
            ", ".join(t.commercial_categories): blocks(t.commercial_blocks),
            ", ".join(t.school_categories): blocks(t.school_blocks),
            "Other categories": blocks(t.default_blocks),
        },
        "flat": {", ".join(t.multi_dwelling): t.multi_dwelling_flat, ", ".join(t.kiosk_categories): t.kiosk_flat,
                 ", ".join(t.bulk_categories): t.bulk_flat},
        "sewer_ratio": t.sewer_ratio, "sanitation_levy_rate": t.sanitation_levy_rate,
        "sewer_per_house": t.sewer_per_house, "sewer_flat_zero_consumption_domestic": t.sewer_flat_zero_cons,
        "exhauster_charge": t.exhauster_charge, "inactive_statuses": INACTIVE_STATUSES,
    }
