/* v4.5 one ledger: upload a file from the screen the data belongs to, see uploaded history next to the system's own records,
   where each month's data came from, and bank / M-Pesa statement reconciliation by period. */
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { download, get, post, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, kes, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { useUploadEvents, useUploads } from "../uploadQueue";
import { Modal, UserBox } from "./common";
import { Reconciliation as Breaks } from "./Integrity";

export const DATASETS: Record<string, { label: string; feeds: string }> = {
  listing: { label: "Billing listing (past readings & monthly bills)", feeds: "Reading history of each account, volumes, billing analysis, WASREB" },
  sales: { label: "Invoices (sales report)", feeds: "Invoices screen, account statements, revenue & billing analysis" },
  collections: { label: "Receipts (collections report)", feeds: "Receipts screen, account statements & balances, collections cases, reconciliation" },
  adjustments: { label: "Adjustments (credit / debit notes)", feeds: "Adjustments, account statements & balances, revenue analysis" },
};

/** "Upload file" on a screen: the file must be of this screen's type; it is loaded in the background and linked everywhere. */
export function DataUpload({ dataset, label, onDone }: { dataset: keyof typeof DATASETS; label?: string; onDone?: () => void }) {
  const { can } = useAuth();
  const { enqueue } = useUploads();
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  useUploadEvents((e) => { if (e.status === "done") onDone?.(); });
  if (!can("data", "add")) return null;
  const meta = DATASETS[dataset];
  const send = (files: FileList | null) => {
    for (const f of Array.from(files ?? [])) enqueue({ file: f, url: "/uploads", fields: { forced_type: dataset }, dataset, label: meta.label });
    if (input.current) input.current.value = "";
    setOpen(false);
  };
  return <>
    <button className="secondary" onClick={() => setOpen(true)}><Icon name="upload" size={15} /> {label ?? "Upload file"}</button>
    {open && <Modal title={`Upload ${meta.label.toLowerCase()}`} onClose={() => setOpen(false)}>
      <p className="small-note">CSV or Excel, in the old system's report layout or the template. A month in the file replaces that month's <b>uploaded</b> rows;
        anything recorded in this system is never overwritten, and rows the system already holds (same receipt reference or invoice number) are skipped.</p>
      <p className="small-note"><b>Feeds:</b> {meta.feeds}.</p>
      <div className="btn-row">
        <button className="ghost" onClick={() => download(`/cis/ledger/templates/${dataset}`)}><Icon name="download" size={15} /> Template</button>
        <input ref={input} type="file" accept=".csv,.xlsx,.xls,.xlsm" multiple hidden onChange={(e) => send(e.target.files)} />
        <button onClick={() => input.current?.click()}><Icon name="upload" size={15} /> Choose file(s)…</button>
      </div>
      <p className="small-note">Loading continues if you leave this page; progress shows in the upload tray.</p>
    </Modal>}
  </>;
}

/** The uploaded side of a list screen (receipts / invoices from the old system), read-only. */
export function UploadedHistory({ kind, q, acc }: { kind: "receipts" | "invoices"; q?: string; acc?: string }) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const d = useApi<any[]>(`/cis/ledger/${kind}?${qs({ origin: "FILE", q: q ?? "", acc_no: acc ?? "", date_from: from, date_to: to, limit: 300 })}`, [kind, q, acc, from, to]);
  return <>
    <div className="toolbar">
      {kind === "receipts" && <><label className="f">From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="f">To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label></>}
      <span className="small-note">Uploaded from the old system's reports, one row per {kind === "receipts" ? "receipt number" : "invoice number"}. They count in balances,
        statements and analysis exactly like records made here.</span>
    </div>
    <ErrorBox error={d.error} />
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">{kind === "receipts" ? "Receipt" : "Invoice"}</th><th className="l">Date</th><th className="l">Account</th>
        {kind === "receipts" ? <><th className="l">Reference</th><th className="l">Channel</th></> : <th className="l">Customer</th>}
        <th className="l">Split by bill type</th><th>Amount</th><th className="l">Upload</th></tr></thead>
      <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : !d.data.length ? <tr><td colSpan={8} className="muted">Nothing uploaded matches.</td></tr> :
        d.data.map((r) => <tr key={`${r.ref}-${r.acc_no}`}>
          <td className="l mono">{r.ref}</td><td className="l">{r.date}</td><td className="l">{r.acc_no ? <Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link> : "–"}</td>
          {kind === "receipts" ? <><td className="l mono">{r.reference}</td><td className="l">{r.method}</td></> : <td className="l">{r.name}</td>}
          <td className="l small-note">{r.split ?? r.items}</td><td><b>{n2(r.amount)}</b></td>
          <td className="l small-note"><span className="badge">uploaded</span>{r.upload_id ? ` #${r.upload_id}` : ""}</td></tr>)}</tbody>
    </table></div></div>
  </>;
}

/** Where each month's data came from: uploaded files and the system, side by side. */
export function DataCoverage() {
  const d = useApi<any[]>("/cis/ledger/coverage?months=18");
  const cell = (r: any, k: string) => {
    const f = r[`${k}_file`] ?? 0, s = r[`${k}_system`] ?? 0;
    if (!f && !s) return <td className="c muted">—</td>;
    return <td className="c">{f ? <span className="badge" title={kes(r[`${k}_file_amt`] ?? 0)}>file {n0(f)}</span> : null}
      {s ? <span className="badge ok" style={{ marginLeft: 4 }} title={kes(r[`${k}_system_amt`] ?? 0)}>system {n0(s)}</span> : null}</td>;
  };
  return <div className="card">
    <h3>Where each month's data comes from</h3>
    <p className="small-note">Rows per month from uploaded files and from this system. Both are used everywhere; a month can have both (e.g. history uploaded
      for one part of the month, receipts taken here after go-live). Hover for the amount.</p>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <div className="tbl-wrap"><table className="coll-tbl">
      <thead><tr><th>Month</th><th className="c">Readings & monthly bills</th><th className="c">Invoices</th><th className="c">Receipts</th><th className="c">Adjustments</th><th className="c">Readings captured</th></tr></thead>
      <tbody>{d.data.map((r) => <tr key={r.period}><td><b>{month(r.period)}</b></td>{cell(r, "listing")}{cell(r, "invoices")}{cell(r, "receipts")}{cell(r, "adjustments")}
        <td className="c">{r.readings_system ? <span className="badge ok">system {n0(r.readings_system)}</span> : <span className="muted">—</span>}</td></tr>)}</tbody>
    </table></div>}
  </div>;
}

export function TemplateLinks() {
  return <div className="card">
    <h3>Templates</h3>
    <p className="small-note">Use the old system's report as it is, or copy the data into a template. Each template has a second sheet with instructions.</p>
    <div className="btn-row" style={{ flexWrap: "wrap" }}>
      {Object.entries(DATASETS).map(([k, v]) => <button key={k} className="ghost" onClick={() => download(`/cis/ledger/templates/${k}`)}><Icon name="download" size={15} /> {v.label}</button>)}
      <button className="ghost" onClick={() => download("/cis/recon/template/mpesa")}><Icon name="download" size={15} /> M-Pesa statement</button>
      <button className="ghost" onClick={() => download("/cis/recon/template/bank")}><Icon name="download" size={15} /> Bank statement</button>
    </div>
  </div>;
}

// ================================================================== statement reconciliation
const ST_LABEL: Record<string, string> = { MATCHED: "Matched", PROBABLE: "Probable — confirm", AMOUNT_DIFF: "Amount differs", STATEMENT_ONLY: "On statement, not in system",
  SYSTEM_ONLY: "In system, not on statement", EXCLUDED: "Excluded", DUPLICATE: "Duplicate line" };
const ST_TONE: Record<string, string> = { MATCHED: "ok", PROBABLE: "warn", AMOUNT_DIFF: "bad", STATEMENT_ONLY: "bad", SYSTEM_ONLY: "bad", EXCLUDED: "", DUPLICATE: "warn" };

export function StatementRecon() {
  const [tab, setTab] = useState("runs");
  const [open, setOpen] = useState<number | null>(null);
  return <>
    <PageHeader title="Reconciliation" sub="Upload the bank or M-Pesa statement for a period: every credit is matched to the period's receipts (taken here and uploaded from the old system) and differences are flagged both ways."
      actions={<UserBox />} />
    <Tabs value={tab} onChange={(t) => { setTab(t); setOpen(null); }} tabs={[["runs", "Statement reconciliations"], ["breaks", "Open breaks & cash banking"]]} />
    {tab === "runs" ? (open ? <RunView id={open} onBack={() => setOpen(null)} /> : <Runs onOpen={setOpen} />) : <Breaks embedded />}
  </>;
}

function Runs({ onOpen }: { onOpen: (id: number) => void }) {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any[]>("/cis/recon/runs");
  const [f, setF] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const start = async () => {
    const fl = file.current?.files?.[0];
    if (!fl) return;
    const fd = new FormData();
    fd.append("file", fl); fd.append("channel", f.channel); fd.append("period_from", f.from); fd.append("period_to", f.to); fd.append("bank_account", f.account ?? "");
    setBusy(true);
    try { const r = await post("/cis/recon/runs", fd); notify({ tone: "success", title: `${r.run_no}: ${r.lines} lines read`, text: `${r.differences} difference(s) to look at` }); setF(null); onOpen(r.id); }
    catch (e: any) { notify({ tone: "error", title: "Not reconciled", text: e.message }); }
    finally { setBusy(false); }
  };
  const today = new Date();
  const first = new Date(today.getFullYear(), today.getMonth() - 1, 1).toISOString().slice(0, 10);
  const last = new Date(today.getFullYear(), today.getMonth(), 0).toISOString().slice(0, 10);
  return <>
    <div className="toolbar">
      {can("bank_recon", "add") && <button onClick={() => setF({ channel: "MPESA", from: first, to: last, account: "" })}><Icon name="plus" size={15} /> New reconciliation</button>}
      <button className="ghost" onClick={() => download("/cis/recon/template/mpesa")}><Icon name="download" size={15} /> M-Pesa template</button>
      <button className="ghost" onClick={() => download("/cis/recon/template/bank")}><Icon name="download" size={15} /> Bank template</button>
    </div>
    <ErrorBox error={d.error} />
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="coll-tbl">
      <thead><tr><th>Reconciliation</th><th>Channel</th><th>Period</th><th>File</th><th className="r">On statement</th><th className="r">In system</th><th className="r">Differences</th><th>Status</th><th>By</th></tr></thead>
      <tbody>{!d.data ? <tr><td colSpan={9}><Loading /></td></tr> : !d.data.length ? <tr><td colSpan={9} className="muted">No statements reconciled yet.</td></tr> :
        d.data.map((r) => <tr key={r.id} className="clickable" onClick={() => onOpen(r.id)}>
          <td className="mono"><b>{r.run_no}</b></td><td>{r.channel === "MPESA" ? "M-Pesa" : "Bank"}{r.bank_account ? <div className="small-note">{r.bank_account}</div> : null}</td>
          <td>{r.period_from} → {r.period_to}</td><td className="small-note">{r.file_name}<div>{r.format?.replace(/_/g, " ").toLowerCase()}</div></td>
          <td className="r">{kes(r.stats?.statement_receipts ?? 0)}</td><td className="r">{kes(r.stats?.system_receipts ?? 0)}</td>
          <td className="r">{r.stats?.differences ? <span className="badge bad">{r.stats.differences}</span> : <span className="badge ok">0</span>}</td>
          <td><span className={`badge ${r.status === "APPROVED" ? "ok" : r.status === "CANCELLED" ? "" : "warn"}`}>{r.status === "DRAFT" ? "to sign off" : r.status.toLowerCase()}</span></td>
          <td className="small-note">{r.uploaded_by}{r.approved_by ? ` · ✓ ${r.approved_by}` : ""}</td></tr>)}</tbody>
    </table></div></div>
    {f && <Modal title="New reconciliation" onClose={() => setF(null)}>
      <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <label className="f">Statement<select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}><option value="MPESA">M-Pesa paybill</option><option value="BANK">Bank account</option></select></label>
        <label className="f">{f.channel === "MPESA" ? "Paybill" : "Bank account"} <small>(optional)</small><input value={f.account} onChange={(e) => setF({ ...f, account: e.target.value })} placeholder={f.channel === "MPESA" ? "641771" : "Equity 0123…"} /></label>
        <label className="f">From<input type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
        <label className="f">To<input type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></label>
      </div>
      <label className="f" style={{ marginTop: 10 }}>Statement file (CSV or Excel, as exported)<input ref={file} type="file" accept=".csv,.xlsx,.xls,.xlsm,.txt" /></label>
      <p className="small-note">The receipts of the period are taken from the system and from uploaded collections files; for a bank statement, counter cash banked
        through the cash office is included as the day's deposit. Lines outside the period are listed but not matched. A different person signs the result off.</p>
      <div className="btn-row" style={{ justifyContent: "space-between" }}>
        <button className="ghost" onClick={() => download(`/cis/recon/template/${f.channel.toLowerCase()}`)}><Icon name="download" size={15} /> Template</button>
        <button disabled={busy} onClick={start}>{busy ? "Matching…" : "Upload and match"}</button>
      </div>
    </Modal>}
  </>;
}

function RunView({ id, onBack }: { id: number; onBack: () => void }) {
  const { can, me } = useAuth();
  const notify = useNotify();
  const [filter, setFilter] = useState("diff");
  const d = useApi<any>(`/cis/recon/runs/${id}`, [id]);
  const [act, setAct] = useState<{ item: any; action: string } | null>(null);
  const x = d.data;
  const items = useMemo(() => {
    const all = x?.items ?? [];
    if (filter === "diff") return all.filter((i: any) => ["STATEMENT_ONLY", "SYSTEM_ONLY", "AMOUNT_DIFF", "PROBABLE", "DUPLICATE"].includes(i.status));
    if (filter === "all") return all;
    return all.filter((i: any) => i.status === filter);
  }, [x, filter]);
  if (!x) return <><ErrorBox error={d.error} /><Loading /></>;
  const r = x.run, s = r.stats ?? {}, by = s.by_status ?? {};
  const run = async (fn: () => Promise<any>, ok: (v: any) => string) => {
    try { const v = await fn(); notify({ tone: "success", title: ok(v) }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const draft = r.status === "DRAFT";
  const gap = Number(s.statement_receipts ?? 0) - Number(s.system_receipts ?? 0);
  return <>
    <div className="toolbar" style={{ flexWrap: "wrap" }}>
      <button className="ghost" onClick={onBack}>← All reconciliations</button>
      <h3 style={{ margin: 0, marginRight: "auto" }}>{r.run_no} · {r.channel === "MPESA" ? "M-Pesa" : "Bank"} {r.bank_account ?? ""} · {r.period_from} → {r.period_to}
        <span className={`badge ${r.status === "APPROVED" ? "ok" : "warn"}`} style={{ marginLeft: 8 }}>{r.status === "DRAFT" ? "to sign off" : r.status.toLowerCase()}</span></h3>
      <button className="ghost" onClick={() => download(`/cis/recon/runs/${id}/export`)}><Icon name="download" size={15} /> Excel</button>
      {draft && can("bank_recon", "add") && <button className="secondary" onClick={() => run(() => post(`/cis/recon/runs/${id}/rematch`), (v) => `Matched again: ${v.differences} difference(s)`)}>Match again</button>}
      {draft && can("bank_recon", "approve") && r.uploaded_by?.toLowerCase() !== me?.username?.toLowerCase() &&
        <button onClick={() => run(() => post(`/cis/recon/runs/${id}/approve`), (v) => `Signed off · ${v.breaks} break(s) opened for follow-up`)}>Sign off</button>}
      {draft && can("bank_recon", "approve") && <button className="ghost" onClick={() => run(() => post(`/cis/recon/runs/${id}/cancel`, { note: "cancelled" }), () => "Cancelled")}>Cancel</button>}
    </div>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Customer money on the statement" value={kes(s.statement_receipts ?? 0)} hint={`${n0((by.MATCHED?.n ?? 0) + (by.AMOUNT_DIFF?.n ?? 0) + (by.PROBABLE?.n ?? 0) + (by.STATEMENT_ONLY?.n ?? 0))} credit line(s)`} />
      <Stat label="Receipts in the system" value={kes(s.system_receipts ?? 0)} hint={`difference ${kes(gap)}`} tone={Math.abs(gap) < 1 ? "ok" : "warn"} />
      <Stat label="On statement, not in system" value={n0(by.STATEMENT_ONLY?.n ?? 0)} hint={kes(by.STATEMENT_ONLY?.amount ?? 0)} tone={by.STATEMENT_ONLY?.n ? "bad" : "ok"} />
      <Stat label="In system, not on statement" value={n0(by.SYSTEM_ONLY?.n ?? 0)} hint={kes(by.SYSTEM_ONLY?.amount ?? 0)} tone={by.SYSTEM_ONLY?.n ? "bad" : "ok"} />
    </div>
    <p className="small-note">Read as <b>{r.format?.replace(/_/g, " ").toLowerCase()}</b> from {r.file_name} · uploaded by {r.uploaded_by} {dateTime(r.created_at)}
      {r.approved_by && <> · signed off by {r.approved_by} {dateTime(r.approved_at)}</>}
      {r.opening_balance != null && <> · statement balance {n2(r.opening_balance)} → {n2(r.closing_balance)}</>}</p>
    <Tabs value={filter} onChange={setFilter} tabs={[["diff", `Differences (${s.differences ?? 0})`], ["STATEMENT_ONLY", `Not in system (${by.STATEMENT_ONLY?.n ?? 0})`],
      ["SYSTEM_ONLY", `Not on statement (${by.SYSTEM_ONLY?.n ?? 0})`], ["AMOUNT_DIFF", `Amount differs (${by.AMOUNT_DIFF?.n ?? 0})`], ["PROBABLE", `Probable (${by.PROBABLE?.n ?? 0})`],
      ["MATCHED", `Matched (${by.MATCHED?.n ?? 0})`], ["EXCLUDED", `Excluded (${by.EXCLUDED?.n ?? 0})`]]} />
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="coll-tbl">
      <thead><tr><th>Result</th><th>Date</th><th>Statement ref</th><th>Details / payer</th><th>Account</th><th className="r">Statement</th><th>Receipt(s)</th><th className="r">System</th><th>How / note</th></tr></thead>
      <tbody>{!items.length ? <tr><td colSpan={9} className="muted">{filter === "diff" ? "No differences: the statement and the receipts agree." : "Nothing here."}</td></tr> :
        items.slice(0, 1500).map((i: any) => <tr key={i.id}>
          <td style={{ minWidth: 150 }}><span className={`badge ${ST_TONE[i.status]}`} style={{ whiteSpace: "nowrap" }}>{ST_LABEL[i.status]}</span>{i.action && <div className="small-note">{i.action.toLowerCase()} · {i.resolved_by}</div>}
            <div className="btn-row" style={{ marginTop: 4 }}>{draft && !i.action && <>
            {i.status === "STATEMENT_ONLY" && Number(i.amount) > 0 && can("bank_recon", "edit") && <button className="ghost small" onClick={() => setAct({ item: i, action: "POST" })}>post receipt</button>}
            {i.status === "PROBABLE" && <button className="ghost small" onClick={() => run(() => post(`/cis/recon/items/${i.id}/resolve`, { action: "CONFIRM" }), () => "Confirmed")}>confirm</button>}
            {["STATEMENT_ONLY", "SYSTEM_ONLY", "AMOUNT_DIFF", "PROBABLE", "DUPLICATE"].includes(i.status) && <button className="ghost small" onClick={() => setAct({ item: i, action: "EXPLAIN" })}>explain</button>}
          </>}</div></td>
          <td>{i.txn_date}</td><td className="mono">{i.side === "STATEMENT" ? i.txn_ref : <span className="muted">—</span>}</td>
          <td className="small-note" style={{ maxWidth: 340, minWidth: 220, whiteSpace: "normal" }}>{i.details}{i.payer ? <div>{i.payer}</div> : null}</td>
          <td>{(i.acc_no || i.acc_hint) ? <Link to={`/cis/accounts/${i.acc_no || i.acc_hint}`}>{i.acc_no || i.acc_hint}</Link> : "–"}</td>
          <td className="r">{i.side === "STATEMENT" ? n2(i.amount) : ""}</td>
          <td className="mono small-note">{(i.receipt_refs ?? []).join(", ")}{i.origin ? <div><span className={`badge ${i.origin === "SYSTEM" ? "ok" : ""}`}>{i.origin === "FILE" ? "uploaded" : i.origin === "TILL" ? "cash banked" : "system"}</span></div> : null}</td>
          <td className="r">{i.receipt_amount != null ? n2(i.receipt_amount) : ""}</td>
          <td className="small-note" style={{ whiteSpace: "normal", minWidth: 160 }}>{i.how}{i.note ? <div><i>{i.note}</i></div> : null}</td>
          </tr>)}</tbody>
    </table></div>{items.length > 1500 && <div className="small-note" style={{ padding: 10 }}>First 1,500 shown — the Excel export has every line.</div>}</div>
    {act && <ActForm {...act} onClose={() => setAct(null)} onDone={() => { setAct(null); d.reload(); }} />}
  </>;
}

function ActForm({ item, action, onClose, onDone }: { item: any; action: string; onClose: () => void; onDone: () => void }) {
  const notify = useNotify();
  const [note, setNote] = useState("");
  const [acc, setAcc] = useState(item.acc_hint ?? "");
  const [who, setWho] = useState<any>(null);
  const look = async (a: string) => { try { setWho(await get(`/cis/customers/${a}`)); } catch { setWho(null); } };
  const go = async () => {
    try {
      const r = await post(`/cis/recon/items/${item.id}/resolve`, { action, note, acc_no: acc });
      notify({ tone: "success", title: action === "POST" ? (r.status === "POSTED" ? `Receipt ${r.receipt_no} posted` : `Sent to suspense (${r.exception_no ?? "no account"})`) : "Explanation saved" });
      onDone();
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  return <Modal title={action === "POST" ? "Post the statement line as a receipt" : "Explain the difference"} onClose={onClose}>
    <p className="small-note">{item.txn_date} · {item.txn_ref ?? (item.receipt_refs ?? []).join(", ")} · <b>{kes(item.amount)}</b><br />{item.details}</p>
    {action === "POST" && <>
      <label className="f">Water account<input value={acc} onChange={(e) => setAcc(e.target.value)} onBlur={(e) => e.target.value && look(e.target.value)} /></label>
      {who && <div className="callout info">{who.account?.name} · {who.account?.status} · balance {kes(who.balance?.balance ?? 0)}</div>}
      <p className="small-note">Posted through the Payments Hub like any payment: receipted, SMSed and hash-chained. Without a valid account it goes to suspense.</p>
    </>}
    <label className="f">Note{action === "EXPLAIN" ? "" : " (optional)"}<input value={note} onChange={(e) => setNote(e.target.value)} placeholder={action === "EXPLAIN" ? "e.g. reversed by Safaricom on 4 Oct; refund ticket TK2026-00101" : ""} /></label>
    <div className="btn-row" style={{ justifyContent: "flex-end" }}><button className="secondary" onClick={onClose}>Cancel</button>
      <button disabled={action === "EXPLAIN" ? note.trim().length < 5 : !acc.trim()} onClick={go}>{action === "POST" ? "Post receipt" : "Save"}</button></div>
  </Modal>;
}
