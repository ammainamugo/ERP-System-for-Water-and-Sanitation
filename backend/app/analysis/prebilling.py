"""Pre-billing validation: runs the billing rules on a PRE listing, compares it
with the previous posted month and stores account-level results and flags."""
import json
from datetime import date

import numpy as np
import pandas as pd

from .. import config, db
from .. import tariff_store
from ..engine import rules

# PRE listing column -> billing.csv column expected by the rules engine
ENGINE_COLS = {
    "acc_no": "ACCOUNT NO", "acc_status": "ACCOUNT STATUS", "service": "SERVICE",
    "category": "CATEGORY", "prev_rdg": "PREVIOUS READING", "cur_rdg": "CURRENT READING",
    "consp": "CONSUMPTION", "water": "WATER BILL", "sewer": "SEWER BILL",
    "sanitation_levy": "SANITATION LEVY", "households": "NUMBER OF HOUSES",
    "others": "OTHERS", "reading": "READING", "exempt_type": "EXEMPT TYPE",
}

from .. import refdata  # billed statuses and water services: Settings
from ..cis.common import rules as cis_rules  # v4.12: connected status for the zero-use rule

FLAG_LABELS = {
    "WATER_MISMATCH": "Water bill differs from tariff",
    "SEWER_MISMATCH": "Sewer bill differs from rules",
    "LEVY_MISMATCH": "Sanitation levy differs",
    "EXHAUSTER_MISMATCH": "Exhauster charge differs",
    "READING_BREAK": "Previous reading != last month's current reading",
    "NEGATIVE_CONSUMPTION": "Current reading below previous reading",
    "NEGATIVE_VOLUME": "Volume billed in the listing is below zero",
    "CONSUMPTION_SPIKE": "Volume billed sharply up vs last month",
    "CONSUMPTION_DROP": "Volume billed sharply down vs last month",
    "ZERO_CONSUMPTION_ACTIVE": "Active water account with zero consumption",
    "NOT_READ": "Active water account with no reading type",
    "ESTIMATED": "Reading is an ESTIMATE",
    "STATUS_CHANGED": "Account status changed since last month",
    "NEW_ACCOUNT": "Not in last month's posted listing",
    "INACTIVE_BILLED": "Inactive account carries a bill",
    "SEWER_NOT_BILLED": "Sewer billed last month but not this month",
    "SEWER_BILL_SHIFT": "Sewer-only bill moved sharply vs last month",
    "SEWER_REGISTER_MISMATCH": "Sewer-only volume / houses differ from the sewer billing method register",
}


def history_lookups(period: date):
    """Average consumption lookups from POSTED listings before `period`."""
    sql = """
    WITH a AS (
        SELECT acc_no, consp,
               row_number() OVER (PARTITION BY acc_no ORDER BY period DESC) rn
        FROM billing_listing
        WHERE stage='POSTED' AND period < %(p)s
          AND upper(trim(reading)) = 'ACTUAL' AND consp IS NOT NULL
    ), t AS (
        SELECT acc_no, cur_rdg - prev_rdg AS true_cons,
               row_number() OVER (PARTITION BY acc_no ORDER BY period DESC) rn
        FROM billing_listing
        WHERE stage='POSTED' AND period < %(p)s
          AND upper(trim(reading)) = 'ACTUAL' AND cur_rdg - prev_rdg > 0
    )
    SELECT 'a' AS k, acc_no,
           avg(consp) FILTER (WHERE rn <= 6) AS v6,
           avg(consp) FILTER (WHERE rn <= 3) AS v3
    FROM a WHERE rn <= 6 GROUP BY acc_no
    UNION ALL
    SELECT 't', acc_no, avg(true_cons), NULL FROM t WHERE rn <= 6 GROUP BY acc_no
    """
    l6, l3, lt = {}, {}, {}
    for r in db.fetch_all(sql, {"p": period}):
        if r["k"] == "a":
            l6[r["acc_no"]] = float(r["v6"])
            if r["v3"] is not None:
                l3[r["acc_no"]] = float(r["v3"])
        else:
            lt[r["acc_no"]] = float(r["v6"])
    return l6, l3, lt


def _pct(cur, prev):
    """Same convention as the pre-billing workbook: 0->x = 100%, 0->0 = 0."""
    cur = np.nan_to_num(cur.astype(float))
    prev = np.nan_to_num(prev.astype(float))
    with np.errstate(divide="ignore", invalid="ignore"):
        v = np.where(prev == 0, np.where(cur == 0, 0.0, 1.0), (cur - prev) / np.where(prev == 0, 1, prev))
    return v


def run_validation(period: date, trigger: str = "manual") -> int:
    cur = db.query_df(
        "SELECT * FROM billing_listing WHERE stage='PRE' AND period=%(p)s", {"p": period}
    )
    if cur.empty:
        raise ValueError(f"No pre-billing listing loaded for {period:%b %Y}")

    sewer = db.fetch_all("SELECT acc_no, billing_method, volume, houses FROM sewer_billing_method")
    billing_lookup = {r["acc_no"]: (r["billing_method"] or "NAN").upper() for r in sewer}
    l6, l3, lt = history_lookups(period)
    tariff, tariff_row = tariff_store.for_period(period)
    inp = rules.EngineInputs(tariff=tariff,
        billing_lookup=billing_lookup, history_lookup_6=l6, history_lookup_3=l3,
        history_lookup_6_true=lt, use_true_actual=config.USE_TRUE_ACTUAL_AVERAGE,
    )

    eng_in = cur[list(ENGINE_COLS)].rename(columns=ENGINE_COLS)
    res = rules.run(eng_in, inp)

    prev_period = db.fetch_one(
        "SELECT max(period) AS p FROM billing_listing WHERE stage='POSTED' AND period < %(p)s",
        {"p": period},
    )["p"]
    prev = db.query_df(
        """SELECT acc_no, acc_status AS prev_status, cur_rdg AS prev_cur_rdg,
                  consp AS prev_consp, water_billed AS prev_water_billed,
                  water AS prev_water, sewer AS prev_sewer, total_bill AS prev_total,
                  reading AS prev_reading
           FROM billing_listing WHERE stage='POSTED' AND period=%(p)s""",
        {"p": prev_period},
    ) if prev_period else pd.DataFrame(columns=["acc_no"])

    out = pd.DataFrame({
        "acc_no": cur["acc_no"],
        "computed_consumption": res["Computed Consumption"].round(4),
        "computed_water": res["Computed Water Bill"],
        "computed_sewer": res["Computed Sewer Bill"],
        "computed_levy": res["Computed Levy"],
        "computed_exhauster": res["Computed Exhauster Bill"],
        "billing_note": res["Billing Note"],
        "consumption_match": res["Computed Consumption Match"].astype(bool),
        "water_match": res["Water Bill Match"].astype(bool),
        "sewer_match": res["Sewer Bill Match"].astype(bool),
        "levy_match": res["Levy Match"].astype(bool),
        "exhauster_match": res["Exhauster Bill Match"].astype(bool),
    })
    out = out.merge(prev, on="acc_no", how="left")

    # what the sewer billing method register says a sewer-only account should be billed
    reg = {r["acc_no"]: r for r in sewer}
    reg_method, reg_vol, reg_sewer = [], [], []
    for r in cur[["acc_no", "category"]].to_dict("records"):
        x = reg.get(r["acc_no"])
        m = (x["billing_method"] or "").upper() if x else None
        vol = float(x["volume"]) if x and x["volume"] is not None else None
        exp = None
        if m in (rules.BILLING_AVERAGE, "ESTIMATE") and vol is not None:
            exp = rules.compute_water_bill(r["category"], vol * tariff.sewer_ratio, tariff)
        elif m == rules.BILLING_HOUSES and x["houses"] is not None:
            exp = float(x["houses"]) * tariff.sewer_per_house
        reg_method.append(m)
        reg_vol.append(float(x["houses"]) if (m == rules.BILLING_HOUSES and x["houses"] is not None) else vol)
        reg_sewer.append(exp)
    out["register_method"], out["register_volume"], out["register_sewer"] = reg_method, reg_vol, reg_sewer
    for c in ["prev_cur_rdg", "prev_consp", "prev_water_billed", "prev_water", "prev_sewer", "prev_total"]:
        out[c] = pd.to_numeric(out[c], errors="coerce")

    c = cur.set_index("acc_no").loc[out["acc_no"]].reset_index()
    num = lambda s: pd.to_numeric(s, errors="coerce")
    out["water_billed_var"] = _pct(num(c["water_billed"]).values, out["prev_water_billed"].values)
    out["water_var"] = _pct(num(c["water"]).values, out["prev_water"].values)
    out["sewer_var"] = _pct(num(c["sewer"]).values, out["prev_sewer"].values)
    out["total_var"] = _pct(num(c["total_bill"]).values, out["prev_total"].values)

    status = c["acc_status"].fillna("").str.upper()
    service = c["service"].fillna("").str.upper()
    reading = c["reading"].fillna("").str.upper()
    active = status.isin(refdata.status_codes("billed"))
    water_svc = service.isin(refdata.service_codes("water"))
    in_prev = out["prev_status"].notna()
    wb = num(c["water_billed"]).fillna(0)
    sewer_now = num(c["sewer"]).fillna(0)
    sewer_only = service.isin(refdata.service_codes_exact(False, True))
    reg_m = out["register_method"].fillna("")
    listing_basis = np.where(reg_m == rules.BILLING_HOUSES, num(c["households"]).fillna(0), num(c["consp"]).fillna(0))
    reg_check = pd.Series((reg_m.isin([rules.BILLING_AVERAGE, "ESTIMATE", rules.BILLING_HOUSES])
                           & out["register_volume"].notna()
                           & (np.abs(listing_basis - out["register_volume"].fillna(0)) > 0.01)).values)
    pwb = out["prev_water_billed"].fillna(0)

    conds = {
        "WATER_MISMATCH": ~out["water_match"],
        "SEWER_MISMATCH": ~out["sewer_match"],
        "LEVY_MISMATCH": ~out["levy_match"],
        "EXHAUSTER_MISMATCH": ~out["exhauster_match"],
        "READING_BREAK": active & water_svc & in_prev
            & out["prev_cur_rdg"].notna() & num(c["prev_rdg"]).notna()
            & ((num(c["prev_rdg"]) - out["prev_cur_rdg"]).abs() > 0.001),
        "NEGATIVE_CONSUMPTION": active & (num(c["cur_rdg"]) < num(c["prev_rdg"])),
        "NEGATIVE_VOLUME": num(c["water_billed"]) < 0,
        "CONSUMPTION_SPIKE": active & in_prev & (wb - pwb >= config.SPIKE_MIN_M3)
            & (pd.Series(out["water_billed_var"]) > config.SPIKE_PCT),
        "CONSUMPTION_DROP": active & in_prev & (pwb >= config.SPIKE_MIN_M3)
            & (pd.Series(out["water_billed_var"]) < config.DROP_PCT),
        # v4.12: only the connected status (ON) and not water & sewer (billed sewer on its average at zero); cut off (CONP) is expected at zero
        "ZERO_CONSUMPTION_ACTIVE": (status == (cis_rules().get("connected_status") or "ON")) & water_svc
            & ~service.isin(refdata.service_codes_exact(True, True)) & (num(c["consp"]).fillna(0) == 0),
        "NOT_READ": active & water_svc & (reading == ""),
        "ESTIMATED": active & (reading == "ESTIMATE"),
        "STATUS_CHANGED": in_prev & (out["prev_status"].fillna("").str.upper() != status),
        "NEW_ACCOUNT": ~in_prev,
        "INACTIVE_BILLED": ~active & ((num(c["water"]).fillna(0) + num(c["sewer"]).fillna(0)
                                       + num(c["sanitation_levy"]).fillna(0)) > 0),
        # sewer accounts (sewer-only and water & sewer) that were billed sewer last month and not now
        "SEWER_NOT_BILLED": active & in_prev & service.str.contains("SEWE")
            & (out["prev_sewer"].fillna(0) > 0) & (sewer_now <= 0),
        # sewer-only: billed both months but the bill moved sharply
        "SEWER_BILL_SHIFT": active & in_prev & sewer_only & (out["prev_sewer"].fillna(0) > 0) & (sewer_now > 0)
            & ((sewer_now - out["prev_sewer"].fillna(0)).abs() >= config.SEWER_SHIFT_MIN_KES)
            & (pd.Series(out["sewer_var"]).abs() > config.SEWER_SHIFT_PCT),
        # sewer-only: the listing's volume / houses are not those in the register
        "SEWER_REGISTER_MISMATCH": active & sewer_only & reg_check,
    }
    flag_frame = pd.DataFrame({k: v.fillna(False).astype(bool).values for k, v in conds.items()})
    names = np.array(list(conds))
    out["flags"] = [list(names[row]) for row in flag_frame.values]

    # ---- summary ----
    billed = lambda col: float(num(c[col]).fillna(0).sum())
    summary = {
        "period": period.isoformat(),
        "prev_period": prev_period.isoformat() if prev_period else None,
        "accounts": int(len(out)),
        "active_accounts": int(active.sum()),
        "matches": {
            "water": int(out["water_match"].sum()),
            "sewer": int(out["sewer_match"].sum()),
            "levy": int(out["levy_match"].sum()),
            "exhauster": int(out["exhauster_match"].sum()),
        },
        "billed": {"water": billed("water"), "sewer": billed("sewer"),
                   "levy": billed("sanitation_levy"), "total": billed("total_bill"),
                   "volume": billed("water_billed")},
        "computed": {"water": float(out["computed_water"].sum()),
                     "sewer": float(out["computed_sewer"].sum()),
                     "levy": float(out["computed_levy"].sum())},
        "flags": {k: int(flag_frame[k].sum()) for k in conds},
        "accounts_with_bill_issues": int((~(out["water_match"] & out["sewer_match"]
                                           & out["levy_match"] & out["exhauster_match"])).sum()),
        "use_true_actual_average": config.USE_TRUE_ACTUAL_AVERAGE,
    }

    with db.connect() as conn:
        run_id = conn.execute(
            "INSERT INTO validation_runs (period, prev_period, trigger, params, summary, tariff_id) "
            "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
            (period, prev_period, trigger,
             json.dumps({"tariff": {"id": tariff.id, "name": tariff.name,
                                    "effective_from": tariff_row["effective_from"]},
                         "use_true_actual_average": config.USE_TRUE_ACTUAL_AVERAGE,
                         "spike_pct": config.SPIKE_PCT, "spike_min_m3": config.SPIKE_MIN_M3,
                         "drop_pct": config.DROP_PCT}),
             json.dumps(summary), tariff.id),
        ).fetchone()[0]
        out.insert(0, "run_id", run_id)
        db.copy_df(conn, "validation_results", out)
        # keep only the latest 5 runs per period
        conn.execute(
            """DELETE FROM validation_runs WHERE period=%s AND id NOT IN (
                 SELECT id FROM validation_runs WHERE period=%s ORDER BY id DESC LIMIT 5)""",
            (period, period),
        )
    return run_id
