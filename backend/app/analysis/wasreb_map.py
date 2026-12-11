"""Bill type -> WASREB reporting line.

Rules are "starts with" matches on the normalised bill type (lower case, single
spaces); the longest matching rule wins. So 'illegal connection' covers
'Illegal connection penalties (water related)', '...(sewer related)' and the
truncated names in receipt exports.

The defaults reproduce the groupings in the 25.26 SALES SUMMARY and COLLECTION
workbooks (checked month by month), e.g. Connection charges = New connection water +
Sewer-connection. Bill types not listed fall into 'Others'. Users can change the
mapping in Settings; it is stored in the bill_type_map table.
"""
import re

from .. import db

CORE = ["Water", "Sewer"]
OPERATING_OTHER = [
    "Connection charges",
    "Reconnection charges",
    "Illegal connection penalties",
    "Meter rent",
    "Meter testing charges",
    "Charges for replacement of stolen meters",
    "Interests charged on arrears",
    "Charges for unblocking of sewers",
    "Discharge of sewage at treatment works",
    "Exhauster charges",
    "Others",
]
NON_OPERATING = ["Water deposits", "Sanitation levy", "Materials/Fittings"]
ALL_LINES = CORE + OPERATING_OTHER + NON_OPERATING

DEFAULTS = {
    "water bill": "Water",
    "sewer bill": "Sewer",
    "deposit": "Water deposits",
    "sanitation levy": "Sanitation levy",
    "material / fittings": "Materials/Fittings",
    "material/fittings": "Materials/Fittings",
    "new connection water": "Connection charges",
    "sewer-connection": "Connection charges",
    "sewer connection": "Connection charges",
    "reconnection fee water": "Reconnection charges",
    "reconnection fee sewer": "Reconnection charges",
    "reconnection fee": "Reconnection charges",
    "illegal connection penalties": "Illegal connection penalties",
    "illegal connection": "Illegal connection penalties",
    "meter rent": "Meter rent",
    "meter test": "Meter testing charges",
    "stolen meters": "Charges for replacement of stolen meters",
    "sewer unblocking": "Charges for unblocking of sewers",
    "exhauster": "Discharge of sewage at treatment works",
    "exhauster services": "Discharge of sewage at treatment works",
}


def norm(bill_type) -> str:
    return re.sub(r"\s+", " ", str(bill_type or "")).strip().lower()


def seed(conn):
    """Insert the default rules once (an empty table); user edits are kept afterwards."""
    if conn.execute("SELECT count(*) FROM bill_type_map").fetchone()[0]:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO bill_type_map (bill_type, wasreb_line) VALUES (%s,%s) ON CONFLICT DO NOTHING",
            list(DEFAULTS.items()))


def mapping() -> dict:
    return {r["bill_type"]: r["wasreb_line"] for r in db.fetch_all("SELECT * FROM bill_type_map")}


def line_for(bill_type, m=None) -> str:
    m = m if m is not None else mapping()
    b = norm(bill_type)
    hits = [k for k in m if b.startswith(k)]
    return m[max(hits, key=len)] if hits else "Others"


# SQL expression giving the WASREB line for a bill_type column (longest prefix rule wins)
