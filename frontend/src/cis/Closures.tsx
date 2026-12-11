import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { post, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { dateTime, kes, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import AccountLookup from "./AccountLookup";
import { Modal } from "./common";

const FLOW: [string, string][] = [["FINAL_READING", "Final reading & bill"], ["METER_REMOVAL", "Meter removal & store"], ["DEPOSIT", "Deposit refund / transfer"],
  ["AWAITING_CODE", "Customer's code"], ["APPROVAL", "Approval to close"], ["CLOSED", "Closed"]];
const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** Account closures queue (v4.10): each closure moves stage by stage — final bill, meter back to the store, deposit refunded
 *  in cash or moved to another account with the customer's code, then approval by another person. */
export default function Closures() {
  const { can } = useAuth();
  const [stage, setStage] = useState("OPEN");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/closures?${qs({ stage, q })}`, [stage, q]);
  const [open, setOpen] = useState<number | null>(null);
  const [nw, setNw] = useState(false);
  const c = d.data?.counts ?? {};
  const openN = ["FINAL_READING", "METER_REMOVAL", "DEPOSIT", "AWAITING_CODE", "APPROVAL"].reduce((s, k) => s + (c[k] ?? 0), 0);
  return (
    <>
      <div className="pipeline stages">
        <button className={stage === "OPEN" ? "on" : ""} onClick={() => setStage("OPEN")}>In progress<b>{n0(openN)}</b></button>
        {FLOW.map(([k, l], i) => <span key={k} style={{ display: "contents" }}>{i > 0 && <span className="arrow">→</span>}<button className={stage === k ? "on" : ""} onClick={() => setStage(k)}>{l}<b>{n0(c[k] ?? 0)}</b></button></span>)}
        <button className={stage === "CANCELLED" ? "on" : ""} onClick={() => setStage("CANCELLED")} style={{ marginLeft: "auto" }}>Cancelled<b>{n0(c.CANCELLED ?? 0)}</b></button>
      </div>
      <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Closure, account, name, ticket" /></label>
        <span className="spacer" />
        {can("customers", "add") && <button onClick={() => setNw(true)}><Icon name="plus" size={15} /> Open a closure</button>}</div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Closure</th><th className="l">Account</th><th className="l">Customer care</th><th className="l">Final bill</th><th className="l">Meter</th><th>Deposit / refund (KES)</th><th className="l">Refund as</th><th className="l">Stage</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={8} className="muted">Nothing here.</td></tr> : d.data.rows.map((r: any) => (
          <tr key={r.id} className="clickable" onClick={() => setOpen(r.id)}>
            <td className="l mono">{r.term_no}{r.request_ref && <div className="small-note">{r.request_ref}</div>}</td>
            <td className="l"><b>{r.acc_no}</b><div className="small-note">{r.name} · {r.zone}</div></td>
            <td className="l mono">{r.crm_ticket ?? "–"}</td>
            <td className="l">{r.final_invoice_no ?? (r.final_reading != null ? "nothing to bill" : "–")}</td>
            <td className="l">{r.meter_removed_no ?? "–"}</td>
            <td>{r.deposit_held != null ? `${n0(r.deposit_held)} / ${n0(r.refund_due)}` : "–"}</td>
            <td className="l">{r.refund_mode === "TRANSFER" ? `to ${r.transfer_acc}` : lower(r.refund_mode) || "–"}</td>
            <td className="l" style={{ whiteSpace: "nowrap" }}><span className={`badge ${r.stage === "CLOSED" ? "ok" : r.stage === "CANCELLED" ? "bad" : r.stage === "APPROVAL" || r.stage === "AWAITING_CODE" ? "warn" : "info"}`}>{r.stage_label}</span><div className="small-note">{r.age_days} d since opened</div></td></tr>))}</tbody>
      </table></div></div>
      <p className="small-note">Customer requests to close an account (Account service requests → Close the account) open here once approved; staff can also open one directly. Each step is noted on the Customer care ticket.</p>
      {open !== null && <CaseView id={open} onClose={() => setOpen(null)} onChanged={d.reload} />}
      {nw && <NewClosure onClose={() => setNw(false)} onDone={(id) => { setNw(false); d.reload(); setOpen(id); }} />}
    </>
  );
}

function NewClosure({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const notify = useNotify();
  const [a, setA] = useState<any>(null);
  const [ticket, setTicket] = useState("");
  const [reason, setReason] = useState("");
  const go = async () => {
    try { const r = await post("/cis/closures", { acc_no: a.account.acc_no, crm_ticket: ticket || null, reason }); notify({ tone: "success", title: `${r.term_no} opened`, text: `Customer care ticket ${r.crm_ticket}` }); onDone(r.id); }
    catch (e: any) { notify({ tone: "error", title: "Not opened", text: e.message }); }
  };
  const closeTickets = (a?.tickets ?? []).filter((t: any) => t.sub_code === "ADM-CLOSE");
  return (
    <Modal title="Open an account closure" onClose={onClose}>
      <AccountLookup onPick={(x) => { setA(x); setTicket(((x?.tickets ?? []).find((t: any) => t.sub_code === "ADM-CLOSE") ?? {}).ref ?? ""); }} autoFocus />
      {a && <div className="form-grid" style={{ marginTop: 10 }}>
        <label className="f"><span>Customer care ticket with the customer's request</span><select value={ticket} onChange={(e) => setTicket(e.target.value)}>
          <option value="">Open a new “Close of account” ticket</option>{(a.tickets ?? []).map((t: any) => <option key={t.ref} value={t.ref}>{t.ref} · {t.sub_name} · {lower(t.status)}</option>)}</select></label>
        {!closeTickets.length && <div className="small-note">No “Close of account” ticket is open for this account: one is opened for the record.</div>}
        <label className="f"><span>Reason</span><input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. moving out, property demolished, duplicate account" /></label>
      </div>}
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 }}><button className="secondary" onClick={onClose}>Cancel</button><button disabled={!a || a.status_group === "CLOSED"} onClick={go}>Open the closure</button></div>
    </Modal>
  );
}

function CaseView({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const { can, me } = useAuth();
  const d = useApi<any>(`/cis/closures/${id}`, [id]);
  const [f, setF] = useState<any>({ condition: "GOOD", mode: "CASH", method: "MPESA" });
  const [codeInfo, setCodeInfo] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const t = d.data;
  const asked = t?.request_details ?? {};
  useEffect(() => { if (asked.refund_as) setF((x: any) => ({ ...x, mode: asked.refund_as, to_acc: asked.transfer_to ?? x.to_acc })); }, [t?.id]);
  const act = async (path: string, body: any, msg: (r: any) => string) => {
    setBusy(true);
    try { const r = await post(`/cis/closures/${id}/${path}`, body); if (r.code) setCodeInfo(r.code); notify({ tone: "success", title: msg(r) }); d.reload(); onChanged(); }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
    finally { setBusy(false); }
  };
  const set = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }));
  const idx = t ? FLOW.findIndex(([k]) => k === t.stage) : -1;
  const m = t?.money;
  const mine = t && me?.username?.toLowerCase() === String(t.requested_by ?? "").toLowerCase();
  return (
    <Modal wide title={t ? <>{t.term_no} · {t.acc_no} {t.name} <span className="badge">{t.stage_label}</span></> : "Closure"} onClose={onClose}>
      {!t ? <Loading /> : <>
        <ol className="stepper">{FLOW.filter(([k]) => k !== "AWAITING_CODE" || t.refund_mode === "TRANSFER").map(([k, l]) => { const i = FLOW.findIndex(([x]) => x === k);
          return <li key={k} className={t.stage === "CANCELLED" ? "" : i < idx || t.stage === "CLOSED" ? "done" : i === idx ? "cur" : ""}>{l}</li>; })}</ol>
        <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1.1fr)", gap: 16 }}>
          <div>
            <table><tbody>{([["Account", <Link key="a" to={`/cis/accounts/${t.acc_no}`}>{t.acc_no} · {t.name}</Link>], ["Phone", t.mobile ?? "–"],
              ["Customer care", t.crm_ticket ? <Link key="t" to={`/crm/tickets?ref=${t.crm_ticket}`}>{t.crm_ticket} · {lower(t.ticket_status)}</Link> : "–"],
              ["Request", t.request_ref ?? "opened by staff"], ["Opened", `${dateTime(t.requested_at)} by ${t.requested_by}`], ["Reason", t.reason ?? "–"],
              ["Final reading", t.final_reading != null ? `${n0(t.final_reading)}${t.final_invoice_no ? ` · bill ${t.final_invoice_no}` : " · nothing more to bill"}` : "–"],
              ["Meter", t.meter_removed_no ? `${t.meter_removed_no} removed (${lower(t.meter_condition)}) by ${t.meter_removed_by}` : t.meter_no ?? "none"],
              ["Refund", t.refund_mode === "CASH" ? `${t.refund_no} · ${lower(t.refund_status)}` : t.refund_mode === "TRANSFER" ? `moved to ${t.transfer_acc}${t.transfer_receipt ? ` (receipt ${t.transfer_receipt})` : ""}` : t.refund_mode === "NONE" ? "nothing to refund" : "–"],
            ] as [string, any][]).map(([k, v]) => <tr key={k}><td className="l muted" style={{ width: 120 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
            {m && <div className="money-box"><div><span>Balance now</span><b>{kes(m.balance)}</b></div><div><span>Deposit held</span><b>{kes(m.deposit)}</b></div>
              <div><span>Set against the bill</span><b>{kes(m.applied)}</b></div><div><span>To refund</span><b>{kes(m.refund)}</b></div>{m.still_owed > 0 && <div className="bad-text"><span>Still owed</span><b>{kes(m.still_owed)}</b></div>}</div>}
            <h3 style={{ marginBottom: 4 }}>History</h3>
            <ul className="closure-log">{(t.stage_log ?? []).slice().reverse().map((x: any, i: number) => <li key={i}><b>{x.stage === "CANCELLED" || x.stage === "CLOSED" ? lower(x.stage) : `→ ${FLOW.find(([k]) => k === x.stage)?.[1] ?? lower(x.stage)}`}</b><span>{x.note}</span><small>{dateTime(x.at)} · {x.by}</small></li>)}</ul>
          </div>
          <div className="card" style={{ margin: 0 }}>
            {t.stage === "FINAL_READING" && <><h3 style={{ marginTop: 0 }}>Final reading and final bill</h3>
              <p className="small-note">Read the meter on site. Water used since the last billed reading ({t.last_reading != null ? n0(t.last_reading) : "none"}) is billed now.</p>
              <label className="f"><span>Final reading (m³)</span><input type="number" min={0} value={f.final_reading ?? ""} onChange={(e) => set("final_reading", e.target.value)} /></label>
              {f.final_reading !== undefined && f.final_reading !== "" && t.last_reading != null && <div className="small-note">{n0(Number(f.final_reading) - Number(t.last_reading))} m³ to bill</div>}
              <button disabled={busy || f.final_reading === undefined || f.final_reading === ""} style={{ marginTop: 8 }} onClick={() => act("final-bill", { final_reading: f.final_reading }, () => "Final bill done")}>Bill the final reading</button></>}
            {t.stage === "METER_REMOVAL" && <><h3 style={{ marginTop: 0 }}>Meter removal and return to store</h3>
              <div className="form-grid two">
                <label className="f"><span>Meter serial removed</span><input value={f.meter_no ?? t.meter_no ?? ""} onChange={(e) => set("meter_no", e.target.value)} /></label>
                <label className="f"><span>Reading at removal (m³)</span><input type="number" value={f.removal_reading ?? ""} onChange={(e) => set("removal_reading", e.target.value)} placeholder={t.final_reading != null ? `final ${n0(t.final_reading)}` : ""} /></label>
                <label className="f"><span>Condition</span><select value={f.condition} onChange={(e) => set("condition", e.target.value)}><option value="GOOD">Good — back to stock</option><option value="FAULTY">Faulty — set aside</option></select></label>
                <label className="f"><span>Removed by</span><input value={f.technician ?? ""} onChange={(e) => set("technician", e.target.value)} placeholder="technician" /></label>
              </div>
              <button disabled={busy} style={{ marginTop: 8 }} onClick={() => act("meter-removed", { ...f, meter_no: f.meter_no ?? t.meter_no }, () => "Meter returned to the store")}>Meter removed and returned</button></>}
            {t.stage === "DEPOSIT" && m && <><h3 style={{ marginTop: 0 }}>Deposit refund</h3>
              {m.refund <= 0 ? <><p className="small-note">The deposit ({kes(m.deposit)}) is set against the balance; nothing is left to refund.</p>
                <button disabled={busy} onClick={() => act("settle", {}, () => "Deposit applied")}>Apply the deposit</button></> : <>
                <p className="small-note">The deposit is set against the final balance; <b>{kes(m.refund)}</b> is left for the customer{asked.refund_as ? `, who asked for ${asked.refund_as === "TRANSFER" ? `a transfer to ${asked.transfer_to ?? "another account"}` : "a cash refund"}` : ""}:</p>
                <div className="seg" style={{ marginBottom: 8 }}><button className={f.mode === "CASH" ? "on" : ""} onClick={() => set("mode", "CASH")}>Refund in cash</button><button className={f.mode === "TRANSFER" ? "on" : ""} onClick={() => set("mode", "TRANSFER")}>Move to another account</button></div>
                {f.mode === "CASH" ? <div className="form-grid two">
                  <label className="f"><span>Pay by</span><select value={f.method} onChange={(e) => set("method", e.target.value)}><option value="MPESA">M-Pesa</option><option value="BANK">Bank transfer</option><option value="CHEQUE">Cheque</option></select></label>
                  <label className="f"><span>Pay to</span><input value={f.pay_to ?? t.mobile ?? ""} onChange={(e) => set("pay_to", e.target.value)} /></label>
                  <div className="small-note" style={{ gridColumn: "1 / -1" }}>A refund is raised in Payments → Refunds: approved and released by other people (refund to source by default).</div>
                </div> : <div>
                  <AccountLookup label="Account the refund moves to" value={asked.transfer_to} onPick={(x) => set("to_acc", x?.account?.acc_no ?? "")} />
                  <div className="small-note" style={{ marginTop: 4 }}>A one-time code goes to the closing account's registered phone ({t.mobile ?? "none"}); the transfer is made only when the customer gives it back.</div></div>}
                <button disabled={busy || (f.mode === "TRANSFER" && !f.to_acc)} style={{ marginTop: 8 }} onClick={() => act("settle", { mode: f.mode, pay_to: f.pay_to ?? t.mobile, method: f.method, to_acc: f.to_acc },
                  (r) => f.mode === "TRANSFER" ? `Code sent to ${r.code?.sent_to ?? "the customer"}` : `Refund ${r.refund_no ?? ""} raised`)}>{f.mode === "TRANSFER" ? "Send the code to the customer" : "Raise the refund"}</button></>}</>}
            {t.stage === "AWAITING_CODE" && <><h3 style={{ marginTop: 0 }}>Customer's code</h3>
              <p className="small-note">Moving {kes(t.money?.refund)} to account <b>{t.transfer_acc}</b>. Ask the customer for the 6-digit code sent to their phone. Only the latest code works; it expires in 10 minutes.</p>
              {codeInfo?.note && <div className="callout info small">{codeInfo.note}</div>}
              <label className="f"><span>Code</span><input inputMode="numeric" maxLength={6} value={f.code ?? ""} onChange={(e) => set("code", e.target.value.replace(/\D/g, ""))} /></label>
              <div style={{ display: "flex", gap: 8, marginTop: 8 }}><button disabled={busy || (f.code ?? "").length !== 6} onClick={() => act("verify", { code: f.code }, () => "Code verified: transfer made")}>Verify and transfer</button>
                <button className="secondary" disabled={busy} onClick={() => act("resend", {}, () => "A new code was sent: the earlier one no longer works")}>Send a new code</button></div></>}
            {t.stage === "APPROVAL" && <><h3 style={{ marginTop: 0 }}>Approve and close</h3>
              <p className="small-note">Checks: final bill raised, meter back in the store, deposit settled{t.refund_mode === "CASH" ? " (refund in the Refunds queue)" : ""}. The account becomes closed; the customer gets an SMS and can see the final statement on the portal.</p>
              {m && m.balance > 0.5 && <label className="check"><input type="checkbox" checked={!!f.accept_debt} onChange={(e) => set("accept_debt", e.target.checked)} /> {kes(m.balance)} is still owed: it stays on the closed account for collection</label>}
              {mine && <div className="callout warn small">You opened this closure: another person approves it.</div>}
              <button disabled={busy || mine || !can("customers", "edit")} style={{ marginTop: 8 }} onClick={() => act("approve", { accept_debt: f.accept_debt, note: f.note }, () => "Account closed")}>Approve and close the account</button></>}
            {t.stage === "CLOSED" && <div className="callout ok">Closed {dateTime(t.closed_at)} by {t.approved_by}.</div>}
            {t.stage === "CANCELLED" && <div className="callout">Cancelled: {t.decision_note}</div>}
            {["FINAL_READING", "METER_REMOVAL", "DEPOSIT", "AWAITING_CODE"].includes(t.stage) && can("customers", "edit") && <div style={{ marginTop: 14, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
              <button className="ghost small" onClick={() => { const r = window.prompt("Why is the closure cancelled? (e.g. the customer changed their mind)"); if (r) act("cancel", { reason: r }, () => "Closure cancelled"); }}>Cancel this closure</button></div>}
          </div>
        </div>
      </>}
    </Modal>
  );
}
