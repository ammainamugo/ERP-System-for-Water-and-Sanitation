"""v4.16: billing, receipts and adjustments post to the ledger automatically after each upload."""
import secrets
from datetime import date

import pandas as pd

from app import db, pipeline
from app import posting_sources as S
from app.gl import posting as P

MONTH = date(2097, 3, 1)          # far future: only this test's receipts are in it


def _receipts_file(tmp_path, n=3, mpesa=True):
    rows = [{"RCPT CODE": f"RT{secrets.token_hex(4).upper()}", "REFERENCE": ("SK" + secrets.token_hex(4).upper()) if mpesa and i else f"9{i:011d}",
             "ACCOUNT": "10100276", "ACCOUNT NAME": "TEST", "BILL TYPE": "Water Bill", "AMOUNT": 100 * (i + 1),
             "RCPT DATE": f"2097-03-{i + 10}", "CATEGORY": "RESIDENTIAL/DOMESTIC", "CONNECTION TYPE": "", "SERVICE TYPE": "WATER ONLY"}
            for i in range(n)]
    path = tmp_path / f"collections_{secrets.token_hex(3)}.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path, sum(r["AMOUNT"] for r in rows)


def _net(month, account, source="receipts"):
    r = db.fetch_one("""SELECT coalesce(sum(l.debit - l.credit), 0) n FROM gl_posting_lines l JOIN gl_postings p ON p.id=l.posting_id
                        WHERE p.source=%s AND p.period=%s AND l.account_no=%s""", (source, month, account))
    return float(r["n"])


def _upload(path):
    uid = pipeline.register_upload(path, path.name)
    pipeline.process_upload(uid)
    return db.fetch_one("SELECT status, message FROM uploads WHERE id=%s", (uid,))


def test_upload_posts_its_months(tmp_path):
    P.save_auto_settings({"auto_post": True, "from": "2025-07"}, "pytest")
    path, total = _receipts_file(tmp_path)
    up = _upload(path)
    assert up["status"] == "done" and "ledger (receipts): posted Mar 2097" in up["message"]
    loaded = float(db.fetch_one("SELECT sum(amount) s FROM collections WHERE period=%s", (MONTH,))["s"])
    assert abs(_net(MONTH, "P-1200") + loaded) < 0.01                    # the receivable is credited with every shilling loaded
    st = {s["period"]: s for s in S.status("receipts", MONTH)}
    assert st[MONTH]["state"] == "UP_TO_DATE"


def test_second_upload_reverses_and_reposts(tmp_path):
    P.save_auto_settings({"auto_post": True, "from": "2025-07"}, "pytest")
    _upload(_receipts_file(tmp_path)[0])
    path, total = _receipts_file(tmp_path, n=2)
    up = _upload(path)
    assert "previous reversed" in up["message"]
    billed = float(db.fetch_one("SELECT sum(amount) s FROM collections WHERE period=%s", (MONTH,))["s"])
    assert abs(_net(MONTH, "P-1200") + billed) < 0.01                    # the ledger equals what is loaded, no double count


def test_switched_off_and_old_months(tmp_path):
    try:
        P.save_auto_settings({"auto_post": False}, "pytest")
        assert S.after_upload("collections", [MONTH], 0) == ["not posted to the ledger (automatic posting is off)"]
        P.save_auto_settings({"auto_post": True, "from": "2098-01"}, "pytest")
        note = S.after_upload("collections", [MONTH], 0)[0]
        assert "before Jan 2098 not posted" in note
    finally:
        P.save_auto_settings({"auto_post": True, "from": None}, "pytest")


def test_closed_month_left_alone(tmp_path):
    P.save_auto_settings({"auto_post": True, "from": "2025-07"}, "pytest")
    P.set_period(MONTH, "CLOSED", "pytest")
    try:
        path, _ = _receipts_file(tmp_path, n=1)
        up = _upload(path)
        assert up["status"] == "done" and "closed, not posted: Mar 2097" in up["message"]
    finally:
        P.set_period(MONTH, "OPEN", "pytest")


def test_other_file_types_do_not_post():
    assert S.after_upload("listing", [MONTH], 0) == [] and S.after_upload("sewer_method", [MONTH], 0) == []


def test_default_start_is_the_first_month_posted():
    P.save_auto_settings({"from": None}, "pytest")
    first = db.fetch_one("SELECT min(period) p FROM gl_postings WHERE kind='ORIGINAL'")["p"]
    assert P.auto_settings()["from"] == first
