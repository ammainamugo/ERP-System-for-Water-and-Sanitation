import { useEffect, useState } from "react";
import { get, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { useNotify } from "../notify";

const BASE: Record<string, [string, string]> = {
  streets: ["Streets", "OpenStreetMap raster tiles — light on old phones"],
  light: ["Light", "CARTO Voyager — calm background for data on top"],
  satellite: ["Satellite", "Esri imagery with road and place labels — find the right roof"],
  vector: ["Vector (OpenFreeMap)", "Sharp at every zoom, no keys or view limits; needs WebGL (offered only on devices that have it), ~1 MB engine loaded when picked"],
};
const MODES: [string, string, string][] = [
  ["auto", "Our servers, then the public one", "Our OSRM answers; if it is down or not built yet, the public FOSSGIS server answers (recommended)"],
  ["own", "Our servers only", "Nothing leaves our network; no directions while our servers are down"],
  ["public", "Public server only", "Before our servers are built — fair use only, no guarantee"],
];

/** Admin → Settings → Maps (v4.10.1): basemaps offered, the default per app, and our routing servers. */
export default function MapSettings() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>("/settings/maps");
  const [f, setF] = useState<any>(null);
  const [st, setSt] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  useEffect(() => { if (d.data) setF(d.data.settings); }, [d.data]);
  if (d.error) return <ErrorBox error={d.error} />;
  if (!d.data || !f) return <Loading />;
  const edit = can("config", "edit");
  const set = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }));
  const toggle = (k: string) => set("basemaps", f.basemaps.includes(k) ? f.basemaps.filter((x: string) => x !== k) : [...f.basemaps, k]);
  const save = async () => {
    try { await put("/settings/maps", f); notify({ tone: "success", title: "Map settings saved", text: "Open maps pick them up when reopened." }); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const test = async () => { setTesting(true); try { setSt(await get("/settings/maps/status")); } catch (e: any) { notify({ tone: "error", title: "Test failed", text: e.message }); } finally { setTesting(false); } };
  const cell = (x: any) => !x ? "–" : x.ok ? <span className="badge ok">answering{x.ms != null ? ` · ${x.ms} ms` : ""}</span> : <span className="badge bad">{x.note ?? "not answering"}</span>;
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: 16, alignItems: "start" }}>
      <div className="card" style={{ margin: 0 }}>
        <h2 style={{ marginTop: 0 }}>Basemaps</h2>
        <p className="small-note">Which maps people can switch between. Each person's own choice is remembered on their device.</p>
        {Object.entries(BASE).map(([k, [l, n]]) => <label key={k} className="check" style={{ alignItems: "flex-start", margin: "6px 0" }}>
          <input type="checkbox" disabled={!edit} checked={f.basemaps.includes(k)} onChange={() => toggle(k)} /><span><b>{l}</b><div className="small-note">{n}</div></span></label>)}
        {f.basemaps.includes("vector") && <label className="f" style={{ marginTop: 8 }}><span>Vector map style</span>
          <select disabled={!edit} value={f.vector_style} onChange={(e) => set("vector_style", e.target.value)}>{Object.entries(d.data.vector_styles).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select>
          <span className="small-note">Tiles from {d.data.vector_base}{d.data.vector_base.includes("openfreemap.org") ? " (public OpenFreeMap; set OPENFREEMAP_URL to use our own)" : " (our own server)"}</span></label>}
        <h3>Default map</h3>
        <div className="form-grid">
          {([["default_office", "Back office"], ["default_field", "Staff app (phones)"], ["default_customer", "Customer website & app"]] as [string, string][]).map(([k, l]) =>
            <label key={k} className="f"><span>{l}</span><select disabled={!edit} value={f[k]} onChange={(e) => set(k, e.target.value)}>{f.basemaps.map((b: string) => <option key={b} value={b}>{BASE[b][0]}</option>)}</select></label>)}
        </div>
        <p className="small-note">Tip: keep Streets as the default on the staff phones (lightest on data and battery); offer Vector to those whose phones handle it.</p>
      </div>
      <div className="card" style={{ margin: 0 }}>
        <h2 style={{ marginTop: 0 }}>Directions — routing servers</h2>
        {MODES.map(([k, l, n]) => <label key={k} className="check" style={{ alignItems: "flex-start", margin: "6px 0" }}>
          <input type="radio" name="rm" disabled={!edit} checked={f.routing_mode === k} onChange={() => set("routing_mode", k)} /><span><b>{l}</b><div className="small-note">{n}</div></span></label>)}
        <table className="compact-tbl" style={{ marginTop: 8 }}><thead><tr><th className="l">Mode</th><th className="l">Our server</th><th className="l">Public server</th></tr></thead>
          <tbody>{(["car", "foot", "bike"] as const).map((p) => <tr key={p}><td className="l">{({ car: "Drive", foot: "Walk", bike: "Bicycle" } as any)[p]}</td>
            <td className="l">{st ? cell(st.profiles[p].own) : d.data.env[p] ? <span className="mono small-note">{d.data.env[p]}</span> : <span className="muted">not set up</span>}
              {st?.profiles[p].own?.data_version && <div className="small-note">map data {st.profiles[p].own.data_version}</div>}</td>
            <td className="l">{st ? cell(st.profiles[p].public) : <span className="muted small-note">{d.data.public_router}</span>}</td></tr>)}</tbody></table>
        <button className="secondary small" style={{ marginTop: 8 }} disabled={testing} onClick={test}>{testing ? "Testing…" : "Test the routing servers"}</button>
        <details style={{ marginTop: 10 }}><summary>How to set up our own routing servers</summary>
          <ol className="small-note">
            <li>On the server: <code>./routing/build.sh</code> — downloads the OpenStreetMap extract of Kenya, builds car, foot and bicycle routing, tests them and starts the <code>osrm-car / osrm-foot / osrm-bike</code> containers.</li>
            <li>In <code>.env</code>: <code>OSRM_CAR_URL=http://osrm-car:5000</code>, <code>OSRM_FOOT_URL=http://osrm-foot:5000</code>, <code>OSRM_BIKE_URL=http://osrm-bike:5000</code>, then <code>docker compose --profile routing up -d</code>.</li>
            <li>Rebuild monthly for new roads (cron line in <code>routing/README.md</code>); the new graph is tested before it replaces the running one.</li>
          </ol></details>
        <label className="f" style={{ marginTop: 8 }}><span>Service area (west, south, east, north) — routes outside it are refused</span>
          <input disabled={!edit} value={(f.service_area ?? []).join(", ")} onChange={(e) => set("service_area", e.target.value.split(",").map((x) => x.trim()))} /></label>
      </div>
      {edit && <div style={{ gridColumn: "1 / -1", display: "flex", justifyContent: "flex-end" }}><button onClick={save}>Save map settings</button></div>}
    </div>
  );
}
