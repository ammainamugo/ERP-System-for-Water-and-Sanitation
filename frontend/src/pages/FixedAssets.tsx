/** v4.26: fixed assets — the register the auditors can test from the floor to the books and back. Classes carry the policy
 * (straight line / reducing balance, lives, residuals, first-month convention); assets come in from goods received, journals and
 * finished projects (as components), or the opening register; depreciation runs monthly under two people; revaluation, impairment
 * and disposal are asked for by one person and approved by another; every asset has a QR label, a GIS link if it is network, its
 * maintenance history, and verification counts with GPS and photo. The register ties to the ledger account by account. */
import { lazy, ReactNode, Suspense, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, openTab, post, put } from "../api";
import { useAuth } from "../auth";
import { RecordDocuments } from "../components/Documents";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const MapView = lazy(() => import("../cis/MapView"));
const TONE: Record<string, string> = { DRAFT: "warn", POSTED: "ok", REVERSED: "bad", CANCELLED: "", SUBMITTED: "warn", DONE: "ok", REJECTED: "bad",
  ACTIVE: "ok", DISPOSED: "", WRITTEN_OFF: "bad", OPEN: "warn", CLOSED: "ok", FOUND: "ok", MISSING: "bad", PENDING: "", GOOD: "ok", FAIR: "info", POOR: "warn", UNSERVICEABLE: "bad" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{String(s).toLowerCase().replace(/_/g, " ")}</span>;
const today = () => new Date().toISOString().slice(0, 10);
const Q = (s: string) => window.prompt(s) || null;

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

export default function FixedAssets() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra });
  return <>
    <PageHeader title="Fixed assets" sub="The register, tested from the floor to the books and back: every asset tagged, depreciated by its class's policy, verified on the ground with GPS and photo, and tied to the ledger account by account." />
    <Tabs tabs={[["overview", "Overview"], ["register", "Register"], ["capitalise", "Capitalise"], ["depreciation", "Depreciation"], ["changes", "Revalue · impair · dispose"],
      ["counts", "Verification"], ["map", "Map & GIS"], ["reports", "Reports"], ["classes", "Classes & policies"]]} value={tab} onChange={(t) => go(t)} />
    {tab === "overview" && <Overview go={go} />}
    {tab === "register" && <Register focus={sp.get("a")} />}
    {tab === "capitalise" && <Capitalise />}
    {tab === "depreciation" && <Depreciation />}
    {tab === "changes" && <Changes focus={sp.get("r")} />}
    {tab === "counts" && <Counts />}
    {tab === "map" && <MapGis />}
    {tab === "reports" && <Reports />}
    {tab === "classes" && <Classes />}
  </>;
}

function Overview({ go }: { go: (t: string, e?: Record<string, string>) => void }) {
  const d = useApi<any>("/fixed-assets");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const s = d.data.summary, t = d.data.tie_out;
  const fmax = Math.max(1, ...d.data.forecast.map((f: any) => Number(f.amount)));
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Carrying amount" value={`KES ${n0(s.total.carrying)}`} hint={`${n0(s.total.assets)} assets · cost ${n0(s.total.cost)}`} />
      <Stat label="Register = ledger" value={t.agrees ? "Agrees" : "Differs"} tone={t.agrees ? "ok" : "bad"} hint={Number(t.waiting) ? `KES ${n0(t.waiting)} waiting to be capitalised` : "account by account"} onClick={() => go("reports")} />
      <Stat label="Work in progress" value={`KES ${n0(t.cwip)}`} hint={`${d.data.projects.length} project(s) · ${d.data.waiting} ledger line(s) waiting`} onClick={() => go("capitalise")} />
      <Stat label="Not verified in a year" value={n0(d.data.unverified)} tone={d.data.unverified ? "warn" : "ok"} hint={`${d.data.counts.length} count(s) open · ${d.data.requests} change(s) waiting`} onClick={() => go("counts")} />
    </div>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Category</th><th>Assets</th><th>Cost</th><th>Accumulated</th><th>Carrying</th></tr></thead><tbody>
        {s.categories.map((c: any) => <tr key={c.category} className="click" onClick={() => go("register", { cat: c.category })}><td className="l">{c.category}</td><td>{n0(c.assets)}</td>
          <td>{n0(c.cost)}</td><td>{n0(Number(c.accdep) + Number(c.impairment))}</td><td><b>{n0(c.carrying)}</b></td></tr>)}
        <tr className="total"><td className="l"><b>Total</b></td><td><b>{n0(s.total.assets)}</b></td><td><b>{n0(s.total.cost)}</b></td><td><b>{n0(Number(s.total.accdep) + Number(s.total.impairment))}</b></td><td><b>{n0(s.total.carrying)}</b></td></tr>
      </tbody></table></div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>Depreciation, next 12 months</h3>
        <div style={{ display: "flex", alignItems: "flex-end", gap: 4, height: 120 }}>{d.data.forecast.map((f: any) => <div key={f.month} title={`${f.month.slice(0, 7)}: KES ${n0(f.amount)}`}
          style={{ flex: 1, background: "#0f766e", borderRadius: "4px 4px 0 0", height: `${(Number(f.amount) / fmax) * 100}%`, minHeight: 2 }} />)}</div>
        <div className="small-note" style={{ display: "flex", justifyContent: "space-between" }}><span>{d.data.forecast[0]?.month.slice(0, 7)}</span><span>{d.data.forecast.at(-1)?.month.slice(0, 7)}</span></div>
      </div>
      <div className="card"><h3 style={{ marginTop: 0 }}>Latest runs</h3><table><tbody>{d.data.runs.map((r: any) => <tr key={r.id}><td className="l">{r.period.slice(0, 7)}</td><td className="l mono small-note">{r.run_no}</td><td>{n2(r.total)}</td><td className="l"><Badge s={r.status} /></td></tr>)}</tbody></table>
      </div>
    </div>
  </>;
}

// ------------------------------------------------------------------ register
function Register({ focus }: { focus: string | null }) {
  const [sp] = useSearchParams();
  const [f, setF] = useState({ q: "", class_code: "", location: "", status: "ACTIVE", category: sp.get("cat") ?? "" });
  const d = useApi<any[]>(`/fixed-assets/assets?q=${encodeURIComponent(f.q)}&class_code=${f.class_code}&location=${f.location}&status=${f.status}&category=${encodeURIComponent(f.category)}`, [f]);
  const cls = useApi<any[]>("/fixed-assets/classes");
  const locs = useApi<any[]>("/fixed-assets/locations");
  const [open, setOpen] = useState<string | null>(focus);
  const [sel, setSel] = useState<number[]>([]);
  const rows = d.data ?? [];
  const tot = rows.reduce((s, r) => s + Number(r.carrying), 0);
  return <>
    <div className="card filters"><div className="filter-row">
      <input placeholder="Number, name, serial, order, GIS id" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
      <select value={f.class_code} onChange={(e) => setF({ ...f, class_code: e.target.value })}><option value="">every class</option>{(cls.data ?? []).map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}</select>
      <select value={f.location} onChange={(e) => setF({ ...f, location: e.target.value })}><option value="">every location</option>{(locs.data ?? []).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}</select>
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{[["ACTIVE", "in use"], ["DISPOSED", "disposed"], ["WRITTEN_OFF", "written off"], ["", "all"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      {f.category && <span className="badge info" onClick={() => setF({ ...f, category: "" })}>{f.category} ✕</span>}
      <span style={{ marginLeft: "auto" }} />
      <button className="secondary small" disabled={!sel.length} onClick={() => openTab(`/fixed-assets/labels.pdf?ids=${sel.join(",")}`)}><Icon name="printer" /> QR labels ({sel.length})</button>
      <button className="secondary small" onClick={() => download("/fixed-assets/register.xlsx")}><Icon name="download" /> Excel</button></div></div>
    <div className="card" style={{ padding: 0, overflowX: "auto" }}><table><thead><tr><th><input type="checkbox" checked={!!rows.length && sel.length === rows.length} onChange={(e) => setSel(e.target.checked ? rows.map((r) => r.id) : [])} /></th>
      <th className="l">Asset</th><th className="l">Class</th><th className="l">Where</th><th className="l">In use</th><th>Cost</th><th>Accumulated</th><th>Carrying</th><th className="l">Seen</th></tr></thead><tbody>
      {rows.map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.asset_no)}><td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.includes(r.id)} onChange={(e) => setSel(e.target.checked ? [...sel, r.id] : sel.filter((x) => x !== r.id))} /></td>
        <td className="l"><span className="mono">{r.asset_no}</span> {r.name}<div className="small-note">{r.serial_no ?? ""}{r.parent_no ? ` · part of ${r.parent_no}` : ""}{r.gis_feature_id ? ` · GIS ${r.gis_feature_id}` : ""}</div></td>
        <td className="l small-note">{r.class_name}</td><td className="l small-note">{r.location_name ?? ""}{r.custodian ? ` · ${r.custodian}` : ""}</td>
        <td className="l small-note">{r.in_service_on} · {r.age}</td><td>{n0(r.cost)}</td><td>{n0(Number(r.accdep) + Number(r.impairment))}</td><td><b>{n0(r.carrying)}</b></td>
        <td className="l">{r.condition ? <Badge s={r.condition} /> : null}<div className="small-note">{r.last_seen_at ? r.last_seen_at.slice(0, 10) : "never"}</div></td></tr>)}
      {rows.length > 0 && <tr className="total"><td /><td className="l" colSpan={6}><b>{n0(rows.length)} assets</b></td><td><b>{n0(tot)}</b></td><td /></tr>}
    </tbody></table></div>
    {open && <AssetCard no={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function AssetCard({ no, onClose }: { no: string; onClose: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/fixed-assets/assets/${encodeURIComponent(no)}`, [no]);
  const [tab, setTab] = useState("value");
  const [dlg, setDlg] = useState<string | null>(null);
  if (!d.data) return <Modal title={no} onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const { asset: a, values: v } = d.data;
  const live = a.status === "ACTIVE";
  return <Modal title={`${a.asset_no} · ${a.name}`} onClose={onClose}
    sub={`${a.class_name} · ${a.location_name ?? "no location"}${a.custodian ? ` · ${a.custodian}` : ""}${a.parent_no ? ` · component of ${a.parent_no} ${a.parent_name}` : ""} · ${a.status.toLowerCase().replace("_", " ")}`}>
    <div className="grid g4" style={{ marginBottom: 10 }}>
      <Stat label="Cost" value={n0(v.cost)} hint={`in use ${a.in_service_on} · ${d.data.age}`} />
      <Stat label="Accumulated depreciation" value={n0(Number(v.accdep) + Number(v.impairment))} hint={Number(v.impairment) ? `impairment ${n0(v.impairment)}` : `${a.method === "SL" ? `${Math.round(a.life_months / 12)} years straight line` : a.method === "RB" ? `${a.rate_pct}% reducing` : "not depreciated"}`} />
      <Stat label="Book value" value={n0(v.carrying)} tone="ok" hint={Number(v.reserve) ? `revaluation reserve ${n0(v.reserve)}` : ""} />
      <Stat label="Maintenance" value={n0(d.data.maintenance_cost)} hint={`${d.data.maintenance.length} job(s)`} />
    </div>
    <div className="filter-row" style={{ marginBottom: 8 }}>
      <button className="secondary small" onClick={() => openTab(`/fixed-assets/labels.pdf?ids=${a.id}`)}><Icon name="printer" /> QR label</button>
      {live && can("fixed_assets", "add") && <><button className="secondary small" onClick={() => setDlg("transfer")}>Transfer</button>
        <button className="secondary small" onClick={() => setDlg("maint")}>Maintenance</button>
        {!a.is_group && <><button className="ghost small" onClick={() => setDlg("REVALUE")}>Revalue</button><button className="ghost small" onClick={() => setDlg("IMPAIR")}>Impair</button></>}
        <button className="ghost small" onClick={() => setDlg("DISPOSE")}>Dispose</button>
        {a.network && <button className="ghost small" onClick={() => { const l = Q("GIS layer"); const id = l && Q("Feature id"); if (l && id) act(() => post(`/fixed-assets/assets/${a.asset_no}/gis`, { layer: l, feature_id: id }), "Linked to GIS", d.reload); }}>Link GIS</button>}</>}
      {a.latitude && <a className="small-note" href={`https://www.google.com/maps?q=${a.latitude},${a.longitude}`} target="_blank" rel="noreferrer">On the map</a>}
    </div>
    <Tabs tabs={[["value", "History"], ["parts", `Components (${d.data.components.length})`], ["maint", "Maintenance"], ["seen", "Verified"], ["details", "Details"], ["docs", "Documents"]]} value={tab} onChange={setTab} />
    {tab === "value" && <table><thead><tr><th className="l">Date</th><th className="l">What</th><th>Cost</th><th>Depreciation</th><th>Impairment</th><th>Reserve</th><th className="l" /></tr></thead><tbody>
      {d.data.events.map((e: any) => <tr key={e.id} className={e.status === "REVERSED" ? "muted" : ""}><td className="l">{e.event_date}</td><td className="l">{e.kind.toLowerCase().replace("_", " ")}{e.asset_no !== a.asset_no ? ` · ${e.asset_no}` : ""}
        <div className="small-note">{e.detail ? Object.entries(e.detail).filter(([, x]) => x !== null && typeof x !== "object").map(([k, x]) => `${k.replace(/_/g, " ")}: ${x}`).join(" · ") : ""}</div></td>
        <td>{Number(e.cost) ? n2(e.cost) : ""}</td><td>{Number(e.accdep) ? n2(e.accdep) : ""}</td><td>{Number(e.impairment) ? n2(e.impairment) : ""}</td><td>{Number(e.reserve) ? n2(e.reserve) : ""}</td>
        <td className="l small-note">{e.status === "REVERSED" ? "reversed" : e.posting_id ? `posting ${e.posting_id}` : ""}</td></tr>)}</tbody></table>}
    {tab === "parts" && <table><tbody>{d.data.components.map((c: any) => <tr key={c.id}><td className="l mono">{c.asset_no}</td><td className="l">{c.name}</td><td className="l small-note">{c.class_code}</td><td>{n0(c.cost)}</td><td><b>{n0(c.carrying)}</b></td><td className="l"><Badge s={c.status} /></td></tr>)}
      {!d.data.components.length && <tr><td className="muted">A single asset (no components).</td></tr>}</tbody></table>}
    {tab === "maint" && <table><tbody>{d.data.maintenance.map((m: any) => <tr key={m.id}><td className="l">{m.done_on}</td><td className="l">{m.kind.toLowerCase()}</td><td className="l">{m.description}<div className="small-note">{m.ref ?? ""} {m.source !== "MANUAL" ? `· ${m.source.toLowerCase()}` : ""}</div></td><td>{n2(m.cost)}</td><td className="small-note">{m.downtime_hours ? `${m.downtime_hours} h down` : ""}</td></tr>)}
      {!d.data.maintenance.length && <tr><td className="muted">No maintenance recorded.</td></tr>}</tbody></table>}
    {tab === "seen" && <table><tbody>{d.data.verifications.map((s: any) => <tr key={s.id}><td className="l">{dateTime(s.scanned_at)}</td><td className="l">{s.count_no} {s.count_name}</td><td className="l"><Badge s={s.condition} /></td>
      <td className="small-note">{s.distance_m != null ? `${n0(s.distance_m)} m from the register's position` : "position recorded"} · ±{n0(s.gps_accuracy)} m · {s.scanned_by}</td></tr>)}
      {!d.data.verifications.length && <tr><td className="muted">Never verified in a count.</td></tr>}</tbody></table>}
    {tab === "details" && <Details a={a} gis={d.data.gis} onSaved={d.reload} />}
    {tab === "docs" && <RecordDocuments kind="FA_ASSET" refNo={a.asset_no} defaultType="FA_DOC" title="Title deed, logbook, valuation report, board of survey, photos" compact />}
    {dlg === "transfer" && <Transfer a={a} onClose={() => setDlg(null)} onDone={() => { setDlg(null); d.reload(); }} />}
    {dlg === "maint" && <Maint a={a} onClose={() => setDlg(null)} onDone={() => { setDlg(null); d.reload(); }} />}
    {dlg && ["REVALUE", "IMPAIR", "DISPOSE"].includes(dlg) && <ChangeAsk kind={dlg} a={a} onClose={() => setDlg(null)} onDone={() => { setDlg(null); d.reload(); }} />}
  </Modal>;
}

function Details({ a, gis, onSaved }: { a: any; gis: any; onSaved: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>({ name: a.name, serial_no: a.serial_no ?? "", make_model: a.make_model ?? "", supplier: a.supplier ?? "", description: a.description ?? "" });
  const t = (k: string, l: string) => <label className="f">{l}<input value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  return <>
    <div className="filter-row">{t("name", "Name")}{t("serial_no", "Serial")}{t("make_model", "Make / model")}{t("supplier", "Supplier")}</div>
    <label className="f">Description<input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
    <button className="small" onClick={() => act(() => put(`/fixed-assets/assets/${a.asset_no}`, f), "Saved", onSaved)}>Save</button>
    <table style={{ marginTop: 10 }}><tbody>
      {[["Acquired", a.acquired_on], ["In service", a.in_service_on], ["From", `${a.source?.toLowerCase() ?? ""} ${a.source_ref ?? ""}`], ["Policy", `${a.method} ${a.life_months ? `${a.life_months} months` : ""} ${a.rate_pct ? `${a.rate_pct}%` : ""} · residual ${n2(a.residual)} · ${a.convention?.toLowerCase().replace("_", " ")}`],
        ["Cost centre", [a.department, a.scheme, a.zone, a.project, a.fund].filter(Boolean).join(" · ")], ["Accounts", `${a.cost_account} / ${a.accdep_account} / ${a.expense_account}`],
        ["Position", a.latitude ? `${Number(a.latitude).toFixed(6)}, ${Number(a.longitude).toFixed(6)}` : "not recorded (the first verification records it)"],
        ["GIS", a.gis_feature_id ? `${a.gis_layer} / ${a.gis_feature_id}${gis ? ` · ${gis.geometry}${gis.length_m ? ` · ${n0(gis.length_m)} m` : ""}` : " (not in the imported layer)"}` : a.network ? "not linked" : "—"],
        ["Last seen", a.last_seen_at ? `${dateTime(a.last_seen_at)} by ${a.last_seen_by}` : "never"]].map(([k, v]) => <tr key={k}><td className="l small-note">{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
  </>;
}

function Transfer({ a, onClose, onDone }: { a: any; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const locs = useApi<any[]>("/fixed-assets/locations");
  const [f, setF] = useState<any>({ location_code: a.location_code ?? "", custodian: a.custodian ?? "", department: a.department ?? "", scheme: a.scheme ?? "", zone: a.zone ?? "" });
  return <Modal title={`Transfer ${a.asset_no}`} sub="Its components move with it; depreciation follows the new cost centre from the next run" onClose={onClose}>
    <div className="filter-row"><label className="f">Location<select value={f.location_code} onChange={(e) => setF({ ...f, location_code: e.target.value })}><option value="">—</option>{(locs.data ?? []).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}</select></label>
      {["custodian", "department", "scheme", "zone"].map((k) => <label key={k} className="f">{k}<input value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>)}</div>
    <label className="f">Note<input value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
    <button onClick={() => act(() => post(`/fixed-assets/assets/${a.asset_no}/transfer`, f), "Transferred", onDone)}>Transfer</button></Modal>;
}

function Maint({ a, onClose, onDone }: { a: any; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>({ kind: "CORRECTIVE", done_on: today() });
  return <Modal title={`Maintenance on ${a.asset_no}`} onClose={onClose}>
    <div className="filter-row"><label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{["PREVENTIVE", "CORRECTIVE", "INSPECTION", "BREAKDOWN", "OVERHAUL"].map((k) => <option key={k}>{k}</option>)}</select></label>
      <label className="f">Done on<input type="date" value={f.done_on} onChange={(e) => setF({ ...f, done_on: e.target.value })} /></label>
      <label className="f">Cost<input type="number" value={f.cost ?? ""} onChange={(e) => setF({ ...f, cost: e.target.value })} /></label>
      <label className="f">Down (hours)<input type="number" value={f.downtime_hours ?? ""} onChange={(e) => setF({ ...f, downtime_hours: e.target.value })} /></label>
      <label className="f">Work order / job card<input value={f.ref ?? ""} onChange={(e) => setF({ ...f, ref: e.target.value })} /></label></div>
    <label className="f">What was done<input value={f.description ?? ""} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
    <button onClick={() => act(() => post(`/fixed-assets/assets/${a.asset_no}/maintenance`, f), "Recorded", onDone)}>Record</button></Modal>;
}

function ChangeAsk({ kind, a, onClose, onDone }: { kind: string; a: any; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const d = useApi<any>("/fixed-assets");
  const accs = useApi<any[]>("/cash/accounts");
  const [f, setF] = useState<any>({ on: today(), how: "SALE" });
  const [pv, setPv] = useState<any>(null);
  const body = { ...f, kind, asset: a.asset_no };
  const title = { REVALUE: "Revalue", IMPAIR: "Impair", DISPOSE: "Dispose of" }[kind];
  return <Modal title={`${title} ${a.asset_no}`} sub="Asked by you, approved by another person; nothing is posted until then" onClose={onClose}>
    <div className="filter-row"><label className="f">Date<input type="date" value={f.on} onChange={(e) => setF({ ...f, on: e.target.value })} /></label>
      {kind === "REVALUE" && <><label className="f">Fair value<input type="number" value={f.fair_value ?? ""} onChange={(e) => setF({ ...f, fair_value: e.target.value })} /></label>
        <label className="f" style={{ flex: 1 }}>Valuer and report<input value={f.valuer ?? ""} onChange={(e) => setF({ ...f, valuer: e.target.value })} /></label>
        <label className="f">Remaining life (months)<input type="number" value={f.remaining_life_months ?? ""} onChange={(e) => setF({ ...f, remaining_life_months: e.target.value })} /></label></>}
      {kind === "IMPAIR" && <><label className="f">Recoverable amount<input type="number" value={f.recoverable ?? ""} onChange={(e) => setF({ ...f, recoverable: e.target.value })} /></label>
        <label className="f" style={{ flex: 1 }}>Indication of impairment<input value={f.reason ?? ""} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label></>}
      {kind === "DISPOSE" && <><label className="f">How<select value={f.how} onChange={(e) => setF({ ...f, how: e.target.value })}>{Object.entries(d.data?.disposals ?? {}).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">Proceeds<input type="number" value={f.proceeds ?? ""} onChange={(e) => setF({ ...f, proceeds: e.target.value })} /></label>
        {Number(f.proceeds) > 0 && <><label className="f">Banked in<select value={f.cash_account ?? ""} onChange={(e) => setF({ ...f, cash_account: Number(e.target.value) })}><option value="">choose…</option>{(accs.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}</select></label>
          <label className="f">Buyer<input value={f.buyer ?? ""} onChange={(e) => setF({ ...f, buyer: e.target.value })} /></label></>}
        <label className="f" style={{ flex: 1 }}>Reason and board of survey ref.<input value={f.reason ?? ""} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label></>}</div>
    <div className="filter-row"><button className="secondary" onClick={() => act(() => post("/fixed-assets/changes/preview", body), undefined, setPv)}>What would it do?</button>
      <button onClick={() => act(() => post("/fixed-assets/changes", body), (r) => `${r.req_no} sent for approval`, onDone)}>Ask for approval</button></div>
    {pv && <table style={{ marginTop: 8 }}><tbody>{Object.entries(pv).filter(([, x]) => typeof x !== "object").map(([k, x]: any) => <tr key={k}><td className="l small-note">{k.replace(/_/g, " ")}</td><td>{n2(x)}</td></tr>)}</tbody></table>}
  </Modal>;
}

// ------------------------------------------------------------------ capitalise
function Capitalise() {
  const { can } = useAuth();
  const w = useApi<any[]>("/fixed-assets/waiting");
  const pr = useApi<any[]>("/fixed-assets/projects");
  const [form, setForm] = useState<any | null>(null);
  const [sel, setSel] = useState<string[]>([]);
  const lines = (w.data ?? []);
  const chosen = lines.filter((l) => sel.includes(`${l.posting_id}/${l.line}`));
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><div className="drill-bar"><b>Waiting to be capitalised</b><span className="small-note" style={{ marginLeft: 8 }}>debits other modules put on asset accounts — goods received, journals</span>
      <span style={{ marginLeft: "auto" }} />{can("fixed_assets", "add") && <button className="small" disabled={!chosen.length} onClick={() => setForm({ lines: chosen.map((l) => ({ posting_id: l.posting_id, line: l.line })), total: chosen.reduce((s, l) => s + Number(l.amount), 0), class_code: chosen[0]?.classes[0], name: chosen[0]?.memo ?? "" })}>Capitalise {chosen.length || ""}</button>}</div>
      <table><tbody>{lines.map((l) => { const k = `${l.posting_id}/${l.line}`; return <tr key={k}><td><input type="checkbox" checked={sel.includes(k)} onChange={(e) => setSel(e.target.checked ? [...sel, k] : sel.filter((x) => x !== k))} /></td>
        <td className="l">{l.posting_date}</td><td className="l mono small-note">{l.source} {l.source_id}</td><td className="l">{l.memo ?? l.description}</td><td className="l small-note">{l.account_no} → {l.classes.join(", ")}</td><td><b>{n2(l.amount)}</b></td></tr>; })}
        {!lines.length && <tr><td className="muted">Nothing waiting.</td></tr>}</tbody></table></div>
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Capital work in progress</b><span className="small-note" style={{ marginLeft: 8 }}>by project; capitalise a finished work into its components</span></div>
      <table><tbody>{(pr.data ?? []).map((p) => <tr key={p.project}><td className="l mono">{p.project || "(no project)"}</td><td className="l">{p.name}</td><td><b>{n2(p.balance)}</b></td><td className="small-note">{p.assets} asset(s) so far</td>
        <td>{can("fixed_assets", "add") && <button className="small" onClick={() => setForm({ project: p.project, total: Number(p.balance), amount: Number(p.balance), name: p.name || `Project ${p.project}`, components: [{ name: "Civil works", class_code: "BUILDINGS", amount: "" }] })}>Capitalise</button>}</td></tr>)}
        {!(pr.data ?? []).length && <tr><td className="muted">No work in progress.</td></tr>}</tbody></table></div>
    {form && <CapForm init={form} onClose={() => setForm(null)} onDone={() => { setForm(null); setSel([]); w.reload(); pr.reload(); }} />}
  </>;
}

function CapForm({ init, onClose, onDone }: { init: any; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const cls = useApi<any[]>("/fixed-assets/classes");
  const locs = useApi<any[]>("/fixed-assets/locations");
  const [f, setF] = useState<any>({ quantity: 1, in_service_on: today(), ...init });
  const comps: any[] = f.components ?? [];
  const sumC = comps.reduce((s, c) => s + Number(c.amount || 0), 0);
  const total = Number(f.project !== undefined ? f.amount : f.total);
  const upd = (i: number, k: string, v: any) => setF({ ...f, components: comps.map((c, j) => (j === i ? { ...c, [k]: v } : c)) });
  return <Modal title={`Capitalise KES ${n2(total)}`} sub={f.project !== undefined ? `From project ${f.project || "(none)"} work in progress` : `${f.lines.length} ledger line(s)`} onClose={onClose}>
    <div className="filter-row"><label className="f" style={{ flex: 1 }}>Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
      {f.project !== undefined && <label className="f">Amount<input type="number" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>}
      <label className="f">In use from<input type="date" value={f.in_service_on} onChange={(e) => setF({ ...f, in_service_on: e.target.value })} /></label>
      <label className="f">Location<select value={f.location_code ?? ""} onChange={(e) => setF({ ...f, location_code: e.target.value })}><option value="">—</option>{(locs.data ?? []).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}</select></label>
      <label className="f">Custodian<input value={f.custodian ?? ""} onChange={(e) => setF({ ...f, custodian: e.target.value })} /></label></div>
    <label className="check"><input type="checkbox" checked={!!f.components} onChange={(e) => setF({ ...f, components: e.target.checked ? [{ name: "", class_code: f.class_code, amount: "" }] : undefined })} /> a large work: split into components, each with its own class and life</label>
    {!f.components ? <div className="filter-row"><label className="f">Class<select value={f.class_code ?? ""} onChange={(e) => setF({ ...f, class_code: e.target.value })}>{(cls.data ?? []).filter((c) => c.active).map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}</select></label>
      <label className="f">Quantity<input type="number" value={f.quantity} onChange={(e) => setF({ ...f, quantity: e.target.value })} style={{ width: 80 }} /></label>
      <label className="f" style={{ flex: 1 }}>Serial numbers (comma)<input value={(f.serial_nos ?? []).join(",")} onChange={(e) => setF({ ...f, serial_nos: e.target.value.split(",").map((x) => x.trim()) })} /></label></div>
      : <table><tbody>{comps.map((c, i) => <tr key={i}><td className="l"><input placeholder="Component" value={c.name} onChange={(e) => upd(i, "name", e.target.value)} /></td>
          <td className="l"><select value={c.class_code ?? ""} onChange={(e) => upd(i, "class_code", e.target.value)}>{(cls.data ?? []).filter((x) => x.active).map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></td>
          <td><input type="number" placeholder="Amount" value={c.amount} onChange={(e) => upd(i, "amount", e.target.value)} style={{ width: 130 }} /></td>
          <td><input type="number" placeholder="Life (months)" value={c.life_months ?? ""} onChange={(e) => upd(i, "life_months", e.target.value)} style={{ width: 110 }} /></td>
          <td><button className="ghost small" onClick={() => setF({ ...f, components: comps.filter((_, j) => j !== i) })}><Icon name="x" /></button></td></tr>)}
        <tr><td className="l"><button className="ghost small" onClick={() => setF({ ...f, components: [...comps, { name: "", class_code: "PUMPS", amount: "" }] })}><Icon name="plus" /> Component</button></td><td />
          <td className={Math.abs(sumC - total) > 0.005 ? "neg" : ""}><b>{n2(sumC)}</b></td><td className="small-note">of {n2(total)}</td><td /></tr></tbody></table>}
    <label className="check"><input type="checkbox" checked={!!f.below_threshold_ok} onChange={(e) => setF({ ...f, below_threshold_ok: e.target.checked })} /> capitalise even if below the class threshold</label>
    <button style={{ marginTop: 8 }} onClick={() => act(() => post("/fixed-assets/capitalise", { ...f, total: undefined }), (r) => `${r.assets.length} asset(s): ${r.assets.map((x: any) => x.asset_no).join(", ")}`, onDone)}>Capitalise</button>
  </Modal>;
}

// ------------------------------------------------------------------ depreciation
function Depreciation() {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>("/fixed-assets/depreciation");
  const [open, setOpen] = useState<number | null>(null);
  const runs = d.data?.runs ?? [];
  const last = runs.find((r: any) => r.status === "POSTED");
  const next = last ? (() => { const x = new Date(last.period); x.setMonth(x.getMonth() + 1); return x.toISOString().slice(0, 7); })() : today().slice(0, 7);
  const [period, setPeriod] = useState<string>("");
  return <>
    <div className="card filters"><div className="filter-row"><input type="month" value={period || next} onChange={(e) => setPeriod(e.target.value)} />
      {can("fixed_assets", "add") && <button onClick={() => act(() => post("/fixed-assets/depreciation", { period: `${period || next}-01` }), (r) => `${r.run_no}: KES ${n2(r.total)} on ${r.assets} assets — another person posts it`, (r) => { d.reload(); setOpen(r.id); })}>Prepare the run</button>}
      <span className="small-note">One run a month, in order. Each class's policy and first-month convention; assets capitalised late are caught up. Prepared by one person, posted by another.</span></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Month</th><th className="l">Run</th><th>Assets</th><th>Depreciation</th><th className="l">State</th><th className="l">By</th></tr></thead><tbody>
      {runs.map((r: any) => <tr key={r.id} className="click" onClick={() => setOpen(r.id)}><td className="l">{r.period.slice(0, 7)}</td><td className="l mono">{r.run_no}</td><td>{n0(r.assets)}</td><td><b>{n2(r.total)}</b></td>
        <td className="l"><Badge s={r.status} /></td><td className="l small-note">{r.created_by}{r.decided_by ? ` → ${r.decided_by}` : ""}</td></tr>)}</tbody></table></div>
    {open && <RunView id={open} me={me?.username ?? ""} onClose={() => setOpen(null)} onChange={d.reload} />}
  </>;
}

function RunView({ id, me, onClose, onChange }: { id: number; me: string; onClose: () => void; onChange: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/fixed-assets/depreciation/${id}`, [id]);
  if (!d.data) return <Modal title="Run" onClose={onClose}><Loading /></Modal>;
  const r = d.data;
  const done = () => { d.reload(); onChange(); };
  return <Modal title={`${r.run_no}: ${r.period.slice(0, 7)}`} sub={`KES ${n2(r.total)} on ${r.assets} assets · ${r.status.toLowerCase()} · prepared by ${r.created_by}`} onClose={onClose}>
    <div className="filter-row">
      {r.status === "DRAFT" && can("fixed_assets", "approve") && r.created_by.toLowerCase() !== me.toLowerCase() && <button onClick={() => act(() => post(`/fixed-assets/depreciation/${id}/approve`, {}), "Posted to the ledger", done)}>Approve and post</button>}
      {r.status === "DRAFT" && <button className="ghost" onClick={() => act(() => post(`/fixed-assets/depreciation/${id}/cancel`), "Cancelled", done)}>Cancel</button>}
      {r.status === "POSTED" && can("fixed_assets", "approve") && <button className="ghost" onClick={() => { const x = Q("Why reverse the run?"); if (x) act(() => post(`/fixed-assets/depreciation/${id}/reverse`, { reason: x }), "Reversed", done); }}>Reverse</button>}</div>
    <div className="grid g2" style={{ margin: "8px 0" }}>{[["By class", r.by_class], ["By department", r.by_department]].map(([t, rows]: any) => <div key={t}><h3>{t}</h3><table><tbody>{rows.map((x: any) => <tr key={x.key}><td className="l">{x.key}</td><td>{n2(x.amount)}</td></tr>)}</tbody></table></div>)}</div>
    <h3>Asset by asset</h3><table><tbody>{(r.lines ?? []).slice(0, 300).map((x: any) => <tr key={x.asset_id}><td className="l mono">{x.asset_no}</td><td className="l">{x.name}</td><td className="l small-note">{x.class_code}{x.department ? ` · ${x.department}` : ""}</td>
      <td className="small-note">{Number(x.months).toFixed(2)} mo{x.catch_up ? ` (${x.catch_up} caught up)` : ""}</td><td>{n2(x.amount)}</td></tr>)}</tbody></table>
  </Modal>;
}

// ------------------------------------------------------------------ changes waiting
function Changes({ focus }: { focus: string | null }) {
  const { can, me } = useAuth();
  const act = useAct();
  const [status, setStatus] = useState("SUBMITTED");
  const d = useApi<any[]>(`/fixed-assets/changes?status=${status}`, [status]);
  return <>
    <div className="card filters"><select value={status} onChange={(e) => setStatus(e.target.value)}>{[["SUBMITTED", "waiting"], ["DONE", "done"], ["REJECTED", "rejected"], ["", "all"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <span className="small-note" style={{ marginLeft: 8 }}>Ask from the asset's card (Register). Revaluations go to the reserve, impairments against it first; disposals clear cost and depreciation and post the gain or loss.</span></div>
    <div className="card" style={{ padding: 0 }}><table><tbody>{(d.data ?? []).map((r) => { const p = r.body.preview ?? {};
      return <tr key={r.id} style={focus === r.req_no ? { background: "#fff8e1" } : undefined}><td className="l mono">{r.req_no}<div className="small-note">{r.created_by} · {r.created_at.slice(0, 10)}</div></td>
        <td className="l">{r.kind.toLowerCase()} <span className="mono">{r.asset_no}</span> {r.asset_name}<div className="small-note">{r.body.valuer ?? r.body.reason ?? ""}{r.body.how ? ` · ${r.body.how.toLowerCase()}` : ""} · dated {r.body.on}</div></td>
        <td className="small-note l">{Object.entries(p).filter(([, x]) => typeof x !== "object").slice(0, 6).map(([k, x]: any) => `${k.replace(/_/g, " ")} ${n0(x)}`).join(" · ")}</td>
        <td className="l"><Badge s={r.status} /></td>
        <td style={{ whiteSpace: "nowrap" }}>{r.status === "SUBMITTED" && can("fixed_assets", "approve") && r.created_by.toLowerCase() !== (me?.username ?? "").toLowerCase() && <>
          <button className="small" onClick={() => act(() => post(`/fixed-assets/changes/${r.id}/approve`, {}), "Approved and posted", d.reload)}>Approve</button>
          <button className="ghost small" onClick={() => { const x = Q("Why reject?"); if (x) act(() => post(`/fixed-assets/changes/${r.id}/reject`, { note: x }), "Rejected", d.reload); }}>Reject</button></>}</td></tr>; })}
      {d.data && !d.data.length && <tr><td className="muted">Nothing here.</td></tr>}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ verification counts
function Counts() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any[]>("/fixed-assets/counts");
  const locs = useApi<any[]>("/fixed-assets/locations");
  const cls = useApi<any[]>("/fixed-assets/classes");
  const [f, setF] = useState<any>({});
  const [open, setOpen] = useState<number | null>(null);
  return <>
    {can("fixed_assets", "add") && <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>Open a verification count</h3><div className="filter-row">
      <label className="f">Location<select value={f.location_code ?? ""} onChange={(e) => setF({ ...f, location_code: e.target.value })}><option value="">any</option>{(locs.data ?? []).map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}</select></label>
      <label className="f">Class<select value={f.class_code ?? ""} onChange={(e) => setF({ ...f, class_code: e.target.value })}><option value="">any</option>{(cls.data ?? []).map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}</select></label>
      <label className="f">Department<input value={f.department ?? ""} onChange={(e) => setF({ ...f, department: e.target.value })} /></label>
      <label className="f" style={{ flex: 1 }}>Name<input value={f.name ?? ""} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Year-end count, Kabati station" /></label>
      <button onClick={() => act(() => post("/fixed-assets/counts", f), (r) => `${r.count_no}: ${r.expected} assets to find`, () => { setF({}); d.reload(); })}>Open</button></div>
      <p className="small-note">Staff scan each asset's QR label with the staff app (Assets → Scan): GPS position and a photo are required, and they note its condition. What is not found by the close is reported missing.</p></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Count</th><th>Expected</th><th>Found</th><th>Not expected</th><th>Missing</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((c) => <tr key={c.id} className="click" onClick={() => setOpen(c.id)}><td className="l"><span className="mono">{c.count_no}</span> {c.name}<div className="small-note">{c.opened_by} · {c.opened_at.slice(0, 10)}</div></td>
        <td>{c.expected}</td><td>{c.found}</td><td>{c.unexpected || ""}</td><td className={c.missing ? "neg" : ""}>{c.missing || ""}</td><td className="l"><Badge s={c.status} /></td></tr>)}</tbody></table></div>
    {open && <CountView id={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function CountView({ id, onClose }: { id: number; onClose: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/fixed-assets/counts/${id}`, [id]);
  if (!d.data) return <Modal title="Count" onClose={onClose}><Loading /></Modal>;
  const c = d.data;
  const pct = c.expected ? Math.round((c.lines.filter((x: any) => x.expected && x.result === "FOUND").length / c.expected) * 100) : 0;
  return <Modal title={`${c.count_no}: ${c.name}`} sub={`${c.status.toLowerCase()} · ${pct}% of ${c.expected} found · tolerance ${c.tolerance_m} m`} onClose={onClose}>
    <div className="grid g4" style={{ marginBottom: 8 }}><Stat label="Found" value={c.found} tone="ok" /><Stat label="Still to find" value={c.pending} /><Stat label="Missing" value={c.missing} tone={c.missing ? "bad" : undefined} />
      <Stat label="Far from the register" value={c.far} tone={c.far ? "warn" : undefined} hint={c.unexpected ? `${c.unexpected} found that were not expected` : ""} /></div>
    {c.status === "OPEN" && can("fixed_assets", "edit") && <button className="secondary" onClick={() => { if (confirm(`Close the count? ${c.pending} not found will be reported missing.`)) act(() => post(`/fixed-assets/counts/${id}/close`), "Closed", d.reload); }}>Close the count</button>}
    <table style={{ marginTop: 8 }}><tbody>{c.lines.map((x: any) => <tr key={x.id}><td className="l mono">{x.asset_no}</td><td className="l">{x.name}<div className="small-note">{x.class_code} · {x.location_code ?? ""}</div></td>
      <td className="l"><Badge s={x.result} />{!x.expected && <span className="badge warn">not expected here</span>}</td><td className="l">{x.condition && <Badge s={x.condition} />}</td>
      <td className="small-note">{x.scanned_by ? `${x.scanned_by} ${dateTime(x.scanned_at)}` : ""}{x.distance_m != null ? ` · ${n0(x.distance_m)} m away` : ""}{x.far ? " ⚠" : ""}</td>
      <td>{x.photo && <a className="small-note" href={`/api/dms/documents/${x.photo}/file`} target="_blank" rel="noreferrer">photo</a>}</td></tr>)}</tbody></table>
  </Modal>;
}

// ------------------------------------------------------------------ map and GIS
const CAT_COLOR: Record<string, string> = { "Water and sewer network": "#2563eb", "Plant and machinery": "#d97706", "Land and buildings": "#7c3aed", "Customer meters": "#0f766e", "Motor vehicles": "#dc2626" };
function MapGis() {
  const { can } = useAuth();
  const act = useAct();
  const pts = useApi<any[]>("/fixed-assets/map");
  const g = useApi<any>("/fixed-assets/gis");
  const [file, setFile] = useState<File | null>(null);
  const [f, setF] = useState({ layer: "", id_field: "" });
  const points = (pts.data ?? []).map((p) => ({ a: p.asset_no, n: p.name, y: Number(p.latitude), x: Number(p.longitude), s: p.category, v: p }));
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><Suspense fallback={<Loading />}>
      <MapView points={points} height={460} color={(p) => CAT_COLOR[p.s ?? ""] ?? "#64748b"}
        popup={(p) => `<b>${p.a}</b> ${p.n}<br>${p.s}<br>Book value KES ${n0(p.v.carrying)}${p.v.gis_feature_id ? `<br>GIS ${p.v.gis_feature_id}` : ""}`} /></Suspense>
      <div className="small-note" style={{ padding: 8 }}>{Object.entries(CAT_COLOR).map(([k, c]) => <span key={k} style={{ marginRight: 12 }}><span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: c, marginRight: 4 }} />{k}</span>)}{points.length} assets with a position</div></div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>GIS layers</h3>
        <table><tbody>{(g.data?.layers ?? []).map((l: any) => <tr key={l.layer}><td className="l">{l.layer}</td><td>{n0(l.features)} features</td><td>{n0(l.linked)} linked</td><td className="small-note">{Number(l.length_m) ? `${n0(Number(l.length_m) / 1000)} km` : ""}</td></tr>)}</tbody></table>
        {can("fixed_assets", "add") && <div className="filter-row" style={{ marginTop: 8 }}><input type="file" accept=".geojson,.json" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <input placeholder="Layer (pipes, pumps …)" value={f.layer} onChange={(e) => setF({ ...f, layer: e.target.value })} /><input placeholder="Id attribute" value={f.id_field} onChange={(e) => setF({ ...f, id_field: e.target.value })} />
          <button disabled={!file} onClick={() => { const fd = new FormData(); fd.append("file", file!); fd.append("layer", f.layer); fd.append("id_field", f.id_field);
            act(() => post("/fixed-assets/gis/import", fd), (r) => `${r.features} features; ${r.positioned} asset(s) positioned`, () => { g.reload(); pts.reload(); }); }}>Import GeoJSON</button></div>}</div>
      <div className="card"><h3 style={{ marginTop: 0 }}>Two registers compared</h3>
        <p className="small-note">Network assets without a GIS feature, and GIS features with no asset: each needs linking (from the asset's card) or explaining.</p>
        <b>{g.data?.assets_without_feature.length ?? 0}</b> network asset(s) without a feature · <b>{g.data?.features_without_asset.length ?? 0}</b> feature(s) without an asset
        <table><tbody>{(g.data?.assets_without_feature ?? []).slice(0, 12).map((a: any) => <tr key={a.asset_no}><td className="l mono">{a.asset_no}</td><td className="l">{a.name}</td><td className="l small-note">{a.gis_feature_id ? `${a.gis_layer}/${a.gis_feature_id} not in the layer` : "not linked"}</td></tr>)}</tbody></table></div>
    </div>
  </>;
}

// ------------------------------------------------------------------ reports
function Reports() {
  const fy0 = (() => { const d0 = new Date(); return `${d0.getMonth() < 6 ? d0.getFullYear() - 1 : d0.getFullYear()}-07-01`; })();
  const [r, setR] = useState({ from: fy0, to: today(), as_at: today() });
  const m = useApi<any>(`/fixed-assets/reports/movement?date_from=${r.from}&date_to=${r.to}`, [r.from, r.to]);
  const t = useApi<any>(`/fixed-assets/reports/tie-out?as_at=${r.as_at}`, [r.as_at]);
  const [file, setFile] = useState<File | null>(null);
  const [takeOn, setTakeOn] = useState<any>(null);
  const [tod, setTod] = useState(today());
  const act = useAct();
  const { can } = useAuth();
  const K = m.data?.keys ?? [];
  const send = (commit: boolean) => { const fd = new FormData(); fd.append("file", file!); fd.append("as_at", tod); fd.append("commit", String(commit));
    act(() => post("/fixed-assets/take-on", fd), commit ? (x) => `${x.ok} assets loaded (${x.reference})` : undefined, setTakeOn); };
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12, overflowX: "auto" }}><div className="drill-bar"><b>Property, plant and equipment: movement</b>
      <input type="date" value={r.from} onChange={(e) => setR({ ...r, from: e.target.value })} style={{ marginLeft: 8 }} /> to <input type="date" value={r.to} onChange={(e) => setR({ ...r, to: e.target.value })} />
      <button className="secondary small" style={{ marginLeft: "auto" }} onClick={() => download(`/fixed-assets/register.xlsx?as_at=${r.to}`)}><Icon name="download" /> Register and note (Excel)</button></div>
      <table><thead><tr><th className="l">Category</th><th className="l" />{K.map((k: string) => <th key={k}>{k}</th>)}</tr></thead><tbody>
        {m.data && [...m.data.categories, { ...m.data.total, category: "Total" }].map((c: any) => ["cost", "accumulated"].map((line) => <tr key={c.category + line} className={c.category === "Total" ? "total" : ""}>
          <td className="l">{line === "cost" ? <b>{c.category}</b> : ""}</td><td className="l small-note">{line === "cost" ? "cost" : "depreciation"}</td>
          {K.map((k: string) => <td key={k}>{Number(c[line][k]) ? n0(c[line][k]) : "–"}</td>)}</tr>))}</tbody></table></div>
    <div className="card" style={{ padding: 0, marginBottom: 12, overflowX: "auto" }}><div className="drill-bar"><b>Register = ledger</b><input type="date" value={r.as_at} onChange={(e) => setR({ ...r, as_at: e.target.value })} style={{ marginLeft: 8 }} />
      {t.data && <span className={`badge ${t.data.agrees ? "ok" : "bad"}`} style={{ marginLeft: 8 }}>{t.data.agrees ? "agrees" : "differs"}</span>}</div>
      <table><thead><tr><th className="l">Account</th><th className="l">Holds</th><th>Register</th><th>Waiting to capitalise</th><th>Ledger</th><th>Difference</th></tr></thead><tbody>
        {(t.data?.rows ?? []).map((x: any) => <tr key={x.account_no}><td className="l"><span className="mono">{x.account_no}</span> {x.name.replace(" (provisional)", "")}</td><td className="l small-note">{x.kind.replace("accumulated depreciation", "depreciation")}</td><td>{n2(x.register)}</td>
          <td>{Number(x.waiting) ? n2(x.waiting) : ""}</td><td>{n2(x.ledger)}</td><td className={Number(x.difference) ? "neg" : ""}><b>{n2(x.difference)}</b></td></tr>)}</tbody></table></div>
    {can("fixed_assets", "edit") && <div className="card"><h3 style={{ marginTop: 0 }}>Opening register (take-on)</h3>
      <div className="filter-row"><button className="ghost small" onClick={() => download("/fixed-assets/take-on/template")}><Icon name="download" /> Template</button>
        <input type="file" accept=".xlsx,.csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /><label className="f">As at (month end)<input type="date" value={tod} onChange={(e) => setTod(e.target.value)} /></label>
        <button className="secondary" disabled={!file} onClick={() => send(false)}>Check</button>{takeOn && !takeOn.errors.length && !takeOn.committed && <button onClick={() => send(true)}>Load {takeOn.ok} assets and post</button>}</div>
      {takeOn && <><p>{takeOn.ok} of {takeOn.rows} rows ready · cost {n2(takeOn.cost)} · accumulated {n2(takeOn.accdep)}{takeOn.committed ? ` · posted as ${takeOn.reference}` : ""}</p>
        {takeOn.errors.map((e: string) => <div key={e} className="small-note neg">{e}</div>)}</>}</div>}
  </>;
}

// ------------------------------------------------------------------ classes and locations
function Classes() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any[]>("/fixed-assets/classes");
  const l = useApi<any[]>("/fixed-assets/locations");
  const [edit, setEdit] = useState<any | null>(null);
  const [loc, setLoc] = useState<any>({});
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Class</th><th className="l">Policy</th><th className="l">First month</th><th className="l">Accounts</th><th>Threshold</th></tr></thead><tbody>
      {(d.data ?? []).map((c) => <tr key={c.code} className={can("fixed_assets", "edit") ? "click" : ""} onClick={() => can("fixed_assets", "edit") && setEdit(c)}><td className="l"><span className="mono">{c.code}</span> {c.name}<div className="small-note">{c.category}{c.network ? " · network (GIS)" : ""}</div></td>
        <td className="l">{c.method === "SL" ? `straight line, ${c.life_months / 12} years` : c.method === "RB" ? `reducing balance ${c.rate_pct}%` : "not depreciated"}{Number(c.residual_pct) ? `, residual ${c.residual_pct}%` : ""}<div className="small-note">{c.policy}</div></td>
        <td className="l small-note">{c.convention.toLowerCase().replace("_", " ")}</td><td className="l mono small-note">{c.cost_account} · {c.accdep_account} · {c.expense_account}</td><td>{n0(c.threshold)}</td></tr>)}</tbody></table>
      {can("fixed_assets", "edit") && <div style={{ padding: 8 }}><button className="small" onClick={() => setEdit({ method: "SL", convention: "NEXT_MONTH", cost_account: "P-1530", accdep_account: "P-1630", expense_account: "P-6510" })}><Icon name="plus" /> Class</button></div>}</div>
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Locations</b></div><table><tbody>{(l.data ?? []).map((x) => <tr key={x.code}><td className="l mono">{x.code}</td><td className="l">{x.name}</td><td className="l small-note">{[x.scheme, x.zone].filter(Boolean).join(" · ")}</td><td>{x.assets} assets</td></tr>)}</tbody></table>
      {can("fixed_assets", "add") && <div className="filter-row" style={{ padding: 8 }}>{[["code", "Code"], ["name", "Name"], ["scheme", "Scheme"], ["zone", "Zone"], ["latitude", "Latitude"], ["longitude", "Longitude"]].map(([k, lb]) =>
        <input key={k} placeholder={lb} value={loc[k] ?? ""} onChange={(e) => setLoc({ ...loc, [k]: e.target.value })} style={{ width: 120 }} />)}<button className="small" onClick={() => act(() => post("/fixed-assets/locations", loc), "Saved", () => { setLoc({}); l.reload(); })}>Add</button></div>}</div>
    {edit && <Modal title={edit.code ? `Class ${edit.code}` : "New class"} sub="The accounting policy (IPSAS 17 / IAS 16). A class in use keeps its ledger accounts." onClose={() => setEdit(null)}>
      <div className="filter-row">{[["code", "Code"], ["name", "Name"], ["category", "Category (PPE note line)"]].map(([k, lb]) => <label key={k} className="f">{lb}<input value={edit[k] ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></label>)}</div>
      <div className="filter-row"><label className="f">Method<select value={edit.method} onChange={(e) => setEdit({ ...edit, method: e.target.value })}><option value="SL">straight line</option><option value="RB">reducing balance</option><option value="NONE">not depreciated</option></select></label>
        {[["life_months", "Life (months)"], ["rate_pct", "Rate % a year"], ["residual_pct", "Residual % of cost"], ["threshold", "Capitalisation threshold"]].map(([k, lb]) => <label key={k} className="f">{lb}<input type="number" value={edit[k] ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></label>)}
        <label className="f">First month<select value={edit.convention} onChange={(e) => setEdit({ ...edit, convention: e.target.value })}>{["DAILY", "FULL_MONTH", "NEXT_MONTH", "HALF_MONTH"].map((c) => <option key={c} value={c}>{c.toLowerCase().replace("_", " ")}</option>)}</select></label></div>
      <div className="filter-row">{[["cost_account", "Cost account"], ["accdep_account", "Accumulated depreciation"], ["expense_account", "Depreciation expense"]].map(([k, lb]) => <label key={k} className="f">{lb}<input value={edit[k] ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></label>)}
        <label className="check"><input type="checkbox" checked={!!edit.network} onChange={(e) => setEdit({ ...edit, network: e.target.checked })} /> network asset (GIS)</label></div>
      <label className="f">Policy in words<input value={edit.policy ?? ""} onChange={(e) => setEdit({ ...edit, policy: e.target.value })} /></label>
      <button onClick={() => act(() => post("/fixed-assets/classes", edit), "Saved", () => { setEdit(null); d.reload(); })}>Save</button></Modal>}
  </>;
}
