import { Fragment, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { patch, post } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { kes, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { useBy } from "./common";

export const STATUS_LABEL: Record<string, string> = {
  DRAFT: "Draft (department)", SUBMITTED: "Submitted to Finance", RETURNED: "Returned to department",
  REVIEWED: "Reviewed by Finance", APPROVED: "Approved",
};
export const StatusChip = ({ s }: { s: string }) => <span className={`st-chip st-${s}`}>{STATUS_LABEL[s] ?? s}</span>;
const STEPS = ["DRAFT", "SUBMITTED", "REVIEWED", "APPROVED"];
export const pctChange = (a?: number | null, b?: number | null) =>
  a === null || a === undefined || !b ? "–" : `${((a / b - 1) * 100).toFixed(1)}%`;

export function CeilingBar({ used, ceiling }: { used: number; ceiling?: number }) {
  if (!ceiling) return <span className="muted">{n0(used)}</span>;
  const p = used / ceiling;
  return (
    <div className="ceil" title={`${n0(used)} of a ceiling of ${n0(ceiling)} (${(p * 100).toFixed(0)}%)`}>
      <div className="ceil-bar"><span className={p > 1 ? "over" : p > 0.9 ? "near" : ""} style={{ width: `${Math.min(p, 1) * 100}%` }} /></div>
      <span className={p > 1 ? "bad-text" : ""}>{n0(used)} <span className="muted">/ {n0(ceiling)}</span></span>
    </div>
  );
}

/** Budget preparation: the budget cycle, every department's submission and the consolidated company budget. */
export default function Prep() {
  const [sp, setSp] = useSearchParams();
  const list = useApi<any>("/perf/prep/cycles");
  const cycles: any[] = list.data?.cycles ?? [];
  const cid = Number(sp.get("cycle")) || cycles.find((c) => c.status === "OPEN")?.id || cycles[0]?.id;
  const tab = sp.get("tab") ?? "depts";
  const [creating, setCreating] = useState(false);
  const set = (k: string, v: string | null) => { const n = new URLSearchParams(sp); v ? n.set(k, v) : n.delete(k); setSp(n, { replace: true }); };
  return (
    <>
      <PageHeader title="Budget preparation"
        sub={<>From departmental budgets to the company-wide budget. Finance opens a cycle with guidelines, assumptions and ceilings; each department
          costs its items and submits; Finance reviews and recommends; management approves; the approved submissions are consolidated into the draft
          company budget, which is then approved on the Budget page.</>}
        actions={<button onClick={() => setCreating(true)}><Icon name="plus" size={15} /> New budget cycle</button>} />
      <ErrorBox error={list.error} />
      {!list.data ? <Loading /> : !cycles.length ? (
        <div className="card empty-state">
          <h2>No budget cycle yet</h2>
          <p className="muted">Open a cycle for FY {list.data.suggested_label} to let the departments prepare their budgets.</p>
          <button onClick={() => setCreating(true)}><Icon name="plus" size={15} /> Open the FY {list.data.suggested_label} cycle</button>
        </div>
      ) : <>
        <div className="card filters"><div className="filter-row">
          <label className="f">Budget cycle
            <select value={cid} onChange={(e) => set("cycle", e.target.value)}>
              {cycles.map((c) => <option key={c.id} value={c.id}>{c.name} · FY {c.fy_label}{c.status === "CLOSED" ? " (closed)" : ""}</option>)}
            </select></label>
        </div></div>
        <Tabs tabs={[["depts", "Departments"], ["company", "Company budget"], ["setup", "Guidelines, assumptions & ceilings"]]}
          value={tab} onChange={(t) => set("tab", t)} />
        {cid && <Cycle key={cid} cid={cid} tab={tab} onChanged={list.reload} />}
      </>}
      {creating && list.data && <NewCycle d={list.data} onClose={() => setCreating(false)}
        onDone={(id) => { setCreating(false); list.reload(); set("cycle", String(id)); }} />}
    </>
  );
}

function Cycle({ cid, tab, onChanged }: { cid: number; tab: string; onChanged: () => void }) {
  const [include, setInclude] = useState("APPROVED");
  const d = useApi<any>(`/perf/prep/cycles/${cid}?include=${include}`, [cid, include]);
  if (!d.data) return d.error ? <ErrorBox error={d.error} /> : <Loading />;
  const c = d.data.cycle;
  return (
    <>
      <div className="cycle-head">
        <div><b>{c.name}</b> · FY {d.data.fy_label} · {c.status === "OPEN" ? "open" : "closed"}
          {c.deadline && <> · submissions due <b>{new Date(c.deadline).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}</b></>}</div>
        <div className="pipeline">
          {STEPS.map((s) => <span key={s} className={`st-chip st-${s}`}>{d.data.status_counts[s] + (s === "DRAFT" ? d.data.status_counts.RETURNED : 0)} {s === "DRAFT" ? "with departments" : STATUS_LABEL[s].toLowerCase()}</span>)}
        </div>
      </div>
      {tab === "depts" && <Departments d={d.data} />}
      {tab === "company" && <Company d={d.data} include={include} setInclude={setInclude} reload={d.reload} />}
      {tab === "setup" && <Setup d={d.data} reload={() => { d.reload(); onChanged(); }} />}
    </>
  );
}

function Departments({ d }: { d: any }) {
  const cid = d.cycle.id;
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="tbl-wrap">
        <table>
          <thead><tr><th className="l">Department</th><th className="l">Status</th><th>Items</th><th className="l">Operating costs vs ceiling</th>
            <th className="l">Capital (CAPEX) vs ceiling</th><th>Income</th><th>Total asked</th><th>Finance recommends</th><th className="l">Last change</th><th /></tr></thead>
          <tbody>
            {d.submissions.map((s: any) => (
              <tr key={s.dept}>
                <td className="l"><Link to={`/budget/prep/${cid}/${s.dept}`}><b>{s.dept_name}</b></Link></td>
                <td className="l"><StatusChip s={s.status} /></td>
                <td>{s.items || "–"}</td>
                <td className="l"><CeilingBar used={s.by_kind.OPEX ?? 0} ceiling={s.ceiling.OPEX} /></td>
                <td className="l"><CeilingBar used={s.by_kind.CAPEX ?? 0} ceiling={s.ceiling.CAPEX} /></td>
                <td>{s.by_kind.INCOME ? n0(s.by_kind.INCOME) : "–"}</td>
                <td>{n0(s.proposed)}</td>
                <td className={Math.abs(s.recommended - s.proposed) > 0.5 ? "strong" : ""}>{n0(s.recommended)}</td>
                <td className="l muted small-note">{s.updated_by ? `${s.updated_by}, ` : ""}{s.last_action_at ? new Date(s.last_action_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : ""}</td>
                <td><Link className="button secondary small" to={`/budget/prep/${cid}/${s.dept}`}>Open</Link></td>
              </tr>))}
          </tbody>
        </table>
      </div>
      <div className="muted small-note" style={{ padding: "10px 14px" }}>Ceilings cover the department's expense lines (operating costs) and capital lines separately;
        the bar turns amber above 90% and red above 100%. Income lines (water, sewer and other sales) have no ceiling.</div>
    </div>
  );
}

function Company({ d, include, setInclude, reload }: { d: any; include: string; setInclude: (v: string) => void; reload: () => void }) {
  const notify = useNotify();
  const [by] = useBy();
  const [busy, setBusy] = useState(false);
  const [onlyUsed, setOnlyUsed] = useState(false);
  const t = d.totals;
  const tot = (k: string, f: string) => t[k]?.[f] ?? 0;
  const consolidate = async () => {
    setBusy(true);
    try {
      const v: any = await post(`/perf/prep/cycles/${d.cycle.id}/consolidate`, { by, include });
      notify({ tone: "success", title: `${v.name} updated`, text: "Review and approve it on the Budget page." });
      reload();
    } catch (e: any) { notify({ tone: "error", title: "Not consolidated", text: e.message }); }
    finally { setBusy(false); }
  };
  const rows = d.lines.filter((r: any) => !onlyUsed || r.proposed || r.recommended);
  let last = "";
  const cols: [string, string][] = [["prev_actual", "Last year actual"], ["cur_budget", "This year budget"], ["cur_projection", "This year projection"],
    ["proposed", "Departments ask"], ["recommended", "Finance recommends"], ["included", "In the company budget"]];
  return (
    <>
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Income" value={kes(tot("INCOME", "included"))} hint={`this year's budget ${kes(tot("INCOME", "cur_budget"))} · ${pctChange(tot("INCOME", "included"), tot("INCOME", "cur_budget"))}`} />
        <Stat label="Operating costs" value={kes(tot("EXPENSE", "included"))} hint={`this year's budget ${kes(tot("EXPENSE", "cur_budget"))} · ${pctChange(tot("EXPENSE", "included"), tot("EXPENSE", "cur_budget"))}`} />
        <Stat label="Surplus / (deficit)" value={kes(d.surplus.included)} tone={d.surplus.included < 0 ? "bad" : "ok"} hint={`this year's budget ${kes(d.surplus.cur_budget)}`} />
        <Stat label="Capital (CAPEX)" value={kes(tot("CAPEX", "included"))} hint={`this year's budget ${kes(tot("CAPEX", "cur_budget"))}`} />
      </div>
      <div className="card">
        <div className="toolbar" style={{ marginBottom: 10, flexWrap: "wrap", gap: 10 }}>
          <label className="f inline">Include
            <select value={include} onChange={(e) => setInclude(e.target.value)}>
              <option value="APPROVED">Approved submissions</option>
              <option value="REVIEWED">Reviewed and approved</option>
              <option value="ALL">Every submission (preview)</option>
            </select></label>
          <label className="chk"><input type="checkbox" checked={onlyUsed} onChange={(e) => setOnlyUsed(e.target.checked)} /> Only lines with items</label>
          <span className="spacer" />
          {d.version && <Link to={`/budget?fy=${d.cycle.fy}&v=${d.version.id}`} className="muted">Draft budget: <b>{d.version.name}</b> ({d.version.status.toLowerCase()}) ›</Link>}
          <button onClick={consolidate} disabled={busy || d.cycle.status !== "OPEN" || d.version?.status === "APPROVED"}>
            <Icon name="layers" size={15} /> {d.version ? "Refresh the draft company budget" : "Create the draft company budget"}</button>
        </div>
        <div className="tbl-wrap" style={{ maxHeight: "64vh" }}>
          <table>
            <thead><tr><th className="l">Budget line</th>{cols.map(([, l]) => <th key={l}>{l}</th>)}<th>Change on this year</th><th className="l">By department</th></tr></thead>
            <tbody>
              {rows.map((r: any) => {
                const head = `${r.section} › ${r.grp}`;
                const show = head !== last; last = head;
                return (
                  <Fragment key={r.code}>
                    {show && <tr className="sec-row"><td className="l" colSpan={9}>{head}</td></tr>}
                    <tr>
                      <td className="l"><span className="code">{r.code}</span>{r.name}</td>
                      {cols.map(([k]) => <td key={k} className={k === "included" ? "strong" : k === "prev_actual" || k === "cur_projection" ? "muted" : ""}>{r[k] ? n0(r[k]) : "–"}</td>)}
                      <td>{r.included ? pctChange(r.included, r.cur_budget) : "–"}</td>
                      <td className="l small-note">{Object.entries(r.depts).map(([k, v]: any) => <span key={k} className="dchip">{k} {n0(v)}</span>)}</td>
                    </tr>
                  </Fragment>);
              })}
              {(["INCOME", "EXPENSE", "CAPEX"] as const).map((k) => t[k] && (
                <tr key={k} className="total"><td className="l">Total {k === "INCOME" ? "income" : k === "EXPENSE" ? "operating costs" : "capital"}</td>
                  {cols.map(([f]) => <td key={f}>{n0(t[k][f])}</td>)}<td>{pctChange(t[k].included, t[k].cur_budget)}</td><td /></tr>))}
            </tbody>
          </table>
        </div>
        <div className="muted small-note" style={{ marginTop: 10 }}>“In the company budget” adds up the items of the included submissions at Finance's recommended amount
          (or the amount asked where Finance made no change), month by month. <b>Create the draft company budget</b> writes these figures into a draft budget for
          FY {d.fy_label}; approve it on the Budget page. Lines without items stay at zero - add an item for each line that should carry a budget.</div>
      </div>
    </>
  );
}

function Setup({ d, reload }: { d: any; reload: () => void }) {
  const notify = useNotify();
  const c = d.cycle;
  const [form, setForm] = useState<any>({ name: c.name, deadline: c.deadline ?? "", guidelines: c.guidelines ?? "", assumptions: { ...c.assumptions } });
  const [ceil, setCeil] = useState<Record<string, Record<string, string>>>({});
  useEffect(() => setCeil({}), [d]);
  const save = async (extra: any = {}) => {
    try {
      const ceilings: any = {};
      for (const [dept, kinds] of Object.entries(ceil)) for (const [k, v] of Object.entries(kinds)) {
        (ceilings[dept] ??= {})[k] = v === "" ? null : Number(String(v).replace(/,/g, ""));
      }
      const a: any = {};
      for (const [k, v] of Object.entries(form.assumptions)) a[k] = v === "" ? null : Number(v);
      await patch(`/perf/prep/cycles/${c.id}`, { ...form, assumptions: a, ceilings, ...extra });
      notify({ tone: "success", title: "Saved" });
      reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const A: [string, string][] = [["inflation_pct", "Inflation (%)"], ["salary_increment_pct", "Salary increment (%)"], ["tariff_change_pct", "Tariff change (%)"],
    ["connection_growth_pct", "Growth in connections (%)"], ["revenue_growth_pct", "Revenue growth (%)"]];
  return (
    <div className="split2">
      <div className="card">
        <h2>Guidelines and assumptions</h2>
        <label className="f">Name<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label className="f">Submissions due<input type="date" value={form.deadline ?? ""} onChange={(e) => setForm({ ...form, deadline: e.target.value })} /></label>
        <label className="f">Guidelines to departments (the budget circular)
          <textarea rows={6} value={form.guidelines} onChange={(e) => setForm({ ...form, guidelines: e.target.value })} /></label>
        <div className="grid g3" style={{ marginTop: 10 }}>
          {A.map(([k, l]) => <label key={k} className="f">{l}<input type="number" step="0.1" value={form.assumptions[k] ?? ""}
            onChange={(e) => setForm({ ...form, assumptions: { ...form.assumptions, [k]: e.target.value } })} /></label>)}
        </div>
        <p className="muted small-note">Revenue growth and the tariff change are used for the starting figure suggested on income lines; inflation set the starting ceilings.</p>
        <div className="actions">
          <button className="secondary" onClick={() => save({ status: c.status === "OPEN" ? "CLOSED" : "OPEN" })}>{c.status === "OPEN" ? "Close the cycle" : "Re-open the cycle"}</button>
          <button onClick={() => save()}>Save</button>
        </div>
      </div>
      <div className="card">
        <h2>Ceilings by department (KES)</h2>
        <p className="muted small-note">Starting ceilings are this year's budget for the department's lines plus inflation. Change them here; departments see their ceiling while they prepare.</p>
        <table>
          <thead><tr><th className="l">Department</th><th>Operating costs</th><th>Capital</th></tr></thead>
          <tbody>{d.submissions.map((s: any) => (
            <tr key={s.dept}><td className="l">{s.dept_name}</td>
              {(["OPEX", "CAPEX"] as const).map((k) => (
                <td key={k}><input className={`num-in ${ceil[s.dept]?.[k] !== undefined ? "changed" : ""}`}
                  value={ceil[s.dept]?.[k] ?? (d.ceilings[s.dept]?.[k] !== undefined ? String(Math.round(d.ceilings[s.dept][k])) : "")}
                  onChange={(e) => setCeil({ ...ceil, [s.dept]: { ...(ceil[s.dept] ?? {}), [k]: e.target.value } })} /></td>))}
            </tr>))}</tbody>
        </table>
        <div className="actions"><button onClick={() => save()} disabled={!Object.keys(ceil).length}>Save ceilings</button></div>
      </div>
    </div>
  );
}

function NewCycle({ d, onClose, onDone }: { d: any; onClose: () => void; onDone: (id: number) => void }) {
  const notify = useNotify();
  const [by] = useBy();
  const [f, setF] = useState<any>({ fy: d.suggested_fy, name: `Budget ${d.suggested_label}`, deadline: "", guidelines: "", assumptions: { ...d.defaults } });
  const label = (fy: number) => `${fy}/${String(fy + 1).slice(2)}`;
  const go = async () => {
    try {
      const a: any = {};
      for (const [k, v] of Object.entries(f.assumptions)) a[k] = v === "" ? null : Number(v);
      const r: any = await post("/perf/prep/cycles", { ...f, fy: Number(f.fy), assumptions: a, by });
      notify({ tone: "success", title: `${r.name} opened`, text: "Every department now has a draft to fill in." });
      onDone(r.id);
    } catch (e: any) { notify({ tone: "error", title: "Not created", text: e.message }); }
  };
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><h2 style={{ flex: 1 }}>Open a budget cycle</h2><button className="ghost" onClick={onClose}><Icon name="x" /></button></div>
        <div className="grid g3">
          <label className="f">Financial year
            <select value={f.fy} onChange={(e) => setF({ ...f, fy: e.target.value, name: `Budget ${label(Number(e.target.value))}` })}>
              {[d.suggested_fy - 1, d.suggested_fy, d.suggested_fy + 1].map((y) => <option key={y} value={y}>FY {label(y)}</option>)}
            </select></label>
          <label className="f">Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          <label className="f">Submissions due<input type="date" value={f.deadline} onChange={(e) => setF({ ...f, deadline: e.target.value })} /></label>
        </div>
        <label className="f" style={{ marginTop: 10 }}>Guidelines to departments
          <textarea rows={4} value={f.guidelines} placeholder="Priorities for the year, what to include, how to justify items…" onChange={(e) => setF({ ...f, guidelines: e.target.value })} /></label>
        <div className="grid g5" style={{ marginTop: 10 }}>
          {Object.entries(f.assumptions).map(([k, v]: any) => <label key={k} className="f">{k.replace(/_pct$/, " %").replace(/_/g, " ")}
            <input type="number" step="0.1" value={v ?? ""} onChange={(e) => setF({ ...f, assumptions: { ...f.assumptions, [k]: e.target.value } })} /></label>)}
        </div>
        <p className="muted small-note">The chart of accounts (budget lines) comes from the budget in force. Each department gets a draft, and a starting ceiling of
          this year's budget for its lines plus inflation.</p>
        <div className="actions"><button className="ghost" onClick={onClose}>Cancel</button><button onClick={go}>Open the cycle</button></div>
      </div>
    </div>
  );
}

export const useLineIndex = (chart: any[]) => useMemo(() => Object.fromEntries((chart ?? []).map((x: any) => [x.code, x])), [chart]);
