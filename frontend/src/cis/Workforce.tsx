/* v4.4 workforce screens: meter-reading route books (who reads which route this cycle, with rotation) and the
   administration of the employee mobile app (which profile gets which feature, and which phones may sign in). */
import { useMemo, useState } from "react";
import { post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { useNotify } from "../notify";
import { Modal, UserBox, thisMonth } from "./common";

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok: (r: any) => string, after?: (r: any) => void) => {
    try { const r = await fn(); notify({ tone: "success", title: ok(r) }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}

// ================================================================== route books
export function RouteBooks() {
  const { can } = useAuth();
  const act = useAct();
  const [period, setPeriod] = useState(thisMonth());
  const d = useApi<any>(`/cis/route-books?period=${period}`, [period]);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [reader, setReader] = useState("");
  const [zone, setZone] = useState("");
  const [override, setOverride] = useState<{ msg: string; body: any } | null>(null);
  const [plan, setPlan] = useState<any>(null);
  const [cfg, setCfg] = useState<any>(null);
  const x = d.data;
  const rows = useMemo(() => (x?.rows ?? []).filter((r: any) => !zone || r.zone === zone), [x, zone]);
  const zones = useMemo(() => Array.from(new Set((x?.rows ?? []).map((r: any) => r.zone))).sort() as string[], [x]);
  const names = useMemo(() => Object.fromEntries((x?.readers ?? []).map((r: any) => [r.username.toLowerCase(), r.full_name])), [x]);
  const editable = can("route_books", "add");
  const toggle = (rt: string) => { const n = new Set(sel); n.has(rt) ? n.delete(rt) : n.add(rt); setSel(n); };
  const doAssign = async (body: any) => {
    try {
      const r = await post("/cis/route-books/assign", body);
      act(async () => r, (v) => v.cleared != null ? `${v.cleared} route(s) cleared` : `${v.assigned} route(s) to ${names[v.reader] ?? v.reader}${v.overridden.length ? " (override recorded)" : ""}`,
        () => { setSel(new Set()); setOverride(null); d.reload(); });
    } catch (e: any) {
      if (e.status === 409) setOverride({ msg: e.message, body });
      else act(() => Promise.reject(e), () => "");
    }
  };
  const total = x?.rows?.reduce((a: number, r: any) => a + r.meters, 0) ?? 0;
  const read = x?.rows?.reduce((a: number, r: any) => a + r.read, 0) ?? 0;
  const due = x?.rows?.filter((r: any) => r.rotation_due).length ?? 0;
  return (
    <>
      <PageHeader title="Route books" sub="Each cycle every reading route is booked to one meter reader. Readers see and capture only their own routes; nobody reads the same route for more than the rotation limit without a recorded reason."
        actions={<><input type="month" value={period.slice(0, 7)} onChange={(e) => setPeriod(`${e.target.value}-01`)} />{editable && <button className="secondary" onClick={() => setCfg({ ...x?.settings })}>Rules</button>}<UserBox /></>} />
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <>
        <div className="grid g4" style={{ marginBottom: 12 }}>
          <Stat label="Routes" value={n0(x.rows.length)} hint={`${n0(total)} meters`} />
          <Stat label="Unassigned" value={n0(x.unassigned)} tone={x.unassigned ? "warn" : "ok"} hint={x.has_books ? "routes without a reader" : "no books yet: readers see every route"} />
          <Stat label="Read so far" value={`${total ? Math.round((100 * read) / total) : 0}%`} hint={`${n0(read)} of ${n0(total)}`} />
          <Stat label="Rotation due" value={n0(due)} tone={due ? "bad" : "ok"} hint={`same reader ${x.settings.rotate_after}+ cycles`} />
        </div>

        <div className="card">
          <h3>Readers this cycle</h3>
          {x.load.length === 0 ? <p className="small-note">Nobody is booked yet. Use <b>Plan automatically</b> to spread the routes fairly, or pick routes below.</p> :
            <table className="coll-tbl"><thead><tr><th>Reader</th><th>Routes</th><th>Meters</th><th>Progress</th><th>Flagged</th><th /></tr></thead>
              <tbody>{x.load.map((l: any) => <tr key={l.reader}>
                <td><b>{l.name}</b> <small className="muted">{l.reader}</small></td><td>{l.routes}</td>
                <td>{n0(l.meters)}{l.over && <span className="badge bad" style={{ marginLeft: 6 }}>over {n0(x.settings.max_meters)}</span>}</td>
                <td style={{ minWidth: 160 }}><div className="progress"><i style={{ width: `${Math.min(100, l.progress)}%` }} /></div><small>{l.progress}% · {n0(l.read)} read</small></td>
                <td>{l.flagged || "—"}</td><td /></tr>)}</tbody></table>}
        </div>

        <div className="card">
          <div className="toolbar" style={{ flexWrap: "wrap" }}>
            <h3 style={{ margin: 0, marginRight: "auto" }}>Routes</h3>
            <select value={zone} onChange={(e) => setZone(e.target.value)}><option value="">All zones</option>{zones.map((z) => <option key={z}>{z}</option>)}</select>
            {editable && <>
              <button className="secondary" disabled={!x.unassigned} onClick={() => act(() => post("/cis/route-books/auto", { period, dry_run: true }), (r) => `${r.plan.length} route(s) planned`, setPlan)}>Plan automatically…</button>
              <select value={reader} onChange={(e) => setReader(e.target.value)}><option value="">Reader…</option>
                {x.readers.map((r: any) => <option key={r.username} value={r.username}>{r.full_name} · {r.zones?.length ? r.zones.join("/") : "all zones"}</option>)}</select>
              <button disabled={!sel.size || !reader} onClick={() => doAssign({ period, routes: [...sel], reader })}>Assign {sel.size || ""}</button>
              <button className="ghost" disabled={!sel.size} onClick={() => doAssign({ period, routes: [...sel], reader: "" })}>Clear</button>
            </>}
          </div>
          <table className="coll-tbl">
            <thead><tr>{editable && <th />}<th>Zone</th><th>Route</th><th>Meters</th><th>Reader</th><th>Last cycles</th><th>Read</th><th>Flagged</th><th /></tr></thead>
            <tbody>{rows.map((r: any) => (
              <tr key={r.route} className={sel.has(r.route) ? "sel" : ""}>
                {editable && <td><input type="checkbox" checked={sel.has(r.route)} onChange={() => toggle(r.route)} aria-label={`select ${r.route}`} /></td>}
                <td>{r.zone}</td><td><b>{r.route}</b></td><td>{n0(r.meters)}</td>
                <td>{r.reader ? <>{names[r.reader.toLowerCase()] ?? r.reader}{r.override_reason && <span className="badge warn" title={r.override_reason} style={{ marginLeft: 6 }}>override</span>}</> : <span className="muted">—</span>}</td>
                <td><small>{r.previous.length ? r.previous.map((p: string) => names[p.toLowerCase()] ?? p).join(" ← ") : "—"}</small></td>
                <td style={{ minWidth: 120 }}><div className="progress"><i style={{ width: `${r.meters ? Math.min(100, (100 * r.read) / r.meters) : 0}%` }} /></div><small>{n0(r.read)} / {n0(r.meters)}</small></td>
                <td>{r.flagged || "—"}</td>
                <td>{r.rotation_due && <span className="badge bad" title="Same reader for too many cycles">rotate</span>}</td>
              </tr>))}</tbody>
          </table>
        </div>
      </>}
      {override && <Modal title="Assign anyway?" onClose={() => setOverride(null)}><OverrideForm msg={override.msg} onSave={(why) => doAssign({ ...override.body, override_reason: why })} /></Modal>}
      {plan && <Modal wide title={`Automatic plan · ${plan.plan.length} route(s)`} onClose={() => setPlan(null)}>
        <p className="small-note">Biggest routes first, each to the least-loaded reader in that zone who did not read it last cycle. Nothing is saved until you accept.</p>
        <table className="coll-tbl"><thead><tr><th>Route</th><th>Zone</th><th>Meters</th><th>Reader</th><th>Last cycle</th></tr></thead>
          <tbody>{plan.plan.map((p: any) => <tr key={p.route}><td>{p.route}</td><td>{p.zone}</td><td>{n0(p.meters)}</td><td><b>{p.name}</b></td><td>{p.was ? names[p.was.toLowerCase()] ?? p.was : "—"}</td></tr>)}</tbody></table>
        {plan.skipped.length > 0 && <div className="callout warn">{plan.skipped.map((s: any) => `${s.route}: ${s.why}`).join("; ")}</div>}
        <h4>Resulting load</h4><p>{plan.load.map((l: any) => `${l.name} ${n0(l.meters)}`).join(" · ")}</p>
        <button disabled={!plan.plan.length} onClick={() => act(() => post("/cis/route-books/auto", { period }), (r) => `${r.plan.length} route(s) booked`, () => { setPlan(null); d.reload(); })}>Accept plan</button>
      </Modal>}
      {cfg && <Modal title="Route-book rules" onClose={() => setCfg(null)}>
        <label className="f">Rotate a reader off a route after (cycles)<input type="number" min={1} value={cfg.rotate_after} onChange={(e) => setCfg({ ...cfg, rotate_after: Number(e.target.value) })} /></label>
        <label className="f">Most meters per reader per cycle<input type="number" min={50} value={cfg.max_meters} onChange={(e) => setCfg({ ...cfg, max_meters: Number(e.target.value) })} /></label>
        <label className="check"><input type="checkbox" checked={cfg.enforce} onChange={(e) => setCfg({ ...cfg, enforce: e.target.checked })} /> Readers may capture only on their own routes once books exist</label>
        <button onClick={() => act(() => put("/cis/route-books/settings", cfg), () => "Saved", () => { setCfg(null); d.reload(); })}>Save</button>
      </Modal>}
    </>
  );
}

function OverrideForm({ msg, onSave }: { msg: string; onSave: (why: string) => void }) {
  const [why, setWhy] = useState("");
  return <><div className="callout warn">{msg}</div>
    <label className="f">Reason (kept with the book and in the audit trail)<input value={why} onChange={(e) => setWhy(e.target.value)} placeholder="e.g. only reader who knows the estate; rotated next cycle" /></label>
    <button disabled={why.trim().length < 5} onClick={() => onSave(why.trim())}>Assign with this reason</button></>;
}

// ================================================================== employee mobile app administration
export function MobileAdmin() {
  const act = useAct();
  const [tab, setTab] = useState("matrix");
  const m = useApi<any>(tab === "matrix" ? "/admin/mobile/matrix" : null, [tab]);
  const dv = useApi<any[]>(tab === "devices" ? "/admin/mobile/devices" : null, [tab]);
  const feats = m.data ? Object.entries(m.data.features) as [string, any][] : [];
  return (
    <>
      <PageHeader title="Employee mobile app" sub={<>Staff install the app from <b>port 8002</b> (Add to home screen). Turn the app on per profile; each feature then appears only if the profile's rights allow it. Phones register on first sign-in and can be blocked.</>}
        actions={<UserBox />} />
      <Tabs tabs={[["matrix", "Profiles & features"], ["devices", "Phones"]]} value={tab} onChange={setTab} />
      {tab === "matrix" && <>
        <ErrorBox error={m.error} />
        {!m.data ? <Loading /> : <div className="card" style={{ overflowX: "auto" }}>
          <table className="coll-tbl matrix">
            <thead><tr><th>Profile</th><th>Users</th><th>App</th>{feats.map(([k, f]) => <th key={k} title={`${f.about}\nNeeds: ${f.rights.join(" or ")}`} className="rot">{f.label}</th>)}</tr></thead>
            <tbody>{m.data.rows.map((r: any) => (
              <tr key={r.id} className={r.mobile ? "" : "muted"}>
                <td><b>{r.profile}</b></td><td>{r.users}</td>
                <td><button className={`switch ${r.mobile ? "on" : ""}`} role="switch" aria-checked={r.mobile} aria-label={`mobile app for ${r.profile}`}
                  onClick={() => act(() => put(`/admin/mobile/profiles/${r.id}`, { mobile: !r.mobile }), () => `${r.profile}: app ${!r.mobile ? "on" : "off"}`, m.reload)}><span /></button></td>
                {feats.map(([k]) => <td key={k} className="c">{r.features[k] ? (r.mobile ? <span className="yes">●</span> : <span className="dim">○</span>) : ""}</td>)}
              </tr>))}</tbody>
          </table>
          <p className="small-note">● available in the app · ○ the rights allow it but the app is off for this profile. To give or take away a feature, change the profile's rights in <a href="/admin">Users & rights</a> (hover a column for the rights it needs).</p>
          <div className="feature-list">{feats.map(([k, f]) => <div key={k}><b>{f.label}</b><small>{f.about}</small><small className="muted">needs {f.rights.join(" or ")}</small></div>)}</div>
        </div>}
      </>}
      {tab === "devices" && <>
        <ErrorBox error={dv.error} />
        {!dv.data ? <Loading /> : <div className="card"><table className="coll-tbl">
          <thead><tr><th>User</th><th>Phone</th><th>First seen</th><th>Last seen</th><th>Status</th><th /></tr></thead>
          <tbody>{dv.data.length === 0 ? <tr><td colSpan={6} className="muted">No phones have signed in yet.</td></tr> : dv.data.map((x: any) => (
            <tr key={x.id}><td><b>{x.full_name ?? x.username}</b> <small className="muted">{x.username}</small></td><td>{x.label || x.platform || "—"} <small className="muted">{String(x.device_id).slice(0, 8)}</small></td>
              <td>{dateTime(x.first_seen)}</td><td>{dateTime(x.last_seen)}</td>
              <td>{x.blocked ? <span className="badge bad">blocked{x.blocked_by ? ` by ${x.blocked_by}` : ""}</span> : <span className="badge ok">allowed</span>}</td>
              <td><button className="ghost small" onClick={() => act(() => post(`/admin/mobile/devices/${x.id}/block`, { blocked: !x.blocked }),
                () => x.blocked ? "Phone allowed again" : "Phone blocked and its sessions signed out", dv.reload)}>{x.blocked ? "allow" : "block"}</button></td></tr>))}</tbody>
        </table><p className="small-note">Blocking a phone signs the user out everywhere and stops that phone opening the app; the user can still use the back office from a computer.</p></div>}
      </>}
    </>
  );
}
