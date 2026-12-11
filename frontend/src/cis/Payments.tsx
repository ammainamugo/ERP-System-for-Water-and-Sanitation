import { DataUpload, UploadedHistory } from "./Ledger";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RiskChip } from "./Integrity";
import { get, openTab, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, kes, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, Status, UserBox } from "./common";

export default function Payments() {
  const notify = useNotify();
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [method, setMethod] = useState("");
  const [day, setDay] = useState(new Date().toISOString().slice(0, 10));
  const d = useApi<any>(`/cis/payments?${qs({ q, method, day: q ? "" : day })}`, [q, method, day]);
  const [f, setF] = useState<any>(null);
  const [view, setView] = useState("system");
  const [acc, setAcc] = useState<any>(null);
  const look = async (a: string) => { try { setAcc(await get(`/cis/customers/${a}`)); } catch { setAcc(null); } };
  const save = async () => {
    try { const r = await post("/cis/payments", f); notify({ tone: "success", title: `Receipt ${r.receipt_no}` }); openTab(`/cis/payments/${r.receipt_no}/pdf`); setF(null); setAcc(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not receipted", text: e.message }); }
  };
  const nav = useNavigate();
  const tot = (d.data?.day_totals ?? []).reduce((s: number, r: any) => s + Number(r.s), 0);
  return (
    <>
      <PageHeader title="Receipts" sub="Counter, M-Pesa, bank and cheque payments against accounts and new-connection references."
        actions={<><UserBox /><DataUpload dataset="collections" label="Upload receipts file" onDone={d.reload} />{can("payments", "add") && <button onClick={() => setF({ acc_no: "", amount: "", method: "MPESA", reference: "", payer: "", phone: "" })}><Icon name="plus" size={15} /> Receive payment</button>}</>} />
      <Tabs value={view} onChange={setView} tabs={[["system", "Receipts taken here"], ["file", "Uploaded from the old system"]]} />
      {view === "file" ? <UploadedHistory kind="receipts" q={q} /> : <>
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label={`Received ${day}`} value={kes(tot)} hint={`${n0((d.data?.day_totals ?? []).reduce((s: number, r: any) => s + r.n, 0))} receipt(s)`} />
        {(d.data?.day_totals ?? []).slice(0, 3).map((r: any) => <Stat key={r.method} label={r.method} value={kes(r.s)} hint={`${r.n} receipt(s)`} />)}
      </div>
      <div className="toolbar">
        <label className="f">Day<input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
        <label className="f">Method<select value={method} onChange={(e) => setMethod(e.target.value)}><option value="">All</option>{["MPESA", "CASH", "BANK", "CHEQUE", "DEPOSIT", "REFUND"].map((m) => <option key={m}>{m}</option>)}</select></label>
        <label className="f">Search (all days)<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Receipt, account, reference, payer" /></label>
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Receipt</th><th className="l">When</th><th className="l">Account / application</th><th className="l">Payer</th><th className="l">Method</th><th className="l">Reference</th><th>Amount</th><th className="l">Status</th><th className="l">By</th><th className="l">Verify</th><th></th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={10}><Loading /></td></tr> : d.data.rows.map((p: any) => <tr key={p.id} style={{ opacity: p.status === "REVERSED" ? 0.5 : 1 }}>
          <td className="l mono">{p.receipt_no}</td><td className="l small-note">{dateTime(p.paid_at)}</td>
          <td className="l">{p.acc_no ? <Link to={`/cis/accounts/${p.acc_no}`}>{p.acc_no}</Link> : p.application_id ? `application ${p.application_id}` : "–"}<div className="small-note">{p.name}</div></td>
          <td className="l">{p.payer}</td><td className="l">{p.method}</td><td className="l mono">{p.reference}</td><td><b>{n2(p.amount)}</b></td><td className="l"><Status s={p.status === "POSTED" ? "ISSUED" : "CANCELLED"} /></td>
          <td className="l small-note">{p.received_by}{p.case_no ? <div><Link to={`/cis/money-cases?case=${p.case_no}`}>{p.case_no}</Link></div> : null}</td>
          <td className="l mono small-note" title={`${p.channel ?? ""} · resolved by ${p.resolution ?? "counter"}${p.recovered ? " · recovered by reconciliation" : ""}`}>{p.verify_code}{p.cleared === false ? <span className="badge warn"> uncleared</span> : null}</td>
          <td style={{ whiteSpace: "nowrap" }}><button className="ghost small" onClick={() => openTab(`/cis/payments/${p.receipt_no}/pdf`)}>Receipt</button>
            {p.status === "POSTED" && Number(p.amount) > 0 && p.acc_no && !p.application_id && can("payments", "add") && <button className="ghost small" onClick={() => nav(`/cis/money-cases?receipt=${p.receipt_no}`)}>Correct…</button>}</td></tr>)}</tbody>
      </table></div></div></>}
      {f && <Modal title="Receive payment" onClose={() => setF(null)}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="f">Account<input autoFocus value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value })} onBlur={(e) => look(e.target.value)} /></label>
          <label className="f">Amount (KES)<input type="number" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
          <label className="f">Method<select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{["MPESA", "CASH", "BANK", "CHEQUE", "EFT"].map((m) => <option key={m}>{m}</option>)}</select></label>
          <label className="f">Reference {f.method === "CASH" ? "(optional)" : ""}<input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value.toUpperCase() })} placeholder={f.method === "MPESA" ? "e.g. SLK4H7XYZ1" : ""} /></label>
          <label className="f">Paid by<input value={f.payer} onChange={(e) => setF({ ...f, payer: e.target.value })} /></label>
          <label className="f">Phone<input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></label>
        </div>
        {acc && <div className="callout info" style={{ marginTop: 10 }}>{acc.account.name} · {acc.account.status} · balance <b>{kes(acc.balance.balance)}</b>
          <button className="ghost small" onClick={() => setF({ ...f, amount: Math.max(0, Math.round(acc.balance.balance)) })}>Pay in full</button></div>}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={() => setF(null)}>Cancel</button><button disabled={!f.acc_no || !Number(f.amount)} onClick={save}>Save and print receipt</button></div>
      </Modal>}
    </>
  );
}

export function Refunds() {
  const notify = useNotify();
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/cis/refunds?${qs({ status })}`, [status]);
  const [sp] = useSearchParams();
  const [f, setF] = useState<any>(sp.get("acc") ? { acc_no: sp.get("acc"), reason: sp.get("reason") ?? "OVERPAYMENT", amount: sp.get("amount") ?? "", payee: "", method: "MPESA", pay_to: "" } : null);
  const [chk, setChk] = useState<any>(null);
  const act = async (fn: () => Promise<any>, msg: string) => { try { await fn(); notify({ tone: "success", title: msg }); d.reload(); setF(null); setChk(null); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  return (
    <>
      <PageHeader title="Refunds" sub="Refund to source by default. Request, approval and release are three different people; a refund to anyone else needs an ID check and a higher level; cooling-off after a re-allocation, reversal or phone change; offsets first."
        actions={<><UserBox />{can("refunds", "add") && <button onClick={() => setF({ acc_no: "", reason: "OVERPAYMENT", amount: "", payee: "", method: "MPESA", pay_to: "" })}><Icon name="plus" size={15} /> Request refund</button>}</>} />
      <div className="pipeline">{[["", "All"], ["REQUESTED", "To approve"], ["APPROVED", "To pay"], ["PAID", "Paid"], ["REJECTED", "Rejected"]].map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}</div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Refund</th><th className="l">Account</th><th className="l">Reason</th><th>Amount</th><th className="l">Pay to</th><th className="l">Controls</th><th className="l">Status</th><th className="l">People</th><th></th></tr></thead>
        <tbody>{(d.data ?? []).map((r: any) => <tr key={r.id}><td className="l mono">{r.refund_no}</td><td className="l">{r.acc_no}<div className="small-note">{r.name}</div></td>
          <td className="l">{r.reason.replace(/_/g, " ").toLowerCase()}</td><td><b>{n2(r.amount)}</b></td><td className="l small-note">{r.payee} · {r.method} {r.pay_to}{r.third_party ? <span className="badge warn"> third party</span> : r.source_phone ? <span className="badge ok"> to source</span> : null}</td>
          <td className="l"><RiskChip score={r.risk_score} hits={r.rule_hits} /> <span className="small-note">{(r.level ?? "SUPERVISOR").toLowerCase().replace("_", " + ")}</span>{r.hold_until && new Date(r.hold_until) > new Date() ? <div className="small-note warn-text">held to {dateTime(r.hold_until)}</div> : null}</td>
          <td className="l"><span className="badge">{r.status.toLowerCase()}</span>{r.paid_ref ? <div className="small-note">{r.paid_ref}</div> : null}</td>
          <td className="l small-note">asked {r.requested_by}{r.approved_by ? ` · decided ${r.approved_by}` : ""}{r.paid_by ? ` · paid ${r.paid_by}` : ""}</td>
          <td style={{ whiteSpace: "nowrap" }}>
            {r.status === "REQUESTED" && can("refunds", "approve") && <><button className="ghost small" onClick={() => act(() => post(`/cis/refunds/${r.id}/approve`, {}), "Approved")}>Approve</button>
              <button className="ghost small" onClick={() => { const n = window.prompt("Reason for rejecting"); if (n) act(() => post(`/cis/refunds/${r.id}/reject`, { note: n }), "Rejected"); }}>Reject</button></>}
            {r.status === "APPROVED" && can("refunds", "edit") && <button className="ghost small" onClick={() => { const ref = window.prompt("Payment reference (M-Pesa B2C, cheque or EFT number)"); if (ref) act(() => put(`/cis/refunds/${r.id}/paid`, { paid_ref: ref }), "Marked paid"); }}>Mark paid</button>}</td></tr>)}</tbody>
      </table></div></div>
      {f && <Modal title="Request a refund" onClose={() => setF(null)}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="f">Account<input value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value })} /></label>
          <label className="f">Reason<select value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })}>{["OVERPAYMENT", "DOUBLE_PAYMENT", "DEPOSIT", "CANCELLED_APPLICATION", "OTHER"].map((x) => <option key={x} value={x}>{x.replace(/_/g, " ").toLowerCase()}</option>)}</select></label>
          <label className="f">Amount<input type="number" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
          <label className="f">Payee<input value={f.payee} onChange={(e) => setF({ ...f, payee: e.target.value })} /></label>
          <label className="f">Method<select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{["MPESA", "BANK", "CHEQUE"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="f">Pay to (blank = the phone that paid)<input value={f.pay_to} onChange={(e) => setF({ ...f, pay_to: e.target.value })} /></label>
          <label className="f">ID check of the beneficiary (if not the payer)<input value={f.kyc_note ?? ""} onChange={(e) => setF({ ...f, kyc_note: e.target.value })} /></label>
          <label className="chk"><input type="checkbox" checked={!!f.offset_ack} onChange={(e) => setF({ ...f, offset_ack: e.target.checked })} /> Customer told about debts on other accounts (not offset)</label>
        </div>
        <button className="secondary small" onClick={async () => { try { setChk(await post("/cis/integrity/refunds/check", f)); } catch (e: any) { notify({ tone: "error", title: "Check", text: e.message }); } }}>Check controls</button>
        {chk && <div className={`callout ${chk.score >= 100 ? "bad" : chk.score ? "warn" : "ok"}`} style={{ marginTop: 8 }}>Risk {chk.score} · approval: {chk.level.toLowerCase().replace("_", " + ")} · source phone {chk.source_phone ?? "none"}
          {chk.hits.map((h: any) => <div key={h.rule} className="small-note">{h.rule}: {h.detail}</div>)}{chk.offsets.map((o: any) => <div key={o.acc_no} className="small-note">owes {kes(o.owes)} on {o.acc_no}</div>)}</div>}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={() => setF(null)}>Cancel</button><button onClick={() => act(() => post("/cis/refunds", f), "Refund requested")}>Request</button></div>
      </Modal>}
    </>
  );
}
