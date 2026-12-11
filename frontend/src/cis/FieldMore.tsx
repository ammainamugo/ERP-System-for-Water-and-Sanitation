/* v4.4 employee mobile app: the parts added to the phone app — my collection cases, approvals on the go,
   customer-care tasks, my route book and "me" (device, rights, sync). */
import { useEffect, useState } from "react";
import { get, post, put } from "../api";
import { dateTime, kes, month, n0 } from "../format";
import { directions, position } from "./common";

const low = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

export function deviceId(): string {
  try {
    let d = localStorage.getItem("device_id");
    if (!d) { d = (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`); localStorage.setItem("device_id", d); }
    return d;
  } catch { return "unknown"; }
}

export function RouteBookCard({ onPick }: { onPick?: (route: string) => void }) {
  const [d, setD] = useState<any>(null);
  useEffect(() => { get("/mobile/routes").then(setD).catch(() => setD(null)); }, []);
  if (!d || !d.booked) return null;
  const tot = d.routes.reduce((s: number, r: any) => s + r.meters, 0), done = d.routes.reduce((s: number, r: any) => s + r.done, 0);
  return <div className="card" style={{ margin: "8px 0" }}>
    <b>My route book · {month(d.cycle?.period)}</b><div className="small-note">{n0(done)} of {n0(tot)} meters read</div>
    <div className="progress"><i style={{ width: `${tot ? Math.min(100, 100 * done / tot) : 0}%` }} /></div>
    {!d.routes.length && <p className="muted small-note">No routes are booked to you this month. Ask your supervisor.</p>}
    <ul className="field-list">{d.routes.map((r: any) => <li key={r.route} onClick={() => onPick?.(r.route)}><div><b>{r.route}</b><div className="small-note">{r.zone} · {r.done}/{r.meters}</div></div>
      <span className={`badge ${r.done >= r.meters ? "ok" : ""}`}>{r.done >= r.meters ? "done" : `${Math.round(100 * r.done / Math.max(1, r.meters))}%`}</span></li>)}</ul>
  </div>;
}

// ------------------------------------------------------------------ collection cases
export function Cases({ send }: { send: (u: string, b: any, l: string) => Promise<any> }) {
  const [d, setD] = useState<any>(null);
  const [cur, setCur] = useState<any>(null);
  const [f, setF] = useState<any>({});
  const [msg, setMsg] = useState("");
  const load = () => get("/mobile/cases").then(setD).catch((e) => setMsg(e.message));
  useEffect(() => { load(); }, []);
  if (cur) {
    const act = async (url: string, body: any, label: string, after = true) => {
      setMsg("");
      try { const r = await send(url, body, label); setMsg(r.queued ? "Saved on the phone — sent when back online." : r.message ?? r.warning ?? "Saved."); if (after) { setCur(null); load(); } }
      catch (e: any) { setMsg(e.message); }
    };
    return <div>
      <button className="ghost small" onClick={() => { setCur(null); setMsg(""); }}>← My cases</button>
      <h2 style={{ margin: "6px 0 2px" }}>{cur.acc_no}</h2><div>{cur.name}</div>
      <div className="small-note">{cur.plot_no ?? ""} {cur.landmark ?? ""} · {cur.zone}/{cur.route}</div>
      <div className="tiles" style={{ margin: "8px 0" }}>
        <div className="tile-stat"><span>Overdue</span><b>{kes(cur.overdue)}</b><small>{cur.dpd} days</small></div>
        <div className="tile-stat"><span>Next action</span><b style={{ fontSize: 15 }}>{d.actions[cur.next_action] ?? cur.next_action}</b><small>{low(cur.stage)}</small></div>
      </div>
      {(cur.holds ?? []).length > 0 && <div className="callout warn">{cur.holds.map((h: any) => <div key={h.kind}>{h.label}</div>)}</div>}
      <div className="btn-row">
        {cur.mobile && <a className="btn" href={`tel:${cur.mobile}`}>Call {cur.mobile}</a>}
        {cur.latitude && <a className="btn secondary" href={directions(cur.latitude, cur.longitude)} target="_blank" rel="noreferrer">Directions</a>}
      </div>
      <h3>Record the contact</h3>
      <label className="f">How<select value={f.kind ?? "VISIT"} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="VISIT">Visit</option><option value="CALL">Call</option></select></label>
      <label className="f">Outcome<select value={f.disposition ?? ""} onChange={(e) => setF({ ...f, disposition: e.target.value })}><option value="">Choose…</option>
        {Object.entries(d.dispositions).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</select></label>
      <label className="f">Reason for not paying<select value={f.reason_code ?? ""} onChange={(e) => setF({ ...f, reason_code: e.target.value })}><option value="">—</option>
        {Object.entries(d.reasons).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</select></label>
      {f.disposition === "RPC_PTP" && <><label className="f">Promised amount<input inputMode="decimal" value={f.ptp_amount ?? ""} onChange={(e) => setF({ ...f, ptp_amount: e.target.value })} /></label>
        <label className="f">By (within 14 days)<input type="date" value={f.ptp_date ?? ""} onChange={(e) => setF({ ...f, ptp_date: e.target.value })} /></label></>}
      <label className="f">Note<input value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
      <button className="big" disabled={!f.disposition} onClick={async () => { const g = await position(); act("/cis/collections/contacts", { acc_no: cur.acc_no, kind: f.kind ?? "VISIT", ...f, note: `${f.note ?? ""}${g ? ` (GPS ${g.coords.latitude.toFixed(5)},${g.coords.longitude.toFixed(5)})` : ""}` }, `${cur.acc_no} contact`); }}>Save</button>
      <h3>Take a payment now</h3>
      <div className="btn-row"><input inputMode="tel" placeholder="Phone 07…" value={f.phone ?? cur.mobile ?? ""} onChange={(e) => setF({ ...f, phone: e.target.value })} />
        <input inputMode="decimal" placeholder="Amount" value={f.amount ?? Math.round(cur.overdue)} onChange={(e) => setF({ ...f, amount: e.target.value })} />
        <button onClick={() => act("/cis/field/pay-prompt", { acc_no: cur.acc_no, phone: f.phone ?? cur.mobile, amount: f.amount ?? Math.round(cur.overdue) }, `${cur.acc_no} prompt`, false)}>M-Pesa prompt</button></div>
      {msg && <div className="callout info" style={{ marginTop: 8 }}>{msg}</div>}
    </div>;
  }
  return <>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>My cases</h2><button className="secondary small" onClick={load}>Refresh</button></div>
    {msg && <div className="callout info">{msg}</div>}
    {!d ? <p>Loading…</p> : !d.rows.length ? <p className="muted">No collection cases in your portfolio today.</p> :
      <ul className="field-list">{d.rows.map((r: any) => <li key={r.acc_no} onClick={() => { setCur(r); setF({}); }} className={r.queued ? "done" : ""}>
        <div><b>{r.acc_no}</b> · {r.name}<div className="small-note">{d.actions[r.next_action] ?? r.next_action} · {kes(r.overdue)} · {r.dpd} d{r.mobile ? "" : " · no mobile"}</div></div>
        <span className={`badge ${r.band === "HIGH" ? "bad" : r.band === "MEDIUM" ? "warn" : "ok"}`}>{r.score}</span></li>)}</ul>}
  </>;
}

// ------------------------------------------------------------------ approvals on the go
export function Approvals() {
  const [d, setD] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [note, setNote] = useState<Record<string, string>>({});
  const load = () => get("/mobile/approvals").then(setD).catch((e) => setMsg(e.message));
  useEffect(() => { load(); }, []);
  const decide = async (x: any, ok: boolean) => {
    const n = note[x.ref] || (ok ? "approved on the phone" : "");
    if (!ok && !n.trim()) { setMsg("Write why you reject it"); return; }
    setMsg("");
    try {
      if (x.type === "MONEY_CASE") await post(`/cis/integrity/cases/${x.id}/${ok ? "approve" : "reject"}`, { note: n });
      else if (x.type === "ARRANGEMENT") await post(`/cis/collections/arrangements/${x.id}/${ok ? "approve" : "reject"}`, { note: n });
      else if (x.type === "REFUND") await post(`/cis/refunds/${x.id}/${ok ? "approve" : "reject"}`, { note: n });
      else if (x.type === "JOURNAL") await post(`/gl/erp/journals/${x.id}/${ok ? "approve" : "reject"}`, ok ? { note: n } : { reason: n });
      else if (x.type === "READING") await post(`/cis/readings/${x.ref}/decide`, { action: ok ? "ACCEPT" : "REREAD", note: n });
      setMsg(`${x.ref}: ${ok ? "approved" : x.type === "READING" ? "sent for re-read" : "rejected"}`); load();
    } catch (e: any) { setMsg(e.message); }
  };
  return <>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>Waiting for me</h2><button className="secondary small" onClick={load}>Refresh</button></div>
    {msg && <div className="callout info">{msg}</div>}
    {d?.elsewhere > 0 && <div className="callout info">{d.elsewhere} more item(s) wait for you at the desk (Approvals in the office system).</div>}
    {!d ? <p>Loading…</p> : !d.items.length ? <p className="muted">Nothing is waiting for your decision.</p> :
      d.items.map((x: any) => <div key={x.type + x.ref} className="card" style={{ margin: "8px 0" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}><b>{x.title}</b><span className="badge" style={{ flex: "none" }}>{low(x.type)}</span></div>
        <div className="small-note">{x.detail}</div>
        <div className="small-note">{x.amount != null ? kes(x.amount) : ""}{x.score != null ? ` · risk ${x.score}` : ""}{x.due ? ` · decide by ${dateTime(x.due)}` : ""}</div>
        {x.photo && <img src={`/api/cis/photos/${x.photo}`} alt="meter" style={{ maxWidth: "100%", borderRadius: 8, marginTop: 6 }} />}
        <input placeholder="Note" value={note[x.ref] ?? ""} onChange={(e) => setNote({ ...note, [x.ref]: e.target.value })} style={{ width: "100%", marginTop: 6 }} />
        <div className="btn-row" style={{ marginTop: 6 }}><button onClick={() => decide(x, true)}>Approve</button>
          <button className="secondary" onClick={() => decide(x, false)}>{x.type === "READING" ? "Re-read" : "Reject"}</button></div>
      </div>)}
  </>;
}

// ------------------------------------------------------------------ customer-care tasks
const NEXT: Record<string, [string, string][]> = { OPEN: [["ACCEPTED", "Accept"]], ACCEPTED: [["ON_THE_WAY", "On the way"]], ON_THE_WAY: [["ON_SITE", "On site"]], ON_SITE: [["DONE", "Done"]] };
export function Tasks() {
  const [rows, setRows] = useState<any[] | null>(null);
  const [cur, setCur] = useState<any>(null);
  const [findings, setFindings] = useState("");
  const [msg, setMsg] = useState("");
  const load = () => get<any[]>("/crm/tasks/mine").then(setRows).catch((e) => setMsg(e.message));
  useEffect(() => { load(); }, []);
  const move = async (to: string) => {
    setMsg("");
    try { const g = await position(); await put(`/crm/tasks/${cur.id}`, { status: to, findings: to === "DONE" ? findings : undefined, latitude: g?.coords.latitude, longitude: g?.coords.longitude });
      setMsg(`Task ${low(to)}`); if (to === "DONE") { setCur(null); } else setCur({ ...cur, status: to }); load(); }
    catch (e: any) { setMsg(e.message); }
  };
  if (cur) return <div>
    <button className="ghost small" onClick={() => setCur(null)}>← My tasks</button>
    <h2 style={{ margin: "6px 0 2px" }}>{cur.ref} · {cur.sub_name}</h2>
    <div>{cur.short_message}</div><div className="small-note">{cur.acc_no ?? ""} · {cur.contact_name ?? ""} {cur.contact_phone ?? ""} · {cur.landmark ?? ""} · priority {cur.priority}</div>
    <div className="btn-row" style={{ margin: "8px 0" }}>{cur.contact_phone && <a className="btn secondary" href={`tel:${cur.contact_phone}`}>Call</a>}
      {cur.latitude && <a className="btn secondary" href={directions(cur.latitude, cur.longitude)} target="_blank" rel="noreferrer">Directions</a>}</div>
    <div className="small-note">Status: <b>{low(cur.status)}</b></div>
    {cur.status === "ON_SITE" && <label className="f">What you found and did<textarea rows={3} value={findings} onChange={(e) => setFindings(e.target.value)} /></label>}
    <div className="btn-row">{(NEXT[cur.status] ?? []).map(([k, l]) => <button key={k} className="big" disabled={k === "DONE" && !findings.trim()} onClick={() => move(k)}>{l}</button>)}</div>
    {msg && <div className="callout info">{msg}</div>}
  </div>;
  return <>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h2 style={{ margin: 0 }}>My tasks</h2><button className="secondary small" onClick={load}>Refresh</button></div>
    {msg && <div className="callout info">{msg}</div>}
    {!rows ? <p>Loading…</p> : !rows.length ? <p className="muted">No customer-care tasks assigned to you.</p> :
      <ul className="field-list">{rows.map((r) => <li key={r.id} onClick={() => { setCur(r); setFindings(""); }}><div><b>{r.ref}</b> · {r.sub_name}<div className="small-note">{r.short_message} · {r.zone ?? ""}</div></div>
        <span className={`badge ${r.priority === "P1" ? "bad" : r.priority === "P2" ? "warn" : ""}`}>{low(r.status)}</span></li>)}</ul>}
  </>;
}

// ------------------------------------------------------------------ me
export function Me({ mobile, queue, signOut }: { mobile: any; queue: number; signOut: () => void }) {
  return <div>
    <h2>{mobile?.user?.full_name}</h2><div className="small-note">{mobile?.user?.profile}{mobile?.user?.zones?.length ? ` · zones ${mobile.user.zones.join(", ")}` : ""}</div>
    <h3>What this app does for you</h3>
    <ul className="elig">{Object.entries(mobile?.labels ?? {}).map(([k, v]: any) => <li key={k} className={mobile.features[k] ? "ok" : ""} style={{ opacity: mobile.features[k] ? 1 : 0.5 }}>
      {mobile.features[k] ? "✓" : "–"} <b>{v.label}</b> <small>— {v.about}</small></li>)}</ul>
    <p className="small-note">Your features follow the rights your administrator gives your profile. This phone: {deviceId().slice(0, 8)}… · {queue ? `${queue} item(s) waiting to be sent` : "everything sent"}.</p>
    <button className="secondary" style={{ width: "100%" }} onClick={signOut}>Sign out</button>
  </div>;
}
