import { useEffect, useState } from "react";
import { download, qs } from "../api";
import { MatrixTable } from "../components/MatrixTable";
import { ErrorBox, Loading, PageHeader, PeriodSelect, Tabs, useApi } from "../components/ui";

export default function BillingReport() {
  const periods = useApi<any>("/periods");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [tab, setTab] = useState("zonal");
  useEffect(() => {
    const p = periods.data?.posted as string[] | undefined;
    if (p?.length && !end) { setEnd(p[p.length - 1]); setStart(p[Math.max(0, p.length - 12)]); }
  }, [periods.data]);
  const q = qs({ start, end });
  const rep = useApi<any>(start && end ? `/reports/billing?${q}` : null);

  return (
    <>
      <PageHeader title="Billing report" sub="Monthly billing, connections and volumes by zone, with category sales."
        actions={<button onClick={() => download(`/reports/billing/export?${q}`)} disabled={!start}>Export Excel</button>} />
      {periods.data && (
        <div className="toolbar">
          <PeriodSelect label="From" value={start} options={periods.data.posted} onChange={setStart} />
          <PeriodSelect label="To" value={end} options={periods.data.posted} onChange={setEnd} />
        </div>
      )}
      <ErrorBox error={rep.error} />
      {!rep.data ? <Loading /> : (
        <div className="card">
          <Tabs value={tab} onChange={setTab} tabs={[["zonal", "Zonal billings"], ["category", "Per category"], ["other", "Other sales"]]} />
          {tab === "zonal" && rep.data.zonal.map((b: any) => (
            <MatrixTable key={b.metric} title={b.label} months={rep.data.months} firstCol="Zone"
              rows={b.rows.map((r: any) => ({ label: r.zone, values: r.values }))} total={b.total} />
          ))}
          {tab === "category" && rep.data.by_category.map((b: any) => (
            <MatrixTable key={b.label} title={b.label} months={rep.data.months} firstCol="Category"
              decimals={b.group === "Tariff" ? 2 : 0}
              rows={b.rows.map((r: any) => ({ label: r.category, values: r.values }))} total={b.total} />
          ))}
          {tab === "other" && (
            <MatrixTable title="Other sales by bill type (KES)" months={rep.data.months} firstCol="Bill type"
              rows={rep.data.other_sales.rows.map((r: any) => ({ label: r.bill_type, values: r.values }))}
              total={rep.data.other_sales.total} />
          )}
        </div>
      )}
    </>
  );
}
