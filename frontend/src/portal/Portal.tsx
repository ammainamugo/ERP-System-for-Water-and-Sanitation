import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { DocChecklist, SEWER_BASIS, requiredDocs } from "../cis/Connections";
import { Link, NavLink, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { Bar, CartesianGrid, ComposedChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post, put } from "../api";
import { dateTime, kes, month, monthShort, n0 } from "../format";
import { Att, DocPicker, PointPicker } from "../cis/pickers";
import { AddableService } from "../cis/Requests";
import { ComplaintView, Complaints, NewComplaint } from "./Complaints";
import AccountHub from "./AccountHub";
import PortalAuth from "./Auth";

/* Customer portal: /portal.  Customers' own sign-in (phone number + password, one-time SMS code to register). */

type Me = { user: any; accounts: any[]; closed_hidden?: number; closed_grace_days?: number; company: any; kinds: Record<string, string>; complaint_categories: string[]; incident_categories: Record<string, string>;
  updatable: Record<string, string>; document_kinds: Record<string, string>; finance_max_months: number; categories: string[]; services?: { code: string; label: string }[]; opening_reasons?: string[]; genders?: Record<string, string> };
const Ctx = createContext<{ me: Me; reload: () => void }>(null as any);
const useMe = () => useContext(Ctx);
const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const openPdf = (path: string) => window.open(`/api/portal${path}`, "_blank");

/** Messages from the utility (bills, statements, notices) — the same ones the mobile app shows and pushes. */
function Inbox() {
  const [open, setOpen] = useState(false);
  const [d, setD] = useState<any>(null);
  const load = () => get("/portal/notifications").then(setD).catch(() => undefined);
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, []);
  const toggle = async () => { setOpen(!open); if (!open && d?.unread) { await post("/portal/notifications/read", {}); load(); } };
  return (
    <div className="inbox">
      <button className="bell" onClick={toggle} aria-label="Messages">🔔{d?.unread > 0 && <span className="dotn">{d.unread}</span>}</button>
      {open && <div className="inbox-pop"><b>Messages</b>
        {!d?.rows?.length ? <p className="muted">No messages yet.</p> : d.rows.map((n: any) => <div key={n.id} className={`inbox-item ${n.read_at ? "" : "new"}`}>
          <b>{n.title}</b><p>{n.body}</p>{n.link && (n.link.startsWith("/portal") ? <Link to={n.link} onClick={() => setOpen(false)}>Open</Link> : <a href={n.link} target="_blank" rel="noreferrer">Open document</a>)}<small>{new Date(n.created_at).toLocaleString()}</small></div>)}</div>}
    </div>
  );
}

export default function Portal() {
  const [me, setMe] = useState<Me | null>(null);
  const [state, setState] = useState<"loading" | "in" | "out">("loading");
  const load = useCallback(() => get<Me>("/portal/me").then((m) => { setMe(m); setState("in"); }).catch(() => { setMe(null); setState("out"); }), []);
  useEffect(() => { load(); document.title = "Customer portal"; }, [load]);
  if (state === "loading") return <div className="portal"><p>Loading…</p></div>;
  if (state === "out" || !me) return <PortalAuth onDone={load} />;
  const out = async () => { await post("/portal/auth/logout"); setMe(null); setState("out"); };
  const isApp = (window as any).__APP__ === "app";
  return (
    <Ctx.Provider value={{ me, reload: load }}>
      <div className={`portal ${isApp ? "is-app" : ""}`}>
        <header className="portal-head">
          <div>{(window as any).__APP__ === "customer" ? <a href="/" className="portal-home"><b>{me.company.short}</b></a> : <b>{isApp ? `${me.company.short.split(" ")[0].charAt(0)}${me.company.short.split(" ")[0].slice(1).toLowerCase()} Water` : me.company.short}</b>}<small>{isApp ? "My Water" : "Customer portal"}</small></div>
          <div className="portal-user"><Inbox />{me.user.name}<button className="link-dark" onClick={out}>Sign out</button></div>
        </header>
        {isApp ? <nav className="app-tabbar" aria-label="Main">
          <NavLink end to="/portal"><span aria-hidden>🏠</span>Home</NavLink>
          <NavLink to="/portal/complaints"><span aria-hidden>💬</span>Help</NavLink>
          <NavLink to="/portal/requests"><span aria-hidden>🧾</span>Services</NavLink>
          <NavLink to="/portal/connections"><span aria-hidden>🚰</span>Connect</NavLink>
        </nav> : <nav className="portal-nav">
          <NavLink end to="/portal">My accounts</NavLink><NavLink to="/portal/complaints">Complaints</NavLink><NavLink to="/portal/requests">Account requests</NavLink>
          <NavLink to="/portal/connections">New connection</NavLink>
        </nav>}
        <main className="portal-main">
          <Routes>
            <Route index element={<Home />} />
            <Route path="account/:acc" element={<AccountHub phone={me.user.phone} plansSlot={(acc, done) => <Plans acc={acc} onDone={done} />} />} />
            <Route path="complaints" element={<Complaints />} />
            <Route path="complaints/new" element={<NewComplaint accounts={me.accounts} />} />
            <Route path="complaints/:ref" element={<ComplaintView />} />
            <Route path="requests" element={<Requests />} />
            <Route path="requests/new" element={<NewRequest />} />
            <Route path="requests/:ref" element={<RequestView />} />
            <Route path="connections" element={<Connections />} />
            <Route path="connections/new" element={<NewConnection />} />
            <Route path="connections/:id" element={<ConnectionView />} />
          </Routes>
        </main>
        <footer className="portal-foot">{me.company.name} · {me.company.phone} · {me.company.email} · Pay via M-Pesa Paybill {me.company.paybill}</footer>
      </div>
    </Ctx.Provider>
  );
}

// ------------------------------------------------------------------ accounts
function Home() {
  const { me, reload } = useMe();
  const [acc, setAcc] = useState("");
  const [msg, setMsg] = useState("");
  const [pending, setPending] = useState<any>(null);
  const [code, setCode] = useState("");
  const link = async () => { setMsg(""); try { const r = await post("/portal/accounts/link", { acc_no: acc }); setMsg(r.message ?? "Account linked.");
    if (r.status === "CODE_SENT") setPending({ ...r, acc_no: acc }); else { setAcc(""); reload(); } } catch (e: any) { setMsg(e.message); } };
  const confirm = async () => { setMsg(""); try { const r = await post("/portal/accounts/link/verify", { verification_id: pending.verification_id, code });
    setMsg(r.message); setPending(null); setCode(""); setAcc(""); reload(); } catch (e: any) { setMsg(e.message); } };
  return (
    <>
      <h1>My accounts</h1>
      {!me.accounts.length && <p>Add your water account to see your bills and pay. Accounts registered with your mobile number or ID number are added straight away; any other account is checked by customer service first, so only the account holder can see it.</p>}
      {me.accounts.filter((a) => a.status === "LINKED").length > 1 && <div className="hub-total">Total due on your accounts <b>{kes(me.accounts.filter((a) => a.status === "LINKED").reduce((s, a) => s + Math.max(0, Number(a.balance ?? 0)), 0))}</b></div>}
      <div className="portal-cards">{me.accounts.map((a) => a.status === "LINKED" ? (
        <div key={a.acc_no} className="portal-card">
          <Link to={`/portal/account/${a.acc_no}`} className="portal-card-link">
            <div className="small-note">Account {a.acc_no}</div><b>{a.name}</b>
            <div className="portal-bal">{kes(Math.abs(a.balance))}<span>{a.balance > 0 ? "to pay" : a.balance < 0 ? "in credit" : "paid up"}</span></div>
            <div className="small-note">{a.zone} · {lower(a.service)} · {a.acc_status}{a.access === "READONLY" && <span className="badge warn" style={{ marginLeft: 6 }}>closed · view only</span>}</div></Link>
          <div className="portal-card-act">
            {a.balance > 0 && <Link className="btn small" to={`/portal/account/${a.acc_no}?tab=overview&pay=1`}>Pay</Link>}
            {a.access === "FULL" && a.meter_no && !String(a.service ?? "").startsWith("SEWER") && <Link className="btn ghost small" to={`/portal/account/${a.acc_no}?tab=readings`}>Read meter</Link>}
            <Link className="btn ghost small" to={`/portal/account/${a.acc_no}?tab=statement`}>Statement</Link></div></div>)
        : <div key={a.acc_no} className="portal-card muted"><div className="small-note">Account {a.acc_no}</div>
          <b>{a.status === "PENDING" ? "Waiting for our office" : a.status === "REVOKED" ? "Removed from your profile" : "Not linked"}</b>
          <div className="small-note">{a.status === "PENDING" ? "This account has no phone number on record: bring your ID to our office (or call us) to add it."
            : a.status === "REVOKED" ? "The phone number registered on this account changed. Add it again to verify." : "The details did not match. Visit our office."}</div></div>)}</div>
      {(me.closed_hidden ?? 0) > 0 && <p className="small-note">{me.closed_hidden} closed account(s) are no longer shown: closed accounts stay visible for {me.closed_grace_days} days after closing (or while still being settled), then only alongside an open account. Call us for an old statement.</p>}
      <div className="card" style={{ maxWidth: 520 }}><b>Add an account</b>
        {!pending ? <div style={{ display: "flex", gap: 8, marginTop: 8 }}><input value={acc} onChange={(e) => setAcc(e.target.value)} placeholder="Account number on your bill" style={{ flex: 1 }} /><button disabled={!acc} onClick={link}>Add</button></div>
          : <div style={{ marginTop: 8 }}>
            <label className="f">Code sent to {pending.sent_to} (the phone registered on account {pending.acc_no})
              <input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></label>
            {pending.note && <div className="small-note">{pending.note}</div>}
            <div style={{ display: "flex", gap: 8, marginTop: 6 }}><button disabled={code.length !== 6} onClick={confirm}>Add account</button><button className="ghost" onClick={() => { setPending(null); setMsg(""); }}>Cancel</button></div></div>}
        {msg && <div className="small-note" style={{ marginTop: 6 }}>{msg}</div>}
        <div className="small-note" style={{ marginTop: 8 }}>Accounts registered to your number ({"0" + me.user.phone.slice(3)}) are added automatically. For any other account we send a code to the phone registered on it.</div></div>
    </>
  );
}

/** Payment plans of one account (shown in the account hub): current agreements and the self-service offer for arrears. */
function Plans({ acc, onDone }: { acc: string; onDone: (m: string) => void }) {
  const [d, setD] = useState<any>(null);
  const reload = () => get(`/portal/accounts/${acc}`).then(setD).catch(() => undefined);
  useEffect(() => { reload(); }, [acc]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!d) return <p>Loading…</p>;
  const bal = d.balance.balance;
  return <>
    {bal > 0 && !d.plans.some((p: any) => p.plan_type === "ARREARS" && ["ACTIVE", "PENDING"].includes(p.status)) && <ArrangementOffer acc={acc} onDone={(m) => { onDone(m); reload(); }} />}
    <div className="card">{!d.plans.length ? <p className="muted">No payment agreements yet.</p> : d.plans.map((p: any) => <div key={p.plan_no} style={{ marginBottom: 12 }}>
      <b>{p.plan_no}</b> · {p.plan_type === "MATERIALS" ? "connection materials" : "arrears"} · {p.installments} × {kes(p.installment)} · {lower(p.status)}
      <ul className="trail">{(p.schedule ?? []).map((s: any) => <li key={s.n}>{s.n}. {s.due} · {kes(s.amount)} · {lower(s.status)}</li>)}</ul></div>)}</div>
  </>;
}

// ------------------------------------------------------------------ v4.2 self-service arrangement
function ArrangementOffer({ acc, onDone }: { acc: string; onDone: (m: string) => void }) {
  const [months, setMonths] = useState<number | "">("");
  const [q, setQ] = useState<any>(null);
  const [err, setErr] = useState("");
  const [agree, setAgree] = useState(false);
  useEffect(() => { get(`/portal/accounts/${acc}/arrangement${months ? `?months=${months}` : ""}`).then((r) => { setQ(r); setErr(""); }).catch((e) => setErr(e.message)); }, [acc, months]);
  if (err && !q) return null;
  if (!q) return null;
  if (q.blockers?.length) return <div className="card"><b>Pay in instalments</b><p className="small-note">An arrangement cannot be set up online for this account ({q.blockers.join("; ")}). Please call us.</p></div>;
  const send = async () => { try { const r = await post(`/portal/accounts/${acc}/arrangement`, { months: q.months, agree: true }); onDone(r.status === "ACTIVE" ? `Agreement ${r.plan_no} is active. Pay the first amount of ${kes(r.down_payment)} within 3 days.` : `Agreement ${r.plan_no} sent for approval (${r.approval_label.toLowerCase()}). We will SMS you.`); } catch (e: any) { setErr(e.message); } };
  return <div className="card"><b>Clear your balance in instalments</b>
    <p className="small-note">Pay {kes(q.down_payment)} now ({q.policy.min_down_pct}%), then {kes(q.instalment)} a month for {q.months} months, on top of your monthly bill (about {kes(q.monthly_commitment)} a month in total). While you keep to it, your supply will not be disconnected.</p>
    <label className="f">Months<select value={months || q.months} onChange={(e) => setMonths(Number(e.target.value))}>{Array.from({ length: q.policy.max_months }, (_, i) => i + 1).map((m) => <option key={m} value={m}>{m}</option>)}</select></label>
    <ul className="trail">{q.schedule.map((s: any) => <li key={s.n}>{s.label}: {s.due} · {kes(s.amount)}</li>)}</ul>
    <label className="chk"><input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} /> I agree to pay on these dates. If I miss two payments the agreement ends and the full balance is due.</label>
    {err && <div className="err">{err}</div>}
    <button disabled={!agree} onClick={send} style={{ marginTop: 8 }}>Set up the agreement</button></div>;
}

// ------------------------------------------------------------------ requests
function Requests() {
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { get<any[]>("/portal/requests").then(setRows).catch(() => setRows([])); }, []);
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h1>Account requests</h1><Link className="btn" to="/portal/requests/new">New request</Link></div>
      {!rows ? <p>Loading…</p> : !rows.length ? <p className="muted">Nothing yet.</p> : <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Reference</th><th className="l">What</th><th className="l">Account</th><th className="l">Raised</th><th className="l">Status</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.ref} className="clickable"><td className="l"><Link to={`/portal/requests/${r.ref}`}>{r.ref}</Link></td><td className="l">{r.subject}{r.category ? ` · ${lower(r.category)}` : ""}</td>
          <td className="l">{r.acc_no ?? "–"}</td><td className="l small-note">{dateTime(r.created_at)}</td><td className="l"><span className="badge">{lower(r.status)}</span></td></tr>)}</tbody></table></div>}
    </>
  );
}

function NewRequest() {
  const { me } = useMe();
  const nav = useNavigate();
  const sp = new URLSearchParams(window.location.search);
  const linked = me.accounts.filter((a) => a.status === "LINKED");
  const [f, setF] = useState<any>({ kind: sp.get("kind") ?? "DETAILS_UPDATE", acc_no: sp.get("acc") ?? linked[0]?.acc_no ?? "", category: "", description: "", details: {} });
  const [docs, setDocs] = useState<Att[]>([]);
  const [err, setErr] = useState("");
  const set = (k: string, v: any) => setF({ ...f, details: { ...f.details, [k]: v } });
  const submit = async () => { setErr(""); try { const r = await post("/portal/requests", { ...f, documents: docs }); nav(String(r.ref).startsWith("TK") ? `/portal/complaints/${r.ref}` : `/portal/requests/${r.ref}`); } catch (e: any) { setErr(e.message); } };
  const needsDocs = f.kind === "DETAILS_UPDATE" ? ["ID"] : f.kind === "INCIDENT" && f.category === "METER_THEFT" ? ["POLICE_ABSTRACT"] : [];
  return (
    <>
      <h1>New request</h1>
      <div className="card" style={{ maxWidth: 720 }}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="f">What is it about<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value, category: "", details: {} })}>{Object.entries(me.kinds).filter(([k]) => !["COMPLAINT", "INCIDENT"].includes(k)).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
            <span className="small-note">A problem with water, sewer, a meter or a bill? <Link to="/portal/complaints/new">Report it here</Link></span></label>
          <label className="f">Account<select value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value })}><option value="">{f.kind === "COMPLAINT" ? "Not about an account" : "Choose…"}</option>{linked.map((a) => <option key={a.acc_no} value={a.acc_no}>{a.acc_no} · {a.name}</option>)}</select></label>
          {f.kind === "COMPLAINT" && <label className="f">Type<select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}><option value="">–</option>{me.complaint_categories.map((c) => <option key={c} value={c}>{lower(c)}</option>)}</select></label>}
          {f.kind === "INCIDENT" && <label className="f">Incident<select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}><option value="">Choose…</option>{Object.entries(me.incident_categories).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>}
          {f.kind === "ADD_SERVICE" && <AddableService url={f.acc_no ? `/portal/accounts/${f.acc_no}/addable` : null} onPick={(v) => set("service", v)} />}
          {f.kind === "TARIFF_REVIEW" && <>
            <label className="f">Category you should be on<select value={f.details.new_category ?? ""} onChange={(e) => set("new_category", e.target.value)}><option value="">Choose…</option>{me.categories.map((c) => <option key={c}>{c}</option>)}</select></label>
            <label className="f">If part of your deposit is due back<select value={f.details.refund_as ?? "OFFSET"} onChange={(e) => set("refund_as", e.target.value)}><option value="OFFSET">Use it to pay my bill</option><option value="CASH">Refund it to me</option></select></label></>}
        </div>
        {f.kind === "DETAILS_UPDATE" && <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginTop: 10 }}>
          {Object.entries(me.updatable).map(([k, l]) => <label key={k} className="f">{l} (new)<input value={f.details[k] ?? ""} onChange={(e) => set(k, e.target.value)} /></label>)}</div>}
        <label className="f" style={{ marginTop: 10 }}>{f.kind === "CLOSURE" ? "Why are you closing the account, and when can we read the meter?" : "Details"}<textarea rows={4} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
        <div style={{ marginTop: 10 }}><b>Attachments</b>{needsDocs.length > 0 && <span className="small-note"> (required: {needsDocs.map((k) => me.document_kinds[k]).join(", ")})</span>}
          <DocPicker kinds={me.document_kinds} value={docs} onChange={setDocs} required={needsDocs} allowed={["ID", "POLICE_ABSTRACT", "PHOTO", "CERTIFICATE", "OTHER"]} /></div>
        {err && <div className="err">{err}</div>}
        <div style={{ display: "flex", gap: 8, marginTop: 12 }}><button onClick={submit}>Submit</button><button className="ghost" onClick={() => nav(-1)}>Cancel</button></div>
      </div>
    </>
  );
}

function RequestView() {
  const { ref } = useParams();
  const [d, setD] = useState<any>(null);
  const [note, setNote] = useState("");
  const load = () => get(`/portal/requests/${ref}`).then(setD);
  useEffect(() => { load(); }, [ref]);
  if (!d) return <p>Loading…</p>;
  const r = d.request;
  const send = async () => { await post(`/portal/requests/${ref}/notes`, { note }); setNote(""); load(); };
  return (
    <>
      <Link to="/portal/requests" className="small-note">← Requests</Link>
      <h1 style={{ marginBottom: 2 }}>{r.ref} · {d.kinds[r.kind]}</h1>
      <div className="small-note">{r.acc_no ? `Account ${r.acc_no} · ` : ""}raised {dateTime(r.created_at)} · <span className="badge">{lower(r.status)}</span></div>
      {r.resolution && <div className="callout info" style={{ margin: "10px 0" }}>{r.resolution}</div>}
      {r.outcome?.message && <div className="callout info" style={{ margin: "10px 0" }}>{r.outcome.message}</div>}
      <div className="card"><p style={{ whiteSpace: "pre-wrap", marginTop: 0 }}>{r.description}</p>
        {Object.keys(r.details ?? {}).length > 0 && <ul className="trail">{Object.entries(r.details).map(([k, v]: any) => <li key={k}>{lower(k)}: <b>{String(v)}</b></li>)}</ul>}
        {d.documents.length > 0 && <div className="small-note">Attached: {d.documents.map((x: any) => <a key={x.id} href={`/api/portal/documents/${x.id}`} target="_blank" rel="noreferrer" style={{ marginRight: 8 }}>{x.filename}</a>)}</div>}</div>
      <h3>Messages</h3>
      <div className="thread">{d.notes.map((n: any) => <div key={n.id} className={`msg ${n.from_customer ? "me" : ""}`}><div>{n.note}</div><small>{n.from_customer ? "You" : "Customer service"} · {dateTime(n.at)}</small></div>)}
        {!d.notes.length && <p className="muted">No messages yet.</p>}</div>
      {!["DONE", "REJECTED", "CANCELLED"].includes(r.status) && <div style={{ display: "flex", gap: 8, marginTop: 8 }}><input style={{ flex: 1 }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Write a message" /><button disabled={!note.trim()} onClick={send}>Send</button>
        <button className="ghost" onClick={async () => { if (window.confirm("Withdraw this request?")) { await put(`/portal/requests/${ref}/cancel`, { reason: "" }); load(); } }}>Withdraw</button></div>}
    </>
  );
}

// ------------------------------------------------------------------ new connections
const FLOW: [string, string][] = [["SUBMITTED", "Received"], ["SURVEY", "Site survey"], ["SURVEYED", "Under approval"], ["APPROVED", "Approved — pay"], ["PAID", "Paid — account opened"], ["INSTALLING", "Meter being installed"], ["ACTIVE", "Connected"]];

function Connections() {
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { get<any[]>("/portal/connections").then(setRows).catch(() => setRows([])); }, []);
  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><h1>New water / sewer connection</h1><Link className="btn" to="/portal/connections/new">Apply</Link></div>
      <p className="small-note">Apply online with your ID and proof of ownership (title deed, allotment letter, sale agreement or lease) and the location of the premises. We survey the site, approve, and send you the amount to pay. Your account number is issued once you pay.</p>
      {!rows ? <p>Loading…</p> : !rows.length ? <p className="muted">No applications yet.</p> : <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Reference</th><th className="l">Premises</th><th className="l">Applied</th><th>To pay</th><th className="l">Status</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.id}><td className="l"><Link to={`/portal/connections/${r.id}`}>{r.app_no}</Link></td><td className="l">{r.plot_no} {r.landmark}</td>
          <td className="l small-note">{dateTime(r.created_at)}</td><td>{r.upfront_amount ? kes(r.upfront_amount) : "–"}</td><td className="l"><span className="badge">{FLOW.find(([k]) => k === r.status)?.[1] ?? lower(r.status)}</span></td></tr>)}</tbody></table></div>}
    </>
  );
}

function NewConnection() {
  const { me } = useMe();
  const nav = useNavigate();
  const [f, setF] = useState<any>({ name: me.user.name, id_no: me.user.id_no ?? "", kra_pin: "", phone: "0" + me.user.phone.slice(3), email: me.user.email ?? "", category: me.categories[0],
    service: me.services?.[0]?.code ?? "WATER_ONLY", households: 1, plot_no: "", landmark: "", ownership: "TITLE_DEED", opening_reason: me.opening_reasons?.[0] ?? "", accounts_requested: 1, gender: "", postal_address: "", landlord_name: "", landlord_phone: "", landlord_id_no: "", same_as_landlord: false, applicant_type: "OWNER", tenant_kra_pin: "",
    sewer_basis: "", sewer_houses: "", sewer_avg_m3: "", sewer_source_acc: "", reason: "", latitude: null, longitude: null, finance_materials: false, finance_months: me.finance_max_months });
  const [docs, setDocs] = useState<Att[]>([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => { setErr(""); setBusy(true); try { const r = await post("/portal/connections", { ...f, documents: docs }); if (r.kind === "REQUEST") { nav("/portal/requests"); return; } nav(`/portal/connections/${r.id}`); } catch (e: any) { setErr(e.message); } setBusy(false); };
  const fld = (k: string, l: string, p: any = {}) => <label className="f" key={k}>{l}<input value={f[k] ?? ""} onChange={(e) => upd(k, e.target.value)} {...p} /></label>;
  const upd = (k: string, v: any) => setF((x: any) => { const n = { ...x, [k]: v }; if (n.same_as_landlord && ["landlord_name", "landlord_phone", "same_as_landlord"].includes(k)) { n.name = n.landlord_name || n.name; n.phone = n.landlord_phone || n.phone; } if (k === "applicant_type" && v === "TENANT") n.same_as_landlord = false; return n; });
  const hasSewer = String(f.service).includes("SEWER");
  const sewerOnly = hasSewer && !String(f.service).includes("WATER");
  const req = requiredDocs(f.applicant_type, hasSewer, sewerOnly ? f.sewer_basis : "");
  const tenant = f.applicant_type === "TENANT";
  return (
    <>
      <h1>Apply for a new connection</h1>
      <div className="card"><h3 style={{ marginTop: 0 }}>Who is applying?</h3>
        <div className="seg">{[["OWNER", "I own the property"], ["TENANT", "I am a tenant"], ["COMPANY", "A company / institution"]].map(([k, l]) => <button key={k} type="button" className={f.applicant_type === k ? "on" : ""} onClick={() => upd("applicant_type", k)}>{l}</button>)}</div>
        {tenant && <p className="small-note">As a tenant you need the landlord's consent, the tenancy agreement, the landlord's ID and the landlord's proof of ownership.</p>}</div>
      <div className="card"><h3 style={{ marginTop: 0 }}>1. Applicant</h3>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 10 }}>
          {fld("name", "Full name (or company)", { disabled: f.same_as_landlord })}{fld("id_no", "ID / passport / registration no")}{tenant ? fld("tenant_kra_pin", "Your KRA PIN (tenant)") : fld("kra_pin", "KRA PIN")}{fld("phone", "Mobile", { inputMode: "tel" })}{fld("email", "Email")}
          <label className="f">Gender<select value={f.gender} onChange={(e) => setF({ ...f, gender: e.target.value })}><option value="">–</option>{Object.entries(me.genders ?? {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          {fld("postal_address", "Postal address", { placeholder: "P.O. Box …" })}
          <label className="f">What do you need?<select value={f.opening_reason} onChange={(e) => setF({ ...f, opening_reason: e.target.value })}>{(me.opening_reasons ?? []).map((r) => <option key={r}>{r}</option>)}</select></label>
          {fld("accounts_requested", "Number of accounts", { type: "number", min: 1 })}
          {/additional|same plot|ownership|re-?open/i.test(f.opening_reason ?? "") && fld("existing_acc_no", /re-?open/i.test(f.opening_reason) ? "Closed account number *" : "Existing account number *")}</div>
        {/ownership/i.test(f.opening_reason ?? "") && <p className="small-note">The account moves into your name once approved; attach your ID and proof of ownership. The previous owner's details are archived and deleted after 90 days.</p>}
        {/additional|same plot|re-?open/i.test(f.opening_reason ?? "") && <p className="small-note">Documents already on that account are used; attach any that are missing or out of date.</p>}</div>
      <div className="card"><h3 style={{ marginTop: 0 }}>2. Premises</h3>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 10, marginBottom: 10 }}>
          {fld("plot_no", "Plot / LR number")}{fld("landmark", "Estate / landmark")}
          <label className="f">Use<select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{me.categories.map((c) => <option key={c}>{c}</option>)}</select></label>
          <label className="f">Service<select value={f.service} onChange={(e) => setF({ ...f, service: e.target.value })}>{(me.services ?? [{ code: "WATER_ONLY", label: "Water only" }]).map((s: any) => <option key={s.code} value={s.code}>{s.label}</option>)}</select></label>
          {fld("households", "Households / units", { type: "number" })}{fld("landlord_name", tenant ? "Landlord name *" : "Landlord / owner name")}{fld("landlord_phone", tenant ? "Landlord phone *" : "Landlord / owner phone")}
          {fld("landlord_id_no", tenant ? "Landlord ID no *" : "Landlord / owner ID no")}
          {!tenant && <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={f.same_as_landlord} onChange={(e) => upd("same_as_landlord", e.target.checked)} /> I am the landlord (use these name and phone details)</label>}
          {sewerOnly && <label className="f">How should the sewer be billed?<select value={f.sewer_basis} onChange={(e) => upd("sewer_basis", e.target.value)}><option value="">Choose…</option>{["HOUSES", "AVERAGE", "OWN_METER", "BOREHOLE"].map((k) => <option key={k} value={k}>{SEWER_BASIS[k]}</option>)}</select></label>}
          {sewerOnly && f.sewer_basis === "HOUSES" && fld("sewer_houses", "Houses / units on the sewer", { type: "number", min: 1 })}
          {sewerOnly && f.sewer_basis === "AVERAGE" && fld("sewer_avg_m3", "Average m³ a month", { type: "number", min: 0 })}
          {sewerOnly && f.sewer_basis === "BOREHOLE" && fld("sewer_source_acc", "Borehole permit number")}
          <label className="f" style={{ gridColumn: "1 / -1" }}>Anything we should know<textarea rows={2} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label></div>
        <b>Location of the premises (required)</b>
        <PointPicker lat={f.latitude} lon={f.longitude} onChange={(lat, lon) => setF({ ...f, latitude: lat, longitude: lon })} /></div>
      <div className="card"><h3 style={{ marginTop: 0 }}>3. Documents</h3>
        <DocChecklist required={req} kinds={me.document_kinds} value={docs} onChange={setDocs} />
        <details style={{ marginTop: 8 }}><summary className="small-note">Other documents (KRA PIN certificate, company certificate…)</summary>
          <DocPicker kinds={me.document_kinds} value={docs} onChange={setDocs} allowed={["KRA_PIN", "CERTIFICATE", "PHOTO", "OTHER"]} /></details>
        <p className="small-note">Your reference (sent by SMS) is your payment tag: use it as the account number on Paybill for any fee until your account number is issued.</p></div>
      <div className="card"><h3 style={{ marginTop: 0 }}>4. Paying for materials</h3>
        <label className="check"><input type="checkbox" checked={f.finance_materials} onChange={(e) => setF({ ...f, finance_materials: e.target.checked })} /> Pay for pipes and fittings in monthly instalments with my water bill</label>
        {f.finance_materials && <label className="f" style={{ maxWidth: 220, marginTop: 6 }}>Months<select value={f.finance_months} onChange={(e) => setF({ ...f, finance_months: Number(e.target.value) })}>{Array.from({ length: me.finance_max_months - 1 }, (_, i) => i + 2).map((m) => <option key={m} value={m}>{m}</option>)}</select></label>}
        <p className="small-note">The connection fee, the deposit and the first instalment are paid before the meter is installed.</p></div>
      {err && <div className="err">{err}</div>}
      <button disabled={busy || f.latitude == null} onClick={submit} style={{ padding: "12px 24px" }}>{busy ? "Sending…" : "Submit application"}</button>
    </>
  );
}

function ConnectionView() {
  const { id } = useParams();
  const { me } = useMe();
  const [d, setD] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [docs, setDocs] = useState<Att[]>([]);
  const load = () => get(`/portal/connections/${id}`).then(setD);
  useEffect(() => { load(); }, [id]);
  if (!d) return <p>Loading…</p>;
  const a = d.application;
  const idx = FLOW.findIndex(([k]) => k === a.status);
  const due = Math.max(0, Number(a.upfront_amount ?? 0) - d.paid);
  const pay = async () => { try { const r = await post(`/portal/connections/${id}/pay`, { amount: due }); setMsg(r.message ?? "Check your phone"); } catch (e: any) { setMsg(e.message); } };
  return (
    <>
      <Link to="/portal/connections" className="small-note">← Applications</Link>
      <h1 style={{ marginBottom: 2 }}>{a.app_no}</h1>
      <div className="small-note">{a.name} · {a.plot_no} {a.landmark} · {a.category} · {lower(a.service)}</div>
      {["REJECTED", "CANCELLED"].includes(a.status) ? <div className="callout warn" style={{ margin: "12px 0" }}>{a.status === "REJECTED" ? "Not approved" : "Cancelled"}{a.decision_note ? `: ${a.decision_note}` : ""}</div>
        : <ol className="steps">{FLOW.map(([k, l], i) => <li key={k} className={i < idx ? "done" : i === idx ? "now" : ""}>{l}</li>)}</ol>}
      {a.status === "APPROVED" && <div className="portal-paybox"><div><span>To pay now</span><b>{kes(due)}</b><small>paid so far {kes(d.paid)}</small></div>
        <div className="portal-paybtns"><button onClick={pay} disabled={due <= 0}>Pay with M-Pesa</button><button className="secondary" onClick={() => openPdf(`/connections/${id}/quotation.pdf`)}>Quotation (PDF)</button></div>
        <div className="small-note">Or M-Pesa Paybill <b>{me.company.paybill}</b>, account <b>{a.app_no}</b>. {a.finance_materials ? `Materials balance in ${a.finance_months} monthly instalments with your bill.` : ""}</div></div>}
      {msg && <div className="callout info">{msg}</div>}
      {a.acc_no && <div className="callout info" style={{ margin: "10px 0" }}>Your account number is <b>{a.acc_no}</b>. <Link to={`/portal/account/${a.acc_no}`}>Open the account</Link></div>}
      {d.quote && a.status !== "SUBMITTED" && <div className="card"><b>Quotation</b><table style={{ marginTop: 6 }}><tbody>{d.quote.lines.map((l: any, i: number) => <tr key={i}><td className="l">{l.description}</td><td>{kes(l.qty * l.rate)}</td></tr>)}
        <tr><td className="l"><b>Total</b></td><td><b>{kes(d.quote.total)}</b></td></tr>{d.quote.finance_months && <tr><td className="l">Pay now (materials over {d.quote.finance_months} months)</td><td><b>{kes(d.quote.upfront)}</b></td></tr>}</tbody></table></div>}
      <div className="card"><b>Documents</b><ul className="trail">{d.documents.map((x: any) => <li key={x.id}><a href={`/api/portal/documents/${x.id}`} target="_blank" rel="noreferrer">{d.missing_docs ? x.filename : x.filename}</a> · {lower(x.kind)}</li>)}</ul>
        {d.missing_docs.length > 0 && <div className="callout warn">Still needed: {d.missing_docs.map(lower).join(", ")}</div>}
        {["SUBMITTED", "SURVEY"].includes(a.status) && <><DocPicker kinds={me.document_kinds} value={docs} onChange={setDocs} />
          {docs.length > 0 && <button onClick={async () => { await post(`/portal/connections/${id}/documents`, { files: docs }); setDocs([]); load(); }}>Upload</button>}</>}</div>
    </>
  );
}
