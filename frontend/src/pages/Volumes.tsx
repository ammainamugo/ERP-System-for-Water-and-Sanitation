import { Fragment, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, LabelList, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { compact, month, n0 } from "../format";
import { Icon } from "../icons";

// validated pair (dataviz palette check): water brand blue, sewer orange
const WATER = "#1E73BE", SEWER = "#D9480F";
const v2 = (v: number) => (v === null || v === undefined ? "–" : v.toLocaleString("en-GB", { maximumFractionDigits: 2 }));
const chg = (cur: number, prev: number | null) => (prev ? (cur - prev) / Math.abs(prev) : null);

export default function Volumes() {
  const periods = useApi<{ period: string; stage: string }[]>("/reports/volumes/periods");
  const [period, setPeriod] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  useEffect(() => { if (periods.data?.length && !period) setPeriod(periods.data[0].period); }, [periods.data]);
  const d = useApi<any>(period ? `/reports/volumes?${qs({ period })}` : null, [period]);
  const r = d.data;
  const chart = useMemo(() => (r?.zones ?? []).map((z: any) => ({ zone: z.zone, water: Math.max(z.water, 0), sewer: Math.max(z.sewer, 0), total: z.total }))
    .sort((a: any, b: any) => b.total - a.total), [r]);
  const prevLab = r?.prev_period ? month(r.prev_period) : null;
  const toggle = (z: string) => { const n = new Set(open); n.has(z) ? n.delete(z) : n.add(z); setOpen(n); };
  const Chg = ({ c }: { c: number | null }) => c === null ? <span className="muted">–</span>
    : <span style={{ color: c < -0.0005 ? "#B42318" : c > 0.0005 ? "#12805c" : undefined }}>{c > 0 ? "+" : ""}{(c * 100).toFixed(1)}%</span>;

  return (
    <>
      <PageHeader title="Billed volumes"
        sub="Water and sewer volumes billed by zone and route, from the posted listings."
        actions={<>
          <button className="secondary" disabled={!period} onClick={() => download(`/reports/volumes/export?${qs({ period })}`)}><Icon name="download" size={15} /> Excel</button>
          <button disabled={!period} onClick={() => download(`/reports/volumes/pdf?${qs({ period, download: true })}`)}><Icon name="download" size={15} /> PDF report</button>
        </>} />
      <div className="toolbar">
        <label className="f">Month<select value={period} onChange={(e) => setPeriod(e.target.value)}>
          {(periods.data ?? []).map((p) => <option key={p.period} value={p.period}>{month(p.period)} {p.stage === "PRE" ? "· pre-billing" : "· posted"}</option>)}
        </select></label>
        {r && <span className="muted small-note" style={{ alignSelf: "end" }}>Source: {r.source}</span>}
      </div>
      <ErrorBox error={d.error || periods.error} />
      {!r ? <Loading /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat label="Water billed (m³)" value={n0(r.totals.water)} hint={`${(r.totals.water / r.totals.total * 100).toFixed(1)}% of the total`} />
            <Stat label="Sewer billed (m³)" value={v2(r.totals.sewer)} hint={`${(r.totals.sewer / r.totals.total * 100).toFixed(1)}% of the total`} />
            <Stat label="Total billed (m³)" value={v2(r.totals.total)}
              hint={prevLab ? `${prevLab}: ${n0(r.totals.prev_total)} m³ (${((chg(r.totals.total, r.totals.prev_total) ?? 0) * 100).toFixed(1)}%)` : undefined} />
            <Stat label="Accounts billed" value={n0(r.totals.accounts)} hint={`${r.zones.length} zones`} />
          </div>

          <div className="card">
            <h2 style={{ marginTop: 0 }}>Volume by zone</h2>
            <div style={{ height: Math.max(260, chart.length * 30 + 60) }}>
              <ResponsiveContainer>
                <BarChart data={chart} layout="vertical" margin={{ left: 8, right: 56, top: 4 }} barCategoryGap={6}>
                  <CartesianGrid stroke="#eef1f5" horizontal={false} />
                  <XAxis type="number" tickFormatter={(v) => compact(v)} tick={{ fontSize: 11.5 }} />
                  <YAxis type="category" dataKey="zone" width={110} tick={{ fontSize: 11.5 }} />
                  <Tooltip formatter={(v: any, k: any) => [`${v2(v)} m³`, k]} />
                  <Legend wrapperStyle={{ fontSize: 12.5 }} />
                  <Bar dataKey="water" name="Water" stackId="v" fill={WATER} stroke="#fff" strokeWidth={1} />
                  <Bar dataKey="sewer" name="Sewer" stackId="v" fill={SEWER} stroke="#fff" strokeWidth={1} radius={[0, 4, 4, 0]}>
                    <LabelList dataKey="total" position="right" formatter={(v: any) => n0(v)} style={{ fontSize: 11, fill: "#1F2933" }} />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="card" style={{ padding: 0 }}>
            <div className="drill-bar"><b>By zone and route</b><span className="spacer" />
              <button className="ghost small" onClick={() => setOpen(open.size ? new Set() : new Set(r.zones.map((z: any) => z.zone)))}>
                {open.size ? "Collapse all" : "Expand all routes"}</button></div>
            <div className="tbl-wrap"><table className="stmt">
              <thead><tr><th className="l">Zone / route</th><th>Routes</th><th>Accounts</th><th>Sewer m³</th><th>Water m³</th><th>Total m³</th><th>Share</th><th>{prevLab ? `vs ${prevLab}` : "Change"}</th></tr></thead>
              <tbody>
                {r.zones.map((z: any) => {
                  const on = open.has(z.zone);
                  return (
                    <Fragment key={z.zone}>
                      <tr className="total" style={{ cursor: "pointer" }} onClick={() => toggle(z.zone)}>
                        <td className="l"><span style={{ display: "inline-block", width: 16 }}>{on ? "▾" : "▸"}</span>{z.zone}</td>
                        <td>{z.routes.length}</td><td>{n0(z.accounts)}</td><td>{v2(z.sewer)}</td><td>{v2(z.water)}</td><td className="b">{v2(z.total)}</td>
                        <td>{(z.total / r.totals.total * 100).toFixed(1)}%</td><td><Chg c={chg(z.total, z.prev_total)} /></td></tr>
                      {on && z.routes.map((rt: any) => (
                        <tr key={rt.route} className="tree-child">
                          <td className="l" style={{ paddingLeft: 34 }}>{rt.route}</td><td /><td>{n0(rt.accounts)}</td>
                          <td className={rt.sewer < 0 ? "warn-cell" : ""}>{v2(rt.sewer)}</td><td className={rt.water < 0 ? "warn-cell" : ""}>{v2(rt.water)}</td>
                          <td>{v2(rt.total)}</td><td>{(rt.total / r.totals.total * 100).toFixed(1)}%</td><td><Chg c={chg(rt.total, rt.prev_total)} /></td></tr>))}
                    </Fragment>);
                })}
                <tr className="total"><td className="l">Total</td><td>{r.zones.reduce((a: number, z: any) => a + z.routes.length, 0)}</td><td>{n0(r.totals.accounts)}</td>
                  <td>{v2(r.totals.sewer)}</td><td>{v2(r.totals.water)}</td><td>{v2(r.totals.total)}</td><td>100%</td><td><Chg c={chg(r.totals.total, r.totals.prev_total)} /></td></tr>
              </tbody></table></div>
          </div>

          {r.negative.length > 0 && (
            <div className="card" style={{ padding: 0 }}>
              <div className="drill-bar"><b>Accounts with a negative billed volume ({r.negative.length})</b>
                <span className="muted small-note" style={{ marginLeft: 8 }}>Credits for earlier over-billing; they reduce the zone's volume - check large ones.</span></div>
              <div className="tbl-wrap"><table>
                <thead><tr><th className="l">Account</th><th className="l">Customer</th><th className="l">Zone / route</th><th className="l">Status</th>
                  <th>Prev rdg</th><th>Cur rdg</th><th>Consumption</th><th>Water m³</th><th>Sewer m³</th></tr></thead>
                <tbody>{r.negative.map((a: any) => <tr key={a.acc_no}>
                  <td className="l"><Link to={`/account/${a.acc_no}`}>{a.acc_no}</Link></td><td className="l">{a.customer_name}</td>
                  <td className="l">{a.zone} / {a.route}</td><td className="l">{a.acc_status}</td><td>{v2(a.prev_rdg)}</td><td>{v2(a.cur_rdg)}</td><td>{v2(a.consp)}</td>
                  <td className="warn-cell b">{v2(a.water_billed)}</td><td>{v2(a.sewer_billed)}</td></tr>)}</tbody></table></div>
            </div>)}
        </>)}
    </>);
}
