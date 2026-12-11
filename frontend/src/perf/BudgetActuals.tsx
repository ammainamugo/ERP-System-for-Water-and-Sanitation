import { PageHeader } from "../components/ui";
import ActualsGrid from "./ActualsGrid";
import { PeriodBar, usePeriod } from "./common";
import { LineEntry } from "./DataEntry";
import { Tabs } from "../components/ui";
import { useState } from "react";

/** Budget module: actuals by budget line (ERP expenditure, other income) for the month or the whole year. */
export default function BudgetActuals() {
  const p = usePeriod();
  const [tab, setTab] = useState(p.sp.get("tab") ?? "month");
  return (
    <>
      <PageHeader title="Budget actuals"
        sub={<>Actuals for each budget line - mostly expenditure from the ERP trial balance. Revenue lines come from the billing data and are greyed out.
          Type the figures, or download the template for a month or the whole year and import it; imported figures show in the boxes.</>} />
      <PeriodBar p={p} />
      <Tabs tabs={[["month", "One month"], ["year", "Whole year"]]} value={tab} onChange={(t) => { setTab(t); p.set({ tab: t }); }} />
      {p.fy && p.month && tab === "month" && <LineEntry fy={p.fy} month={p.month} />}
      {p.fy && p.month && tab === "year" && <ActualsGrid key={`${p.fy}|${p.month}`} kind="lines" fy={p.fy} month={p.month} />}
    </>
  );
}
