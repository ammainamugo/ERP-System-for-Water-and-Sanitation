import { useState } from "react";
import { Link } from "react-router-dom";
import { post, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { useDebounced } from "../components/table";
import { dateTime, kes, n2 } from "../format";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

const TABS: [string, string][] = [["SUBMITTED", "Awaiting decision"], ["CHARGED", "Charged to customer"], ["NOT_CHARGED", "Utility cost"], ["REJECTED", "Rejected"], ["", "All"]];
const TONE: Record<string, string> = { SUBMITTED: "warn", CHARGED: "ok", NOT_CHARGED: "info", REJECTED: "bad" };

/** Repairs recorded by plumbers with the materials used; the office charges the customer (material invoice) or not. */
export default function Repairs() {
  const notify = useNotify();
  const { can, me } = useAuth();
  const [status, setStatus] = useState("SUBMITTED");
  const [qIn, setQIn] = useState("");
  const q = useDebounced(qIn, 250);
  const d = useApi<any[]>(`/cis/meters/repairs?${qs({ status })}`, [status]);
  const [cur, setCur] = useState<any>(null);
  const [note, setNote] = useState("");
  const [photo, setPhoto] = useState<string | null>(null);
  const rows = (d.data ?? []).filter((r) => !q || `${r.repair_no} ${r.acc_no} ${r.name} ${r.plumber} ${r.work_done} ${r.request_ref ?? ""} ${r.invoice_no ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const decide = async (decision: string) => {
    try { const r = await post(`/cis/meters/repairs/${cur.repair_no}/approve`, { decision, note }); notify({ tone: "success", title: r.invoice ? `Material invoice ${r.invoice} issued` : decision === "REJECT" ? "Rejected — stock put back" : "Recorded as a utility cost" }); setCur(null); setNote(""); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  return (
    <>
      <PageHeader title="Repairs & materials" sub="Repairs at customers' premises recorded by plumbers on the phone app, with the materials used. Charge the customer, treat as a utility cost, or reject." actions={<UserBox />} />
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Shown" value={String(rows.length)} hint={status ? TABS.find((t) => t[0] === status)?.[1] : "all repairs"} />
        <Stat label="Materials value" value={kes(rows.reduce((s, r) => s + Number(r.total || 0), 0))} hint="at catalogue prices" />
      </div>
      <Tabs value={status} onChange={setStatus} tabs={TABS} />
      <div className="filter-bar card-like"><input type="search" value={qIn} onChange={(e) => setQIn(e.target.value)} placeholder="Search: repair, account, customer, plumber, request, invoice…" /></div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="rows">
        <thead><tr><th className="l">Repair</th><th className="l">Account</th><th className="l">Work done</th><th className="l">Plumber</th><th>Materials</th><th className="l">Status</th><th /></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={7}><Loading /></td></tr> : rows.length === 0 ? <tr><td colSpan={7} className="empty">Nothing here.</td></tr> : rows.map((r) => (
          <tr key={r.repair_no} className="clickable" onClick={() => { setCur(r); setNote(""); }}>
            <td className="l mono">{r.repair_no}<div className="cell-sub">{dateTime(r.created_at)}{r.request_ref ? ` · ${r.request_ref}` : ""}</div></td>
            <td className="l"><Link to={`/cis/accounts/${r.acc_no}`} onClick={(e) => e.stopPropagation()}>{r.acc_no}</Link><div className="cell-sub">{r.name}</div></td>
            <td className="l">{r.work_done}{!r.chargeable && <span className="badge info" style={{ marginLeft: 4 }}>utility side</span>}</td>
            <td className="l">{r.plumber}</td><td><b>{n2(r.total)}</b><div className="cell-sub">{r.lines.length} item(s)</div></td>
            <td className="l"><span className={`badge ${TONE[r.status]}`}>{r.status === "SUBMITTED" ? "awaiting decision" : r.status.replace("_", " ").toLowerCase()}</span>{r.invoice_no && <div className="cell-sub">{r.invoice_no}</div>}</td>
            <td><button className="ghost small">Open</button></td></tr>))}</tbody></table></div></div>
      {cur && <Modal wide title={<>{cur.repair_no} · {cur.acc_no} {cur.name}</>} onClose={() => setCur(null)}>
        <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.4fr) minmax(0,1fr)", gap: 16 }}>
          <div>
            <p style={{ marginTop: 0 }}><b>{cur.work_done}</b></p>
            <p className="small-note">By {cur.plumber} · {dateTime(cur.created_at)}{cur.request_ref ? ` · for ${cur.request_ref}` : ""} · plumber says: {cur.chargeable ? "customer's side" : "utility side"}</p>
            {cur.lines.length ? <table className="rows compact"><thead><tr><th className="l">Material</th><th>Qty</th><th>Price</th><th>Amount</th></tr></thead>
              <tbody>{cur.lines.map((x: any, i: number) => <tr key={i}><td className="l">{x.name}<div className="cell-sub mono">{x.code}</div></td><td>{n2(x.qty)} {x.unit}</td><td>{n2(x.unit_price)}</td><td><b>{n2(x.amount)}</b></td></tr>)}
                <tr className="opening-row"><td className="l">Total</td><td /><td /><td>{kes(cur.total)}</td></tr></tbody></table> : <div className="callout info small">Labour only — no materials.</div>}
            {cur.decided_by && <div className="callout info small">{cur.status.replace("_", " ").toLowerCase()} by {cur.decided_by} · {dateTime(cur.decided_at)}{cur.decision_note ? ` — ${cur.decision_note}` : ""}{cur.invoice_no ? ` · invoice ${cur.invoice_no}` : ""}</div>}
          </div>
          <div>
            <div className="thumbs">{(cur.photos ?? []).map((p: string) => <button key={p} className="thumb-btn big" onClick={() => setPhoto(p)}><img src={`/api/cis/photos/${p}`} alt="repair" /></button>)}</div>
            {cur.latitude && <p className="small-note">GPS {Number(cur.latitude).toFixed(5)}, {Number(cur.longitude).toFixed(5)} · <a href={`https://www.google.com/maps?q=${cur.latitude},${cur.longitude}`} target="_blank" rel="noreferrer">map</a></p>}
            {cur.status === "SUBMITTED" && (can("meters", "approve") ? (cur.plumber === me?.username ? <div className="callout warn small">You recorded this repair: someone else decides.</div> : <>
              <label className="f">Note (required unless charging)<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. burst on the utility's communication pipe" /></label>
              <div className="decide-grid">
                <button disabled={!cur.lines.length} onClick={() => decide("CHARGE")}>Charge customer {kes(cur.total)}</button>
                <button className="secondary" disabled={!note.trim()} onClick={() => decide("NO_CHARGE")}>Utility cost (no invoice)</button>
                <button className="danger secondary" disabled={!note.trim()} onClick={() => decide("REJECT")}>Reject (put stock back)</button>
              </div></>) : <div className="callout warn small">You do not have the right to decide repairs.</div>)}
          </div>
        </div>
      </Modal>}
      {photo && <Modal title="Repair photo" onClose={() => setPhoto(null)}><img className="photo-full" src={`/api/cis/photos/${photo}`} alt="repair" /></Modal>}
    </>
  );
}
