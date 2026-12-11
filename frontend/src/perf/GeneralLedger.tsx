/** v4.18: the general ledger module — overview, manual journals (maker-checker, accruals, recurring, attachments), account ledger,
 * trial balance, period close and year-end, chart of accounts and dimensions, the ERP ledger against Business Central, the
 * catalogue of events that post, and the ledger's change log. */
import { Fragment, ReactNode, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { RecordDocuments } from "../components/Documents";

const API = "/gl/erp";
const DIMS = ["scheme", "zone", "department", "fund", "project", "dim6", "dim7"] as const;
type Dim = typeof DIMS[number];
const KINDS: [string, string][] = [["GENERAL", "General"], ["ACCRUAL", "Accrual (reverses next month)"], ["RECURRING", "Recurring"],
  ["OPENING", "Opening balances"], ["YEAR_END", "Year-end close"]];
const STATUS_TONE: Record<string, string> = { DRAFT: "note", SUBMITTED: "warn", POSTED: "ok", REJECTED: "bad", CANCELLED: "" };
const LEVEL_TONE: Record<string, string> = { ok: "ok", warn: "warn", bad: "bad", info: "note" };
const thisFy = () => { const d = new Date(); return d.getMonth() >= 6 ? d.getFullYear() : d.getFullYear() - 1; };
const fyLabel = (fy: number) => `${fy}/${String(fy + 1).slice(2)}`;
const ym = (iso?: string | null) => (iso ?? "").slice(0, 7);
const today = () => new Date().toISOString().slice(0, 7);
const num = (v: any) => Number(v || 0);

function useMsg() {
  const notify = useNotify();
  return {
    ok: (title: string, text?: string) => notify({ tone: "success", title, text: text ?? "" }),
    err: (title: string, e: any) => notify({ tone: "error", title, text: e?.message ?? String(e) }),
  };
}

function Modal({ title, sub, onClose, children, wide = true }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  return <div className="modal-back" onClick={onClose}>
    <div className={`modal ${wide ? "wide" : ""}`} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
      <div className="modal-head">
        <div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="muted" style={{ fontSize: 13, marginTop: 4 }}>{sub}</div>}</div>
        <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
      </div>
      {children}
    </div>
  </div>;
}

export default function GeneralLedger() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra }, { replace: false });
  return (
    <>
      <PageHeader title="General ledger"
        sub={<>The ERP's own ledger, replacing Business Central. Billing, receipts and adjustments post automatically; manual journals are
          prepared, then approved by another person before they post. A posted line is never edited or deleted: it is reversed. A closed
          month takes nothing until finance reopens it.</>} />
      <Tabs tabs={[["overview", "Overview"], ["journals", "Journals"], ["recurring", "Recurring"], ["ledger", "Account ledger"],
        ["tb", "Trial balance"], ["close", "Period close & year-end"], ["chart", "Chart & dimensions"], ["bc", "vs Business Central"],
        ["events", "Event catalogue"], ["changes", "Change log"]]} value={tab} onChange={(t) => go(t)} />
      {tab === "overview" && <Overview go={go} />}
      {tab === "journals" && <Journals sp={sp} go={go} />}
      {tab === "recurring" && <Recurring go={go} />}
      {tab === "ledger" && <AccountLedger sp={sp} go={go} />}
      {tab === "tb" && <TrialBalance go={go} />}
      {tab === "close" && <Close go={go} />}
      {tab === "chart" && <Chart />}
      {tab === "bc" && <VersusBC go={go} />}
      {tab === "events" && <Events />}
      {tab === "changes" && <Changes />}
    </>);
}

// ------------------------------------------------------------------ links inside the app
function AppLink({ to, children }: { to?: string | null; children: ReactNode }) {
  if (!to) return <>{children}</>;
  return <Link to={to}>{children}</Link>;
}

// ------------------------------------------------------------------ overview (health)
function Overview({ go }: { go: (t: string, x?: Record<string, string>) => void }) {
  const d = useApi<any>(`${API}/health`, []);
  if (d.error) return <ErrorBox error={d.error} />;
  if (!d.data) return <Loading what="Checking the ledger" />;
  const s = d.data.summary ?? {};
  return <>
    <div className="grid g4" style={{ marginBottom: 14 }}>
      <Stat label="Needs action" value={n0(d.data.bad)} tone={d.data.bad ? "bad" : "ok"} hint="items that stop a month closing" />
      <Stat label="To look at" value={n0(d.data.warn)} tone={d.data.warn ? "warn" : "ok"} />
      <Stat label="Postings" value={n0(s.n)} hint={s.first ? `${month(s.first)} to ${month(s.last)}` : "nothing posted yet"} />
      <Stat label="Reversals" value={n0(s.reversals)} hint="replaced months and reversed journals" />
    </div>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l" style={{ width: 90 }}>State</th><th className="l">What</th><th /></tr></thead>
      <tbody>{d.data.items.map((i: any) => <tr key={i.key}>
        <td className="l"><span className={`badge ${LEVEL_TONE[i.level]}`}>{i.level === "bad" ? "action" : i.level}</span></td>
        <td className="l">{i.text}</td>
        <td>{i.link && (i.link.startsWith("/finance/ledger")
          ? <button className="ghost small" onClick={() => { const u = new URL(i.link, location.origin); go(u.searchParams.get("tab") ?? "overview", Object.fromEntries([...u.searchParams].filter(([k]) => k !== "tab"))); }}>Open</button>
          : <Link className="small" to={i.link}>Open</Link>)}</td></tr>)}</tbody>
    </table></div></div>
  </>;
}

// ------------------------------------------------------------------ accounts and dimensions used by the editors
function useChart() {
  return useApi<{ accounts: any[]; dimensions: any[]; settings: any }>(`${API}/accounts?posting_only=true`, []);
}

function AccountPick({ value, onChange, accounts, controls = false }: { value: string; onChange: (v: string) => void; accounts: any[]; controls?: boolean }) {
  const list = accounts.filter((a) => a.kind === "POSTING" && !a.blocked && (controls || a.direct_posting));
  const id = useMemo(() => "acc-" + Math.random().toString(36).slice(2), []);
  const a = accounts.find((x) => x.account_no === value);
  return <>
    <input list={id} value={value} onChange={(e) => onChange(e.target.value.split(" ")[0])} placeholder="account" style={{ width: 120 }} />
    <datalist id={id}>{list.map((x) => <option key={x.account_no} value={x.account_no}>{x.name}</option>)}</datalist>
    {a && <div className="muted" style={{ fontSize: 11.5, maxWidth: 220 }}>{a.name}{!a.direct_posting && " · control"}</div>}
  </>;
}

type Line = { account_no: string; debit: string; credit: string; memo: string } & Partial<Record<Dim, string>>;
const blank = (): Line => ({ account_no: "", debit: "", credit: "", memo: "" });

function LinesEditor({ lines, setLines, chart, controls }: { lines: Line[]; setLines: (l: Line[]) => void; chart: any; controls: boolean }) {
  const dims = (chart?.dimensions ?? []).filter((d: any) => d.active);
  const dr = lines.reduce((a, l) => a + num(l.debit), 0), cr = lines.reduce((a, l) => a + num(l.credit), 0);
  const set = (i: number, k: string, v: string) => setLines(lines.map((l, j) => (j === i ? { ...l, [k]: v } : l)));
  return <div className="tbl-wrap" style={{ maxHeight: "50vh" }}><table>
    <thead><tr><th>#</th><th className="l">Account</th><th>Debit</th><th>Credit</th>{dims.map((d: any) => <th key={d.code} className="l">{d.label}</th>)}
      <th className="l">Memo</th><th /></tr></thead>
    <tbody>{lines.map((l, i) => <tr key={i}>
      <td>{i + 1}</td>
      <td className="l"><AccountPick value={l.account_no} onChange={(v) => set(i, "account_no", v)} accounts={chart?.accounts ?? []} controls={controls} /></td>
      <td><input type="number" min={0} step="0.01" value={l.debit} style={{ width: 110 }} onChange={(e) => set(i, "debit", e.target.value)} /></td>
      <td><input type="number" min={0} step="0.01" value={l.credit} style={{ width: 110 }} onChange={(e) => set(i, "credit", e.target.value)} /></td>
      {dims.map((d: any) => <td key={d.code} className="l">
        {d.closed_list ? <select value={(l as any)[d.code] ?? ""} onChange={(e) => set(i, d.code, e.target.value)}>
          <option value="" />{d.values.filter((v: any) => v.active).map((v: any) => <option key={v.code} value={v.code}>{v.code}</option>)}</select>
          : <input value={(l as any)[d.code] ?? ""} style={{ width: 90 }} onChange={(e) => set(i, d.code, e.target.value)} />}</td>)}
      <td className="l"><input value={l.memo} onChange={(e) => set(i, "memo", e.target.value)} /></td>
      <td><button className="ghost small" aria-label="Remove line" onClick={() => setLines(lines.filter((_, j) => j !== i))}><Icon name="x" size={14} /></button></td>
    </tr>)}
      <tr className="total"><td /><td className="l"><button className="ghost small" onClick={() => setLines([...lines, blank()])}><Icon name="plus" size={14} /> Line</button></td>
        <td>{n2(dr)}</td><td>{n2(cr)}</td><td colSpan={dims.length + 2} className="l">
          {Math.abs(dr - cr) < 0.005 ? (dr > 0 ? <span className="badge ok">balanced</span> : null) : <span className="badge bad">difference {n2(dr - cr)}</span>}</td></tr>
    </tbody></table></div>;
}

const toLines = (ls: any[]): Line[] => ls.map((l) => ({ account_no: l.account_no, debit: num(l.debit) ? String(l.debit) : "", credit: num(l.credit) ? String(l.credit) : "",
  memo: l.memo ?? "", ...Object.fromEntries(DIMS.map((d) => [d, l[d] ?? ""])) }));

// ------------------------------------------------------------------ journals
function Journals({ sp, go }: { sp: URLSearchParams; go: (t: string, x?: Record<string, string>) => void }) {
  const { can } = useAuth();
  const [f, setF] = useState({ month: sp.get("month") ?? "", status: sp.get("status") ?? "", kind: "", q: "" });
  const d = useApi<{ journals: any[] }>(`${API}/journals?${qs(f)}`, [f.month, f.status, f.kind, f.q]);
  const [open, setOpen] = useState<number | null>(sp.get("j") ? Number(sp.get("j")) : null);
  const [edit, setEdit] = useState<any | null>(null);
  const rows = d.data?.journals ?? [];
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Month<input type="month" value={f.month} onChange={(e) => setF({ ...f, month: e.target.value })} /></label>
      <label className="f">Status<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">any</option>
        {["DRAFT", "SUBMITTED", "REJECTED", "POSTED", "CANCELLED"].map((s) => <option key={s} value={s}>{s.toLowerCase()}</option>)}</select></label>
      <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="">any</option>
        {KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f" style={{ flex: 1 }}>Search<input value={f.q} placeholder="number, description, reference" onChange={(e) => setF({ ...f, q: e.target.value })} /></label>
      {can("gl", "add") && <button style={{ alignSelf: "end" }} onClick={() => setEdit({})}><Icon name="plus" size={14} /> New journal</button>}
    </div></div>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Journal</th><th className="l">Month</th><th className="l">Kind</th><th className="l">Description</th><th>Amount</th>
        <th className="l">Status</th><th className="l">Prepared</th><th className="l">Approved</th><th /></tr></thead>
      <tbody>{rows.length === 0 && <tr><td colSpan={9} className="l muted">No journals match.</td></tr>}
        {rows.map((j) => <tr key={j.id} className="click" onClick={() => setOpen(j.id)}>
          <td className="l b">{j.no}</td><td className="l">{month(j.period)}</td>
          <td className="l">{KINDS.find(([k]) => k === j.kind)?.[1] ?? j.kind}</td>
          <td className="l">{j.description}{j.files > 0 && <span className="muted"> · {j.files} file(s)</span>}</td>
          <td>{n2(j.total)}</td>
          <td className="l"><span className={`badge ${STATUS_TONE[j.status]}`}>{j.status.toLowerCase()}</span>
            {j.posting_status === "REVERSED" && <span className="badge warn" style={{ marginLeft: 4 }}>reversed</span>}</td>
          <td className="l muted" style={{ fontSize: 12 }}>{j.created_by} · {dateTime(j.created_at)}</td>
          <td className="l muted" style={{ fontSize: 12 }}>{j.approved_by ? `${j.approved_by} · ${dateTime(j.approved_at)}` : ""}</td>
          <td><Icon name="chevron" size={14} /></td></tr>)}</tbody>
    </table></div></div>}
    {open !== null && <JournalView id={open} onClose={() => setOpen(null)} onEdit={(j) => { setOpen(null); setEdit(j); }} onChanged={d.reload} go={go} />}
    {edit && <JournalEdit j={edit} onClose={() => setEdit(null)} onSaved={(id) => { setEdit(null); d.reload(); setOpen(id); }} />}
  </>;
}

function JournalEdit({ j, onClose, onSaved }: { j: any; onClose: () => void; onSaved: (id: number) => void }) {
  const chart = useChart();
  const msg = useMsg();
  const [h, setH] = useState({ kind: j.kind ?? "GENERAL", period: ym(j.period) || today(), posting_date: j.posting_date ?? "",
    description: j.description ?? "", reference: j.reference ?? "" });
  const [lines, setLines] = useState<Line[]>(j.lines ? toLines(j.lines) : [blank(), blank()]);
  const [busy, setBusy] = useState(false);
  const save = async (submit: boolean) => {
    setBusy(true);
    try {
      const body = { ...h, posting_date: h.posting_date || null, lines, submit };
      const r = j.id ? await put(`${API}/journals/${j.id}`, body) : await post(`${API}/journals`, body);
      msg.ok(submit ? "Submitted for approval" : "Saved as draft", r.no); onSaved(r.id);
    } catch (e) { msg.err("Not saved", e); } finally { setBusy(false); }
  };
  const controls = h.kind === "OPENING" || h.kind === "YEAR_END";
  return <Modal title={j.id ? `Edit ${j.no}` : "New journal"} onClose={onClose}
    sub="Lines must balance. Control accounts (receivables, collections, deposits, suspense) take postings only from their source module, except for opening balances and the year-end close.">
    <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0,1fr))", gap: 10, margin: "12px 0" }}>
      <label className="f">Kind<select value={h.kind} onChange={(e) => setH({ ...h, kind: e.target.value })}>
        {KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f">Month<input type="month" value={h.period} onChange={(e) => setH({ ...h, period: e.target.value, posting_date: "" })} /></label>
      <label className="f">Posting date<input type="date" value={h.posting_date} onChange={(e) => setH({ ...h, posting_date: e.target.value })} /></label>
      <label className="f">Reference<input value={h.reference} onChange={(e) => setH({ ...h, reference: e.target.value })} /></label>
      <label className="f" style={{ gridColumn: "1 / -1" }}>Description<input value={h.description} onChange={(e) => setH({ ...h, description: e.target.value })} /></label>
    </div>
    {h.kind === "ACCRUAL" && <div className="card info" style={{ marginBottom: 10 }}>An accrual posts to its month and is reversed automatically on the first day of the next month.</div>}
    <ErrorBox error={chart.error} />
    {!chart.data ? <Loading /> : <LinesEditor lines={lines} setLines={setLines} chart={chart.data} controls={controls} />}
    <div className="modal-actions">
      <span className="muted" style={{ flex: 1, fontSize: 12.5 }}>Posting date defaults to the last day of the month. Attach the support after saving.</span>
      <button className="secondary" disabled={busy} onClick={() => save(false)}>Save draft</button>
      <button disabled={busy} onClick={() => save(true)}>Save and submit</button>
    </div>
  </Modal>;
}

function JournalView({ id, onClose, onEdit, onChanged, go }: { id: number; onClose: () => void; onEdit: (j: any) => void; onChanged: () => void;
  go: (t: string, x?: Record<string, string>) => void }) {
  const { can, me: who } = useAuth();
  const msg = useMsg();
  const d = useApi<any>(`${API}/journals/${id}`, [id]);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const act = async (path: string, body: object, title: string) => {
    setBusy(true);
    try { const r = await post(`${API}/journals/${id}/${path}`, body); msg.ok(title, r.message ?? r.no); setWhy(""); d.reload(); onChanged(); }
    catch (e) { msg.err(`${title}: not done`, e); } finally { setBusy(false); }
  };
  if (!d.data) return <Modal title="Journal" onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const j = d.data;
  const me = (who?.username ?? "").toLowerCase();
  const mine = !!me && [j.created_by, j.submitted_by].some((x: string) => !!x && x.toLowerCase() === me);
  const dims = DIMS.filter((k) => j.lines.some((l: any) => l[k]));
  return <Modal title={<>{j.no} <span className={`badge ${STATUS_TONE[j.status]}`} style={{ marginLeft: 8 }}>{j.status.toLowerCase()}</span></>}
    sub={<>{KINDS.find(([k]) => k === j.kind)?.[1]} · {month(j.period)} · posting date {j.posting_date}{j.reference && <> · ref {j.reference}</>}</>} onClose={onClose}>
    <p style={{ margin: "10px 0" }}><b>{j.description}</b></p>
    {j.status === "REJECTED" && <div className="card warn">Sent back by {j.rejected_by}: {j.reject_reason}</div>}
    {j.approvals?.length > 0 && <div className="card info">Approved so far: {j.approvals.map((a: any) => `level ${a.level} by ${a.by_user}`).join(", ")} (needs {j.levels}).</div>}
    <div className="tbl-wrap"><table>
      <thead><tr><th>#</th><th className="l">Account</th><th>Debit</th><th>Credit</th>{dims.map((k) => <th key={k} className="l">{k}</th>)}<th className="l">Memo</th></tr></thead>
      <tbody>{j.lines.map((l: any) => <tr key={l.line}><td>{l.line}</td>
        <td className="l"><a href="#" onClick={(e) => { e.preventDefault(); onClose(); go("ledger", { account: l.account_no, from: ym(j.period), to: ym(j.period) }); }}>{l.account_no}</a>
          <span className="muted"> {l.account_name}</span></td>
        <td>{num(l.debit) ? n2(l.debit) : ""}</td><td>{num(l.credit) ? n2(l.credit) : ""}</td>
        {dims.map((k) => <td key={k} className="l">{l[k] ?? ""}</td>)}<td className="l muted">{l.memo ?? ""}</td></tr>)}
        <tr className="total"><td /><td className="l">Total</td><td>{n2(j.total)}</td><td>{n2(j.total)}</td><td colSpan={dims.length + 1} /></tr></tbody></table></div>

    <RecordDocuments kind="GL_JOURNAL" refNo={String(id)} defaultType="JOURNAL_SUPPORT" title="Support" compact
      readOnly={j.status === "CANCELLED" || !can("gl", "add")} uploadUrl={`${API}/files/journal/${id}`} onChange={onChanged} />
    {j.posting && <p style={{ marginTop: 12 }}>Posted as posting #{j.posting.id} ({j.posting.status.toLowerCase()}) by {j.approved_by}, {dateTime(j.approved_at)}.
      {j.reversal_posting_id && <> Its automatic reversal on the first day of the next month is posting #{j.reversal_posting_id}.</>}</p>}

    {j.history?.length > 0 && <details style={{ marginTop: 10 }}><summary>History ({j.history.length})</summary>
      <ul>{j.history.map((h: any) => <li key={h.id} className="muted" style={{ fontSize: 12.5 }}>{dateTime(h.at)} · {h.by_user} · {h.action.toLowerCase().replace(/_/g, " ")}
        {h.detail?.reason && <> · {h.detail.reason}</>}</li>)}</ul></details>}

    <div className="modal-actions" style={{ flexWrap: "wrap" }}>
      {["DRAFT", "REJECTED", "SUBMITTED"].includes(j.status) && j.status !== "SUBMITTED" && can("gl", "add") &&
        <><button className="secondary" disabled={busy} onClick={() => onEdit(j)}>Edit</button>
          <button disabled={busy} onClick={() => act("submit", {}, "Submitted")}>Submit for approval</button></>}
      {["DRAFT", "REJECTED", "SUBMITTED"].includes(j.status) && can("gl", "add") &&
        <button className="ghost" disabled={busy} onClick={() => act("cancel", { reason: why }, "Cancelled")}>Cancel journal</button>}
      {(j.status === "SUBMITTED" || j.status === "POSTED") && can("gl", "approve") &&
        <input placeholder={j.status === "SUBMITTED" ? "Note, or the reason when sending back" : "Reason for reversing"} value={why}
          onChange={(e) => setWhy(e.target.value)} style={{ flex: 1, minWidth: 220 }} />}
      {j.status === "SUBMITTED" && can("gl", "approve") && <>
        <button className="secondary" disabled={busy || !why.trim() || mine} title={mine ? "You prepared or submitted it" : ""} onClick={() => act("reject", { reason: why }, "Sent back")}>Send back</button>
        <button disabled={busy || mine} title={mine ? "You prepared or submitted it: another person must approve" : ""} onClick={() => act("approve", { note: why }, "Approved")}>Approve and post</button></>}
      {j.status === "POSTED" && j.posting?.status === "POSTED" && can("gl", "approve") &&
        <button className="secondary" disabled={busy || !why.trim()} onClick={() => act("reverse", { reason: why }, "Reversed")}>Reverse journal</button>}
    </div>
  </Modal>;
}

// ------------------------------------------------------------------ recurring journals
function Recurring({ go }: { go: (t: string, x?: Record<string, string>) => void }) {
  const { can } = useAuth();
  const msg = useMsg();
  const d = useApi<{ templates: any[] }>(`${API}/recurring`, []);
  const [edit, setEdit] = useState<any | null>(null);
  const generate = async (id?: number) => {
    try { const r = await post(`${API}/recurring/generate`, { id }); msg.ok(`${r.made.length} draft journal(s) made`, r.made.map((m: any) => m.no).join(", ")); d.reload(); }
    catch (e) { msg.err("Not made", e); }
  };
  const due = (d.data?.templates ?? []).reduce((a, t) => a + t.due.length, 0);
  return <>
    <div className="card info" style={{ display: "flex", gap: 12, alignItems: "center" }}>
      <span style={{ flex: 1 }}>A recurring journal (rent, insurance, standing charges) makes a draft each month from its first to its last month. Each draft is
        submitted and approved like any journal, so nothing posts without a second person.</span>
      {can("gl", "add") && <><button className="secondary" disabled={!due} onClick={() => generate()}>Make {due} due draft(s)</button>
        <button onClick={() => setEdit({})}><Icon name="plus" size={14} /> New recurring journal</button></>}
    </div>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Name</th><th className="l">Description</th><th className="l">From</th><th className="l">To</th><th>Amount</th>
        <th className="l">Last made</th><th className="l">Due</th><th /></tr></thead>
      <tbody>{d.data.templates.length === 0 && <tr><td colSpan={8} className="l muted">No recurring journal yet.</td></tr>}
        {d.data.templates.map((t) => <tr key={t.id}>
          <td className="l b">{t.name}{!t.active && <span className="badge" style={{ marginLeft: 6 }}>off</span>}</td><td className="l">{t.description}</td>
          <td className="l">{month(t.start_period)}</td><td className="l">{t.end_period ? month(t.end_period) : "open"}</td>
          <td>{n2(t.lines.reduce((a: number, l: any) => a + num(l.debit), 0))}</td>
          <td className="l">{t.last_period ? month(t.last_period) : "–"}</td>
          <td className="l">{t.due.length ? <span className="badge warn">{t.due.length} month(s)</span> : <span className="badge ok">none</span>}</td>
          <td style={{ whiteSpace: "nowrap" }}>{can("gl", "add") && <>
            {t.due.length > 0 && <button className="ghost small" onClick={() => generate(t.id)}>Make drafts</button>}
            <button className="ghost small" onClick={() => setEdit(t)}>Edit</button></>}
            <button className="ghost small" onClick={() => go("journals", { q: t.name })}>Journals</button></td></tr>)}</tbody>
    </table></div></div>}
    {edit && <RecurringEdit t={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); d.reload(); }} />}
  </>;
}

function RecurringEdit({ t, onClose, onSaved }: { t: any; onClose: () => void; onSaved: () => void }) {
  const chart = useChart();
  const msg = useMsg();
  const [h, setH] = useState({ name: t.name ?? "", description: t.description ?? "", start_period: ym(t.start_period) || today(),
    end_period: ym(t.end_period), active: t.active ?? true });
  const [lines, setLines] = useState<Line[]>(t.lines ? toLines(t.lines) : [blank(), blank()]);
  const save = async () => {
    try { const body = { ...h, end_period: h.end_period || null, lines };
      if (t.id) await put(`${API}/recurring/${t.id}`, body); else await post(`${API}/recurring`, body);
      msg.ok("Recurring journal saved", h.name); onSaved(); } catch (e) { msg.err("Not saved", e); }
  };
  return <Modal title={t.id ? `Edit ${t.name}` : "New recurring journal"} onClose={onClose}>
    <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0,1fr))", gap: 10, margin: "12px 0" }}>
      <label className="f">Name<input value={h.name} onChange={(e) => setH({ ...h, name: e.target.value })} /></label>
      <label className="f">First month<input type="month" value={h.start_period} onChange={(e) => setH({ ...h, start_period: e.target.value })} /></label>
      <label className="f">Last month (empty = open)<input type="month" value={h.end_period} onChange={(e) => setH({ ...h, end_period: e.target.value })} /></label>
      <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={h.active} onChange={(e) => setH({ ...h, active: e.target.checked })} /> active</label>
      <label className="f" style={{ gridColumn: "1 / -1" }}>Description (the month is added to each draft)<input value={h.description} onChange={(e) => setH({ ...h, description: e.target.value })} /></label>
    </div>
    {!chart.data ? <Loading /> : <LinesEditor lines={lines} setLines={setLines} chart={chart.data} controls={false} />}
    <div className="modal-actions"><button className="secondary" onClick={onClose}>Cancel</button><button onClick={save}>Save</button></div>
  </Modal>;
}

// ------------------------------------------------------------------ account ledger
function AccountLedger({ sp, go }: { sp: URLSearchParams; go: (t: string, x?: Record<string, string>) => void }) {
  const chart = useApi<{ accounts: any[]; dimensions: any[] }>(`${API}/accounts?posting_only=true`, []);
  const fy = thisFy();
  const [acc, setAcc] = useState(sp.get("account") ?? "");
  const [from, setFrom] = useState(sp.get("from") ?? `${fy}-07`);
  const [to, setTo] = useState(sp.get("to") ?? today());
  const [dims, setDims] = useState<Record<string, string>>({});
  const d = useApi<any>(acc ? `${API}/ledger/${encodeURIComponent(acc)}?${qs({ date_from: from, date_to: to, ...dims })}` : null, [acc, from, to, JSON.stringify(dims)]);
  const [pid, setPid] = useState<number | null>(null);
  const active = (chart.data?.dimensions ?? []).filter((x: any) => x.active);
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Account{chart.data ? <AccountPick value={acc} onChange={setAcc} accounts={chart.data.accounts} controls /> : <input disabled />}</label>
      <label className="f">From<input type="month" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
      <label className="f">To<input type="month" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      {active.map((x: any) => <label key={x.code} className="f">{x.label}<input value={dims[x.code] ?? ""} style={{ width: 100 }}
        onChange={(e) => setDims({ ...dims, [x.code]: e.target.value })} /></label>)}
    </div></div>
    {!acc ? <div className="card muted">Choose an account to see every line posted to it, with the running balance and the document behind each line.</div> : <>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <>
        <div className="grid g4" style={{ marginBottom: 14 }}>
          <Stat label={`Opening, ${month(d.data.from)}`} value={n2(d.data.opening)} />
          <Stat label="Debits" value={n2(d.data.debit)} hint={`${n0(d.data.count)} line(s)`} />
          <Stat label="Credits" value={n2(d.data.credit)} />
          <Stat label={`Closing, ${month(d.data.to)}`} value={n2(d.data.closing)} hint={`${d.data.account.name} (${d.data.account.class.toLowerCase()})`} />
        </div>
        {d.data.truncated && <div className="card warn">Showing the first {n0(d.data.rows.length)} lines: narrow the months to see the rest.</div>}
        <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: "62vh" }}><table>
          <thead><tr><th className="l">Date</th><th className="l">Document</th><th className="l">Description</th><th className="l">Dimensions</th>
            <th>Debit</th><th>Credit</th><th>Balance</th></tr></thead>
          <tbody>{d.data.rows.length === 0 && <tr><td colSpan={7} className="l muted">Nothing posted in these months.</td></tr>}
            {d.data.rows.map((r: any) => <tr key={`${r.posting_id}-${r.line}`} className="click" onClick={() => setPid(r.posting_id)}>
              <td className="l">{r.posting_date}</td>
              <td className="l">{r.link.label}{r.kind === "REVERSAL" && <span className="badge warn" style={{ marginLeft: 4 }}>reversal</span>}</td>
              <td className="l">{r.description}{r.memo && <span className="muted"> · {r.memo}</span>}</td>
              <td className="l muted" style={{ fontSize: 12 }}>{[r.scheme, r.zone, r.department, r.fund, r.project, r.dim6, r.dim7, r.bill_type].filter(Boolean).join(" · ")}</td>
              <td>{num(r.debit) ? n2(r.debit) : ""}</td><td>{num(r.credit) ? n2(r.credit) : ""}</td><td className="b">{n2(r.balance)}</td></tr>)}</tbody>
        </table></div></div>
      </>}
    </>}
    {pid !== null && <PostingView id={pid} onClose={() => setPid(null)} go={go} />}
  </>;
}

/** A posting with its lines; for billing, receipts and adjustments a line opens the bills, receipts or notes behind it. */
function PostingView({ id, onClose, go }: { id: number; onClose: () => void; go: (t: string, x?: Record<string, string>) => void }) {
  const d = useApi<any>(`${API}/posting/${id}`, [id]);
  const [line, setLine] = useState<any | null>(null);
  const nav = useNavigate();
  const p = d.data;
  const src = p && ["billing", "receipts", "adjustments"].includes(p.source) ? p.source : null;
  const det = useApi<any>(line && src ? `${API}/source/${src}/${p.source_id}?${qs({ bill_type: line.bill_type, scheme: line.scheme, zone: line.zone })}` : null,
    [line?.line]);
  return <Modal title={p ? `Posting #${p.id}` : "Posting"} onClose={onClose}
    sub={p && <>{p.link.label} · {p.event_type.toLowerCase().replace(/_/g, " ")} · version {p.version} · {p.kind.toLowerCase()} · {p.status.toLowerCase()} · by {p.created_by}, {dateTime(p.created_at)}</>}>
    <ErrorBox error={d.error} />
    {!p ? <Loading /> : <>
      <p style={{ margin: "8px 0" }}>{p.description}{p.reason && <span className="muted"> · {p.reason}</span>}</p>
      {p.reversed_by && <div className="card warn">Reversed by posting #{p.reversed_by.id} ({p.reversed_by.created_by}, {dateTime(p.reversed_by.created_at)}): {p.reversed_by.reason}</div>}
      {p.link.path && p.source === "journal" && <p><a href="#" onClick={(e) => { e.preventDefault(); onClose(); const u = new URL(p.link.path, location.origin);
        go("journals", { j: u.searchParams.get("j") ?? "" }); }}>Open {p.link.label}</a></p>}
      <div className="tbl-wrap" style={{ maxHeight: "40vh" }}><table>
        <thead><tr><th>#</th><th className="l">Account</th><th>Debit</th><th>Credit</th><th className="l">Scheme</th><th className="l">Zone</th>
          <th className="l">Department</th><th className="l">Bill type</th><th className="l">Other</th></tr></thead>
        <tbody>{p.lines.map((l: any) => <tr key={l.line} className={src ? "click" : ""} onClick={() => src && setLine(l)}
          style={line?.line === l.line ? { background: "var(--accent-soft)" } : undefined}>
          <td>{l.line}</td><td className="l">{l.account_no} <span className="muted">{l.account_name}</span></td>
          <td>{num(l.debit) ? n2(l.debit) : ""}</td><td>{num(l.credit) ? n2(l.credit) : ""}</td>
          <td className="l">{l.scheme ?? ""}</td><td className="l">{l.zone ?? ""}</td><td className="l">{l.department ?? ""}</td><td className="l">{l.bill_type ?? ""}</td>
          <td className="l muted">{[l.fund, l.project, l.dim6, l.dim7, l.memo].filter(Boolean).join(" · ")}</td></tr>)}</tbody></table></div>
      {src && !line && <p className="muted" style={{ fontSize: 12.5 }}>Click a line to see the {src === "billing" ? "bills" : src} behind it.</p>}
      {line && <>
        <h3 style={{ marginTop: 14 }}>{src === "billing" ? "Bills" : src === "receipts" ? "Receipts" : "Adjustments"} behind line {line.line}
          <span className="muted" style={{ fontWeight: 400, fontSize: 13 }}> · {[line.bill_type, line.scheme, line.zone].filter(Boolean).join(" · ")}</span></h3>
        <ErrorBox error={det.error} />
        {!det.data ? <Loading /> : <>
          <p className="muted" style={{ fontSize: 12.5 }}>{n0(det.data.count)} document(s), total {n2(det.data.total)}{det.data.truncated && ` (the ${n0(det.data.rows.length)} largest shown)`}.</p>
          <div className="tbl-wrap" style={{ maxHeight: "35vh" }}><table>
            <thead><tr><th className="l">Document</th><th className="l">Date</th><th className="l">Account</th><th className="l">Name</th><th className="l">Category</th><th>Amount</th></tr></thead>
            <tbody>{det.data.rows.map((r: any, i: number) => <tr key={i}>
              <td className="l">{r.ref}</td><td className="l">{(r.at ?? "").slice(0, 10)}</td>
              <td className="l"><a href="#" onClick={(e) => { e.preventDefault(); nav(`/cis/accounts/${encodeURIComponent(r.acc_no)}`); }}>{r.acc_no}</a></td>
              <td className="l">{r.name}</td><td className="l muted">{r.category}</td><td>{n2(r.amount)}</td></tr>)}</tbody></table></div>
        </>}
      </>}
    </>}
  </Modal>;
}

// ------------------------------------------------------------------ trial balance
function TrialBalance({ go }: { go: (t: string, x?: Record<string, string>) => void }) {
  const fy = thisFy();
  const [from, setFrom] = useState(`${fy}-07`);
  const [to, setTo] = useState(today());
  const [by, setBy] = useState("");
  const [zero, setZero] = useState(false);
  const d = useApi<any>(`${API}/trial-balance?${qs({ date_from: from, date_to: to, by, zero })}`, [from, to, by, zero]);
  const t = d.data;
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">From<input type="month" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
      <label className="f">To<input type="month" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      <label className="f">Split by<select value={by} onChange={(e) => setBy(e.target.value)}><option value="">account only</option>
        {DIMS.map((k) => <option key={k} value={k}>{k}</option>)}</select></label>
      <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={zero} onChange={(e) => setZero(e.target.checked)} /> show zero rows</label>
    </div></div>
    <ErrorBox error={d.error} />
    {!t ? <Loading /> : <>
      <div className="grid g4" style={{ marginBottom: 14 }}>
        {(["ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE"] as const).filter((c) => t.by_class[c]).slice(0, 4).map((c) =>
          <Stat key={c} label={`${c.toLowerCase()} (closing)`} value={n0(t.by_class[c].closing)} />)}
      </div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: "65vh" }}><table>
        <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Class</th>{t.by && <th className="l">{t.by}</th>}
          <th>Opening</th><th>Debit</th><th>Credit</th><th>Closing</th></tr></thead>
        <tbody>{t.rows.length === 0 && <tr><td colSpan={8} className="l muted">Nothing posted up to {month(t.to)}.</td></tr>}
          {t.rows.map((r: any, i: number) => <tr key={i} className="click" onClick={() => go("ledger", { account: r.account_no, from: ym(t.from), to: ym(t.to) })}>
            <td className="l">{r.account_no}</td><td className="l">{r.name}{r.provisional && <span className="badge warn" style={{ marginLeft: 6 }}>provisional</span>}</td>
            <td className="l muted">{r.class.toLowerCase()}</td>{t.by && <td className="l">{r[t.by] ?? "–"}</td>}
            <td>{n2(r.opening)}</td><td>{n2(r.debit)}</td><td>{n2(r.credit)}</td><td className="b">{n2(r.closing)}</td></tr>)}
          <tr className="total"><td className="l" colSpan={t.by ? 4 : 3}>Total {t.balanced ? <span className="badge ok">balanced</span> : <span className="badge bad">out of balance</span>}</td>
            <td>{n2(t.totals.opening)}</td><td>{n2(t.totals.debit)}</td><td>{n2(t.totals.credit)}</td><td>{n2(t.totals.closing)}</td></tr></tbody>
      </table></div></div>
    </>}
  </>;
}

// ------------------------------------------------------------------ period close and the year
function Close({ go }: { go: (t: string, x?: Record<string, string>) => void }) {
  const { can } = useAuth();
  const msg = useMsg();
  const [fy, setFy] = useState(thisFy());
  const y = useApi<any>(`${API}/year/${fy}`, [fy]);
  const [m, setM] = useState<string | null>(null);
  const prep = async (what: "opening" | "year-end") => {
    try { const r = await post(`${API}/prepare/${what}/${fy}`); msg.ok(`${r.no} prepared`, "Check it, submit it, and ask another person to approve it.");
      y.reload(); go("journals", { j: String(r.id) }); } catch (e) { msg.err("Not prepared", e); }
  };
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Financial year<select value={fy} onChange={(e) => setFy(Number(e.target.value))}>
        {[thisFy() + 1, thisFy(), thisFy() - 1, thisFy() - 2].map((f) => <option key={f} value={f}>{fyLabel(f)}</option>)}</select></label>
      <span className="muted" style={{ flex: 1, fontSize: 12.5, alignSelf: "center" }}>Click a month to see its checklist. A month closes only when nothing
        blocks it (an approver can force it with a reason); reopening needs a reason. Close months in order.</span>
    </div></div>
    <ErrorBox error={y.error} />
    {!y.data ? <Loading /> : <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Month</th><th className="l">Status</th><th>Postings</th><th>Journals open</th><th className="l">Closed / reopened</th></tr></thead>
        <tbody>{y.data.months.map((r: any) => <tr key={r.month} className="click" onClick={() => setM(r.month)}
          style={m === r.month ? { background: "var(--accent-soft)" } : undefined}>
          <td className="l b">{month(r.period)}</td>
          <td className="l"><span className={`badge ${r.status === "CLOSED" ? "note" : "ok"}`}>{r.status.toLowerCase()}</span></td>
          <td>{n0(r.postings)}</td><td>{r.journals_open ? <span className="badge warn">{r.journals_open}</span> : "–"}</td>
          <td className="l muted" style={{ fontSize: 12 }}>{r.changed_by ? `${r.changed_by} · ${dateTime(r.changed_at)}${r.note ? ` · ${r.note}` : ""}` : ""}</td></tr>)}</tbody>
      </table></div></div>
      <div>
        {m ? <Checklist month={m} onChanged={y.reload} go={go} /> : <div className="card muted">Choose a month.</div>}
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Opening balances and year-end, {y.data.label}</h3>
          <ul style={{ paddingLeft: 18 }}>
            {y.data.opening_and_close.length === 0 && <li className="muted">No opening or year-end journal for this year yet.</li>}
            {y.data.opening_and_close.map((j: any) => <li key={j.id}><a href="#" onClick={(e) => { e.preventDefault(); go("journals", { j: String(j.id) }); }}>{j.no}</a>{" "}
              {j.kind === "OPENING" ? "opening balances" : "year-end close"} · {month(j.period)} · <span className={`badge ${STATUS_TONE[j.status]}`}>{j.status.toLowerCase()}</span> · {n2(j.total)}</li>)}
          </ul>
          <p className="muted" style={{ fontSize: 12.5 }}>
            Opening balances come from Business Central's balances at the start of the year ({n0(y.data.bc_opening_loaded)} account(s) loaded). Income and expense
            balances go to retained earnings ({y.data.settings.retained_earnings}); anything that does not balance goes to {y.data.settings.opening_difference} to investigate.
            The year-end close reverses every income and expense balance (by dimension) into retained earnings: {n0(y.data.pl_accounts_open)} account(s) hold
            {" "}{n2(y.data.pl_open)} for the year now.</p>
          {can("gl", "add") && <div className="filter-row">
            <button className="secondary" disabled={!y.data.bc_opening_loaded} onClick={() => prep("opening")}>Prepare opening balances</button>
            <button className="secondary" disabled={!y.data.pl_accounts_open} onClick={() => prep("year-end")}>Prepare year-end close</button></div>}
        </div>
      </div>
    </div>}
  </>;
}

function Checklist({ month: mk, onChanged, go }: { month: string; onChanged: () => void; go: (t: string, x?: Record<string, string>) => void }) {
  const { can } = useAuth();
  const msg = useMsg();
  const d = useApi<any>(`${API}/checklist/${mk}`, [mk]);
  const [note, setNote] = useState("");
  const set = async (status: string, force = false) => {
    try { await put(`${API}/periods/${mk}`, { status, note, force }); msg.ok(status === "CLOSED" ? "Month closed" : "Month reopened", mk); setNote(""); d.reload(); onChanged(); }
    catch (e) { msg.err("Not changed", e); }
  };
  if (!d.data) return <div className="card"><ErrorBox error={d.error} /><Loading /></div>;
  const c = d.data;
  return <div className="card">
    <h3 style={{ marginTop: 0 }}>{month(c.period)} <span className={`badge ${c.status === "CLOSED" ? "note" : "ok"}`}>{c.status.toLowerCase()}</span></h3>
    <table><tbody>{c.items.map((i: any) => <tr key={i.key}>
      <td className="l" style={{ width: 70 }}><span className={`badge ${LEVEL_TONE[i.level]}`}>{i.level === "bad" ? "blocks" : i.level}</span></td>
      <td className="l">{i.text}{i.link && <>{" "}{i.link.startsWith("/finance/ledger")
        ? <a href="#" onClick={(e) => { e.preventDefault(); const u = new URL(i.link, location.origin); go(u.searchParams.get("tab") ?? "overview", Object.fromEntries([...u.searchParams].filter(([k]) => k !== "tab"))); }}>open</a>
        : <Link to={i.link}>open</Link>}</>}</td></tr>)}</tbody></table>
    {can("gl", "approve") && <div className="filter-row" style={{ marginTop: 10 }}>
      <input placeholder={c.status === "CLOSED" ? "Reason for reopening" : "Note (needed to force a close)"} value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1 }} />
      {c.status === "CLOSED" ? <button className="secondary" disabled={!note.trim()} onClick={() => set("OPEN")}>Reopen month</button> : <>
        <button disabled={c.bad > 0} onClick={() => set("CLOSED")}>Close month</button>
        {c.bad > 0 && <button className="secondary" disabled={!note.trim()} onClick={() => set("CLOSED", true)}>Close anyway</button>}</>}
    </div>}
  </div>;
}

// ------------------------------------------------------------------ chart of accounts and dimensions
function Chart() {
  const { can } = useAuth();
  const msg = useMsg();
  const [q, setQ] = useState("");
  const d = useApi<{ accounts: any[]; dimensions: any[]; settings: any }>(`${API}/accounts?${qs({ q })}`, [q]);
  const [edit, setEdit] = useState<any | null>(null);
  const [show, setShow] = useState<"accounts" | "dims" | "settings">("accounts");
  const sync = async () => { try { const r = await post(`${API}/dimensions/sync`); msg.ok(`${r.added} value(s) added`); d.reload(); } catch (e) { msg.err("Not done", e); } };
  return <>
    <div className="card filters"><div className="filter-row">
      <div className="seg">{([["accounts", "Accounts"], ["dims", "Dimensions"], ["settings", "Year-end accounts"]] as const).map(([k, l]) =>
        <button key={k} className={show === k ? "" : "secondary"} onClick={() => setShow(k)}>{l}</button>)}</div>
      {show === "accounts" && <><label className="f" style={{ flex: 1 }}>Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="number or name" /></label>
        {can("gl", "edit") && <button style={{ alignSelf: "end" }} onClick={() => setEdit({ new: true, class: "EXPENSE", kind: "POSTING", direct_posting: true })}>
          <Icon name="plus" size={14} /> New account</button>}</>}
      {show === "dims" && can("gl", "edit") && <button className="secondary" onClick={sync}>Add the values already in use</button>}
    </div></div>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <>
      {show === "accounts" && <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: "68vh" }}><table>
        <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Class</th><th className="l">Kind</th><th className="l">Posting</th>
          <th className="l">Dimension rules</th><th>Lines</th><th className="l">From</th><th /></tr></thead>
        <tbody>{d.data.accounts.map((a) => <tr key={a.account_no}>
          <td className="l" style={{ paddingLeft: 8 + Math.min(a.indent || 0, 4) * 8 }}>{a.account_no}</td>
          <td className="l">{a.kind !== "POSTING" ? <b>{a.name}</b> : a.name}{a.provisional && <span className="badge warn" style={{ marginLeft: 6 }}>provisional{a.replaced_by ? ` → ${a.replaced_by}` : ""}</span>}</td>
          <td className="l muted">{a.class.toLowerCase()}</td><td className="l muted">{a.kind.toLowerCase()}</td>
          <td className="l">{a.blocked ? <span className="badge bad">blocked</span> : !a.direct_posting ? <span className="badge note">control</span> : a.kind === "POSTING" ? "open" : ""}</td>
          <td className="l muted" style={{ fontSize: 12 }}>{Object.entries(a.dims || {}).map(([k, v]) => `${k} ${String(v).toLowerCase()}`).join(" · ")}</td>
          <td>{a.lines ? n0(a.lines) : ""}</td><td className="l muted">{a.origin === "ERP" ? "ERP" : "BC"}</td>
          <td>{can("gl", "edit") && <button className="ghost small" onClick={() => setEdit(a)}>Edit</button>}</td></tr>)}</tbody>
      </table></div></div>}
      {show === "dims" && <Dimensions dims={d.data.dimensions} reload={d.reload} />}
      {show === "settings" && <YearEndAccounts settings={d.data.settings} accounts={d.data.accounts} reload={d.reload} />}
    </>}
    {edit && <AccountEdit a={edit} dims={d.data?.dimensions ?? []} accounts={d.data?.accounts ?? []} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); d.reload(); }} />}
  </>;
}

function AccountEdit({ a, dims, accounts, onClose, onSaved }: { a: any; dims: any[]; accounts: any[]; onClose: () => void; onSaved: () => void }) {
  const msg = useMsg();
  const [f, setF] = useState({ account_no: a.account_no ?? "", name: a.name ?? "", class: a.class, kind: a.kind ?? "POSTING", blocked: !!a.blocked,
    direct_posting: a.direct_posting ?? true, note: a.note ?? "" });
  const [rules, setRules] = useState<Record<string, string>>(Object.fromEntries(DIMS.map((k) => [k, (a.dims || {})[k] ?? "OPTIONAL"])));
  const [real, setReal] = useState("");
  const save = async () => {
    try {
      if (a.new) await post(`${API}/accounts`, f); else await put(`${API}/accounts/${encodeURIComponent(a.account_no)}`, f);
      await put(`${API}/accounts/${encodeURIComponent(f.account_no)}/dimensions`, rules);
      msg.ok("Account saved", f.account_no); onSaved();
    } catch (e) { msg.err("Not saved", e); }
  };
  const replace = async () => {
    try { const r = await post(`${API}/accounts/${encodeURIComponent(a.account_no)}/replace`, { real });
      msg.ok(`${r.rules_changed} posting rule(s) now use ${real}`, `KES ${n2(r.balance_left)} stays on ${a.account_no}: move it with a journal if wanted.`); onSaved(); }
    catch (e) { msg.err("Not changed", e); }
  };
  return <Modal title={a.new ? "New account" : `${a.account_no} ${a.name}`} onClose={onClose} wide={false}>
    <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0,1fr))", gap: 10, margin: "12px 0" }}>
      <label className="f">Number<input value={f.account_no} disabled={!a.new} onChange={(e) => setF({ ...f, account_no: e.target.value })} /></label>
      <label className="f">Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
      <label className="f">Class<select value={f.class} onChange={(e) => setF({ ...f, class: e.target.value })}>
        {["ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE"].map((c) => <option key={c} value={c}>{c.toLowerCase()}</option>)}</select></label>
      <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>
        {["POSTING", "HEADING", "TOTAL"].map((c) => <option key={c} value={c}>{c.toLowerCase()}</option>)}</select></label>
      <label className="check"><input type="checkbox" checked={f.blocked} onChange={(e) => setF({ ...f, blocked: e.target.checked })} /> blocked (no new postings)</label>
      <label className="check"><input type="checkbox" checked={!f.direct_posting} onChange={(e) => setF({ ...f, direct_posting: !e.target.checked })} /> control account (source modules only, no manual journal)</label>
      <label className="f" style={{ gridColumn: "1 / -1" }}>Note<input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
    </div>
    <h3>Dimensions on this account</h3>
    <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0,1fr))", gap: 8 }}>
      {dims.filter((x) => x.active).map((x) => <label key={x.code} className="f">{x.label}<select value={rules[x.code]} onChange={(e) => setRules({ ...rules, [x.code]: e.target.value })}>
        <option value="OPTIONAL">optional</option><option value="REQUIRED">required</option><option value="BLOCKED">not allowed</option></select></label>)}
    </div>
    {a.provisional && !a.new && <div className="card info" style={{ marginTop: 12 }}>
      <b>Give this provisional account its Business Central number.</b> The posting rules that use it switch to the real account from now on; lines already
      posted stay where they are.
      <div className="filter-row" style={{ marginTop: 8 }}>
        <AccountPick value={real} onChange={setReal} accounts={accounts.filter((x) => !x.provisional)} controls />
        <button className="secondary" disabled={!real} onClick={replace}>Use {real || "…"} from now on</button></div></div>}
    <div className="modal-actions"><button className="secondary" onClick={onClose}>Cancel</button><button onClick={save}>Save</button></div>
  </Modal>;
}

function Dimensions({ dims, reload }: { dims: any[]; reload: () => void }) {
  const { can } = useAuth();
  const msg = useMsg();
  const [val, setVal] = useState<Record<string, { code: string; name: string }>>({});
  const saveDim = async (code: string, body: object) => { try { await put(`${API}/dimensions/${code}`, body); reload(); } catch (e) { msg.err("Not saved", e); } };
  const addVal = async (code: string) => {
    const v = val[code]; if (!v?.code) return;
    try { await post(`${API}/dimensions/${code}/values`, v); setVal({ ...val, [code]: { code: "", name: "" } }); reload(); } catch (e) { msg.err("Not added", e); }
  };
  const flip = async (code: string, v: any) => { try { await post(`${API}/dimensions/${code}/values`, { ...v, active: !v.active }); reload(); } catch (e) { msg.err("Not changed", e); } };
  return <div className="grid g2" style={{ alignItems: "start" }}>
    {dims.map((x) => <div key={x.code} className="card">
      <div className="filter-row">
        <label className="f" style={{ flex: 1 }}>{x.code}<input defaultValue={x.label} disabled={!can("gl", "edit")} onBlur={(e) => e.target.value !== x.label && saveDim(x.code, { label: e.target.value })} /></label>
        <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={x.active} disabled={!can("gl", "edit")} onChange={(e) => saveDim(x.code, { active: e.target.checked })} /> in use</label>
        <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={x.closed_list} disabled={!can("gl", "edit")} onChange={(e) => saveDim(x.code, { closed_list: e.target.checked })} /> only listed values</label>
      </div>
      <p className="muted" style={{ fontSize: 12.5 }}>{x.required_on ? `Required on ${x.required_on} account(s). ` : ""}{x.values.length} value(s).</p>
      <div className="tbl-wrap" style={{ maxHeight: 200 }}><table><tbody>{x.values.map((v: any) => <tr key={v.code}>
        <td className="l">{v.code}</td><td className="l muted">{v.name !== v.code ? v.name : ""}</td>
        <td>{can("gl", "edit") ? <button className="ghost small" onClick={() => flip(x.code, v)}>{v.active ? "switch off" : "switch on"}</button> : (v.active ? "" : "off")}</td></tr>)}</tbody></table></div>
      {can("gl", "edit") && <div className="filter-row" style={{ marginTop: 6 }}>
        <input placeholder="code" value={val[x.code]?.code ?? ""} onChange={(e) => setVal({ ...val, [x.code]: { ...(val[x.code] ?? { name: "" }), code: e.target.value } })} />
        <input placeholder="name" value={val[x.code]?.name ?? ""} onChange={(e) => setVal({ ...val, [x.code]: { ...(val[x.code] ?? { code: "" }), name: e.target.value } })} />
        <button className="secondary" onClick={() => addVal(x.code)}>Add</button></div>}
    </div>)}
  </div>;
}

function YearEndAccounts({ settings, accounts, reload }: { settings: any; accounts: any[]; reload: () => void }) {
  const { can } = useAuth();
  const msg = useMsg();
  const [f, setF] = useState(settings);
  const eq = accounts.filter((a) => a.class === "EQUITY" && a.kind === "POSTING");
  const save = async () => { try { await put(`${API}/settings`, f); msg.ok("Saved"); reload(); } catch (e) { msg.err("Not saved", e); } };
  return <div className="card" style={{ maxWidth: 720 }}>
    <p>The year-end close moves the result for the year to <b>retained earnings</b>; opening balances that do not balance go to the <b>opening balance
      difference</b> account until they are investigated. Both are equity accounts.</p>
    <div className="filter-row">
      {(["retained_earnings", "opening_difference"] as const).map((k) => <label key={k} className="f">{k.replace("_", " ")}
        <select value={f[k]} disabled={!can("gl", "edit")} onChange={(e) => setF({ ...f, [k]: e.target.value })}>
          {eq.map((a) => <option key={a.account_no} value={a.account_no}>{a.account_no} {a.name}</option>)}</select></label>)}
      {can("gl", "edit") && <button style={{ alignSelf: "end" }} onClick={save}>Save</button>}
    </div>
  </div>;
}

// ------------------------------------------------------------------ the ERP ledger against Business Central
function VersusBC({ go }: { go: (t: string, x?: Record<string, string>) => void }) {
  const [fy, setFy] = useState(thisFy());
  const [only, setOnly] = useState(true);
  const d = useApi<any>(`${API}/compare?fy=${fy}`, [fy]);
  const rows = (d.data?.rows ?? []).filter((r: any) => !only || Math.abs(r.diff) >= 0.5);
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Financial year<select value={fy} onChange={(e) => setFy(Number(e.target.value))}>
        {[thisFy(), thisFy() - 1, thisFy() - 2].map((f) => <option key={f} value={f}>{fyLabel(f)}</option>)}</select></label>
      <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> differences only</label>
      <span className="muted" style={{ flex: 1, fontSize: 12.5, alignSelf: "center" }}>The parallel run: every account's movement in the ERP ledger against
        Business Central's trial balance, over the months both hold. Opening balances are left out. The goal before 1 July 2028 is no difference.</span>
    </div></div>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <>
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Accounts tie" value={`${n0(d.data.summary.tie)} of ${n0(d.data.summary.accounts)}`} tone={d.data.summary.differ ? "warn" : "ok"} />
        <Stat label="Differ" value={n0(d.data.summary.differ)} tone={d.data.summary.differ ? "warn" : "ok"} />
        <Stat label="Only in the ERP" value={n0(d.data.summary.erp_only)} hint="often provisional control accounts" />
        <Stat label="Months compared" value={n0(d.data.compared_months.length)} hint={`Business Central: ${d.data.bc_months.length}, ERP: ${d.data.erp_months.length}`} />
      </div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: "62vh" }}><table>
        <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">In</th><th>ERP ledger</th><th>Business Central</th><th>Difference</th></tr></thead>
        <tbody>{rows.length === 0 && <tr><td colSpan={6} className="l muted">{only ? "No differences." : "Nothing to compare."}</td></tr>}
          {rows.map((r: any) => <tr key={r.account_no} className="click" onClick={() => go("ledger", { account: r.account_no, from: `${fy}-07`, to: `${fy + 1}-06` })}>
            <td className="l">{r.account_no}</td><td className="l">{r.name}{r.provisional && <span className="badge warn" style={{ marginLeft: 6 }}>provisional</span>}</td>
            <td className="l muted">{r.in === "both" ? "both" : r.in === "erp" ? "ERP only" : "BC only"}</td>
            <td>{n2(r.erp_total)}</td><td>{n2(r.bc_total)}</td><td className={Math.abs(r.diff) >= 0.5 ? "b" : ""}>{n2(r.diff)}</td></tr>)}</tbody>
      </table></div></div>
    </>}
  </>;
}

// ------------------------------------------------------------------ event catalogue and change log
function Events() {
  const d = useApi<{ events: any[] }>(`${API}/catalogue`, []);
  const [ev, setEv] = useState<string | null>(null);
  const one = useApi<any>(ev ? `${API}/catalogue/${ev}` : null, [ev]);
  return <>
    <div className="card info">Every business event that moves money posts the same way: the source module describes what happened, the posting rules (or the journal's
      lines) say which accounts, and the engine posts it once, balanced, with its dimensions. <b>Live</b> events post today; <b>planned</b> ones arrive with their module.</div>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Event</th><th className="l">Module</th><th className="l">Posts when</th><th className="l">Accounts</th><th className="l">Dimensions</th>
        <th className="l">Approval</th><th>Rules</th><th>Postings</th><th className="l">Status</th></tr></thead>
      <tbody>{d.data.events.map((e) => <Fragment key={e.event}><tr className="click" onClick={() => setEv(ev === e.event ? null : e.event)}>
        <td className="l"><b>{e.label}</b><div className="muted" style={{ fontSize: 11.5 }}>{e.event}</div></td><td className="l">{e.module}</td>
        <td className="l">{e.trigger}</td><td className="l" style={{ fontSize: 12.5 }}>{e.effect}</td><td className="l muted">{e.dimensions}</td>
        <td className="l muted">{e.approval ?? "–"}</td>
        <td>{e.accounts_from === "rules" ? <>{n0(e.rules)}{e.rules_on_provisional > 0 && <span className="badge warn" style={{ marginLeft: 4 }}>{e.rules_on_provisional} provisional</span>}</> : "from lines"}</td>
        <td>{n0(e.postings)}</td><td className="l"><span className={`badge ${e.status === "live" ? "ok" : "note"}`}>{e.status}</span></td></tr>
        {ev === e.event && <tr><td colSpan={9} className="l">{!one.data ? <Loading /> : one.data.accounts.length === 0 ? <span className="muted">Nothing posted yet.</span> :
          <table><thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">PSASB line key</th><th>Debits</th><th>Credits</th></tr></thead>
            <tbody>{one.data.accounts.map((a: any) => <tr key={a.account_no}><td className="l">{a.account_no}</td><td className="l">{a.name}</td>
              <td className="l muted">{a.line_key ?? <span className="badge warn">not mapped</span>}</td><td>{n2(a.debit)}</td><td>{n2(a.credit)}</td></tr>)}</tbody></table>}</td></tr>}
      </Fragment>)}</tbody>
    </table></div></div>}
  </>;
}

function Changes() {
  const d = useApi<{ changes: any[] }>(`${API}/changes?limit=300`, []);
  return <>
    <ErrorBox error={d.error} />
    {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: "70vh" }}><table>
      <thead><tr><th className="l">When</th><th className="l">Who</th><th className="l">What</th><th className="l">On</th><th className="l">Detail</th></tr></thead>
      <tbody>{d.data.changes.length === 0 && <tr><td colSpan={5} className="l muted">No change recorded yet.</td></tr>}
        {d.data.changes.map((c) => <tr key={c.id}><td className="l" style={{ whiteSpace: "nowrap" }}>{dateTime(c.at)}</td><td className="l">{c.by_user}</td>
          <td className="l">{c.action.toLowerCase().replace(/_/g, " ")}</td><td className="l">{c.entity}</td>
          <td className="l muted" style={{ fontSize: 12, maxWidth: 520 }}>{c.detail ? JSON.stringify(c.detail).slice(0, 300) : ""}</td></tr>)}</tbody>
    </table></div></div>}
  </>;
}
