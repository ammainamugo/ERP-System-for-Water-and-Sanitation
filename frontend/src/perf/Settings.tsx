import { useEffect, useMemo, useState } from "react";
import { put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { n0 } from "../format";
import { useNotify } from "../notify";
import { MONTHS, usePeriod } from "./common";

export default function PerfSettings() {
  const p = usePeriod();
  const [tab, setTab] = useState("assumptions");
  return (
    <>
      <PageHeader title="Targets & assumptions"
        sub={<>The assumptions behind the finance targets (collections, receivables, adjustments), the traffic-light tolerance, and the KPI register -
          what each indicator measures, where its figures come from and whether higher or lower is better.</>} />
      {p.meta && <div className="card filters"><div className="filter-row">
        <label className="f">Financial year
          <select value={p.meta.fy} onChange={(e) => p.set({ fy: e.target.value })}>
            {p.meta.fys.map((y) => <option key={y.fy} value={y.fy}>FY {y.label}</option>)}
          </select></label></div></div>}
      <Tabs tabs={[["assumptions", "Finance assumptions"], ["register", "KPI register"]]} value={tab} onChange={setTab} />
      {p.fy && tab === "assumptions" && <Assumptions fy={p.fy} months={p.meta?.months ?? []} onSaved={p.metaState.reload} />}
      {tab === "register" && <Register depts={p.meta?.departments ?? []} phasings={p.meta?.phasings ?? {}} />}
    </>
  );
}

function Assumptions({ fy, months, onSaved }: { fy: number; months: string[]; onSaved: () => void }) {
  const notify = useNotify();
  const d = useApi<any>(`/perf/settings?fy=${fy}`, [fy]);
  const [s, setS] = useState<any>(null);
  useEffect(() => { if (d.data) setS(JSON.parse(JSON.stringify(d.data.settings))); }, [d.data]);
  if (!s || !d.data) return d.error ? <ErrorBox error={d.error} /> : <Loading />;
  const c = s.collection, a = s.adjustments, m = d.data.model;
  const setC = (k: string, v: any) => setS({ ...s, collection: { ...c, [k]: v } });
  const setA = (k: string, v: any) => setS({ ...s, adjustments: { ...a, [k]: v } });
  const pctIn = (v: any) => (v === null || v === undefined ? "" : String(+(Number(v) * 100).toFixed(3)));
  const save = async () => {
    try { await put(`/perf/settings?fy=${fy}`, { settings: s }); notify({ tone: "success", title: "Assumptions saved", text: "Targets have been recalculated." }); d.reload(); onSaved(); }
    catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  const num = (v: string) => (v.trim() === "" ? null : Number(v.replace(/,/g, "")));
  return (
    <div className="grid g-overview">
      <div className="card">
        <h2>Collections and receivables</h2>
        <div className="form-grid two">
          <label className="f">Share of the previous month's bill collected (%)<input value={pctIn(c.current_rate)} onChange={(e) => setC("current_rate", Number(e.target.value) / 100)} /></label>
          <label className="f">Share of arrears collected (%)<input value={pctIn(c.arrears_rate)} onChange={(e) => setC("arrears_rate", Number(e.target.value) / 100)} /></label>
          <label className="f">Arrears share applies
            <select value={c.arrears_basis} onChange={(e) => setC("arrears_basis", e.target.value)}>
              <option value="annual">per year (opening arrears, spread evenly over 12 months)</option>
              <option value="monthly">every month (to the arrears outstanding)</option></select></label>
          <label className="f">Collection target built on
            <select value={c.billing_basis} onChange={(e) => setC("billing_basis", e.target.value)}>
              <option value="actual">actual billing of the previous month (budget until known)</option>
              <option value="budget">budgeted billing</option></select></label>
          <label className="f">Opening receivables (30 June {fy})<input value={c.opening_receivables ?? ""} onChange={(e) => setC("opening_receivables", num(e.target.value))} /></label>
          <label className="f">June {fy} billing (collected in July)<input value={c.opening_billing ?? ""} onChange={(e) => setC("opening_billing", num(e.target.value))} /></label>
        </div>
        <h2 style={{ marginTop: 18 }}>Billing adjustments</h2>
        <div className="form-grid two">
          <label className="f">Corrections allowed (% of the month's billing)<input value={pctIn(a.target_pct)} onChange={(e) => setA("target_pct", Number(e.target.value) / 100)} /></label>
          <label className="f">Amber band (tolerance, 0.5 = up to twice the allowance)<input value={a.tolerance} onChange={(e) => setA("tolerance", Number(e.target.value))} /></label>
        </div>
        <h2 style={{ marginTop: 18 }}>Dashboards</h2>
        <div className="form-grid two">
          <label className="f">Default amber band (tolerance, 0.9 = within 10%)<input value={s.tolerance} onChange={(e) => setS({ ...s, tolerance: Number(e.target.value) })} /></label>
          <label className="f">Reporting month
            <select value={s.reporting_month ?? ""} onChange={(e) => setS({ ...s, reporting_month: e.target.value || null })}>
              <option value="">Latest month with billing data</option>
              {months.map((x, i) => <option key={x} value={x}>{MONTHS[i]} {x.slice(0, 4)}</option>)}</select></label>
        </div>
        <div className="actions"><button onClick={save}>Save and recalculate</button></div>
      </div>
      <div className="card">
        <h2>How the targets are set</h2>
        <ul className="notes" style={{ color: "var(--text)", fontSize: 13 }}>
          <li><b>Collection target</b> for a month = {Math.round(m.current_rate * 100)}% of the previous month's bill + the arrears share. With the figures
            above the arrears share is {n0(m.collections_arrears_part[0])} a month ({Math.round(m.arrears_rate * 100)}% of opening arrears of {n0(m.opening_arrears)}
            {m.arrears_basis === "annual" ? " per year" : " each month"}).</li>
          <li><b>Arrears</b> grow by the {Math.round((1 - m.current_rate) * 100)}% of each bill that is not collected and fall by what is collected from them.</li>
          <li><b>Receivables target</b> = arrears + the month's bill. Lower is better: green at or below the target, amber up to
            {" "}{Math.round((1 / (s.tolerance || 0.9) - 1) * 100)}% above, red beyond.</li>
          <li><b>Collection efficiency target</b> = collection target ÷ previous month's billing.</li>
          <li><b>Adjustments</b>: credits plus debits (payment transfers between accounts excluded) should stay within {(a.target_pct * 100).toFixed(2)}% of
            the month's budgeted billing ({n0(m.adjustments_target[0])} in July). Lower is better. Over the last two years corrections were
            below 0.2% of billing in most months, with spikes in a few (e.g. Dec 2025 1.8%, Aug 2026 5.2%).</li>
        </ul>
        <div className="tbl-wrap" style={{ marginTop: 10 }}><table>
          <thead><tr><th className="l">Month</th><th>Collection target</th><th>Receivables target</th><th>Adjustment cap</th></tr></thead>
          <tbody>{months.map((x, i) => <tr key={x}><td className="l">{MONTHS[i]}</td><td>{n0(m.collections_target[i])}</td>
            <td>{n0(m.receivables_target[i])}</td><td>{n0(m.adjustments_target[i])}</td></tr>)}</tbody>
        </table></div>
      </div>
    </div>
  );
}

function Register({ depts, phasings }: { depts: any[]; phasings: Record<string, string> }) {
  const notify = useNotify();
  const [dept, setDept] = useState(depts[0]?.code ?? "FIN");
  const d = useApi<any[]>(`/perf/register?${qs({ dept })}`, [dept]);
  const [edit, setEdit] = useState<any | null>(null);
  const [q, setQ] = useState("");
  const rows = useMemo(() => (d.data ?? []).filter((r) => !q || `${r.name} ${r.code}`.toLowerCase().includes(q.toLowerCase())), [d.data, q]);
  const save = async () => {
    try {
      const { code, ...rest } = edit;
      await put(`/perf/register/${encodeURIComponent(code)}`, rest);
      notify({ tone: "success", title: "Indicator updated" }); setEdit(null); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  return (
    <>
      <div className="card filters"><div className="filter-row">
        <label className="f">Department<select value={dept} onChange={(e) => setDept(e.target.value)}>
          {depts.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
        <label className="f">Find<input value={q} onChange={(e) => setQ(e.target.value)} /></label>
      </div></div>
      <div className="card" style={{ padding: 0 }}>
        <div className="tbl-wrap"><table>
          <thead><tr><th className="l">Code</th><th className="l">Indicator</th><th>Unit</th><th>Better</th><th>Amber band</th><th>Adds up</th>
            <th className="l">Actual from</th><th className="l">Target from</th><th>Active</th><th /></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.code} className={r.active ? "" : "inactive"}>
              <td className="l code">{r.code}</td><td className="l">{r.name}{r.headline && <span className="badge" style={{ marginLeft: 6 }}>headline</span>}</td>
              <td>{r.unit}</td><td>{r.polarity === "L" ? "lower ↓" : "higher ↑"}</td><td>{Math.round((1 - Number(r.tolerance)) * 100)}%</td>
              <td>{r.agg.toLowerCase()}</td><td className="l src">{r.actual_source ?? "entered"}</td><td className="l src">{r.target_source ?? "entered"}</td>
              <td>{r.active ? "yes" : "no"}</td><td><button className="small secondary" onClick={() => setEdit({ ...r })}>Edit</button></td>
            </tr>))}</tbody>
        </table></div>
      </div>
      {edit && (
        <div className="modal-back" onClick={() => setEdit(null)}><div className="modal" onClick={(e) => e.stopPropagation()}>
          <h2>{edit.code}</h2>
          <div className="form-grid">
            <label className="f" style={{ gridColumn: "span 2" }}>Name<input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
            <label className="f">Unit<input value={edit.unit ?? ""} onChange={(e) => setEdit({ ...edit, unit: e.target.value })} /></label>
            <label className="f">Better when<select value={edit.polarity} onChange={(e) => setEdit({ ...edit, polarity: e.target.value })}>
              <option value="H">higher (e.g. sales, collections)</option><option value="L">lower (e.g. NRW, costs, receivables)</option></select></label>
            <label className="f">Tolerance (0.9 = amber within 10%)<input value={edit.tolerance} onChange={(e) => setEdit({ ...edit, tolerance: e.target.value })} /></label>
            <label className="f">Months / days add up as<select value={edit.agg} onChange={(e) => setEdit({ ...edit, agg: e.target.value })}>
              <option value="SUM">total (flows: volumes, money)</option><option value="AVG">average (rates, %)</option><option value="LAST">latest figure (stocks, counts)</option></select></label>
            <label className="f">Daily target spread<select value={edit.phasing} onChange={(e) => setEdit({ ...edit, phasing: e.target.value })}>
              {Object.entries(phasings).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
            <label className="f" style={{ gridColumn: "span 2" }}>Actual from (AUTO:…, BUDGET:…, FORMULA:… or empty = entered)
              <input value={edit.actual_source ?? ""} onChange={(e) => setEdit({ ...edit, actual_source: e.target.value || null })} /></label>
            <label className="f">Owner<input value={edit.owner ?? ""} onChange={(e) => setEdit({ ...edit, owner: e.target.value })} /></label>
            <label className="f" style={{ gridColumn: "span 2" }}>Target from (BUDGET:…, MODEL:…, FORMULA:… or empty = entered)
              <input value={edit.target_source ?? ""} onChange={(e) => setEdit({ ...edit, target_source: e.target.value || null })} /></label>
            <label className="f check-f"><span>Show</span><span>
              <input type="checkbox" checked={edit.active} onChange={(e) => setEdit({ ...edit, active: e.target.checked })} /> on the dashboard
              <input type="checkbox" checked={edit.headline} style={{ marginLeft: 12 }} onChange={(e) => setEdit({ ...edit, headline: e.target.checked })} /> as a headline</span></label>
          </div>
          <div className="muted small-note" style={{ marginTop: 8 }}>Formulas use other indicators' codes in braces, e.g. {"{FIN.6}/{FIN.5@-1}"} (@-1 = previous month).
            Budget sources list line codes joined with +, or @income, @expense, @capex, @billing, @dept=HR, @grp=Personnel expenses.</div>
          <div className="actions"><button className="secondary" onClick={() => setEdit(null)}>Cancel</button><button onClick={save}>Save</button></div>
        </div></div>
      )}
    </>
  );
}
