import { Link } from "react-router-dom";
import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { compact, n0 } from "../format";
import { Icon } from "../icons";
import { fmtPi, fmtv, MONTHS, PeriodBar, Rag, usePeriod } from "./common";

export default function PerfOverview() {
  const p = usePeriod();
  const q = qs({ fy: p.fy, month: p.month });
  const o = useApi<any>(p.fy && p.month ? `/perf/overview?${q}` : null, [q]);
  const d = o.data;
  const m = d?.model;
  const i = p.meta ? p.meta.months.indexOf(p.month) : -1;
  const coll = m ? m.billing_budget.map((_: any, j: number) => ({
    m: MONTHS[j], target: m.collections_target[j], budget: m.collections_budget[j], receivables: m.receivables_target[j],
  })) : [];

  return (
    <>
      <PageHeader title="Performance overview"
        sub={<>All departmental dashboards for the month at a glance: how many indicators are on target, the headline figures,
          and what is off target. Open a department for the full dashboard.</>}
        actions={<button onClick={() => download(`/perf/pack?${q}`)}><Icon name="download" size={15} /> Management pack (Excel)</button>} />
      <PeriodBar p={p} />
      <ErrorBox error={o.error} />
      {!d ? <Loading /> : <>
        <div className="dept-grid">
          {d.departments.map((x: any) => {
            const c = x.counts; const tot = c.green + c.amber + c.red;
            return (
              <Link key={x.dept.code} to={`/perf/dash/${x.dept.code}?${q}`} className="dept-card">
                <div className="dept-head"><b>{x.dept.name}</b><span className="muted">{tot} with targets</span></div>
                <div className="ragbar">
                  {(["green", "amber", "red"] as const).map((k) => c[k] ? <span key={k} className={`rb-${k}`} style={{ flex: c[k] }} title={`${c[k]} ${k}`} /> : null)}
                </div>
                <div className="rag-counts"><span className="c-green">{c.green} on target</span><span className="c-amber">{c.amber} close</span>
                  <span className="c-red">{c.red} off target</span></div>
                {x.headline.slice(0, 4).map((h: any) => (
                  <div key={h.code} className="hl-row"><Rag rag={h.m_rag} /><span className="hl-name">{h.name}</span>
                    <span className="hl-val">{fmtv(h.m_actual, h.unit)}</span><span className="muted hl-t">/ {fmtv(h.m_target, h.unit)}</span></div>))}
              </Link>
            );
          })}
        </div>
        <div className="grid g-overview" style={{ marginTop: 18 }}>
          <div className="card">
            <h2>Off target this month</h2>
            <div className="tbl-wrap" style={{ maxHeight: 420 }}>
              <table>
                <thead><tr><th className="l">Department / indicator</th><th>Target</th><th>Actual</th><th>Index</th></tr></thead>
                <tbody>
                  {d.departments.flatMap((x: any) => x.red.map((r: any) => (
                    <tr key={r.code}><td className="l wrap"><span className="muted">{x.dept.name}:</span> {r.name}</td>
                      <td>{fmtv(r.m_target, r.unit)}</td><td>{fmtv(r.m_actual, r.unit)}</td>
                      <td className="pi pi-red">{fmtPi(r.m_pi)}</td></tr>)))}
                </tbody>
              </table>
            </div>
          </div>
          <div className="card">
            <h2>Collections and receivables targets</h2>
            {m && <div className="muted small-note" style={{ marginBottom: 8 }}>
              Collect {Math.round(m.current_rate * 100)}% of the previous month's billing plus {Math.round(m.arrears_rate * 100)}% of the
              opening arrears ({compact(m.opening_arrears)}) {m.arrears_basis === "annual" ? "over the year" : "each month"}.
              {i >= 0 && <> This month: target {n0(m.collections_target[i])} = {n0(m.collections_current_part[i])} current + {n0(m.collections_arrears_part[i])} arrears.</>}
            </div>}
            <div className="mini-h">Collection target by month</div>
            <div style={{ height: 150 }}>
              <ResponsiveContainer>
                <ComposedChart data={coll} margin={{ left: 8, right: 8 }}>
                  <CartesianGrid stroke="#eef1f5" vertical={false} />
                  <XAxis dataKey="m" tick={{ fontSize: 11 }} />
                  <YAxis tickFormatter={compact} tick={{ fontSize: 11 }} width={52} />
                  <Tooltip formatter={(v: any) => n0(v)} />
                  <Bar dataKey="target" name="Collection target" fill="#0f7b8a" isAnimationActive={false} radius={[3, 3, 0, 0]} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
            <div className="mini-h">Receivables target at month end (lower is better)</div>
            <div style={{ height: 150 }}>
              <ResponsiveContainer>
                <ComposedChart data={coll} margin={{ left: 8, right: 8 }}>
                  <CartesianGrid stroke="#eef1f5" vertical={false} />
                  <XAxis dataKey="m" tick={{ fontSize: 11 }} />
                  <YAxis tickFormatter={compact} tick={{ fontSize: 11 }} width={52} domain={["auto", "auto"]} />
                  <Tooltip formatter={(v: any) => n0(v)} />
                  <Line dataKey="receivables" name="Receivables target" stroke="#13294b" strokeWidth={2} dot={false} isAnimationActive={false} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
            <div className="muted small-note">Change the assumptions under <Link to="/perf/settings">Targets & assumptions</Link>.</div>
          </div>
        </div>
      </>}
    </>
  );
}
