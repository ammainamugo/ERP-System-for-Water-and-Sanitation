import { useEffect, useMemo, useState } from "react";
import { put } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { useNotify } from "../notify";

/** v4.12: the plumber in charge of each route receives the CRM tickets raised by meter reading
 *  (meter not read: investigation / verification-disconnection, no meter, water used while cut off). */
export default function RoutePlumbers() {
  const notify = useNotify();
  const d = useApi<any>("/cis/billing-settings/route-plumbers");
  const [routes, setRoutes] = useState<Record<string, string>>({});
  const [zones, setZones] = useState<Record<string, string>>({});
  const [def, setDef] = useState("");
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!d.data) return;
    setRoutes({ ...d.data.routes }); setZones({ ...d.data.zones }); setDef(d.data.default ?? "");
  }, [d.data]);
  const zoneList = useMemo(() => Array.from(new Set<string>((d.data?.rows ?? []).map((r: any) => r.zone).filter(Boolean))).sort(), [d.data]);
  const rows = (d.data?.rows ?? []).filter((r: any) => !q || `${r.route} ${r.zone}`.toLowerCase().includes(q.toLowerCase()));
  const users: any[] = d.data?.users ?? [];
  const pick = (value: string, onChange: (v: string) => void, placeholder = "—") => (
    <select value={value ?? ""} onChange={(e) => onChange(e.target.value)} style={{ minWidth: 200 }}>
      <option value="">{placeholder}</option>
      {users.map((u) => <option key={u.username} value={u.username}>{u.full_name || u.username} ({u.username})</option>)}
    </select>
  );
  const save = async () => {
    setBusy(true);
    try {
      await put("/cis/billing-settings/route-plumbers", { routes, zones, default: def || null });
      notify({ tone: "success", title: "Route plumbers saved", text: "New reading tickets go to these plumbers." });
      d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    finally { setBusy(false); }
  };
  if (d.error) return <ErrorBox error={d.error} />;
  if (!d.data) return <Loading />;
  const effective = (route: string, zone: string) => routes[route] || zones[zone] || def || "";
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.6fr) minmax(0,1fr)", gap: 14 }}>
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Plumber in charge, by route</b><span className="spacer" />
          <input placeholder="Find a route or zone" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 200 }} /></div>
        <div style={{ overflowX: "auto", maxHeight: "65vh" }}>
          <table><thead><tr><th className="l">Zone</th><th className="l">Route</th><th>Accounts</th><th className="l">Plumber</th><th className="l">Tickets go to</th></tr></thead>
            <tbody>{rows.map((r: any) => <tr key={r.route}>
              <td className="l">{r.zone}</td><td className="l">{r.route}</td><td>{r.accounts}</td>
              <td className="l">{pick(routes[r.route] ?? "", (v) => setRoutes({ ...routes, [r.route]: v }), "(zone / default)")}</td>
              <td className="l small-note">{effective(r.route, r.zone) || <span style={{ color: "var(--bad, #b42318)" }}>Meter department queue</span>}</td>
            </tr>)}</tbody></table>
        </div>
      </div>
      <div>
        <div className="card">
          <h2 style={{ marginTop: 0 }}>Fall-backs</h2>
          <p className="small-note">A route without its own plumber uses its zone's plumber, then the default. With none, the ticket waits in the Meter department queue.</p>
          <label className="f">Default plumber{pick(def, setDef)}</label>
          <table><tbody>{zoneList.map((z) => <tr key={z}><td className="l">{z}</td><td className="l">{pick(zones[z] ?? "", (v) => setZones({ ...zones, [z]: v }), "(default)")}</td></tr>)}</tbody></table>
          <div style={{ marginTop: 10 }}><button disabled={busy} onClick={save}>{busy ? "Saving…" : "Save"}</button></div>
        </div>
        <div className="card">
          <h2 style={{ marginTop: 0 }}>Tickets raised from readings</h2>
          <ul className="small-note" style={{ paddingLeft: 18 }}>
            <li><b>Meter not read: field investigation</b> — first month a meter could not be read (gate locked, covered, not seen, no water, access denied, not in use).</li>
            <li><b>Meter not read for months: verify / disconnect</b> — still not read in the escalation month (default the 4th); disconnect from the main if unresolved.</li>
            <li><b>No meter: disconnect from main or replace meter</b> — billed on average meanwhile.</li>
            <li><b>Water used while cut off</b> — consumption on a cut-off account.</li>
          </ul>
          <p className="small-note">One open ticket per account and kind: later months find the open ticket instead of raising another. Customers get no SMS for these tickets.</p>
        </div>
      </div>
    </div>
  );
}
