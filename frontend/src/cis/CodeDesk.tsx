/* v4.8 Verification codes & SMS outbox. Until an SMS provider is connected (and whenever an SMS does not arrive), customers who
   register in the portal / app, reset a password or track a report can ask customer service for their one-time code: the agent
   searches THE CUSTOMER'S OWN mobile number and reads the code out. Only codes of the last 15 minutes are shown, only for the
   number searched, and every look-up is written to the audit trail. The outbox shows every SMS the system wrote, codes masked. */
import { useState } from "react";
import { get, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime } from "../format";
import { UserBox } from "./common";

export default function CodeDesk() {
  const { can } = useAuth();
  const [tab, setTab] = useState(can("otp_desk", "view") ? "codes" : "outbox");
  return <>
    <PageHeader title="Verification codes & SMS" sub="Read a customer's one-time code to them while SMS is not connected (or when a message did not arrive), and see every SMS the system has written."
      actions={<UserBox />} />
    <Tabs value={tab} onChange={setTab} tabs={[...(can("otp_desk", "view") ? [["codes", "Code desk"] as [string, string]] : []),
      ...(can("messaging", "view") ? [["outbox", "SMS outbox"] as [string, string]] : [])]} />
    {tab === "codes" ? <Codes /> : <Outbox />}
  </>;
}

function Codes() {
  const [phone, setPhone] = useState("");
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState("");
  const look = async (e?: React.FormEvent) => {
    e?.preventDefault(); setErr(""); setD(null);
    try { setD(await get(`/cis/integrity/comms/codes?${qs({ phone })}`)); } catch (x: any) { setErr(x.message); }
  };
  return <div className="card" style={{ maxWidth: 760 }}>
    <form className="toolbar" onSubmit={look}>
      <label className="f">Customer's mobile number<input autoFocus inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="07xx xxx xxx" /></label>
      <button disabled={phone.replace(/\D/g, "").length < 9}>Find code</button>
    </form>
    <div className="callout info" style={{ margin: "8px 0 12px" }}>
      <b>Before reading a code:</b> confirm you are speaking to the owner of this number — ask them to call from it, or check their ID at the counter.
      Never read a code to someone asking about another person's number. Every look-up is recorded against your name.
    </div>
    <ErrorBox error={err} />
    {d && <>
      {d.sms_connected && <p className="small-note">SMS is connected: the code was also sent to the phone. Ask the customer to check their messages first.</p>}
      {!d.codes.length ? <p className="muted">No code was requested for {d.phone} in the last 15 minutes. Ask the customer to request a code, then search again.</p> :
        <table className="coll-tbl"><thead><tr><th>Code</th><th>For</th><th>Requested</th><th>Valid until</th><th>State</th><th>SMS</th></tr></thead>
          <tbody>{d.codes.map((c: any) => { const live = c.state === "valid" && c.code; return <tr key={c.id} style={{ opacity: live ? 1 : 0.55 }}>
            <td><b className="mono" style={{ fontSize: live ? 26 : 15, letterSpacing: ".15em" }}>{live ? c.code : "••••••"}</b>{live ? <div className="small-note">the only code that works — read this one</div> : null}</td>
            <td>{c.purpose}</td><td>{dateTime(c.created_at)}</td><td>{dateTime(c.expires_at)}</td>
            <td><span className={`badge ${c.state === "valid" ? "ok" : c.state === "used" ? "" : "warn"}`}>{c.state}</span>{c.tries ? <div className="small-note">{c.tries} wrong tr{c.tries === 1 ? "y" : "ies"}</div> : null}</td>
            <td className="small-note">{String(c.sms ?? "").replace(/_/g, " ").toLowerCase()}</td></tr>; })}</tbody></table>}
    </>}
  </div>;
}

function Outbox() {
  const [f, setF] = useState({ phone: "", kind: "", status: "" });
  const d = useApi<any[]>(`/cis/integrity/comms/outbox?${qs({ ...f, limit: 300 })}`, [f.phone, f.kind, f.status]);
  return <>
    <div className="toolbar">
      <label className="f">Phone<input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} placeholder="any" /></label>
      <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="">All</option>
        {["otp", "crm_otp", "bill", "payment", "reminder", "notice", "outage", "crm"].map((k) => <option key={k}>{k}</option>)}</select></label>
      <label className="f">Status<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">All</option>
        {["NOT_CONFIGURED", "QUEUED", "RETRYING", "SENT", "DELIVERED", "FAILED", "DEAD"].map((k) => <option key={k} value={k}>{k.replace(/_/g, " ").toLowerCase()}</option>)}</select></label>
    </div>
    <p className="small-note">"Not configured" means the message is kept here because no SMS provider is connected yet; it is sent once one is (Admin → Settings → SMS) and the
      Communications hub re-queues it. One-time codes are masked here — use the Code desk.</p>
    <ErrorBox error={d.error} />
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="coll-tbl">
      <thead><tr><th>When</th><th>To</th><th>Account</th><th>Kind</th><th>Message</th><th>Status</th><th>By</th></tr></thead>
      <tbody>{!d.data ? <tr><td colSpan={7}><Loading /></td></tr> : !d.data.length ? <tr><td colSpan={7} className="muted">No messages.</td></tr> :
        d.data.map((m) => <tr key={m.id}><td className="small-note">{dateTime(m.created_at)}</td><td className="mono">{m.to_phone}</td><td>{m.acc_no ?? ""}</td><td>{m.kind}</td>
          <td style={{ whiteSpace: "normal", maxWidth: 460 }}>{m.message}</td><td><span className={`badge ${["SENT", "DELIVERED"].includes(m.status) ? "ok" : ["FAILED", "DEAD"].includes(m.status) ? "bad" : "warn"}`}>{String(m.status).replace(/_/g, " ").toLowerCase()}</span></td>
          <td className="small-note">{m.created_by}</td></tr>)}</tbody>
    </table></div></div>
  </>;
}
