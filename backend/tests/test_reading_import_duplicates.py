"""The old system's ALL METER READINGS report lists an account more than once when a reading was redone. The import keeps the
row that became the bill (ACTIVE with an invoice), else the one waiting for approval (PENDING), never a CANCELLED one, and asks
for attention only when two rows of the same standing carry different readings."""
from datetime import date

import pytest

from app import db
from app.cis import readings as R

HEAD = "#,Acc No,Customer Name,Date,Current ,Prev ,Mtr ,Avg ,Invoice,Meter Status,Exception reason & M.reader ,Exception Type,Reading Type,Approver One,Remarks,Approver Two,Remarks,Acc Status,Scheme,Zone,Route"


def _row(n, acc, cur, inv, status, rtype="ACTUAL"):
    return f"{n},{acc},X,12/5/26 12:00 AM,{cur},100.00,0,6,{inv},{status},ok,,{rtype},,,,,ON,CENTRAL,CBD,R1"


@pytest.fixture
def accs():
    a = [r["acc_no"] for r in db.fetch_all("SELECT acc_no FROM cis_accounts ORDER BY acc_no LIMIT 6")]
    if len(a) < 6:
        pytest.skip("needs six accounts")
    return a


def test_repeated_rows_are_settled_by_the_old_systems_status(monkeypatch, accs):
    got = {}
    monkeypatch.setattr(R, "capture", lambda body, by, source=None: got.__setitem__(body["acc_no"], body) or {"id": 0, "status": "OK"})
    monkeypatch.setattr(R, "audit", lambda *a, **k: None)
    a, b, c, d, e, f = accs
    lines = ["ALL METER READINGS", HEAD,
             _row(1, a, 110, "BILL1", "ACTIVE"), _row(2, a, 111, "", "ACTIVE"),          # invoiced row first, then a copy without invoice
             _row(3, b, 120, "", "CANCELLED"), _row(4, b, 121, "", "PENDING"),            # cancelled vs pending -> pending
             _row(5, c, 130, "", "ACTIVE"), _row(6, c, 131, "BILL2", "ACTIVE"),           # copy without invoice, then the invoiced row
             _row(7, d, 140, "BILL3", "ACTIVE"), _row(8, d, 141, "BILL4", "ACTIVE"),      # two invoiced rows that differ: a real conflict
             _row(9, e, 150, "BILL5", "ACTIVE"), _row(10, e, 150, "BILL5", "ACTIVE"),     # the same row twice: quietly one
             _row(11, f, 160, "", "CANCELLED")]                                           # cancelled only: skipped
    out = R.import_xlsx("\n".join(lines).encode(), date(2026, 12, 1), "pytest", "ALL_METER_READINGS.csv")
    assert got[a]["cur_rdg"] == 110 and got[b]["cur_rdg"] == 121 and got[c]["cur_rdg"] == 131 and got[e]["cur_rdg"] == 150
    assert "waiting for approval in the old system" in got[b]["note"]
    assert got[d]["cur_rdg"] == 141 and f not in got
    assert out["skipped"] == 1 and out["duplicates"] == 5 and len(out["resolved"]) == 4
    assert out["error_count"] == 1 and d in out["errors"][0] and "different reading" in out["errors"][0]
