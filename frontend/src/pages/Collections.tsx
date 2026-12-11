import { useEffect, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, qs } from "../api";
import { MatrixTable } from "../components/MatrixTable";
import { ErrorBox, Loading, PageHeader, PeriodSelect, useApi } from "../components/ui";
import { compact, kes, monthShort, pct } from "../format";

export default function Collections() {
  const periods = useApi<any>("/periods");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  useEffect(() => {
    const p = periods.data?.collections as string[] | undefined;
    if (p?.length && !end) { setEnd(p[p.length - 1]); setStart(p[Math.max(0, p.length - 12)]); }
  }, [periods.data]);
  const q = qs({ start, end });
  const rep = useApi<any>(start && end ? `/reports/collections?${q}` : null);
  const d = rep.data;
  const chart = d?.efficiency.map((e: any) => ({ ...e, m: monthShort(e.period), eff: e.efficiency ? e.efficiency * 100 : null }));

  return (
    <>
      <PageHeader title="Collections" sub="Receipts by bill type and category, with collection efficiency against the month's billing."
        actions={<button onClick={() => download(`/reports/collections/export?${q}`)} disabled={!start}>Export Excel</button>} />
      {periods.data && (
        <div className="toolbar">
          <PeriodSelect label="From" value={start} options={periods.data.collections} onChange={setStart} />
          <PeriodSelect label="To" value={end} options={periods.data.collections} onChange={setEnd} />
        </div>
      )}
      <ErrorBox error={rep.error} />
      {!d ? <Loading /> : (
        <>
          <div className="card">
            <h2>Collected vs billed</h2>
            <ResponsiveContainer width="100%" height={280}>
              <ComposedChart data={chart}>
                <CartesianGrid stroke="#eef1f5" vertical={false} />
                <XAxis dataKey="m" fontSize={11} />
                <YAxis yAxisId="a" tickFormatter={compact} fontSize={11} width={50} />
                <YAxis yAxisId="b" orientation="right" unit="%" fontSize={11} width={44} />
                <Tooltip formatter={(v: any, n: any) => (n === "Efficiency" ? `${Number(v).toFixed(1)}%` : kes(v))} />
                <Legend />
                <Bar yAxisId="a" dataKey="billed" name="Billed" fill="#c9d6e8" />
                <Bar yAxisId="a" dataKey="collected" name="Collected" fill="#1a7f4b" />
                <Line yAxisId="b" dataKey="eff" name="Efficiency" stroke="#b26b00" strokeWidth={2.5} />
              </ComposedChart>
            </ResponsiveContainer>
            <div className="muted">Efficiency = receipts dated in the month ÷ invoices raised for that month (posted listing totals when no invoices are loaded). {" "}
              {d.efficiency.filter((e: any) => e.efficiency).map((e: any) => `${monthShort(e.period)} ${pct(e.efficiency, 0)}`).join(" · ")}</div>
          </div>
          <div className="card">
            <MatrixTable title="By bill type (KES)" months={d.months} firstCol="Bill type"
              rows={d.by_bill_type.map((r: any) => ({ label: r.bill_type, values: r.values }))} total={d.total} />
            <MatrixTable title="By category (KES)" months={d.months} firstCol="Category"
              rows={d.by_category.map((r: any) => ({ label: r.category, values: r.values }))} />
          </div>
        </>
      )}
    </>
  );
}
