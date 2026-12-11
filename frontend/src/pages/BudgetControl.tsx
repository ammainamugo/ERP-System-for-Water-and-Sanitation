/** v4.23: budget control — votes live (budget, actual, committed, available), commitments, overrides, the statement of comparison of
 * budget and actual amounts (PSASB), activity and the rules. Requisitions: raise them with the budget left in view. */
import { ReactNode, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, post, put } from "../api";
import { useAuth } from "../auth";
import { RecordDocuments } from "../components/Documents";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { OK: "ok", WARN: "warn", OVER: "bad", UNBUDGETED: "bad", OVERRIDDEN: "info", UNMAPPED: "warn",
  APPROVED: "ok", SUBMITTED: "warn", REQUESTED: "warn", DRAFT: "", REJECTED: "bad", CANCELLED: "", USED: "info", OPEN: "warn", CLOSED: "ok", RELEASED: "", ORDERED: "info" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{s.toLowerCase().replace(/_/g, " ")}</span>;

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try {
      const r = await fn();
      if (ok) notify({ tone: r?.warning ? "warning" : "success", title: "Done", text: r?.warning ?? (typeof ok === "function" ? ok(r) : ok) });
      after?.(r);
      return r;
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}

function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
    <div style={{ marginTop: 10 }}>{children}</div></div></div>;
}

/** Used (actual + committed) against the budget, with the 80 % mark; the committed part is hatched. */
export function UseBar({ budget, actual, committed, extra = 0, warn = 80 }: { budget: number; actual: number; committed: number; extra?: number; warn?: number }) {
  const b = Math.max(Number(budget), 0);
  const scale = Math.max(b, Number(actual) + Number(committed) + Number(extra), 1);
  const w = (v: number) => `${Math.max(0, (Number(v) / scale) * 100)}%`;
  const over = Number(actual) + Number(committed) + Number(extra) > b;
  return <div className="usebar" title={`budget ${n0(b)} · actual ${n0(actual)} · committed ${n0(committed)}${extra ? ` · this ${n0(extra)}` : ""}`}>
    <span className="act" style={{ width: w(actual) }} /><span className="com" style={{ width: w(committed) }} />{extra > 0 && <span className={`ext ${over ? "over" : ""}`} style={{ width: w(extra) }} />}
    {b > 0 && <i className="mark" style={{ left: `${(b * warn / 100 / scale) * 100}%` }} />}{b > 0 && b < scale && <i className="mark end" style={{ left: `${(b / scale) * 100}%` }} />}
  </div>;
}

export default function BudgetControl() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "votes";
  const [fy, setFy] = useState<number | null>(sp.get("fy") ? Number(sp.get("fy")) : null);
  return <>
    <PageHeader title="Budget control" sub="Nobody spends money that is not in the approved budget. Every vote shows its budget, what has been spent, what requisitions and orders have reserved, and what is left. From 80 % a warning; at 100 % a stop that only an override approved by the finance manager lifts." />
    <Tabs tabs={[["votes", "Votes"], ["commitments", "Commitments"], ["overrides", "Overrides"], ["statement", "Budget vs actual (PSASB)"], ["activity", "Activity"], ["rules", "Rules"]]}
      value={tab} onChange={(t) => setSp({ tab: t, ...(fy ? { fy: String(fy) } : {}) })} />
    {tab === "votes" && <Votes fy={fy} setFy={setFy} />}
    {tab === "commitments" && <Commitments fy={fy} />}
    {tab === "overrides" && <Overrides />}
    {tab === "statement" && <Statement fy={fy} setFy={setFy} />}
    {tab === "activity" && <Activity fy={fy} />}
    {tab === "rules" && <Rules />}
  </>;
}

function FyPick({ fy, fys, setFy }: { fy: number; fys: number[]; setFy: (f: number) => void }) {
  return <label className="f">Year<select value={fy} onChange={(e) => setFy(Number(e.target.value))}>{fys.map((f) => <option key={f} value={f}>FY {f}/{String(f + 1).slice(2)}</option>)}</select></label>;
}

function Votes({ fy, setFy }: { fy: number | null; setFy: (f: number) => void }) {
  const [f, setF] = useState({ dept: "", q: "", status: "" });
  const d = useApi<any>(`/budget/control?${fy ? `fy=${fy}&` : ""}dept=${f.dept}&q=${encodeURIComponent(f.q)}`, [fy, f.dept, f.q]);
  const [open, setOpen] = useState<string | null>(null);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const v = d.data;
  const rows = v.votes.filter((x: any) => !f.status || x.status === f.status);
  const groups = rows.reduce((m: Record<string, any[]>, x: any) => ((m[x.grp] = m[x.grp] ?? []).push(x), m), {});
  return <>
    <div className="card filters"><div className="filter-row">
      <FyPick fy={v.fy} fys={v.fys} setFy={setFy} />
      <label className="f">Department<select value={f.dept} onChange={(e) => setF({ ...f, dept: e.target.value })}><option value="">all</option>{v.depts.map((x: string) => <option key={x}>{x}</option>)}</select></label>
      <label className="f">Find<input value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder="vote or group" /></label>
      <div className="filter-row" style={{ gap: 4 }}>{[["", "all"], ["OVER", `over (${v.counts.OVER})`], ["WARN", `80 %+ (${v.counts.WARN})`], ["OK", "fine"]].map(([s, l]) =>
        <button key={s} className={`small ${f.status === s ? "" : "ghost"}`} onClick={() => setF({ ...f, status: s })}>{l}</button>)}</div>
      <span className={`badge ${v.settings.posting_mode === "ENFORCE" ? "ok" : "warn"}`} title="Rules tab">postings: {v.settings.posting_mode.toLowerCase()}</span>
      <span className="badge ok">requisitions: {v.settings.requisition_mode.toLowerCase()}</span>
      {v.settings.basis === "YTD" && <span className="badge info">budget to date</span>}
    </div></div>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label={v.settings.basis === "YTD" ? "Budget to date" : "Budget (expenses and capital)"} value={`KES ${n0(v.total.budget)}`} hint={`FY ${v.label}`} />
      <Stat label="Spent" value={`KES ${n0(v.total.actual)}`} hint={v.total.budget ? `${Math.round((v.total.actual / v.total.budget) * 100)}%` : ""} />
      <Stat label="Committed" value={`KES ${n0(v.total.committed)}`} hint="requisitions and orders" />
      <Stat label="Available" value={`KES ${n0(v.total.available)}`} tone={v.total.available < 0 ? "bad" : undefined} hint={`${v.counts.OVER} over · ${v.counts.WARN} past 80 %`} />
    </div>
    {!v.votes.length && <div className="card info">No approved budget for FY {v.label} (or no expense votes in it).</div>}
    {Object.entries(groups).map(([g, xs]: any) => <div key={g} className="card" style={{ padding: 0, marginBottom: 10 }}>
      <div className="drill-bar"><b>{g}</b></div>
      <table><thead><tr><th className="l">Vote</th><th>Budget</th><th>Spent</th><th>Committed</th><th>Available</th><th className="l" style={{ width: 260 }}>Used</th></tr></thead><tbody>
        {xs.map((x: any) => <tr key={x.code} className="click" onClick={() => setOpen(x.code)}>
          <td className="l"><span className="mono">{x.code}</span> {x.name}{x.dept && <span className="small-note"> · {x.dept}</span>}</td>
          <td>{n0(x.budget)}</td><td>{n0(x.actual)}</td><td>{n0(x.committed)}</td><td className={Number(x.available) < 0 ? "neg" : ""}><b>{n0(x.available)}</b></td>
          <td className="l"><div className="filter-row" style={{ gap: 8, flexWrap: "nowrap" }}><UseBar budget={x.budget} actual={x.actual} committed={x.committed} warn={v.settings.warn_pct} />
            <span className={`badge ${TONE[x.status]}`} style={{ minWidth: 48, textAlign: "center" }}>{x.pct}%</span></div></td></tr>)}</tbody></table></div>)}
    {open && <VoteView code={open} fy={v.fy} onClose={() => setOpen(null)} />}
  </>;
}

const MONTHS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"];
function VoteView({ code, fy, onClose }: { code: string; fy: number; onClose: () => void }) {
  const d = useApi<any>(`/budget/control/votes/${encodeURIComponent(code)}?fy=${fy}`);
  if (!d.data) return <Modal title={code} onClose={onClose}><Loading /></Modal>;
  const v = d.data;
  let cb = 0, ca = 0;
  const max = Math.max(...v.months.map((_: any, i: number) => Math.max((cb += v.months[i]), (ca += v.actual_months[i]))), 1);
  cb = 0; ca = 0;
  const now = new Date(), nowFy = now.getMonth() >= 6 ? now.getFullYear() : now.getFullYear() - 1;
  const last = fy < nowFy ? 11 : fy > nowFy ? -1 : (now.getMonth() + 6) % 12;          // months still to come have no spending yet
  return <Modal title={`${v.code} ${v.name}`} sub={`${v.grp} · ${v.dept ?? ""} · FY ${fy}/${String(fy + 1).slice(2)}`} onClose={onClose}>
    <div className="grid g4"><Stat label="Budget" value={n0(v.budget)} /><Stat label="Spent" value={n0(v.actual)} /><Stat label="Committed" value={n0(v.committed)} />
      <Stat label="Available" value={n0(v.available)} tone={v.status === "OVER" ? "bad" : v.status === "WARN" ? "warn" : undefined} hint={`${v.pct}% used`} /></div>
    <h3>Through the year (cumulative)</h3>
    <svg viewBox="0 0 600 150" style={{ width: "100%", height: "auto" }} role="img" aria-label="Cumulative budget and spending">
      {MONTHS.map((m, i) => { cb += v.months[i]; ca += v.actual_months[i]; const x = 30 + i * 47;
        return <g key={m}><rect x={x} y={130 - (cb / max) * 115} width={18} height={(cb / max) * 115} rx={3} fill="#c9d8ea" />
          {i <= last && <rect x={x + 20} y={130 - (ca / max) * 115} width={18} height={(ca / max) * 115} rx={3} fill={ca > cb ? "#d97706" : "#0f766e"} />}
          <text x={x + 19} y={145} fontSize="10" textAnchor="middle" fill="#667085">{m}</text></g>; })}
    </svg>
    <div className="small-note"><span className="swatch" style={{ background: "#c9d8ea" }} /> budget to date <span className="swatch" style={{ background: "#0f766e", marginLeft: 10 }} /> spent to date</div>
    <h3>Commitments</h3>
    <table><tbody>{v.commitments.map((c: any) => <tr key={c.id}><td className="l">{c.source} <span className="mono">{c.source_ref}</span><div className="small-note">{c.note}</div></td>
      <td>{n2(c.amount)}</td><td className="small-note">{Number(c.consumed) ? `spent ${n2(c.consumed)}` : ""}</td><td className="l"><Badge s={c.status} /></td><td className="l small-note">{c.created_by} · {dateTime(c.created_at)}</td></tr>)}
      {!v.commitments.length && <tr><td className="muted">None.</td></tr>}</tbody></table>
    <h3>Activity</h3>
    <table><tbody>{v.events.slice(0, 30).map((e: any) => <tr key={e.id}><td className="l small-note">{dateTime(e.at)}</td><td className="l"><Badge s={e.action === "BLOCK" ? "OVER" : e.action === "WARN" ? "WARN" : "OK"} /> {e.action.toLowerCase()}</td>
      <td className="l">{e.source} {e.source_ref}</td><td>{n2(e.amount)}</td><td className="l small-note">{e.by_user}</td></tr>)}</tbody></table>
  </Modal>;
}

function Commitments({ fy }: { fy: number | null }) {
  const [status, setStatus] = useState("OPEN");
  const d = useApi<any[]>(`/budget/control/commitments?status=${status}${fy ? `&fy=${fy}` : ""}`, [status, fy]);
  const total = (d.data ?? []).reduce((s, c) => s + Number(c.open_amount), 0);
  return <>
    <div className="card filters"><div className="filter-row"><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="OPEN">open</option><option value="CLOSED">spent / taken over</option><option value="RELEASED">released</option><option value="">all</option></select>
      {status === "OPEN" && <b>KES {n2(total)} reserved</b>}<span className="small-note">Requisitions reserve budget when approved (pre-commitment); orders and contracts commit it; spending consumes it; a cancellation releases it.</span></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Document</th><th className="l">Vote</th><th className="l">Stage</th><th>Amount</th><th>Spent</th><th>Open</th><th className="l">State</th><th className="l">By</th></tr></thead><tbody>
      {(d.data ?? []).map((c) => <tr key={c.id}><td className="l">{c.source} <span className="mono">{c.source_ref}</span><div className="small-note">{c.note}</div></td><td className="l mono">{c.code}</td>
        <td className="l">{c.stage === "PRE" ? "requisition" : "commitment"}</td><td>{n2(c.amount)}</td><td>{n2(c.consumed)}</td><td><b>{n2(c.open_amount)}</b></td><td className="l"><Badge s={c.status} /></td>
        <td className="l small-note">{c.created_by} · {dateTime(c.created_at)}</td></tr>)}
      {d.data && !d.data.length && <tr><td colSpan={8} className="muted">None.</td></tr>}</tbody></table></div>
  </>;
}

function Overrides() {
  const { can, me } = useAuth();
  const act = useAct();
  const [status, setStatus] = useState("REQUESTED");
  const d = useApi<any[]>(`/budget/overrides?status=${status}`, [status]);
  const mine = (p: string) => p.toLowerCase() === (me?.username ?? "").toLowerCase();
  return <>
    <div className="card filters"><div className="filter-row"><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="REQUESTED">waiting</option><option value="APPROVED">approved, not used</option><option value="USED">used</option><option value="REJECTED">rejected</option><option value="">all</option></select>
      <span className="small-note">An override lets one document go past one vote's budget, up to an amount, once. Ask for it from the requisition (or here for a journal); the finance manager decides.</span></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Override</th><th className="l">Vote</th><th className="l">For</th><th>Up to</th><th className="l">Why · funded from</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((o) => <tr key={o.id}><td className="l mono">{o.override_no}<div className="small-note">{o.requested_by} · {dateTime(o.requested_at)}</div></td><td className="l mono">{o.code}</td>
        <td className="l">{o.source} {o.source_ref}</td><td>{n2(o.amount)}</td><td className="l small-note">{o.reason}{o.funding && <div>Funded from: {o.funding}</div>}{o.decision_note && <div>— {o.decision_note}</div>}</td>
        <td className="l"><Badge s={o.status} />{o.decided_by && <div className="small-note">{o.decided_by}</div>}</td>
        <td style={{ whiteSpace: "nowrap" }}>{o.status === "REQUESTED" && can("budget", "approve") && !mine(o.requested_by) && <>
          <button className="small" onClick={() => act(() => post(`/budget/overrides/${o.id}/approve`, {}), "Approved", d.reload)}>Approve</button>
          <button className="ghost small" onClick={() => { const r = window.prompt("Why reject?"); if (r) act(() => post(`/budget/overrides/${o.id}/reject`, { note: r }), "Rejected", d.reload); }}>Reject</button></>}</td></tr>)}
      {d.data && !d.data.length && <tr><td colSpan={7} className="muted">None.</td></tr>}</tbody></table></div>
  </>;
}

function Statement({ fy, setFy }: { fy: number | null; setFy: (f: number) => void }) {
  const [to, setTo] = useState("");
  const [extra, setExtra] = useState(true);
  const c = useApi<any>(`/budget/control${fy ? `?fy=${fy}` : ""}`, [fy]);
  const year = fy ?? c.data?.fy;
  const d = useApi<any>(year ? `/budget/control/statement?fy=${year}${to ? `&to=${to}` : ""}` : null, [year, to]);
  const Cells = ({ r, b }: { r: any; b?: boolean }) => <>{["original", "adjustments", "final", "actual", "difference"].map((k) =>
    <td key={k} className={Number(r[k]) < 0 ? "neg" : ""}>{b ? <b>{n0(r[k])}</b> : n0(r[k])}</td>)}<td>{r.pct == null ? "" : `${r.pct}%`}</td>
    {extra && <><td>{r.committed == null ? "" : n0(r.committed)}</td><td className={Number(r.available) < 0 ? "neg" : ""}>{r.available == null ? "" : n0(r.available)}</td></>}</>;
  return <>
    <div className="card filters"><div className="filter-row">
      {c.data && <FyPick fy={year} fys={c.data.fys} setFy={setFy} />}
      <label className="f">Period<select value={to} onChange={(e) => setTo(e.target.value)}><option value="">the whole year</option>
        {year && MONTHS.map((m, i) => { const d0 = new Date(year + (i >= 6 ? 1 : 0), (i + 6) % 12, 1); const iso = `${d0.getFullYear()}-${String(d0.getMonth() + 1).padStart(2, "0")}-01`;
          return <option key={iso} value={iso}>to the end of {m} {d0.getFullYear()}</option>; })}</select></label>
      <label><input type="checkbox" checked={extra} onChange={(e) => setExtra(e.target.checked)} /> show committed and available</label>
      {year && <button className="secondary" onClick={() => download(`/budget/control/statement.xlsx?fy=${year}${to ? `&to=${to}` : ""}`)}><Icon name="download" /> Excel</button>}
    </div></div>
    {!d.data ? <><ErrorBox error={d.error} /><Loading /></> : !d.data.sections.length ? <div className="card info">{d.data.note}</div> :
      <div className="card" style={{ padding: 0, overflowX: "auto" }}>
        <div className="drill-bar"><b>Statement of comparison of budget and actual amounts</b><span className="small-note" style={{ marginLeft: 8 }}>FY {d.data.label}{d.data.months < 12 ? `, ${d.data.months} months to ${d.data.to}` : ""}{d.data.revised ? " · budget revised during the year" : ""}</span></div>
        <table><thead><tr><th className="l" /><th>Original budget<div className="small-note">a</div></th><th>Adjustments<div className="small-note">b</div></th><th>Final budget<div className="small-note">c = a + b</div></th>
          <th>Actual (comparable basis)<div className="small-note">d</div></th><th>Performance difference<div className="small-note">e = c − d</div></th><th>% utilisation<div className="small-note">f = d / c</div></th>
          {extra && <><th>Committed</th><th>Available</th></>}</tr></thead><tbody>
          {d.data.sections.map((s: any) => [<tr key={s.title} className="section-row"><td className="l" colSpan={extra ? 9 : 7}><b>{s.title}</b></td></tr>,
            ...s.groups.flatMap((g: any) => [...g.rows.map((r: any) => <tr key={r.code}><td className="l" style={{ paddingLeft: 24 }}>{r.name} <span className="small-note mono">{r.code}</span></td><Cells r={r} /></tr>),
              <tr key={s.title + g.group} className="subtotal"><td className="l" style={{ paddingLeft: 12 }}><b>{g.group}</b></td><Cells r={g.total} b /></tr>]),
            <tr key={s.title + "t"} className="total"><td className="l"><b>Total {s.title.toLowerCase()}</b></td><Cells r={s.total} b /></tr>])}
          <tr className="total"><td className="l"><b>Surplus / (deficit)</b></td><td><b>{n0(d.data.surplus.original)}</b></td><td /><td><b>{n0(d.data.surplus.final)}</b></td><td><b>{n0(d.data.surplus.actual)}</b></td><td colSpan={extra ? 4 : 2} /></tr>
        </tbody></table></div>}
  </>;
}

function Activity({ fy }: { fy: number | null }) {
  const d = useApi<any[]>(`/budget/control/events${fy ? `?fy=${fy}` : ""}`, [fy]);
  return <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">When</th><th className="l">What</th><th className="l">Vote</th><th className="l">Document</th><th>Amount</th><th className="l">By</th></tr></thead><tbody>
    {(d.data ?? []).map((e) => <tr key={e.id}><td className="l small-note">{dateTime(e.at)}</td><td className="l"><span className={`badge ${e.action === "BLOCK" ? "bad" : e.action === "WARN" ? "warn" : e.action.startsWith("OVERRIDE") ? "info" : ""}`}>{e.action.toLowerCase().replace(/_/g, " ")}</span></td>
      <td className="l mono">{e.code ?? ""}</td><td className="l">{e.source} {e.source_ref}</td><td>{e.amount == null ? "" : n2(e.amount)}</td><td className="l small-note">{e.by_user}</td></tr>)}</tbody></table></div>;
}

function Rules() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>("/budget/control/settings");
  const [f, setF] = useState<any | null>(null);
  useEffect(() => { if (d.data) setF(d.data); }, [d.data]);
  if (!f) return <Loading />;
  const ed = can("budget", "edit");
  const sel = (k: string, label: string, opts: [string, string][]) => <label className="f">{label}<select value={f[k]} disabled={!ed} onChange={(e) => setF({ ...f, [k]: e.target.value })}>{opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>;
  return <div className="card">
    <div className="filter-row">
      {sel("posting_mode", "Postings over budget (journals, petty cash, payments)", [["OFF", "not checked"], ["WARN", "warn and post"], ["ENFORCE", "stop (override needed)"]])}
      {sel("requisition_mode", "Requisitions and orders over budget", [["WARN", "warn"], ["ENFORCE", "stop (override needed)"]])}
      {sel("basis", "Budget compared with", [["ANNUAL", "the whole year's budget"], ["YTD", "the budget to the month spent in"]])}
      {sel("unbudgeted", "Expense account without a budget line", [["ALLOW", "allow"], ["WARN", "warn"], ["BLOCK", "stop"]])}
    </div>
    <div className="filter-row">
      <label className="f">Warn from (%)<input type="number" value={f.warn_pct} disabled={!ed} onChange={(e) => setF({ ...f, warn_pct: Number(e.target.value) })} style={{ width: 100 }} /></label>
      <label className="f">Stop above (%)<input type="number" value={f.stop_pct} disabled={!ed} onChange={(e) => setF({ ...f, stop_pct: Number(e.target.value) })} style={{ width: 100 }} /></label>
    </div>
    <p className="small-note">Switch postings to “stop” once the year's budget is approved and every expense account is mapped to its budget line (General ledger → Chart of accounts). Customer billing and other postings that do not spend are never checked.</p>
    {ed && <button onClick={() => act(() => put("/budget/control/settings", { posting_mode: f.posting_mode, requisition_mode: f.requisition_mode, basis: f.basis, unbudgeted: f.unbudgeted, warn_pct: f.warn_pct, stop_pct: f.stop_pct }), "Saved", d.reload)}>Save the rules</button>}
  </div>;
}

// ------------------------------------------------------------------ requisitions
export function Requisitions() {
  const { can } = useAuth();
  const [sp, setSp] = useSearchParams();
  const [f, setF] = useState({ status: "", mine: true, q: "" });
  const d = useApi<any[]>(`/budget/requisitions?status=${f.status}&mine=${f.mine}&q=${encodeURIComponent(f.q)}`, [f.status, f.mine, f.q]);
  const [edit, setEdit] = useState<any | null>(null);
  const open = sp.get("r");
  return <>
    <PageHeader title="Requisitions" sub="Ask for what the department needs to buy. You see, line by line, what is left of each vote before you send it; approval reserves the budget so nobody else can spend it." actions={<button onClick={() => setEdit({})}><Icon name="plus" /> New requisition</button>} />
    <div className="card filters"><div className="filter-row">
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{[["", "any state"], ["DRAFT", "drafts"], ["SUBMITTED", "waiting for approval"], ["APPROVED", "approved"], ["REJECTED", "rejected"], ["CANCELLED", "cancelled"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <label><input type="checkbox" checked={f.mine} onChange={(e) => setF({ ...f, mine: e.target.checked })} /> mine only</label>
      <input placeholder="Find" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
      {can("requisitions", "approve") && <span className="small-note">Untick “mine only” to see the department's requisitions to approve.</span>}
    </div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Requisition</th><th className="l">What</th><th className="l">Department</th><th>Amount</th><th className="l">Needed by</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((r) => <tr key={r.id} className="click" onClick={() => setSp({ r: r.req_no })}><td className="l mono">{r.req_no}<div className="small-note">{r.requested_by} · {dateTime(r.requested_at)}</div></td>
        <td className="l">{r.title}</td><td className="l">{r.dept ?? ""}</td><td>{n2(r.total)}</td><td className="l">{r.needed_by ?? ""}</td><td className="l"><Badge s={r.status} /></td></tr>)}
      {d.data && !d.data.length && <tr><td colSpan={6} className="muted">None yet.</td></tr>}</tbody></table></div>
    {edit && <ReqEdit r={edit} onClose={() => setEdit(null)} onDone={(r) => { setEdit(null); d.reload(); if (r) setSp({ r: r.req_no }); }} />}
    {open && <ReqOpen no={open} onClose={() => setSp({})} onEdit={(r) => { setSp({}); setEdit(r); }} onDone={() => { d.reload(); }} />}
  </>;
}

function ReqEdit({ r, onClose, onDone }: { r: any; onClose: () => void; onDone: (r: any) => void }) {
  const act = useAct();
  const votes = useApi<any[]>(`/budget/requisitions/votes${r.fy ? `?fy=${r.fy}` : ""}`);
  const [f, setF] = useState<any>({ title: r.title ?? "", justification: r.justification ?? "", needed_by: r.needed_by ?? "", dept: r.dept ?? "", lines: r.lines?.length ? r.lines : [{ qty: 1 }] });
  const [chk, setChk] = useState<any[]>([]);
  const key = JSON.stringify(f.lines.map((l: any) => [l.code, l.qty, l.unit_cost]));
  useEffect(() => {
    const t = setTimeout(() => { post<any[]>("/budget/requisitions/check", { fy: r.fy, lines: f.lines }).then(setChk).catch(() => setChk([])); }, 300);
    return () => clearTimeout(t);
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const byCode = useMemo(() => Object.fromEntries(chk.map((x) => [x.code, x])), [chk]);
  const vmap = useMemo(() => Object.fromEntries((votes.data ?? []).map((v) => [v.code, v])), [votes.data]);
  const upd = (i: number, k: string, v: any) => setF({ ...f, lines: f.lines.map((l: any, j: number) => (j === i ? { ...l, [k]: v } : l)) });
  const total = f.lines.reduce((s: number, l: any) => s + Number(l.qty || 0) * Number(l.unit_cost || 0), 0);
  return <Modal title={r.id ? `Edit ${r.req_no}` : "New requisition"} sub="Choose the vote for each line: what is left of it updates as you type." onClose={onClose}>
    <div className="filter-row"><label className="f" style={{ flex: 1 }}>What is it for<input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="e.g. Chlorine for Kiambu treatment works, Q3" /></label>
      <label className="f">Department<input value={f.dept} onChange={(e) => setF({ ...f, dept: e.target.value })} style={{ width: 110 }} /></label>
      <label className="f">Needed by<input type="date" value={f.needed_by} onChange={(e) => setF({ ...f, needed_by: e.target.value })} /></label></div>
    <label className="f">Why it is needed<textarea rows={2} value={f.justification} onChange={(e) => setF({ ...f, justification: e.target.value })} /></label>
    <table style={{ marginTop: 8 }}><thead><tr><th className="l">Item</th><th>Qty</th><th className="l">Unit</th><th>Unit cost</th><th>Amount</th><th className="l">Vote</th><th className="l" style={{ width: 220 }}>Left of the vote</th><th /></tr></thead><tbody>
      {f.lines.map((l: any, i: number) => { const c = byCode[l.code]; const v = vmap[l.code];
        return <tr key={i}><td className="l"><input value={l.description ?? ""} onChange={(e) => upd(i, "description", e.target.value)} style={{ width: 200 }} /></td>
          <td><input type="number" value={l.qty ?? ""} onChange={(e) => upd(i, "qty", e.target.value)} style={{ width: 64 }} /></td>
          <td className="l"><input value={l.unit ?? ""} onChange={(e) => upd(i, "unit", e.target.value)} style={{ width: 60 }} /></td>
          <td><input type="number" value={l.unit_cost ?? ""} onChange={(e) => upd(i, "unit_cost", e.target.value)} style={{ width: 100 }} /></td>
          <td>{n2(Number(l.qty || 0) * Number(l.unit_cost || 0))}</td>
          <td className="l"><select value={l.code ?? ""} onChange={(e) => upd(i, "code", e.target.value)} style={{ maxWidth: 220 }}><option value="">choose…</option>
            {(votes.data ?? []).map((v) => <option key={v.code} value={v.code}>{v.code} {v.name} ({n0(v.available)} left)</option>)}</select></td>
          <td className="l">{c && v ? <><UseBar budget={c.budget} actual={c.actual} committed={c.committed} extra={c.this} />
            <div className="small-note"><span className={`badge ${TONE[c.status]}`}>{c.status === "OVER" ? `over by ${n0(-c.available_after)}` : `${n0(c.available_after)} left after`}</span> {c.pct_after}%</div></> : ""}</td>
          <td>{f.lines.length > 1 && <button className="ghost small" onClick={() => setF({ ...f, lines: f.lines.filter((_: any, j: number) => j !== i) })}><Icon name="x" /></button>}</td></tr>; })}
    </tbody></table>
    <div className="filter-row"><button className="ghost small" onClick={() => setF({ ...f, lines: [...f.lines, { qty: 1 }] })}><Icon name="plus" /> Line</button><b style={{ marginLeft: "auto" }}>Total {n2(total)}</b></div>
    {chk.some((x) => x.status === "OVER") && <div className="card warn" style={{ marginTop: 8 }}>A vote would go over its budget: save the draft, then ask for an override from it (the finance manager decides), or charge another vote.</div>}
    <div className="filter-row" style={{ marginTop: 10 }}>
      <button onClick={() => act(() => (r.id ? put(`/budget/requisitions/${r.id}`, f) : post("/budget/requisitions", { ...f, fy: r.fy })), (x) => `${x.req_no} saved as a draft`, onDone)}>Save the draft</button></div>
  </Modal>;
}

function ReqOpen({ no, onClose, onEdit, onDone }: { no: string; onClose: () => void; onEdit: (r: any) => void; onDone: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/budget/requisitions/${encodeURIComponent(no)}`, [no]);
  const [ov, setOv] = useState<any | null>(null);
  if (!d.data) return <Modal title={no} onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const r = d.data;
  const mine = r.requested_by.toLowerCase() === (me?.username ?? "").toLowerCase();
  const done = () => { d.reload(); onDone(); };
  return <Modal title={`${r.req_no}: ${r.title}`} sub={`${r.requested_by}${r.dept ? ` · ${r.dept}` : ""} · ${r.status.toLowerCase()}${r.needed_by ? ` · needed by ${r.needed_by}` : ""}`} onClose={onClose}>
    {r.justification && <p>{r.justification}</p>}
    <table><thead><tr><th className="l">Item</th><th>Qty</th><th>Unit cost</th><th>Amount</th><th className="l">Vote</th></tr></thead><tbody>
      {r.lines.map((l: any, i: number) => <tr key={i}><td className="l">{l.description}</td><td>{n0(l.qty)} {l.unit ?? ""}</td><td>{n2(l.unit_cost)}</td><td>{n2(l.amount)}</td><td className="l mono">{l.code}</td></tr>)}
      <tr><td colSpan={3} className="l"><b>Total</b></td><td><b>{n2(r.total)}</b></td><td /></tr></tbody></table>
    {r.budget && <><h3>The budget, if this goes through</h3><table><tbody>{r.budget.map((b: any) => <tr key={b.code}><td className="l mono">{b.code}</td><td className="l">{b.name}</td>
      <td className="l" style={{ width: 240 }}><UseBar budget={b.budget} actual={b.actual} committed={b.committed} extra={b.this} /></td><td>{n0(b.available)} left now</td><td><Badge s={b.status} /> {b.pct_after}%</td>
      <td>{b.status === "OVER" && mine && r.status === "DRAFT" && !r.overrides.some((o: any) => o.code === b.code && ["REQUESTED", "APPROVED"].includes(o.status)) &&
        <button className="small secondary" onClick={() => setOv({ code: b.code, amount: b.over_by })}>Ask for an override</button>}</td></tr>)}</tbody></table></>}
    {r.overrides.length > 0 && <div className="small-note" style={{ marginTop: 6 }}>Overrides: {r.overrides.map((o: any) => `${o.override_no} ${o.code} up to ${n0(o.amount)} (${o.status.toLowerCase()})`).join(" · ")}</div>}
    {r.commitments.length > 0 && <div className="small-note" style={{ marginTop: 6 }}>Budget held: {r.commitments.map((c: any) => `${c.code} ${n0(c.amount)} (${c.status.toLowerCase()})`).join(" · ")}</div>}
    <RecordDocuments kind="REQUISITION" refNo={r.req_no} defaultType="OTHER" title="Quotations and specifications" readOnly={!mine || r.status !== "DRAFT"} compact />
    <div className="filter-row" style={{ marginTop: 10 }}>
      {mine && r.status === "DRAFT" && <><button onClick={() => act(() => post(`/budget/requisitions/${r.id}/submit`), "Sent for approval", done)}>Send for approval</button>
        <button className="secondary" onClick={() => onEdit(r)}>Edit</button></>}
      {r.status === "SUBMITTED" && can("requisitions", "approve") && !mine && <><button onClick={() => act(() => post(`/budget/requisitions/${r.id}/approve`, {}), "Approved: budget reserved", done)}>Approve</button>
        <button className="secondary" onClick={() => { const x = window.prompt("Why reject?"); if (x) act(() => post(`/budget/requisitions/${r.id}/reject`, { note: x }), "Rejected", done); }}>Reject</button></>}
      {(mine && ["DRAFT", "SUBMITTED", "APPROVED"].includes(r.status) || r.status === "APPROVED" && can("requisitions", "approve")) &&
        <button className="ghost" onClick={() => { const x = window.prompt(r.status === "APPROVED" ? "Why cancel it? (the budget is given back)" : "Cancel this requisition? Say why"); if (x) act(() => post(`/budget/requisitions/${r.id}/cancel`, { reason: x }), (o) => o.released ? "Cancelled: budget given back" : "Cancelled", done); }}>Cancel</button>}
    </div>
    {ov && <Modal title={`Override for ${ov.code}`} sub={`${r.req_no} would go over by ${n0(ov.amount)}`} onClose={() => setOv(null)}>
      <label className="f">Up to<input type="number" value={ov.amount} onChange={(e) => setOv({ ...ov, amount: e.target.value })} /></label>
      <label className="f">Why it cannot wait<textarea rows={2} value={ov.reason ?? ""} onChange={(e) => setOv({ ...ov, reason: e.target.value })} /></label>
      <label className="f">Where the money will come from<input value={ov.funding ?? ""} onChange={(e) => setOv({ ...ov, funding: e.target.value })} placeholder="e.g. reallocation from another vote in the mid-year revision" /></label>
      <button style={{ marginTop: 8 }} onClick={() => act(() => post(`/budget/requisitions/${r.id}/override`, ov), (o) => `${o.override_no} sent to the finance manager`, () => { setOv(null); done(); })}>Ask</button>
    </Modal>}
  </Modal>;
}
