/** v4.25: receivables that are not water bills — debtors (county, government, institutions, contractors, insurers, staff), sundry
 * invoices and credit notes (eTIMS), receipts and allocation, staff advances and loans recovered through payroll, interest where a
 * contract allows it, ageing at any date by age and financial year. MyAdvances: a member of staff's own debts. */
import { ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { openTab, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { DRAFT: "", SUBMITTED: "warn", APPROVED: "ok", PARTLY_PAID: "info", PAID: "ok", CANCELLED: "", REJECTED: "bad", POSTED: "ok",
  REVERSED: "bad", REQUESTED: "warn", RECOVERING: "info", CLEARED: "ok", SIGNED: "ok", QUEUED: "warn", HELD: "warn", FAILED: "bad", EXCLUDED: "" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{s.toLowerCase().replace(/_/g, " ")}</span>;
const today = () => new Date().toISOString().slice(0, 10);
const AGE_TONE: Record<string, string> = { current: "#0f766e", d30: "#5f9e3b", d60: "#d4a017", d90: "#e08a1e", d180: "#d0611c", d365: "#b83f1a", over1y: "#8a1c1c" };

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try { const r = await fn(); if (ok) notify({ tone: "success", title: "Done", text: typeof ok === "function" ? ok(r) : ok }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}
function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div><div style={{ marginTop: 10 }}>{children}</div></div></div>;
}
const Q = (s: string) => window.prompt(s) || null;

export default function Receivables() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  return <>
    <PageHeader title="Receivables (not water)" sub="Everything owed to the utility that is not a water bill: the county and other government, institutions, contractors, insurers and staff — invoiced through eTIMS, receipted, aged at any date by age and financial year, and staff debts recovered through payroll until they reach zero." />
    <Tabs tabs={[["overview", "Overview"], ["debtors", "Debtors"], ["invoices", "Invoices"], ["receipts", "Receipts"], ["staff", "Staff debts"], ["interest", "Interest"], ["items", "What we invoice"]]}
      value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "overview" && <Overview open={(id) => setSp({ tab: "debtors", d: String(id) })} />}
    {tab === "debtors" && <Debtors focus={sp.get("d")} />}
    {tab === "invoices" && <Invoices focus={sp.get("i")} />}
    {tab === "receipts" && <Receipts />}
    {tab === "staff" && <Staff />}
    {tab === "interest" && <Interest />}
    {tab === "items" && <Items />}
  </>;
}

function AgeBar({ r, buckets }: { r: any; buckets: [string, string][] }) {
  const tot = buckets.reduce((s, [k]) => s + Math.max(Number(r[k]), 0), 0) || 1;
  return <div style={{ display: "flex", borderRadius: 6, overflow: "hidden", background: "#eef1f5", width: 200, height: 6, marginTop: 4 }} title={buckets.map(([k, l]) => `${l}: ${n0(r[k])}`).join(" · ")}>
    {buckets.map(([k]) => Number(r[k]) > 0 && <span key={k} style={{ width: `${(Number(r[k]) / tot) * 100}%`, background: AGE_TONE[k] }} />)}</div>;
}

function Overview({ open }: { open: (id: number) => void }) {
  const [asAt, setAsAt] = useState(today());
  const [kind, setKind] = useState("");
  const [view, setView] = useState<"age" | "fy">("age");
  const d = useApi<any>(`/receivables?as_at=${asAt}`, [asAt]);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const a = d.data.ageing;
  const rows = a.debtors.filter((r: any) => !kind || r.kind === kind);
  const county = a.debtors.filter((r: any) => r.kind === "COUNTY");
  const acct = Number(a.total.on_account) !== 0;
  return <>
    <div className="card filters"><div className="filter-row"><label className="f">As at<input type="date" value={asAt} onChange={(e) => setAsAt(e.target.value)} /></label>
      <label className="f">Kind<select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">all</option>{Object.entries(d.data.kinds).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f">Columns<select value={view} onChange={(e) => setView(e.target.value as any)}><option value="age">by age</option><option value="fy">by financial year</option></select></label>
      <span className="small-note">Ageing is worked out as things stood on the day: what had been invoiced, received and credited by then.</span></div></div>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Owed (not water)" value={`KES ${n0(a.total.total)}`} hint={`${a.debtors.length} debtors`} />
      <Stat label="Overdue" value={`KES ${n0(a.total.overdue)}`} tone={Number(a.total.overdue) > 0 ? "warn" : "ok"} hint={`over a year: ${n0(a.total.over1y)}`} />
      {county.length > 0 ? <Stat label="County government" value={`KES ${n0(county.reduce((s: number, r: any) => s + Number(r.total), 0))}`} hint="click for invoice by invoice" onClick={() => open(county[0].debtor_id)} />
        : <Stat label="County government" value="—" />}
      <Stat label="Staff debts" value={`KES ${n0(a.total.advances)}`} hint={`${d.data.staff.running} running · KES ${n0(d.data.staff.this_month)} due this month`} />
    </div>
    <div className="card" style={{ padding: 0, overflowX: "auto" }}><table><thead><tr><th className="l">Debtor</th>{view === "age" ? a.buckets.map(([k, l]: any) => <th key={k}>{l}</th>)
      : a.fys.map((fy: number) => <th key={fy}>FY {a.fy_labels[fy]}</th>)}<th>Staff debts</th>{acct && <th>On account</th>}<th>Total</th></tr></thead><tbody>
      {rows.map((r: any) => <tr key={r.debtor_id} className="click" onClick={() => open(r.debtor_id)}><td className="l">{r.name}<div className="small-note">{r.code} · {r.kind.toLowerCase()}</div><AgeBar r={r} buckets={a.buckets} /></td>
        {view === "age" ? a.buckets.map(([k]: any) => <td key={k} className={k !== "current" && Number(r[k]) ? "neg" : ""}>{Number(r[k]) ? n0(r[k]) : ""}</td>)
          : a.fys.map((fy: number) => <td key={fy}>{r.by_fy[fy] ? n0(r.by_fy[fy]) : ""}</td>)}
        <td>{Number(r.advances) ? n0(r.advances) : ""}</td>{acct && <td>{Number(r.on_account) ? n0(r.on_account) : ""}</td>}<td><b>{n0(r.total)}</b></td></tr>)}
      <tr className="total"><td className="l"><b>Total</b></td>{view === "age" ? a.buckets.map(([k]: any) => <td key={k}><b>{n0(a.total[k])}</b></td>)
          : a.fys.map((fy: number) => <td key={fy}><b>{n0(a.total.by_fy[fy])}</b></td>)}<td><b>{n0(a.total.advances)}</b></td>{acct && <td><b>{n0(a.total.on_account)}</b></td>}<td><b>{n0(a.total.total)}</b></td></tr>
    </tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ debtors
const KINDS = [["COUNTY", "County government"], ["GOVERNMENT", "Government / agency"], ["INSTITUTION", "Institution"], ["CONTRACTOR", "Contractor"], ["INSURER", "Insurer"], ["STAFF", "Member of staff"], ["OTHER", "Other"]];
function Debtors({ focus }: { focus: string | null }) {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const d = useApi<any[]>(`/receivables/debtors?q=${encodeURIComponent(q)}&kind=${kind}`, [q, kind]);
  const [open, setOpen] = useState<number | null>(focus ? Number(focus) : null);
  const [nw, setNw] = useState<any | null>(null);
  return <>
    <div className="card filters"><div className="filter-row"><input placeholder="Name or code" value={q} onChange={(e) => setQ(e.target.value)} />
      <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">every kind</option>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <button onClick={() => setNw({ kind: "COUNTY", terms_days: 30 })}><Icon name="plus" /> New debtor</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Debtor</th><th className="l">Kind</th><th className="l">Terms</th><th>Balance</th></tr></thead><tbody>
      {(d.data ?? []).map((x) => <tr key={x.id} className="click" onClick={() => setOpen(x.id)}><td className="l">{x.name}<div className="small-note mono">{x.code}{x.staff_username ? ` · ${x.staff_username}` : ""}</div></td>
        <td className="l">{x.kind.toLowerCase()}</td><td className="l small-note">{x.terms_days} days{Number(x.interest_rate) ? ` · interest ${x.interest_rate}%` : ""}</td><td><b>{n2(x.balance)}</b></td></tr>)}</tbody></table></div>
    {open && <Position id={open} onClose={() => setOpen(null)} />}
    {nw && <DebtorEdit x={nw} onClose={() => setNw(null)} onDone={() => { setNw(null); d.reload(); }} />}
  </>;
}

function DebtorEdit({ x, onClose, onDone }: { x: any; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>(x);
  const t = (k: string, l: string, ty = "text") => <label className="f">{l}<input type={ty} value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  return <Modal title={x.id ? x.name : "New debtor"} onClose={onClose}>
    <div className="filter-row"><label className="f" style={{ flex: 1 }}>Name<input value={f.name ?? ""} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
      <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      {f.kind === "STAFF" ? t("staff_username", "Username") : t("pin", "KRA PIN")}</div>
    <div className="filter-row">{t("contact", "Contact")}{t("email", "Email")}{t("phone", "Phone")}{t("terms_days", "Pay within (days)", "number")}{t("credit_limit", "Credit limit", "number")}</div>
    <div className="filter-row">{t("interest_rate", "Interest on overdue (% a year)", "number")}{t("interest_grace", "Grace (days)", "number")}
      <label className="f" style={{ flex: 1 }}>Contract clause allowing interest<input value={f.interest_basis ?? ""} onChange={(e) => setF({ ...f, interest_basis: e.target.value })} /></label></div>
    <button onClick={() => act(() => (x.id ? put(`/receivables/debtors/${x.id}`, f) : post("/receivables/debtors", f)), (r) => `${r.code} saved`, onDone)}>Save</button>
  </Modal>;
}

function Position({ id, onClose }: { id: number; onClose: () => void }) {
  const { can } = useAuth();
  const [asAt, setAsAt] = useState(today());
  const d = useApi<any>(`/receivables/debtors/${id}?as_at=${asAt}`, [id, asAt]);
  const [edit, setEdit] = useState(false);
  if (!d.data) return <Modal title="Debtor" onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const p = d.data, x = p.debtor, ag = p.ageing;
  const byFy = p.items.reduce((m: Record<string, any[]>, i: any) => ((m[i.fy_label] = m[i.fy_label] ?? []).push(i), m), {});
  return <Modal title={x.name} sub={`${x.code} · ${x.kind_label}${x.contact ? ` · ${x.contact}` : ""}${x.interest_rate ? ` · interest ${x.interest_rate}% (${x.interest_basis})` : ""}`} onClose={onClose}>
    <div className="filter-row"><label className="f">As at<input type="date" value={asAt} onChange={(e) => setAsAt(e.target.value)} /></label>
      <button className="secondary small" onClick={() => openTab(`/receivables/debtors/${id}/statement.pdf?as_at=${asAt}`)}><Icon name="printer" /> Statement</button>
      {can("receivables", "edit") && <button className="ghost small" onClick={() => setEdit(true)}>Edit</button>}</div>
    {ag && <div className="grid g4" style={{ margin: "10px 0" }}>{p.buckets.map(([k, l]: any) => <Stat key={k} label={l} value={n0(ag[k])} tone={k !== "current" && Number(ag[k]) ? "warn" : undefined} />)}
      <Stat label="Total owed" value={n0(ag.total)} hint={Number(ag.on_account) ? `on account ${n0(ag.on_account)}` : ""} /></div>}
    {Object.entries(byFy).map(([fy, items]: any) => <div key={fy} className="card" style={{ padding: 0, marginBottom: 8 }}>
      <div className="drill-bar"><b>FY {fy}</b><span className="small-note" style={{ marginLeft: 8 }}>KES {n2(items.reduce((s: number, i: any) => s + Number(i.owed), 0))}</span></div>
      <table><tbody>{items.map((i: any) => <tr key={i.id}><td className="l mono">{i.inv_no}</td><td className="l">{i.inv_date}</td><td className="l small-note">{i.reference ?? i.description ?? ""}</td>
        <td>{n2(i.total)}</td><td><b>{n2(i.owed)}</b></td><td className="l">due {i.due_date}</td>
        <td className="l"><span className="badge" style={{ background: AGE_TONE[i.bucket], color: "#fff" }}>{i.days > 0 ? `${i.days} days late` : "not yet due"}</span></td></tr>)}</tbody></table></div>)}
    {!p.items.length && <div className="card info">Nothing outstanding on {asAt}.</div>}
    {p.advances.length > 0 && <><h3>Staff debts</h3><table><tbody>{p.advances.map((a: any) => <tr key={a.id}><td className="l mono">{a.adv_no}</td><td className="l">{a.kind.toLowerCase()} · {a.purpose}</td>
      <td>{n2(a.principal)}</td><td>{n2(a.balance)} left</td><td className="l"><Badge s={a.status} /></td></tr>)}</tbody></table></>}
    <h3>Statement</h3><table><tbody><tr><td className="l small-note" colSpan={4}>Opening</td><td>{n2(p.statement.opening)}</td></tr>
      {p.statement.lines.slice(-30).map((l: any, k: number) => <tr key={k}><td className="l small-note">{l.d}</td><td className="l">{l.what}</td><td className="l mono small-note">{l.ref}</td>
        <td className={Number(l.amount) < 0 ? "neg" : ""}>{n2(l.amount)}</td><td>{n2(l.balance)}</td></tr>)}</tbody></table>
    {edit && <DebtorEdit x={x} onClose={() => setEdit(false)} onDone={() => { setEdit(false); d.reload(); }} />}
  </Modal>;
}

// ------------------------------------------------------------------ invoices
function Invoices({ focus }: { focus: string | null }) {
  const [f, setF] = useState({ status: "", q: "" });
  const d = useApi<any[]>(`/receivables/invoices?status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.status, f.q]);
  const [open, setOpen] = useState<string | null>(focus);
  const [nw, setNw] = useState<any | null>(null);
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{[["", "all"], ["DRAFT", "drafts"], ["SUBMITTED", "waiting"], ["OPEN", "unpaid"], ["PAID", "paid"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <input placeholder="Number, debtor, reference" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
      <button onClick={() => setNw({ kind: "INVOICE" })}><Icon name="plus" /> New invoice</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Number</th><th className="l">Debtor</th><th className="l">For</th><th>Total</th><th>Outstanding</th><th className="l">Due</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((i) => <tr key={i.id} className="click" onClick={() => setOpen(i.inv_no)}><td className="l mono">{i.inv_no}<div className="small-note">{i.inv_date}{i.kind !== "INVOICE" ? ` · ${i.kind.toLowerCase().replace("_", " ")}` : ""}</div></td>
        <td className="l">{i.debtor_name}</td><td className="l small-note">{i.reference ?? i.description ?? ""}</td><td>{n2(i.kind === "CREDIT_NOTE" ? -i.total : i.total)}</td><td>{n2(i.outstanding)}</td><td className="l">{i.due_date}</td><td className="l"><Badge s={i.status} /></td></tr>)}</tbody></table></div>
    {nw && <InvoiceNew init={nw} onClose={() => setNw(null)} onDone={(i) => { setNw(null); d.reload(); setOpen(i.inv_no); }} />}
    {open && <InvoiceView no={open} onClose={() => setOpen(null)} onChange={d.reload} onCredit={(i) => { setOpen(null); setNw({ kind: "CREDIT_NOTE", debtor_id: i.debtor_id, original_id: i.id, lines: i.lines }); }} />}
  </>;
}

function InvoiceNew({ init, onClose, onDone }: { init: any; onClose: () => void; onDone: (i: any) => void }) {
  const act = useAct();
  const deb = useApi<any[]>("/receivables/debtors");
  const its = useApi<any[]>("/receivables/items");
  const [f, setF] = useState<any>({ inv_date: today(), lines: [{ item: "BULK_WATER", qty: 1 }], ...init });
  const upd = (i: number, k: string, v: any) => setF({ ...f, lines: f.lines.map((l: any, j: number) => (j === i ? { ...l, [k]: v } : l)) });
  const rate = (code: string) => Number((its.data ?? []).find((x) => x.code === code)?.vat_rate ?? 0);
  const tot = f.lines.reduce((s: number, l: any) => s + Number(l.qty || 0) * Number(l.unit_price || 0) * (1 + (l.vat_rate !== undefined && l.vat_rate !== "" ? Number(l.vat_rate) : rate(l.item)) / 100), 0);
  const cn = f.kind === "CREDIT_NOTE";
  return <Modal title={cn ? "Credit note" : "New invoice"} sub={cn ? "Against one invoice, never more than is left of it; signed by eTIMS as a credit note" : "Approved by another person, then signed by KRA eTIMS"} onClose={onClose}>
    <div className="filter-row">
      <label className="f">Debtor<select value={f.debtor_id ?? ""} disabled={cn} onChange={(e) => setF({ ...f, debtor_id: Number(e.target.value) })}><option value="">choose…</option>{(deb.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
      <label className="f">Date<input type="date" value={f.inv_date} onChange={(e) => setF({ ...f, inv_date: e.target.value })} /></label>
      <label className="f">Their order / claim no.<input value={f.reference ?? ""} onChange={(e) => setF({ ...f, reference: e.target.value })} /></label>
      <label className="f" style={{ flex: 1 }}>{cn ? "Why" : "Description"}<input value={f.description ?? ""} onChange={(e) => setF({ ...f, description: e.target.value })} /></label></div>
    <table><thead><tr><th className="l">Item</th><th className="l">Description</th><th>Qty</th><th>Unit price</th><th>VAT %</th><th /></tr></thead><tbody>
      {f.lines.map((l: any, i: number) => <tr key={i}><td className="l"><select value={l.item} onChange={(e) => upd(i, "item", e.target.value)}>{(its.data ?? []).filter((x) => x.active).map((x) => <option key={x.code} value={x.code}>{x.label}</option>)}</select></td>
        <td className="l"><input value={l.description ?? ""} onChange={(e) => upd(i, "description", e.target.value)} style={{ width: 220 }} /></td>
        <td><input type="number" value={l.qty ?? ""} onChange={(e) => upd(i, "qty", e.target.value)} style={{ width: 80 }} /></td><td><input type="number" value={l.unit_price ?? ""} onChange={(e) => upd(i, "unit_price", e.target.value)} style={{ width: 110 }} /></td>
        <td><input type="number" placeholder={String(rate(l.item))} value={l.vat_rate ?? ""} onChange={(e) => upd(i, "vat_rate", e.target.value)} style={{ width: 60 }} /></td>
        <td>{f.lines.length > 1 && <button className="ghost small" onClick={() => setF({ ...f, lines: f.lines.filter((_: any, j: number) => j !== i) })}><Icon name="x" /></button>}</td></tr>)}</tbody></table>
    <div className="filter-row"><button className="ghost small" onClick={() => setF({ ...f, lines: [...f.lines, { item: "OTHER", qty: 1 }] })}><Icon name="plus" /> Line</button><b style={{ marginLeft: "auto" }}>Total {n2(tot)}</b></div>
    <button style={{ marginTop: 10 }} onClick={() => act(() => post("/receivables/invoices", f), (i) => `${i.inv_no} drafted`, onDone)}>Draft it</button>
  </Modal>;
}

function InvoiceView({ no, onClose, onChange, onCredit }: { no: string; onClose: () => void; onChange: () => void; onCredit: (i: any) => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/receivables/invoices/${encodeURIComponent(no)}`, [no]);
  if (!d.data) return <Modal title={no} onClose={onClose}><Loading /></Modal>;
  const i = d.data;
  const done = () => { d.reload(); onChange(); };
  const mine = (i.created_by ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  return <Modal title={`${i.inv_no}: ${i.debtor_name}`} sub={`${i.kind.toLowerCase().replace("_", " ")} · ${i.inv_date} · due ${i.due_date} · FY ${i.fy}/${String(i.fy + 1).slice(2)} · ${i.status.toLowerCase().replace("_", " ")} · raised by ${i.created_by}${i.original_no ? ` · against ${i.original_no}` : ""}`} onClose={onClose}>
    <table><tbody>{i.lines.map((l: any, k: number) => <tr key={k}><td className="l">{l.description}</td><td>{n2(l.qty)} × {n2(l.unit_price)}</td><td>VAT {l.vat_rate}%</td><td className="l mono small-note">{l.account_no}</td></tr>)}
      <tr><td className="l"><b>Total</b> (VAT {n2(i.vat)})</td><td colSpan={3}><b>{n2(i.total)}</b> · outstanding {n2(i.outstanding)}</td></tr></tbody></table>
    {i.etims ? <div className="small-note" style={{ marginTop: 6 }}>KRA eTIMS: <Badge s={i.etims.status} /> {i.etims.inv_no ? `invoice ${i.etims.inv_no}` : ""} {i.etims.sdc_id ?? ""} {i.etims.hold_reason ?? ""}</div>
      : i.kind !== "INTEREST" && ["APPROVED", "PARTLY_PAID", "PAID"].includes(i.status) && <div className="small-note">Waiting to be signed by KRA eTIMS (the next signing run).</div>}
    {i.allocations.length > 0 && <div className="small-note" style={{ marginTop: 6 }}>Settled by: {i.allocations.map((a: any) => `${a.receipt_no ?? a.credit_no} ${n2(a.amount)} on ${a.alloc_date}`).join(" · ")}</div>}
    <div className="filter-row" style={{ marginTop: 10 }}>
      {i.status === "DRAFT" && <button onClick={() => act(() => post(`/receivables/invoices/${i.id}/submit`), "Sent for approval", done)}>Send for approval</button>}
      {i.status === "SUBMITTED" && can("receivables", "approve") && !mine && <><button onClick={() => act(() => post(`/receivables/invoices/${i.id}/approve`, {}), "Approved and posted", done)}>Approve</button>
        <button className="secondary" onClick={() => { const r = Q("Why reject?"); if (r) act(() => post(`/receivables/invoices/${i.id}/reject`, { note: r }), "Rejected", done); }}>Reject</button></>}
      {i.kind === "INVOICE" && ["APPROVED", "PARTLY_PAID"].includes(i.status) && can("receivables", "add") && <button className="secondary" onClick={() => onCredit(i)}>Credit note</button>}
      {["DRAFT", "SUBMITTED"].includes(i.status) && <button className="ghost" onClick={() => { const r = Q("Cancel? Say why"); if (r) act(() => post(`/receivables/invoices/${i.id}/cancel`, { reason: r }), "Cancelled", done); }}>Cancel</button>}
    </div>
  </Modal>;
}

// ------------------------------------------------------------------ receipts
function Receipts() {
  const { can, me } = useAuth();
  const act = useAct();
  const [q, setQ] = useState("");
  const d = useApi<any[]>(`/receivables/receipts?q=${encodeURIComponent(q)}`, [q]);
  const deb = useApi<any[]>("/receivables/debtors");
  const accs = useApi<any[]>("/cash/accounts");
  const [f, setF] = useState<any>({ method: "BANK", receipt_date: today() });
  return <>
    {can("receivables", "add") && <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>Record a receipt</h3><div className="filter-row">
      <label className="f">From<select value={f.debtor_id ?? ""} onChange={(e) => setF({ ...f, debtor_id: Number(e.target.value) })}><option value="">choose…</option>{(deb.data ?? []).filter((x) => x.kind !== "STAFF").map((x) => <option key={x.id} value={x.id}>{x.name} ({n0(x.balance)})</option>)}</select></label>
      <label className="f">Into<select value={f.cash_account ?? ""} onChange={(e) => setF({ ...f, cash_account: Number(e.target.value) })}><option value="">choose…</option>{(accs.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.code}</option>)}</select></label>
      <label className="f">By<select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{["BANK", "MPESA", "CHEQUE", "CASH"].map((m) => <option key={m}>{m}</option>)}</select></label>
      <label className="f">Reference<input value={f.ref ?? ""} onChange={(e) => setF({ ...f, ref: e.target.value })} /></label>
      <label className="f">Date<input type="date" value={f.receipt_date} onChange={(e) => setF({ ...f, receipt_date: e.target.value })} /></label>
      <label className="f">Amount<input type="number" value={f.amount ?? ""} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
      <button onClick={() => act(() => post("/receivables/receipts", f), (r) => `${r.receipt_no}: used against ${r.allocations.length} invoice(s)${Number(r.unallocated) ? `, ${n2(r.unallocated)} on account` : ""}`, () => { setF({ method: "BANK", receipt_date: today() }); d.reload(); })}>Receipt it</button>
    </div><p className="small-note">Used against the oldest invoices first; anything over stays on account. The cash book gets the line the bank statement will match.</p></div>}
    <div className="card filters"><input placeholder="Receipt, reference, debtor" value={q} onChange={(e) => setQ(e.target.value)} /></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Receipt</th><th className="l">From</th><th className="l">By</th><th>Amount</th><th>On account</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((r) => <tr key={r.id}><td className="l mono">{r.receipt_no}<div className="small-note">{r.receipt_date} · {r.created_by}</div></td><td className="l">{r.debtor_name}</td><td className="l">{r.method.toLowerCase()} {r.ref}</td>
        <td>{n2(r.amount)}</td><td>{r.status === "POSTED" && Number(r.unallocated) ? n2(r.unallocated) : ""}</td><td className="l"><Badge s={r.status} />{r.reverse_reason && <div className="small-note">{r.reverse_reason}</div>}</td>
        <td style={{ whiteSpace: "nowrap" }}>{r.status === "POSTED" && Number(r.unallocated) > 0 && can("receivables", "add") && <button className="ghost small" onClick={() => act(() => post(`/receivables/receipts/${r.id}/allocate`, {}), "Used against open invoices", d.reload)}>Use</button>}
          {r.status === "POSTED" && can("receivables", "approve") && r.created_by.toLowerCase() !== (me?.username ?? "").toLowerCase() && <button className="ghost small" onClick={() => { const x = Q("Why reverse it (bounced cheque …)?"); if (x) act(() => post(`/receivables/receipts/${r.id}/reverse`, { reason: x }), "Reversed", d.reload); }}>Reverse</button>}</td></tr>)}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ staff debts
function Staff() {
  const { can, me } = useAuth();
  const act = useAct();
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/receivables/advances?status=${status}`, [status]);
  const accs = useApi<any[]>("/cash/accounts");
  const [month, setMonth] = useState(today().slice(0, 7));
  const ded = useApi<any>(`/receivables/deductions?month=${month}-01`, [month]);
  const [f, setF] = useState<any>({ kind: "ADVANCE", months: 3 });
  const [pay, setPay] = useState<any | null>(null);
  const reload = () => { d.reload(); ded.reload(); };
  return <>
    <div className="grid g2" style={{ alignItems: "start", marginBottom: 12 }}>
      {can("receivables", "add") && <div className="card"><h3 style={{ marginTop: 0 }}>Advance or loan for a member of staff</h3><div className="filter-row">
        <label className="f">Username<input value={f.staff_username ?? ""} onChange={(e) => setF({ ...f, staff_username: e.target.value })} /></label>
        <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="ADVANCE">salary advance</option><option value="LOAN">staff loan</option><option value="OTHER">other</option></select></label>
        <label className="f">Amount<input type="number" value={f.principal ?? ""} onChange={(e) => setF({ ...f, principal: e.target.value })} style={{ width: 110 }} /></label>
        <label className="f">Months<input type="number" value={f.months} onChange={(e) => setF({ ...f, months: e.target.value })} style={{ width: 70 }} /></label>
        {f.kind === "LOAN" && <label className="f">Interest %<input type="number" value={f.interest_rate ?? ""} onChange={(e) => setF({ ...f, interest_rate: e.target.value })} style={{ width: 70 }} /></label>}
        <label className="f">From payroll of<input type="month" value={(f.first_month ?? "").slice(0, 7)} onChange={(e) => setF({ ...f, first_month: e.target.value + "-01" })} /></label>
        <label className="f" style={{ flex: 1 }}>For<input value={f.purpose ?? ""} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></label>
        <button onClick={() => act(() => post("/receivables/advances", f), (a) => `${a.adv_no}: ${a.months} instalments of about ${n0(a.schedule[0].due)}`, () => { setF({ kind: "ADVANCE", months: 3 }); reload(); })}>Ask</button></div></div>}
      <div className="card"><h3 style={{ marginTop: 0 }}>Payroll deductions</h3><div className="filter-row"><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        {ded.data && <b>KES {n2(ded.data.total)} from {ded.data.rows.length} member(s) of staff</b>}
        {can("receivables", "edit") && ded.data?.rows.length > 0 && <button className="secondary small" onClick={() => act(() => post("/receivables/deductions/record", { month: `${month}-01` }), (r) => `${r.recovered.length} recovered (KES ${n2(r.total)})`, reload)}>Payroll has run: record them</button>}</div>
        <table><tbody>{(ded.data?.rows ?? []).map((x: any) => <tr key={x.advance_id}><td className="l">{x.name}<div className="small-note">{x.staff_username} · {x.adv_no}</div></td><td>{n2(x.amount)}</td><td className="small-note">{n2(x.balance_after)} left after</td></tr>)}</tbody></table>
        <p className="small-note">The payroll module takes these figures each month; nothing is ever deducted twice for a month, nor once a debt reaches zero.</p></div>
    </div>
    <div className="card filters"><select value={status} onChange={(e) => setStatus(e.target.value)}>{[["", "all"], ["REQUESTED", "waiting"], ["RECOVERING", "being recovered"], ["CLEARED", "cleared"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Debt</th><th className="l">Staff</th><th className="l">For</th><th>Amount</th><th>Left</th><th className="l">Recovery</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((a) => { const pct = Number(a.principal) ? (Number(a.principal) - Number(a.balance)) / Number(a.principal) : 0;
        return <tr key={a.id}><td className="l mono">{a.adv_no}<div className="small-note">{a.kind.toLowerCase()}{a.source_ref ? ` · ${a.source_ref}` : ""}</div></td><td className="l">{a.debtor_name}<div className="small-note">{a.staff_username}</div></td>
          <td className="l small-note" style={{ maxWidth: 240, whiteSpace: "normal" }}>{a.purpose}</td><td>{n2(a.principal)}</td><td><b>{n2(a.balance)}</b></td>
          <td className="l"><div style={{ width: 100, height: 8, background: "#eef1f5", borderRadius: 4 }}><div style={{ width: `${pct * 100}%`, height: 8, background: "#0f766e", borderRadius: 4 }} /></div>
            <div className="small-note">{a.months} × from {String(a.first_month).slice(0, 7)}</div></td><td className="l"><Badge s={a.status} /></td>
          <td style={{ whiteSpace: "nowrap" }}>{a.status === "REQUESTED" && can("receivables", "approve") && ![a.requested_by, a.staff_username].map((x: string) => x.toLowerCase()).includes((me?.username ?? "").toLowerCase()) && <>
            <button className="small" onClick={() => setPay(a)}>Approve and pay</button>
            <button className="ghost small" onClick={() => { const r = Q("Why reject?"); if (r) act(() => post(`/receivables/advances/${a.id}/reject`, { note: r }), "Rejected", reload); }}>Reject</button></>}</td></tr>; })}</tbody></table></div>
    {pay && <Modal title={`Approve ${pay.adv_no}`} sub={`${pay.debtor_name}: ${n2(pay.principal)} over ${pay.months} months`} onClose={() => setPay(null)}>
      <table><tbody>{pay.schedule.map((s: any) => <tr key={s.month}><td className="l">{s.month.slice(0, 7)}</td><td>{n2(s.principal)}</td><td className="small-note">{s.interest ? `+ interest ${n2(s.interest)}` : ""}</td></tr>)}</tbody></table>
      <label className="f">Paid from<select value={pay.paid_from ?? ""} onChange={(e) => setPay({ ...pay, paid_from: Number(e.target.value) })}><option value="">choose…</option>{(accs.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.code} ({n0(a.book_balance)})</option>)}</select></label>
      <button style={{ marginTop: 8 }} disabled={!pay.paid_from} onClick={() => act(() => post(`/receivables/advances/${pay.id}/approve`, { paid_from: pay.paid_from }), "Approved and paid", () => { setPay(null); reload(); })}>Approve and pay</button></Modal>}
  </>;
}

function Interest() {
  const { can } = useAuth();
  const act = useAct();
  const lastMonth = (() => { const d0 = new Date(); d0.setDate(1); d0.setMonth(d0.getMonth() - 1); return d0.toISOString().slice(0, 7); })();
  const [m, setM] = useState(lastMonth);
  const d = useApi<any>(`/receivables/interest/preview?month=${m}-01`, [m]);
  return <>
    <div className="card filters"><div className="filter-row"><input type="month" value={m} onChange={(e) => setM(e.target.value)} />
      {can("receivables", "edit") && <button onClick={() => act(() => post("/receivables/interest/run", { month: `${m}-01` }), (r) => `${r.notes.length} interest note(s) raised`, d.reload)}>Charge the month's interest</button>}
      <span className="small-note">Only debtors whose contract allows interest (a rate and the clause on the debtor); simple interest per day overdue; once per month; never on interest. Runs by itself early each month.</span></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Debtor</th><th>Rate</th><th className="l">Clause</th><th className="l">Invoices</th><th>Interest</th><th className="l" /></tr></thead><tbody>
      {(d.data?.rows ?? []).map((r: any) => <tr key={r.debtor}><td className="l">{r.debtor}</td><td>{r.rate}%</td><td className="l small-note">{r.basis}</td>
        <td className="l small-note">{r.detail.map((x: any) => `${x.inv_no} ${x.days}d ${n2(x.interest)}`).join(" · ")}</td><td>{n2(r.amount)}</td><td className="l">{r.done && <Badge s="POSTED" />}</td></tr>)}
      {d.data && !d.data.rows.length && <tr><td colSpan={6} className="muted">No debtor has an interest clause.</td></tr>}</tbody></table></div>
  </>;
}

function Items() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any[]>("/receivables/items");
  const [f, setF] = useState<any>({ vat_rate: 16 });
  return <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Code</th><th className="l">What</th><th className="l">Income account</th><th>VAT</th><th /></tr></thead><tbody>
    {(d.data ?? []).map((i) => <tr key={i.code} className={i.active ? "" : "muted"}><td className="l mono">{i.code}</td><td className="l">{i.label}</td><td className="l mono">{i.account_no}</td><td>{i.vat_rate}%</td><td className="small-note">eTIMS item AR:{i.code}</td></tr>)}</tbody></table>
    {can("receivables", "edit") && <div className="filter-row" style={{ padding: 10 }}>{[["code", "Code"], ["label", "What"], ["account_no", "Income account"], ["vat_rate", "VAT %"]].map(([k, l]) =>
      <input key={k} placeholder={l} value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} />)}
      <button onClick={() => act(() => post("/receivables/items", f), "Saved (map it in KRA eTIMS → Item map)", () => { setF({ vat_rate: 16 }); d.reload(); })}>Add / change</button></div>}</div>;
}

// ------------------------------------------------------------------ my debts
export function MyAdvances() {
  const act = useAct();
  const d = useApi<any>("/receivables/my");
  const [f, setF] = useState<any>({ months: 3 });
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  return <>
    <PageHeader title="My advances and staff debts" sub="Ask for a salary advance; see what you owe and what payroll will deduct each month until it reaches zero." />
    <div className="card" style={{ marginBottom: 12 }}><div className="filter-row">
      <label className="f">Amount<input type="number" value={f.principal ?? ""} onChange={(e) => setF({ ...f, principal: e.target.value })} /></label>
      <label className="f">Over (months)<input type="number" value={f.months} onChange={(e) => setF({ ...f, months: e.target.value })} style={{ width: 80 }} /></label>
      <label className="f" style={{ flex: 1 }}>What for<input value={f.purpose ?? ""} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></label>
      <button onClick={() => act(() => post("/receivables/my/advances", f), (a) => `${a.adv_no} sent: ${a.months} deductions of about ${n0(a.schedule[0].due)}`, () => { setF({ months: 3 }); d.reload(); })}>Ask for an advance</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Debt</th><th className="l">For</th><th>Amount</th><th>Left</th><th className="l">Deductions</th><th className="l">State</th></tr></thead><tbody>
      {d.data.advances.map((a: any) => <tr key={a.id}><td className="l mono">{a.adv_no}<div className="small-note">{dateTime(a.requested_at)}</div></td><td className="l">{a.purpose}</td><td>{n2(a.principal)}</td><td><b>{n2(a.balance)}</b></td>
        <td className="l small-note">{a.schedule.map((s: any) => `${s.month.slice(0, 7)}: ${n0(s.due)}${s.recovered >= s.principal ? " ✓" : ""}`).join(" · ")}</td><td className="l"><Badge s={a.status} /></td></tr>)}
      {!d.data.advances.length && <tr><td colSpan={6} className="muted">Nothing owed.</td></tr>}</tbody></table></div>
  </>;
}
