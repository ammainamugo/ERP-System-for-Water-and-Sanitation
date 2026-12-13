import { useCallback, useEffect, useMemo, useState } from "react";
import { get, post, qs } from "../api";
import { useAuth } from "../auth";
import { kes, month, n0 } from "../format";
import { directions, PhotoInput, position } from "./common";
import MapView, { Pt } from "./MapView";
import { SurveyForm } from "./Connections";
import { Approvals, Cases, deviceId, Me, RouteBookCard, Tasks } from "./FieldMore";
import FieldAssets from "./FieldAssets";
import { FieldMaterials, FieldStores } from "./FieldStores";
import FieldTrips from "./FieldTrips";
import FieldPeople from "./FieldPeople";
import FieldPlant from "./FieldPlant";
import FieldWork from "./FieldWork";
import FieldDashboard from "./FieldDashboard";

/* Phone app for field staff. What each person sees follows their profile: meter readers get routes and readings,
   technicians their installation jobs, disconnection officers their orders, credit staff the payment prompt and
   promises. Everyone with account rights can look up an account, share its bill and statement, and get directions.
   Readings and field results are saved on the phone when there is no network and sent when it returns. */

type Q = { id: string; url: string; body: any; label: string; at: string };
const ls = { get: (k: string, d: any) => { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch { return d; } },
  set: (k: string, v: any) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage full */ } } };
const isNet = (m: string) => /fetch|network|Failed|Load failed/i.test(m);

/** v4.10: every screen of the staff app carries a title and a one-line caption, like the back office pages. */
const CAPTIONS: Record<string, [string, string]> = {
  home: ["Home", "Today's work, what is waiting to be sent and your shortcuts."],
  read: ["Meter readings", "Your route book for the cycle: read, photograph and send (volumes in m³)."],
  reread: ["Re-reads & verifications", "Readings the office asked you to check again, nearest first."],
  cases: ["Cases", "Customer care tickets assigned to you."],
  cut: ["Orders", "Disconnection and reconnection orders for your zones (amounts in KES)."],
  tasks: ["Tasks", "Work steps on tickets that need you."],
  approve: ["Approvals", "Requests waiting for your decision."],
  survey: ["Surveys", "New connection surveys: site details, GPS point and materials."],
  fix: ["Repairs", "Leaks, bursts and meter repairs with the materials used."],
  jobs: ["Meter jobs", "Meters to install or replace, with the serial from the store."],
  look: ["Account lookup", "Balance, bill, statement and directions for any account."],
  map: ["Map", "Meters near you; tap one for directions inside the app."],
  materials: ["Materials", "Ask the store for fittings for a job; the job's cost shows as soon as they are issued."],
  dashboard: ["Dashboard", "The numbers for my role; tap one for the records behind it."],
  myhr: ["My HR", "Payslips and P9, leave with a relief officer, changes to my details (HR approves)."],
  plant: ["Plant log", "The works' daily log by 10:00 (kept on the phone when offline) and water-quality tests."],
  work: ["Work", "My work orders and exhauster trips: photos, GPS, hours and findings."],
  trips: ["Trips", "Ask for a vehicle; drivers record the odometer when leaving and when back."],
  stores: ["Stores", "Issue requests by scanning bin labels and meter serials (KES at cost)."],
  assets: ["Assets", "Scan an asset's QR label: cost, age, book value; verify it in a count with GPS and a photo."],
  me: ["Me", "Your profile, this phone and items waiting to be sent."],
};

export default function Field() {
  const { me, signOut } = useAuth();
  const assetTag = new URLSearchParams(location.search).get("asset");          // a QR label scanned with the phone's own camera
  const [tab, setTab] = useState(assetTag ? "assets" : "home");
  const [home, setHome] = useState<any>(ls.get("f_home", null));
  const [online, setOnline] = useState(navigator.onLine);
  const [queue, setQueue] = useState<Q[]>(ls.get("f_queue", []));
  const [msg, setMsg] = useState("");
  const [mobile, setMobile] = useState<any>(ls.get("f_mobile", null));
  const [blocked, setBlocked] = useState("");
  useEffect(() => ls.set("f_queue", queue), [queue]);
  const loadHome = useCallback(() => {
    // a manager on the phone may have no field-work rights at all: the app then shows only cases, approvals and tasks
    get("/cis/field/home").then((h) => { setHome(h); ls.set("f_home", h); }).catch((e) => { if (e.status === 403) setHome({ can: {}, disconnections: {} }); });
    get("/mobile/home").then((m) => { setMobile(m); ls.set("f_mobile", m); setBlocked(""); }).catch((e) => { if (e.status === 403) setBlocked(e.message); });
  }, []);
  const sync = useCallback(async () => {
    const items: Q[] = ls.get("f_queue", []);
    const left: Q[] = [];
    for (const it of items) {
      try { await post(it.url, it.body); } catch (e: any) { if (isNet(e.message)) left.push(it); else setMsg(`${it.label}: ${e.message}`); }
    }
    setQueue(left); loadHome();
  }, [loadHome]);
  useEffect(() => {
    const app = !location.pathname.startsWith("/field");          // the employee app on its own port is served at "/"
    try { navigator.serviceWorker?.register(app ? "/staff-sw.js" : "/field-sw.js"); } catch { /* not supported */ }
    const link = document.createElement("link"); link.rel = "manifest"; link.href = app ? "/staff.webmanifest" : "/field.webmanifest"; document.head.appendChild(link);
    // the phone registers first: the staff app refuses data to a phone it does not know (v4.11.1)
    post("/mobile/device", { device_id: deviceId(), label: navigator.userAgent.slice(0, 80), platform: (navigator as any).platform ?? "" })
      .then(() => loadHome())
      .catch((e) => { if (e.status === 403) setBlocked(e.message); else loadHome(); });
    const on = () => { setOnline(true); sync(); }, off = () => setOnline(false);
    window.addEventListener("online", on); window.addEventListener("offline", off);
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); link.remove(); };
  }, []);
  /** Send now, or keep on the phone if there is no network. */
  const send = async (url: string, body: any, label: string): Promise<any> => {
    if (!navigator.onLine) { setQueue((q) => [...q, { id: crypto.randomUUID?.() ?? String(Date.now()), url, body, label, at: new Date().toISOString() }]); return { queued: true }; }
    try { return await post(url, body); }
    catch (e: any) { if (isNet(e.message)) { setQueue((q) => [...q, { id: String(Date.now()), url, body, label, at: new Date().toISOString() }]); return { queued: true }; } throw e; }
  };
  const can = home?.can ?? {};
  const f = mobile?.features ?? {};
  const tabs: [string, string, boolean][] = [["home", "Home", true], ["read", "Read", !!can.read], ["reread", "Re-reads", !!can.read], ["cases", "Cases", !!f.cases],
    ["cut", "Orders", !!can.disconnect], ["tasks", "Tasks", !!f.tasks], ["approve", "Approve", !!f.approvals], ["survey", "Survey", !!can.survey], ["fix", "Repairs", !!can.repair],
    ["jobs", "Jobs", !!can.install], ["look", "Look up", !!can.accounts], ["map", "Map", !!can.map], ["materials", "Materials", !!f.materials], ["stores", "Stores", !!f.stores], ["trips", "Trips", !!f.trips], ["plant", "Plant", !!f.plant], ["work", "Work", !!f.work], ["myhr", "HR", !!f.myhr], ["dashboard", "Numbers", !!f.dashboard], ["assets", "Assets", !!f.assets], ["me", "Me", true]];
  if (blocked) return <div className="field"><div className="field-body"><div className="callout warn" style={{ marginTop: 40 }}><b>{blocked}</b></div>
    <button className="secondary" style={{ width: "100%" }} onClick={signOut}>Sign out</button></div></div>;
  return (
    <div className="field">
      <div className="field-top">
        <div><b>{me?.full_name}</b><div className="small-note">{me?.profile}</div></div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}><span className={`badge ${online ? "ok" : "warn"}`}>{online ? "online" : "offline"}</span>
          <button className="ghost small" onClick={signOut}>Sign out</button></div>
      </div>
      {queue.length > 0 && <div className="callout warn">{queue.length} item(s) saved on this phone, waiting to be sent. <button className="small" disabled={!online} onClick={sync}>Send now</button></div>}
      {msg && <div className="callout info" onClick={() => setMsg("")}>{msg}</div>}
      <div className="field-body">
        {CAPTIONS[tab] && <div className="field-cap"><h1>{CAPTIONS[tab][0]}</h1><div className="sub">{CAPTIONS[tab][1]}</div></div>}
        {tab === "home" && <Home home={home} mobile={mobile} go={setTab} queue={queue.length} />}
        {tab === "cases" && <Cases send={send} />}
        {tab === "approve" && <Approvals />}
        {tab === "tasks" && <Tasks />}
        {tab === "me" && <Me mobile={mobile} queue={queue.length} signOut={signOut} />}
        {tab === "read" && <Readings period={home?.cycle?.status !== "BILLED" ? home?.cycle?.period : null} send={send} />}
        {tab === "survey" && <Surveys />}
        {tab === "fix" && <Repairs send={send} />}
        {tab === "jobs" && <Jobs send={send} />}
        {tab === "reread" && <Rereads send={send} />}
        {tab === "cut" && <Orders send={send} />}
        {tab === "look" && <Lookup can={can} />}
        {tab === "map" && <FieldMap />}
        {tab === "assets" && <FieldAssets send={send} initial={assetTag} />}
        {tab === "materials" && <FieldMaterials />}
        {tab === "stores" && <FieldStores />}
        {tab === "trips" && <FieldTrips />}
        {tab === "myhr" && <FieldPeople />}
        {tab === "dashboard" && <FieldDashboard />}
        {tab === "plant" && <FieldPlant send={send} />}
        {tab === "work" && <FieldWork />}
      </div>
      <nav className="field-nav">{tabs.filter((t) => t[2]).map(([k, l]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</nav>
    </div>
  );
}

function Home({ home, mobile, go, queue }: { home: any; mobile: any; go: (t: string) => void; queue: number }) {
  if (!home) return <p>Loading…</p>;
  const c = home.can;
  const m = mobile?.counts ?? {}, f = mobile?.features ?? {};
  return (
    <div className="tiles">
      {f.read && m.routes && Number(m.routes.routes) > 0 && <button onClick={() => go("read")}><b>{n0(m.routes.done)}/{n0(m.routes.meters)}</b><span>meters read on my {m.routes.routes} route(s)</span></button>}
      {f.cases && m.cases && <button onClick={() => go("cases")}><b>{n0(m.cases.n)}</b><span>collection case(s) for me today · {kes(m.cases.overdue)}</span></button>}
      {f.approvals && <button onClick={() => go("approve")}><b>{n0(m.approvals ?? 0)}</b><span>waiting for my approval</span></button>}
      {f.tasks && <button onClick={() => go("tasks")}><b>{n0(m.tasks ?? 0)}</b><span>customer-care task(s)</span></button>}
      {f.read && m.rereads > 0 && <button onClick={() => go("reread")}><b>{n0(m.rereads)}</b><span>re-read / verification job(s)</span></button>}
      {c.read && <button onClick={() => go("read")}><b>Readings</b><span>{home.cycle ? `${month(home.cycle.period)} · ${home.cycle.status.toLowerCase()}` : "no month open"}</span></button>}
      {c.survey && <button onClick={() => go("survey")}><b>{home.surveys}</b><span>new connection survey(s) assigned to you</span></button>}
      {c.repair && <button onClick={() => go("fix")}><b>{home.repairs ?? 0}</b><span>complaint(s) / incident(s) to attend to</span></button>}
      {c.install && <button onClick={() => go("jobs")}><b>{home.jobs}</b><span>meter job(s) assigned to you</span></button>}
      {c.disconnect && <button onClick={() => go("cut")}><b>{(home.disconnections.ORDERED ?? 0) + (home.disconnections.RECONNECT ?? 0)}</b><span>{home.disconnections.ORDERED ?? 0} to disconnect · {home.disconnections.RECONNECT ?? 0} to reconnect</span></button>}
      {c.accounts && <button onClick={() => go("look")}><b>Look up</b><span>balance, bill, statement, directions{c.collect ? ", payment prompt" : ""}</span></button>}
      {c.map && <button onClick={() => go("map")}><b>Map</b><span>meters near you</span></button>}
      <div className="small-note" style={{ gridColumn: "1 / -1" }}>{queue ? `${queue} item(s) waiting to be sent.` : "Everything is sent."} Add this page to your home screen to use it like an app.</div>
    </div>
  );
}

// ------------------------------------------------------------------ readings
type Acc = { acc_no: string; name: string; meter_no: string; plot_no?: string; landmark?: string; latitude?: number; longitude?: number; meter_role: string; reading_status?: string | null; collect_contact?: boolean };

function Readings({ period, send }: { period: string | null; send: (u: string, b: any, l: string) => Promise<any> }) {
  const [routes, setRoutes] = useState<any[]>(ls.get("f_routes", []));
  const [route, setRoute] = useState<string>(ls.get("f_route", ""));
  const [list, setList] = useState<Acc[]>(ls.get("f_list", []));
  const [done, setDone] = useState<Record<string, string>>(ls.get("f_done", {}));
  const [q, setQ] = useState("");
  const [cur, setCur] = useState<Acc | null>(null);
  useEffect(() => ls.set("f_done", done), [done]);
  useEffect(() => { get(`/cis/routes?${qs({ mine: 1, period })}`).then((r) => { setRoutes(r); ls.set("f_routes", r); }).catch(() => {}); }, [period]);
  const load = async (rt: string) => {
    setRoute(rt); ls.set("f_route", rt);
    if (!rt || !period) return;
    try { const l = await get<Acc[]>(`/cis/routes/${encodeURIComponent(rt)}?${qs({ period, mine: 1 })}`); setList(l); ls.set("f_list", l);
      const d: Record<string, string> = {}; l.forEach((a) => { if (a.reading_status) d[a.acc_no] = "sent"; }); setDone(d); } catch { /* keep the saved list */ }
  };
  const shown = useMemo(() => list.filter((a) => !q || a.acc_no.includes(q) || a.name.toLowerCase().includes(q.toLowerCase()) || (a.meter_no ?? "").includes(q)), [list, q]);
  if (!period) return <p>No reading month is open. Ask the billing office to open it.</p>;
  if (cur) return <Capture acc={cur} period={period} send={send} onDone={(s) => { setDone({ ...done, [cur.acc_no]: s }); setCur(null); }} onBack={() => setCur(null)} />;
  return (
    <>
      {!route && <RouteBookCard onPick={load} />}
      <label className="f">Route<select value={route} onChange={(e) => load(e.target.value)}><option value="">Choose your route…</option>
        {routes.map((r) => <option key={r.zone + r.route} value={r.route}>{r.zone} · {r.route} ({r.n})</option>)}</select></label>
      {route && <>
        <div style={{ display: "flex", gap: 8, margin: "8px 0" }}><input style={{ flex: 1 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search account, name or meter" />
          <button className="secondary small" onClick={() => load(route)}>Refresh</button></div>
        <div className="small-note">{list.filter((a) => !done[a.acc_no]).length} of {list.length} left · {month(period)}</div>
        <ul className="field-list">{shown.map((a) => <li key={a.acc_no} onClick={() => setCur(a)} className={done[a.acc_no] ? "done" : ""}>
          <div><b>{a.acc_no}</b> · {a.name}<div className="small-note">Meter {a.meter_no ?? "–"}{a.plot_no ? ` · plot ${a.plot_no}` : ""}{a.landmark ? ` · ${a.landmark}` : ""}{a.collect_contact ? <span className="badge info" style={{ marginLeft: 6 }}>ask for mobile</span> : null}</div></div>
          <span className={`badge ${done[a.acc_no] === "saved" ? "warn" : done[a.acc_no] ? "ok" : ""}`}>{done[a.acc_no] ?? "to read"}</span></li>)}</ul>
      </>}
    </>
  );
}

function Capture({ acc, period, send, onDone, onBack }: { acc: Acc; period: string; send: (u: string, b: any, l: string) => Promise<any>; onDone: (s: string) => void; onBack: () => void }) {
  const [rdg, setRdg] = useState("");
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [mobile, setMobile] = useState("");
  const [photo, setPhoto] = useState<string | null>(null);
  const [gps, setGps] = useState<GeolocationPosition | null>(null);
  const [recheck, setRecheck] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [uuid] = useState(() => crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`);
  const [serial, setSerial] = useState("");
  const [obs, setObs] = useState<string[]>([]);
  const [gpsReason, setGpsReason] = useState("");
  const codes: Record<string, string> = ls.get("f_codes", {});
  const far = gps && acc.latitude && acc.longitude ? distM(gps.coords.latitude, gps.coords.longitude, Number(acc.latitude), Number(acc.longitude)) : null;
  useEffect(() => { position().then(setGps); if (!Object.keys(codes).length) get("/cis/status").then((s) => ls.set("f_codes", s.exceptions)).catch(() => {}); }, []);
  const save = async (confirmed = false) => {
    setErr(""); setBusy(true);
    const body = { period, acc_no: acc.acc_no, cur_rdg: rdg === "" ? null : Number(rdg), exception_code: code || null, note, photo, meter_no: acc.meter_no,
      latitude: gps?.coords.latitude, longitude: gps?.coords.longitude, gps_accuracy: gps?.coords.accuracy, captured_at: new Date().toISOString(), confirmed: confirmed || !navigator.onLine, source: "FIELD",
      client_uuid: uuid, scanned_serial: serial || undefined, observations: obs, gps_reason: gpsReason || undefined, device: navigator.userAgent.slice(0, 80) };
    try {
      if (mobile.trim()) await send(`/cis/field/account/${acc.acc_no}/contact`, { mobile }, `${acc.acc_no} mobile`);
      const r = await send("/cis/readings", body, `${acc.acc_no} reading`);
      if (r.recheck) { setRecheck(r.message); setRdg(""); setBusy(false); return; }     // blind re-entry: type it again from scratch
      onDone(r.queued ? "saved" : r.status === "FLAGGED" ? "review" : "sent");
    } catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  return (
    <div>
      <button className="ghost small" onClick={onBack}>← Route list</button>
      <h2 style={{ margin: "6px 0 2px" }}>{acc.acc_no}</h2><div>{acc.name}</div>
      <div className="small-note">Meter <b>{acc.meter_no ?? "–"}</b>{acc.plot_no ? ` · plot ${acc.plot_no}` : ""}{acc.landmark ? ` · ${acc.landmark}` : ""}</div>
      {acc.latitude ? <a className="small-note" href={directions(acc.latitude, acc.longitude!)} target="_blank" rel="noreferrer">Directions to the meter</a> : null}
      {recheck ? <div className="callout warn" style={{ marginTop: 12 }}><b>{recheck}</b>
        <label className="f" style={{ marginTop: 8 }}>Reading<input inputMode="decimal" value={rdg} onChange={(e) => setRdg(e.target.value.replace(/[^\d.]/g, ""))} /></label>
        <button style={{ marginTop: 8, width: "100%" }} disabled={busy || rdg === ""} onClick={() => save(true)}>Confirm this reading</button></div> : <>
        <label className="f" style={{ marginTop: 12 }}>Meter reading<input inputMode="decimal" autoFocus value={rdg} disabled={!!code} onChange={(e) => setRdg(e.target.value.replace(/[^\d.]/g, ""))} style={{ fontSize: 28, letterSpacing: 2 }} /></label>
        <label className="f">…or why it could not be read<select value={code} onChange={(e) => { setCode(e.target.value); if (e.target.value) setRdg(""); }}><option value="">–</option>
          {Object.entries(codes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <PhotoInput label="Photo of the meter dial (required)" value={photo} onChange={setPhoto} />
        <label className="f">Meter serial on the meter (scan or type)<input value={serial} onChange={(e) => setSerial(e.target.value.toUpperCase())} placeholder={`expected ${acc.meter_no ?? "–"}`} /></label>
        {far !== null && far > 30 && <label className="f">You are {Math.round(far)} m from the meter's recorded position — why?<select value={gpsReason} onChange={(e) => setGpsReason(e.target.value)}>
          <option value="">Choose…</option><option>Meter moved / new position</option><option>Recorded position is wrong</option><option>Read from a distance (gate locked)</option><option>Poor GPS signal</option></select></label>}
        <div className="small-note" style={{ marginTop: 6 }}>Seen at the meter</div>
        <div className="chips" style={{ margin: "4px 0 8px" }}>{Object.entries(OBS).map(([k, l]) => <button key={k} type="button" className={`chip ${obs.includes(k) ? "on" : ""}`} onClick={() => setObs(obs.includes(k) ? obs.filter((x) => x !== k) : [...obs, k])}>{l}</button>)}</div>
        {acc.collect_contact && <div className="callout info" style={{ margin: "8px 0 0" }}>Credit control has no mobile number for this customer: please ask for one — it lets us send bills and reminders instead of visiting.</div>}
        <label className="f">Customer's mobile (if you can get it)<input inputMode="tel" value={mobile} onChange={(e) => setMobile(e.target.value)} placeholder="07xx xxx xxx" /></label>
        <label className="f">Note<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
        <div className="small-note" style={{ margin: "6px 0" }}>{gps ? `GPS ±${Math.round(gps.coords.accuracy)} m` : "Getting GPS position…"} <button className="ghost small" onClick={() => position().then(setGps)}>Retry</button></div>
        {err && <div className="err">{err}</div>}
        <button className="big" disabled={busy || (rdg === "" && !code) || !photo || (far !== null && far > 30 && !gpsReason)} onClick={() => save(false)}>{navigator.onLine ? "Save reading" : "Save on phone (offline)"}</button></>}
    </div>
  );
}

const OBS: Record<string, string> = { LEAK_AT_METER: "Leak at meter", ILLEGAL_SUSPECTED: "Illegal connection?", METER_REVERSED: "Meter fitted backwards",
  NEW_STRUCTURE: "New structure / more houses", CHAMBER_DAMAGED: "Chamber damaged" };
function distM(a: number, b: number, c: number, d: number) {
  const r = (x: number) => x * Math.PI / 180, dp = r(c - a), dl = r(d - b);
  const h = Math.sin(dp / 2) ** 2 + Math.cos(r(a)) * Math.cos(r(c)) * Math.sin(dl / 2) ** 2;
  return 6371000 * 2 * Math.asin(Math.sqrt(h));
}

// ------------------------------------------------------------------ re-reads and verifications assigned to me
function Rereads({ send }: { send: (u: string, b: any, l: string) => Promise<any> }) {
  const [rows, setRows] = useState<any[]>(ls.get("f_rereads", []));
  const [cur, setCur] = useState<any>(null);
  const [f, setF] = useState<any>({});
  const [gps, setGps] = useState<GeolocationPosition | null>(null);
  const [err, setErr] = useState("");
  const load = () => get("/cis/field-jobs?mine=true").then((d) => { setRows(d.rows); ls.set("f_rereads", d.rows); }).catch(() => {});
  useEffect(() => { load(); }, []);
  useEffect(() => { if (cur) { position().then(setGps); setF({ checklist: {} }); setErr(""); } }, [cur]);
  const codes: Record<string, string> = ls.get("f_codes", {});
  if (cur) return (
    <div>
      <button className="ghost small" onClick={() => setCur(null)}>← My jobs</button>
      <h2 style={{ margin: "6px 0 2px" }}>{cur.kind === "REREAD" ? "Re-read" : "Verification"} · {cur.acc_no}</h2>
      <div>{cur.name}</div><div className="small-note">Meter <b>{cur.meter_no ?? "–"}</b>{cur.landmark ? ` · ${cur.landmark}` : ""} · {cur.reason}</div>
      {cur.latitude ? <a className="small-note" href={directions(cur.latitude, cur.longitude)} target="_blank" rel="noreferrer">Directions</a> : null}
      <label className="f" style={{ marginTop: 12 }}>Meter reading (read it fresh — the earlier value is not shown)<input inputMode="decimal" value={f.cur_rdg ?? ""} disabled={!!f.exception_code} onChange={(e) => setF({ ...f, cur_rdg: e.target.value.replace(/[^\d.]/g, "") })} style={{ fontSize: 26 }} /></label>
      {cur.kind === "REREAD" && <label className="f">…or still could not read<select value={f.exception_code ?? ""} onChange={(e) => setF({ ...f, exception_code: e.target.value || undefined, cur_rdg: "" })}><option value="">–</option>
        {Object.entries(codes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
      {cur.kind === "VERIFY" && <>
        <label className="f">Outcome<select value={f.outcome ?? ""} onChange={(e) => setF({ ...f, outcome: e.target.value })}><option value="">Choose…</option>
          {[["CONFIRMED", "Reading confirmed"], ["CORRECTED", "Reading corrected"], ["METER_FAULTY", "Meter faulty"], ["LEAK", "Leak after the meter"], ["TAMPER", "Tamper / illegal use"], ["NO_ACCESS", "No access"]].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        {[["meter_condition", "Meter condition"], ["running_or_stuck", "Running or stuck"], ["seal_intact", "Seal intact?"], ["bypass_or_illegal", "Bypass / illegal connection?"], ["house_count", "Number of houses"]].map(([k, l]) =>
          <label key={k} className="f">{l}<input value={f.checklist?.[k] ?? ""} onChange={(e) => setF({ ...f, checklist: { ...f.checklist, [k]: e.target.value } })} /></label>)}</>}
      <PhotoInput label="Close-up photo of the register" value={f.photo ?? null} onChange={(v) => setF({ ...f, photo: v })} />
      <label className="f">Notes<input value={f.notes ?? ""} onChange={(e) => setF({ ...f, notes: e.target.value })} /></label>
      {err && <div className="err">{err}</div>}
      <button className="big" disabled={!f.photo || (!f.cur_rdg && !f.exception_code && !f.outcome)} onClick={async () => {
        setErr("");
        try { await send(`/cis/field-jobs/${cur.id}/complete`, { ...f, cur_rdg: f.cur_rdg === "" ? undefined : f.cur_rdg, latitude: gps?.coords.latitude, longitude: gps?.coords.longitude, gps_accuracy: gps?.coords.accuracy,
          captured_at: new Date().toISOString(), client_uuid: crypto.randomUUID?.() }, `${cur.kind.toLowerCase()} ${cur.acc_no}`); setCur(null); load(); }
        catch (e: any) { setErr(e.message); }
      }}>Save result</button>
    </div>
  );
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><b>My re-reads & verifications</b><button className="secondary small" onClick={load}>Refresh</button></div>
      {!rows.length ? <p className="muted">Nothing assigned to you.</p> : <ul className="field-list">{rows.map((j) => <li key={j.id} onClick={() => setCur(j)}>
        <div><b>{j.acc_no}</b> · {j.name}<div className="small-note">{j.kind === "REREAD" ? "Re-read" : "Verification"} · {j.reason} · due {String(j.due_at).slice(0, 10)}</div></div>
        <span className={`badge ${j.overdue ? "bad" : ""}`}>{j.overdue ? "overdue" : "to do"}</span></li>)}</ul>}
    </>
  );
}

// ------------------------------------------------------------------ installation jobs
function Jobs({ send }: { send: (u: string, b: any, l: string) => Promise<any> }) {
  const [jobs, setJobs] = useState<any[]>(ls.get("f_jobs", []));
  const [cur, setCur] = useState<any>(null);
  const load = () => get<any[]>("/cis/field/jobs").then((j) => { setJobs(j); ls.set("f_jobs", j); }).catch(() => {});
  useEffect(() => { load(); }, []);
  if (cur) return <Install job={cur} send={send} onDone={() => { setCur(null); load(); }} onBack={() => setCur(null)} />;
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>My meter jobs</h2><button className="secondary small" onClick={load}>Refresh</button></div>
      {!jobs.length && <p className="muted">No jobs assigned to you.</p>}
      <ul className="field-list">{jobs.map((j) => <li key={j.id} onClick={() => setCur(j)}><div><b>{j.job_no}</b> · {j.kind.replace("_", " ").toLowerCase()}
        <div>{j.acc_no} · {j.name}</div><div className="small-note">{j.zone} / {j.route} · {j.plot_no ?? ""} {j.landmark ?? ""} · fit {j.new_meter_no}{j.scheduled_for ? ` · ${j.scheduled_for}` : ""}</div></div><span className="badge warn">to install</span></li>)}</ul>
    </>
  );
}

function Install({ job, send, onDone, onBack }: { job: any; send: (u: string, b: any, l: string) => Promise<any>; onDone: () => void; onBack: () => void }) {
  const [f, setF] = useState<any>({ serial: "", initial_reading: "", old_final_reading: "", old_unreadable: false, photo_install: null, photo_marking: null, photo_old: null, note: "" });
  const [gps, setGps] = useState<GeolocationPosition | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { position().then(setGps); }, []);
  const save = async () => {
    setErr(""); setBusy(true);
    try {
      if (!gps) throw new Error("Wait for the GPS position (turn on location)");
      const r = await send(`/cis/field/jobs/${job.id}/install`, { ...f, latitude: gps.coords.latitude, longitude: gps.coords.longitude, gps_accuracy: gps.coords.accuracy }, `${job.job_no} installation`);
      alert(r.queued ? "Saved on the phone — it will be sent when you are back online." : "Installation saved. The account now has the new meter."); onDone();
    } catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  return (
    <div>
      <button className="ghost small" onClick={onBack}>← My jobs</button>
      <h2 style={{ margin: "6px 0 2px" }}>{job.job_no}</h2>
      <div>{job.acc_no} · {job.name}</div><div className="small-note">{job.plot_no ?? ""} {job.landmark ?? ""} · {job.mobile ?? ""}</div>
      {job.acc_lat ? <a className="small-note" href={directions(job.acc_lat, job.acc_lon)} target="_blank" rel="noreferrer">Directions</a> : null}
      <div className="callout info" style={{ margin: "10px 0" }}>Fit meter <b>{job.new_meter_no}</b>{job.old_meter_no ? <> in place of <b>{job.old_meter_no}</b></> : null}. {job.reason}</div>
      <label className="f">Serial of the meter you fitted<input value={f.serial} onChange={(e) => setF({ ...f, serial: e.target.value.toUpperCase() })} placeholder={job.new_meter_no} /></label>
      {job.kind === "REPLACEMENT" && <><label className="f">Old meter final reading<input inputMode="decimal" disabled={f.old_unreadable} value={f.old_final_reading} onChange={(e) => setF({ ...f, old_final_reading: e.target.value })} /></label>
        <label className="check"><input type="checkbox" checked={f.old_unreadable} onChange={(e) => setF({ ...f, old_unreadable: e.target.checked, old_final_reading: "" })} /> the old meter could not be read</label></>}
      <label className="f">New meter starting reading<input inputMode="decimal" value={f.initial_reading} onChange={(e) => setF({ ...f, initial_reading: e.target.value })} /></label>
      <PhotoInput label="Photo 1 — the installed meter on the ground" value={f.photo_install} onChange={(v) => setF({ ...f, photo_install: v })} />
      <PhotoInput label="Photo 2 — the account number marked at the premises" value={f.photo_marking} onChange={(v) => setF({ ...f, photo_marking: v })} />
      {job.kind === "REPLACEMENT" && <PhotoInput label="Old meter (optional)" value={f.photo_old} onChange={(v) => setF({ ...f, photo_old: v })} />}
      <label className="f">Note<input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
      <div className="small-note" style={{ margin: "6px 0" }}>{gps ? `GPS ±${Math.round(gps.coords.accuracy)} m — stand at the meter` : "Getting GPS position…"} <button className="ghost small" onClick={() => position().then(setGps)}>Retry</button></div>
      {err && <div className="err">{err}</div>}
      <button className="big" disabled={busy || !f.photo_install || !f.photo_marking || f.initial_reading === "" || !gps} onClick={save}>Save installation</button>
    </div>
  );
}

// ------------------------------------------------------------------ repairs at the premises, with the materials used
function Repairs({ send }: { send: (u: string, b: any, l: string) => Promise<any> }) {
  const [d, setD] = useState<any>(ls.get("f_repairs", null));
  const [cur, setCur] = useState<any>(null);
  const load = () => get<any>("/cis/field/repairs").then((x) => { setD(x); ls.set("f_repairs", x); }).catch(() => {});
  useEffect(() => { load(); }, []);
  if (cur) return <RepairForm job={cur} mats={d?.materials ?? []} send={send} onBack={() => setCur(null)} onDone={() => { setCur(null); load(); }} />;
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>Repairs</h2>
        <div style={{ display: "flex", gap: 6 }}><button className="secondary small" onClick={() => setCur({ ref: null })}>Other account</button><button className="secondary small" onClick={load}>Refresh</button></div></div>
      {!d?.requests?.length && <p className="muted">No complaints or incidents assigned to you.</p>}
      <ul className="field-list">{(d?.requests ?? []).map((r: any) => <li key={r.ref} onClick={() => setCur(r)}><div><b>{r.ref}</b> · {(r.category ?? r.kind).replace(/_/g, " ").toLowerCase()}
        <div>{r.acc_no ?? "no account"} · {r.name ?? ""}</div><div className="small-note">{r.description?.slice(0, 90)}</div>
        <div className="small-note">{r.zone ?? ""} / {r.route ?? ""} · {r.plot_no ?? ""} {r.landmark ?? ""}</div></div>
        <span className={`badge ${r.priority === "HIGH" ? "bad" : "warn"}`}>{r.priority === "HIGH" ? "urgent" : "to attend"}</span></li>)}</ul>
      {d?.repairs?.length > 0 && <><h3>My recent repairs</h3><ul className="field-list">{d.repairs.map((r: any) => <li key={r.repair_no}><div><b>{r.repair_no}</b> · {r.acc_no}{r.request_ref ? ` · ${r.request_ref}` : ""}
        <div className="small-note">KES {Number(r.total).toLocaleString()} · {new Date(r.created_at).toLocaleDateString()}</div></div><span className={`badge ${r.status === "SUBMITTED" ? "warn" : r.status === "REJECTED" ? "bad" : "ok"}`}>{r.status.replace("_", " ").toLowerCase()}</span></li>)}</ul></>}
    </>
  );
}

function RepairForm({ job, mats, send, onBack, onDone }: { job: any; mats: any[]; send: (u: string, b: any, l: string) => Promise<any>; onBack: () => void; onDone: () => void }) {
  const [f, setF] = useState<any>({ acc_no: job.acc_no ?? "", work_done: "", chargeable: true, photos: [] as string[] });
  const [lines, setLines] = useState<{ code: string; qty: string }[]>([]);
  const [q, setQ] = useState("");
  const [gps, setGps] = useState<GeolocationPosition | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { position().then(setGps); }, []);
  const m = (code: string) => mats.find((x) => x.code === code);
  const total = lines.reduce((s, l) => s + (Number(l.qty) || 0) * Number(m(l.code)?.unit_price || 0), 0);
  const hits = q.length >= 2 ? mats.filter((x) => `${x.code} ${x.name}`.toLowerCase().includes(q.toLowerCase()) && !lines.some((l) => l.code === x.code)).slice(0, 6) : [];
  const save = async () => {
    setErr(""); setBusy(true);
    try {
      const r = await send("/cis/field/repairs", { request_ref: job.ref, acc_no: f.acc_no, work_done: f.work_done, chargeable: f.chargeable, photos: f.photos,
        materials: lines.filter((l) => Number(l.qty) > 0), latitude: gps?.coords.latitude, longitude: gps?.coords.longitude, gps_accuracy: gps?.coords.accuracy }, `repair ${job.ref ?? f.acc_no}`);
      alert(r.queued ? "Saved on the phone — it will be sent when you are back online." : `Repair ${r.repair_no} recorded. The office will decide whether the customer is charged.`); onDone();
    } catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  return (
    <div>
      <button className="ghost small" onClick={onBack}>← Repairs</button>
      {job.ref ? <><h2 style={{ margin: "6px 0 2px" }}>{job.ref}</h2><div>{job.acc_no} · {job.name}</div>
        <div className="small-note">{job.plot_no ?? ""} {job.landmark ?? ""} · {job.mobile ?? ""}</div>
        {job.latitude ? <a className="small-note" href={directions(job.latitude, job.longitude)} target="_blank" rel="noreferrer">Directions</a> : null}
        <div className="callout info" style={{ margin: "10px 0" }}>{job.description}</div></>
        : <><h2 style={{ margin: "6px 0" }}>Repair on an account</h2><label className="f">Account number<input inputMode="numeric" value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value.trim() })} /></label></>}
      <label className="f">Work done<textarea rows={3} value={f.work_done} onChange={(e) => setF({ ...f, work_done: e.target.value })} placeholder="e.g. replaced leaking 1/2 inch gate valve before the meter" /></label>
      <b>Materials used</b>
      <div className="mat-lines">{lines.map((l, i) => { const x = m(l.code); return <div key={l.code} className="mat-line">
        <span>{x?.name}<small>{x?.unit} · KES {Number(x?.unit_price ?? 0).toLocaleString()}</small></span>
        <input inputMode="decimal" value={l.qty} onChange={(e) => setLines(lines.map((y, j) => j === i ? { ...y, qty: e.target.value.replace(/[^0-9.]/g, "") } : y))} />
        <button className="ghost small" onClick={() => setLines(lines.filter((_, j) => j !== i))}>✕</button></div>; })}</div>
      <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Add material: type its name or code" />
      {hits.length > 0 && <ul className="field-list compact">{hits.map((x) => <li key={x.code} onClick={() => { setLines([...lines, { code: x.code, qty: "1" }]); setQ(""); }}><div>{x.name}<div className="small-note">{x.code} · {x.unit} · KES {Number(x.unit_price).toLocaleString()}</div></div><span className="badge">add</span></li>)}</ul>}
      {lines.length > 0 && <div className="small-note" style={{ margin: "6px 0" }}>Materials total <b>KES {total.toLocaleString()}</b></div>}
      <label className="check" style={{ margin: "8px 0" }}><input type="checkbox" checked={f.chargeable} onChange={(e) => setF({ ...f, chargeable: e.target.checked })} /> Customer's side — charge the customer for the materials</label>
      <PhotoInput label={`Photo ${f.photos.length + 1} of the repair${f.photos.length ? " (optional)" : ""}`} value={null} onChange={(v) => v && setF({ ...f, photos: [...f.photos, v].slice(0, 4) })} />
      {f.photos.length > 0 && <div className="small-note">{f.photos.length} photo(s) added</div>}
      <div className="small-note" style={{ margin: "6px 0" }}>{gps ? `GPS ±${Math.round(gps.coords.accuracy)} m` : "Getting GPS position…"}</div>
      {err && <div className="err">{err}</div>}
      <button className="big" disabled={busy || !f.work_done.trim() || !f.acc_no || !f.photos.length || (f.chargeable && !lines.length)} onClick={save}>Save repair</button>
    </div>
  );
}

// ------------------------------------------------------------------ disconnection / reconnection orders (v4.2)
const OUTCOMES: Record<string, string> = {
  PAID_ON_SITE: "Customer showed a payment", NO_ACCESS: "No access to the meter", RESISTED: "Customer resisted / threats", METER_NOT_FOUND: "Meter not found",
  ALREADY_OFF: "Already disconnected", DISPUTE_RAISED: "Customer disputes the bill", PROTECTED_FOUND: "Vulnerable occupant (medical, elderly…)",
  UNSAFE: "Unsafe to work", WRONG_ADDRESS: "Wrong address / account",
};
const METHODS: Record<string, string> = { VALVE_LOCKED: "Valve locked at the meter", METER_PLUGGED: "Meter removed and plugged", MAINS: "Cut at the mains (ferrule)", SEWER_PLUG: "Sewer plugged" };
function gapM(a?: number | null, b?: number | null, c?: number | null, d?: number | null) {
  if (a == null || b == null || c == null || d == null) return null;
  return Math.round(distM(Number(a), Number(b), Number(c), Number(d)));
}

function Orders({ send }: { send: (u: string, b: any, l: string) => Promise<any> }) {
  const blank = { method: "VALVE_LOCKED", reading: "", note: "", photo: null, photo_before: null, seal_no: "", outcome_code: "", gps_reason: "" };
  const [rows, setRows] = useState<any[]>(ls.get("f_orders", []));
  const [cur, setCur] = useState<any>(null);
  const [f, setF] = useState<any>(blank);
  const [gps, setGps] = useState<GeolocationPosition | null>(null);
  const [chk, setChk] = useState<any>(null);
  const [err, setErr] = useState("");
  const [why, setWhy] = useState(false);
  const load = () => get<any[]>("/cis/field/disconnections").then((r) => { setRows(r); ls.set("f_orders", r); }).catch(() => {});
  useEffect(() => { load(); }, []);
  const check = () => cur && cur.status === "ORDERED" && get(`/cis/field/disconnections/${cur.id}/check`).then(setChk).catch(() => setChk(null));
  useEffect(() => { if (cur) { position().then(setGps); setF(blank); setErr(""); setWhy(false); setChk(null); check(); } }, [cur]);
  const save = async (action: string) => {
    setErr("");
    try {
      const r = await send(`/cis/field/disconnections/${cur.id}`, { ...f, action, latitude: gps?.coords.latitude, longitude: gps?.coords.longitude }, `${cur.order_no} ${action.toLowerCase()}`);
      alert(r.queued ? "Saved on the phone — sent when back online." : "Saved."); setCur(null); load();
    } catch (e: any) { setErr(e.message); check(); }
  };
  if (cur) {
    const reconnect = cur.status === "RECONNECT";
    const dist = gapM(cur.acc_lat, cur.acc_lon, gps?.coords.latitude, gps?.coords.longitude);
    const fence = chk?.geofence_m ?? 50;
    const far = dist !== null && dist > fence;
    const el = chk?.eligibility;
    const blocked = el && !el.ok;
    return (
      <div>
        <button className="ghost small" onClick={() => setCur(null)}>← My orders</button>
        <h2 style={{ margin: "6px 0 2px" }}>{reconnect ? "Reconnect" : "Disconnect"} {cur.acc_no}</h2>
        <div>{cur.name}</div><div className="small-note">{cur.plot_no ?? ""} {cur.landmark ?? ""} · meter {cur.meter_no ?? "–"} · order {cur.order_no}</div>
        {cur.acc_lat ? <a className="small-note" href={directions(cur.acc_lat, cur.acc_lon)} target="_blank" rel="noreferrer">Directions</a> : null}
        {!reconnect && <div className={`live-check ${!el ? "" : el.ok ? "ok" : "bad"}`}>
          <div className="lc-head"><b>{!el ? "Checking the account now…" : el.ok ? "Cleared to disconnect" : "Do not disconnect"}</b>
            {el && <span>owes {kes(el.balance)} · overdue {kes(el.overdue)}</span>}<button className="ghost small" onClick={check}>Re-check</button></div>
          {el && <ul>{el.checks.filter((c: any) => !c.ok || c.code === "WINDOW" || c.code === "RECENT_PAYMENT").map((c: any) =>
            <li key={c.code} className={c.ok ? "ok" : "bad"}>{c.ok ? "✓" : "✕"} {c.label}{c.detail ? <small> — {c.detail}</small> : null}</li>)}</ul>}
        </div>}
        {!reconnect && !why && <>
          <label className="f">How the supply was cut<select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{Object.entries(METHODS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f">Seal number fitted<input value={f.seal_no} onChange={(e) => setF({ ...f, seal_no: e.target.value.toUpperCase() })} placeholder="e.g. S-00123" /></label>
          <PhotoInput label="Photo before (meter and register)" value={f.photo_before} onChange={(v) => setF({ ...f, photo_before: v })} />
        </>}
        {!why && <>
          <label className="f">Meter reading<input inputMode="decimal" value={f.reading} onChange={(e) => setF({ ...f, reading: e.target.value })} /></label>
          <PhotoInput label={reconnect ? "Photo of the restored supply" : "Photo after (seal fitted)"} value={f.photo} onChange={(v) => setF({ ...f, photo: v })} />
        </>}
        {why && <label className="f">Why it could not be done<select value={f.outcome_code} onChange={(e) => setF({ ...f, outcome_code: e.target.value })}><option value="">Choose…</option>
          {Object.entries(OUTCOMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
        <label className="f">Note<input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder={why ? "M-Pesa code, what happened" : ""} /></label>
        <div className={`small-note ${far ? "warn-text" : ""}`} style={{ margin: "6px 0" }}>{!gps ? "Getting GPS position…" : `GPS ±${Math.round(gps.coords.accuracy)} m${dist !== null ? ` · ${dist} m from the premises on record (limit ${fence} m)` : " · no position on record for the premises"}`}</div>
        {far && !why && <label className="f">You are outside the geofence — say why<input value={f.gps_reason} onChange={(e) => setF({ ...f, gps_reason: e.target.value })} placeholder="e.g. meter is at the road reserve" /></label>}
        {err && <div className="err">{err}</div>}
        {!why ? <>
          <button className="big" disabled={!gps || !f.photo || f.reading === "" || (far && !f.gps_reason.trim()) || (!reconnect && (blocked || !f.photo_before || !f.seal_no.trim()))}
            onClick={() => save(reconnect ? "RECONNECT" : "DISCONNECT")}>{reconnect ? "Reconnected" : "Disconnected"}</button>
          {!reconnect && <button className="secondary" style={{ width: "100%", marginTop: 8 }} onClick={() => setWhy(true)}>Could not disconnect</button>}
        </> : <>
          <button className="big" disabled={!f.outcome_code} onClick={() => save("OUTCOME")}>Record outcome</button>
          <button className="secondary" style={{ width: "100%", marginTop: 8 }} onClick={() => setWhy(false)}>Back</button>
        </>}
      </div>
    );
  }
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>My orders</h2><button className="secondary small" onClick={load}>Refresh</button></div>
      {!rows.length && <p className="muted">No orders assigned to you.</p>}
      <ul className="field-list">{rows.map((r) => <li key={r.id} onClick={() => setCur(r)}><div><b>{r.acc_no}</b> · {r.name}<div className="small-note">{r.zone} / {r.route} · {r.plot_no ?? ""} {r.landmark ?? ""} · owes {kes(r.balance_now)}{r.reconnect_due ? ` · restore by ${new Date(r.reconnect_due).toLocaleString()}` : ""}</div></div>
        <span className={`badge ${r.status === "RECONNECT" ? "ok" : "bad"}`}>{r.status === "RECONNECT" ? "reconnect" : r.reason === "SELF_RECONNECTION" ? "cut at mains" : "disconnect"}</span></li>)}</ul>
    </>
  );
}

// ------------------------------------------------------------------ account look-up
async function sharePdf(url: string, name: string, text: string) {
  const r = await fetch(`/api${url}`, { credentials: "same-origin" });
  if (!r.ok) { alert("Not available: " + (await r.text()).slice(0, 120)); return; }
  const blob = await r.blob();
  const file = new File([blob], name, { type: "application/pdf" });
  const nav: any = navigator;
  if (nav.canShare && nav.canShare({ files: [file] })) { try { await nav.share({ files: [file], title: name, text }); return; } catch { /* cancelled */ } }
  window.open(URL.createObjectURL(blob), "_blank");
}

function Lookup({ can }: { can: any }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<any[]>([]);
  const [d, setD] = useState<any>(null);
  const [mode, setMode] = useState<string | null>(null);
  const [f, setF] = useState<any>({});
  const [msg, setMsg] = useState("");
  const search = async () => { setD(null); try { const r = await get<any[]>(`/cis/field/search?${qs({ q })}`); setHits(r); if (r.length === 1) open(r[0].acc_no); } catch (e: any) { setMsg(e.message); } };
  const open = async (acc: string) => { setMsg(""); setMode(null); try { setD(await get(`/cis/field/account/${acc}`)); setHits([]); } catch (e: any) { setMsg(e.message); } };
  const act = async (url: string, body: any, ok: (r: any) => string) => { setMsg(""); try { const r = await post(url, body); setMsg(ok(r)); setMode(null); open(d.account.acc_no); } catch (e: any) { setMsg(e.message); } };
  const a = d?.account;
  const payText = a ? `${a.name}, account ${a.acc_no}: balance KES ${n0(d.balance)}. Pay via M-Pesa Paybill ${d.company.paybill}, account ${a.acc_no}.` : "";
  return (
    <>
      <div style={{ display: "flex", gap: 8 }}><input style={{ flex: 1 }} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} placeholder="Account, name, meter or phone" /><button onClick={search}>Find</button></div>
      {msg && <div className="callout info" style={{ marginTop: 8 }}>{msg}</div>}
      <ul className="field-list">{hits.map((h) => <li key={h.acc_no} onClick={() => open(h.acc_no)}><div><b>{h.acc_no}</b> · {h.name}<div className="small-note">{h.zone} / {h.route} · meter {h.meter_no ?? "–"} · {h.status}</div></div></li>)}</ul>
      {a && <div className="acct-card">
        <h2 style={{ margin: "4px 0" }}>{a.acc_no}</h2><div><b>{a.name}</b> · {a.status}</div>
        <div className="small-note">{a.zone} / {a.route} · {a.plot_no ?? ""} {a.landmark ?? ""} · meter {a.meter_no ?? "–"} · {a.mobile ?? "no mobile"}</div>
        <div className="acct-bal"><span>Balance</span><b>{kes(d.balance)}</b><span className="small-note">last paid {d.last_paid ?? "–"}{d.on_app ? " · uses the customer app" : ""}</span></div>
        {d.customer_reading && <div className="callout info">Customer sent a reading: <b>{n0(d.customer_reading.cur_rdg)}</b> ({String(d.customer_reading.received_at).slice(0, 10)}{d.customer_reading.has_photo ? ", with photo" : ""}) · {String(d.customer_reading.status).toLowerCase()}</div>}
        <div className="acct-actions">
          {a.latitude && Number(a.latitude) !== 0 ? <a className="btn" href={directions(a.latitude, a.longitude)} target="_blank" rel="noreferrer">Directions</a> : <span className="btn disabled">No GPS yet</span>}
          <button onClick={() => sharePdf(`/cis/field/account/${a.acc_no}/bill.pdf`, `bill_${a.acc_no}.pdf`, payText)}>Bill (PDF)</button>
          <button onClick={() => sharePdf(`/cis/field/account/${a.acc_no}/statement.pdf`, `statement_${a.acc_no}.pdf`, payText)}>Statement (PDF)</button>
          <a className="btn" href={`https://wa.me/${(a.mobile ?? "").replace(/^0/, "254").replace(/\D/g, "")}?text=${encodeURIComponent(payText)}`} target="_blank" rel="noreferrer">WhatsApp balance</a>
          <a className="btn" href={`sms:${a.mobile ?? ""}?body=${encodeURIComponent(payText)}`}>SMS balance</a>
          {can.collect && <button onClick={() => { setMode("stk"); setF({ phone: a.mobile ?? "", amount: d.debt?.partial ?? Math.round(d.balance) }); }}>M-Pesa prompt</button>}
          {can.collect && <button onClick={() => { setMode("promise"); setF({ amount: d.debt?.partial ?? "", due_date: "" }); }}>Promise to pay</button>}
          <button onClick={() => { setMode("phone"); setF({ mobile: a.mobile ?? "" }); }}>Update mobile</button>
        </div>
        {mode === "stk" && <div className="card" style={{ margin: "8px 0 0" }}><b>Ask the customer's phone to pay</b>
          <label className="f">Safaricom number<input inputMode="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></label>
          <label className="f">Amount<input inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
          <div style={{ display: "flex", gap: 6, margin: "6px 0" }}><button className="ghost small" onClick={() => setF({ ...f, amount: Math.round(d.balance) })}>Full {n0(d.balance)}</button>
            {d.debt?.partial ? <button className="ghost small" onClick={() => setF({ ...f, amount: d.debt.partial })}>Part {n0(d.debt.partial)}</button> : null}</div>
          <button className="big" onClick={() => act("/cis/field/pay-prompt", { acc_no: a.acc_no, phone: f.phone, amount: f.amount }, (r) => r.message ?? (r.status === "SENT" ? "Prompt sent — the customer enters their M-Pesa PIN" : `Prompt ${r.status.toLowerCase()}`))}>Send prompt</button></div>}
        {mode === "promise" && <div className="card" style={{ margin: "8px 0 0" }}><b>Promise to pay</b>
          <label className="f">Amount<input inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
          <label className="f">By<input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} /></label>
          <button className="big" onClick={() => act("/cis/field/promise", { acc_no: a.acc_no, ...f }, () => "Promise recorded")}>Save promise</button></div>}
        {mode === "phone" && <div className="card" style={{ margin: "8px 0 0" }}><label className="f">Customer's mobile<input inputMode="tel" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} /></label>
          <button className="big" onClick={() => act(`/cis/field/account/${a.acc_no}/contact`, { mobile: f.mobile }, (r) => `Saved ${r.mobile}`)}>Save</button></div>}
        <h3>Recent bills</h3><ul className="trail">{d.invoices.map((i: any) => <li key={i.invoice_no}>{i.invoice_no} · {i.inv_date} · {kes(i.amount)} {i.status !== "ISSUED" ? `(${i.status.toLowerCase()})` : ""}{i.origin === "FILE" ? " · old system" : ""}</li>)}{!d.invoices.length && <li className="muted">no bills yet</li>}</ul>
        <h3>Recent payments</h3><ul className="trail">{d.payments.map((p: any) => <li key={p.receipt_no}>{p.receipt_no} · {String(p.paid_at).slice(0, 10)} · {kes(p.amount)} {p.method?.toLowerCase()}{p.status === "REVERSED" ? " (reversed)" : ""}{p.origin === "FILE" ? " · old system" : ""}</li>)}{!d.payments.length && <li className="muted">no payments yet</li>}</ul>
        {d.debt?.plans?.length > 0 && <div className="small-note">Payment plan: {d.debt.plans[0].plan_no} · {d.debt.plans[0].status.toLowerCase()}</div>}
      </div>}
    </>
  );
}

function FieldMap() {
  const [layer, setLayer] = useState("work");
  const [data, setData] = useState<any>(null);
  useEffect(() => { get(`/cis/field/map?${qs({ layer })}`).then(setData).catch(() => {}); }, [layer]);
  const color = useCallback((p: Pt) => layer === "work" ? (p.v === "disconnection" ? "#B42318" : p.v === "reconnection" ? "#12805c" : p.v === "meter job" ? "#7A5AF8" : p.v ? "#D9480F" : "#D0D5DD")
    : ({ ON: "#12805c", CONP: "#1E73BE", DISCONNECTED: "#B42318" } as any)[p.s ?? ""] ?? "#9AA5B1", [layer]);
  const pts = useMemo(() => (data?.points ?? []).filter((p: Pt) => layer !== "work" || p.v), [data, layer]);
  return (
    <>
      <label className="f">Show<select value={layer} onChange={(e) => setLayer(e.target.value)}><option value="work">Open work (jobs, servicing, orders)</option><option value="status">All meters by status</option></select></label>
      <div style={{ marginTop: 8 }}>{!data ? <p>Loading…</p> : <MapView points={pts} color={color} height="62vh"
        popup={(p) => `<b>${p.a}</b> ${p.n}<br/>${p.v ?? p.s ?? ""}<br/><a href="${directions(p.y, p.x)}" target="_blank">Directions</a>`} />}</div>
      <div className="small-note">Tap ◎ to show where you are. {pts.length} point(s).</div>
    </>
  );
}


// ------------------------------------------------------------------ new connection surveys
function Surveys() {
  const [rows, setRows] = useState<any[]>(ls.get("f_surveys", []));
  const [cur, setCur] = useState<any>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => get<any[]>("/cis/field/surveys").then((r) => { setRows(r); ls.set("f_surveys", r); }).catch(() => {});
  useEffect(() => { load(); }, []);
  const open = async (id: number) => { setErr(""); try { setCur(await get(`/cis/field/surveys/${id}`)); } catch (e: any) { setErr(e.message); } };
  const submit = async (b: any) => {
    setErr(""); setBusy(true);
    try { const r = await post(`/cis/field/surveys/${cur.application.id}`, b); alert(`Survey saved. Quotation KES ${n0(r.quote.total)} goes for approval.`); setCur(null); load(); }
    catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  if (cur) {
    const a = cur.application;
    return (
      <div>
        <button className="ghost small" onClick={() => setCur(null)}>← My surveys</button>
        <h2 style={{ margin: "6px 0 2px" }}>{a.app_no}</h2>
        <div>{a.name} · {a.phone}</div><div className="small-note">{a.plot_no} {a.landmark} · {a.category} · {(a.service ?? "").replace(/_/g, " ").toLowerCase()}</div>
        {a.latitude ? <a className="small-note" href={directions(a.latitude, a.longitude)} target="_blank" rel="noreferrer">Directions to the premises</a> : null}
        <div className="small-note">Documents: {cur.documents.map((d: any) => <a key={d.id} href={`/api/cis/documents/${d.id}`} target="_blank" rel="noreferrer" style={{ marginRight: 6 }}>{d.kind.toLowerCase().replace("_", " ")}</a>)}</div>
        {(a.opening_reason || a.reason) && <div className="small-note">Request: {a.opening_reason ?? ""}{a.reason ? ` — ${a.reason}` : ""}</div>}
        {cur.returned && <div className="callout warn" style={{ marginTop: 6 }}><b>Returned by {cur.returned.by_user}:</b> {cur.returned.note}</div>}
        {err && <div className="err">{err}</div>}
        <div style={{ marginTop: 10 }}><SurveyForm app={a} materials={cur.materials} schemes={cur.schemes} outlets={cur.outlets} onSubmit={submit} busy={busy} /></div>
      </div>
    );
  }
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>My surveys</h2><button className="secondary small" onClick={load}>Refresh</button></div>
      {err && <div className="err">{err}</div>}
      {!rows.length && <p className="muted">No surveys assigned to you.</p>}
      <ul className="field-list">{rows.map((r) => <li key={r.id} onClick={() => open(r.id)}><div><b>{r.app_no}</b> · {r.name}<div className="small-note">{r.plot_no} {r.landmark} · {r.phone}</div></div><span className="badge warn">survey</span></li>)}</ul>
    </>
  );
}
