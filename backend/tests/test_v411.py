"""v4.11: debt ageing by bill type; billed-but-not-paying with bill type and aged debt."""
from datetime import date

from fastapi.testclient import TestClient

from app.analysis import aging, nonpaying as N

P = date.fromisoformat(aging.periods()[-1])


def test_bill_type_split_adds_up_to_the_ageing():
    a, t = aging.accounts(P, {}), aging.by_type(P, {})
    for k in aging.KEYS + ["debt", "credit", "net"]:
        assert abs(a[k].sum() - t[k].sum()) < 1, k
    per = t.groupby("acc_no")["debt"].sum().reindex(a["acc_no"]).fillna(0).values
    assert abs(per - a["debt"].values).max() < 0.01            # account by account
    s = aging.summary(P, ["bill_type"], {})
    assert s["totals"]["accounts"] == len(a) and "Bill type" in s["group_labels"]
    assert {"Water Bill", "Sewer Bill"} <= {r["bill_type"] for r in s["rows"]}
    assert any("By bill type" in n for n in s["notes"])


def test_bill_type_cell_lists_the_accounts_owing_it():
    j = aging.cell_json(P, {}, {"bill_type": "Sewer Bill"}, "debt")
    assert j["count"] > 0 and all(r["bill_type"] == "Sewer Bill" for r in j["rows"])
    assert abs(j["amount"] - aging.by_type(P, {}).query("bill_type == 'Sewer Bill'")["debt"].sum()) < 1


def test_nonpaying_debt_is_aged_like_debt_ageing():
    df = N.accounts(P, 3, {})
    ag = aging.accounts(P, {}).set_index("acc_no")
    for k in ["debt"] + aging.KEYS:
        assert abs(df[k].sum() - ag.loc[df["acc_no"], k].sum()) < 1
    s = N.summary(P, 3, ["zone"], {})
    assert abs(sum(r["debt"] for r in s["rows"]) - s["totals"]["debt"]) < 1
    assert len(s["aging_bands"]) == len(aging.BUCKETS)


def test_nonpaying_by_bill_type():
    s = N.summary(P, 3, ["status", "bill_type"], {})
    assert s["split"] and abs(sum(r["debt"] for r in s["rows"]) - s["totals"]["debt"]) < 1
    assert all(r["balance"] is None for r in s["rows"])          # per-account figures are not split
    assert s["totals"]["accounts"] == len(N.accounts(P, 3, {}))
    r = N.account_rows(P, 3, {}, {"bill_type": "Water Bill"})
    assert r["count"] > 0 and r["bill_type"] == "Water Bill"
    assert len(N.workbook(P, 3, ["bill_type"], {})) > 5000


def _signed_in_admin():
    """A throwaway administrator for this test run (no real credentials in the code)."""
    import secrets
    from app import db
    from app.auth import core
    from app.main import app
    name, pw = "pytest_admin", "T" + secrets.token_hex(8) + "9"
    db.execute("DELETE FROM sys_sessions WHERE user_id IN (SELECT id FROM sys_users WHERE username=%s)", (name,))
    db.execute("DELETE FROM sys_users WHERE username=%s", (name,))
    core.create_user({"username": name, "full_name": "pytest", "profile": "Administrator", "password": pw, "must_change": False}, "pytest")
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": pw}).status_code == 200
    return c


def test_endpoints_take_bill_type():
    c = _signed_in_admin()
    assert c.get("/api/aging", params={"group": "bill_type"}).status_code == 200
    assert c.get("/api/aging/accounts", params={"measure": "debt", "k_bill_type": "Water Bill"}).json()["count"] > 0
    assert c.get("/api/reports/nonpaying", params={"group": "scheme,bill_type"}).json()["split"] is True
    assert c.get("/api/reports/nonpaying/accounts", params={"k_bill_type": "Sewer Bill"}).json()["count"] > 0
