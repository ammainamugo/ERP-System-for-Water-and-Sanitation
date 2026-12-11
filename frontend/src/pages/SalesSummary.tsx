import { useEffect, useState } from "react";
import { download, qs } from "../api";
import { ErrorBox, Loading, PageHeader, PeriodSelect, useApi } from "../components/ui";
import { month, n0, n2 } from "../format";

const COLS: [string, string, (v: any) => string][] = [
  ["water", "Water bill", n0], ["volume", "Volume", n0], ["avg_tariff", "Avg tariff", n2],
  ["levy", "Sanitation levy", n0], ["sewer", "Sewer bill", n0], ["sewer_volume", "Volume sewer", n2],
  ["avg_tariff_sewer", "Avg tariff sewer", n2],
];

export default function SalesSummary() {
  const periods = useApi<any>("/periods");
  const [period, setPeriod] = useState("");
  const [stage, setStage] = useState("POSTED");
  const opts: string[] = periods.data ? (stage === "PRE" ? periods.data.pre : periods.data.posted) : [];
  useEffect(() => { if (opts.length && !opts.includes(period)) setPeriod(opts[opts.length - 1]); }, [periods.data, stage]);
  const q = qs({ period, stage });
  const rep = useApi<any>(period ? `/reports/sales-summary?${q}` : null);
  const d = rep.data;

  return (
    <>
      <PageHeader title="Sales summary" sub="Water, sewer and levy by scheme and zone for one month, plus invoices by bill type."
        actions={<button onClick={() => download(`/reports/sales-summary/export?${q}`)} disabled={!period}>Export Excel</button>} />
      <div className="toolbar">
        <label className="f">Listing
          <select value={stage} onChange={(e) => setStage(e.target.value)}>
            <option value="POSTED">Posted</option><option value="PRE">Pre-billing (preview)</option>
          </select>
        </label>
        <PeriodSelect label="Month" value={period} options={opts} onChange={setPeriod} />
      </div>
      <ErrorBox error={rep.error} />
      {!d ? <Loading /> : (
        <>
          <div className="card">
            <h2>{month(d.period)} · by scheme</h2>
            <div className="tbl-wrap" style={{ maxHeight: "none" }}>
              <table>
                <thead><tr><th className="l">Scheme</th>{COLS.map(([, l]) => <th key={l}>{l}</th>)}</tr></thead>
                <tbody>
                  {d.groups.map((g: any) => <tr key={g.report_group}><td className="l">{g.report_group}</td>{COLS.map(([k, , f]) => <td key={k}>{f(g[k])}</td>)}</tr>)}
                  <tr className="total"><td>Total</td>{COLS.map(([k, , f]) => <td key={k}>{f(d.total[k])}</td>)}</tr>
                </tbody>
              </table>
            </div>
            <h3>Zone-wise</h3>
            <div className="tbl-wrap" style={{ maxHeight: "none" }}>
              <table>
                <thead><tr><th className="l">Zone</th><th className="l">Scheme</th>{COLS.map(([, l]) => <th key={l}>{l}</th>)}</tr></thead>
                <tbody>
                  {d.zones.map((z: any) => <tr key={z.zone}><td className="l">{z.zone}</td><td className="l">{z.report_group}</td>{COLS.map(([k, , f]) => <td key={k}>{f(z[k])}</td>)}</tr>)}
                  <tr className="total"><td>Total</td><td></td>{COLS.map(([k, , f]) => <td key={k}>{f(d.total[k])}</td>)}</tr>
                </tbody>
              </table>
            </div>
          </div>
          <div className="card">
            <h2>Invoices by bill type</h2>
            {d.by_bill_type.length === 0 ? <div className="muted">No invoices loaded for {month(d.period)}.</div> : (
              <div className="tbl-wrap">
                <table>
                  <thead><tr><th className="l">Scheme</th><th className="l">Section</th><th className="l">Bill type</th><th>Count</th><th>Amount</th></tr></thead>
                  <tbody>
                    {d.by_bill_type.map((r: any, i: number) => (
                      <tr key={i}><td className="l">{r.scheme}</td><td className="l">{r.section}</td><td className="l">{r.bill_type}</td><td>{n0(r.n)}</td><td>{n0(r.amount)}</td></tr>
                    ))}
                    <tr className="total"><td>Total</td><td></td><td></td>
                      <td>{n0(d.by_bill_type.reduce((a: number, r: any) => a + r.n, 0))}</td>
                      <td>{n0(d.by_bill_type.reduce((a: number, r: any) => a + r.amount, 0))}</td></tr>
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </>
  );
}
