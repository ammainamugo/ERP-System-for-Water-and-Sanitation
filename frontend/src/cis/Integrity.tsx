/* v4.3 Revenue Integrity Suite: cockpit, money cases, reconciliation, cash office, deposits, integrity cases,
   guarantee credits, communications hub, access governance, and the public receipt-verification and payer-consent pages. */
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { compact, dateTime, kes, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

const low = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const RISK = (n: number) => n >= 100 ? "bad" : n >= 50 ? "warn" : n > 0 ? "" : "ok";

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok: (r: any) => string, after?: (r: any) => void) => {
    try { const r = await fn(); notify({ tone: "success", title: ok(r) }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}

export const RiskChip = ({ score, hits }: { score?: number; hits?: any[] }) => <span className={`badge ${RISK(score ?? 0)}`}
  title={(hits ?? []).map((h) => `${h.rule} +${h.points}: ${h.detail}`).join("\n")}>risk {score ?? 0}</span>;

function Hits({ hits }: { hits?: any[] }) {
  if (!hits?.length) return <p className="muted small-note">No red flags.</p>;
  return <ul className="elig">{hits.map((h, i) => <li key={i} className={h.points >= 100 ? "bad" : h.points >= 25 ? "warn" : ""}><b>{h.rule}</b> +{h.points} — {h.detail}</li>)}</ul>;
}

// ================================================================== cockpit
export function RevenueCockpit() {
  const d = useApi<any>("/cis/integrity/cockpit");
  const x = d.data;
  const k = x?.kpis;
  return (
    <>
      <PageHeader title="Revenue integrity cockpit" sub="Live: money in by channel, straight-through processing, suspense, reconciliation breaks, corrections, refunds, cash offices, deposits, messages and the receipt chain."
        actions={<><button className="secondary" onClick={d.reload}>Refresh</button><UserBox /></>} />
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <>
        <div className={`chain-banner ${x.chain.ok ? "ok" : "bad"}`}><Icon name={x.chain.ok ? "lock" : "alert"} />
          {x.chain.ok ? <>Receipt ledger intact — {n0(x.chain.receipts)} receipts hash-chained, head {x.chain.head_receipt}{x.chain.anchor ? `, last anchor ${x.chain.anchor.day}` : ""}.</>
            : <>Receipt ledger integrity FAILURE — altered {x.chain.altered.join(", ") || "–"}, broken links {x.chain.broken_links.join(", ") || "–"}. Posting must stop; internal audit has been alerted.</>}</div>
        <div className="grid g4" style={{ margin: "10px 0" }}>
          <Stat label="Collected today" value={kes(k.collections_today)} hint={x.channels_today.map((c: any) => `${low(c.channel)} ${compact(c.s)}`).join(" · ") || "nothing yet"} />
          <Stat label="Straight-through (30 d)" value={k.stp_rate == null ? "–" : `${k.stp_rate}%`} hint="target ≥ 98% posted without a person" tone={k.stp_rate != null && k.stp_rate < 98 ? "warn" : "ok"} />
          <Stat label="Suspense" value={kes(k.suspense)} hint={`older than 7 days: ${k.suspense_old_pct ?? 0}% of monthly collections (target < 0.5%)`} tone={k.suspense_old_pct > 0.5 ? "bad" : undefined} />
          <Stat label="Integrity red flags open" value={n0(k.risk_open)} tone={k.risk_open ? "warn" : "ok"} hint={<Link to="/cis/integrity-cases">review</Link>} />
        </div>
        <div className="kpi-grid">
          {([["Re-allocation rate", k.reallocation_rate, "%", "target < 0.3%"], ["Reversal rate", k.reversal_rate, "%", "target < 0.2%"],
            ["Reconciliation breaks > 2 days", k.recon_breaks_old, "", "target zero"], ["Refund cycle time", k.refund_cycle_days, " days", "target ≤ 5 working days"],
            ["Cases decided within 2 days", k.cases_in_sla, "%", "target ≥ 95%"], ["Message delivery (7 d)", k.delivery_rate, "%", "target ≥ 99% within 15 min"],
            ["Deposit liability", compact(k.deposit_liability), "", "ring-fenced, refundable"], ["Events waiting (integration)", x.health.event_lag, "", "consumers' lag"]] as any[]).map(([l, v, u, h]) =>
            <div key={l} className="kpi"><div className="kpi-l">{l}</div><div className="kpi-v">{v == null ? "–" : `${v}${u}`}</div><div className="kpi-h">{h}</div></div>)}
        </div>
        <div className="grid g2" style={{ marginTop: 12 }}>
          <div className="card"><h3>Payments hub (30 days)</h3><table className="tbl compact coll-tbl"><tbody>
            <tr><td>Received from channels</td><td className="num">{n0(x.inbox.n)}</td></tr><tr><td>Posted automatically</td><td className="num">{n0(x.inbox.posted)}</td></tr>
            <tr><td>Sent to suspense</td><td className="num">{n0(x.inbox.suspense)}</td></tr><tr><td>Recovered by reconciliation (missed callbacks)</td><td className="num">{n0(x.inbox.recovered)}</td></tr>
            <tr><td>Last payment received</td><td className="num">{dateTime(x.health.last_payment_in)}</td></tr></tbody></table>
            <h3 style={{ marginTop: 12 }}>Suspense ageing</h3><table className="tbl compact coll-tbl"><tbody>{x.suspense_ageing.map((a: any) => <tr key={a.b}><td>{a.b} days</td><td className="num">{n0(a.n)}</td><td className="num">{kes(a.s)}</td></tr>)}</tbody></table></div>
          <div className="card"><h3>Corrections and refunds</h3><table className="tbl compact coll-tbl"><tbody>
            <tr><td>Money cases open</td><td className="num"><Link to="/cis/money-cases">{n0(x.cases.open)}</Link></td></tr><tr><td>…waiting for the payer's consent</td><td className="num">{n0(x.cases.consent)}</td></tr>
            <tr><td>…blocked by integrity rules</td><td className="num">{n0(x.cases.blocked)}</td></tr><tr><td>Refunds open</td><td className="num">{n0(x.refunds.open)} · {kes(x.refunds.open_amt)}</td></tr>
            <tr><td>Reconciliation breaks open</td><td className="num"><Link to="/cis/reconciliation">{n0(x.breaks.open)}</Link> · {kes(x.breaks.amount)}</td></tr>
            <tr><td>Tills open / to verify / not banked</td><td className="num"><Link to="/cis/cash-office">{n0(x.tills.open)} / {n0(x.tills.to_verify)} / {n0(x.tills.unbanked)}</Link></td></tr>
            <tr><td>Cash over / short (30 d)</td><td className="num">{kes(x.tills.variance)}</td></tr></tbody></table>
            <h3 style={{ marginTop: 12 }}>Red flags by rule</h3><table className="tbl compact coll-tbl"><tbody>{x.risk.map((r: any) => <tr key={r.rule}><td>{r.rule}</td><td className="num">{n0(r.n)}</td><td className="num"><span className={`badge ${RISK(r.top)}`}>{r.top}</span></td></tr>)}</tbody></table></div>
        </div>
      </>}
    </>
  );
}

// ================================================================== money cases
export function MoneyCases() {
  const { can } = useAuth();
  const [sp] = useSearchParams();
  const [tab, setTab] = useState(sp.get("tab") ?? "inbox");
  const [q, setQ] = useState("");
  const path = tab === "inbox" ? `/cis/integrity/cases?${qs({ inbox: "1", q })}` : `/cis/integrity/cases?${qs({ status: tab === "all" ? "" : tab.toUpperCase(), q })}`;
  const d = useApi<any>(path, [tab, q]);
  const [open, setOpen] = useState<string | null>(sp.get("case"));
  const [nu, setNu] = useState<any>(sp.get("receipt") ? { receipt_no: sp.get("receipt"), reason_code: "RA-01" } : null);
  return (
    <>
      <PageHeader title="Money cases" sub="Re-allocations, reversals and deposit applications. A receipt is never edited: each correction is a case with a reason code and evidence, the payer's consent for a move, and a checker who is not the maker, not the receipter and not linked to either account."
        actions={<><input placeholder="Case, receipt or account" value={q} onChange={(e) => setQ(e.target.value)} />{can("payments", "add") && <button onClick={() => setNu({ reason_code: "RA-01" })}><Icon name="plus" size={15} /> New case</button>}<UserBox /></>} />
      <Tabs value={tab} onChange={setTab} tabs={[["inbox", "For me to decide"], ["open", "Open"], ["posted", "Posted"], ["rejected", "Rejected"], ["blocked", "Blocked"], ["all", "All"]]} />
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <div className="table-wrap"><table className="tbl coll-tbl">
        <thead><tr><th>Case</th><th>Kind</th><th>Receipt</th><th>From → to</th><th className="num">Amount</th><th>Payer consent</th><th>Risk</th><th>Approval</th><th>Status</th></tr></thead>
        <tbody>{d.data.rows.map((r: any) => <tr key={r.id} onClick={() => setOpen(r.case_no)} style={{ cursor: "pointer" }}>
          <td><b>{r.case_no}</b><div className="small-note">{r.created_by} · {dateTime(r.created_at)}</div></td>
          <td>{low(r.kind)}<div className="small-note">{r.reason_code} {d.data.reasons[r.reason_code]?.label}</div></td><td className="mono">{r.receipt_no ?? "–"}</td>
          <td>{r.from_acc}{r.to_acc ? <> → <b>{r.to_acc}</b></> : null}<div className="small-note">{r.from_name}{r.to_name ? ` → ${r.to_name}` : ""}</div></td>
          <td className="num"><b>{n2(r.amount)}</b></td><td><span className={`badge ${r.consent === "GIVEN" ? "ok" : r.consent === "DECLINED" ? "bad" : r.consent === "PENDING" ? "warn" : ""}`}>{low(r.consent)}</span></td>
          <td><RiskChip score={r.risk_score} hits={r.rule_hits} /></td><td className="small-note">{d.data.levels[r.level] ?? r.level}</td>
          <td><span className={`badge ${r.status === "POSTED" ? "ok" : r.status === "BLOCKED" || r.status === "REJECTED" ? "bad" : "warn"}`}>{low(r.status)}</span>{r.sampled ? <span className="badge"> sampled</span> : null}</td></tr>)}</tbody></table></div>}
      {open && <CaseView id={open} onClose={() => { setOpen(null); d.reload(); }} />}
      {nu && <NewCase init={nu} onClose={() => setNu(null)} onDone={(no) => { setNu(null); setOpen(no); d.reload(); }} />}
    </>
  );
}

function NewCase({ init, onClose, onDone }: { init: any; onClose: () => void; onDone: (no: string) => void }) {
  const act = useAct();
  const [f, setF] = useState<any>({ receipt_no: "", to_acc: "", note: "", evidence_note: "", claimant: "", channel_ref: "", ...init });
  const [rc, setRc] = useState<any>(null);
  const reasons = useApi<any>("/cis/integrity/cases?status=NONE");
  useEffect(() => { if (f.receipt_no?.length > 8) get(`/cis/integrity/receipts/${f.receipt_no}`).then(setRc).catch(() => setRc(null)); }, [f.receipt_no]);
  const R = reasons.data?.reasons ?? {};
  const kind = R[f.reason_code]?.kind;
  const pick = (file?: File) => { if (!file) return; const r = new FileReader(); r.onload = () => setF({ ...f, documents: [{ kind: "EVIDENCE", name: file.name, data: r.result }] }); r.readAsDataURL(file); };
  return <Modal wide title="New money case" onClose={onClose}>
    <div className="form-grid">
      <label className="f">Reason code<select value={f.reason_code} onChange={(e) => setF({ ...f, reason_code: e.target.value })}>
        {Object.entries(R).filter(([, v]: any) => v.kind !== "REFUND").map(([k, v]: any) => <option key={k} value={k}>{k} · {low(v.kind)} · {v.label}</option>)}</select></label>
      {kind !== "DEPOSIT_APPLY" ? <label className="f">Receipt<input value={f.receipt_no} onChange={(e) => setF({ ...f, receipt_no: e.target.value.toUpperCase() })} /></label>
        : <label className="f">Account<input value={f.acc_no ?? ""} onChange={(e) => setF({ ...f, acc_no: e.target.value })} /></label>}
      {kind === "REALLOCATION" && <label className="f">Move to account<input value={f.to_acc} onChange={(e) => setF({ ...f, to_acc: e.target.value })} /></label>}
      {f.reason_code === "RV-03" && <label className="f">Channel reversal ID<input value={f.channel_ref} onChange={(e) => setF({ ...f, channel_ref: e.target.value })} /></label>}
      <label className="f">Claimant<input value={f.claimant} onChange={(e) => setF({ ...f, claimant: e.target.value })} placeholder="who asked, with ID number" /></label>
      <label className="f span2">What happened<input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
      <label className="f span2">Evidence ({R[f.reason_code]?.evidence ?? "…"})<input value={f.evidence_note} onChange={(e) => setF({ ...f, evidence_note: e.target.value })} placeholder="describe it, and attach the file" /></label>
      <label className="f">Attach<input type="file" onChange={(e) => pick(e.target.files?.[0])} /></label>
    </div>
    {rc && <div className="callout info" style={{ marginTop: 8 }}>{rc.receipt.receipt_no}: {kes(rc.receipt.amount)} · {rc.receipt.method} {rc.receipt.reference ?? ""} · account {rc.receipt.acc_no} ({rc.receipt.name}) · paid from {rc.receipt.phone ?? "no phone"} · {low(rc.receipt.status)}
      {rc.moves > 0 && <b> · already moved {rc.moves} time(s): finance manager level</b>}</div>}
    <div className="toolbar" style={{ justifyContent: "flex-end", marginTop: 10 }}>
      <button onClick={() => act(() => post("/cis/integrity/cases", f), (r) => `${r.case_no} · ${low(r.status)}${r.dev_code ? ` (test code ${r.dev_code})` : ""}`, (r) => onDone(r.case_no))}>Open case</button></div>
  </Modal>;
}

function CaseView({ id, onClose }: { id: string; onClose: () => void }) {
  const act = useAct();
  const d = useApi<any>(`/cis/integrity/cases/${id}`, [id]);
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const k = d.data?.case;
  const r = d.data?.receipt;
  return <Modal wide title={k ? <>{k.case_no} · {low(k.kind)} <span className={`badge ${k.status === "POSTED" ? "ok" : k.status === "BLOCKED" || k.status === "REJECTED" ? "bad" : "warn"}`}>{low(k.status)}</span></> : "Case"} onClose={onClose}>
    {!k ? <Loading /> : <div className="c360-grid">
      <div>
        <div className="plan-sum"><div><small>Amount</small><b>{kes(k.amount)}</b></div><div><small>From</small><b>{k.from_acc}</b></div>{k.to_acc && <div><small>To</small><b>{k.to_acc}</b></div>}
          <div><small>Reason</small><b>{k.reason_code} {d.data.reason?.[1]}</b></div><div><small>Approval</small><b>{d.data.level_label}</b></div></div>
        <p>{k.note}</p>
        <h3>Evidence</h3>{(k.evidence ?? []).map((e: any, i: number) => <div key={i} className="small-note">{e.note ?? `document ${e.document_id}`}</div>)}
        {d.data.documents.map((x: any) => <div key={x.id}><a href={`/api/cis/documents/${x.id}`} target="_blank" rel="noreferrer">{x.filename}</a></div>)}
        <h3>Red flags <RiskChip score={k.risk_score} /></h3><Hits hits={k.rule_hits} />
        <h3>Decisions</h3>{(k.approvals ?? []).map((a: any, i: number) => <div key={i} className="small-note">{a.approve ? "approved" : "rejected"} by {a.by} · {a.at} · {a.seconds} s after it was ready</div>)}
        {k.decision_note && <div className="small-note">“{k.decision_note}”</div>}
        {k.result && <div className="callout ok">Posted: {k.result.reversed ? `${k.result.reversed} reversed` : ""}{k.result.receipt_no ? ` · new receipt ${k.result.receipt_no}` : ""}</div>}
      </div>
      <div>
        {r && <><h3>Receipt provenance</h3><table className="tbl compact coll-tbl"><tbody>
          <tr><td>Receipt</td><td>{r.receipt.receipt_no} · verify code <b className="mono">{r.receipt.verify_code}</b></td></tr>
          <tr><td>Paid</td><td>{kes(r.receipt.amount)} · {r.receipt.method} {r.receipt.reference} · {dateTime(r.receipt.paid_at)}</td></tr>
          <tr><td>Payer</td><td>{r.receipt.payer ?? "–"} · {r.receipt.phone ?? "no phone"}</td></tr>
          <tr><td>Channel / UPID</td><td>{r.provenance ? `${r.provenance.channel} · ${r.provenance.upid} · resolved by ${low(r.provenance.resolution)}` : low(r.receipt.channel) || "counter"}</td></tr>
          <tr><td>Received by</td><td>{r.receipt.received_by}</td></tr>
          <tr><td>Moved before</td><td>{r.moves ? `${r.moves} time(s)` : "no"}</td></tr></tbody></table>
          {r.related.length > 0 && <><h4>Same money elsewhere</h4>{r.related.map((x: any) => <div key={x.receipt_no} className="small-note">{x.receipt_no} · {x.acc_no} · {low(x.status)} {x.case_no ?? ""}</div>)}</>}</>}
        <h3>Payer's consent</h3>
        <div><span className={`badge ${k.consent === "GIVEN" ? "ok" : k.consent === "DECLINED" ? "bad" : "warn"}`}>{low(k.consent)}</span> {k.consent_at ? `${dateTime(k.consent_at)} by ${low(k.consent_via)}` : k.payer_phone ? `code sent to ${k.payer_phone}` : ""}</div>
        {k.status === "AWAITING_CONSENT" && <div className="toolbar" style={{ marginTop: 6 }}><input placeholder="Code the payer reads out" value={code} onChange={(e) => setCode(e.target.value)} />
          <button onClick={() => act(() => post(`/cis/integrity/cases/${k.id}/consent`, { code }), () => "Payer confirmed", d.reload)}>Confirm</button>
          <button className="secondary" onClick={() => act(() => post(`/cis/integrity/cases/${k.id}/resend`), (x) => x.dev_code ? `Code resent (test code ${x.dev_code})` : "Code resent")}>Resend</button></div>}
        {(k.status === "PENDING" || k.status === "BLOCKED") && <><h3>Decision</h3>
          <label className="f">Note<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="what you checked" /></label>
          <div className="toolbar" style={{ marginTop: 6 }}><button disabled={!note.trim()} onClick={() => act(() => post(`/cis/integrity/cases/${k.id}/approve`, { note }), (x) => `Posted${x.receipt_no ? ` · ${x.receipt_no}` : ""}`, () => d.reload())}>Approve and post</button>
            <button className="secondary" disabled={!note.trim()} onClick={() => act(() => post(`/cis/integrity/cases/${k.id}/reject`, { note }), () => "Rejected", () => d.reload())}>Reject</button></div></>}
      </div>
    </div>}
  </Modal>;
}

// ================================================================== reconciliation
export function Reconciliation({ embedded }: { embedded?: boolean } = {}) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>("/cis/integrity/recon");
  const [f, setF] = useState<any>(null);
  const x = d.data;
  const pick = (file?: File) => { if (!file) return; const r = new FileReader(); r.onload = () => setF({ ...f, content: r.result, file_name: file.name }); r.readAsDataURL(file); };
  return (
    <>
      {!embedded && <PageHeader title="Reconciliation" sub="Channel and bank statements against the ledger. A statement is imported unmodified with your control totals, approved by a second person, then matched: missed callbacks are recovered, the rest become breaks to resolve."
        actions={<>{can("payments", "add") && <button onClick={() => setF({ channel: "MPESA", declared_lines: "", declared_total: "" })}><Icon name="upload" size={15} /> Import statement</button>}<UserBox /></>} />}
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <>
        <div className="grid g4" style={{ marginBottom: 10 }}>
          <Stat label="Open breaks" value={n0(x.open_breaks)} tone={x.open_breaks ? "warn" : "ok"} />
          <Stat label="Breaks older than 2 days" value={n0(x.old_breaks)} tone={x.old_breaks ? "bad" : "ok"} hint="target zero" />
          {x.lines.slice(0, 2).map((l: any) => <Stat key={l.channel + l.match_status} label={`${l.channel} · ${low(l.match_status)}`} value={n0(l.n)} hint={kes(l.amount)} />)}
        </div>
        <div className="grid g2">
          <div className="card"><h3>Statement imports</h3><table className="tbl compact coll-tbl"><thead><tr><th>Import</th><th>File</th><th className="num">Lines</th><th className="num">Total</th><th>Status</th><th /></tr></thead>
            <tbody>{x.imports.map((i: any) => <tr key={i.id}><td><b>{i.import_no}</b><div className="small-note">{i.channel} · {i.uploaded_by}</div></td><td className="small-note">{i.file_name}</td>
              <td className="num">{n0(i.lines)}</td><td className="num">{n2(i.total)}</td>
              <td>{low(i.status)}{i.stats ? <div className="small-note">{Object.entries(i.stats).map(([k, v]) => `${low(k)} ${v}`).join(" · ")}</div> : null}</td>
              <td>{i.status === "PENDING" && can("payments", "approve") && <><button className="small" onClick={() => act(() => post(`/cis/integrity/recon/imports/${i.id}/approve`), (r) => `Matched ${r.matched}, recovered ${r.recovered}, suspense ${r.suspense}`, d.reload)}>Approve & match</button>
                <button className="ghost small" onClick={() => act(() => post(`/cis/integrity/recon/imports/${i.id}/reject`, { note: "rejected" }), () => "Rejected", d.reload)}>Reject</button></>}</td></tr>)}</tbody></table></div>
          <div className="card"><h3>Cash banked (till sessions)</h3><table className="tbl compact coll-tbl"><tbody>{x.tills.map((t: any) => <tr key={t.session_no}><td>{t.session_no} · {t.cashier}</td><td>{low(t.status)}</td>
            <td className="num">{n2(t.banked_amount ?? t.declared)}</td><td className="small-note">{t.deposit_slip ?? "not banked"}</td></tr>)}</tbody></table></div>
        </div>
        <div className="card" style={{ marginTop: 12 }}><h3>Breaks</h3><table className="tbl compact coll-tbl"><thead><tr><th>Kind</th><th>Reference</th><th className="num">Amount</th><th>Detail</th><th className="num">Age (days)</th><th>Status</th><th /></tr></thead>
          <tbody>{x.breaks.map((b: any) => <tr key={b.id}><td>{low(b.kind)}</td><td className="mono">{b.ref}</td><td className="num">{n2(b.amount)}</td><td className="small-note">{b.detail}</td>
            <td className="num">{Number(b.age_days).toFixed(1)}</td><td><span className={`badge ${b.status === "OPEN" ? "warn" : "ok"}`}>{low(b.status)}</span>{b.note ? <div className="small-note">{b.note}</div> : null}</td>
            <td>{b.status === "OPEN" && <button className="ghost small" onClick={() => { const n = window.prompt("How was it resolved?"); if (n) act(() => post(`/cis/integrity/recon/breaks/${b.id}/resolve`, { note: n }), () => "Resolved", d.reload); }}>resolve</button>}</td></tr>)}</tbody></table></div>
      </>}
      {f && <Modal title="Import a statement" onClose={() => setF(null)}>
        <div className="form-grid">
          <label className="f">Channel<select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}><option value="MPESA">M-Pesa paybill (org portal statement)</option><option value="BANK">Bank statement (CSV)</option></select></label>
          <label className="f span2">Statement file (as downloaded, unmodified)<input type="file" accept=".csv" onChange={(e) => pick(e.target.files?.[0])} /></label>
          <label className="f">Credit lines on the statement<input type="number" value={f.declared_lines} onChange={(e) => setF({ ...f, declared_lines: e.target.value })} /></label>
          <label className="f">Their total (KES)<input type="number" value={f.declared_total} onChange={(e) => setF({ ...f, declared_total: e.target.value })} /></label>
        </div>
        <p className="small-note">The file is staged, not posted. Another person approves the import; then each line is matched to the ledger.</p>
        <button disabled={!f.content || !f.declared_lines || !f.declared_total} onClick={() => act(() => post("/cis/integrity/recon/imports", f), (r) => `${r.import_no}: ${r.lines} lines staged`, () => { setF(null); d.reload(); })}>Upload</button>
      </Modal>}
    </>
  );
}

// ================================================================== cash office
export function CashOffice() {
  const { can, me } = useAuth();
  const act = useAct();
  const mine = useApi<any>("/cis/integrity/till");
  const all = useApi<any[]>("/cis/integrity/till/sessions");
  const [den, setDen] = useState<Record<string, string>>({});
  const [flt, setFlt] = useState("1000");
  const s = mine.data?.session;
  const open = s && s.status === "OPEN";
  const total = Object.entries(den).reduce((t, [k, v]) => t + Number(k) * Number(v || 0), 0);
  const reload = () => { mine.reload(); all.reload(); };
  return (
    <>
      <PageHeader title="Cash office" sub="Cash is receipted only inside an open till session. At the end the cashier counts and declares the cash by denomination without seeing the expected total (blind cash-up); a supervisor verifies it, and the takings are banked intact the same day." actions={<UserBox />} />
      <div className="grid g2">
        <div className="card"><h3>My till — {me?.full_name}</h3>
          {!s || !["OPEN"].includes(s.status) ? <>
            {s && <p className="small-note">Last session {s.session_no}: {low(s.status)}{s.declared != null ? ` · declared ${kes(s.declared)}` : ""}</p>}
            <div className="toolbar"><label className="f">Opening float<input type="number" value={flt} onChange={(e) => setFlt(e.target.value)} /></label>
              <button onClick={() => act(() => post("/cis/integrity/till/open", { opening_float: Number(flt) }), (r) => `${r.session_no} open`, reload)}>Open till</button></div></>
            : <>
              <p><b>{s.session_no}</b> open since {dateTime(s.opened_at)} · float {kes(s.opening_float)} · {mine.data.count} receipt(s)</p>
              <h4>Count the cash</h4>
              <table className="tbl compact coll-tbl"><tbody>{mine.data.denominations.map((n: number) => <tr key={n}><td>KES {n0(n)}</td>
                <td><input type="number" min={0} style={{ width: 90 }} value={den[n] ?? ""} onChange={(e) => setDen({ ...den, [n]: e.target.value })} /></td><td className="num">{n0(n * Number(den[n] || 0))}</td></tr>)}
                <tr><td><b>Counted</b></td><td /><td className="num"><b>{kes(total)}</b></td></tr></tbody></table>
              <button disabled={!total} onClick={() => window.confirm(`Declare KES ${n0(total)}? You cannot change it afterwards.`) && act(() => post("/cis/integrity/till/declare", { denominations: den }), (r) => r.message, reload)}>Declare and close</button>
            </>}
          {open && mine.data.receipts.length > 0 && <><h4 style={{ marginTop: 12 }}>Receipts in this session</h4><table className="tbl compact coll-tbl"><tbody>{mine.data.receipts.map((r: any) =>
            <tr key={r.receipt_no}><td>{r.receipt_no}</td><td>{r.acc_no}</td><td>{r.method}</td><td>{low(r.status)}</td></tr>)}</tbody></table></>}
        </div>
        <div className="card"><h3>Sessions</h3><table className="tbl compact coll-tbl"><thead><tr><th>Session</th><th>Cashier</th><th>Status</th><th className="num">Declared</th><th className="num">Expected</th><th className="num">Over / short</th><th /></tr></thead>
          <tbody>{(all.data ?? []).map((t: any) => <tr key={t.id}><td>{t.session_no}<div className="small-note">{dateTime(t.opened_at)}</div></td><td>{t.cashier}</td><td>{low(t.status)}</td>
            <td className="num">{t.declared != null ? n2(t.declared) : "–"}</td><td className="num">{t.expected != null ? n2(t.expected) : "–"}</td>
            <td className={`num ${Number(t.variance) < 0 ? "bad-text" : ""}`}>{t.variance != null ? n2(t.variance) : "–"}{t.variance_reason ? <div className="small-note">{t.variance_reason}</div> : null}</td>
            <td>{t.status === "DECLARED" && can("payments", "approve") && t.cashier !== me?.username && <button className="small" onClick={() => { const reason = window.prompt("Variance reason (needed when over / short beyond the tolerance)") ?? ""; act(() => post(`/cis/integrity/till/${t.id}/verify`, { reason }), (r) => `Verified: ${r.variance >= 0 ? "over" : "short"} ${n2(Math.abs(r.variance))}`, reload); }}>Verify</button>}
              {t.status === "VERIFIED" && can("payments", "approve") && <button className="small" onClick={() => { const slip = window.prompt("Bank deposit slip number"); if (slip) act(() => post(`/cis/integrity/till/${t.id}/bank`, { deposit_slip: slip, amount: Number(t.declared) - Number(t.opening_float) }), () => "Banked", reload); }}>Bank</button>}
              {t.status === "BANKED" && <span className="small-note">{t.deposit_slip}</span>}</td></tr>)}</tbody></table></div>
      </div>
    </>
  );
}

// ================================================================== deposits
export function DepositRegister() {
  const { can } = useAuth();
  const act = useAct();
  const [cls, setCls] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/integrity/deposits?${qs({ cls, q })}`, [cls, q]);
  const x = d.data;
  return (
    <>
      <PageHeader title="Customer deposits" sub="The deposit register is a ring-fenced liability, not revenue. Legacy deposits are classified for clean-up: kept, applied to the final bill, refunded to the verified payer, or traced and reported as unclaimed."
        actions={<><input placeholder="Account or name" value={q} onChange={(e) => setQ(e.target.value)} /><UserBox /></>} />
      {!x ? <Loading /> : <>
        <div className="stage-rail" style={{ gridTemplateColumns: `repeat(${x.summary.length + 1}, 1fr)` }}>
          <button className={cls === "" ? "on" : ""} onClick={() => setCls("")}><span>All deposits</span><b>{compact(x.total)}</b><small>liability</small></button>
          {x.summary.map((s: any) => <button key={s.class} className={cls === s.class ? "on" : ""} onClick={() => setCls(s.class)} title={x.classes[s.class]}><span>{low(s.class)}</span><b>{n0(s.n)}</b><small>{compact(s.held)}</small></button>)}
        </div>
        {cls && <p className="small-note">{x.classes[cls]}</p>}
        <table className="tbl coll-tbl"><thead><tr><th>Account</th><th>Status</th><th className="num">Legacy</th><th className="num">Billed here</th><th className="num">Refunded / applied</th><th className="num">Held</th><th className="num">Balance</th><th>Last paid</th><th /></tr></thead>
          <tbody>{x.rows.slice(0, 300).map((r: any) => <tr key={r.acc_no}><td><b>{r.acc_no}</b><div className="small-note">{r.name}</div></td><td>{r.status} · {low(r.class)}</td>
            <td className="num">{n0(r.legacy)}</td><td className="num">{n0(r.billed)}</td><td className="num">{n0(Number(r.refunded) + Number(r.applied))}</td><td className="num"><b>{n0(r.held)}</b></td>
            <td className="num">{n0(r.balance)}</td><td>{r.last_paid ?? "never"}</td>
            <td>{r.class === "APPLY_TO_FINAL_BILL" && can("payments", "add") && <button className="ghost small" onClick={() => act(() => post("/cis/integrity/cases", { reason_code: "DA-01", acc_no: r.acc_no, note: "deposit applied to the final bill", evidence_note: "account closed" }), (x) => `${x.case_no} for approval (${kes(x.amount)})`)}>apply</button>}
              {r.class === "REFUND_DUE" && <Link className="ghost small" to={`/cis/refunds?acc=${r.acc_no}&reason=DEPOSIT&amount=${r.held}`}>refund</Link>}</td></tr>)}</tbody></table>
      </>}
    </>
  );
}

// ================================================================== integrity cases (internal audit)
export function IntegrityCases() {
  const { can } = useAuth();
  const act = useAct();
  const [tab, setTab] = useState("events");
  const [status, setStatus] = useState("OPEN");
  const ev = useApi<any>(`/cis/integrity/events?${qs({ status })}`, [status]);
  const links = useApi<any[]>(tab === "coi" ? "/cis/integrity/links" : null, [tab]);
  const chain = useApi<any>(tab === "chain" ? "/cis/integrity/chain" : null, [tab]);
  const [l, setL] = useState<any>({ username: "", acc_no: "", relation: "OWN", note: "" });
  return (
    <>
      <PageHeader title="Integrity cases" sub="Red flags from the integrity risk engine (lapping, false voids, ghost refunds, favouritism, rubber-stamping, gaps, missed banking), the conflict-of-interest register and the receipt chain. The reviewer can never be the person the event concerns."
        actions={<>{can("integrity", "add") && <button className="secondary" onClick={() => act(() => post("/cis/integrity/scan"), (r) => `Sweep done: ${Object.entries(r.found).map(([k, v]) => `${k} ${v}`).join(", ") || "nothing new"}`, ev.reload)}>Run sweep now</button>}<UserBox /></>} />
      <Tabs value={tab} onChange={setTab} tabs={[["events", "Red flags"], ["coi", "Conflict-of-interest register"], ["chain", "Receipt chain"]]} />
      {tab === "events" && <>
        <div className="toolbar">{["OPEN", "CONFIRMED", "ESCALATED", "CLEARED", ""].map((s) => <button key={s} className={status === s ? "" : "secondary"} onClick={() => setStatus(s)}>{s ? low(s) : "all"}</button>)}</div>
        {!ev.data ? <Loading /> : <table className="tbl coll-tbl"><thead><tr><th>Score</th><th>Rule</th><th>Object</th><th>Detail</th><th>Who</th><th>When</th><th>Status</th><th /></tr></thead>
          <tbody>{ev.data.rows.map((e: any) => <tr key={e.id}><td><span className={`badge ${RISK(e.score)}`}>{e.score}</span></td><td><b>{e.rule}</b><div className="small-note">{ev.data.rules[e.rule]}</div></td>
            <td className="small-note">{low(e.object_kind)} {e.object_ref}{e.acc_no ? ` · ${e.acc_no}` : ""}</td><td>{e.detail}</td><td>{e.actor ?? "–"}</td><td className="small-note">{dateTime(e.created_at)}</td>
            <td>{low(e.status)}{e.reviewed_by ? <div className="small-note">{e.reviewed_by}: {e.review_note}</div> : null}</td>
            <td>{e.status === "OPEN" && can("integrity", "approve") && <select value="" onChange={(x) => { const n = window.prompt("What did you find?"); if (n) act(() => post(`/cis/integrity/events/${e.id}/review`, { decision: x.target.value, note: n }), () => "Recorded", ev.reload); }}>
              <option value="">Decide…</option><option value="CLEARED">Cleared (no issue)</option><option value="CONFIRMED">Confirmed</option><option value="ESCALATED">Escalate</option></select>}</td></tr>)}</tbody></table>}
      </>}
      {tab === "coi" && <>
        <div className="card toolbar" style={{ marginBottom: 10 }}>
          <label className="f">Staff username<input value={l.username} onChange={(e) => setL({ ...l, username: e.target.value })} placeholder="blank = me" /></label>
          <label className="f">Account<input value={l.acc_no} onChange={(e) => setL({ ...l, acc_no: e.target.value })} /></label>
          <label className="f">Relation<select value={l.relation} onChange={(e) => setL({ ...l, relation: e.target.value })}>{["OWN", "OCCUPY", "LANDLORD", "RELATIVE", "BUSINESS"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="f">Note<input value={l.note} onChange={(e) => setL({ ...l, note: e.target.value })} /></label>
          <button onClick={() => act(() => post("/cis/integrity/links", l), () => "Declared", () => { setL({ ...l, acc_no: "", note: "" }); links.reload(); })}>Declare</button></div>
        <p className="small-note">Staff cannot receipt corrections, re-allocate, reverse, refund or approve on accounts listed against them. Links are also detected automatically from staff phone numbers and emails.</p>
        <table className="tbl coll-tbl"><thead><tr><th>Staff</th><th>Account</th><th>Relation</th><th>Source</th><th>Recorded</th><th /></tr></thead>
          <tbody>{(links.data ?? []).map((x: any) => <tr key={x.id}><td>{x.username}</td><td>{x.acc_no}</td><td>{low(x.relation)}</td><td>{low(x.source)}</td><td className="small-note">{x.created_by} · {dateTime(x.created_at)}</td>
            <td>{can("integrity", "approve") && <button className="ghost small" onClick={() => act(() => post(`/cis/integrity/links/${x.id}/remove`), () => "Removed", links.reload)}>remove</button>}</td></tr>)}</tbody></table>
      </>}
      {tab === "chain" && (!chain.data ? <Loading /> : <div className="card">
        <div className={`chain-banner ${chain.data.ok ? "ok" : "bad"}`}><Icon name={chain.data.ok ? "lock" : "alert"} /> {chain.data.ok ? "Every receipt verifies against its hash and its predecessor." : "Integrity failure — see the red flags."}</div>
        <table className="tbl compact coll-tbl"><tbody><tr><td>Receipts in the chain</td><td>{n0(chain.data.receipts)}</td></tr><tr><td>Head</td><td className="mono">{chain.data.head_receipt} · {chain.data.head?.slice(0, 24)}…</td></tr>
          <tr><td>Altered / broken links / forks / unhashed</td><td>{chain.data.altered.length} / {chain.data.broken_links.length} / {chain.data.forks} / {chain.data.unhashed}</td></tr>
          <tr><td>Last daily anchor</td><td className="mono">{chain.data.anchor ? `${chain.data.anchor.day} · ${chain.data.anchor.last_receipt} · ${String(chain.data.anchor.last_hash).slice(0, 24)}… · ${chain.data.anchor.receipts} receipts` : "none yet"}</td></tr></tbody></table>
        {can("integrity", "add") && <button className="secondary" onClick={() => act(() => post("/cis/integrity/chain/anchor"), (r) => `Anchored ${r.last_receipt}`, chain.reload)}>Anchor today</button>}
        <p className="small-note">Each receipt stores SHA-256(previous hash | receipt number | amount | method | reference | date | account). The database refuses edits and deletes of receipts; anyone can check a receipt at /verify/&lt;code&gt;.</p></div>)}
    </>
  );
}

// ================================================================== guarantee credits
export function GuaranteeCredits() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>("/cis/integrity/guarantee");
  const x = d.data;
  return (
    <>
      <PageHeader title="Service guarantee credits" sub="The customer charter as a measurable promise: long supply interruptions and complaints not resolved in time (from Customer care) credit the customers affected, after a finance manager approves the run, within a monthly budget."
        actions={<UserBox />} />
      {!x ? <Loading /> : <>
        <div className="grid g4" style={{ marginBottom: 10 }}>
          <Stat label="Interruption longer than" value={`${x.rules.outage_hours} h`} hint={`credit ${kes(x.rules.outage_credit)} per account`} />
          <Stat label="Complaint past charter time" value={kes(x.rules.sla_credit)} hint="per account" />
          <Stat label="Budget this month" value={kes(x.budget)} hint={`${kes(x.spent_month)} used`} />
        </div>
        <div className="card"><h3>Eligible events</h3>{!x.candidates.length ? <p className="muted">None waiting.</p> :
          <table className="tbl compact coll-tbl"><tbody>{x.candidates.map((c: any) => <tr key={c.event_ref}><td><b>{c.event_ref}</b><div className="small-note">{c.description}</div></td>
            <td className="num">{n0(c.accounts)} accounts</td><td className="num">{kes(c.total)}</td>
            <td>{can("adjustments", "add") && <button className="small" disabled={c.ongoing} onClick={() => act(() => post("/cis/integrity/guarantee", { rule: c.rule, event_ref: c.event_ref }), (r) => `${r.run_no} proposed`, d.reload)}>Propose credit</button>}</td></tr>)}</tbody></table>}</div>
        <div className="card" style={{ marginTop: 12 }}><h3>Runs</h3><table className="tbl compact coll-tbl"><thead><tr><th>Run</th><th>Event</th><th className="num">Accounts</th><th className="num">Total</th><th>Status</th><th /></tr></thead>
          <tbody>{x.runs.map((r: any) => <tr key={r.id}><td><b>{r.run_no}</b><div className="small-note">{r.created_by} · {dateTime(r.created_at)}</div></td><td className="small-note">{r.description}</td>
            <td className="num">{n0(r.accounts)}</td><td className="num">{kes(r.total)}</td><td>{low(r.status)}{r.approved_by ? ` · ${r.approved_by}` : ""}{r.posted != null ? ` · ${r.posted} credit notes` : ""}</td>
            <td>{r.status === "PROPOSED" && can("revenue_l2", "approve") && <><button className="small" onClick={() => act(() => post(`/cis/integrity/guarantee/${r.id}/approve`), (x) => `${x.posted} credit notes posted`, d.reload)}>Approve & post</button>
              <button className="ghost small" onClick={() => act(() => post(`/cis/integrity/guarantee/${r.id}/reject`), () => "Rejected", d.reload)}>Reject</button></>}</td></tr>)}</tbody></table></div>
      </>}
    </>
  );
}

// ================================================================== communications hub
export function CommsHub() {
  const act = useAct();
  const d = useApi<any>("/cis/integrity/comms");
  const x = d.data;
  return (
    <>
      <PageHeader title="Communications hub" sub="Every message has an idempotency key (no duplicates), a state (queued → sent → delivered, or retrying with back-off → dead letter) and timestamps; nothing is 'completed' without the provider's acknowledgement." actions={<UserBox />} />
      {!x ? <Loading /> : <>
        {!x.configured && <div className="callout warn">The SMS gateway is not connected (AT_USERNAME / AT_API_KEY): messages wait in the outbox as “not configured” and can be exported for a bulk-SMS portal.</div>}
        <div className="grid g4" style={{ margin: "10px 0" }}>
          <Stat label="Queue depth" value={n0(x.queue_depth)} />
          <Stat label="Delivered ≤ 15 min (7 d)" value={x.delivery_7d.n ? `${Math.round(100 * x.delivery_7d.fast / x.delivery_7d.n)}%` : "–"} hint="target ≥ 99%" />
          <Stat label="Dead letters" value={n0(x.dead.length)} tone={x.dead.length ? "bad" : "ok"} />
          <Stat label="Duplicates before the hub" value={n0(x.legacy_duplicates)} hint="same text, same phone, same day — now prevented" />
        </div>
        <div className="grid g2">
          <div className="card"><h3>By status</h3><table className="tbl compact coll-tbl"><tbody>{x.status.map((s: any) => <tr key={s.status}><td>{low(s.status)}</td><td className="num">{n0(s.n)}</td><td className="small-note">oldest {dateTime(s.oldest)}</td></tr>)}</tbody></table></div>
          <div className="card"><h3>By message type (30 d)</h3><table className="tbl compact coll-tbl"><tbody>{x.by_kind.map((s: any) => <tr key={s.kind}><td>{low(s.kind)}</td><td className="num">{n0(s.n)}</td><td className="num">{n0(s.sent)} sent</td><td className="num">{n0(s.dead)} dead</td></tr>)}</tbody></table></div>
        </div>
        {x.dead.length > 0 && <div className="card" style={{ marginTop: 12 }}><h3>Dead letters</h3><button className="secondary small" onClick={() => act(() => post("/cis/integrity/comms/requeue", { ids: x.dead.map((r: any) => r.id) }), (r) => `${r.requeued} requeued`, d.reload)}>Requeue all</button>
          <table className="tbl compact coll-tbl"><tbody>{x.dead.map((r: any) => <tr key={r.id}><td>{r.to_phone}</td><td>{low(r.kind)}</td><td>{r.attempts} attempts</td><td className="small-note">{r.error}</td></tr>)}</tbody></table></div>}
      </>}
    </>
  );
}

// ================================================================== access governance
export function AccessGovernance() {
  const act = useAct();
  const [cycle, setCycle] = useState("");
  const d = useApi<any>(`/cis/integrity/access?${qs({ cycle })}`, [cycle]);
  const x = d.data;
  return (
    <>
      <PageHeader title="Access reviews & segregation of duties" sub="Toxic combinations of rights by profile, quarterly recertification of every user (revoked if not confirmed), and temporary / vendor accounts that expire on their own."
        actions={<><button onClick={() => act(() => post("/cis/integrity/access/start", { cycle: "" }), (r) => `${r.cycle}: ${r.users} users to recertify`, d.reload)}>Start this quarter's review</button><UserBox /></>} />
      {!x ? <Loading /> : <>
        <div className="card"><h3>Segregation-of-duties conflicts</h3>{!x.sod.profiles.length ? <p className="muted">None.</p> :
          <table className="tbl compact coll-tbl"><tbody>{x.sod.profiles.map((p: any) => <tr key={p.profile}><td><b>{p.profile}</b><div className="small-note">{p.users} active user(s)</div></td><td>{p.conflicts.map((c: string) => <div key={c} className="bad-text">{c}</div>)}</td></tr>)}</tbody></table>}
          <p className="small-note">Assigning a profile with a conflict needs a recorded justification. The transaction-level checks (maker ≠ checker ≠ releaser, not the receipter, not linked) apply whatever the profile.</p></div>
        <div className="card" style={{ marginTop: 12 }}>
          <div className="toolbar"><h3 style={{ margin: 0, flex: 1 }}>Recertification {x.cycle ?? ""}</h3>
            <select value={x.cycle ?? ""} onChange={(e) => setCycle(e.target.value)}>{x.cycles.map((c: string) => <option key={c}>{c}</option>)}</select></div>
          <table className="tbl compact coll-tbl"><thead><tr><th>User</th><th>Profile</th><th>Conflicts</th><th>Last login</th><th>Decision</th><th /></tr></thead>
            <tbody>{x.rows.map((r: any) => <tr key={r.id}><td>{r.username}</td><td>{r.profile}</td><td className="small-note bad-text">{(r.sod_conflicts ?? []).length || ""}</td><td className="small-note">{dateTime(r.last_login)}</td>
              <td>{r.decision ? <span className={`badge ${r.decision === "KEEP" ? "ok" : "bad"}`}>{low(r.decision)}</span> : <span className="badge warn">due</span>}{r.reviewer ? <span className="small-note"> {r.reviewer}</span> : null}</td>
              <td>{!r.decision && <><button className="ghost small" onClick={() => act(() => post(`/cis/integrity/access/${r.id}/decide`, { decision: "KEEP" }), () => "Kept", d.reload)}>keep</button>
                <button className="ghost small" onClick={() => window.confirm(`Revoke ${r.username}'s access now?`) && act(() => post(`/cis/integrity/access/${r.id}/decide`, { decision: "REVOKE" }), () => "Revoked", d.reload)}>revoke</button></>}</td></tr>)}</tbody></table></div>
        <div className="card" style={{ marginTop: 12 }}><h3>Temporary and vendor accounts</h3><table className="tbl compact coll-tbl"><tbody>{x.temporary.map((u: any) => <tr key={u.username}><td>{u.username} · {u.full_name}</td>
          <td>{u.vendor ? <span className="badge warn">vendor</span> : null}</td><td>{u.expires_at ? `expires ${dateTime(u.expires_at)}` : "no expiry"}</td><td>{u.active ? "active" : "disabled"}</td></tr>)}</tbody></table></div>
      </>}
    </>
  );
}

// ================================================================== public pages
export function VerifyReceipt() {
  const { code } = useParams();
  const [c, setC] = useState(code ?? "");
  const [r, setR] = useState<any>(null);
  const check = (v: string) => get(`/public/receipts/verify/${encodeURIComponent(v)}`).then(setR).catch((e) => setR({ genuine: false, message: e.message }));
  useEffect(() => { if (code) check(code); }, [code]);
  return <div className="public-page"><div className="public-card">
    <h1>Verify a receipt</h1><p className="small-note">Enter the verification code printed on the receipt (or scan its QR code).</p>
    <div className="toolbar"><input value={c} onChange={(e) => setC(e.target.value.toUpperCase())} placeholder="e.g. 1DDABA38DD" /><button onClick={() => check(c)}>Check</button></div>
    {r && <div className={`callout ${r.genuine ? "ok" : "bad"}`} style={{ marginTop: 12 }}><b>{r.message}</b>{r.receipt_no && <div>{r.receipt_no} · {kes(r.amount)} · {r.method} · {r.date} · account {r.account} · {low(r.status)}</div>}</div>}
  </div></div>;
}

export function PayerConsent() {
  const { token } = useParams();
  const [k, setK] = useState<any>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => { get(`/public/consent/${token}`).then(setK).catch((e) => setMsg(e.message)); }, [token]);
  const answer = (a: string) => post(`/public/consent/${token}`, { answer: a }).then((r) => setMsg(r.message)).catch((e) => setMsg(e.message));
  return <div className="public-page"><div className="public-card">
    <h1>Confirm a payment move</h1>
    {msg ? <div className="callout info">{msg}</div> : !k ? <p>Loading…</p> : !k.ok ? <div className="callout warn">{k.message}</div> : <>
      <p>Your payment of <b>{kes(k.amount)}</b> is being moved from account <b>{k.from}</b> to account <b>{k.to}</b> (case {k.case_no}).</p>
      <p className="small-note">Agree only if you asked for this. If you did not, choose “No” — the move stops and is reported to internal audit.</p>
      <div className="toolbar"><button onClick={() => answer("YES")}>Yes, I agree</button><button className="secondary" onClick={() => answer("NO")}>No, stop it</button></div></>}
  </div></div>;
}
