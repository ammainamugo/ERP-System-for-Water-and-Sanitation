/** v4.30: fleet — every vehicle's cost per kilometre, and every litre of fuel accounted for.
 * The register (vehicles and plant, drivers and licences, documents with expiry, service schedules, accidents and repairs), work
 * tickets approved with a vehicle and a driver, GPS trips from the tracking platform, fuel from card files or Pesapal Drive checked
 * against trips, the tank sensor and the expected consumption, and the monthly cost per km charged to jobs, projects, departments
 * and exhauster trips. */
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

const TONE: Record<string, string> = { ACTIVE: "ok", IN_REPAIR: "warn", GROUNDED: "bad", DISPOSED: "", REQUESTED: "warn", APPROVED: "info", OUT: "info", CLOSED: "ok",
  REJECTED: "bad", CANCELLED: "", OK: "ok", FLAGGED: "bad", CLEARED: "info", DUE: "bad", SOON: "warn", OPEN: "warn", DRAFT: "warn", POSTED: "ok", REVERSED: "bad" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{String(s).toLowerCase().replace(/_/g, " ")}</span>;
const FLAG: Record<string, string> = { NO_TRIP: "no trip within 24 h", OVER_TANK: "more than the tank holds", SENSOR_SHORT: "more than the sensor saw go in" };
const COLORS = ["#dc2626", "#ea580c", "#ca8a04", "#7c3aed", "#0891b2", "#16a34a", "#db2777"];
const thisMonth = () => new Date().toISOString().slice(0, 7);
const can = (me: any, a: string) => (me?.rights?.fleet ?? []).includes(a);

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

export function TripMap({ trips, height = 420 }: { trips: any[]; height?: number }) {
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
    if (!m || !lg) return;
    lg.clearLayers();
    const regs = [...new Set(trips.map((t) => t.reg_no))];
    const pts: [number, number][] = [];
    trips.forEach((t) => {
      const path: [number, number][] = (t.path && t.path.length ? t.path : [[t.start_lat, t.start_lon], [t.end_lat, t.end_lon]]).filter((p: any) => p[0] != null);
      if (!path.length) return;
      const c = COLORS[regs.indexOf(t.reg_no) % COLORS.length];
      L.polyline(path, { color: c, weight: 3, opacity: 0.8 }).bindPopup(`<b>${t.reg_no}</b><br>${String(t.started_at).slice(0, 16).replace("T", " ")} · ${n2(t.km)} km`
        + (t.max_speed ? `<br>top speed ${t.max_speed} km/h` : "") + (t.idle_min ? ` · idle ${t.idle_min} min` : "")).addTo(lg);
      L.circleMarker(path[path.length - 1], { radius: 4, color: c, fillOpacity: 1 }).addTo(lg);
      pts.push(...path);
    });
    if (pts.length) m.fitBounds(L.latLngBounds(pts).pad(0.1), { maxZoom: 15 });
  }, [trips]);
  const regs = [...new Set(trips.map((t) => t.reg_no))];
  return <div>
    <div ref={el} style={{ height, width: "100%", borderRadius: 10, border: "1px solid var(--line)", zIndex: 0 }} />
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 6 }}>{regs.map((r, i) => <span key={r} className="small-note"><span style={{ display: "inline-block", width: 14, height: 4, background: COLORS[i % COLORS.length], marginRight: 4, verticalAlign: "middle" }} />{r}</span>)}</div>
  </div>;
}

export default function Fleet() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra });
  return <>
    <PageHeader title="Fleet" sub="Every vehicle's cost per kilometre, and every litre of fuel accounted for: trips approved with a vehicle and a driver, GPS trips and fuel matched, services by the odometer, documents before they expire, costs charged per km to the work." />
    <Tabs tabs={[["overview", "Overview"], ["vehicles", "Vehicles & plant"], ["tickets", "Work tickets"], ["trips", "Trips"], ["fuel", "Fuel"], ["efficiency", "Efficiency"],
      ["costs", "Cost per km"], ["drivers", "Drivers"], ["incidents", "Accidents & repairs"], ["settings", "Settings"]]} value={tab} onChange={(t) => go(t)} />
    {tab === "overview" && <Overview go={go} />}
    {tab === "vehicles" && <Vehicles focus={sp.get("v")} />}
    {tab === "tickets" && <Tickets focus={sp.get("t")} />}
    {tab === "trips" && <Trips />}
    {tab === "fuel" && <Fuel />}
    {tab === "efficiency" && <Efficiency />}
    {tab === "costs" && <Costs />}
    {tab === "drivers" && <Drivers />}
    {tab === "incidents" && <Incidents />}
    {tab === "settings" && <Settings />}
  </>;
}

// ------------------------------------------------------------------ overview: the five worst on the map
function Overview({ go }: { go: (t: string, e?: Record<string, string>) => void }) {
  const [month, setMonth] = useState(thisMonth());
  const d = useApi<any>(`/fleet?month=${month}-01`, [month]);
  const w = useApi<any>(`/fleet/worst?month=${month}-01`, [month]);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const x = d.data;
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><span className="small-note">Month</span><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} /></div>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Vehicles & plant" value={n0(x.vehicles.n)} hint={`${x.vehicles.active} active · ${x.vehicles.repair} in repair · ${x.vehicles.grounded} grounded`} onClick={() => go("vehicles")} />
      <Stat label="This month" value={`${n0(x.km)} km`} hint={`${n0(x.litres)} litres · KES ${n0(x.fuel_amount)}`} onClick={() => go("efficiency")} />
      <Stat label="Fuel to explain" value={n0(x.flagged)} tone={x.flagged ? "bad" : "ok"} hint="purchases flagged: no trip, over the tank or the sensor" onClick={() => go("fuel")} />
      <Stat label="Waiting" value={`${x.requested} trip request(s)`} tone={x.requested ? "warn" : undefined} hint={`${x.out.length} out now · ${x.due.length} service(s) due · ${x.expiring.length} expiring`} onClick={() => go("tickets")} />
    </div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>The five worst fuel efficiency this month</h3>
        {!w.data ? <Loading /> : <><table><thead><tr><th className="l">Vehicle</th><th>km</th><th>Litres</th><th>L/100 km</th><th>Expected</th><th>Over</th></tr></thead><tbody>
          {w.data.worst.map((r: any, i: number) => <tr key={r.reg_no}><td className="l"><span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: COLORS[i], marginRight: 6 }} /><b>{r.reg_no}</b> <span className="small-note">{r.make} {r.model}</span></td>
            <td>{n0(r.km)}</td><td>{n0(r.litres)}</td><td>{r.actual_l100 ?? "—"}</td><td>{r.expected_l100 ?? "—"}</td>
            <td className={r.over ? "bad" : ""}>{r.over_pct != null ? `${r.over_pct > 0 ? "+" : ""}${r.over_pct}%` : "no km"}</td></tr>)}
          {w.data.worst.length === 0 && <tr><td colSpan={6} className="l small-note">No fuel bought this month yet.</td></tr>}
        </tbody></table>
          <div style={{ marginTop: 10 }}><TripMap trips={w.data.trips} height={360} /></div></>}
      </div>
      <div>
        <div className="card" style={{ padding: 0, marginBottom: 12 }}><h3 style={{ margin: 12 }}>Due and expiring</h3><table><tbody>
          {x.due.map((s: any) => <tr key={`s${s.id}`}><td className="l"><b>{s.reg_no}</b></td><td className="l">{s.name}</td><td className="l small-note">{s.next_km ? `at ${n0(s.next_km)} km (now ${n0(s.odometer)})` : ""}{s.next_date ? ` · by ${s.next_date}` : ""}</td><td><Badge s={s.state} /></td></tr>)}
          {x.expiring.map((e: any, i: number) => <tr key={`e${i}`}><td className="l"><b>{e.reg_no ?? "—"}</b></td><td className="l">{e.what}</td><td className="l small-note">{e.expires_on ?? "no date"}</td>
            <td><span className={`badge ${e.days == null || e.days < 0 ? "bad" : "warn"}`}>{e.days == null ? "unknown" : e.days < 0 ? "expired" : `${e.days} days`}</span></td></tr>)}
          {!x.due.length && !x.expiring.length && <tr><td className="l small-note">Nothing due.</td></tr>}
        </tbody></table></div>
        <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Out on the road</h3><table><tbody>
          {x.out.map((t: any) => <tr key={t.id}><td className="l"><b>{t.reg_no}</b></td><td className="l">{t.purpose}</td><td className="l small-note">{t.driver} · since {dateTime(t.out_at)}</td></tr>)}
          {!x.out.length && <tr><td className="l small-note">No vehicle out.</td></tr>}
        </tbody></table></div>
      </div>
    </div>
  </>;
}

// ------------------------------------------------------------------ vehicles
function Vehicles({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const [q, setQ] = useState("");
  const d = useApi<any[]>(`/fleet/vehicles?q=${encodeURIComponent(q)}`, [q]);
  const [open, setOpen] = useState<any>(focus);
  const [edit, setEdit] = useState<any>(null);
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><input placeholder="Registration, make, driver" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 260 }} />
      <div style={{ flex: 1 }} />{can(me, "add") && <button onClick={() => setEdit({ kind: "PICKUP", fuel_type: "DIESEL" })}>New vehicle</button>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Vehicle</th><th className="l">Kind</th><th className="l">Department</th><th className="l">Driver</th><th>Odometer</th><th>L/100 km</th><th className="l">Service</th><th className="l">Documents</th><th className="l">Status</th></tr></thead><tbody>
      {d.data?.map((v) => <tr key={v.id} className="click" onClick={() => setOpen(v.id)}><td className="l"><b>{v.reg_no}</b> <span className="small-note">{v.make} {v.model} {v.year ?? ""}</span></td>
        <td className="l small-note">{v.kind.toLowerCase()}</td><td className="l">{v.department ?? ""}</td><td className="l">{v.driver ?? ""}</td><td>{n0(v.odometer)}{v.meter === "HOURS" ? " h" : ""}</td>
        <td>{v.expected_l100 ?? "—"}</td><td className="l">{v.service.map((s: any) => <Badge key={s.id} s={s.state} />)}</td>
        <td className="l">{v.expiring.map((e: any) => <span key={e.kind} className={`badge ${e.days < 0 ? "bad" : "warn"}`} title={e.what}>{e.kind.toLowerCase().replace("_", " ")}</span>)}</td><td className="l"><Badge s={v.status} /></td></tr>)}
    </tbody></table></div>
    {open && <VehicleCard id={open} onClose={() => { setOpen(null); d.reload(); }} onEdit={(v) => { setOpen(null); setEdit(v); }} />}
    {edit && <VehicleForm v={edit} onClose={() => { setEdit(null); d.reload(); }} />}
  </>;
}

function VehicleForm({ v, onClose }: { v: any; onClose: () => void }) {
  const [f, setF] = useState<any>({ ...v });
  const kinds = useApi<any>("/fleet");
  const act = useAct();
  const set = (k: string, x: any) => setF({ ...f, [k]: x });
  const F = (k: string, label: string, type = "text") => <label>{label}<input type={type} value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)} /></label>;
  return <Modal title={v.id ? `Vehicle ${v.reg_no}` : "New vehicle or plant"} onClose={onClose}>
    <div className="grid g3" style={{ gap: 10 }}>
      <label>Registration<input value={f.reg_no ?? ""} disabled={!!v.id} onChange={(e) => set("reg_no", e.target.value.toUpperCase())} /></label>
      <label>Kind<select value={f.kind} onChange={(e) => set("kind", e.target.value)}>{Object.entries(kinds.data?.kinds ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
      <label>Fuel<select value={f.fuel_type} onChange={(e) => set("fuel_type", e.target.value)}><option>DIESEL</option><option>PETROL</option><option>ELECTRIC</option></select></label>
      {F("make", "Make")}{F("model", "Model")}{F("year", "Year", "number")}
      {F("tank_litres", "Tank (litres)", "number")}{F("expected_l100", "Expected litres per 100 km", "number")}{!v.id && F("odometer", "Odometer now", "number")}
      {F("department", "Department")}{F("station", "Station")}{F("driver", "Usual driver (username)")}
      {F("asset_no", "Fixed asset number")}{F("gps_unit", "Tracker unit id")}{F("fuel_card", "Fuel card number")}
      {v.id && <label>Status<select value={f.status} onChange={(e) => set("status", e.target.value)}><option value="ACTIVE">Active</option><option value="IN_REPAIR">In repair</option><option value="GROUNDED">Grounded</option><option value="DISPOSED">Disposed</option></select></label>}
    </div>
    <button style={{ marginTop: 10 }} onClick={() => act(() => post("/fleet/vehicles", f), "Saved", onClose)}>Save</button>
  </Modal>;
}

function VehicleCard({ id, onClose, onEdit }: { id: any; onClose: () => void; onEdit: (v: any) => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/fleet/vehicles/${id}`);
  const trips = useApi<any[]>(d.data ? `/fleet/trips?vehicle=${encodeURIComponent(d.data.reg_no)}` : null, [d.data?.reg_no]);
  const kinds = useApi<any>("/fleet");
  const act = useAct();
  const [form, setForm] = useState<string>("");
  const [f, setF] = useState<any>({});
  const v = d.data;
  return <Modal title={v ? `${v.reg_no} — ${v.make ?? ""} ${v.model ?? ""}` : "Vehicle"} sub={v ? `${v.kind.toLowerCase()} · ${v.department ?? "no department"} · driver ${v.driver ?? "—"} · odometer ${n0(v.odometer)}${v.asset_no ? ` · asset ${v.asset_no}` : ""}` : ""} onClose={onClose}>
    {!v ? <Loading /> : <>
      <div style={{ display: "flex", gap: 8, marginBottom: 8 }}><Badge s={v.status} /><div style={{ flex: 1 }} />
        {can(me, "add") && <><button className="secondary small" onClick={() => onEdit(v)}>Edit</button>
          <button className="secondary small" onClick={() => { setForm("odo"); setF({}); }}>Read odometer</button>
          <button className="secondary small" onClick={() => { setForm("doc"); setF({ kind: "INSURANCE" }); }}>Add document</button>
          <button className="secondary small" onClick={() => { setForm("sch"); setF({}); }}>Service schedule</button>
          <button className="secondary small" onClick={() => { setForm("svc"); setF({}); }}>Record a service</button>
          <button className="secondary small" onClick={() => { setForm("inc"); setF({ kind: "BREAKDOWN" }); }}>Accident / repair</button></>}</div>
      {form && <div className="card" style={{ marginBottom: 10 }}>
        <div className="grid g3" style={{ gap: 8 }}>
          {form === "odo" && <label>Odometer reading<input type="number" value={f.odometer ?? ""} onChange={(e) => setF({ ...f, odometer: e.target.value })} /></label>}
          {form === "doc" && <><label>Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(kinds.data?.docs ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
            <label>Number<input value={f.number ?? ""} onChange={(e) => setF({ ...f, number: e.target.value })} /></label><label>Provider<input value={f.provider ?? ""} onChange={(e) => setF({ ...f, provider: e.target.value })} /></label>
            <label>From<input type="date" value={f.starts_on ?? ""} onChange={(e) => setF({ ...f, starts_on: e.target.value })} /></label><label>Expires<input type="date" value={f.expires_on ?? ""} onChange={(e) => setF({ ...f, expires_on: e.target.value })} /></label>
            <label>Premium / fee<input type="number" value={f.amount ?? ""} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label></>}
          {form === "sch" && <><label>Service<input value={f.name ?? ""} placeholder="Minor service" onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
            <label>Every (km)<input type="number" value={f.every_km ?? ""} onChange={(e) => setF({ ...f, every_km: e.target.value })} /></label><label>and / or every (days)<input type="number" value={f.every_days ?? ""} onChange={(e) => setF({ ...f, every_days: e.target.value })} /></label>
            <label>Last done at (km)<input type="number" value={f.last_km ?? ""} placeholder={String(v.odometer)} onChange={(e) => setF({ ...f, last_km: e.target.value })} /></label><label>Last done on<input type="date" value={f.last_date ?? ""} onChange={(e) => setF({ ...f, last_date: e.target.value })} /></label></>}
          {form === "svc" && <><label>Schedule<select value={f.schedule_id ?? ""} onChange={(e) => setF({ ...f, schedule_id: e.target.value })}><option value="">— (not on a schedule)</option>{v.schedules.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
            <label>What was done<input value={f.description ?? ""} onChange={(e) => setF({ ...f, description: e.target.value })} /></label><label>Odometer<input type="number" value={f.odometer ?? ""} onChange={(e) => setF({ ...f, odometer: e.target.value })} /></label>
            <label>Garage<input value={f.supplier ?? ""} onChange={(e) => setF({ ...f, supplier: e.target.value })} /></label><label>Supplier invoice (payables)<input value={f.invoice_ref ?? ""} onChange={(e) => setF({ ...f, invoice_ref: e.target.value })} /></label>
            <label>Cost<input type="number" value={f.cost ?? ""} onChange={(e) => setF({ ...f, cost: e.target.value })} /></label></>}
          {form === "inc" && <><label>Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="ACCIDENT">Accident</option><option value="BREAKDOWN">Breakdown</option><option value="REPAIR">Repair</option><option value="THEFT">Theft</option></select></label>
            <label>When<input type="datetime-local" value={f.occurred_at ?? ""} onChange={(e) => setF({ ...f, occurred_at: e.target.value })} /></label><label>Driver<input value={f.driver ?? ""} onChange={(e) => setF({ ...f, driver: e.target.value })} /></label>
            <label>Where<input value={f.place ?? ""} onChange={(e) => setF({ ...f, place: e.target.value })} /></label><label>Police OB number<input value={f.police_ob ?? ""} onChange={(e) => setF({ ...f, police_ob: e.target.value })} /></label>
            <label>Estimate<input type="number" value={f.estimate ?? ""} onChange={(e) => setF({ ...f, estimate: e.target.value })} /></label>
            <label style={{ gridColumn: "span 3" }}>What happened<input value={f.description ?? ""} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
            <label className="check"><input type="checkbox" checked={!!f.off_road} onChange={(e) => setF({ ...f, off_road: e.target.checked })} /> Off the road (in repair)</label></>}
        </div>
        <div style={{ display: "flex", gap: 8, marginTop: 8 }}><button onClick={() => act(() => post(`/fleet/vehicles/${v.id}/${{ odo: "odometer", doc: "documents", sch: "schedules", svc: "services", inc: "incidents" }[form]}`, f), "Saved", () => { setForm(""); d.reload(); })}>Save</button>
          <button className="ghost" onClick={() => setForm("")}>Close</button></div>
      </div>}
      <div className="grid g2" style={{ alignItems: "start" }}>
        <div><h3>Service schedules</h3><table><tbody>{v.schedules.map((s: any) => <tr key={s.id}><td className="l">{s.name}</td><td className="l small-note">{s.every_km ? `every ${n0(s.every_km)} km, next at ${n0(s.next_km)}` : ""}{s.every_days ? ` · every ${s.every_days} days, next ${s.next_date}` : ""}</td><td><Badge s={s.state} /></td></tr>)}</tbody></table>
          <h3>Documents</h3><table><tbody>{v.documents.map((x: any) => <tr key={x.id}><td className="l">{x.kind.toLowerCase().replace("_", " ")}</td><td className="l small-note">{x.number} {x.provider}</td><td>{x.expires_on}</td><td>{x.amount ? n0(x.amount) : ""}</td></tr>)}</tbody></table></div>
        <div><h3>Services</h3><table><tbody>{v.services.map((s: any) => <tr key={s.id}><td className="l">{s.done_on}</td><td className="l">{s.description}</td><td>{s.odometer ? n0(s.odometer) : ""}</td><td className="small-note">{s.invoice_ref ?? ""}</td></tr>)}</tbody></table>
          <h3>Accidents and repairs</h3><table><tbody>{v.incidents.map((i: any) => <tr key={i.id}><td className="l mono small-note">{i.no}</td><td className="l">{i.kind.toLowerCase()}: {i.description}</td><td>{i.actual ? n0(i.actual) : i.estimate ? `~${n0(i.estimate)}` : ""}</td><td><Badge s={i.status} /></td></tr>)}</tbody></table></div>
      </div>
      <h3>Trips</h3>{trips.data && trips.data.length ? <TripMap trips={trips.data.slice(0, 60)} height={300} /> : <p className="small-note">No GPS trips yet.</p>}
    </>}
  </Modal>;
}

// ------------------------------------------------------------------ work tickets
function Tickets({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const [status, setStatus] = useState("REQUESTED,APPROVED,OUT");
  const d = useApi<any[]>(`/fleet/tickets?status=${status}`, [status]);
  const vs = useApi<any[]>("/fleet/vehicles?status=ACTIVE");
  const drv = useApi<any[]>("/fleet/drivers");
  const opts = useApi<any>("/fleet");
  const [open, setOpen] = useState<any>(focus);
  const [nw, setNw] = useState<any>(null);
  const act = useAct();
  const t = useApi<any>(open ? `/fleet/tickets/${open}` : null, [open]);
  const [ap, setAp] = useState<any>({});
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
      <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="REQUESTED,APPROVED,OUT">Open</option><option value="REQUESTED">Waiting for approval</option><option value="OUT">Out now</option><option value="CLOSED">Closed</option><option value="">All</option></select>
      <div style={{ flex: 1 }} /><button onClick={() => setNw({ target_kind: "WORK" })}>Ask for a trip</button></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Ticket</th><th className="l">Purpose</th><th className="l">For</th><th className="l">Asked by</th><th className="l">Vehicle</th><th className="l">Driver</th><th className="l">Leaves</th><th>km</th><th className="l">Status</th></tr></thead><tbody>
      {d.data?.map((x) => <tr key={x.id} className="click" onClick={() => setOpen(x.id)}><td className="l mono">{x.no}</td><td className="l">{x.purpose}</td><td className="l small-note">{x.target_kind.toLowerCase()} {x.target}</td>
        <td className="l">{x.requested_by}</td><td className="l"><b>{x.reg_no ?? ""}</b></td><td className="l">{x.driver ?? ""}</td><td className="l small-note">{dateTime(x.depart_at)}</td><td>{x.gps_km ?? x.km ?? ""}</td><td className="l"><Badge s={x.status} /></td></tr>)}
    </tbody></table></div>
    {open && <Modal title={t.data ? `Work ticket ${t.data.no}` : "Work ticket"} sub={t.data ? `${t.data.purpose} · ${t.data.target_kind.toLowerCase()} ${t.data.target} · asked by ${t.data.requested_by}` : ""} onClose={() => { setOpen(null); d.reload(); }}>
      {!t.data ? <Loading /> : <>
        <div className="grid g4" style={{ gap: 8, marginBottom: 10 }}><Stat label="Status" value={<Badge s={t.data.status} />} /><Stat label="Vehicle" value={t.data.reg_no ?? "—"} hint={t.data.driver ?? ""} />
          <Stat label="Odometer" value={t.data.odo_out != null ? `${n0(t.data.odo_out)} → ${t.data.odo_in != null ? n0(t.data.odo_in) : "…"}` : "—"} hint={t.data.km != null ? `${t.data.km} km` : ""} />
          <Stat label="GPS" value={t.data.gps_km != null ? `${t.data.gps_km} km` : "—"} hint={`${t.data.trips.length} trip(s) matched`} /></div>
        {t.data.status === "REQUESTED" && can(me, "approve") && <div className="card"><div className="grid g3" style={{ gap: 8 }}>
          <label>Vehicle<select value={ap.vehicle ?? ""} onChange={(e) => setAp({ ...ap, vehicle: e.target.value })}><option value="">choose…</option>{vs.data?.map((v) => <option key={v.id} value={v.reg_no}>{v.reg_no} {v.make} {v.model}</option>)}</select></label>
          <label>Driver<select value={ap.driver ?? ""} onChange={(e) => setAp({ ...ap, driver: e.target.value })}><option value="">choose…</option>{drv.data?.filter((x) => x.active).map((x) => <option key={x.username} value={x.username}>{x.full_name} (licence to {x.licence_expiry})</option>)}</select></label>
          <div style={{ display: "flex", gap: 8, alignItems: "end" }}><button onClick={() => act(() => post(`/fleet/tickets/${t.data.id}/approve`, ap), (r) => r.status === "APPROVED" ? "Approved" : r.message, () => t.reload())}>Approve</button>
            <button className="secondary" onClick={() => { const n = prompt("Why not?"); if (n) act(() => post(`/fleet/tickets/${t.data.id}/reject`, { note: n }), "Rejected", () => t.reload()); }}>Reject</button></div></div></div>}
        {["APPROVED", "OUT"].includes(t.data.status) && can(me, "add") && <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
          {t.data.status === "APPROVED" && <button onClick={() => { const o = prompt("Odometer out"); if (o) act(() => post(`/fleet/tickets/${t.data.id}/start`, { odometer: o }), "Out", () => t.reload()); }}>Record departure</button>}
          {t.data.status === "OUT" && <button onClick={() => { const o = prompt("Odometer in"); if (o) act(() => post(`/fleet/tickets/${t.data.id}/finish`, { odometer: o }), "Closed", () => t.reload()); }}>Record return</button>}
        </div>}
        {t.data.trips.length > 0 && <div style={{ marginTop: 10 }}><TripMap trips={t.data.trips.map((x: any) => ({ ...x, reg_no: t.data.reg_no }))} height={300} /></div>}
      </>}
    </Modal>}
    {nw && <Modal title="Ask for a trip" sub="The transport officer approves it with a vehicle and a driver; its kilometres are charged to what it is for." onClose={() => setNw(null)}>
      <div className="grid g3" style={{ gap: 8 }}>
        <label style={{ gridColumn: "span 3" }}>Purpose<input value={nw.purpose ?? ""} onChange={(e) => setNw({ ...nw, purpose: e.target.value })} /></label>
        <label>For<select value={nw.target_kind} onChange={(e) => setNw({ ...nw, target_kind: e.target.value })}>{Object.entries(opts.data?.targets ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
        <label>Reference (job, project, department, account)<input value={nw.target ?? ""} onChange={(e) => setNw({ ...nw, target: e.target.value })} /></label>
        <label>Destination<input value={nw.destination ?? ""} onChange={(e) => setNw({ ...nw, destination: e.target.value })} /></label>
        <label>Leaves<input type="datetime-local" value={nw.depart_at ?? ""} onChange={(e) => setNw({ ...nw, depart_at: e.target.value })} /></label>
        <label>Back by<input type="datetime-local" value={nw.return_by ?? ""} onChange={(e) => setNw({ ...nw, return_by: e.target.value })} /></label>
      </div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/fleet/tickets", nw), (r) => `${r.no} sent for approval`, () => { setNw(null); d.reload(); })}>Send</button>
    </Modal>}
  </>;
}

// ------------------------------------------------------------------ trips
function Trips() {
  const { me } = useAuth();
  const [f, setF] = useState({ vehicle: "", from: "", to: "" });
  const d = useApi<any[]>(`/fleet/trips?vehicle=${encodeURIComponent(f.vehicle)}&date_from=${f.from}&date_to=${f.to}`, [f]);
  const act = useAct();
  const upload = (file: File) => { const fd = new FormData(); fd.append("file", file); return act(() => post("/fleet/trips/import", fd), (r) => `${r.added} trip(s) added, ${r.duplicates} already held${r.unknown.length ? `; unknown: ${r.unknown.join(", ")}` : ""}`, d.reload); };
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
      <input placeholder="Vehicle" value={f.vehicle} onChange={(e) => setF({ ...f, vehicle: e.target.value.toUpperCase() })} style={{ width: 130 }} />
      <input type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /><input type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} />
      <div style={{ flex: 1 }} />
      {can(me, "add") && <><button className="secondary" onClick={() => act(() => post("/fleet/trips/pull", {}), (r) => r.error ? `Tracking platform: ${r.error}` : `${r.added} trip(s) from ${r.provider}`, d.reload)}>Pull from the tracking platform</button>
        <label className="button secondary" style={{ cursor: "pointer" }}>Import trips (CSV / Excel)<input type="file" accept=".csv,.xlsx" style={{ display: "none" }} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} /></label></>}
    </div>
    {d.data && d.data.length > 0 && <div style={{ marginBottom: 10 }}><TripMap trips={d.data.slice(0, 150)} height={340} /></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Vehicle</th><th className="l">Started</th><th className="l">Ended</th><th>km</th><th>Top speed</th><th>Idle (min)</th><th className="l">Ticket</th><th className="l">Source</th></tr></thead><tbody>
      {d.data?.map((t) => <tr key={t.id}><td className="l"><b>{t.reg_no}</b></td><td className="l">{dateTime(t.started_at)}</td><td className="l">{dateTime(t.ended_at)}</td><td>{n2(t.km)}</td>
        <td className={Number(t.max_speed) > 80 ? "bad" : ""}>{t.max_speed ?? ""}</td><td>{t.idle_min ?? ""}</td><td className="l mono small-note">{t.ticket_no ?? <span className="badge warn">no ticket</span>}</td><td className="l small-note">{t.source}</td></tr>)}
    </tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ fuel
function Fuel() {
  const { me } = useAuth();
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/fleet/fuel?status=${status}`, [status]);
  const [src, setSrc] = useState("CARD");
  const [man, setMan] = useState<any>(null);
  const act = useAct();
  const upload = (file: File) => { const fd = new FormData(); fd.append("file", file); fd.append("source", src);
    return act(() => post("/fleet/fuel/import", fd), (r) => `${r.batch}: ${r.added} purchase(s) posted, ${r.flagged} flagged, ${r.duplicates} already held`, d.reload); };
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
      <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option value="FLAGGED">Flagged</option><option value="CLEARED">Cleared</option><option value="OK">OK</option></select>
      <div style={{ flex: 1 }} />
      {can(me, "add") && <><select value={src} onChange={(e) => setSrc(e.target.value)}><option value="CARD">Fuel card statement</option><option value="PESAPAL">Pesapal Drive export</option></select>
        <label className="button secondary" style={{ cursor: "pointer" }}>Import fuel (CSV / Excel)<input type="file" accept=".csv,.xlsx" style={{ display: "none" }} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} /></label>
        <button className="secondary" onClick={() => setMan({})}>Enter a purchase</button></>}
    </div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">When</th><th className="l">Vehicle</th><th className="l">Station</th><th>Litres</th><th>KES</th><th>Odometer</th><th className="l">Checks</th><th className="l">Status</th><th></th></tr></thead><tbody>
      {d.data?.map((f) => <tr key={f.id}><td className="l">{dateTime(f.at)}</td><td className="l"><b>{f.reg_no}</b> <span className="small-note">{f.driver ?? ""}</span></td><td className="l small-note">{f.station ?? ""} · {f.source.toLowerCase()}</td>
        <td>{n2(f.litres)}</td><td>{n2(f.amount)}</td><td>{f.odometer ? n0(f.odometer) : ""}</td><td className="l">{(f.flags ?? []).map((x: string) => <span key={x} className="badge bad" style={{ marginRight: 4 }}>{FLAG[x] ?? x}</span>)}{f.clear_note ? <div className="small-note">{f.clear_note} — {f.cleared_by}</div> : null}</td>
        <td className="l"><Badge s={f.status} /></td><td>{f.status === "FLAGGED" && can(me, "add") && <button className="ghost small" onClick={() => { const n = prompt("Explanation"); if (n) act(() => post(`/fleet/fuel/${f.id}/clear`, { note: n }), "Cleared", d.reload); }}>Explain</button>}</td></tr>)}
    </tbody></table></div>
    {man && <Modal title="Enter a fuel purchase" sub="Bought otherwise than on a card (posted against the manual fuel account)." onClose={() => setMan(null)}>
      <div className="grid g3" style={{ gap: 8 }}>{[["reg_no", "Vehicle"], ["date", "When (YYYY-MM-DD HH:MM)"], ["litres", "Litres"], ["amount", "KES"], ["station", "Station"], ["odometer", "Odometer"], ["driver", "Driver"]].map(([k, l]) =>
        <label key={k}>{l}<input value={man[k] ?? ""} onChange={(e) => setMan({ ...man, [k]: e.target.value })} /></label>)}</div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/fleet/fuel", { ...man, source: "MANUAL" }), (r) => `${r.batch} posted${r.flagged ? " — flagged" : ""}`, () => { setMan(null); d.reload(); })}>Post</button>
    </Modal>}
  </>;
}

// ------------------------------------------------------------------ efficiency and costs
function Efficiency() {
  const [month, setMonth] = useState(thisMonth());
  const d = useApi<any>(`/fleet/efficiency?month=${month}-01`, [month]);
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><span className="small-note">Month</span><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
      <span className="small-note">Litres bought against kilometres driven; more than {d.data?.tolerance_pct ?? 10} % over the expected consumption raises an alert.</span></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Vehicle</th><th>km</th><th>Litres</th><th>KES</th><th>L/100 km</th><th>Expected</th><th>Expected litres</th><th>Over</th><th>Flagged</th></tr></thead><tbody>
      {d.data?.rows.filter((r: any) => Number(r.km) || Number(r.litres)).map((r: any) => <tr key={r.reg_no}><td className="l"><b>{r.reg_no}</b> <span className="small-note">{r.make} {r.model}</span></td><td>{n0(r.km)}</td><td>{n0(r.litres)}</td><td>{n0(r.amount)}</td>
        <td>{r.actual_l100 ?? "—"}</td><td>{r.expected_l100 ?? "—"}</td><td>{r.expected_litres ?? "—"}</td><td className={r.over ? "bad" : ""}>{r.over_pct != null ? `${r.over_pct}%` : r.litres > 0 ? "no km" : ""}</td><td>{r.flagged || ""}</td></tr>)}
    </tbody></table></div>
  </>;
}

function Costs() {
  const { me } = useAuth();
  const [month, setMonth] = useState(thisMonth());
  const d = useApi<any>(`/fleet/costs?month=${month}-01`, [month]);
  const [run, setRun] = useState<any>(null);
  const r = useApi<any>(run ? `/fleet/allocations/${run}` : null, [run]);
  const act = useAct();
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}><span className="small-note">Month</span><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
      <div style={{ flex: 1 }} />{can(me, "add") && <button onClick={() => act(() => post("/fleet/allocations", { month: `${month}-01` }), (x) => `${x.run_no}: KES ${n0(x.total)} to charge, waiting for approval`, (x) => { d.reload(); setRun(x.id); })}>Prepare the month's allocation</button>}</div>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Vehicle</th><th>Fuel</th><th>Repairs</th><th>Insurance</th><th>Depreciation</th><th>Cost</th><th>km</th><th>KES per km</th></tr></thead><tbody>
      {d.data?.rates.filter((x: any) => Number(x.pool) || Number(x.km)).map((x: any) => <tr key={x.reg_no}><td className="l"><b>{x.reg_no}</b> <span className="small-note">{x.kind.toLowerCase()}</span></td><td>{n0(x.fuel)}</td><td>{n0(x.repairs)}</td><td>{n0(x.insurance)}</td><td>{n0(x.depreciation)}</td>
        <td><b>{n0(x.pool)}</b></td><td>{n0(x.km)}</td><td>{x.rate != null ? n2(x.rate) : "—"}</td></tr>)}
    </tbody></table></div>
    <h3>Allocations</h3>
    <div className="card" style={{ padding: 0 }}><table><tbody>{d.data?.runs.map((x: any) => <tr key={x.id} className="click" onClick={() => setRun(x.id)}><td className="l mono">{x.run_no}</td><td className="l">{String(x.period).slice(0, 7)}</td><td>{n0(x.total)}</td><td className="l small-note">{x.created_by}{x.approved_by ? ` · ${x.approved_by}` : ""}</td><td className="l"><Badge s={x.status} /></td></tr>)}</tbody></table></div>
    {run && r.data && <Modal title={`Allocation ${r.data.run_no}`} sub={`${String(r.data.period).slice(0, 7)} · KES ${n0(r.data.total)} · prepared by ${r.data.created_by}`} onClose={() => { setRun(null); d.reload(); }}>
      <table><thead><tr><th className="l">Ticket</th><th className="l">Vehicle</th><th className="l">Charged to</th><th>km</th><th>Rate</th><th>KES</th></tr></thead><tbody>
        {r.data.lines.map((l: any) => <tr key={l.ticket}><td className="l mono">{l.ticket}</td><td className="l">{l.reg_no}</td><td className="l">{l.target_kind.toLowerCase()} {l.target}</td><td>{l.km}</td><td>{n2(l.rate)}</td><td>{n2(l.amount)}</td></tr>)}
      </tbody></table>
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}><Badge s={r.data.status} />
        {r.data.status === "DRAFT" && can(me, "approve") && <button onClick={() => act(() => post(`/fleet/allocations/${r.data.id}/approve`, {}), (x) => x.status === "POSTED" ? "Posted" : x.message, () => r.reload())}>Approve and post</button>}
        {r.data.status === "DRAFT" && can(me, "add") && <button className="ghost" onClick={() => act(() => post(`/fleet/allocations/${r.data.id}/cancel`), "Cancelled", () => r.reload())}>Cancel</button>}
        {r.data.status === "POSTED" && can(me, "add") && <button className="secondary" onClick={() => { const why = prompt("Why reverse?"); if (why) act(() => post(`/fleet/allocations/${r.data.id}/reverse`, { reason: why }), "Reversed", () => r.reload()); }}>Reverse</button>}</div>
    </Modal>}
  </>;
}

// ------------------------------------------------------------------ drivers, incidents, settings
function Drivers() {
  const { me } = useAuth();
  const d = useApi<any[]>("/fleet/drivers");
  const [f, setF] = useState<any>(null);
  const act = useAct();
  const today = new Date().toISOString().slice(0, 10);
  return <>
    <div style={{ display: "flex", marginBottom: 10 }}><div style={{ flex: 1 }} />{can(me, "add") && <button onClick={() => setF({ active: true })}>Add a driver</button>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Driver</th><th className="l">User</th><th className="l">Phone</th><th className="l">Licence</th><th className="l">Classes</th><th className="l">Expires</th><th></th></tr></thead><tbody>
      {d.data?.map((x) => <tr key={x.username} className={x.active ? "" : "muted"}><td className="l"><b>{x.full_name}</b></td><td className="l mono small-note">{x.username}</td><td className="l">{x.phone ?? ""}</td><td className="l">{x.licence_no ?? ""}</td><td className="l">{x.licence_classes ?? ""}</td>
        <td className={`l ${!x.licence_expiry || x.licence_expiry < today ? "bad" : ""}`}>{x.licence_expiry ?? "—"}</td><td>{can(me, "add") && <button className="ghost small" onClick={() => setF(x)}>Edit</button>}</td></tr>)}
    </tbody></table></div>
    {f && <Modal title={f.username ? f.full_name ?? "Driver" : "Add a driver"} onClose={() => setF(null)}>
      <div className="grid g3" style={{ gap: 8 }}>{[["username", "User name"], ["full_name", "Full name"], ["phone", "Phone"], ["licence_no", "Licence number"], ["licence_classes", "Classes"]].map(([k, l]) =>
        <label key={k}>{l}<input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>)}
        <label>Licence expires<input type="date" value={f.licence_expiry ?? ""} onChange={(e) => setF({ ...f, licence_expiry: e.target.value })} /></label>
        <label className="check"><input type="checkbox" checked={f.active !== false} onChange={(e) => setF({ ...f, active: e.target.checked })} /> Active</label></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/fleet/drivers", f), "Saved", () => { setF(null); d.reload(); })}>Save</button>
    </Modal>}
  </>;
}

function Incidents() {
  const { me } = useAuth();
  const d = useApi<any[]>("/fleet/incidents");
  const act = useAct();
  return <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">No.</th><th className="l">Vehicle</th><th className="l">What</th><th className="l">When</th><th className="l">Police OB</th><th>Estimate</th><th>Cost</th><th>Recovered</th><th className="l">Status</th><th></th></tr></thead><tbody>
    {d.data?.map((i) => <tr key={i.id}><td className="l mono small-note">{i.no}</td><td className="l"><b>{i.reg_no}</b></td><td className="l">{i.kind.toLowerCase()}: {i.description}<div className="small-note">{i.place ?? ""}{i.driver ? ` · ${i.driver}` : ""}</div></td>
      <td className="l small-note">{dateTime(i.occurred_at)}</td><td className="l small-note">{i.police_ob ?? ""}</td><td>{i.estimate ? n0(i.estimate) : ""}</td><td>{i.actual ? n0(i.actual) : ""}</td><td>{i.recovered ? n0(i.recovered) : ""}</td><td className="l"><Badge s={i.status} /></td>
      <td>{i.status === "OPEN" && can(me, "add") && <button className="ghost small" onClick={() => { const a = prompt("Final cost (KES)"); if (a !== null) act(() => post(`/fleet/incidents/${i.id}/close`, { actual: a || null, recovered: prompt("Recovered from the insurer (KES)") || null, days_off_road: prompt("Days off the road") || null }), "Closed", d.reload); }}>Close</button>}</td></tr>)}
  </tbody></table></div>;
}

function Settings() {
  const { me } = useAuth();
  const s = useApi<any>("/fleet/settings");
  const [f, setF] = useState<any>(null);
  const act = useAct();
  const v = f ?? s.data;
  if (!v) return <Loading />;
  const L: Record<string, string> = { vehicle_dimension: "Ledger dimension for the vehicle", fuel_account: "Fuel and oil", repairs_account: "Repairs, service and tyres", insurance_account: "Insurance and licences",
    card_account: "Fuel cards payable", pesapal_account: "Pesapal Drive wallet", manual_account: "Fuel bought otherwise", job_account: "Charged to jobs and repairs", dept_account: "Charged to departments",
    exhauster_account: "Exhauster trips", project_account: "Projects (work in progress)", recovered_account: "Fleet costs recovered", no_trip_hours: "Flag fuel with no trip within (hours)",
    over_consumption_pct: "Alert above expected consumption by (%)", tank_tolerance_pct: "Tank sensor tolerance (%)", service_warning_km: "Service due soon within (km)", expiry_warning_days: "Documents expiring within (days)" };
  return <div className="card" style={{ maxWidth: 760 }}><div className="grid g2" style={{ gap: 8 }}>
    {Object.keys(L).map((k) => <label key={k}>{L[k]}<input value={v[k] ?? ""} onChange={(e) => setF({ ...v, [k]: e.target.value })} /></label>)}</div>
    {can(me, "edit") && <button style={{ marginTop: 10 }} disabled={!f} onClick={() => act(() => put("/fleet/settings", Object.fromEntries(Object.entries(f).filter(([k, x]) => x !== s.data[k]))), "Saved", () => { setF(null); s.reload(); })}>Save</button>}
  </div>;
}
