import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";
import { Register } from "./Connections";
import { PointPicker } from "./pickers";
import { useRefData } from "../refdata";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const STATUS_TONE: Record<string, string> = { NEW: "info", CONTACTED: "", QUALIFIED: "warn", APPLIED: "ok", CONNECTED: "ok", LOST: "bad" };
const PIPE = ["NEW", "CONTACTED", "QUALIFIED", "APPLIED", "CONNECTED"];

export default function Marketing() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const { can } = useAuth();
  return (
    <>
      <PageHeader title="Marketing"
        sub="Campaigns and the lead pipeline — from first contact to an application with a payment tag, to a connected account. Linked to Customer care (the built-in CRM): enquiries become leads and every lead step is noted on its ticket."
        actions={<UserBox />} />
      <Tabs value={tab} onChange={(t) => setSp(t === "overview" ? {} : { tab: t })} tabs={[["overview", "Overview"], ["leads", "Leads"], ["campaigns", "Campaigns"], ["prospects", "Prospects"],
        ...(can("marketing", "edit") || can("marketing", "approve") ? [["crm", "CRM link"]] as [string, string][] : [])]} />
      {tab === "leads" ? <Leads /> : tab === "campaigns" ? <Campaigns /> : tab === "prospects" ? <Prospects /> : tab === "crm" ? <Crm /> : <Overview go={(t, extra) => setSp({ tab: t, ...(extra ?? {}) })} />}
    </>
  );
}

// ------------------------------------------------------------------ overview
function Overview({ go }: { go: (tab: string, extra?: Record<string, string>) => void }) {
  const [days, setDays] = useState(90);
  const d = useApi<any>(`/cis/marketing/dashboard?days=${days}`, [days]);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const x = d.data;
  const f = x.funnel;
  const stage = (k: string) => PIPE.slice(PIPE.indexOf(k)).reduce((s, s2) => s + (f[s2] ?? 0), 0);
  const max = Math.max(1, x.total);
  return (
    <>
      <div className="toolbar"><div className="seg">{[30, 90, 180, 365].map((n) => <button key={n} className={days === n ? "on" : ""} onClick={() => setDays(n)}>{n} days</button>)}</div></div>
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Leads" value={n0(x.total)} hint={`last ${days} days`} onClick={() => go("leads")} />
        <Stat label="Reached" value={x.reach_rate == null ? "–" : `${x.reach_rate}%`} hint="contacted at least once" />
        <Stat label="Converted to applications" value={x.conversion == null ? "–" : `${x.conversion}%`} tone="ok" hint={`${n0(x.applications.from_leads)} applications came from leads`} />
        <Stat label="Follow-ups" value={<>{n0(x.due.today)} <span className="small-note">today</span></>} tone={x.due.overdue ? "warn" : undefined}
          hint={<>{n0(x.due.overdue)} overdue · {n0(x.due.unassigned)} not assigned</>} onClick={() => go("leads", { due: x.due.overdue ? "OVERDUE" : "TODAY" })} />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: 14 }}>
        <div className="card"><h2 style={{ marginTop: 0 }}>Pipeline</h2>
          <div className="funnel">{PIPE.map((k) => { const v = stage(k); return <div key={k} className="funnel-row" onClick={() => go("leads", { status: k })}>
            <span className="lbl">{x.statuses[k]}</span><span className="bar"><i style={{ width: `${(100 * v) / max}%` }} /></span><b>{n0(v)}</b></div>; })}
            <div className="funnel-row lost" onClick={() => go("leads", { status: "LOST" })}><span className="lbl">Lost</span><span className="bar"><i style={{ width: `${(100 * (f.LOST ?? 0)) / max}%` }} /></span><b>{n0(f.LOST ?? 0)}</b></div></div>
          <div className="kpi-inline" style={{ marginTop: 10 }}>
            <span>Lead → application <b>{x.speed?.lead_to_app == null ? "–" : `${Number(x.speed.lead_to_app).toFixed(1)} d`}</b></span>
            <span>Application → paid <b>{x.speed?.app_to_paid == null ? "–" : `${Number(x.speed.app_to_paid).toFixed(1)} d`}</b></span>
            <span>Connections <b>{n0(x.applications.connected)}</b> of {n0(x.applications.n)} applications</span></div></div>
        <div className="card"><h2 style={{ marginTop: 0 }}>New leads per week</h2>
          <div style={{ height: 220 }}><ResponsiveContainer><BarChart data={x.weekly.map((w: any) => ({ ...w, wk: w.wk.slice(5) }))} margin={{ left: -18, right: 6, top: 6 }}>
            <CartesianGrid vertical={false} stroke="#eef1f5" /><XAxis dataKey="wk" tickLine={false} axisLine={false} fontSize={11} /><YAxis allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} />
            <Tooltip formatter={(v: any, k: any) => [n0(v), k === "won" ? "applied" : "leads"]} /><Bar dataKey="n" fill="#9cc7cf" radius={[4, 4, 0, 0]} /><Bar dataKey="won" fill="#0f7b86" radius={[4, 4, 0, 0]} />
          </BarChart></ResponsiveContainer></div></div>
        <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>By source</b></div><table><thead><tr><th className="l">Source</th><th>Leads</th><th>Applied</th><th>Connected</th><th>Conversion</th></tr></thead>
          <tbody>{x.by_source.map((r: any) => <tr key={r.k}><td className="l">{x.sources[r.k] ?? lower(r.k)}</td><td>{n0(r.n)}</td><td>{n0(r.won)}</td><td>{n0(r.connected)}</td><td>{r.n ? `${Math.round((100 * r.won) / r.n)}%` : "–"}</td></tr>)}
            {!x.by_source.length && <tr><td colSpan={5} className="muted">No leads yet.</td></tr>}</tbody></table></div>
        <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Demand by zone</b><span className="spacer" /><span className="small-note">where to extend the network or run the next campaign</span></div><table><thead><tr><th className="l">Zone</th><th>Leads</th><th>Applied</th></tr></thead>
          <tbody>{x.by_zone.map((r: any) => <tr key={r.k}><td className="l">{r.k}</td><td>{n0(r.n)}</td><td>{n0(r.won)}</td></tr>)}</tbody></table>
          {x.lost.length > 0 && <div style={{ padding: "8px 14px" }}><b>Why leads were lost</b><div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>{x.lost.map((r: any) => <span key={r.k} className="chip">{r.k}<b>{r.n}</b></span>)}</div></div>}</div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ leads
function Leads() {
  const { can } = useAuth();
  const [sp] = useSearchParams();
  const [status, setStatus] = useState(sp.get("status") ?? "OPEN");
  const [due, setDue] = useState(sp.get("due") ?? "");
  const [campaign, setCampaign] = useState("");
  const [mine, setMine] = useState(false);
  const [q, setQ] = useState("");
  const { me } = useAuth();
  const o = useApi<any>("/cis/marketing/options");
  const d = useApi<any>(`/cis/marketing/leads?${qs({ status, due, campaign_id: campaign, q, assigned_to: mine ? me?.username : "" })}`, [status, due, campaign, q, mine]);
  const [edit, setEdit] = useState<any>(null);
  const [open, setOpen] = useState<number | null>(null);
  const fu = d.data?.funnel ?? {};
  return (
    <>
      <div className="pipeline">
        <button className={status === "OPEN" ? "on" : ""} onClick={() => setStatus("OPEN")}>Open<b>{n0((fu.NEW ?? 0) + (fu.CONTACTED ?? 0) + (fu.QUALIFIED ?? 0))}</b></button>
        {["NEW", "CONTACTED", "QUALIFIED", "APPLIED", "CONNECTED"].map((k, i) => <span key={k} style={{ display: "contents" }}>{i > 0 && <span className="arrow">→</span>}<button className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{lower(k)}<b>{n0(fu[k] ?? 0)}</b></button></span>)}
        <button className={status === "LOST" ? "on" : ""} onClick={() => setStatus("LOST")} style={{ marginLeft: "auto" }}>Lost<b>{n0(fu.LOST ?? 0)}</b></button>
        <button className={status === "" ? "on" : ""} onClick={() => setStatus("")}>All</button>
      </div>
      <div className="toolbar">
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, phone, plot, lead no, CRM id" /></label>
        <label className="f">Campaign<select value={campaign} onChange={(e) => setCampaign(e.target.value)}><option value="">All</option>{(o.data?.campaigns ?? []).map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <div className="seg">{[["", "Any date"], ["TODAY", "Follow up today"], ["OVERDUE", "Overdue"]].map(([k, l]) => <button key={k} className={due === k ? "on" : ""} onClick={() => setDue(k)}>{l}</button>)}</div>
        <label className="check"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Mine</label>
        <span className="spacer" />
        {can("marketing", "add") && <button onClick={() => setEdit({ name: "", phone: "", source: "WALK_IN", interest: "NEW_WATER", segment: "DOMESTIC", status: "NEW", assigned_to: me?.username })}><Icon name="plus" size={15} /> New lead</button>}
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Lead</th><th className="l">Prospect</th><th className="l">Where</th><th className="l">Interest</th><th className="l">Source / campaign</th><th className="l">Owner</th><th className="l">Follow up</th><th className="l">Status</th><th className="l">Application</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={9}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={9} className="muted">No leads here.</td></tr> : d.data.rows.map((l: any) => {
          const late = l.follow_up && ["NEW", "CONTACTED", "QUALIFIED"].includes(l.status) && l.follow_up < new Date().toISOString().slice(0, 10);
          return <tr key={l.id} className="clickable" onClick={() => setOpen(l.id)}>
            <td className="l mono">{l.lead_no}{l.crm_id && <div className="small-note">CRM {l.crm_id}</div>}</td>
            <td className="l"><b>{l.name}</b><div className="small-note">{l.phone ?? l.email ?? "–"}{l.segment ? ` · ${o.data?.segments?.[l.segment] ?? lower(l.segment)}` : ""}</div></td>
            <td className="l">{l.zone ?? "–"}<div className="small-note">{[l.plot_no, l.location].filter(Boolean).join(" · ") || (l.acc_no ? `account ${l.acc_no}` : "")}</div></td>
            <td className="l">{o.data?.interests?.[l.interest] ?? lower(l.interest)}</td>
            <td className="l small-note">{o.data?.sources?.[l.source] ?? lower(l.source)}{l.campaign_name ? <div>{l.campaign_name}</div> : null}</td>
            <td className="l">{l.assigned_to ?? <span className="muted">–</span>}</td>
            <td className={`l ${late ? "bad-text" : ""}`}>{l.follow_up ?? "–"}{late && <div className="small-note">overdue</div>}</td>
            <td className="l"><span className={`badge ${STATUS_TONE[l.status] ?? ""}`}>{lower(l.status)}</span>{l.lost_reason && <div className="small-note">{l.lost_reason}</div>}</td>
            <td className="l mono">{l.app_no ?? "–"}{l.app_acc && <div className="small-note">acc {l.app_acc}</div>}</td></tr>;
        })}</tbody></table></div></div>
      {edit && o.data && <LeadForm init={edit} o={o.data} onClose={() => setEdit(null)} onDone={() => { setEdit(null); d.reload(); }} />}
      {open !== null && o.data && <LeadView id={open} o={o.data} onClose={() => setOpen(null)} onChanged={d.reload} onEdit={(l) => { setOpen(null); setEdit(l); }} />}
    </>
  );
}

function LeadForm({ init, o, onClose, onDone }: { init: any; o: any; onClose: () => void; onDone: () => void }) {
  const notify = useNotify();
  const ref = useRefData();
  const [f, setF] = useState<any>({ request_from: "OWNER", ...init });
  const [dup, setDup] = useState(false);
  const [near, setNear] = useState<any>(null);
  const set = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }));
  const fld = (k: string, l: string, p: any = {}) => <label className="f"><span>{l}</span><input value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)} {...p} /></label>;
  const sel = (k: string, l: string, m: Record<string, string>, blank = false) => <label className="f"><span>{l}</span><select value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)}>{blank && <option value="">–</option>}{Object.entries(m).map(([a, b]) => <option key={a} value={a}>{b}</option>)}</select></label>;
  const zones: any[] = (ref?.zones ?? []).filter((z: any) => z.scheme !== "UNMAPPED" && (!f.scheme || z.scheme === f.scheme));
  const routes: any[] = (ref?.routes ?? []).filter((r: any) => r.active && r.zone === f.zone);
  const apply = (b: any) => b && setF((x: any) => ({ ...x, scheme: b.scheme ?? x.scheme, zone: b.zone, route: b.route }));
  // nearest route to the GPS point (the network's own scheme / zone / route)
  useEffect(() => {
    if (f.latitude == null || f.longitude == null) return;
    const t = setTimeout(() => get(`/cis/marketing/nearest?${qs({ lat: f.latitude, lon: f.longitude })}`).then((r) => { setNear(r); if (!f.zone && r.best) apply(r.best); }).catch(() => setNear(null)), 250);
    return () => clearTimeout(t);
  }, [f.latitude, f.longitude]);
  const save = async () => {
    try { f.id ? await put(`/cis/marketing/leads/${f.id}`, f) : await post("/cis/marketing/leads", { ...f, force: dup }); notify({ tone: "success", title: "Lead saved" }); onDone(); }
    catch (e: any) { if (String(e.message).includes("open lead with this phone")) setDup(true); notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  return (
    <Modal wide title={f.id ? `Lead ${f.lead_no}` : "New lead"} onClose={onClose}>
      <div className="form-sec"><h4>Request comes from</h4>
        <div className="seg">{Object.entries(o.request_from ?? {}).map(([k, v]: any) => <button key={k} type="button" className={f.request_from === k ? "on" : ""} onClick={() => set("request_from", k)}>{v}</button>)}</div>
        <div className="small-note" style={{ marginTop: 4 }}>Carried into the application: a tenant needs the landlord's consent; an institution applies as a company; a government agency on the government tariff.</div></div>
      <div className="form-grid two">
        {fld("name", "Name *")}{fld("phone", "Phone *", { placeholder: "07xx xxx xxx" })}
        {fld("email", "Email")}{sel("segment", "Segment", o.segments, true)}
        {sel("interest", "Interested in", o.interests)}{fld("households", "Houses / units", { type: "number", min: 1 })}
        {fld("plot_no", "Plot no")}{fld("location", "Estate / landmark")}
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: 12, marginTop: 10 }}>
        <div><b>Location of the premises</b><PointPicker lat={f.latitude} lon={f.longitude} onChange={(la, lo) => setF((x: any) => ({ ...x, latitude: la, longitude: lo }))} height={230} /></div>
        <div>
          <div className="form-grid">
            <label className="f"><span>Scheme</span><select value={f.scheme ?? ""} onChange={(e) => setF((x: any) => ({ ...x, scheme: e.target.value, zone: "", route: "" }))}><option value="">–</option>{(ref?.schemes ?? []).filter((x: string) => x !== "UNMAPPED").map((x: string) => <option key={x}>{x}</option>)}</select></label>
            <label className="f"><span>Zone</span><select value={f.zone ?? ""} onChange={(e) => { const z = zones.find((x) => x.zone === e.target.value); setF((x: any) => ({ ...x, zone: e.target.value, scheme: z?.scheme ?? x.scheme, route: "" })); }}><option value="">–</option>
              {f.zone && !zones.some((z) => z.zone === f.zone) && <option value={f.zone}>{f.zone} (not a defined zone)</option>}{zones.map((z) => <option key={z.zone} value={z.zone}>{z.zone}</option>)}</select></label>
            <label className="f"><span>Route</span><select value={f.route ?? ""} disabled={!f.zone} onChange={(e) => set("route", e.target.value)}><option value="">–</option>{routes.map((r) => <option key={r.id} value={r.route}>{r.route}</option>)}</select></label>
          </div>
          {near && <div className="near-box">{near.routes.length ? <><b>Nearest network</b>{near.routes.map((r: any) => <button key={`${r.zone}/${r.route}`} type="button" className={`near-row ${f.zone === r.zone && f.route === r.route ? "on" : ""}`} onClick={() => apply(r)}>
            <span>{r.scheme} · {r.zone} / {r.route}</span><small>nearest meter {r.metres < 1000 ? `${n0(r.metres)} m` : `${(r.metres / 1000).toFixed(1)} km`}{r.within_500m ? ` · ${n0(r.within_500m)} meters within 500 m` : ""}</small></button>)}</> : <span className="small-note">{near.note}</span>}</div>}
          {!near && <div className="small-note" style={{ marginTop: 6 }}>Set the premises on the map (or use the phone's location) to fill in the nearest scheme, zone and route.</div>}
        </div>
      </div>
      <div className="form-grid two" style={{ marginTop: 10 }}>
        {sel("source", "Source", o.sources)}
        <label className="f"><span>Campaign</span><select value={f.campaign_id ?? ""} onChange={(e) => set("campaign_id", e.target.value ? Number(e.target.value) : null)}><option value="">–</option>{o.campaigns.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label className="f"><span>Owner</span><select value={f.assigned_to ?? ""} onChange={(e) => set("assigned_to", e.target.value || null)}><option value="">–</option>{o.staff.map((u: any) => <option key={u.username} value={u.username}>{u.full_name}</option>)}</select></label>
        {fld("follow_up", "Follow up on", { type: "date" })}{f.id ? sel("status", "Status", o.statuses) : <span />}
        {f.status === "LOST" && <label className="f"><span>Why lost *</span><select value={f.lost_reason ?? ""} onChange={(e) => set("lost_reason", e.target.value)}><option value="">Choose…</option>{o.lost_reasons.map((r: string) => <option key={r}>{r}</option>)}</select></label>}
        <label className="f" style={{ gridColumn: "1 / -1" }}><span>Note</span><textarea rows={3} value={f.note ?? ""} onChange={(e) => set("note", e.target.value)} /></label>
      </div>
      {dup && <div className="callout warn" style={{ marginTop: 8 }}>An open lead already has this phone number. Save again to add this one anyway.</div>}
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 }}><button className="secondary" onClick={onClose}>Cancel</button><button onClick={save}>{dup ? "Save anyway" : "Save"}</button></div>
    </Modal>
  );
}

function LeadView({ id, o, onClose, onChanged, onEdit }: { id: number; o: any; onClose: () => void; onChanged: () => void; onEdit: (l: any) => void }) {
  const notify = useNotify();
  const nav = useNavigate();
  const { can } = useAuth();
  const d = useApi<any>(`/cis/marketing/leads/${id}`, [id]);
  const [a, setA] = useState<any>({ kind: "CALL", outcome: "", note: "", next_date: "", send: false });
  const [reg, setReg] = useState<any>(null);
  const l = d.data?.lead;
  const log = async () => {
    try { await post(`/cis/marketing/leads/${id}/activities`, a); setA({ kind: "CALL", outcome: "", note: "", next_date: "", send: false }); d.reload(); onChanged(); notify({ tone: "success", title: "Logged" }); }
    catch (e: any) { notify({ tone: "error", title: "Not logged", text: e.message }); }
  };
  const convert = async () => {
    try {
      const c = await get(`/cis/marketing/leads/${id}/convert`);
      if (c.kind === "ADD_SERVICE") { nav(`/cis/accounts/${c.acc_no}`); notify({ tone: "info", title: `Propose adding ${lower(c.service)} from the account's overview` }); }
      else setReg(c.prefill);
    } catch (e: any) { notify({ tone: "error", title: "Cannot convert", text: e.message }); }
  };
  const ICON: Record<string, string> = { CALL: "☎", SMS: "✉", VISIT: "⌂", MEETING: "◉", NOTE: "✎", STATUS: "➜" };
  return (
    <Modal wide title={l ? <>{l.lead_no} · {l.name} <span className={`badge ${STATUS_TONE[l.status] ?? ""}`}>{lower(l.status)}</span></> : "Lead"} onClose={onClose}>
      {!l ? <Loading /> : <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1.1fr)", gap: 16 }}>
        <div>
          <table><tbody>{[["Phone / email", `${l.phone ?? "–"} ${l.email ?? ""}`], ["Interest", o.interests[l.interest] ?? lower(l.interest)], ["Segment", o.segments[l.segment] ?? (l.segment ?? "–")],
            ["Request from", o.request_from?.[l.request_from] ?? "–"],
            ["Where", [[l.scheme, l.zone, l.route].filter(Boolean).join(" / "), l.plot_no, l.location].filter(Boolean).join(" · ") || "–"],
            ["Customer care", d.data.ticket ? <Link key="t" to={`/crm/tickets?ref=${d.data.ticket.ref}`}>{d.data.ticket.ref} · {lower(d.data.ticket.status)}{d.data.ticket.assigned_to ? ` · ${d.data.ticket.assigned_to}` : ""}</Link> : <span className="muted">not linked</span>], ...(l.acc_no ? [["Account", <Link key="a" to={`/cis/accounts/${l.acc_no}`}>{l.acc_no}</Link>]] : []),
            ["Source", `${o.sources[l.source] ?? lower(l.source)}${l.campaign_name ? " · " + l.campaign_name : ""}`], ["Owner", l.assigned_to ?? "–"], ["Follow up", l.follow_up ?? "–"],
            ["Created", `${dateTime(l.created_at)} by ${l.created_by ?? "–"} (${l.age_days} d ago)`], ...(l.crm_id ? [["CRM id", l.crm_id]] : []),
            ...(l.app_no ? [["Application", <span key="ap">{l.app_no} · {lower(l.app_status)}{l.app_acc ? ` · account ${l.app_acc}` : ""}</span>]] : []), ...(l.note ? [["Note", l.note]] : [])]
            .map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 110 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
            {["NEW", "CONTACTED", "QUALIFIED"].includes(l.status) && can("customers", "add") && <button onClick={convert}><Icon name="plus" size={14} /> {l.interest === "ADD_SEWER" || l.interest === "ADD_WATER" ? "Propose the service on the account" : "Start the application"}</button>}
            {can("marketing", "edit") && <button className="secondary" onClick={() => onEdit(l)}>Edit</button>}
            {can("marketing", "edit") && !d.data.ticket && <button className="secondary" onClick={() => post(`/cis/marketing/leads/${id}/customer-care`, {}).then((r) => { notify({ tone: "success", title: `Customer care ticket ${r.ref} opened`, text: "Every step of this lead is noted on it." }); d.reload(); }).catch((e) => notify({ tone: "error", title: "Not opened", text: e.message }))}>Open in Customer care</button>}
            {can("marketing", "edit") && l.status === "CONTACTED" && <button className="secondary" onClick={() => put(`/cis/marketing/leads/${id}`, { status: "QUALIFIED" }).then(() => { d.reload(); onChanged(); })}>Mark qualified</button>}
            {can("marketing", "edit") && ["NEW", "CONTACTED", "QUALIFIED"].includes(l.status) && <button className="ghost" onClick={() => { const r = window.prompt(`Why lost? (${o.lost_reasons.join(" / ")})`, o.lost_reasons[0]); if (r) put(`/cis/marketing/leads/${id}`, { status: "LOST", lost_reason: r }).then(() => { d.reload(); onChanged(); }); }}>Mark lost</button>}
          </div>
        </div>
        <div>
          {can("marketing", "edit") && <div className="card" style={{ margin: 0 }}><b>Log a contact</b>
            <div className="form-grid two" style={{ marginTop: 6 }}>
              <label className="f">Type<select value={a.kind} onChange={(e) => setA({ ...a, kind: e.target.value })}>{Object.entries(o.activity_kinds).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
              <label className="f">Outcome<input value={a.outcome} onChange={(e) => setA({ ...a, outcome: e.target.value })} placeholder="e.g. interested, call back, site visit booked" /></label>
              <label className="f" style={{ gridColumn: "1 / -1" }}>{a.kind === "SMS" ? "Message" : "Note"}<textarea rows={2} value={a.note} onChange={(e) => setA({ ...a, note: e.target.value })} /></label>
              <label className="f">Next follow-up<input type="date" value={a.next_date} onChange={(e) => setA({ ...a, next_date: e.target.value })} /></label>
              {a.kind === "SMS" && <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={a.send} onChange={(e) => setA({ ...a, send: e.target.checked })} /> Send the SMS now</label>}
            </div><button className="small" style={{ marginTop: 8 }} onClick={log}>Save</button></div>}
          <h3 style={{ marginBottom: 4 }}>History</h3>
          <ul className="timeline">{d.data.activities.map((x: any) => <li key={x.id}><span className="dot">{ICON[x.kind] ?? "•"}</span><div><b>{o.activity_kinds[x.kind] ?? (x.kind === "STATUS" ? `Status → ${lower(x.outcome)}` : lower(x.kind))}</b>{x.kind !== "STATUS" && x.outcome ? ` — ${x.outcome}` : ""}
            <div className="small-note">{dateTime(x.at)} · {x.by_user}{x.next_date ? ` · next ${x.next_date}` : ""}</div>{x.note && <div>{x.note}</div>}</div></li>)}
            {!d.data.activities.length && <li className="muted">No contact yet.</li>}</ul>
        </div>
      </div>}
      {reg && <Register lead={reg} onClose={() => setReg(null)} onDone={() => { setReg(null); d.reload(); onChanged(); notify({ tone: "success", title: "Application registered — the lead is now Applied" }); }} />}
    </Modal>
  );
}

// ------------------------------------------------------------------ campaigns
function Campaigns() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any>("/cis/marketing/campaigns");
  const [f, setF] = useState<any>(null);
  const save = async () => {
    try { f.id ? await put(`/cis/marketing/campaigns/${f.id}`, f) : await post("/cis/marketing/campaigns", f); notify({ tone: "success", title: "Campaign saved" }); setF(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const fld = (k: string, l: string, p: any = {}) => <label className="f"><span>{l}</span><input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} {...p} /></label>;
  return (
    <>
      <div className="toolbar"><span className="spacer" />{can("marketing", "add") && <button onClick={() => setF({ name: "", channel: "DOOR_TO_DOOR", status: "PLANNED", target_service: "WATER_ONLY" })}><Icon name="plus" size={15} /> New campaign</button>}</div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Campaign</th><th className="l">Channel</th><th className="l">Dates</th><th>Leads</th><th>Contacted</th><th>Applied</th><th>Connected</th><th className="l">Target</th><th>Conversion</th><th>Budget</th><th>Cost / connection</th><th>Collected</th><th className="l">Status</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={13}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={13} className="muted">No campaigns yet.</td></tr> : d.data.rows.map((c: any) => (
          <tr key={c.id} className={can("marketing", "edit") ? "clickable" : ""} onClick={() => can("marketing", "edit") && setF({ ...c })}>
            <td className="l"><b>{c.name}</b><div className="small-note mono">{c.code}{c.offer ? ` · ${c.offer}` : ""}</div></td><td className="l">{d.data.channels[c.channel] ?? lower(c.channel)}</td>
            <td className="l small-note">{c.start_date ?? "–"} → {c.end_date ?? "–"}</td>
            <td>{n0(c.leads)}</td><td>{n0(c.contacted)}</td><td>{n0(c.applied)}</td><td><b>{n0(c.connected)}</b></td>
            <td className="l">{c.target_connections ? <div className="progress"><i style={{ width: `${Math.min(100, c.progress ?? 0)}%` }} /><span>{n0(c.connected)} / {n0(c.target_connections)}</span></div> : "–"}</td>
            <td>{c.conversion == null ? "–" : `${c.conversion}%`}</td><td>{c.budget ? n0(c.budget) : "–"}</td><td>{c.cost_per_connection ? n0(c.cost_per_connection) : "–"}</td><td>{Number(c.collected) ? n0(c.collected) : "–"}</td>
            <td className="l"><span className={`badge ${c.status === "RUNNING" ? "ok" : c.status === "CLOSED" ? "" : "warn"}`}>{lower(c.status)}</span></td></tr>))}</tbody>
      </table></div></div>
      <p className="small-note">Applications registered from a campaign's leads (or with the campaign chosen on the form) count towards it; “connected” means the account is ON. Cost per connection = budget ÷ connections.</p>
      {f && <Modal title={f.id ? `Campaign ${f.code}` : "New campaign"} onClose={() => setF(null)}>
        <div className="form-grid two">
          {fld("name", "Name *")}
          <label className="f"><span>Channel</span><select value={f.channel ?? ""} onChange={(e) => setF({ ...f, channel: e.target.value })}>{Object.entries(d.data?.channels ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f"><span>Service promoted</span><select value={f.target_service ?? ""} onChange={(e) => setF({ ...f, target_service: e.target.value })}>{[["WATER_ONLY", "Water"], ["WATER_AND_SEWER", "Water and sewer"], ["SEWER_ONLY", "Sewer"], ["ADD_SEWER", "Add sewer to water accounts"]].map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f"><span>Status</span><select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{["PLANNED", "RUNNING", "PAUSED", "CLOSED"].map((s) => <option key={s} value={s}>{lower(s)}</option>)}</select></label>
          {fld("start_date", "Starts", { type: "date" })}{fld("end_date", "Ends", { type: "date" })}
          {fld("budget", "Budget (KES)", { type: "number", min: 0 })}{fld("target_leads", "Target leads", { type: "number", min: 0 })}
          {fld("target_connections", "Target connections", { type: "number", min: 0 })}{fld("offer", "Offer (e.g. materials over 6 months)")}
          {fld("crm_id", "CRM campaign id")}<span />
          <label className="f" style={{ gridColumn: "1 / -1" }}><span>Note</span><textarea rows={2} value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 }}><button className="secondary" onClick={() => setF(null)}>Cancel</button><button onClick={save}>Save</button></div>
      </Modal>}
    </>
  );
}

// ------------------------------------------------------------------ prospects
function Prospects() {
  const { can } = useAuth();
  const notify = useNotify();
  const [kind, setKind] = useState("ADD_SEWER");
  const [zone, setZone] = useState("");
  const d = useApi<any>(`/cis/marketing/prospects?${qs({ kind, zone })}`, [kind, zone]);
  const o = useApi<any>("/cis/marketing/options");
  const [pick, setPick] = useState<Set<string>>(new Set());
  const [f, setF] = useState<any>({ campaign_id: "", assigned_to: "", follow_up: "" });
  const rows: any[] = d.data?.rows ?? [];
  const all = rows.length > 0 && rows.every((r) => pick.has(r.acc_no));
  const zones = useMemo(() => d.data?.zones ?? [], [d.data?.zones]);
  const go = async () => {
    try { const r = await post("/cis/marketing/prospects", { kind, acc_nos: [...pick], ...f, campaign_id: f.campaign_id || null }); notify({ tone: "success", title: `${r.created} lead(s) created`, text: r.skipped ? `${r.skipped} skipped` : undefined }); setPick(new Set()); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not imported", text: e.message }); }
  };
  return (
    <>
      <div className="toolbar">
        <div className="seg">{Object.entries(d.data?.kinds ?? { ADD_SEWER: "Add sewer", ADD_WATER: "Add water", WIN_BACK: "Win back" }).map(([k, v]: any) => <button key={k} className={kind === k ? "on" : ""} title={v} onClick={() => { setKind(k); setZone(""); setPick(new Set()); }}>{k === "ADD_SEWER" ? "Add sewer" : k === "ADD_WATER" ? "Add water" : "Win back"}</button>)}</div>
        <span className="small-note">{d.data?.label}</span>
      </div>
      {!zone && zones.length > 0 && <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>{zones.slice(0, 16).map((z: any) => <button key={z.k} className="chip" onClick={() => setZone(z.k)}>{z.k ?? "(no zone)"}<b>{n0(z.n)}</b></button>)}</div>}
      {zone && <div style={{ marginBottom: 10 }}><span className="chip on">{zone}<button className="chip-x" onClick={() => setZone("")}>✕</button></span></div>}
      {can("marketing", "add") && pick.size > 0 && <div className="card action-bar">
        <b>{pick.size} selected</b>
        <label className="f">Campaign<select value={f.campaign_id} onChange={(e) => setF({ ...f, campaign_id: e.target.value })}><option value="">–</option>{(o.data?.campaigns ?? []).map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label className="f">Owner<select value={f.assigned_to} onChange={(e) => setF({ ...f, assigned_to: e.target.value })}><option value="">–</option>{(o.data?.staff ?? []).map((u: any) => <option key={u.username} value={u.username}>{u.full_name}</option>)}</select></label>
        <label className="f">Follow up on<input type="date" value={f.follow_up} onChange={(e) => setF({ ...f, follow_up: e.target.value })} /></label>
        <button onClick={go}>Add as leads</button></div>}
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: 560 }}><table>
        <thead><tr><th><input type="checkbox" checked={all} onChange={() => setPick(all ? new Set() : new Set(rows.map((r) => r.acc_no)))} /></th><th className="l">Account</th><th className="l">Name</th><th className="l">Phone</th><th className="l">Zone / route</th><th className="l">Plot</th><th className="l">Category</th><th className="l">Status</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : !rows.length ? <tr><td colSpan={8} className="muted">No prospects here.</td></tr> : rows.map((r) => (
          <tr key={r.acc_no}><td><input type="checkbox" checked={pick.has(r.acc_no)} onChange={() => { const n = new Set(pick); n.has(r.acc_no) ? n.delete(r.acc_no) : n.add(r.acc_no); setPick(n); }} /></td>
            <td className="l mono"><Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link></td><td className="l">{r.name}</td><td className="l">{r.phone ?? <span className="muted">–</span>}</td>
            <td className="l">{r.zone} / {r.route}</td><td className="l">{r.plot_no ?? "–"}</td><td className="l small-note">{r.category}</td><td className="l small-note">{r.status}</td></tr>))}</tbody>
      </table></div></div>
      <p className="small-note">Lists come from the customer base and leave out accounts that already have an open lead or an open add-service request. Up to 500 are shown; pick a zone to narrow down.</p>
    </>
  );
}

// ------------------------------------------------------------------ CRM link
function Crm() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any>("/cis/marketing/crm");
  const o = useApi<any>("/cis/marketing/options");
  const [st, setSt] = useState("");
  const ev = useApi<any[]>(`/cis/marketing/crm/events?${qs({ status: st })}`, [st]);
  const [key, setKey] = useState<any>(null);
  const [url, setUrl] = useState<string | null>(null);
  if (!d.data) return <Loading />;
  const c = d.data;
  const save = async (body: any) => { try { await put("/cis/marketing/crm", body); d.reload(); notify({ tone: "success", title: "Saved" }); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  const API: [string, string, string][] = [["GET", "/catalog", "Services, zones, stages, lead statuses, sources, campaigns — for the CRM's drop-downs"],
    ["POST", "/leads", "Create or update a lead by the CRM's own id (crm_id); the lead appears here at once"], ["GET", "/leads/{crm_id | lead_no}", "A lead with its contact history"],
    ["GET", "/applications/{payment tag}", "Stage, amount due now, account number once issued"], ["GET", "/accounts/{account}", "Account summary and balance"],
    ["POST", "/tickets", "A complaint / enquiry from the CRM → a customer request on the account (with the CRM ticket id)"],
    ["GET", "/events?after={id}", "Pull the events (when no webhook is set)"], ["POST", "/events/ack", "Acknowledge pulled events"]];
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1.2fr)", gap: 14 }}>
      <div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Customer care (built-in CRM)</h2>
          <label className="check"><input type="checkbox" checked={c.customer_care} disabled={!can("marketing", "edit")} onChange={(e) => save({ customer_care: e.target.checked })} /> Link leads with the Customer care module</label>
          <div className="small-note" style={{ marginTop: 4 }}>A “New connection follow-up” ticket raised in Customer care (no account yet) opens a lead here; “Open in Customer care” on a lead opens its ticket. Every lead event — contacts, application, stage, account opened — is noted on the ticket, so agents see the progress where they work.</div>
          <div style={{ display: "flex", gap: 14, margin: "8px 0" }}><span>Linked leads <b>{n0(c.linked?.n ?? 0)}</b></span><span>Tickets open <b>{n0(c.linked?.open ?? 0)}</b></span><Link to="/crm/tickets">Go to Customer care →</Link></div>
          {(c.linked_rows ?? []).length > 0 && <table className="compact-tbl"><thead><tr><th className="l">Lead</th><th className="l">Customer care ticket</th></tr></thead><tbody>{c.linked_rows.slice(0, 8).map((r: any) => <tr key={r.ref}>
            <td className="l"><b>{r.name}</b><div className="small-note">{r.lead_no} · {lower(r.lead_status)}</div></td>
            <td className="l"><Link to={`/crm/tickets?ref=${r.ref}`}>{r.ref}</Link><div className="small-note">{lower(r.status)}{r.assigned_to ? ` · ${r.assigned_to}` : ""}</div></td></tr>)}</tbody></table>}
        </div>
        <div className="card"><h2 style={{ marginTop: 0 }}>External CRM (optional)</h2>
          <label className="check"><input type="checkbox" checked={c.enabled} disabled={!can("marketing", "edit")} onChange={(e) => save({ enabled: e.target.checked })} /> External CRM link switched on</label>
          <label className="f" style={{ marginTop: 10 }}>Webhook URL (events are POSTed here, signed)<div style={{ display: "flex", gap: 6 }}><input value={url ?? c.webhook_url} onChange={(e) => setUrl(e.target.value)} placeholder="https://crm.example.com/hooks/billing" style={{ flex: 1 }} />
            {url !== null && <button className="small" onClick={() => save({ webhook_url: url }).then(() => setUrl(null))}>Save</button>}</div></label>
          <div className="small-note">Each event carries the header <code>X-Signature</code> = HMAC-SHA256 of the body with the webhook secret. Without a webhook the CRM pulls the events.</div>
          <h3>Events sent</h3>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>{(o.data?.events ?? []).map((e: string) => <label key={e} className="check"><input type="checkbox" disabled={!can("marketing", "edit")} checked={c.events.includes(e)} onChange={(x) => save({ events: x.target.checked ? [...c.events, e] : c.events.filter((y: string) => y !== e) })} /> <code>{e}</code></label>)}</div>
          <h3>API key</h3>
          <div>{c.key_set ? <>Key <code>{c.key_hint}</code> issued {c.key_at}</> : <span className="muted">No key issued yet.</span>}</div>
          {can("marketing", "approve") && <button className="secondary small" style={{ marginTop: 6 }} onClick={() => { if (!c.key_set || window.confirm("Issue a new key? The current key stops working at once.")) post("/cis/marketing/crm/key/approve").then((k) => { setKey(k); d.reload(); }).catch((e) => notify({ tone: "error", title: "Not issued", text: e.message })); }}>{c.key_set ? "Replace the key" : "Issue a key"}</button>}
          {key && <div className="callout warn" style={{ marginTop: 8 }}><b>Copy these now — they are not shown again.</b><div className="mono" style={{ wordBreak: "break-all", marginTop: 4 }}>X-CRM-Key: {key.key}</div><div className="mono" style={{ wordBreak: "break-all" }}>Webhook secret: {key.webhook_secret}</div></div>}
        </div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Integration API (outside systems)</h2><div className="small-note">Base: <code>{c.base_url || "/api/integration/v1"}</code> · header <code>X-CRM-Key</code></div>
          <table className="kv-wrap" style={{ marginTop: 6 }}><tbody>{API.map(([m, p, t]) => <tr key={m + p}><td className="l"><span className={`badge ${m === "GET" ? "info" : "warn"}`}>{m}</span></td><td className="l mono">{p}</td><td className="l small-note">{t}</td></tr>)}</tbody></table></div>
      </div>
      <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Event outbox</b>
        <div className="seg" style={{ marginLeft: 10 }}>{[["", "All"], ["PENDING", `Pending ${c.outbox.PENDING ?? 0}`], ["SENT", `Sent ${c.outbox.SENT ?? 0}`], ["FAILED", `Failed ${c.outbox.FAILED ?? 0}`]].map(([k, l]) => <button key={k} className={st === k ? "on" : ""} onClick={() => setSt(k)}>{l}</button>)}</div>
        <span className="spacer" />{c.webhook_url && can("marketing", "add") && <button className="small" onClick={() => post("/cis/marketing/crm/dispatch", {}).then((r) => { notify({ tone: r.failed ? "warning" : "success", title: `Sent ${r.sent}, failed ${r.failed}` }); ev.reload(); d.reload(); })}>Send now</button>}</div>
        <div className="tbl-wrap" style={{ maxHeight: 640 }}><table><thead><tr><th>#</th><th className="l">Event</th><th className="l">Reference</th><th className="l">When</th><th className="l">Status</th><th className="l">Data</th></tr></thead>
          <tbody>{(ev.data ?? []).map((e: any) => <tr key={e.id}><td>{e.id}</td><td className="l"><code>{e.event}</code></td><td className="l mono">{e.ref}</td><td className="l small-note">{dateTime(e.created_at)}</td>
            <td className="l"><span className={`badge ${e.status === "SENT" ? "ok" : e.status === "FAILED" ? "bad" : "warn"}`}>{lower(e.status)}</span>{e.error && <div className="small-note">{e.error}</div>}</td>
            <td className="l small-note" style={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={JSON.stringify(e.payload)}>{Object.entries(e.payload).filter(([, v]) => v != null).slice(0, 4).map(([k, v]) => `${k}: ${v}`).join(" · ")}</td></tr>)}
            {ev.data && !ev.data.length && <tr><td colSpan={6} className="muted">No events.</td></tr>}</tbody></table></div></div>
    </div>
  );
}

