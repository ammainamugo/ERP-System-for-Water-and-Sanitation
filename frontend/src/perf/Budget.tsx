import { Fragment, useMemo, useState } from "react";
import { del, download, patch, post } from "../api";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { compact, dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import ActualsGrid from "./ActualsGrid";
import { ImportButton, MONTHS, useBy, usePeriod } from "./common";

type Pending = Record<number, Record<number, number>>;

export default function BudgetPage() {
  const p = usePeriod();
  const notify = useNotify();
  const m = p.meta;
  const versions = m?.versions ?? [];
  // a version in the address that is not in this year's list (deleted draft, other year) falls back to the budget in force
  const asked = Number(p.sp.get("v")) || null;
  const vid = (asked && versions.some((x: any) => x.id === asked) ? asked : null) ?? (m?.current_version?.id ?? versions[0]?.id ?? null);
  const d = useApi<any>(vid ? `/perf/budget/versions/${vid}` : null, [vid]);
  const changes = useApi<any[]>(vid ? `/perf/budget/versions/${vid}/changes` : null, [vid]);
  const [tab, setTab] = useState("lines");
  const [dept, setDept] = useState("");
  const [pending, setPending] = useState<Pending>({});
  const [reason, setReason] = useState("");
  const [by, setBy] = useBy();
  const [modal, setModal] = useState<"" | "revise" | "approve" | "add">("");
  const v = d.data?.version;
  const draft = v?.status === "DRAFT";
  const lock = d.data?.locked_before ?? 0;
  const reload = () => { d.reload(); changes.reload(); p.metaState.reload(); };

  const lines = useMemo(() => (d.data?.lines ?? []).filter((l: any) => !dept || l.dept === dept), [d.data, dept]);
  const groups = useMemo(() => {
    const out: [string, any[]][] = [];
    for (const l of lines) {
      const k = `${l.section} › ${l.grp}`;
      if (!out.length || out[out.length - 1][0] !== k) out.push([k, []]);
      out[out.length - 1][1].push(l);
    }
    return out;
  }, [lines]);
  const nPending = Object.values(pending).reduce((a, x) => a + Object.keys(x).length, 0);
  const totals = (ls: any[], i: number) => ls.reduce((a, l) => a + (pending[l.id]?.[i] ?? l.months[i]), 0);

  const savePending = async () => {
    if (!reason.trim()) { notify({ tone: "warning", title: "Give a reason for the changes" }); return; }
    try {
      for (const [id, ch] of Object.entries(pending)) await patch(`/perf/budget/lines/${id}`, { months: ch, reason, by });
      notify({ tone: "success", title: `${nPending} change(s) saved` });
      setPending({}); setReason(""); reload();
    } catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  const removeDraft = async () => {
    if (!v || !confirm(`Delete the draft "${v.name}"? Its lines and targets are removed.`)) return;
    try { await del(`/perf/budget/versions/${v.id}`); notify({ tone: "success", title: "Draft deleted" }); p.set({ v: null }); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Could not delete", text: e.message }); }
  };

  return (
    <>
      <PageHeader title="Budget"
        sub={<>The approved budget for each financial year, line by line and month by month, with its mid-year revisions. A revision
          starts from the budget in force and changes it from its effective month; earlier months keep their figures. Every change
          is logged with the reason and who made it.</>} />
      {m && (
        <div className="card filters">
          <div className="filter-row">
            <label className="f">Financial year
              <select value={m.fy} onChange={(e) => p.set({ fy: e.target.value, v: null })}>
                {m.fys.map((y) => <option key={y.fy} value={y.fy}>FY {y.label}</option>)}
              </select>
            </label>
            <div className="f"><span>Version</span>
              <div className="ver-list">
                {versions.map((x: any) => (
                  <button key={x.id} className={`ver ${x.id === vid ? "on" : ""}`} onClick={() => { setPending({}); p.set({ v: x.id }); }}>
                    <b>{x.name}</b><span className={`st st-${x.status.toLowerCase()}`}>{x.status === "APPROVED" ? "in force" : x.status.toLowerCase()}</span>
                    {x.kind === "REVISED" && <span className="muted">from {MONTHS[(new Date(x.effective_month).getMonth() + 6) % 12]}</span>}
                  </button>))}
              </div>
            </div>
            <label className="f">Department
              <select value={dept} onChange={(e) => setDept(e.target.value)}>
                <option value="">All</option>
                {m.departments.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}
              </select>
            </label>
          </div>
        </div>
      )}
      <ErrorBox error={d.error} />
      {v && (
        <div className="ver-bar">
          <div>
            <b>{v.name}</b> · {v.status === "APPROVED" ? "approved" : v.status.toLowerCase()}
            {v.approved_at && <> on {dateTime(v.approved_at)}{v.approved_by && ` by ${v.approved_by}`}</>}
            {v.reference && <> · ref. {v.reference}</>}
            {v.kind === "REVISED" && <> · takes effect {new Date(v.effective_month).toLocaleDateString("en-GB", { month: "long", year: "numeric" })}</>}
            {v.notes && <div className="muted small-note">{v.notes}</div>}
          </div>
          <div className="row-actions">
            <button className="secondary" onClick={() => download(`/perf/budget/template?version=${v.id}`)}><Icon name="download" size={15} /> Excel</button>
            {draft && <ImportButton label="Import Excel" path="/perf/budget/import" fields={{ version: v.id }} onDone={reload} />}
            {draft && <button className="secondary" onClick={() => setModal("add")}><Icon name="plus" size={15} /> Add line</button>}
            {draft && <button className="danger secondary" onClick={removeDraft}>Delete draft</button>}
            {draft && <button onClick={() => setModal("approve")}><Icon name="check" size={15} /> Approve</button>}
            {v.status === "APPROVED" && v.id === m?.current_version?.id && <button onClick={() => setModal("revise")}><Icon name="edit" size={15} /> Start mid-year revision</button>}
          </div>
        </div>
      )}
      <Tabs tabs={[["lines", "Budget lines"], ["compare", `Changes against previous version${d.data?.compare?.length ? ` (${d.data.compare.length})` : ""}`],
        ["log", "Change log"], ["actuals", "Actuals (data entry)"]]} value={tab} onChange={setTab} />
      {tab === "actuals" && m && <>
        <div className="info">Actuals for each budget line, month by month. Lines marked <span className="ktag k-auto">sys</span> come from the
          billing data; the rest (mostly expenditure from the ERP) are typed in here or imported from the template — for one month, with a
          day-by-day grid, or for the whole year.</div>
        <ActualsGrid kind="lines" fy={m.fy} month={m.reporting_month} />
      </>}
      {tab === "lines" && (d.loading && !d.data ? <Loading /> : (
        <>
          {draft && <div className="info">This is a draft: click a month to change it{lock ? ` (from ${MONTHS[lock]} - earlier months are locked)` : ""}.
            Changes are saved together with a reason.</div>}
          <div className="card" style={{ padding: 0 }}>
            <div className="tbl-wrap budget-tbl">
              <table>
                <thead><tr><th className="l">Line</th>{MONTHS.map((x, i) => <th key={x} className={i < lock ? "locked" : ""}>{x}</th>)}
                  <th>Total</th><th>Actual to date</th><th>Used</th></tr></thead>
                <tbody>
                  {groups.map(([g, ls]) => (
                    <Fragment key={g}>
                      <tr className="sec-row"><td className="l" colSpan={16}>{g}</td></tr>
                      {ls.map((l: any) => {
                        const act = (d.data.actuals[l.code] ?? []).reduce((a: number, x: any) => a + (x ?? 0), 0);
                        const tot = l.months.reduce((a: number, x: number, i: number) => a + (pending[l.id]?.[i] ?? x), 0);
                        return (
                          <tr key={l.id}>
                            <td className="l"><span className="code">{l.code}</span>{l.name}<span className="muted dept-tag">{l.dept}</span>
                              {l.auto_source && <span className="ktag k-auto" title="Actuals come from the billing data">sys</span>}</td>
                            {l.months.map((x: number, i: number) => (
                              <BudgetCell key={i} value={pending[l.id]?.[i] ?? x} changed={pending[l.id]?.[i] !== undefined}
                                editable={draft && i >= lock}
                                onChange={(nv) => setPending((pd) => {
                                  const cp = { ...pd, [l.id]: { ...(pd[l.id] ?? {}) } };
                                  if (Math.abs(nv - x) < 1e-9) delete cp[l.id][i]; else cp[l.id][i] = nv;
                                  if (!Object.keys(cp[l.id]).length) delete cp[l.id];
                                  return cp;
                                })} />))}
                            <td className="b">{n0(tot)}</td>
                            <td>{n0(act)}</td>
                            <td className="muted">{tot ? `${Math.round((act / tot) * 100)}%` : "–"}</td>
                          </tr>
                        );
                      })}
                      <tr className="sub-row"><td className="l">Total</td>{MONTHS.map((_, i) => <td key={i}>{compact(totals(ls, i))}</td>)}
                        <td className="b">{n0(MONTHS.reduce((a, _, i) => a + totals(ls, i), 0))}</td><td /><td /></tr>
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          {nPending > 0 && (
            <div className="save-bar">
              <span>{nPending} unsaved change(s)</span>
              <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason for the change (required)" style={{ flex: 1 }} />
              <input value={by} onChange={(e) => setBy(e.target.value)} placeholder="Your name" style={{ width: 150 }} />
              <button className="ghost" onClick={() => setPending({})}>Discard</button>
              <button onClick={savePending}>Save changes</button>
            </div>
          )}
        </>
      ))}
      {tab === "compare" && (
        <div className="card">
          {!d.data?.compare?.length ? <div className="muted">No differences{v?.parent_id ? " from the version it replaces" : " (this is an original budget)"}.</div> : (
            <div className="tbl-wrap"><table>
              <thead><tr><th className="l">Line</th><th>Before</th><th>After</th><th>Change</th></tr></thead>
              <tbody>{d.data.compare.map((c: any) => (
                <tr key={c.code}><td className="l"><span className="code">{c.code}</span>{c.name}</td><td>{n0(c.before)}</td><td>{n0(c.after)}</td>
                  <td className={c.change > 0 ? "up" : "down"}>{c.change > 0 ? "+" : ""}{n0(c.change)}</td></tr>))}</tbody>
            </table></div>)}
        </div>
      )}
      {tab === "log" && (
        <div className="card">
          {!changes.data?.length ? <div className="muted">No changes recorded for this version.</div> : (
            <div className="tbl-wrap"><table>
              <thead><tr><th className="l">When</th><th className="l">Line</th><th className="l">Month</th><th>Old</th><th>New</th><th className="l">Reason</th><th className="l">By</th></tr></thead>
              <tbody>{changes.data.map((c: any) => (
                <tr key={c.id}><td className="l">{dateTime(c.changed_at)}</td><td className="l">{c.code}</td>
                  <td className="l">{c.month ? new Date(c.month).toLocaleDateString("en-GB", { month: "short", year: "numeric" }) : "–"}</td>
                  <td>{c.old_value !== null ? n0(c.old_value) : ""}</td><td>{c.new_value !== null ? n0(c.new_value) : ""}</td>
                  <td className="l wrap">{c.reason}</td><td className="l">{c.changed_by}</td></tr>))}</tbody>
            </table></div>)}
        </div>
      )}
      {modal === "revise" && v && <ReviseModal v={v} months={m!.months} by={by} onClose={() => setModal("")}
        onDone={(nv) => { setModal(""); p.set({ v: nv.id }); reload(); notify({ tone: "success", title: "Revision started", text: "Change the lines from the effective month, then approve it." }); }} />}
      {modal === "approve" && v && <ApproveModal v={v} by={by} onClose={() => setModal("")}
        onDone={() => { setModal(""); reload(); notify({ tone: "success", title: `${v.name} approved`, text: "Dashboards and reports now use it." }); }} />}
      {modal === "add" && v && <AddLineModal v={v} lock={lock} depts={m!.departments} by={by} onClose={() => setModal("")}
        onDone={() => { setModal(""); reload(); }} />}
    </>
  );
}

function BudgetCell({ value, editable, changed, onChange }: { value: number; editable: boolean; changed: boolean; onChange: (v: number) => void }) {
  const [edit, setEdit] = useState<string | null>(null);
  if (!editable) return <td className="locked-cell">{compact(value)}</td>;
  if (edit !== null) {
    return <td className="edit-cell"><input autoFocus value={edit} onChange={(e) => setEdit(e.target.value)}
      onBlur={() => { const x = Number(edit.replace(/,/g, "")); if (!Number.isNaN(x)) onChange(x); setEdit(null); }}
      onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") setEdit(null); }} /></td>;
  }
  return <td className={`editable ${changed ? "changed" : ""}`} onClick={() => setEdit(String(Math.round(value * 100) / 100))} title={n0(value)}>{compact(value)}</td>;
}

function ReviseModal({ v, months, by, onClose, onDone }: { v: any; months: string[]; by: string; onClose: () => void; onDone: (v: any) => void }) {
  const today = new Date().toISOString().slice(0, 7);
  const next = months.find((x) => x.slice(0, 7) > today) ?? months[6];
  const [f, setF] = useState({ name: `Mid-year revision ${new Date(next).toLocaleDateString("en-GB", { month: "short", year: "numeric" })}`, effective_month: next, reason: "" });
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    try { onDone(await post(`/perf/budget/versions/${v.id}/revise`, { ...f, by })); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="modal-back" onClick={onClose}><div className="modal" onClick={(e) => e.stopPropagation()}>
      <h2>Start a mid-year revision</h2>
      <p className="muted">A copy of <b>{v.name}</b> is made as a draft. Months before the effective month stay as they are; from the
        effective month you can change any line (each change needs a reason), add lines and change KPI targets. Approve the draft to put it in force.</p>
      <ErrorBox error={err} />
      <div className="form-grid">
        <label className="f">Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <label className="f">Takes effect from
          <select value={f.effective_month} onChange={(e) => setF({ ...f, effective_month: e.target.value })}>
            {months.slice(1).map((x, i) => <option key={x} value={x}>{MONTHS[i + 1]} {x.slice(0, 4)}</option>)}
          </select></label>
        <label className="f">Reason / board reference<input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
      </div>
      <div className="actions"><button className="secondary" onClick={onClose}>Cancel</button><button onClick={go}>Create draft revision</button></div>
    </div></div>
  );
}

function ApproveModal({ v, by, onClose, onDone }: { v: any; by: string; onClose: () => void; onDone: () => void }) {
  const [ref, setRef] = useState(v.reference ?? "");
  const [name, setName] = useState(by);
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    try { await post(`/perf/budget/versions/${v.id}/approve`, { reference: ref, by: name }); onDone(); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="modal-back" onClick={onClose}><div className="modal" onClick={(e) => e.stopPropagation()}>
      <h2>Approve {v.name}</h2>
      <p className="muted">Once approved this version is in force: dashboards, the budget monitoring report and the statements use it, and the
        version it replaces is kept for comparison. Approved versions are read-only.</p>
      <ErrorBox error={err} />
      <div className="form-grid">
        <label className="f">Approval reference (e.g. board resolution)<input value={ref} onChange={(e) => setRef(e.target.value)} /></label>
        <label className="f">Approved by<input value={name} onChange={(e) => setName(e.target.value)} /></label>
      </div>
      <div className="actions"><button className="secondary" onClick={onClose}>Cancel</button><button onClick={go}>Approve</button></div>
    </div></div>
  );
}

function AddLineModal({ v, lock, depts, by, onClose, onDone }: { v: any; lock: number; depts: any[]; by: string; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState<any>({ code: "", name: "", section: "EXPENSES", grp: "General expenses", line_type: "EXPENSE", dept: depts[0]?.code, phasing: "calendar", reason: "", amount: "" });
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    const a = Number(f.amount || 0);
    const months = MONTHS.map((_, i) => (i >= lock ? a : 0));
    try { await post(`/perf/budget/versions/${v.id}/lines`, { ...f, months, by }); onDone(); } catch (e: any) { setErr(e.message); }
  };
  const set = (k: string, val: any) => setF({ ...f, [k]: val });
  return (
    <div className="modal-back" onClick={onClose}><div className="modal" onClick={(e) => e.stopPropagation()}>
      <h2>Add a budget line</h2>
      <ErrorBox error={err} />
      <div className="form-grid">
        <label className="f">Code<input value={f.code} onChange={(e) => set("code", e.target.value.toUpperCase())} placeholder="e.g. E-NEWLINE" /></label>
        <label className="f">Name<input value={f.name} onChange={(e) => set("name", e.target.value)} /></label>
        <label className="f">Type<select value={f.line_type} onChange={(e) => set("line_type", e.target.value)}>
          <option value="INCOME">Income</option><option value="EXPENSE">Expense</option><option value="CAPEX">Capital expenditure</option></select></label>
        <label className="f">Section<input value={f.section} onChange={(e) => set("section", e.target.value)} /></label>
        <label className="f">Group<input value={f.grp} onChange={(e) => set("grp", e.target.value)} /></label>
        <label className="f">Department<select value={f.dept} onChange={(e) => set("dept", e.target.value)}>
          {depts.map((d) => <option key={d.code} value={d.code}>{d.name}</option>)}</select></label>
        <label className="f">Monthly amount{lock ? ` (from ${MONTHS[lock]})` : ""}<input value={f.amount} onChange={(e) => set("amount", e.target.value)} /></label>
        <label className="f">Reason<input value={f.reason} onChange={(e) => set("reason", e.target.value)} /></label>
      </div>
      <div className="actions"><button className="secondary" onClick={onClose}>Cancel</button><button onClick={go} disabled={!f.code || !f.name}>Add line</button></div>
    </div></div>
  );
}
