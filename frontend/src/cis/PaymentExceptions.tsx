import { useState } from "react";
import { Link } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { dateTime, kes, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

const TABS: [string, string][] = [["OPEN", "To reconcile"], ["PROPOSED", "Awaiting approval"], ["RESOLVED", "Receipted"], ["REFUND", "Refunded"], ["CLOSED", "Closed"], ["", "All"]];
const TONE: Record<string, string> = { OPEN: "warn", PROPOSED: "info", RESOLVED: "ok", REFUND: "", CLOSED: "" };
const LABEL: Record<string, string> = { OPEN: "open", PROPOSED: "awaiting approval", RESOLVED: "receipted", REFUND: "refund raised", CLOSED: "closed" };

/** Money received that could not be receipted automatically: allocate (maker–checker), refund or close. */
export default function PaymentExceptions() {
  const notify = useNotify();
  const { can, me } = useAuth();
  const [status, setStatus] = useState("OPEN");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/payments/exceptions?${qs({ status, q })}`, [status, q]);
  const [cur, setCur] = useState<any>(null);
  const [add, setAdd] = useState<any>(null);
  const sum = (st: string[]) => (d.data?.summary ?? []).filter((x: any) => st.includes(x.status));
  const tot = (st: string[]) => ({ n: sum(st).reduce((s: number, x: any) => s + Number(x.n), 0), a: sum(st).reduce((s: number, x: any) => s + Number(x.amount), 0) });
  const open = tot(["OPEN"]), prop = tot(["PROPOSED"]), done = tot(["RESOLVED"]), ref = tot(["REFUND", "CLOSED"]);
  const saveAdd = async () => {
    try { const r = await post("/cis/payments/exceptions", add); notify({ tone: "success", title: `${r.exc_no} recorded` }); setAdd(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not recorded", text: e.message }); }
  };
  return (
    <>
      <PageHeader title="Payment exceptions" sub="Payments that could not be receipted automatically. Allocate (with approval), refund or close each one."
        actions={<><UserBox />{can("payments", "add") && <button onClick={() => setAdd({ source: "BANK", trans_ref: "", amount: "", paid_at: new Date().toISOString().slice(0, 10), payer: "", phone: "", bill_ref: "", detail: "" })}><Icon name="plus" size={15} /> Record unidentified deposit</button>}</>} />
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="To reconcile" value={kes(open.a)} hint={`${n0(open.n)} payment(s)`} tone={open.n ? "warn" : undefined} />
        <Stat label="Awaiting approval" value={kes(prop.a)} hint={`${n0(prop.n)} allocation(s)`} />
        <Stat label="Receipted after review" value={kes(done.a)} hint={`${n0(done.n)} payment(s)`} tone="ok" />
        <Stat label="Refunded or closed" value={kes(ref.a)} hint={`${n0(ref.n)} payment(s)`} />
      </div>
      <div className="toolbar">
        <div className="seg">{TABS.map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}</div>
        <span className="spacer" />
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Reference, payer, phone, account typed" /></label>
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Exception</th><th className="l">Received</th><th className="l">Source / reference</th><th className="l">Payer</th><th className="l">Account typed</th><th className="l">Problem</th><th>Amount</th><th className="l">Status</th><th></th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={9}><Loading /></td></tr> : d.data.rows.length === 0 ? <tr><td colSpan={9} className="empty">Nothing here.</td></tr> : d.data.rows.map((e: any) => (
          <tr key={e.id} className="clickable" onClick={() => setCur(e)}>
            <td className="l mono">{e.exc_no}</td><td className="l small-note">{dateTime(e.paid_at)}</td>
            <td className="l">{d.data.sources[e.source] ?? e.source}<div className="mono small-note">{e.trans_ref ?? "–"}</div></td>
            <td className="l">{e.payer ?? "–"}<div className="small-note">{e.phone}</div></td>
            <td className="l mono">{e.bill_ref || "–"}</td>
            <td className="l">{d.data.reasons[e.reason] ?? e.reason}<div className="small-note">{e.detail}</div></td>
            <td><b>{n2(e.amount)}</b></td>
            <td className="l"><span className={`badge ${TONE[e.status] ?? ""}`}>{LABEL[e.status] ?? e.status}</span>
              {e.status === "PROPOSED" && <div className="small-note">→ {e.proposed_acc ?? e.proposed_app_no} by {e.proposed_by}</div>}
              {e.receipt_no && <div className="small-note">{e.receipt_no}</div>}{e.refund_no && <div className="small-note">{e.refund_no}</div>}</td>
            <td><button className="ghost small">Open</button></td></tr>))}</tbody>
      </table></div></div>
      {cur && <Resolve e={cur} meta={d.data} me={me?.username} can={can} onClose={() => setCur(null)} onDone={() => { setCur(null); d.reload(); }} />}
      {add && <Modal title="Record an unidentified payment" onClose={() => setAdd(null)}>
        <p className="small-note">Bank deposits, EFTs or cheques found on the bank statement without a usable account number. Record them here so they can be traced and allocated.</p>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="f">Source<select value={add.source} onChange={(e) => setAdd({ ...add, source: e.target.value })}>{Object.entries(d.data?.sources ?? {}).filter(([k]) => !k.startsWith("MPESA_PROMPT")).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="f">Reference (bank / cheque / transaction)<input value={add.trans_ref} onChange={(e) => setAdd({ ...add, trans_ref: e.target.value.toUpperCase() })} /></label>
          <label className="f">Amount (KES)<input type="number" value={add.amount} onChange={(e) => setAdd({ ...add, amount: e.target.value })} /></label>
          <label className="f">Date received<input type="date" value={add.paid_at} onChange={(e) => setAdd({ ...add, paid_at: e.target.value })} /></label>
          <label className="f">Payer (as on the statement)<input value={add.payer} onChange={(e) => setAdd({ ...add, payer: e.target.value })} /></label>
          <label className="f">Phone<input value={add.phone} onChange={(e) => setAdd({ ...add, phone: e.target.value })} /></label>
          <label className="f">Account / narration given<input value={add.bill_ref} onChange={(e) => setAdd({ ...add, bill_ref: e.target.value })} /></label>
          <label className="f">Notes<input value={add.detail} onChange={(e) => setAdd({ ...add, detail: e.target.value })} /></label>
        </div>
        <div className="modal-actions"><button className="secondary" onClick={() => setAdd(null)}>Cancel</button><button onClick={saveAdd}>Record</button></div>
      </Modal>}
    </>
  );
}

function Resolve({ e, meta, me, can, onClose, onDone }: { e: any; meta: any; me?: string; can: (m: string, a?: string) => boolean; onClose: () => void; onDone: () => void }) {
  const notify = useNotify();
  const [mode, setMode] = useState<string>(e.status === "PROPOSED" ? "approve" : "allocate");
  const [f, setF] = useState<any>({ target: e.bill_ref ?? "", note: "", allow_closed: false, payee: e.payer ?? "", pay_to: e.phone ?? "", method: e.method === "MPESA" ? "MPESA" : "BANK" });
  const sug = useApi<any[]>(e.status === "OPEN" ? `/cis/payments/exceptions/${e.id}/suggest` : null, [e.id]);
  const [acc, setAcc] = useState<any>(null);
  const look = async (a: string) => { if (!a || a.startsWith("NC")) { setAcc(null); return; } try { setAcc(await get(`/cis/customers/${a}`)); } catch { setAcc(null); } };
  const act = async (fn: () => Promise<any>, msg: (r: any) => string) => { try { const r = await fn(); notify({ tone: "success", title: msg(r) }); onDone(); } catch (x: any) { notify({ tone: "error", title: "Not done", text: x.message }); } };
  const live = ["OPEN", "PROPOSED"].includes(e.status);
  return (
    <Modal wide title={<>{e.exc_no} · {kes(e.amount)} <span className={`badge ${TONE[e.status] ?? ""}`}>{LABEL[e.status]}</span></>} onClose={onClose}>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1.3fr)", gap: 18 }}>
        <div>
          <table className="kv"><tbody>{[["Source", meta.sources[e.source] ?? e.source], ["Reference", e.trans_ref ?? "–"], ["Received", dateTime(e.paid_at)],
            ["Payer", `${e.payer ?? "–"} ${e.phone ?? ""}`], ["Account typed", e.bill_ref || "–"], ["Problem", `${meta.reasons[e.reason] ?? e.reason}${e.detail ? " — " + e.detail : ""}`],
            ["Recorded by", `${e.created_by} · ${dateTime(e.created_at)}`],
            ...(e.proposed_by ? [["Proposed", `${e.proposed_acc ?? e.proposed_app_no} ${e.proposed_name ? "(" + e.proposed_name + ")" : ""} by ${e.proposed_by} · ${dateTime(e.proposed_at)}`], ["Their note", e.proposal_note]] : []),
            ...(e.resolved_by ? [["Dealt with", `${e.resolved_by} · ${dateTime(e.resolved_at)}`]] : []),
            ...(e.receipt_no ? [["Receipt", e.receipt_no]] : []), ...(e.refund_no ? [["Refund", <Link key="r" to="/cis/refunds">{e.refund_no}</Link>]] : []),
            ...(e.close_note ? [["Note", e.close_note]] : [])].map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 120 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
        </div>
        <div>
          {!live ? <div className="callout info">This payment has been dealt with.</div> : <>
            <div className="seg" style={{ marginBottom: 10 }}>
              {e.status === "PROPOSED" && <button className={mode === "approve" ? "on" : ""} onClick={() => setMode("approve")}>Approve allocation</button>}
              <button className={mode === "allocate" ? "on" : ""} onClick={() => setMode("allocate")}>{e.status === "PROPOSED" ? "Change allocation" : "Allocate to account"}</button>
              <button className={mode === "refund" ? "on" : ""} onClick={() => setMode("refund")}>Refund payer</button>
              <button className={mode === "close" ? "on" : ""} onClick={() => setMode("close")}>Close</button>
            </div>
            {mode === "approve" && <div>
              <p>Receipt <b>{kes(e.amount)}</b> to <b>{e.proposed_acc ?? e.proposed_app_no}</b> {e.proposed_name ? `(${e.proposed_name})` : ""} with reference <span className="mono">{e.trans_ref ?? e.exc_no}</span>?</p>
              <p className="small-note">Proposed by {e.proposed_by}: “{e.proposal_note}”. A different person must approve.</p>
              {can("payments", "approve") && e.proposed_by !== me ? <div className="modal-actions">
                <button className="secondary" onClick={() => act(() => post(`/cis/payments/exceptions/${e.id}/reject`, {}), () => "Allocation rejected — back to reconcile")}>Reject</button>
                <button onClick={() => act(() => post(`/cis/payments/exceptions/${e.id}/approve`, {}), (r) => `Receipted ${r.receipt_no}`)}>Approve and receipt</button></div>
                : <div className="callout warn">{e.proposed_by === me ? "You proposed this allocation: someone else approves it." : "You do not have the right to approve allocations."}</div>}
            </div>}
            {mode === "allocate" && <div>
              {(sug.data ?? []).length > 0 && <><b>Likely accounts</b>
                <div className="tbl-wrap" style={{ maxHeight: 210, margin: "6px 0 10px" }}><table><tbody>{sug.data!.map((s) => <tr key={s.acc_no} className="clickable" onClick={() => { setF({ ...f, target: s.acc_no }); look(s.acc_no); }}>
                  <td className="l mono">{s.acc_no}</td><td className="l">{s.name}<div className="small-note">{s.zone}/{s.route} · {s.status}</div></td><td className="l small-note">{s.why}</td></tr>)}</tbody></table></div></>}
              <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1.6fr", gap: 10 }}>
                <label className="f">Account or NC reference<input value={f.target} onChange={(x) => setF({ ...f, target: x.target.value.toUpperCase().trim() })} onBlur={(x) => look(x.target.value)} /></label>
                <label className="f">How did you confirm it?<input value={f.note} onChange={(x) => setF({ ...f, note: x.target.value })} placeholder="e.g. called the payer on 0722…; matches bank slip" /></label>
              </div>
              {acc && <div className="callout info" style={{ marginTop: 8 }}>{acc.account.name} · {acc.account.status} · balance <b>{kes(acc.balance.balance)}</b></div>}
              <label className="check" style={{ marginTop: 6 }}><input type="checkbox" checked={f.allow_closed} onChange={(x) => setF({ ...f, allow_closed: x.target.checked })} /> allocate to a closed account (e.g. final bill still owed)</label>
              <div className="modal-actions">{can("payments", "add") ? <button disabled={!f.target || !f.note} onClick={() => act(() => post(`/cis/payments/exceptions/${e.id}/allocate`, f), () => "Sent for approval")}>Propose allocation</button> : <span className="small-note">You cannot allocate payments.</span>}</div>
            </div>}
            {mode === "refund" && <div>
              <p className="small-note">Raises a refund request for the full {kes(e.amount)} in Payments → Refunds, where it is approved by another person and paid.</p>
              <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                <label className="f">Payee<input value={f.payee} onChange={(x) => setF({ ...f, payee: x.target.value })} /></label>
                <label className="f">Method<select value={f.method} onChange={(x) => setF({ ...f, method: x.target.value })}>{["MPESA", "BANK", "CHEQUE"].map((m) => <option key={m}>{m}</option>)}</select></label>
                <label className="f">Pay to<input value={f.pay_to} onChange={(x) => setF({ ...f, pay_to: x.target.value })} /></label>
                <label className="f" style={{ gridColumn: "1 / -1" }}>Reason<input value={f.note} onChange={(x) => setF({ ...f, note: x.target.value })} placeholder="e.g. not our customer; paid wrong paybill" /></label>
              </div>
              <div className="modal-actions">{can("refunds", "add") || can("payments", "add") ? <button disabled={!f.note} onClick={() => act(() => post(`/cis/payments/exceptions/${e.id}/refund`, f), (r) => `Refund ${r.refund_no} requested`)}>Raise refund</button> : null}</div>
            </div>}
            {mode === "close" && <div>
              <p className="small-note">Close without a receipt only when no money is actually held — e.g. the bank reversed it, a test transaction, or a duplicate notification. Needs the approve right.</p>
              <label className="f">Reason<input value={f.note} onChange={(x) => setF({ ...f, note: x.target.value })} /></label>
              <div className="modal-actions">{can("payments", "approve") ? <button disabled={!f.note} onClick={() => act(() => post(`/cis/payments/exceptions/${e.id}/close/approve`, { note: f.note }), () => "Closed")}>Close exception</button> : <span className="small-note">You do not have the right to close exceptions.</span>}</div>
            </div>}
          </>}
        </div>
      </div>
    </Modal>
  );
}

/** Reversed and transferred receipts. */
export function PaymentAdjustments() {
  const [days, setDays] = useState(90);
  const d = useApi<any[]>(`/cis/payments/adjustments?days=${days}`, [days]);
  const rows = d.data ?? [];
  const tr = rows.filter((r) => r.transferred_to);
  return (
    <>
      <PageHeader title="Reversals & transfers" sub="Receipts reversed or moved to the correct account, each by someone other than the cashier." actions={<UserBox />} />
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Transfers" value={kes(tr.reduce((s, r) => s + Number(r.amount), 0))} hint={`${tr.length} receipt(s)`} />
        <Stat label="Reversals" value={kes(rows.filter((r) => !r.transferred_to).reduce((s, r) => s + Number(r.amount), 0))} hint={`${rows.length - tr.length} receipt(s)`} />
      </div>
      <div className="toolbar"><label className="f">Period<select value={days} onChange={(e) => setDays(Number(e.target.value))}>{[[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label></div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Receipt</th><th className="l">Paid</th><th className="l">Account</th><th className="l">Reference</th><th>Amount</th><th className="l">Adjustment</th><th className="l">Taken by</th><th className="l">Adjusted by</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : rows.length === 0 ? <tr><td colSpan={8} className="empty">No reversals or transfers in this period.</td></tr> : rows.map((r) => <tr key={r.receipt_no}>
          <td className="l mono">{r.receipt_no}</td><td className="l small-note">{dateTime(r.paid_at)}</td>
          <td className="l">{r.acc_no ? <Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link> : "–"}<div className="small-note">{r.name}</div></td>
          <td className="l mono">{r.reference ?? "–"}</td><td><b>{n2(r.amount)}</b></td>
          <td className="l">{r.transferred_to ? <><span className="badge info">transfer</span> → <Link to={`/cis/accounts/${r.transferred_to}`}>{r.transferred_to}</Link> {r.new_receipt && <span className="mono small-note">{r.new_receipt}</span>}</> : <span className="badge warn">reversal</span>}
            <div className="small-note">{r.reversal_reason}</div></td>
          <td className="l small-note">{r.received_by}</td><td className="l small-note">{r.reversed_by} · {dateTime(r.reversed_at)}</td></tr>)}</tbody>
      </table></div></div>
    </>
  );
}
