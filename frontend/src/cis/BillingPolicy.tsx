import { useEffect, useState } from "react";
import { post } from "../api";
import { Loading, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { useNotify } from "../notify";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** Billing policy (v4.1): screening rules, approval matrix, field evidence, estimates, calendar, bill controls and numbering.
 *  Every change is proposed by one person and takes effect only when another approves it (maker-checker). */
export default function BillingPolicy({ section }: { section: string }) {
  const notify = useNotify();
  const d = useApi<any>("/cis/billing-settings");
  const [v, setV] = useState<any>(null);
  const [ser, setSer] = useState<any>(null);
  useEffect(() => { if (d.data) { setV(JSON.parse(JSON.stringify(d.data.screening))); setSer(JSON.parse(JSON.stringify(d.data.series))); } }, [d.data]);
  if (!d.data || !v) return <Loading />;
  const propose = async (key: string, value: any) => {
    const note = window.prompt("What changes and why? (the approver sees this)");
    if (note === null) return;
    try { const r = await post("/cis/billing-settings/propose", { key, value, note }); notify({ tone: "info", title: "Change proposed", text: r.message }); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not proposed", text: e.message }); }
  };
  const decide = async (id: number, ok: boolean) => {
    try { await post(`/cis/billing-settings/${id}/${ok ? "approve" : "reject"}`, {}); notify({ tone: "success", title: ok ? "Change approved and in force" : "Change rejected" }); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const set = (k: string, x: any) => setV({ ...v, [k]: x });
  const num = (k: string, label: string, hint?: string) => <label className="f">{label}<input type="number" value={v[k] ?? ""} onChange={(e) => set(k, Number(e.target.value))} />{hint && <span className="small-note">{hint}</span>}</label>;
  const pend = d.data.pending as any[];
  const pendBar = pend.length > 0 && <div className="callout warn" style={{ marginBottom: 10 }}>{pend.length} change(s) waiting for a second person — see “Changes awaiting approval”.</div>;
  const save = <div className="modal-actions"><button onClick={() => propose("screening", v)}>Propose change</button></div>;

  if (section === "screening") return <div className="card">{pendBar}
    <h2 style={{ marginTop: 0 }}>Rules and risk points</h2>
    <p className="small-note">Each rule that fires adds its points; the total (0–100) routes the reading. Hard blocks always score 100. HIGH scales up to the maximum as the jump grows.</p>
    <table><thead><tr><th className="l">Rule</th><th className="l">Type</th><th>Points</th></tr></thead>
      <tbody>{Object.entries(d.data.rules).map(([k, [label, kind]]: any) => <tr key={k}><td className="l"><b>{lower(k)}</b><div className="small-note">{label}</div></td><td className="l small-note">{kind === "BLOCK" ? "hard block" : kind === "ROUTE" ? "routes" : "flag"}</td>
        <td><input type="number" style={{ width: 80 }} value={v.points[k] ?? 0} disabled={kind === "BLOCK"} onChange={(e) => set("points", { ...v.points, [k]: Number(e.target.value) })} /></td></tr>)}</tbody></table>
    <div className="grid g3" style={{ marginTop: 10 }}>
      {num("high_points_max", "HIGH: points at the largest jumps")}
      {num("seasonal_pct", "Seasonal jump vs same month last year (%)")}
      {num("zero_cycles", "Zero consumption: consecutive cycles")}
      {num("large_change_pct", "Large customer: change against the average (%)")}
      {num("clock_skew_min", "Phone clock ahead of the server by (min)")}
    </div>
    <h3>Thresholds by customer category</h3>
    <p className="small-note">A school's normal swing would be a red flag for a household. High = above the average × factor and more than the tolerance in m³.</p>
    <table><thead><tr><th className="l">Category contains</th><th>High factor</th><th>Tolerance m³</th><th /></tr></thead>
      <tbody>{Object.entries(v.category_rules ?? {}).map(([k, r]: any) => <tr key={k}><td className="l">{k}</td>
        <td><input type="number" step="any" style={{ width: 80 }} value={r.high_factor ?? ""} onChange={(e) => set("category_rules", { ...v.category_rules, [k]: { ...r, high_factor: Number(e.target.value) } })} /></td>
        <td><input type="number" style={{ width: 80 }} value={r.abs_tolerance_m3 ?? ""} onChange={(e) => set("category_rules", { ...v.category_rules, [k]: { ...r, abs_tolerance_m3: Number(e.target.value) } })} /></td>
        <td><button className="ghost small" onClick={() => { const c = { ...v.category_rules }; delete c[k]; set("category_rules", c); }}>remove</button></td></tr>)}</tbody></table>
    <button className="ghost small" onClick={() => { const k = window.prompt("Category name (or part of it)"); if (k) set("category_rules", { ...v.category_rules, [k.toUpperCase()]: { high_factor: 2.5, abs_tolerance_m3: 10 } }); }}>+ category</button>
    {save}</div>;

  if (section === "matrix") return <div className="card">{pendBar}
    <h2 style={{ marginTop: 0 }}>Approval matrix</h2>
    <p className="small-note">Who decides depends on the risk score, the shilling impact and the customer. Whichever is highest sets the level. Levels are rights on profiles (Reading approvals L1 / L2 / L3).</p>
    <table><thead><tr><th className="l">Level</th><th>Risk score from</th><th>Bill impact above (KES)</th><th>SLA (hours), then the next level</th></tr></thead>
      <tbody>{[1, 2, 3].map((l) => <tr key={l}><td className="l"><b>L{l}</b> <span className="small-note">{["zone billing supervisor", "billing / revenue manager", "commercial manager"][l - 1]}</span></td>
        <td><input type="number" style={{ width: 80 }} value={v.bands[l - 1]} onChange={(e) => { const b = [...v.bands]; b[l - 1] = Number(e.target.value); set("bands", b); }} /></td>
        <td><input type="number" style={{ width: 110 }} value={v.impact_limits[l - 1]} onChange={(e) => { const b = [...v.impact_limits]; b[l - 1] = Number(e.target.value); set("impact_limits", b); }} /></td>
        <td><input type="number" style={{ width: 80 }} value={v.sla_hours[String(l)]} onChange={(e) => set("sla_hours", { ...v.sla_hours, [String(l)]: Number(e.target.value) })} /></td></tr>)}
        <tr><td className="l"><b>Blocked</b></td><td>{v.bands[3]}</td><td colSpan={2} className="small-note l">Hard rules: corrected, re-read or verified before billing</td></tr></tbody></table>
    <div className="grid g3" style={{ marginTop: 10 }}>
      {num("large_customer_level", "Large customers: at least level", "top customers by volume (validation threshold)")}
      {num("bulk_ceiling", "Bulk approval only up to risk score")}
    </div>
    <h3>Delegation for leave</h3>
    <table><thead><tr><th className="l">From</th><th className="l">To</th><th className="l">Start</th><th className="l">End</th><th /></tr></thead>
      <tbody>{(v.delegations ?? []).map((x: any, i: number) => <tr key={i}>{["from", "to", "start", "end"].map((k) => <td key={k} className="l"><input type={k === "start" || k === "end" ? "date" : "text"} value={x[k] ?? ""}
        onChange={(e) => set("delegations", v.delegations.map((y: any, j: number) => j === i ? { ...y, [k]: e.target.value } : y))} /></td>)}
        <td><button className="ghost small" onClick={() => set("delegations", v.delegations.filter((_: any, j: number) => j !== i))}>remove</button></td></tr>)}</tbody></table>
    <button className="ghost small" onClick={() => set("delegations", [...(v.delegations ?? []), { from: "", to: "", start: "", end: "" }])}>+ delegation</button>
    <p className="small-note">Segregation of duties is always on: a reader cannot approve their own reading, a re-reader cannot approve the re-read, and L2+ approvers cannot correct readings in zones they supervise directly (Users → zones).</p>
    {save}</div>;

  if (section === "field") return <div className="card">{pendBar}
    <h2 style={{ marginTop: 0 }}>Field evidence</h2>
    <div className="grid g3">
      {num("geofence_m", "Geofence radius (m)", "outside it, the reader gives a reason")}
      <label className="f">Photo required for<select value={v.photo_required} onChange={(e) => set("photo_required", e.target.value)}>{[["ALL", "all readings"], ["EXCEPTIONS", "exceptions only"], ["FAILURES", "read-failure codes only"], ["NONE", "never"]].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="check"><input type="checkbox" checked={!!v.failure_photo} onChange={(e) => set("failure_photo", e.target.checked)} /> Read-failure codes need a photo</label>
      <label className="check"><input type="checkbox" checked={!!v.reread_different_reader} onChange={(e) => set("reread_different_reader", e.target.checked)} /> Re-reads by a different reader</label>
      {num("reread_days", "Re-read SLA (days)")}{num("verify_days", "Verification SLA (days)")}{num("ami_silent_days", "Smart meter silent → back on the route after (days)")}
    </div>
    <h3>Read-failure codes and what follows</h3>
    <table><tbody>{Object.entries(d.data.failure_codes).map(([k, l]: any) => <tr key={k}><td className="l">{l} <span className="small-note mono">{k}</span></td>
      <td><select value={v.failure_actions?.[k] ?? "ESTIMATE"} onChange={(e) => set("failure_actions", { ...v.failure_actions, [k]: e.target.value })}>
        {[["REREAD", "re-read"], ["VERIFY", "ground verification"], ["SERVICE", "meter servicing"], ["ESTIMATE", "estimate only"]].map(([a, b]) => <option key={a} value={a}>{b}</option>)}</select></td></tr>)}</tbody></table>
    {save}</div>;

  if (section === "estimates") return <div className="card">{pendBar}
    <h2 style={{ marginTop: 0 }}>Estimate policies</h2>
    <div className="grid g3">
      {num("estimate_cap", "Consecutive estimates before a ground verification", "the next estimate then needs L2")}
      {num("new_connection_days", "New connections: days since installation before the first bill")}
      <label className="f">New connection under that<select value={v.new_connection_policy} onChange={(e) => set("new_connection_policy", e.target.value)}><option value="CARRY">skip and carry forward (first bill actual)</option><option value="PRORATE">pro-rated category default</option></select></label>
    </div>
    <h3>Category default (accounts with no history), m³ a month</h3>
    <div className="grid g4">{Object.entries(v.category_default_m3 ?? {}).map(([k, m]: any) => <label key={k} className="f">{k === "_default" ? "Any other" : k}<input type="number" value={m} onChange={(e) => set("category_default_m3", { ...v.category_default_m3, [k]: Number(e.target.value) })} /></label>)}</div>
    <p className="small-note">Average = last valid actual readings, normalised to 30 days, estimated cycles left out. When an actual reading arrives, the volume since the last actual less what the estimates billed is charged (a top-up), or credited back through a credit note when the estimates over-billed.</p>
    {save}</div>;

  if (section === "calendar") return <div className="card">{pendBar}
    <h2 style={{ marginTop: 0 }}>Cycle calendar and bill controls</h2>
    <div className="grid g3">
      <label className="f">Reading window: from day<input type="number" value={v.calendar?.read_from ?? 1} onChange={(e) => set("calendar", { ...v.calendar, read_from: Number(e.target.value) })} /></label>
      <label className="f">…to day<input type="number" value={v.calendar?.read_to ?? 10} onChange={(e) => set("calendar", { ...v.calendar, read_to: Number(e.target.value) })} /></label>
      <label className="f">Bill date (day of the next month)<input type="number" value={v.calendar?.bill_day ?? 12} onChange={(e) => set("calendar", { ...v.calendar, bill_day: Number(e.target.value) })} /></label>
      {num("control_tolerance_pct", "Bill-control tolerance (± %)", "bill count, m³, KES vs last cycle; beyond it needs sign-off")}
    </div>
    {save}</div>;

  if (section === "numbering") return <div className="card">{pendBar}
    <h2 style={{ marginTop: 0 }}>Document numbering</h2>
    <p className="small-note">Each series is gapless: a number is taken only when the document is posted. Cancelled invoices keep their number and are reversed by a credit note. The next number can only move forward.</p>
    <table><thead><tr><th className="l">Series</th><th className="l">Use</th><th className="l">Prefix</th><th>Width</th><th>Next number</th><th className="l">Example</th></tr></thead>
      <tbody>{Object.entries(ser).map(([k, c]: any) => <tr key={k}><td className="l"><b>{k}</b></td><td className="l small-note">{d.data.series_labels[k]}</td>
        <td className="l"><input value={c.prefix} style={{ width: 80 }} onChange={(e) => setSer({ ...ser, [k]: { ...c, prefix: e.target.value.toUpperCase() } })} /></td>
        <td><input type="number" value={c.width} style={{ width: 60 }} onChange={(e) => setSer({ ...ser, [k]: { ...c, width: Number(e.target.value) } })} /></td>
        <td><input type="number" value={c.next} style={{ width: 120 }} onChange={(e) => setSer({ ...ser, [k]: { ...c, next: Number(e.target.value) } })} /></td>
        <td className="l mono">{c.prefix}{String(c.next).padStart(c.width, "0")}</td></tr>)}</tbody></table>
    <div className="modal-actions"><button onClick={() => propose("series2", ser)}>Propose change</button></div></div>;

  return <div className="card">
    <h2 style={{ marginTop: 0 }}>Changes awaiting approval</h2>
    {!pend.length ? <p className="muted">None.</p> : <table><thead><tr><th className="l">Setting</th><th className="l">Proposed</th><th className="l">Why</th><th /></tr></thead>
      <tbody>{pend.map((c) => <tr key={c.id}><td className="l"><b>{c.key === "series2" ? "Number series" : "Billing policy"}</b> #{c.id}</td><td className="l small-note">{c.proposed_by} · {dateTime(c.proposed_at)}</td>
        <td className="l">{c.note}<details><summary className="small-note">what changes</summary><Diff before={c.key === "series2" ? d.data.series : d.data.screening} after={c.value} /></details></td>
        <td style={{ whiteSpace: "nowrap" }}><button className="small" onClick={() => decide(c.id, true)}>Approve</button> <button className="ghost small" onClick={() => decide(c.id, false)}>Reject</button></td></tr>)}</tbody></table>}
    <h3>History</h3>
    <table className="mini"><tbody>{d.data.history.map((c: any) => <tr key={c.id}><td className="l">#{c.id} {c.key === "series2" ? "number series" : "billing policy"}</td><td className="l">{lower(c.status)}</td>
      <td className="l small-note">proposed by {c.proposed_by} {dateTime(c.proposed_at)}{c.decided_by ? ` · ${lower(c.status)} by ${c.decided_by} ${dateTime(c.decided_at)}` : ""}</td><td className="l small-note">{c.note}</td></tr>)}</tbody></table>
  </div>;
}

function Diff({ before, after }: { before: any; after: any }) {
  const rows: [string, any, any][] = [];
  const walk = (a: any, b: any, path: string) => {
    if (typeof b === "object" && b !== null && !Array.isArray(b)) { for (const k of new Set([...Object.keys(a ?? {}), ...Object.keys(b)])) walk(a?.[k], b[k], path ? `${path}.${k}` : k); return; }
    if (JSON.stringify(a) !== JSON.stringify(b)) rows.push([path, a, b]);
  };
  walk(before, after, "");
  return !rows.length ? <span className="muted">no difference</span> : <table className="mini"><tbody>{rows.slice(0, 40).map(([k, a, b]) => <tr key={k}><td className="l mono">{k}</td><td className="l">{JSON.stringify(a)}</td><td className="l"><b>{JSON.stringify(b)}</b></td></tr>)}</tbody></table>;
}

export const POLICY_TABS: [string, string][] = [["screening", "Screening rules"], ["matrix", "Approval matrix"], ["field", "Field evidence"], ["estimates", "Estimates"],
  ["calendar", "Calendar & controls"], ["numbering", "Numbering"], ["pending", "Changes awaiting approval"]];
export const fmt = n0;
