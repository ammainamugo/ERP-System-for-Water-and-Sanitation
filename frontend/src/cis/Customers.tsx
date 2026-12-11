import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { get, openTab, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime, kes, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { MapBox, Modal, Status, UserBox, position } from "./common";
import { Register } from "./Connections";
import Closures from "./Closures";
import { connectionServices, useRefData } from "../refdata";

const FLOW: [string, string][] = [["SUBMITTED", "Applied"], ["SURVEYED", "Surveyed"], ["QUOTED", "Quoted"], ["PAID", "Paid"], ["INSTALLING", "Installing"], ["ACTIVE", "Active"]];

export default function Customers() {
  const [tab, setTab] = useState("term");
  return (
    <>
      <PageHeader title="Account closures"
        sub="Closures stage by stage: final reading and bill, meter removal and return to store, deposit refunded in cash or moved to another account (customer's code), approval."
        actions={<UserBox />} />
      <Tabs value={tab} onChange={setTab} tabs={[["term", "Closures queue"], ["old", "Earlier one-step closures"]]} />
      {tab === "term" && <Closures />}
      {tab === "old" && <><div className="callout" style={{ marginBottom: 10 }}>Closures opened before v4.10. Leads are in <Link to="/cis/marketing?tab=leads">Marketing &amp; leads</Link>.</div><Terminations /></>}
    </>
  );
}

const CATS = ["Residential(individual)", "MULTI DWELLING UNITS", "COMMERCIAL/INDUSTRIAL", "GOVERNMENT", "SCHOOLS < 600 M3 PER", "WATER KIOSKS"];

function Leads() {
  const notify = useNotify();
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/leads?${qs({ status, q })}`, [status, q]);
  const [f, setF] = useState<any>(null);
  const [toApp, setToApp] = useState<any>(null);
  const fu = d.data?.funnel ?? {};
  const [dup, setDup] = useState(false);
  useEffect(() => { if (!f) setDup(false); }, [f]);       // the duplicate warning belongs to one form
  const save = async () => {
    try { f.id ? await put(`/cis/leads/${f.id}`, f) : await post("/cis/leads", { ...f, force: dup }); notify({ tone: "success", title: "Lead saved" }); setF(null); setDup(false); d.reload(); }
    catch (e: any) { if (e.status === 409) setDup(true); notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  return (
    <>
      <div className="pipeline">{[["", "All"], ["NEW", "New"], ["CONTACTED", "Contacted"], ["APPLIED", "Applied"], ["LOST", "Lost"]].map(([k, l]) =>
        <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}<b>{n0(k ? fu[k] ?? 0 : Object.values(fu).reduce((s: number, v: any) => s + v, 0))}</b></button>)}</div>
      {d.data?.sources?.length > 0 && <div className="chips" style={{ marginBottom: 10 }}>{d.data.sources.map((s: any) => <span key={s.k} className="chip">{s.k} <b>{s.n}</b> <span className="muted">· {s.won} applied ({(s.won / s.n * 100).toFixed(0)}%)</span></span>)}</div>}
      <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} /></label><span className="spacer" />
        {can("customers", "add") && <button onClick={() => setF({ name: "", phone: "", location: "", zone: "", source: "CAMPAIGN", campaign: "", interest: "WATER", note: "", follow_up: "" })}><Icon name="plus" size={15} /> New lead</button>}</div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Lead</th><th className="l">Prospect</th><th className="l">Location</th><th className="l">Source / campaign</th><th className="l">Interest</th><th className="l">Follow up</th><th className="l">Status</th><th></th></tr></thead>
        <tbody>{(d.data?.rows ?? []).map((l: any) => <tr key={l.id}><td className="l mono">{l.lead_no}</td><td className="l"><b>{l.name}</b><div className="small-note">{l.phone}</div></td>
          <td className="l">{l.location} {l.zone ? `· ${l.zone}` : ""}</td><td className="l small-note">{l.source} {l.campaign ? `· ${l.campaign}` : ""}</td><td className="l">{l.interest}</td>
          <td className="l">{l.follow_up ?? "–"}</td><td className="l"><span className="badge">{l.status.toLowerCase()}</span></td>
          <td style={{ whiteSpace: "nowrap" }}>{can("customers", "edit") && <button className="ghost small" onClick={() => setF({ ...l })}>Edit</button>}
            {can("customers", "add") && l.status !== "APPLIED" && <button className="ghost small" onClick={() => setToApp(l)}>Apply →</button>}</td></tr>)}</tbody>
      </table></div></div>
      {f && <Modal title={f.id ? `Lead ${f.lead_no}` : "New lead"} onClose={() => setF(null)}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          {[["name", "Name"], ["phone", "Phone"], ["email", "Email"], ["location", "Location / estate"], ["zone", "Zone"], ["plot_no", "Plot no"], ["campaign", "Campaign"], ["assigned_to", "Follow-up officer"]].map(([k, l]) =>
            <label key={k} className="f">{l}<input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>)}
          <label className="f">Source<select value={f.source ?? ""} onChange={(e) => setF({ ...f, source: e.target.value })}>{["CAMPAIGN", "WALK_IN", "REFERRAL", "FIELD", "SOCIAL_MEDIA", "RADIO"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <label className="f">Interest<select value={f.interest ?? ""} onChange={(e) => setF({ ...f, interest: e.target.value })}><option>WATER</option><option>SEWER</option><option>BOTH</option></select></label>
          <label className="f">Status<select value={f.status ?? "NEW"} onChange={(e) => setF({ ...f, status: e.target.value })}>{["NEW", "CONTACTED", "LOST"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <label className="f">Follow-up date<input type="date" value={f.follow_up ?? ""} onChange={(e) => setF({ ...f, follow_up: e.target.value })} /></label>
          <label className="f" style={{ gridColumn: "1 / -1" }}>Note<input value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={() => setF(null)}>Cancel</button><button onClick={save}>Save</button></div>
      </Modal>}
      {toApp && <Register lead={toApp} onClose={() => setToApp(null)} onDone={() => { setToApp(null); d.reload(); }} />}
    </>
  );
}

function Terminations() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any[]>("/cis/terminations");
  const [f, setF] = useState<any>(null);
  const [acc, setAcc] = useState<any>(null);
  const look = async (a: string) => { try { setAcc(await get(`/cis/customers/${a}`)); } catch { setAcc(null); } };
  const act = async (fn: () => Promise<any>, msg: (r: any) => string) => { try { const r = await fn(); notify({ tone: "success", title: msg(r) }); d.reload(); setF(null); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  return (
    <>
      <div className="toolbar"><span className="spacer" />{can("customers", "add") && <button onClick={() => setF({ acc_no: "", final_reading: "", reason: "" })}><Icon name="plus" size={15} /> Close an account</button>}</div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Termination</th><th className="l">Account</th><th className="l">Reason</th><th>Final reading</th><th className="l">Final bill</th><th>Balance</th><th>Deposit</th><th>Refund due</th><th className="l">Status</th><th></th></tr></thead>
        <tbody>{(d.data ?? []).map((t: any) => <tr key={t.id}><td className="l mono">{t.term_no}</td><td className="l"><Link to={`/cis/accounts/${t.acc_no}`}>{t.acc_no}</Link><div className="small-note">{t.name}</div></td>
          <td className="l small-note">{t.reason}</td><td>{n0(t.final_reading)}</td><td className="l mono">{t.final_invoice_no ?? "–"}</td><td>{n0(t.balance_at_close)}</td><td>{n0(t.deposit_held)}</td><td><b>{n0(t.refund_due)}</b></td>
          <td className="l"><Status s={t.status} /><div className="small-note">{t.requested_by}{t.approved_by ? ` → ${t.approved_by}` : ""}</div></td>
          <td style={{ whiteSpace: "nowrap" }}>{t.status === "REQUESTED" && can("customers", "approve") && <>
            <button className="ghost small" onClick={() => { const pay_to = Number(t.refund_due) > 0 ? window.prompt("Refund to (M-Pesa number or bank account)", "") : ""; act(() => post(`/cis/terminations/${t.id}/approve`, { payee: { payee: t.name, method: "MPESA", pay_to } }), (r) => r.refund_no ? `Closed — refund ${r.refund_no} raised` : "Account closed"); }}>Approve</button>
            <button className="ghost small" onClick={() => act(() => post(`/cis/terminations/${t.id}/reject`, {}), () => "Rejected")}>Reject</button></>}</td></tr>)}</tbody>
      </table></div></div>
      {f && <Modal title="Close an account (termination)" onClose={() => setF(null)}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="f">Account<input value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value })} onBlur={(e) => look(e.target.value)} /></label>
          <label className="f">Final meter reading<input type="number" value={f.final_reading} onChange={(e) => setF({ ...f, final_reading: e.target.value })} /></label>
          <label className="f" style={{ gridColumn: "1 / -1" }}>Reason<input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} placeholder="e.g. moving out; premises demolished" /></label>
        </div>
        {acc && <p className="small-note">{acc.account.name} · last reading {n0(acc.account.last_reading)} · balance {kes(acc.balance.balance)} · deposit held {kes(acc.deposit)}</p>}
        <p className="small-note">The final reading is billed now; the deposit is set against the balance on approval and anything left over is raised as a refund.</p>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}><button className="secondary" onClick={() => setF(null)}>Cancel</button>
          <button disabled={!f.acc_no} onClick={() => act(() => post("/cis/terminations", f), (r) => `${r.term_no}: final bill ${r.final_invoice ?? "none"}, refund due ${kes(r.refund_due)}${r.still_owed ? `, still owed ${kes(r.still_owed)}` : ""}`)}>Request termination</button></div>
      </Modal>}
    </>
  );
}

function Fees() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>("/cis/applications/fees");
  const [f, setF] = useState<any>(null);
  const v = f ?? d.data;
  if (!v) return <Loading />;
  const save = async () => { try { await put("/cis/applications/fees", v); notify({ tone: "success", title: "Charges saved" }); setF(null); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  const set = (k: string, val: any) => setF({ ...v, [k]: val });
  return (
    <div className="card" style={{ maxWidth: 640 }}>
      <h2 style={{ marginTop: 0 }}>Connection charges used in quotations</h2>
      <table><tbody>
        {[["connection_fee", "Water connection fee"], ["sewer_connection", "Sewer connection fee"], ["free_metres", "Pipe included (m)"], ["per_metre", "Pipe and fittings per extra metre"]].map(([k, l]) =>
          <tr key={k}><td className="l">{l}</td><td><input type="number" disabled={!can("customers", "edit")} value={v[k]} onChange={(e) => set(k, Number(e.target.value))} style={{ width: 120 }} /></td></tr>)}
        <tr className="grp"><td className="l" colSpan={2}><b>Deposit by category</b></td></tr>
        {Object.entries(v.deposit).map(([k, amt]: any) => <tr key={k}><td className="l">{k === "_default" ? "Any other category" : k}</td>
          <td><input type="number" disabled={!can("customers", "edit")} value={amt} onChange={(e) => set("deposit", { ...v.deposit, [k]: Number(e.target.value) })} style={{ width: 120 }} /></td></tr>)}
      </tbody></table>
      {can("customers", "edit") && <button disabled={!f} onClick={save} style={{ marginTop: 10 }}>Save</button>}
    </div>
  );
}
