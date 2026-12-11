import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post } from "../api";
import { Att, DocPicker } from "../cis/pickers";

/* Portal: the customer's complaints and enquiries (CRM tickets) — raise, follow, reply, add files, rate, reopen. */

const DOCS: Record<string, string> = { PHOTO: "Photo", RECEIPT: "Payment receipt / M-Pesa message", POLICE_ABSTRACT: "Police abstract", ID: "ID copy", OTHER: "Other" };
const when = (s?: string | null) => s ? new Date(s).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

export function Complaints() {
  const [d, setD] = useState<any>(null);
  useEffect(() => { get("/portal/tickets").then(setD).catch(() => setD({ rows: [] })); }, []);
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h1>Complaints &amp; enquiries</h1><Link className="btn" to="/portal/complaints/new">Report a problem</Link></div>
      <p className="small-note">You can also dial the USSD code or reply to our SMS with your reference. Every complaint gets a reference and an expected date.</p>
      {!d ? <p>Loading…</p> : !d.rows.length ? <p className="muted">No complaints yet.</p> : <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Reference</th><th className="l">About</th><th className="l">Status</th><th className="l">Expected by</th></tr></thead>
        <tbody>{d.rows.map((r: any) => <tr key={r.ref}><td className="l"><Link to={`/portal/complaints/${r.ref}`}>{r.ref}</Link><div className="small-note">{when(r.created_at)}</div></td>
          <td className="l">{r.category}<div className="small-note">{r.short_message}</div></td><td className="l"><span className={`badge ${["RESOLVED", "CLOSED"].includes(r.status) ? "ok" : ""}`}>{r.status_public}</span></td>
          <td className="l">{r.resolved_at ? `done ${when(r.resolved_at)}` : when(r.resolution_due)}</td></tr>)}</tbody></table></div>}
    </>
  );
}

export function NewComplaint({ accounts }: { accounts: any[] }) {
  const nav = useNavigate();
  const sp = new URLSearchParams(window.location.search);
  const linked = accounts.filter((a) => a.status === "LINKED");
  const [cats, setCats] = useState<any[]>([]);
  const [slots, setSlots] = useState(3);
  const [parent, setParent] = useState("");
  const [f, setF] = useState<any>({ acc_no: sp.get("acc") ?? linked[0]?.acc_no ?? "", subcategory: "", short_message: "", detailed_message: "", landmark: "", fields: {}, language: "en" });
  const [files, setFiles] = useState<Att[]>([]);
  const [err, setErr] = useState("");
  const [dup, setDup] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { get("/portal/tickets").then((d) => { setCats(d.categories); setSlots(d.slots); }); }, []);
  const p = cats.find((c) => c.code === parent);
  const sub = p?.subs.find((s: any) => s.code === f.subcategory);
  const where = () => navigator.geolocation?.getCurrentPosition((pos) => setF((x: any) => ({ ...x, latitude: pos.coords.latitude, longitude: pos.coords.longitude })));
  const submit = async (force = false) => {
    setErr(""); setBusy(true);
    try {
      const r = await post("/portal/tickets", { ...f, acc_no: f.acc_no || null, force, attachments: files.map((x) => ({ doc_type: x.kind, data: x.data, name: x.name })) });
      nav(`/portal/complaints/${r.ref}`);
    } catch (e: any) { setErr(e.message); if (e.detail?.duplicate) setDup(e.detail.duplicate); }
    setBusy(false);
  };
  return (
    <>
      <Link to="/portal/complaints" className="small-note">← Complaints</Link>
      <h1>Report a problem</h1>
      <div className="card">
        <label className="f">Account<select value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value })}><option value="">Not about an account (e.g. a burst on the road)</option>
          {linked.map((a) => <option key={a.acc_no} value={a.acc_no}>{a.acc_no} · {a.name}</option>)}</select></label>
        <div className="crm-sec">What is the problem?</div>
        <div className="crm-cats">{cats.map((c) => <button type="button" key={c.code} className={`cat ${parent === c.code ? "on" : ""}`} onClick={() => { setParent(c.code); setF({ ...f, subcategory: "", fields: {} }); }}>{c.public_name}</button>)}</div>
        {p && <div className="crm-cats">{p.subs.map((s: any) => <button type="button" key={s.code} className={`cat ${f.subcategory === s.code ? "on" : ""}`} onClick={() => setF({ ...f, subcategory: s.code, fields: {} })}>{s.public_name}</button>)}</div>}
        {(sub?.fields ?? []).map((fl: any) => <label key={fl.key} className="f">{fl.label}{fl.required ? " *" : ""}
          {fl.type === "select" ? <select value={f.fields[fl.key] ?? ""} onChange={(e) => setF({ ...f, fields: { ...f.fields, [fl.key]: e.target.value } })}><option value="" />{(fl.options ?? []).map((x: string) => <option key={x}>{x}</option>)}</select>
            : <input type={fl.type === "number" ? "number" : fl.type === "date" ? "date" : "text"} value={f.fields[fl.key] ?? ""} onChange={(e) => setF({ ...f, fields: { ...f.fields, [fl.key]: e.target.value } })} />}</label>)}
        <label className="f">Tell us in a sentence *<input value={f.short_message} maxLength={300} onChange={(e) => setF({ ...f, short_message: e.target.value })} /></label>
        <label className="f">More detail<textarea rows={3} value={f.detailed_message} onChange={(e) => setF({ ...f, detailed_message: e.target.value })} /></label>
        <label className="f">Where exactly<input value={f.landmark} onChange={(e) => setF({ ...f, landmark: e.target.value })} placeholder="a landmark near the problem" /></label>
        <button type="button" className="ghost small" onClick={where}>{f.latitude ? `Location added (${Number(f.latitude).toFixed(5)}, ${Number(f.longitude).toFixed(5)})` : "Add my current location"}</button>
        <label className="f">Messages in<select value={f.language} onChange={(e) => setF({ ...f, language: e.target.value })}><option value="en">English</option><option value="sw">Kiswahili</option></select></label>
        <div className="crm-sec">Photos or documents (up to {slots})</div>
        <DocPicker kinds={DOCS} value={files.slice(0, slots)} onChange={(v) => setFiles(v.slice(0, slots))} required={sub?.required_docs ?? []} />
        {err && <div className="err">{err}{dup && <> · <Link to={`/portal/complaints/${dup}`}>open {dup}</Link></>}</div>}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}>
          {dup && <button className="secondary" disabled={busy} onClick={() => submit(true)}>It is a different problem</button>}
          <button disabled={busy || !f.subcategory || !f.short_message.trim()} onClick={() => submit(false)}>{busy ? "Sending…" : "Send"}</button></div>
      </div>
    </>
  );
}

export function ComplaintView() {
  const { ref } = useParams();
  const [d, setD] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [files, setFiles] = useState<Att[]>([]);
  const [err, setErr] = useState("");
  const load = () => get(`/portal/tickets/${ref}`).then(setD).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [ref]);
  const act = async (fn: () => Promise<any>) => { setErr(""); try { const r = await fn(); if (r?.ref) setD(r); else load(); } catch (e: any) { setErr(e.message); } };
  if (!d) return <p>{err || "Loading…"}</p>;
  const open = !["RESOLVED", "CLOSED", "CANCELLED"].includes(d.status);
  return (
    <>
      <Link to="/portal/complaints" className="small-note">← Complaints</Link>
      <h1>{d.ref} · {d.category}</h1>
      <div className="card">
        <p><span className={`badge ${open ? "" : "ok"}`}>{d.status_public}</span>{d.stage_public && <> · {d.stage_public}</>}{d.officer && <> · handled by {d.officer}</>}</p>
        <p>{d.short_message}</p>
        <p className="small-note">Received {when(d.created_at)}{open && d.resolution_due ? ` · expected by ${when(d.resolution_due)}` : ""}{d.resolved_at ? ` · resolved ${when(d.resolved_at)}` : ""}</p>
        {d.resolution_public && <div className="callout ok">{d.resolution_public}</div>}
        <div className="crm-sec">Progress</div>
        <ul className="timeline">{[...d.timeline.map((t: any) => ({ at: t.at, kind: "status", text: t.status })), ...d.comments.map((c: any) => ({ at: c.at, kind: c.from === "You" ? "customer" : "public", text: `${c.from}: ${c.body}` }))]
          .sort((a, b) => String(a.at).localeCompare(String(b.at))).map((x, i) => <li key={i} className={x.kind}><span className="small-note">{when(x.at)}</span><div>{x.text}</div></li>)}</ul>
        {d.attachments.length > 0 && <p className="small-note">Files: {d.attachments.map((a: any) => <a key={a.id} href={`/api/portal/documents/${a.id}`} target="_blank" rel="noreferrer" style={{ marginRight: 8 }}>{a.filename}</a>)}</p>}
        {d.status !== "CANCELLED" && open && <>
          <div className="crm-sec">Send us a message or a file</div>
          <textarea rows={2} style={{ width: "100%" }} value={msg} onChange={(e) => setMsg(e.target.value)} />
          <DocPicker kinds={DOCS} value={files} onChange={setFiles} />
          <button style={{ marginTop: 6 }} disabled={!msg.trim() && !files.length} onClick={() => act(() => post(`/portal/tickets/${ref}/reply`, { body: msg, files: files.map((x) => ({ doc_type: x.kind, data: x.data, name: x.name })) }).then((r) => { setMsg(""); setFiles([]); return r; }))}>Send</button></>}
        {d.can_rate && <div className="callout" style={{ marginTop: 10 }}>How did we handle this? {[1, 2, 3, 4, 5].map((n) => <button key={n} className="secondary small" style={{ marginLeft: 4 }} onClick={() => act(() => post(`/portal/tickets/${ref}/rate`, { score: n }))}>{n}</button>)} <span className="small-note">5 = excellent</span></div>}
        {d.csat_score && <p className="small-note">You rated this {d.csat_score}/5. Thank you.</p>}
        {d.can_reopen && <button className="secondary" style={{ marginTop: 10 }} onClick={() => { const r = window.prompt("What is still wrong?"); if (r) act(() => post(`/portal/tickets/${ref}/reopen`, { reason: r })); }}>Not fixed? Reopen</button>}
        {err && <div className="err">{err}</div>}
      </div>
    </>
  );
}
