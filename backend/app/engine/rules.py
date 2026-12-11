"""Billing rules - port of billing_analysis_calculator_v5.py.

The rule order and every branch are kept exactly as in the script so that the
system reproduces its results. The only differences are structural:
  * inputs (sewer methods, history averages) are passed in instead of read
    from CSV files in the working directory;
  * rates come from the tariff version passed in EngineInputs.tariff (default: v5 tariff);
  * the v5 "true ACTUAL" branch can be switched off (config.USE_TRUE_ACTUAL_AVERAGE).

Input: a DataFrame whose columns use the billing.csv names (upper case):
ACCOUNT NO, ACCOUNT STATUS, SERVICE, CATEGORY, PREVIOUS READING, CURRENT READING,
CONSUMPTION, WATER BILL, SEWER BILL, SANITATION LEVY, NUMBER OF HOUSES, OTHERS,
READING, EXEMPT TYPE.
"""
from dataclasses import dataclass, field

import pandas as pd

from .tariffs import (
    ACTIVE_STATUS, BILLING_ACTUAL, BILLING_AVERAGE, BILLING_HOUSES, CONP_STATUS, DEFAULT,
    INACTIVE_STATUSES, SEWER_ONLY, WATER_AND_SEWE, WATER_AND_SEWER, Tariff,
)


@dataclass
class EngineInputs:
    billing_lookup: dict = field(default_factory=dict)        # acc -> SEWER METHOD
    history_lookup_6: dict = field(default_factory=dict)      # acc -> mean latest 6 ACTUAL
    history_lookup_3: dict = field(default_factory=dict)      # acc -> mean latest 3 ACTUAL
    history_lookup_6_true: dict = field(default_factory=dict) # acc -> mean latest 6 true ACTUAL
    use_true_actual: bool = True
    tariff: Tariff = DEFAULT                                  # rates in force for these bills


def sanitation_levy(water_bill, t: Tariff = DEFAULT):
    return round(water_bill * t.sanitation_levy_rate, 2)


def compute_water_bill(category, consumption, t: Tariff = DEFAULT):
    consumption = float(consumption)
    cat_clean = str(category).strip()
    if cat_clean == "WATER KIOSKS (prepaid )".strip():
        cat_clean = "WATER KIOSKS (prepaid)"
    if consumption <= 0:
        return 0.0
    remaining = consumption
    bill = 0.0
    if cat_clean in t.domestic_categories:
        blocks = t.domestic_blocks
    elif cat_clean in t.commercial_categories:
        blocks = t.commercial_blocks
    elif cat_clean in t.school_categories:
        blocks = t.school_blocks
    elif cat_clean in t.multi_dwelling:
        return round(remaining * t.multi_dwelling_flat, 2)
    elif cat_clean in t.kiosk_categories:
        return round(remaining * t.kiosk_flat, 2)
    else:
        blocks = t.default_blocks
    for block_units, rate in blocks:
        if remaining <= 0:
            break
        units = min(remaining, block_units)
        bill += units * rate
        remaining -= units
    return round(bill, 2)


def compute_adjusted_consumption(row, inp: EngineInputs):
    t = inp.tariff
    service = str(row["SERVICE"]).strip().upper()
    method = inp.billing_lookup.get(str(row["ACCOUNT NO"]).strip(), "")
    prev = float(row["PREVIOUS READING"])
    curr = float(row["CURRENT READING"])
    orig_cons = float(row["CONSUMPTION"])
    houses = float(row["NUMBER OF HOUSES"])
    diff = curr - prev

    if service == SEWER_ONLY:
        if method == BILLING_ACTUAL:
            return max(0.0, diff * t.sewer_ratio)
        if method in [BILLING_AVERAGE, "ESTIMATE"]:
            return orig_cons
        if method == BILLING_HOUSES:
            return houses

    if service in [WATER_AND_SEWER, WATER_AND_SEWE] and diff == 0:
        return orig_cons

    if (
        service != SEWER_ONLY
        and str(row.get("READING", "")).strip().upper() == BILLING_AVERAGE
    ):
        return orig_cons

    return diff


def compute_bills(row, inp: EngineInputs):
    t = inp.tariff
    account_no = str(row["ACCOUNT NO"]).strip()
    status = str(row["ACCOUNT STATUS"]).strip().upper()
    service = str(row["SERVICE"]).strip().upper()
    category = str(row.get("CATEGORY", "")).strip()

    diff_cons = float(row["Computed Consumption"])
    houses = float(row["NUMBER OF HOUSES"])
    orig_cons = float(row["CONSUMPTION"])

    # 1. Inactive statuses carry no bill
    if status in INACTIVE_STATUSES:
        return (0.0, 0.0, 0.0, "INACTIVE_NO_VALUE")

    # SEWER ONLY
    if service == SEWER_ONLY:
        method = inp.billing_lookup.get(account_no, "")
        if method == BILLING_HOUSES or (houses > 0 and method == ""):
            return (0.0, houses * t.sewer_per_house, 0.0, f"SEWER_HOUSES_{int(houses)}")
        if method in [BILLING_AVERAGE, "ESTIMATE"]:
            return (0.0, compute_water_bill(category, orig_cons * t.sewer_ratio, t), 0.0,
                    "SEWER_AVERAGE_FULL_VOL")
        if method == BILLING_ACTUAL:
            sewer_vol = max(0.0, diff_cons)
            return (0.0, compute_water_bill(category, sewer_vol, t), 0.0,
                    "SEWER_ACTUAL_75%_GRADUATED")
        return (0.0, compute_water_bill(category, orig_cons * t.sewer_ratio, t), 0.0,
                "SEWER_DEFAULT")

    # Water & Sewer with zero meter difference (and reported consumption)
    prev = float(row["PREVIOUS READING"])
    curr = float(row["CURRENT READING"])
    meter_diff = curr - prev
    if service in [WATER_AND_SEWER, WATER_AND_SEWE] and meter_diff == 0 and orig_cons > 0:
        sewer_bill = compute_water_bill(category, max(0.0, orig_cons * t.sewer_ratio), t)
        return (0.0, sewer_bill, 0.0, f"ZERO_DIFF_RULE_CONS_{orig_cons:.2f}")

    # READING = AVERAGE -> bill the reported CONSUMPTION
    reading_method = str(row.get("READING", "")).strip().upper()
    if reading_method == BILLING_AVERAGE:
        avg_vol = max(0.0, orig_cons)
        has_water = "WATER" in service
        has_sewer = "SEWE" in service
        if category in t.bulk_categories:
            w_bill = avg_vol * t.bulk_flat if has_water else 0.0
            s_bill = (avg_vol * t.sewer_ratio) * t.bulk_flat if has_sewer else 0.0
        else:
            w_bill = compute_water_bill(category, avg_vol, t) if has_water else 0.0
            s_bill = compute_water_bill(category, avg_vol * t.sewer_ratio, t) if has_sewer else 0.0
        return (w_bill, s_bill, sanitation_levy(w_bill, t),
                f"AVERAGE_READING_CONS_{orig_cons:.2f}")

    billable_vol = max(0.0, diff_cons)

    # Case 1: Water & Sewer, ON/CONP, reported zero consumption -> history average
    if (
        service in [WATER_AND_SEWER, WATER_AND_SEWE]
        and status in [ACTIVE_STATUS, CONP_STATUS]
        and orig_cons == 0
    ):
        exempt_type = str(row.get("EXEMPT TYPE", "")).strip().upper()
        if status == ACTIVE_STATUS and exempt_type == "GATE LOCKED":
            return (0.0, 0.0, 0.0, "ON_GATE_LOCKED_NO_BILL")
        if status == CONP_STATUS:
            avg_cons = inp.history_lookup_3.get(account_no, 0.0)
            history_note = "AVG_3_ACTUAL"
        elif inp.use_true_actual and reading_method == BILLING_ACTUAL:
            avg_cons = inp.history_lookup_6_true.get(account_no, 0.0)
            history_note = "AVG_6_TRUE_ACTUAL"
        else:
            avg_cons = inp.history_lookup_6.get(account_no, 0.0)
            history_note = "AVG_6_ACTUAL"
        sewer_bill = compute_water_bill(category, max(0.0, avg_cons * t.sewer_ratio), t)
        return (0.0, sewer_bill, 0.0, f"ZERO_REPORTED_CONS_{history_note}_{avg_cons:.2f}")

    # Case 3: CONP with consumption
    if service in [WATER_AND_SEWER, WATER_AND_SEWE] and status == CONP_STATUS and billable_vol > 0:
        w_bill = compute_water_bill(category, billable_vol, t)
        s_bill = compute_water_bill(category, max(0.0, billable_vol * t.sewer_ratio), t)
        return (w_bill, s_bill, sanitation_levy(w_bill, t), "CONP_WITH_CONS")

    # Case 4: ON with consumption
    if service in [WATER_AND_SEWER, WATER_AND_SEWE] and status == ACTIVE_STATUS and billable_vol > 0:
        w_bill = compute_water_bill(category, billable_vol, t)
        s_bill = compute_water_bill(category, max(0.0, billable_vol * t.sewer_ratio), t)
        return (w_bill, s_bill, sanitation_levy(w_bill, t), "NORMAL_CALC")

    # Default
    if category in t.bulk_categories:
        w_bill = billable_vol * t.bulk_flat
        s_bill = (billable_vol * t.sewer_ratio) * t.bulk_flat if "SEWER" in service else 0.0
        return (w_bill, s_bill, sanitation_levy(w_bill, t), "BULK_ACCOUNT")

    if status == ACTIVE_STATUS and billable_vol == 0 and "SEWER" in service \
            and category in t.domestic_categories:
        return (0.0, t.sewer_flat_zero_cons, 0.0, "ZERO_CONS_SEWER_FLAT")

    w_bill = compute_water_bill(category, billable_vol, t)
    s_bill = compute_water_bill(category, billable_vol * t.sewer_ratio, t) if "SEWER" in service else 0.0
    return (w_bill, s_bill, sanitation_levy(w_bill, t), "NORMAL_CALC")


def compute_exhauster_bill(row, t: Tariff = DEFAULT):
    category = str(row.get("CATEGORY", "")).strip().upper()
    return t.exhauster_charge if category in t.exhauster_categories else 0.0


NUMERIC_COLS = [
    "PREVIOUS READING", "CURRENT READING", "CONSUMPTION", "WATER BILL", "SEWER BILL",
    "SANITATION LEVY", "NUMBER OF HOUSES", "OTHERS",
]


def run(df: pd.DataFrame, inp: EngineInputs) -> pd.DataFrame:
    """Apply all rules. Returns df with the script's computed/match columns added."""
    df = df.copy()
    for col in ["READING", "NUMBER OF HOUSES", "OTHERS", "CURRENT READING",
                "PREVIOUS READING", "CONSUMPTION"]:
        if col not in df.columns:
            df[col] = 0
    for col in NUMERIC_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(float)
    # Text fields: None behaves like the script's empty/NaN strings.
    for col in ["READING", "EXEMPT TYPE", "CATEGORY"]:
        if col in df.columns:
            df[col] = df[col].where(df[col].notna(), "nan")

    t = inp.tariff
    df["Computed Exhauster Bill"] = df.apply(compute_exhauster_bill, axis=1, args=(t,))
    is_exh = df["CATEGORY"].astype(str).str.strip().str.upper().isin(t.exhauster_categories)
    df["Exhauster Bill Match"] = True
    df.loc[is_exh, "Exhauster Bill Match"] = (
        (df.loc[is_exh, "OTHERS"] - df.loc[is_exh, "Computed Exhauster Bill"]).abs() < 1
    )

    df["Computed Consumption"] = df.apply(compute_adjusted_consumption, axis=1, args=(inp,))
    df["Computed Consumption Match"] = (df["Computed Consumption"] - df["CONSUMPTION"]).abs() < 0.1

    res = [compute_bills(r, inp) for r in df.to_dict("records")]
    df["Computed Water Bill"] = [r[0] for r in res]
    df["Computed Sewer Bill"] = [r[1] for r in res]
    df["Computed Levy"] = [r[2] for r in res]
    df["Billing Note"] = [r[3] for r in res]

    df["Water Bill Match"] = (df["WATER BILL"] - df["Computed Water Bill"]).abs() < 1
    df["Sewer Bill Match"] = (df["SEWER BILL"] - df["Computed Sewer Bill"]).abs() < 1
    df["Levy Match"] = (df["SANITATION LEVY"] - df["Computed Levy"]).abs() < 1
    return df
