/** v4.31: operations — production every morning, the sewer and the ponds, exhauster service like ordering a ride, and every pipe,
 * valve and pump with a history. Daily plant logs and water quality against KEBS / WASREB, effluent against NEMA, the IWA water
 * balance per zone, sewer jobs from the CRM with jetting cards, the exhauster board and the septic register, the asset register
 * with preventive maintenance by run hours, work orders with spares from the stores, MTBF, bursts per km and the backlog. */
import { ReactNode, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { post, put } from "../api";
import { useAuth } from "../auth";
import { makeMap } from "../cis/geo";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { OPEN: "warn", ASSIGNED: "info", IN_PROGRESS: "info", DONE: "warn", CLOSED: "ok", CANCELLED: "", QUOTED: "warn", PAID: "info", SCHEDULED: "info",
  ON_SITE: "info", DISCHARGED: "warn", IN_SERVICE: "ok", OUT_OF_SERVICE: "bad", ABANDONED: "" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{String(s).toLowerCase().replace(/_/g, " ")}</span>;
const thisMonth = () => new Date().toISOString().slice(0, 7);
const can = (me: any, a: string) => (me?.rights?.operations ?? []).includes(a);
const KCOL: Record<string, string> = { PIPE: "#2563eb", VALVE: "#7c3aed", PUMP: "#0891b2", HYDRANT: "#dc2626", RESERVOIR: "#0e7c86", BULK_METER: "#ca8a04", MANHOLE: "#92400e",
  SEWER_LINE: "#a16207", PUMP_STATION: "#9a3412", POND: "#65a30d", OTHER: "#64748b" };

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
const In = ({ f, set, k, label, type = "text", span }: { f: any; set: (x: any) => void; k: string; label: string; type?: string; span?: number }) =>
  <label style={span ? { gridColumn: `span ${span}` } : undefined}>{label}<input type={type} value={f[k] ?? ""} onChange={(e) => set({ ...f, [k]: e.target.value })} /></label>;

export default function Operations() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra });
  return <>
    <PageHeader title="Operations" sub="Production logged every morning, water and effluent quality against the limits, the water balance per zone, sewer and exhauster jobs, and every asset with its maintenance and cost." />
    <Tabs tabs={[["overview", "Overview"], ["production", "Production"], ["quality", "Quality"], ["balance", "Water balance"], ["maintenance", "Work orders"], ["assets", "Assets & PM"],
      ["onsite", "Exhausters"], ["settings", "Settings"]]} value={tab} onChange={(t) => go(t)} />
    {tab === "overview" && <Overview go={go} />}
    {tab === "production" && <Production />}
    {tab === "quality" && <Quality />}
    {tab === "balance" && <Balance />}
    {tab === "maintenance" && <WorkOrders focus={sp.get("wo")} />}
    {tab === "assets" && <Assets />}
    {tab === "onsite" && <Onsite focus={sp.get("job")} />}
    {tab === "settings" && <Settings />}
  </>;
}

// ------------------------------------------------------------------ the network map
export function NetworkMap({ data, height = 460, onPick }: { data: any; height?: number; onPick?: (kind: "asset" | "job", x: any) => void }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  useEffect(() => {
    if (!el.current || map.current) return;
    const m = makeMap(el.current, {});
    layer.current = L.layerGroup().addTo(m);
    map.current = m;
    return () => { m.remove(); map.current = null; };
  }, []);
  useEffect(() => {
    const m = map.current, lg = layer.current;
    if (!m || !lg || !data) return;
    lg.clearLayers();
    const pts: [number, number][] = [];
    (data.assets ?? []).forEach((a: any) => {
      const c = KCOL[a.kind] ?? "#64748b";
      if (a.geometry?.length > 1) { const l = L.polyline(a.geometry, { color: c, weight: 4, opacity: 0.75 }).bindTooltip(`${a.code} ${a.name}`).addTo(lg); l.on("click", () => onPick?.("asset", a)); pts.push(...a.geometry); }
      else if (a.latitude != null) { const k = L.circleMarker([a.latitude, a.longitude], { radius: 5, color: c, fillOpacity: 0.9 }).bindTooltip(`${a.code} ${a.name}`).addTo(lg); k.on("click", () => onPick?.("asset", a)); pts.push([a.latitude, a.longitude]); }
    });
    (data.jobs ?? []).forEach((j: any) => {
      if (j.latitude == null) return;
      const open = !["CLOSED", "CANCELLED"].includes(j.status);
      const k = L.circleMarker([j.latitude, j.longitude], { radius: j.kind === "BURST" ? 9 : 7, color: open ? "#dc2626" : "#94a3b8", weight: 3, fillColor: j.kind === "BURST" ? "#ef4444" : "#f59e0b", fillOpacity: open ? 0.8 : 0.3 })
        .bindTooltip(`${j.no} ${j.kind.toLowerCase()}: ${j.title}`).addTo(lg);
      k.on("click", () => onPick?.("job", j));
      pts.push([j.latitude, j.longitude]);
    });
    (data.works ?? []).forEach((w: any) => { if (w.latitude != null) L.circleMarker([w.latitude, w.longitude], { radius: 8, color: "#0f172a", weight: 2, fillColor: w.kind === "STP" ? "#65a30d" : "#0ea5e9", fillOpacity: 1 }).bindTooltip(w.name).addTo(lg); });
    if (pts.length) m.fitBounds(L.latLngBounds(pts).pad(0.1), { maxZoom: 16 });
  }, [data]);
  return <div>
    <div ref={el} style={{ height, width: "100%", borderRadius: 10, border: "1px solid var(--line)", zIndex: 0 }} />
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 6 }}>{Object.entries(KCOL).map(([k, c]) => <span key={k} className="small-note"><span style={{ display: "inline-block", width: 12, height: 4, background: c, marginRight: 4, verticalAlign: "middle" }} />{k.toLowerCase().replace("_", " ")}</span>)}
      <span className="small-note"><span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: "#ef4444", marginRight: 4, verticalAlign: "middle" }} />burst / job (grey: closed)</span></div>
  </div>;
}

// ------------------------------------------------------------------ overview
function Overview({ go }: { go: (t: string, e?: Record<string, string>) => void }) {
  const d = useApi<any>("/ops");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const x = d.data, k = x.kpis;
  const jump = k.nrw.filter((z: any) => z.jump != null)[0];
  const max = Math.max(1, ...x.trend.map((t: any) => Number(t.m3)));
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Produced this month" value={`${n0(k.produced_m3)} m³`} hint={`${k.kwh_per_m3} kWh/m³ · ${x.logs_today.missing.length} log(s) missing today`} tone={x.logs_today.missing.length ? "warn" : undefined} onClick={() => go("production")} />
      <Stat label="Water quality" value={k.quality_pass_pct != null ? `${k.quality_pass_pct}% pass` : "no tests"} hint={`${k.quality_tests} tests · ${x.compliance.length} exceedance(s) open`} tone={x.compliance.length ? "bad" : "ok"} onClick={() => go("quality")} />
      <Stat label="Non-revenue water" value={jump ? `${jump.zone}: ${jump.nrw_pct ?? "—"}%` : "—"} hint={jump ? `${String(k.nrw_month).slice(0, 7)}: ${jump.jump > 0 ? "+" : ""}${jump.jump} points on the month before — the biggest move` : "no zone balance yet"} tone={jump && jump.jump > 5 ? "bad" : undefined} onClick={() => go("balance")} />
      <Stat label="Work orders" value={`${n0(x.jobs.open)} open`} hint={`${x.jobs.overdue} overdue · ${x.jobs.bursts_7d} burst(s) and ${x.jobs.sewer_7d} sewer job(s) this week · ${x.due_plans} PM due`} tone={x.jobs.overdue ? "warn" : undefined} onClick={() => go("maintenance")} />
    </div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>Production, last 14 days (m³)</h3>
        <div style={{ display: "flex", alignItems: "end", gap: 4, height: 140 }}>{x.trend.map((t: any) => <div key={t.log_date} title={`${t.log_date}: ${n0(t.m3)} m³`} style={{ flex: 1, background: "#0e7c86", height: `${(100 * Number(t.m3)) / max}%`, borderRadius: "4px 4px 0 0" }} />)}</div>
        <div className="small-note" style={{ display: "flex", justifyContent: "space-between" }}><span>{x.trend[0]?.log_date}</span><span>{x.trend[x.trend.length - 1]?.log_date}</span></div>
        {x.logs_today.missing.length > 0 && <div className="callout warn" style={{ marginTop: 8 }}>No log yet today: {x.logs_today.missing.map((m: any) => m.name).join(", ")} (due by 10:00).</div>}</div>
      <div>
        <div className="card" style={{ padding: 0, marginBottom: 12 }}><h3 style={{ margin: 12 }}>Exceedances open</h3><table><tbody>
          {x.compliance.map((c: any) => <tr key={c.id}><td className="l">{c.works_name}</td><td className="l">{c.param_name} <b>{c.value}</b> {c.unit ?? ""}</td><td className="small-note">limit {c.limit_text}</td><td className="small-note">{dateTime(c.sampled_at)}</td></tr>)}
          {!x.compliance.length && <tr><td className="l small-note">None.</td></tr>}</tbody></table></div>
        <div className="card"><h3 style={{ marginTop: 0 }}>Exhausters</h3><div className="grid g4" style={{ gap: 6 }}><Stat label="Quoted" value={x.exhausters.quoted} /><Stat label="To schedule" value={x.exhausters.waiting} /><Stat label="On the road" value={x.exhausters.active} /><Stat label="Done (30 days)" value={x.exhausters.done_30d} /></div>
          <div className="small-note" style={{ marginTop: 6 }}>{x.septic_due} septic tank(s) due for emptying.</div></div>
      </div>
    </div>
  </>;
}

// ------------------------------------------------------------------ production
function Production() {
  const { me } = useAuth();
  const w = useApi<any[]>("/ops/works");
  const [month, setMonth] = useState(thisMonth());
  const k = useApi<any>(`/ops/kpis?month=${month}-01`, [month]);
  const [sel, setSel] = useState("");
  const logs = useApi<any[]>(`/ops/logs?works=${sel}`, [sel]);
  const [f, setF] = useState<any>(null), [nw, setNw] = useState<any>(null);
  const act = useAct();
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} /><div style={{ flex: 1 }} />
      {can(me, "add") && <><button onClick={() => setF({ works: w.data?.[0]?.code, log_date: new Date().toISOString().slice(0, 10), pumps: [], chemicals: [] })}>Log a day</button>
        <button className="secondary" onClick={() => setNw({ kind: "BOREHOLE" })}>New works</button></>}</div>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Works</th><th className="l">Kind</th><th className="l">Zone</th><th>Days logged</th><th>m³</th><th>Design use</th><th>kWh/m³</th><th>Chemicals KES/m³</th><th>Supply hours</th><th className="l">Last log</th></tr></thead><tbody>
      {k.data?.works.map((r: any) => { const x = w.data?.find((y) => y.code === r.code); return <tr key={r.code} className="click" onClick={() => setSel(r.code)}><td className="l"><b>{r.name}</b> <span className="mono small-note">{r.code}</span></td><td className="l small-note">{r.kind.toLowerCase()}</td><td className="l">{r.zone ?? ""}</td>
        <td className={r.log_completeness_pct < 100 ? "warn" : ""}>{r.days_logged} ({r.log_completeness_pct}%)</td><td>{n0(r.m3)}</td><td>{r.utilisation_pct != null ? `${r.utilisation_pct}%` : "—"}</td><td>{r.kwh_per_m3 ?? "—"}</td><td>{r.chem_per_m3 ?? "—"}</td><td>{r.supply_hours ? n2(r.supply_hours) : "—"}</td><td className="l small-note">{x?.last_log ?? "never"}</td></tr>; })}
    </tbody></table></div>
    {sel && <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Daily logs — {sel}</h3><table><thead><tr><th className="l">Day</th><th>Meter</th><th>m³</th><th>Pump hours</th><th>kWh</th><th>Supply h</th><th className="l">Chemicals</th><th className="l">By</th></tr></thead><tbody>
      {logs.data?.map((l) => <tr key={l.id}><td className="l">{l.log_date}</td><td className="small-note">{l.meter_start != null ? `${n0(l.meter_start)} → ${n0(l.meter_end)}` : ""}</td><td>{n0(l.volume_m3)}</td><td>{l.pump_hours ?? ""}</td><td>{l.kwh ?? ""}</td><td>{l.supply_hours ?? ""}</td>
        <td className="l small-note">{(l.chemicals ?? []).map((c: any) => `${c.name ?? c.code} ${c.qty}${c.unit ?? ""}`).join(", ")}</td><td className="l small-note">{l.logged_by} · {l.source.toLowerCase()}</td></tr>)}</tbody></table></div>}
    {f && <Modal title="Daily plant log" sub="Bulk meter, pump hours (they drive each pump's service), power and chemicals. Due by 10:00." onClose={() => setF(null)}>
      <div className="grid g3" style={{ gap: 10 }}>
        <label>Works<select value={f.works} onChange={(e) => setF({ ...f, works: e.target.value })}>{w.data?.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
        <In f={f} set={setF} k="log_date" label="Day" type="date" /><In f={f} set={setF} k="volume_m3" label="Volume (m³) if no meter" type="number" />
        <In f={f} set={setF} k="meter_start" label="Bulk meter at start" type="number" /><In f={f} set={setF} k="meter_end" label="Bulk meter at end" type="number" /><In f={f} set={setF} k="kwh" label="Energy (kWh)" type="number" />
        <In f={f} set={setF} k="supply_hours" label="Hours of supply" type="number" /><In f={f} set={setF} k="pump" label="Pump (asset code)" /><In f={f} set={setF} k="hours" label="Its run hours" type="number" />
        <In f={f} set={setF} k="chem" label="Chemical" /><In f={f} set={setF} k="qty" label="Quantity (kg)" type="number" /><In f={f} set={setF} k="cost" label="Its cost" type="number" />
      </div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/logs", { ...f, pumps: f.pump ? [{ asset: f.pump, hours: f.hours }] : [], chemicals: f.chem ? [{ code: f.chem, name: f.chem, qty: f.qty, unit: "kg", cost: f.cost }] : [] }),
        (r) => r.pm_opened?.length ? `Logged; preventive job ${r.pm_opened.join(", ")} opened (service hours reached)` : "Logged", () => { setF(null); k.reload(); w.reload(); logs.reload(); })}>Save</button></Modal>}
    {nw && <Modal title="Works" onClose={() => setNw(null)}><div className="grid g3" style={{ gap: 10 }}>
      <In f={nw} set={setNw} k="code" label="Code" /><In f={nw} set={setNw} k="name" label="Name" /><label>Kind<select value={nw.kind} onChange={(e) => setNw({ ...nw, kind: e.target.value })}><option value="TREATMENT">Treatment works</option><option value="BOREHOLE">Borehole</option><option value="SPRING">Spring / intake</option><option value="BOOSTER">Booster</option><option value="STP">Sewage treatment / ponds</option></select></label>
      <In f={nw} set={setNw} k="zone" label="Zone it feeds" /><In f={nw} set={setNw} k="design_m3_day" label="Design m³/day" type="number" /><In f={nw} set={setNw} k="operator" label="Operator (username)" />
      <In f={nw} set={setNw} k="latitude" label="Latitude" type="number" /><In f={nw} set={setNw} k="longitude" label="Longitude" type="number" /></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/works", nw), "Saved", () => { setNw(null); w.reload(); k.reload(); })}>Save</button></Modal>}
  </>;
}

// ------------------------------------------------------------------ quality
function Quality() {
  const { me } = useAuth();
  const [kind, setKind] = useState("");
  const t = useApi<any[]>(`/ops/tests?kind=${kind}&days=60`, [kind]);
  const c = useApi<any[]>("/ops/compliance?status=OPEN");
  const w = useApi<any[]>("/ops/works");
  const p = useApi<any[]>("/ops/params");
  const [f, setF] = useState<any>(null);
  const act = useAct();
  const reload = () => { t.reload(); c.reload(); };
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><h3 style={{ margin: 12 }}>Exceedances open — each stays until closed with the corrective action</h3><table><tbody>
      {c.data?.map((x) => <tr key={x.id}><td className="l"><b>{x.works_name}</b></td><td className="l">{x.param_name} <b>{x.value}</b> {x.unit ?? ""} <span className="small-note">limit {x.limit_text} ({x.standard})</span></td>
        <td className="small-note">{dateTime(x.sampled_at)}{x.ticket_ref ? ` · ticket ${x.ticket_ref}` : ""}</td>
        <td>{can(me, "add") && <button className="small" onClick={() => { const a = prompt("Corrective action taken (and the re-sample result)"); if (a) act(() => post(`/ops/compliance/${x.id}/close`, { action: a }), "Closed", reload); }}>Close with action</button>}</td></tr>)}
      {!c.data?.length && <tr><td className="l small-note">None open.</td></tr>}</tbody></table></div>
    <div style={{ display: "flex", gap: 8, marginBottom: 8 }}><select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">Water and effluent</option><option value="WATER">Drinking water (KEBS / WASREB)</option><option value="EFFLUENT">Effluent (NEMA)</option></select>
      <div style={{ flex: 1 }} />{can(me, "add") && <button onClick={() => setF({ works: w.data?.[0]?.code, param: "RCL" })}>Record a result</button>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Sampled</th><th className="l">Works</th><th className="l">Point</th><th className="l">Parameter</th><th>Result</th><th className="l">Limit</th><th className="l" /></tr></thead><tbody>
      {t.data?.map((x) => <tr key={x.id}><td className="l small-note">{dateTime(x.sampled_at)}</td><td className="l">{x.works_name}</td><td className="l small-note">{x.point}</td><td className="l">{x.param_name}</td><td><b>{x.value}</b> {x.unit ?? ""}</td>
        <td className="l small-note">{x.min_value != null ? `${x.min_value}–` : "≤ "}{x.max_value ?? ""}</td><td className="l">{x.passed ? <span className="badge ok">pass</span> : <span className="badge bad">fail</span>}{x.ticket_ref ? <span className="badge bad">{x.ticket_ref}</span> : null}</td></tr>)}</tbody></table></div>
    {f && <Modal title="Laboratory result" sub="A failed E. coli opens an incident ticket at once; any failure stays open until the corrective action is recorded." onClose={() => setF(null)}>
      <div className="grid g3" style={{ gap: 10 }}>
        <label>Works<select value={f.works} onChange={(e) => setF({ ...f, works: e.target.value })}>{w.data?.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
        <label>Parameter<select value={f.param} onChange={(e) => setF({ ...f, param: e.target.value })}>{p.data?.filter((x) => (w.data?.find((y) => y.code === f.works)?.kind === "STP") === (x.kind === "EFFLUENT")).map((x) => <option key={x.code} value={x.code}>{x.name} ({x.unit ?? "—"})</option>)}</select></label>
        <In f={f} set={setF} k="value" label="Result" type="number" /><In f={f} set={setF} k="point" label="Sampling point" /><In f={f} set={setF} k="sampled_at" label="Sampled at" type="datetime-local" /></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/tests", f), (r) => r.passed ? "Within the limit" : r.ticket_ref ? `Failed: incident ticket ${r.ticket_ref} opened` : "Failed: exceedance recorded", () => { setF(null); reload(); })}>Save</button></Modal>}
  </>;
}

// ------------------------------------------------------------------ water balance
function Balance() {
  const { me } = useAuth();
  const [month, setMonth] = useState(() => { const d = new Date(); d.setDate(0); return d.toISOString().slice(0, 7); });
  const nrw = useApi<any[]>(`/ops/nrw?month=${month}-01`, [month]);
  const [zone, setZone] = useState("");
  const z = zone || nrw.data?.[0]?.zone || "";
  const wb = useApi<any>(z ? `/ops/balance?zone=${encodeURIComponent(z)}&month=${month}-01` : null, [z, month]);
  const act = useAct();
  const COL: Record<string, string> = { billed_metered: "#0e7c86", billed_unmetered: "#14b8a6", unbilled_authorised: "#a3e635", apparent_losses: "#f59e0b", real_losses: "#dc2626" };
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} /><span className="small-note">IWA standard water balance; billed use from the month's readings, input from the plant logs (or a zone inlet meter).</span></div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Non-revenue water by zone — biggest jump first</h3><table><thead><tr><th className="l">Zone</th><th>System input m³</th><th>NRW</th><th>Last month</th><th>Change</th></tr></thead><tbody>
        {nrw.data?.map((r) => <tr key={r.zone} className={`click ${r.zone === z ? "sel" : ""}`} onClick={() => setZone(r.zone)}><td className="l"><b>{r.zone}</b></td><td>{n0(r.siv)}</td><td>{r.nrw_pct ?? "—"}%</td><td>{r.prev_nrw_pct ?? "—"}%</td>
          <td className={r.jump > 5 ? "bad" : r.jump < 0 ? "ok" : ""}>{r.jump != null ? `${r.jump > 0 ? "+" : ""}${r.jump}` : "—"}</td></tr>)}
        {!nrw.data?.length && <tr><td className="l small-note" colSpan={5}>No zone has plant logs or an inlet meter this month.</td></tr>}</tbody></table></div>
      {wb.data && <div className="card"><h3 style={{ marginTop: 0 }}>{wb.data.zone} — {month}</h3>
        <div style={{ display: "flex", height: 34, borderRadius: 6, overflow: "hidden", marginBottom: 8 }}>{wb.data.components.map((c: any) => <div key={c.key} title={`${c.label}: ${n0(c.m3)} m³ (${c.pct}%)`} style={{ width: `${Math.max(0, c.pct ?? 0)}%`, background: COL[c.key] }} />)}</div>
        <table><tbody>{wb.data.components.map((c: any) => <tr key={c.key}><td className="l" style={{ whiteSpace: "normal" }}><span style={{ display: "inline-block", width: 10, height: 10, background: COL[c.key], marginRight: 6 }} />{c.label}</td><td>{n0(c.m3)} m³</td><td><b>{c.pct ?? "—"}%</b></td></tr>)}
          <tr><td className="l"><b>System input volume</b>{wb.data.inflow_measured ? " (inlet meter)" : " (plant logs)"}</td><td><b>{n0(wb.data.system_input_m3)} m³</b></td><td><b>100%</b></td></tr></tbody></table>
        <div className="small-note" style={{ marginTop: 6 }}>NRW {wb.data.nrw_pct ?? "—"}% · real losses {wb.data.real_losses_l_conn_day ?? "—"} litres a connection a day · {wb.data.connections} connections, {wb.data.billed_accounts} billed</div>
        {can(me, "add") && <button className="secondary small" style={{ marginTop: 8 }} onClick={() => { const u = prompt("Unbilled authorised use this month (m³): flushing, fire fighting, own use"); if (u != null) act(() => post("/ops/balance", { zone: wb.data.zone, month: `${month}-01`, unbilled_m3: u, inflow_m3: wb.data.inflow_measured ? wb.data.system_input_m3 : null }), "Saved", () => { wb.reload(); nrw.reload(); }); }}>Unbilled authorised use</button>}
      </div>}
    </div>
  </>;
}

// ------------------------------------------------------------------ work orders
function WorkOrders({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const [status, setStatus] = useState("open");
  const d = useApi<any[]>(`/ops/jobs?${status === "open" ? "open=true" : `status=${status}`}`, [status]);
  const m = useApi<any>("/ops/map?layers=assets,jobs,works");
  const [open, setOpen] = useState<any>(focus);
  const [asset, setAsset] = useState<any>(null);
  const [nw, setNw] = useState<any>(null);
  const act = useAct();
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="open">Open</option><option value="DONE">Done — to close</option><option value="CLOSED">Closed</option><option value="">All</option></select>
      <div style={{ flex: 1 }} />{can(me, "add") && <><button className="secondary" onClick={() => act(() => post("/ops/crm/sync", {}), (r) => `${r.opened.length} work order(s) from CRM tickets`, () => { d.reload(); m.reload(); })}>Bring in CRM tickets</button>
        <button onClick={() => setNw({ kind: "CORRECTIVE", priority: "P3" })}>New work order</button></>}</div>
    <div>
      <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Job</th><th className="l">What</th><th className="l">Asset</th><th className="l">From</th><th className="l">Assigned</th><th>Age</th><th className="l">Status</th></tr></thead><tbody>
        {d.data?.map((w) => <tr key={w.id} className="click" onClick={() => setOpen(w.no)}><td className="l mono small-note">{w.no}<br /><span className={`badge ${w.priority === "P1" ? "bad" : w.priority === "P2" ? "warn" : ""}`}>{w.priority}</span></td>
          <td className="l">{w.title}<div className="small-note">{w.kind.toLowerCase()}</div></td><td className="l small-note">{w.asset_code ?? "—"}</td><td className="l small-note">{w.source.toLowerCase()}{w.ticket_ref ? ` ${w.ticket_ref}` : ""}</td>
          <td className="l">{w.assigned_to ?? w.contractor ?? "—"}</td><td>{w.age_days}d</td><td className="l"><Badge s={w.status} /></td></tr>)}
        {!d.data?.length && <tr><td className="l small-note" colSpan={7}>Nothing here.</td></tr>}</tbody></table></div>
      <div className="card"><h3 style={{ marginTop: 0 }}>The network — click a burst or a main for its history</h3>{m.data ? <NetworkMap data={m.data} height={460} onPick={(k, x) => k === "job" ? setOpen(x.no) : setAsset(x.code)} /> : <Loading />}</div>
    </div>
    {open && <JobCard no={open} onClose={() => { setOpen(null); d.reload(); m.reload(); }} onAsset={(c) => { setOpen(null); setAsset(c); }} />}
    {asset && <AssetCard code={asset} onClose={() => setAsset(null)} onJob={(n) => { setAsset(null); setOpen(n); }} />}
    {nw && <Modal title="New work order" onClose={() => setNw(null)}><div className="grid g3" style={{ gap: 10 }}>
      <label>Kind<select value={nw.kind} onChange={(e) => setNw({ ...nw, kind: e.target.value })}>{["CORRECTIVE", "PREVENTIVE", "CAPITAL", "BURST", "BLOCKAGE", "OVERFLOW"].map((k) => <option key={k} value={k}>{k.toLowerCase()}</option>)}</select></label>
      <In f={nw} set={setNw} k="asset" label="Asset code" /><In f={nw} set={setNw} k="title" label="What is the job" /><label>Priority<select value={nw.priority} onChange={(e) => setNw({ ...nw, priority: e.target.value })}><option>P1</option><option>P2</option><option>P3</option><option>P4</option></select></label>
      <In f={nw} set={setNw} k="assigned_to" label="Technician (username)" /><In f={nw} set={setNw} k="contractor" label="or contractor" />{nw.kind === "CAPITAL" && <In f={nw} set={setNw} k="project" label="Project (WIP)" />}
      <In f={nw} set={setNw} k="description" label="Details" span={3} /></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/jobs", nw), (r) => `${r.no} opened`, () => { setNw(null); d.reload(); })}>Open</button></Modal>}
  </>;
}

function JobCard({ no, onClose, onAsset }: { no: string; onClose: () => void; onAsset: (c: string) => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/ops/jobs/${no}`);
  const act = useAct();
  const [form, setForm] = useState(""), [f, setF] = useState<any>({});
  const w = d.data;
  const upload = async (stage: string, file: File) => { const fd = new FormData(); fd.append("stage", stage); fd.append("file", file); return post(`/ops/jobs/${no}/photos`, fd); };
  return <Modal title={w ? `${w.no} — ${w.title}` : no} sub={w ? `${w.kind.toLowerCase()} · ${w.source.toLowerCase()}${w.ticket_ref ? ` ${w.ticket_ref}` : ""} · opened ${dateTime(w.opened_at)} by ${w.opened_by}` : ""} onClose={onClose}>
    {!w ? <Loading /> : <>
      <div className="grid g4" style={{ gap: 8, marginBottom: 10 }}><Stat label="Status" value={<Badge s={w.status} />} hint={w.assigned_to ?? w.contractor ?? "not assigned"} />
        <Stat label="Asset" value={w.asset_code ?? "—"} hint={w.asset_name ?? "link one"} onClick={w.asset_code ? () => onAsset(w.asset_code) : undefined} />
        <Stat label="Cost so far" value={`KES ${n0(w.costs.total)}`} hint={`spares ${n0(w.costs.spares)} · labour ${n0(w.costs.labour)} (${w.costs.hours} h) · contractor ${n0(w.costs.contractor)}`} />
        <Stat label="Photos" value={`${w.photos.length}`} hint={w.photos.map((p: any) => p.stage.toLowerCase()).join(", ") || "none yet"} /></div>
      {w.description && <p className="small-note" style={{ whiteSpace: "pre-wrap" }}>{w.description}</p>}
      {w.findings && <div className="callout info">{w.findings}</div>}
      {!["CLOSED", "CANCELLED"].includes(w.status) && can(me, "add") && <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
        <button className="secondary small" onClick={() => { setForm("assign"); setF({}); }}>Assign</button>
        {!w.asset_code && <button className="secondary small" onClick={() => { setForm("link"); setF({}); }}>Link an asset</button>}
        <button className="secondary small" onClick={() => { setForm("labour"); setF({ who: w.assigned_to }); }}>Labour</button>
        <button className="secondary small" onClick={() => { setForm("spares"); setF({ issued_to: w.assigned_to, lines: [{}] }); }}>Spares from the store</button>
        {["BEFORE", "AFTER"].map((s) => <label key={s} className="secondary small button-like" style={{ cursor: "pointer" }}>Photo {s.toLowerCase()}<input type="file" accept="image/*" style={{ display: "none" }} onChange={(e) => e.target.files?.[0] && act(() => upload(s, e.target.files![0]), "Photo kept", d.reload)} /></label>)}
        {w.status !== "DONE" && <button className="small" onClick={() => { setForm("done"); setF({}); }}>Done</button>}
        {w.status === "DONE" && <button className="small" onClick={() => act(() => post(`/ops/jobs/${w.no}/close`, {}), "Closed: the cost is on the asset", d.reload)}>Close (supervisor)</button>}</div>}
      {form && <div className="card" style={{ marginBottom: 10 }}><div className="grid g3" style={{ gap: 8 }}>
        {form === "assign" && <><In f={f} set={setF} k="assigned_to" label="Technician (username)" /><In f={f} set={setF} k="contractor" label="or contractor" /></>}
        {form === "link" && <In f={f} set={setF} k="asset" label="Asset code" />}
        {form === "labour" && <><In f={f} set={setF} k="who" label="Who" /><In f={f} set={setF} k="hours" label="Hours" type="number" /><In f={f} set={setF} k="on" label="Day" type="date" /></>}
        {form === "spares" && <><In f={f} set={setF} k="store" label="Store" /><label>Item code<input value={f.lines[0].code ?? ""} onChange={(e) => setF({ ...f, lines: [{ ...f.lines[0], code: e.target.value.toUpperCase() }] })} /></label>
          <label>Quantity<input type="number" value={f.lines[0].qty ?? ""} onChange={(e) => setF({ ...f, lines: [{ ...f.lines[0], qty: e.target.value }] })} /></label><In f={f} set={setF} k="issued_to" label="Collected by" /></>}
        {form === "done" && <><In f={f} set={setF} k="findings" label="What was found and done" span={2} /><In f={f} set={setF} k="contractor_cost" label="Contractor's cost" type="number" /></>}
      </div><div style={{ display: "flex", gap: 8, marginTop: 8 }}><button onClick={() => act(() => post(`/ops/jobs/${w.no}/${{ assign: "assign", link: "link", labour: "labour", spares: "spares", done: "complete" }[form]}`, f), "Saved", () => { setForm(""); d.reload(); })}>Save</button>
        <button className="ghost" onClick={() => setForm("")}>Close</button></div></div>}
      <div className="grid g2"><div><h3>Labour</h3><table><tbody>{w.labour.map((l: any, i: number) => <tr key={i}><td className="l">{l.who}</td><td>{l.hours} h</td><td className="small-note">{l.on}</td></tr>)}</tbody></table></div>
        <div><h3>Stores issues</h3><table><tbody>{w.issues.map((i: any) => <tr key={i.doc_no}><td className="l mono">{i.doc_no}</td><td>{n0(i.value)}</td><td className="small-note">{i.kind === "PROJECT" ? "to work in progress" : "to the job"}</td></tr>)}</tbody></table></div></div>
    </>}
  </Modal>;
}

function AssetCard({ code, onClose, onJob }: { code: string; onClose: () => void; onJob: (n: string) => void }) {
  const d = useApi<any>(`/ops/assets/${encodeURIComponent(code)}`);
  const h = d.data;
  return <Modal title={h ? `${h.asset.code} — ${h.asset.name}` : code} sub={h ? `${h.asset.kind.toLowerCase().replace("_", " ")}${h.asset.size_mm ? ` · ${h.asset.size_mm} mm` : ""}${h.asset.material ? ` ${h.asset.material}` : ""}${h.asset.length_m ? ` · ${n0(h.asset.length_m)} m` : ""}${h.asset.install_year ? ` · laid ${h.asset.install_year}` : ""} · zone ${h.asset.zone ?? "—"}` : ""} onClose={onClose}>
    {!h ? <Loading /> : <>
      <div className="grid g4" style={{ gap: 8, marginBottom: 10 }}><Stat label="Repairs and service" value={`${h.jobs.length} job(s)`} hint={`${h.failures} failure(s)`} /><Stat label="Cost to date" value={`KES ${n0(h.total_cost)}`} hint={h.fixed_asset ? `fixed asset ${h.fixed_asset.asset_no}` : "not capitalised"} />
        <Stat label="Mean time between failures" value={h.mtbf_days != null ? `${h.mtbf_days} days` : "—"} /><Stat label="Criticality · condition" value={`${h.asset.criticality ?? "—"} · ${h.asset.condition ?? "—"}`} hint={h.asset.replacement_cost ? `replacement KES ${n0(h.asset.replacement_cost)}` : ""} /></div>
      <table><thead><tr><th className="l">Job</th><th className="l">Opened</th><th className="l">What</th><th className="l">Findings</th><th>Cost</th><th className="l">Status</th></tr></thead><tbody>
        {h.jobs.map((j: any) => <tr key={j.id} className="click" onClick={() => onJob(j.no)}><td className="l mono small-note">{j.no}</td><td className="l small-note">{String(j.opened_at).slice(0, 10)}</td><td className="l">{j.kind.toLowerCase()}: {j.title}</td>
          <td className="l small-note">{j.findings ?? ""}</td><td>{n0(j.live_cost.total)}</td><td className="l"><Badge s={j.status} /></td></tr>)}</tbody></table>
      {h.plans.length > 0 && <><h3>Preventive maintenance</h3><table><tbody>{h.plans.map((p: any) => <tr key={p.id}><td className="l">{p.name}</td><td className="small-note">{p.every_hours ? `every ${n0(p.every_hours)} h (${n0(p.hours_since)} since)` : ""}{p.every_days ? ` every ${p.every_days} days` : ""}</td><td>{p.due ? <span className="badge bad">due</span> : <span className="badge ok">ok</span>}</td></tr>)}</tbody></table></>}
    </>}
  </Modal>;
}

// ------------------------------------------------------------------ assets and PM
function Assets() {
  const { me } = useAuth();
  const [kind, setKind] = useState("");
  const d = useApi<any[]>(`/ops/assets?kind=${kind}`, [kind]);
  const pl = useApi<any[]>("/ops/plans");
  const an = useApi<any>("/ops/analytics");
  const [open, setOpen] = useState<string | null>(null), [job, setJob] = useState<string | null>(null);
  const [f, setF] = useState<any>(null), [p, setP] = useState<any>(null);
  const act = useAct();
  return <>
    {an.data && <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Backlog" value={n0(an.data.backlog.n)} hint={`${an.data.backlog.d7} this week · ${an.data.backlog.d30} 1–4 weeks · ${an.data.backlog.older} older · ${an.data.backlog.overdue} overdue`} tone={an.data.backlog.older ? "warn" : undefined} />
      <Stat label="Preventive share" value={an.data.pm_share_pct != null ? `${an.data.pm_share_pct}%` : "—"} hint={`${an.data.due_plans.length} plan(s) due now`} />
      <Stat label="Bursts per 100 km (12 months)" value={an.data.bursts_per_km.filter((z: any) => z.per_100km != null).map((z: any) => `${z.zone} ${z.per_100km}`).slice(0, 3).join(" · ") || "—"} />
      <Stat label="Shortest time between failures" value={an.data.mtbf[0] ? `${an.data.mtbf[0].code}: ${an.data.mtbf[0].mtbf_days} d` : "—"} hint={an.data.mtbf[0]?.name ?? ""} /></div>}
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All kinds</option>{Object.keys(KCOL).map((k) => <option key={k} value={k}>{k.toLowerCase().replace("_", " ")}</option>)}</select>
      <div style={{ flex: 1 }} />{can(me, "add") && <><button className="secondary" onClick={() => setP({})}>PM plan</button><button onClick={() => setF({ kind: "PUMP" })}>New asset</button></>}</div>
    <div>
      <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Asset</th><th className="l">Kind</th><th className="l">Zone</th><th>Crit.</th><th>Cond.</th><th>Run h</th><th>Jobs</th><th>Cost</th><th className="l">Status</th></tr></thead><tbody>
        {d.data?.map((a) => <tr key={a.id} className="click" onClick={() => setOpen(a.code)}><td className="l"><b>{a.code}</b> {a.name}</td><td className="l small-note">{a.kind.toLowerCase().replace("_", " ")}</td><td className="l">{a.zone ?? ""}</td>
          <td>{a.criticality ?? ""}</td><td>{a.condition ?? ""}</td><td>{Number(a.run_hours) ? n0(a.run_hours) : ""}</td><td>{a.jobs}{a.open_jobs ? ` (${a.open_jobs} open)` : ""}</td><td>{Number(a.cost) ? n0(a.cost) : ""}</td><td className="l"><Badge s={a.status} /></td></tr>)}
      </tbody></table></div>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Preventive maintenance plans</h3><table><tbody>
        {pl.data?.map((x) => <tr key={x.id}><td className="l"><b>{x.asset_code}</b> {x.name}</td><td className="small-note">{x.every_hours ? `${n0(x.hours_since)} of ${n0(x.every_hours)} h` : ""}{x.every_days ? ` · ${x.days_since ?? "—"} of ${x.every_days} days` : ""}</td><td>{x.due ? <span className="badge bad">due ({x.why})</span> : <span className="badge ok">ok</span>}</td></tr>)}
      </tbody></table>
        {an.data && <><h3 style={{ margin: 12 }}>Most costly assets (12 months)</h3><table><tbody>{an.data.top_cost.map((t: any) => <tr key={t.code} className="click" onClick={() => setOpen(t.code)}><td className="l">{t.code} {t.name}</td><td>{t.jobs} job(s)</td><td>{n0(t.cost)}</td></tr>)}</tbody></table></>}</div>
    </div>
    {open && <AssetCard code={open} onClose={() => setOpen(null)} onJob={(n) => { setOpen(null); setJob(n); }} />}
    {job && <JobCard no={job} onClose={() => setJob(null)} onAsset={(c) => { setJob(null); setOpen(c); }} />}
    {f && <Modal title="Asset" onClose={() => setF(null)}><div className="grid g3" style={{ gap: 10 }}>
      <In f={f} set={setF} k="code" label="Code" /><In f={f} set={setF} k="name" label="Name" /><label>Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.keys(KCOL).map((k) => <option key={k} value={k}>{k.toLowerCase().replace("_", " ")}</option>)}</select></label>
      <In f={f} set={setF} k="zone" label="Zone" /><In f={f} set={setF} k="works" label="Works (pumps)" /><In f={f} set={setF} k="material" label="Material" /><In f={f} set={setF} k="size_mm" label="Size (mm)" type="number" />
      <In f={f} set={setF} k="install_year" label="Installed (year)" type="number" /><In f={f} set={setF} k="criticality" label="Criticality 1–5" type="number" /><In f={f} set={setF} k="condition" label="Condition 1–5" type="number" />
      <In f={f} set={setF} k="replacement_cost" label="Replacement cost" type="number" /><In f={f} set={setF} k="asset_no" label="Fixed asset number" /><In f={f} set={setF} k="latitude" label="Latitude" type="number" /><In f={f} set={setF} k="longitude" label="Longitude" type="number" /></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/assets", f), "Saved", () => { setF(null); d.reload(); })}>Save</button></Modal>}
    {p && <Modal title="Preventive maintenance plan" sub="A job opens by itself when the run hours (from the plant logs) or the days are reached." onClose={() => setP(null)}><div className="grid g3" style={{ gap: 10 }}>
      <In f={p} set={setP} k="asset" label="Asset code" /><In f={p} set={setP} k="name" label="Plan" /><In f={p} set={setP} k="every_hours" label="Every (run hours)" type="number" /><In f={p} set={setP} k="every_days" label="and / or every (days)" type="number" /><In f={p} set={setP} k="tasks" label="Tasks" span={2} /></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/plans", p), "Saved", () => { setP(null); pl.reload(); })}>Save</button></Modal>}
  </>;
}

// ------------------------------------------------------------------ exhausters
function Onsite({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const [day, setDay] = useState(new Date().toISOString().slice(0, 10));
  const b = useApi<any>(`/ops/exhauster/board?day=${day}`, [day]);
  const sep = useApi<any[]>("/ops/septic?due=true");
  const drivers = useApi<any[]>("/fleet/drivers");
  const [nw, setNw] = useState<any>(null), [q, setQ] = useState<any>(null);
  const [open, setOpen] = useState<any>(focus);
  const [sch, setSch] = useState<any>(null);
  const act = useAct();
  useEffect(() => { if (nw?.tank_m3) { const t = setTimeout(() => fetch(`/api/ops/exhauster/quote?tank_m3=${nw.tank_m3}&distance_km=${nw.distance_km || 0}&informal=${!!nw.informal}`, { credentials: "include" }).then((r) => r.json()).then(setQ).catch(() => {}), 300); return () => clearTimeout(t); } }, [nw?.tank_m3, nw?.distance_km, nw?.informal]);
  const j = useApi<any>(open ? `/ops/exhauster/${open}` : null, [open]);
  const reload = () => { b.reload(); j.reload(); };
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><span className="small-note">Board for</span><input type="date" value={day} onChange={(e) => setDay(e.target.value)} /><div style={{ flex: 1 }} />
      {can(me, "add") && <button onClick={() => { setNw({ distance_km: 5 }); setQ(null); }}>New request</button>}</div>
    {!b.data ? <Loading /> : <div className="grid g3" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>To schedule (paid)</h3><table><tbody>
        {b.data.waiting.map((x: any) => <tr key={x.id} className="click" onClick={() => setOpen(x.no)}><td className="l mono small-note">{x.no}</td><td className="l">{x.name}<div className="small-note">{x.landmark ?? ""} · {x.tank_m3} m³, {x.trips} load(s)</div></td><td>{n0(x.quote)}</td></tr>)}
        {!b.data.waiting.length && <tr><td className="l small-note">Nothing waiting.</td></tr>}</tbody></table>
        <h3 style={{ margin: 12 }}>Quoted, not paid</h3><table><tbody>{b.data.quoted.map((x: any) => <tr key={x.id} className="click" onClick={() => setOpen(x.no)}><td className="l mono small-note">{x.no}</td><td className="l">{x.name} <span className="small-note">{x.channel.toLowerCase()}</span></td><td>{n0(x.quote)}</td></tr>)}</tbody></table></div>
      <div className="card" style={{ gridColumn: "span 2" }}><h3 style={{ marginTop: 0 }}>Trucks on {day}</h3>
        {b.data.trucks.map((t: any) => <div key={t.id} style={{ display: "flex", gap: 8, alignItems: "center", padding: "6px 0", borderTop: "1px solid var(--line)" }}>
          <div style={{ width: 130 }}><b>{t.reg_no}</b><div className="small-note">{t.make} {t.model}</div></div>
          <div style={{ flex: 1, position: "relative", height: 34, background: "var(--soft, #f1f5f9)", borderRadius: 6 }}>
            {t.jobs.map((x: any) => { const h = new Date(x.scheduled_at).getHours() + new Date(x.scheduled_at).getMinutes() / 60; return <div key={x.id} className="click" onClick={() => setOpen(x.no)} title={`${x.no} ${x.name}`}
              style={{ position: "absolute", left: `${((h - 6) / 13) * 100}%`, width: `${(3 / 13) * 100}%`, top: 3, bottom: 3, background: x.status === "CLOSED" ? "#16a34a" : x.status === "SCHEDULED" ? "#0e7c86" : "#f59e0b", color: "#fff", fontSize: 11, borderRadius: 4, padding: "2px 4px", overflow: "hidden", whiteSpace: "nowrap" }}>
              {String(x.scheduled_at).slice(11, 16)} {x.name}</div>; })}</div></div>)}
        <div className="small-note" style={{ display: "flex", justifyContent: "space-between", paddingLeft: 138 }}><span>06:00</span><span>12:30</span><span>19:00</span></div>
        {!b.data.trucks.length && <p className="small-note">No exhauster truck in the fleet register.</p>}</div>
    </div>}
    <div className="card" style={{ padding: 0, marginTop: 12 }}><h3 style={{ margin: 12 }}>Septic tanks and pits due for emptying (11 months)</h3><table><tbody>
      {sep.data?.slice(0, 30).map((s) => <tr key={s.id}><td className="l">{s.owner}</td><td className="l small-note">{s.phone} {s.landmark ?? ""}</td><td className="small-note">emptied {s.last_emptied} · due {s.due_on}</td><td className="small-note">{s.reminded_at ? `reminded ${s.reminded_at}` : "not reminded yet"}</td></tr>)}
      {!sep.data?.length && <tr><td className="l small-note">None due.</td></tr>}</tbody></table></div>
    {nw && <Modal title="Exhauster request" sub="Quoted from the gazetted tariff: loads by tank size, plus the distance band." onClose={() => setNw(null)}><div className="grid g3" style={{ gap: 10 }}>
      <In f={nw} set={setNw} k="name" label="Name" /><In f={nw} set={setNw} k="phone" label="Phone" /><In f={nw} set={setNw} k="acc_no" label="Account (if a customer)" />
      <In f={nw} set={setNw} k="tank_m3" label="Tank size (m³)" type="number" /><In f={nw} set={setNw} k="distance_km" label="Distance (km)" type="number" /><In f={nw} set={setNw} k="landmark" label="Landmark" />
      <label className="check"><input type="checkbox" checked={!!nw.informal} onChange={(e) => setNw({ ...nw, informal: e.target.checked })} /> Informal settlement</label></div>
      {q && <div className="callout info" style={{ marginTop: 8 }}>{q.basis}</div>}
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/ops/exhauster", nw), (r) => `${r.no}: KES ${n0(r.quote)} — quote sent by SMS`, () => { setNw(null); b.reload(); })}>Send the quote</button></Modal>}
    {open && <Modal title={j.data ? `${j.data.no} — ${j.data.name}` : open} sub={j.data ? `${j.data.phone} · ${j.data.landmark ?? ""} · ${j.data.quote_basis}` : ""} onClose={() => { setOpen(null); b.reload(); }}>
      {!j.data ? <Loading /> : <>
        <div className="grid g4" style={{ gap: 8, marginBottom: 10 }}><Stat label="Status" value={<Badge s={j.data.status} />} hint={j.data.channel.toLowerCase()} /><Stat label="Quote" value={`KES ${n0(j.data.quote)}`} hint={j.data.invoice_no ? `invoice ${j.data.invoice_no}` : j.data.payment_ref ?? "not paid"} />
          <Stat label="Truck" value={j.data.reg_no ?? "—"} hint={j.data.driver ? `${j.data.driver} · ${dateTime(j.data.scheduled_at)}` : ""} />
          <Stat label="Discharge" value={j.data.discharge_at ? `${j.data.discharge_m3} m³` : "—"} hint={j.data.discharge_at ? `${j.data.discharge_works} · ${dateTime(j.data.discharge_at)}` : "a trip closes only with a discharge at the plant"} /></div>
        {j.data.status === "QUOTED" && can(me, "add") && <button onClick={() => { const r = prompt("Receipt or M-Pesa reference"); if (r) act(() => post(`/ops/exhauster/${j.data.no}/pay`, { method: "RECEIPT", ref: r }), "Paid: invoice raised", reload); }}>Record the payment</button>}
        {["PAID", "SCHEDULED"].includes(j.data.status) && can(me, "add") && <div className="card"><div className="grid g3" style={{ gap: 8 }}>
          <label>Truck<select value={sch?.vehicle_id ?? ""} onChange={(e) => setSch({ ...sch, vehicle_id: e.target.value })}><option value="">choose…</option>{b.data?.trucks.map((t: any) => <option key={t.id} value={t.id}>{t.reg_no}</option>)}</select></label>
          <label>Driver<select value={sch?.driver ?? ""} onChange={(e) => setSch({ ...sch, driver: e.target.value })}><option value="">choose…</option>{drivers.data?.filter((x) => x.active).map((x) => <option key={x.username} value={x.username}>{x.full_name}</option>)}</select></label>
          <label>When<input type="datetime-local" value={sch?.scheduled_at ?? ""} onChange={(e) => setSch({ ...sch, scheduled_at: e.target.value })} /></label></div>
          <button style={{ marginTop: 8 }} onClick={() => act(() => post(`/ops/exhauster/${j.data.no}/schedule`, sch), "Scheduled: the customer gets an SMS", reload)}>Schedule</button></div>}
        {j.data.status === "DISCHARGED" && can(me, "add") && <button onClick={() => act(() => post(`/ops/exhauster/${j.data.no}/close`, {}), "Closed", reload)}>Close the trip</button>}
        {j.data.pickup_at && <p className="small-note">Pickup {dateTime(j.data.pickup_at)} at {j.data.pickup_lat}, {j.data.pickup_lon} (photo {j.data.pickup_photo}){j.data.discharge_photo ? ` · discharge photo ${j.data.discharge_photo}` : ""}</p>}
      </>}
    </Modal>}
  </>;
}

function Settings() {
  const d = useApi<any>("/ops/settings");
  const [f, setF] = useState<any>(null);
  const act = useAct();
  const s = f ?? d.data;
  if (!s) return <Loading />;
  const labels: Record<string, string> = { log_deadline_hour: "Daily log due by (hour)", link_radius_m: "Link a ticket to an asset within (m)", labour_rate: "Labour cost an hour (KES)", truck_m3: "Exhauster load (m³)",
    slot_hours: "A booking holds the truck (hours)", reminder_months: "Remind owners after (months)", unauthorised_pct: "Unauthorised use (% of input)", meter_error_pct: "Meter under-registration (% of billed metered)", incident_contact: "Quality incidents: contact on the ticket" };
  return <div className="card"><div className="grid g3" style={{ gap: 10 }}>{Object.keys(labels).map((k) => <label key={k}>{labels[k]}<input value={s[k] ?? ""} onChange={(e) => setF({ ...s, [k]: e.target.value })} /></label>)}</div>
    <h3>Distance bands (added to each load)</h3>
    {s.distance_bands.map((bd: any, i: number) => <div key={i} style={{ display: "flex", gap: 8, marginBottom: 4 }}><input placeholder="up to km (blank: beyond)" value={bd.up_to_km ?? ""} onChange={(e) => { const x = [...s.distance_bands]; x[i] = { ...bd, up_to_km: e.target.value === "" ? null : e.target.value }; setF({ ...s, distance_bands: x }); }} />
      <input placeholder="add KES" value={bd.add} onChange={(e) => { const x = [...s.distance_bands]; x[i] = { ...bd, add: e.target.value }; setF({ ...s, distance_bands: x }); }} /></div>)}
    <div className="small-note">The charge per load comes from the tariff in force (exhauster services: other customers / informal settlements).</div>
    <button style={{ marginTop: 10 }} disabled={!f} onClick={() => act(() => put("/ops/settings", f), "Saved", () => { setF(null); d.reload(); })}>Save</button></div>;
}
