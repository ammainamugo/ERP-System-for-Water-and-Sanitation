import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { download, get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { compact, dateTime, kes, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

const SEG_TONE: Record<string, string> = { SELF_CURE: "#12805c", EARLY: "#1E73BE", LATE: "#D9480F", DISCONNECT: "#B42318", DISCONNECTED: "#6B0F0F", PLAN: "#7A5AF8", INACTIVE: "#475467" };
const riskBg = (r: number) => r >= 70 ? "#fde8e8" : r >= 45 ? "#fff1e5" : r >= 25 ? "#fff8db" : "#e7f6ee";

export default function Debt() {
  const [tab, setTab] = useState("prom");
  return (
    <>
      <PageHeader title="Promises & messages"
        sub={<>Promises to pay, the message outbox and the reminder wording. Debtors are worked in the <Link to="/cis/collections">collections workbench</Link>; arrangements in <Link to="/cis/collections/arrangements">payment arrangements</Link>.</>}
        actions={<UserBox />} />
      <Tabs value={tab} onChange={setTab} tabs={[["prom", "Promises to pay"], ["out", "Message outbox"], ["set", "Settings & messages"]]} />
      {tab === "prom" && <Promises />}
      {tab === "out" && <Outbox />}
      {tab === "set" && <DebtSettings />}
    </>
  );
}

function Promises() {
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/cis/debt/promises?${qs({ status })}`, [status]);
  const rows = d.data ?? [];
  const kept = rows.filter((r) => r.status === "KEPT").length, done = rows.filter((r) => r.status !== "OPEN").length;
  return (
    <>
      <div className="pipeline">{[["", "All"], ["OPEN", "Open"], ["KEPT", "Kept"], ["PARTIAL", "Partly kept"], ["BROKEN", "Broken"]].map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}
        {!status && done > 0 && <span className="muted" style={{ alignSelf: "center", marginLeft: 10 }}>{(kept / done * 100).toFixed(0)}% of due promises kept</span>}</div>
      <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Account</th><th>Promised</th><th className="l">By</th><th>Paid since</th><th className="l">Status</th><th className="l">Taken by</th></tr></thead>
        <tbody>{rows.map((p) => <tr key={p.id}><td className="l">{p.acc_no}<div className="small-note">{p.name}</div></td><td>{n0(p.amount)}</td><td className="l">{p.due_date}</td><td>{n0(p.paid_amount)}</td>
          <td className="l"><span className={`badge ${p.status === "KEPT" ? "ok" : p.status === "BROKEN" ? "bad" : p.status === "PARTIAL" ? "warn" : ""}`}>{p.status.toLowerCase()}</span></td><td className="l small-note">{p.created_by} · {p.made_via}</td></tr>)}</tbody>
      </table></div>
    </>
  );
}

function Outbox() {
  const notify = useNotify();
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/cis/debt/outbox?${qs({ status })}`, [status]);
  return (
    <>
      <div className="toolbar">
        <label className="f">Status<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>{["NOT_CONFIGURED", "QUEUED", "SENT", "FAILED"].map((s) => <option key={s} value={s}>{s.replace("_", " ").toLowerCase()}</option>)}</select></label>
        <span className="spacer" />
        <button className="ghost" onClick={() => download(`/cis/debt/outbox/export?${qs({ status: status || "NOT_CONFIGURED" })}`)}><Icon name="download" size={15} /> CSV for a bulk-SMS portal</button>
        <button className="secondary" onClick={async () => { const r = await post("/cis/debt/outbox/send"); notify({ tone: "info", title: `${r.sent ?? 0} sent`, text: r.note }); d.reload(); }}>Send queued</button>
      </div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">When</th><th className="l">To</th><th className="l">Account</th><th className="l">Message</th><th className="l">Status</th></tr></thead>
        <tbody>{(d.data ?? []).map((m) => <tr key={m.id}><td className="l small-note">{dateTime(m.created_at)}<br />{m.created_by}</td><td className="l mono">{m.to_phone}</td><td className="l">{m.acc_no}</td>
          <td className="l small-note" style={{ maxWidth: 520 }}>{m.message}</td><td className="l"><span className="badge">{m.status.replace("_", " ").toLowerCase()}</span>{m.error ? <div className="small-note">{m.error}</div> : null}</td></tr>)}</tbody>
      </table></div></div>
    </>
  );
}

function DebtSettings() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>("/cis/debt/settings");
  const [f, setF] = useState<any>(null);
  useEffect(() => { if (d.data) setF(JSON.parse(JSON.stringify(d.data))); }, [d.data]);
  if (!f) return <Loading />;
  const save = async () => { try { await put("/cis/debt/settings", f); notify({ tone: "success", title: "Saved" }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  const NUM: [string, string][] = [["min_balance", "Chase balances from (KES)"], ["partial_pct", "Part payment asked for (% of balance, at least the monthly bill)"], ["notice_days", "Final notice period (days)"],
    ["disconnect_months", "Disconnection candidate from (months of bills owed)"], ["disconnect_no_pay_days", "…and no payment for (days)"], ["plan_max_months", "Longest payment plan (months)"],
    ["plan_min_down_pct", "Minimum down payment on a plan (%)"], ["reconnect_balance_max", "Reconnect automatically when the balance is at most (KES)"]];
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1.3fr)", gap: 14 }}>
      <div className="card"><h2 style={{ marginTop: 0 }}>Rules</h2><table><tbody>{NUM.map(([k, l]) => <tr key={k}><td className="l">{l}</td>
        <td><input type="number" disabled={!can("debt", "edit")} value={f[k]} onChange={(e) => setF({ ...f, [k]: Number(e.target.value) })} style={{ width: 100 }} /></td></tr>)}</tbody></table>
        <p className="small-note">Risk score (0–100) = months of bills owed (up to 40) + days since the last payment (up to 25) + months without a payment in the last six (up to 18) + broken promises (up to 16) − 10 when on a plan or promise. Value at risk = amount owed × risk.</p></div>
      <div className="card"><h2 style={{ marginTop: 0 }}>Messages</h2>
        <p className="small-note">Fields: {"{name} {acc} {balance} {partial} {months} {due} {instalment} {amount} {paybill} {phone} {company}"}</p>
        {Object.entries(f.templates).map(([k, v]: any) => <label key={k} className="f" style={{ marginBottom: 8 }}>{k.replace("_", " ")}<textarea rows={3} disabled={!can("debt", "edit")} value={v} onChange={(e) => setF({ ...f, templates: { ...f.templates, [k]: e.target.value } })} />
          <span className="small-note">{v.length} characters{v.length > 160 ? ` (${Math.ceil(v.length / 153)} SMS)` : ""}</span></label>)}
        {can("debt", "edit") && <button onClick={save}>Save</button>}</div>
    </div>
  );
}
