import { useState } from "react";
import { del, post, put } from "../api";
import { useAuth } from "../auth";
import { Modal } from "../cis/common";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { refreshRefData } from "../refdata";

/** Reference data kept under Settings and used by every screen: schemes, zones, routes, statuses, service types. */
export const useReference = () => useApi<any>("/settings/reference");

const FLAG_LABEL: Record<string, [string, string]> = {
  active_connection: ["Active connection", "Counted as an active connection in reports (WASREB, dashboards)"],
  billed: ["Billed", "Included in the monthly billing run and the billed-account counts"],
  read_meter: ["Read meter", "On the reading route sheets and the field app"],
  pursue_debt: ["Pursue debt", "Included in arrears follow-up and disconnection lists"],
  water: ["Water", "Gets a water bill and counts as a water connection"],
  sewer: ["Sewer", "Gets a sewer bill and counts as a sewer connection"],
  metered: ["Metered", "Has a meter that is read each month"],
  billing_run: ["In billing run", "Billed in the monthly run (exhauster jobs are invoiced one by one)"],
};
const GROUP_LABEL: Record<string, string> = {
  ACTIVE: "Active", PENDING: "Pending (new connection)", CHECK: "Check meter", DISCONNECTED: "Disconnected",
  DORMANT: "Dormant", CLOSED: "Closed", OTHER: "Other",
};

function useSave(reload: () => void) {
  const notify = useNotify();
  return async (fn: () => Promise<any>, after?: () => void) => {
    try { await fn(); refreshRefData(); notify({ tone: "success", title: "Saved" }); after?.(); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
}

/* ------------------------------------------------------------------ schemes, zones & routes */
export function Locations() {
  const { can } = useAuth();
  const d = useReference();
  const readers = useApi<any[]>("/cis/staff?module=cis_readings&action=add");
  const run = useSave(d.reload);
  const [zone, setZone] = useState<any>(null);
  const [route, setRoute] = useState<any>(null);
  const [open, setOpen] = useState<string>("");
  const [q, setQ] = useState("");
  const edit = can("config", "edit");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const { zones, routes, schemes } = d.data;
  const byScheme: Record<string, any[]> = {};
  zones.forEach((z: any) => (byScheme[z.scheme] ??= []).push(z));
  const match = (r: any) => !q || `${r.scheme} ${r.zone} ${r.route} ${r.description ?? ""}`.toLowerCase().includes(q.toLowerCase());
  return (
    <>
      <div className="muted" style={{ marginBottom: 10 }}>
        Every zone belongs to a scheme; every route belongs to a zone. Reports group by scheme and report group; new connections, surveys and
        account updates must use a defined, active route. Zones found in uploaded files that are not mapped yet show as <b>UNMAPPED</b>.
      </div>
      <div className="toolbar">
        <label className="f">Search routes<input value={q} onChange={(e) => setQ(e.target.value)} /></label><span className="spacer" />
        {edit && <button className="secondary" onClick={() => setZone({ zone: "", scheme: "", report_group: "", isNew: true })}><Icon name="plus" size={15} /> Add zone</button>}
        {edit && <button onClick={() => setRoute({ zone: zones[0]?.zone ?? "", route: "", description: "", reader: "" })}><Icon name="plus" size={15} /> Add route</button>}
      </div>
      {Object.entries(byScheme).map(([scheme, zs]) => (
        <div className="card" key={scheme} style={{ padding: 0, marginBottom: 12 }}>
          <div style={{ padding: "10px 14px", display: "flex", alignItems: "center", gap: 8 }}>
            <h2 style={{ margin: 0, flex: 1 }}>{scheme} {scheme === "UNMAPPED" && <span className="badge warn">map these zones</span>}</h2>
            <span className="small-note">{zs.length} zone(s) · {n0(zs.reduce((s, z) => s + Number(z.routes || 0), 0))} route(s) · {n0(zs.reduce((s, z) => s + Number(z.accounts || 0), 0))} account(s)</span>
          </div>
          <div className="tbl-wrap"><table>
            <thead><tr><th className="l">Zone</th><th className="l">Report group</th><th>Routes</th><th>Accounts</th><th></th></tr></thead>
            <tbody>{zs.map((z: any) => {
              const zr = routes.filter((r: any) => r.zone === z.zone && match(r));
              const isOpen = open === z.zone || (!!q && zr.length > 0);
              return [
                <tr key={z.zone}>
                  <td className="l"><button className="ghost small" onClick={() => setOpen(isOpen ? "" : z.zone)}>{isOpen ? "▾" : "▸"}</button> <b>{z.zone}</b></td>
                  <td className="l">{z.report_group}</td><td>{n0(z.routes)}</td><td>{n0(z.accounts)}</td>
                  <td>{edit && <button className="ghost small" onClick={() => setZone({ ...z })}>Edit zone</button>}
                    {edit && <button className="ghost small" onClick={() => setRoute({ zone: z.zone, route: "", description: "", reader: "" })}>+ route</button>}</td>
                </tr>,
                isOpen && <tr key={z.zone + "-r"}><td colSpan={5} style={{ background: "var(--panel-2, #fafafa)", padding: 0 }}>
                  {zr.length === 0 ? <div className="small-note" style={{ padding: 10 }}>No routes defined in this zone yet.</div> : (
                    <table><thead><tr><th className="l">Route</th><th className="l">Description</th><th className="l">Default reader</th><th>Accounts</th><th className="l">Active</th><th></th></tr></thead>
                      <tbody>{zr.map((r: any) => <tr key={r.id} style={{ opacity: r.active ? 1 : 0.5 }}>
                        <td className="l"><b>{r.route}</b></td><td className="l small-note">{r.description}</td><td className="l">{r.reader ?? "–"}</td>
                        <td>{n0(r.accounts)}</td><td className="l">{r.active ? "yes" : "no"}</td>
                        <td>{edit && <button className="ghost small" onClick={() => setRoute({ ...r })}>Edit</button>}</td></tr>)}</tbody></table>)}
                </td></tr>,
              ];
            })}</tbody>
          </table></div>
        </div>
      ))}
      {zone && <Modal title={zone.isNew ? "Add zone" : `Zone ${zone.zone}`} onClose={() => setZone(null)}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
          <label className="f">Zone<input value={zone.zone} disabled={!zone.isNew} onChange={(e) => setZone({ ...zone, zone: e.target.value.toUpperCase() })} /></label>
          <label className="f">Scheme<input list="l-schemes" value={zone.scheme} onChange={(e) => setZone({ ...zone, scheme: e.target.value.toUpperCase() })} /></label>
          <label className="f">Report group<input list="l-schemes" value={zone.report_group ?? ""} placeholder="same as scheme" onChange={(e) => setZone({ ...zone, report_group: e.target.value.toUpperCase() })} /></label>
          <datalist id="l-schemes">{schemes.filter((s: string) => s !== "UNMAPPED").map((s: string) => <option key={s} value={s} />)}</datalist>
        </div>
        <p className="small-note">The report group is the row used in the sales summary's scheme block (e.g. HOPEWELL and LAKEVIEW report separately from CENTRAL).
          Changing the scheme moves the zone's routes and {n0(zone.accounts ?? 0)} account(s) with it; reports for past months regroup too.</p>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}><button className="secondary" onClick={() => setZone(null)}>Cancel</button>
          <button onClick={() => run(() => put(`/settings/zone/${encodeURIComponent(zone.zone)}`, zone), () => setZone(null))}>Save</button></div>
      </Modal>}
      {route && <Modal title={route.id ? `Route ${route.zone} / ${route.route}` : "Add route"} onClose={() => setRoute(null)}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
          <label className="f">Zone<select value={route.zone} onChange={(e) => setRoute({ ...route, zone: e.target.value })}>{zones.map((z: any) => <option key={z.zone} value={z.zone}>{z.zone} ({z.scheme})</option>)}</select></label>
          <label className="f">Route<input value={route.route} onChange={(e) => setRoute({ ...route, route: e.target.value.toUpperCase() })} /></label>
          <label className="f">Default reader<select value={route.reader ?? ""} onChange={(e) => setRoute({ ...route, reader: e.target.value })}><option value="">–</option>{(readers.data ?? []).map((u) => <option key={u.username} value={u.username}>{u.full_name}</option>)}</select></label>
          <label className="f" style={{ gridColumn: "span 2" }}>Description<input value={route.description ?? ""} onChange={(e) => setRoute({ ...route, description: e.target.value })} /></label>
          {route.id && <label className="check"><input type="checkbox" checked={route.active} onChange={(e) => setRoute({ ...route, active: e.target.checked })} /> active</label>}
        </div>
        {route.id && <p className="small-note">Changing the zone or route name moves the {n0(route.accounts)} account(s) on it.</p>}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}><button className="secondary" onClick={() => setRoute(null)}>Cancel</button>
          <button onClick={() => run(() => (route.id ? put(`/settings/routes/${route.id}`, route) : post("/settings/routes", route)), () => setRoute(null))}>Save</button></div>
      </Modal>}
    </>
  );
}

/* ------------------------------------------------------------------ statuses and service types */
function CodeTable({ kind }: { kind: "statuses" | "services" }) {
  const { can } = useAuth();
  const d = useReference();
  const run = useSave(d.reload);
  const [f, setF] = useState<any>(null);
  const edit = can("config", "edit");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const isSt = kind === "statuses";
  const flags: string[] = isSt ? d.data.status_flags : d.data.service_flags;
  const rows: any[] = d.data[kind];
  const unmapped: any[] = d.data.unmapped[kind];
  const blank = isSt ? { code: "", label: "", grp: "OTHER", aliases: [], sort: 50, isNew: true } : { code: "", label: "", aliases: [], sort: 50, isNew: true };
  return (
    <>
      <div className="muted" style={{ marginBottom: 10 }}>
        {isSt ? <>What each account status means to billing, reading, reports and debt follow-up. "Other spellings" are the values found in uploaded
          listings that mean the same status. The first status of a group is the one the system sets (e.g. reconnection sets the first <b>Active</b> status).</>
          : <>What each service type means to billing and the reports. "Other spellings" are values found in uploaded listings that mean the same service.</>}
      </div>
      {unmapped.length > 0 && <div className="card" style={{ borderLeft: "3px solid var(--warn, #c80)", marginBottom: 12 }}>
        <b>Values in the data that are not defined here</b> – they are treated as having no flags until you add them or add them as another spelling:
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>{unmapped.map((u) => <span key={u.v} className="badge warn">{u.v} · {n0(u.n)}
          {edit && <button className="ghost small" onClick={() => setF({ ...blank, code: u.v, label: u.v.replace(/_/g, " ").toLowerCase().replace(/^./, (c: string) => c.toUpperCase()) })}>define</button>}</span>)}</div>
      </div>}
      <div className="toolbar"><span className="spacer" />{edit && <button onClick={() => setF({ ...blank })}><Icon name="plus" size={15} /> Add {isSt ? "status" : "service type"}</button>}</div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Code</th><th className="l">Label</th>{isSt && <th className="l">Group</th>}
          {flags.map((k) => <th key={k} title={FLAG_LABEL[k]?.[1]}>{FLAG_LABEL[k]?.[0] ?? k}</th>)}
          <th className="l">Other spellings</th><th>Accounts</th><th></th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.code}>
          <td className="l"><b>{r.code}</b></td><td className="l">{r.label}</td>{isSt && <td className="l">{GROUP_LABEL[r.grp] ?? r.grp}</td>}
          {flags.map((k) => <td key={k}>{r[k] ? <span className="badge ok">yes</span> : <span className="muted">–</span>}</td>)}
          <td className="l small-note">{(r.aliases ?? []).join(", ")}</td><td>{n0(r.accounts)}</td>
          <td>{edit && <button className="ghost small" onClick={() => setF({ ...r, aliases: r.aliases ?? [] })}>Edit</button>}</td></tr>)}</tbody>
      </table></div></div>
      {f && <Modal title={f.isNew ? `Add ${isSt ? "status" : "service type"}` : `${isSt ? "Status" : "Service type"} ${f.code}`} onClose={() => setF(null)}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr 1fr", gap: 10 }}>
          <label className="f">Code<input value={f.code} disabled={!f.isNew} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} /></label>
          <label className="f">Label<input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></label>
          {isSt ? <label className="f">Group<select value={f.grp} onChange={(e) => setF({ ...f, grp: e.target.value })}>{d.data.groups.map((g: string) => <option key={g} value={g}>{GROUP_LABEL[g] ?? g}</option>)}</select></label>
            : <label className="f">Order<input type="number" value={f.sort ?? 50} onChange={(e) => setF({ ...f, sort: e.target.value })} /></label>}
          <label className="f" style={{ gridColumn: "span 3" }}>Other spellings (comma-separated)
            <input value={Array.isArray(f.aliases) ? f.aliases.join(", ") : f.aliases} onChange={(e) => setF({ ...f, aliases: e.target.value })} /></label>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, margin: "10px 0" }}>
          {flags.map((k) => <label key={k} className="check" title={FLAG_LABEL[k]?.[1]}><input type="checkbox" checked={!!f[k]} onChange={(e) => setF({ ...f, [k]: e.target.checked })} />
            <span><b>{FLAG_LABEL[k]?.[0] ?? k}</b><br /><span className="small-note">{FLAG_LABEL[k]?.[1]}</span></span></label>)}
        </div>
        <p className="small-note">Changes apply to billing, reading lists and every report straight away, including reports for past months.
          Accounts recorded with one of the other spellings are re-coded to {f.code || "this code"}.</p>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
          {!f.isNew && !f.accounts && can("config", "delete") && <button className="secondary" onClick={() => run(() => del(`/settings/${kind}/${encodeURIComponent(f.code)}`), () => setF(null))}>Delete</button>}
          <span style={{ flex: 1 }} />
          <button className="secondary" onClick={() => setF(null)}>Cancel</button>
          <button disabled={!f.code} onClick={() => run(() => put(`/settings/${kind}/${encodeURIComponent(f.code)}`, f), () => setF(null))}>Save</button></div>
      </Modal>}
    </>
  );
}

export const Statuses = () => <CodeTable kind="statuses" />;
export const Services = () => <CodeTable kind="services" />;
