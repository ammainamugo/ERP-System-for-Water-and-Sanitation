"""Compare system validation results with billing_analysis_calculator_v5.py output.

Usage: python tests/parity_check.py <validated_billing_output.csv> <run_id>
"""
import sys
import pandas as pd
from app import db

ref = pd.read_csv(sys.argv[1], dtype={"ACCOUNT NO": str}, low_memory=False)
ref = ref[ref["ACCOUNT NO"].notna()]
ref["ACCOUNT NO"] = ref["ACCOUNT NO"].str.strip().str.replace(r"\.0$", "", regex=True)
sys_df = db.query_df("SELECT * FROM validation_results WHERE run_id=%(r)s", {"r": int(sys.argv[2])})
m = ref.merge(sys_df, left_on="ACCOUNT NO", right_on="acc_no", how="outer", indicator=True)
print("join:", m["_merge"].value_counts().to_dict())
m = m[m["_merge"] == "both"]
pairs = [("Computed Consumption", "computed_consumption"), ("Computed Water Bill", "computed_water"),
         ("Computed Sewer Bill", "computed_sewer"), ("Computed Levy", "computed_levy"),
         ("Computed Exhauster Bill", "computed_exhauster")]
ok = True
for a, b in pairs:
    d = (pd.to_numeric(m[a]) - pd.to_numeric(m[b]).astype(float)).abs() > 0.005
    print(f"{a:28s} differences: {d.sum()}")
    ok &= d.sum() == 0
    if d.any(): print(m.loc[d, ["ACCOUNT NO", a, b, "Billing Note", "billing_note"]].head())
n = (m["Billing Note"] != m["billing_note"]).sum(); print("Billing Note differences:", n); ok &= n == 0
for a, b in [("Water Bill Match", "water_match"), ("Sewer Bill Match", "sewer_match"),
             ("Levy Match", "levy_match"), ("Exhauster Bill Match", "exhauster_match")]:
    n = (m[a].astype(bool) != m[b].astype(bool)).sum(); print(f"{a:28s} differences: {n}"); ok &= n == 0
print("PARITY OK" if ok else "PARITY FAILED")
