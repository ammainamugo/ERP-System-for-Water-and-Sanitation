/** v4.32: management sees the utility's health on one screen; the board and WASREB get their packs without rework.
 * Dashboards by role (each number opens the records behind it and is checked against its source report), the report builder
 * (dataset, fields, filters, grouping, totals, chart; drill into any row; Excel / PDF), saved reports with schedules, and the
 * WASREB indicator pack and board pack from live data. */
import { ReactNode, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try { const r = await fn(); if (ok) notify({ tone: "success", title: "Done", text: typeof ok === "function" ? ok(r) : ok }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}
function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div><div style={{ marginTop: 10 }}>{children}</div></div></div>;
}
const fmt = (v: any, t: string) => v == null ? "" : t === "money" ? n2(v) : t === "number" ? n2(v).replace(/\.00$/, "") : t === "bool" ? (v ? "yes" : "no") : String(v);
const tileVal = (t: any) => t.value == null ? "—" : t.unit === "%" ? `${t.value}%` : t.unit === "KES" ? `KES ${n0(t.value)}` : `${n0(t.value)}${t.unit ? ` ${t.unit}` : ""}`;

export default function Insight() {
  const { can } = useAuth();
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "dashboard";
  const tabs: [string, string][] = [["dashboard", "Dashboards"]];
  if (can("report_builder")) tabs.push(["builder", "Report builder"], ["saved", "Saved & scheduled"]);
  if (can("waris")) tabs.push(["wasreb", "WASREB pack"]);
  if (can("board_pack")) tabs.push(["board", "Board pack"]);
  if (can("report_builder", "edit")) tabs.push(["settings", "Settings"]);
  return <>
    <PageHeader title="Insight" sub="The utility's health on one screen, any report you need from the data you may see, and the board and WASREB packs from live data." />
    <Tabs tabs={tabs} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "dashboard" && <Dashboards />}
    {tab === "builder" && <Builder initial={sp.get("spec") ? JSON.parse(sp.get("spec")!) : null} />}
    {tab === "saved" && <Saved onOpen={(s) => setSp({ tab: "builder", spec: JSON.stringify(s) })} />}
    {tab === "wasreb" && <Wasreb />}
    {tab === "board" && <Board />}
    {tab === "settings" && <Settings />}
  </>;
}

// ------------------------------------------------------------------ dashboards
export function RoleDashboard({ role, compact }: { role: string; compact?: boolean }) {
  const d = useApi<any>(`/insight/dashboards/${role}`, [role]);
  const [drill, setDrill] = useState<any>(null);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  return <>
    <div className={compact ? "tiles" : "grid g4"} style={{ marginBottom: 12 }}>
      {d.data.tiles.map((t: any) => <Stat key={t.key} label={t.label} value={tileVal(t)} hint={t.hint ?? ""} onClick={t.can_drill ? () => setDrill(t) : undefined} />)}
      {!d.data.tiles.length && <p className="small-note">Nothing here for your rights.</p>}
    </div>
    {drill && <DrillModal spec={drill.source} title={drill.label} onClose={() => setDrill(null)} />}
  </>;
}

function Dashboards() {
  const [role, setRole] = useState("MD");
  const roles: Record<string, string> = { MD: "Managing director", FINANCE: "Finance", COMMERCIAL: "Commercial", TECHNICAL: "Technical", HR: "Human resources" };
  const rec = useApi<any[]>(`/insight/dashboards/${role}/reconcile`, [role]);
  return <>
    <div style={{ display: "flex", gap: 6, marginBottom: 10 }}>{Object.entries(roles).map(([k, l]) => <button key={k} className={k === role ? "" : "secondary"} onClick={() => setRole(k)}>{l}</button>)}</div>
    <RoleDashboard role={role} />
    {rec.data && <div className="small-note">Checked against the source reports: {rec.data.filter((r) => r.ok).length} of {rec.data.length} numbers agree
      {rec.data.some((r) => !r.ok) && <span className="bad"> — differ: {rec.data.filter((r) => !r.ok).map((r) => `${r.label} (${n2(r.dashboard)} vs ${n2(r.report)})`).join(", ")}</span>}.
      Click a number to see the records behind it.</div>}
  </>;
}

function DrillModal({ spec, title, onClose }: { spec: any; title: string; onClose: () => void }) {
  const [res, setRes] = useState<any>(null), [err, setErr] = useState("");
  useEffect(() => { post("/insight/builder/preview", { ...spec, measures: undefined, limit: 2000 }).then(setRes).catch((e) => setErr(e.message)); }, [spec]);
  return <Modal title={title} sub={res ? `${res.label}: ${res.rows.length}${res.truncated ? "+" : ""} record(s)` : ""} onClose={onClose}>
    {err && <div className="err">{err}</div>}{!res ? <Loading /> : <Grid res={res} />}
    <div style={{ marginTop: 8 }}><button className="secondary small" onClick={() => download(`/insight/builder/export?format=xlsx&title=${encodeURIComponent(title)}&spec=${encodeURIComponent(JSON.stringify({ ...spec, measures: undefined }))}`)}>Excel</button></div>
  </Modal>;
}

function Grid({ res, onRow }: { res: any; onRow?: (r: any) => void }) {
  return <div style={{ overflowX: "auto", maxHeight: 520 }}><table><thead><tr>{res.columns.map((c: any) => <th key={c.name} className={["money", "number"].includes(c.type) ? "" : "l"}>{c.label}</th>)}</tr></thead><tbody>
    {res.rows.map((r: any, i: number) => <tr key={i} className={onRow ? "click" : ""} onClick={onRow ? () => onRow(r) : undefined}>{res.columns.map((c: any) => <td key={c.name} className={["money", "number"].includes(c.type) ? "" : "l"}>{fmt(r[c.name], c.type)}</td>)}</tr>)}
    {Object.keys(res.totals).length > 0 && <tr><td className="l"><b>Total</b></td>{res.columns.slice(1).map((c: any) => <td key={c.name}><b>{c.name in res.totals ? fmt(res.totals[c.name], c.type) : ""}</b></td>)}</tr>}
  </tbody></table>{res.truncated && <div className="small-note">First rows only: narrow the filters or export.</div>}</div>;
}

function Bars({ res }: { res: any }) {
  const g = res.columns.filter((c: any) => c.group), m = res.columns.find((c: any) => !c.group);
  if (!g.length || !m) return null;
  const rows = res.rows.slice(0, 40), max = Math.max(1, ...rows.map((r: any) => Math.abs(Number(r[m.name]) || 0)));
  return <div className="card" style={{ marginBottom: 10 }}><div className="small-note">{m.label} by {g.map((c: any) => c.label).join(", ")}</div>
    {rows.map((r: any, i: number) => <div key={i} style={{ display: "flex", alignItems: "center", gap: 8, margin: "3px 0" }}>
      <div style={{ width: 200, fontSize: 12, textAlign: "right", overflow: "hidden", whiteSpace: "nowrap", textOverflow: "ellipsis" }}>{g.map((c: any) => fmt(r[c.name], c.type) || "—").join(" · ")}</div>
      <div style={{ flex: 1, background: "var(--soft, #f1f5f9)", borderRadius: 4 }}><div style={{ width: `${(100 * Math.abs(Number(r[m.name]) || 0)) / max}%`, background: "#0e7c86", height: 14, borderRadius: 4 }} /></div>
      <div style={{ width: 120, fontSize: 12, textAlign: "right" }}>{fmt(r[m.name], m.type)}</div></div>)}</div>;
}

// ------------------------------------------------------------------ builder
function Builder({ initial }: { initial: any }) {
  const meta = useApi<any>("/insight/datasets");
  const [spec, setSpec] = useState<any>(initial ?? { dataset: "", fields: [], group_by: [], measures: [], filters: [] });
  const [res, setRes] = useState<any>(null), [drill, setDrill] = useState<any>(null);
  const [name, setName] = useState(""), [shared, setShared] = useState(false);
  const act = useAct();
  const ds = useMemo(() => meta.data?.datasets.find((d: any) => d.key === spec.dataset), [meta.data, spec.dataset]);
  useEffect(() => { if (!spec.dataset && meta.data?.datasets[0]) setSpec({ ...spec, dataset: meta.data.datasets[0].key }); }, [meta.data]);
  if (!meta.data) return <><ErrorBox error={meta.error} /><Loading /></>;
  const F = ds?.fields ?? [];
  const typ = (n: string) => F.find((f: any) => f.name === n)?.type;
  const runIt = () => act(() => post("/insight/builder/preview", clean(spec)), undefined, setRes);
  const clean = (s: any) => ({ ...s, fields: s.fields?.length ? s.fields : undefined, group_by: s.group_by?.length ? s.group_by : undefined, measures: s.measures?.length ? s.measures : undefined });
  return <>
    <div className="grid g2" style={{ alignItems: "start", gap: 12 }}>
      <div className="card">
        <label>Dataset<select value={spec.dataset} onChange={(e) => { setSpec({ dataset: e.target.value, fields: [], group_by: [], measures: [], filters: [] }); setRes(null); }}>
          {meta.data.datasets.map((d: any) => <option key={d.key} value={d.key}>{d.label}</option>)}</select></label>
        <div className="small-note" style={{ margin: "4px 0 8px" }}>Only the datasets your rights open are listed.</div>
        <b>Group by</b> <span className="small-note">(empty: list the records)</span>
        {spec.group_by.map((g: any, i: number) => <div key={i} style={{ display: "flex", gap: 6, marginTop: 4 }}>
          <select value={g.field} onChange={(e) => { const x = [...spec.group_by]; x[i] = { field: e.target.value }; setSpec({ ...spec, group_by: x }); }}>{F.map((f: any) => <option key={f.name} value={f.name}>{f.label}</option>)}</select>
          {typ(g.field) === "date" && <select value={g.bucket ?? ""} onChange={(e) => { const x = [...spec.group_by]; x[i] = { ...g, bucket: e.target.value || undefined }; setSpec({ ...spec, group_by: x }); }}>
            <option value="">exact day</option><option value="month">by month</option><option value="quarter">by quarter (FY)</option><option value="fy">by financial year</option><option value="year">by calendar year</option></select>}
          <button className="ghost small" onClick={() => setSpec({ ...spec, group_by: spec.group_by.filter((_: any, j: number) => j !== i) })}>×</button></div>)}
        <button className="secondary small" style={{ marginTop: 4 }} onClick={() => setSpec({ ...spec, group_by: [...spec.group_by, { field: F.find((f: any) => f.type === "text")?.name ?? F[0]?.name }] })}>+ group</button>
        <div style={{ marginTop: 10 }}><b>Totals</b></div>
        {spec.measures.map((m: any, i: number) => <div key={i} style={{ display: "flex", gap: 6, marginTop: 4 }}>
          <select value={m.agg} onChange={(e) => { const x = [...spec.measures]; x[i] = { ...m, agg: e.target.value }; setSpec({ ...spec, measures: x }); }}>{["sum", "count", "count_distinct", "avg", "min", "max"].map((a) => <option key={a} value={a}>{a.replace("_", " ")}</option>)}</select>
          <select value={m.field ?? ""} onChange={(e) => { const x = [...spec.measures]; x[i] = { ...m, field: e.target.value || undefined }; setSpec({ ...spec, measures: x }); }}><option value="">(records)</option>
            {F.filter((f: any) => ["sum", "avg"].includes(m.agg) ? ["money", "number"].includes(f.type) : true).map((f: any) => <option key={f.name} value={f.name}>{f.label}</option>)}</select>
          <button className="ghost small" onClick={() => setSpec({ ...spec, measures: spec.measures.filter((_: any, j: number) => j !== i) })}>×</button></div>)}
        <button className="secondary small" style={{ marginTop: 4 }} onClick={() => setSpec({ ...spec, measures: [...spec.measures, { agg: "sum", field: F.find((f: any) => f.type === "money")?.name }] })}>+ total</button>
        {!spec.group_by.length && !spec.measures.length && <><div style={{ marginTop: 10 }}><b>Fields</b> <span className="small-note">(none ticked: all)</span></div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>{F.map((f: any) => <label key={f.name} className="check"><input type="checkbox" checked={spec.fields.includes(f.name)} onChange={(e) => setSpec({ ...spec, fields: e.target.checked ? [...spec.fields, f.name] : spec.fields.filter((x: string) => x !== f.name) })} />{f.label}</label>)}</div></>}
      </div>
      <div className="card"><b>Filters</b>
        {spec.filters.map((f: any, i: number) => <div key={i} style={{ display: "flex", gap: 6, marginTop: 4, flexWrap: "wrap" }}>
          <select value={f.field} onChange={(e) => { const x = [...spec.filters]; x[i] = { ...f, field: e.target.value }; setSpec({ ...spec, filters: x }); }}>{F.map((ff: any) => <option key={ff.name} value={ff.name}>{ff.label}</option>)}</select>
          <select value={f.op} onChange={(e) => { const x = [...spec.filters]; x[i] = { ...f, op: e.target.value, value: e.target.value === "relative" ? "last_month" : f.value }; setSpec({ ...spec, filters: x }); }}>
            {[["eq", "is"], ["ne", "is not"], ["gt", ">"], ["ge", "≥"], ["lt", "<"], ["le", "≤"], ["in", "one of (a, b)"], ["nin", "none of"], ["contains", "contains"], ["between", "between"], ["relative", "in the period"], ["empty", "is empty"], ["not_empty", "is not empty"]]
              .map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          {f.op === "relative" ? <select value={f.value} onChange={(e) => { const x = [...spec.filters]; x[i] = { ...f, value: e.target.value }; setSpec({ ...spec, filters: x }); }}>{Object.entries(meta.data.relative).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select>
            : f.op === "between" ? <><input type={typ(f.field) === "date" ? "date" : "text"} value={f.value?.[0] ?? ""} onChange={(e) => { const x = [...spec.filters]; x[i] = { ...f, value: [e.target.value, f.value?.[1] ?? ""] }; setSpec({ ...spec, filters: x }); }} />
              <input type={typ(f.field) === "date" ? "date" : "text"} value={f.value?.[1] ?? ""} onChange={(e) => { const x = [...spec.filters]; x[i] = { ...f, value: [f.value?.[0] ?? "", e.target.value] }; setSpec({ ...spec, filters: x }); }} /></>
              : !["empty", "not_empty"].includes(f.op) && <input type={typ(f.field) === "date" ? "date" : "text"} value={f.value ?? ""} onChange={(e) => { const x = [...spec.filters]; x[i] = { ...f, value: e.target.value }; setSpec({ ...spec, filters: x }); }} />}
          <button className="ghost small" onClick={() => setSpec({ ...spec, filters: spec.filters.filter((_: any, j: number) => j !== i) })}>×</button></div>)}
        <button className="secondary small" style={{ marginTop: 4 }} onClick={() => setSpec({ ...spec, filters: [...spec.filters, { field: F[0]?.name, op: "eq", value: "" }] })}>+ filter</button>
        <div style={{ display: "flex", gap: 8, marginTop: 14, flexWrap: "wrap" }}><button onClick={runIt}>Run</button>
          <button className="secondary" onClick={() => download(`/insight/builder/export?format=xlsx&title=${encodeURIComponent(name || ds?.label || "Report")}&spec=${encodeURIComponent(JSON.stringify(clean(spec)))}`)}>Excel</button>
          <button className="secondary" onClick={() => download(`/insight/builder/export?format=pdf&title=${encodeURIComponent(name || ds?.label || "Report")}&spec=${encodeURIComponent(JSON.stringify(clean(spec)))}`)}>PDF</button></div>
        <div style={{ display: "flex", gap: 8, marginTop: 10, alignItems: "center" }}><input placeholder="Name, to save it" value={name} onChange={(e) => setName(e.target.value)} />
          <label className="check"><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> share</label>
          <button className="secondary" disabled={!name} onClick={() => act(() => post("/insight/reports", { name, shared, spec: clean(spec) }), "Saved")}>Save</button></div>
      </div>
    </div>
    {res && <div style={{ marginTop: 12 }}>{res.grouped && <Bars res={res} />}
      <div className="card" style={{ padding: 0 }}><Grid res={res} onRow={res.grouped ? (r) => setDrill(r) : undefined} /></div>
      {res.grouped && <div className="small-note">Click a row for the records behind it.</div>}</div>}
    {drill && <RowDrill spec={clean(spec)} row={drill} onClose={() => setDrill(null)} />}
  </>;
}

function RowDrill({ spec, row, onClose }: { spec: any; row: any; onClose: () => void }) {
  const [res, setRes] = useState<any>(null), [err, setErr] = useState("");
  useEffect(() => { post("/insight/builder/drill/preview", { spec, row }).then(setRes).catch((e) => setErr(e.message)); }, []);
  return <Modal title="The records behind the row" sub={res ? `${res.rows.length}${res.truncated ? "+" : ""} record(s)` : ""} onClose={onClose}>{err && <div className="err">{err}</div>}{res ? <Grid res={res} /> : <Loading />}</Modal>;
}

// ------------------------------------------------------------------ saved and scheduled
function Saved({ onOpen }: { onOpen: (spec: any) => void }) {
  const { me } = useAuth();
  const r = useApi<any[]>("/insight/reports");
  const s = useApi<any[]>("/insight/schedules");
  const [f, setF] = useState<any>(null);
  const [dl, setDl] = useState<any>(null);
  const d = useApi<any[]>(dl ? `/insight/schedules/${dl}/deliveries` : null, [dl]);
  const act = useAct();
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Saved reports</h3><table><tbody>
      {r.data?.map((x) => <tr key={x.id}><td className="l"><b>{x.name}</b><div className="small-note">{x.spec.dataset} · {x.owner}{x.shared ? " · shared" : ""}</div></td>
        <td><button className="ghost small" onClick={() => onOpen(x.spec)}>Open</button><button className="ghost small" onClick={() => download(`/insight/reports/${x.id}/export?format=xlsx`)}>Excel</button>
          <button className="ghost small" onClick={() => download(`/insight/reports/${x.id}/export?format=pdf`)}>PDF</button><button className="ghost small" onClick={() => setF({ report_id: x.id, frequency: "MONTHLY", monthday: 1, hour: 7, format: "PDF", recipients: me?.username ?? "" })}>Schedule</button>
          {x.owner === me?.username && <button className="ghost small" onClick={() => act(() => fetch(`/api/insight/reports/${x.id}`, { method: "DELETE", credentials: "include" }), "Deleted", r.reload)}>Delete</button>}</td></tr>)}
      {!r.data?.length && <tr><td className="l small-note">Build a report and save it.</td></tr>}</tbody></table></div>
    <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Schedules</h3><table><tbody>
      {s.data?.map((x) => <tr key={x.id}><td className="l"><b>{x.report}</b><div className="small-note">{x.frequency.toLowerCase()} at {x.hour}:00 · {x.format} · to {x.recipients.join(", ")}</div></td>
        <td className="small-note">next {dateTime(x.next_run)}{x.last_run ? <><br />last {dateTime(x.last_run)}</> : null}</td>
        <td><button className="ghost small" onClick={() => act(() => post(`/insight/schedules/${x.id}/send`, {}), (o) => o.map((d: any) => `${d.username}: ${d.status.toLowerCase()}`).join("; "), s.reload)}>Send now</button>
          <button className="ghost small" onClick={() => setDl(x.id)}>Sent to</button></td></tr>)}</tbody></table>
      <p className="small-note" style={{ margin: 12 }}>Each person gets the report run with their own rights; someone not allowed to see the data is skipped, never sent it.</p></div>
    {f && <Modal title="Schedule the report" onClose={() => setF(null)}><div className="grid g3" style={{ gap: 10 }}>
      <label>How often<select value={f.frequency} onChange={(e) => setF({ ...f, frequency: e.target.value })}><option value="DAILY">Daily</option><option value="WEEKLY">Weekly</option><option value="MONTHLY">Monthly</option></select></label>
      {f.frequency === "WEEKLY" && <label>Day<select value={f.weekday ?? 0} onChange={(e) => setF({ ...f, weekday: e.target.value })}>{["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d, i) => <option key={d} value={i}>{d}</option>)}</select></label>}
      {f.frequency === "MONTHLY" && <label>Day of the month<input type="number" min={1} max={28} value={f.monthday} onChange={(e) => setF({ ...f, monthday: e.target.value })} /></label>}
      <label>Hour (Nairobi)<input type="number" min={0} max={23} value={f.hour} onChange={(e) => setF({ ...f, hour: e.target.value })} /></label>
      <label>Format<select value={f.format} onChange={(e) => setF({ ...f, format: e.target.value })}><option value="PDF">PDF</option><option value="XLSX">Excel</option></select></label>
      <label style={{ gridColumn: "span 2" }}>To (user names, commas)<input value={f.recipients} onChange={(e) => setF({ ...f, recipients: e.target.value })} /></label></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/insight/schedules", { ...f, recipients: String(f.recipients).split(",") }), "Scheduled", () => { setF(null); s.reload(); })}>Save</button></Modal>}
    {dl && <Modal title="Sent to" onClose={() => setDl(null)}><table><tbody>{d.data?.map((x) => <tr key={x.id}><td className="l small-note">{dateTime(x.at)}</td><td className="l">{x.username}</td><td className="l"><span className={`badge ${x.status === "SENT" ? "ok" : x.status === "KEPT" ? "info" : "warn"}`}>{x.status.toLowerCase()}</span></td><td className="l small-note">{x.note ?? ""}</td></tr>)}</tbody></table></Modal>}
  </div>;
}

// ------------------------------------------------------------------ packs
const fyStart = () => { const d = new Date(); const y = d.getMonth() >= 6 ? d.getFullYear() : d.getFullYear() - 1; return `${y}-07-01`; };
function Period({ d0, d1, set }: { d0: string; d1: string; set: (a: string, b: string) => void }) {
  return <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><span className="small-note">From</span><input type="date" value={d0} onChange={(e) => set(e.target.value, d1)} />
    <span className="small-note">to</span><input type="date" value={d1} onChange={(e) => set(d0, e.target.value)} /></div>;
}
function Wasreb() {
  const [p, setP] = useState({ d0: fyStart(), d1: new Date().toISOString().slice(0, 10) });
  const d = useApi<any>(`/insight/packs/wasreb?d0=${p.d0}&d1=${p.d1}`, [p.d0, p.d1]);
  return <>
    <Period d0={p.d0} d1={p.d1} set={(a, b) => setP({ d0: a, d1: b })} />
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><button onClick={() => download(`/insight/packs/wasreb?d0=${p.d0}&d1=${p.d1}&format=xlsx`)}>Excel</button>
      <button className="secondary" onClick={() => download(`/insight/packs/wasreb?d0=${p.d0}&d1=${p.d1}&format=pdf`)}>PDF</button>
      {d.data && <span className={`badge ${d.data.complete ? "ok" : "warn"}`}>{d.data.complete ? "every indicator from the system's data" : `not worked out: ${d.data.missing.join(", ")}`}</span>}</div>
    {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Indicator</th><th>Value</th><th className="l">Benchmark</th><th>Numerator</th><th>Denominator</th><th className="l">From</th></tr></thead><tbody>
      {d.data.indicators.map((i: any) => <tr key={i.indicator}><td className="l"><b>{i.indicator}</b></td><td>{i.value == null ? "—" : `${n2(i.value).replace(/\.00$/, "")} ${i.unit}`}</td><td className="l small-note">{i.benchmark}</td>
        <td>{i.numerator == null ? "" : n0(i.numerator)}</td><td>{i.denominator == null ? "" : n0(i.denominator)}</td><td className="l small-note">{i.source}</td></tr>)}</tbody></table></div>}
  </>;
}
function Board() {
  const [p, setP] = useState({ d0: fyStart(), d1: new Date().toISOString().slice(0, 10) });
  return <div className="card"><Period d0={p.d0} d1={p.d1} set={(a, b) => setP({ d0: a, d1: b })} />
    <p>The board pack is made from live data when you download it: highlights (the managing director's numbers), finance (income, expenditure, surplus), billing and collections by month, operations (production by works, work orders), people (staff by department, payroll against budget), the WASREB indicators and the phase gates.</p>
    <button onClick={() => download(`/insight/packs/board?d0=${p.d0}&d1=${p.d1}`)}>Download the board pack (PDF)</button></div>;
}
function Settings() {
  const d = useApi<any>("/insight/settings");
  const [f, setF] = useState<any>(null);
  const act = useAct();
  const s = f ?? d.data;
  if (!s) return <Loading />;
  return <div className="card"><div className="grid g3" style={{ gap: 10 }}>
    <label>Service-area population (WASREB coverage)<input type="number" value={s.service_area_population} onChange={(e) => setF({ ...s, service_area_population: e.target.value })} /></label>
    <label>Persons per connection (where an account has none)<input type="number" value={s.persons_per_connection} onChange={(e) => setF({ ...s, persons_per_connection: e.target.value })} /></label></div>
    <button style={{ marginTop: 10 }} disabled={!f} onClick={() => act(() => put("/insight/settings", { service_area_population: f.service_area_population, persons_per_connection: f.persons_per_connection }), "Saved", () => { setF(null); d.reload(); })}>Save</button></div>;
}
