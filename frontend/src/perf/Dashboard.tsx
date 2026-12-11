import { useMemo, useState } from "react";
import { normalizeUnit } from "../units";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { compact } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import ActualsGrid from "./ActualsGrid";
import { fmtPi, fmtv, isPct, KindTag, MONTHS, PeriodBar, PiCell, Rag, ragText, useBy, usePeriod } from "./common";

export default function PerfDashboard() {
  const { dept = "FIN" } = useParams();
  const nav = useNavigate();
  const p = usePeriod();
  const [filter, setFilter] = useState<"all" | "red" | "amber" | "green" | "none">("all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const query = qs({ fy: p.fy, month: p.month, version: p.version });
  const d = useApi<any>(p.fy && p.month ? `/perf/dashboard/${dept}?${query}` : null, [dept, query]);
  const depts = p.meta?.departments ?? [];
  const deptName = depts.find((x) => x.code === dept)?.name ?? dept;

  const rows = useMemo(() => {
    const r = (d.data?.rows ?? []) as any[];
    return r.filter((x) => (filter === "all" || (x.m_rag ?? "none") === filter)
      && (!q || `${x.name} ${x.ref} ${x.code}`.toLowerCase().includes(q.toLowerCase())));
  }, [d.data, filter, q]);
  const sections = useMemo(() => {
    const out: [string, any[]][] = [];
    for (const r of rows) {
      const s = r.section || "";
      if (!out.length || out[out.length - 1][0] !== s) out.push([s, []]);
      out[out.length - 1][1].push(r);
    }
    return out;
  }, [rows]);
  const c = d.data?.counts;
  const tab = p.sp.get("tab") === "actuals" ? "actuals" : "dash";

  return (
    <>
      <PageHeader title={`${deptName} dashboard`}
        sub={<>Target and actual for the month and for the year so far. Green: on or better than target; amber: within the tolerance
          (10% unless set otherwise); red: further off. For indicators marked ↓ lower is better. Click an indicator for its trend,
          daily figures and comments.</>}
        actions={<button className="secondary" onClick={() => download(`/perf/pack?${qs({ fy: p.fy, month: p.month })}`)}>
          <Icon name="download" size={15} /> Management pack</button>} />
      <div className="dept-tabs">
        {depts.map((x) => <button key={x.code} className={x.code === dept ? "on" : ""}
          onClick={() => nav(`/perf/dash/${x.code}?${p.sp.toString()}`)}>{x.name}</button>)}
      </div>
      <div className="view-tabs">
        <button className={tab === "dash" ? "on" : ""} onClick={() => p.set({ tab: null })}>Dashboard</button>
        <button className={tab === "actuals" ? "on" : ""} onClick={() => p.set({ tab: "actuals" })}>Actuals (data entry)</button>
      </div>
      {tab === "actuals" ? <>
        <PeriodBar p={p} withVersion monthLabel="Template month" />
        {p.fy && p.month && <ActualsGrid key={`${dept}|${p.fy}|${p.month}`} kind="kpi" dept={dept} fy={p.fy} version={p.version} month={p.month} />}
      </> : <>
      <PeriodBar p={p} withVersion>
        <label className="f">Find<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="indicator…" /></label>
        <div className="f"><span>Show</span>
          <div className="seg">
            {(["all", "red", "amber", "green", "none"] as const).map((k) => (
              <button key={k} className={filter === k ? "on" : ""} onClick={() => setFilter(k)}>
                {k === "all" ? "All" : k === "none" ? "No data" : k[0].toUpperCase() + k.slice(1)}
                {c && k !== "all" ? ` (${c[k]})` : ""}</button>))}
          </div>
        </div>
      </PeriodBar>
      <ErrorBox error={d.error} />
      {c && (
        <div className="rag-summary">
          {(["green", "amber", "red", "none"] as const).map((k) => (
            <button key={k} className={`rag-tile t-${k} ${filter === k ? "on" : ""}`} onClick={() => setFilter(filter === k ? "all" : k)}>
              <b>{c[k]}</b><span>{ragText(k === "none" ? null : k)}</span></button>))}
          {d.data?.version && <div className="muted small-note">Targets: {d.data.version.name}. Figures to {MONTHS[(new Date(d.data.month).getMonth() + 6) % 12]}
            {" "}{String(d.data.month).slice(0, 4)}.</div>}
        </div>
      )}
      {d.loading && !d.data ? <Loading /> : (
        <div className="card" style={{ padding: 0 }}>
          <div className="tbl-wrap dash-tbl">
            <table>
              <thead>
                <tr><th className="l" rowSpan={2}>Indicator</th><th rowSpan={2}>Unit</th>
                  <th colSpan={4} className="grp-h">Month</th><th colSpan={4} className="grp-h">Year to date</th>
                  <th rowSpan={2}>Last year<br />(month)</th><th rowSpan={2}></th></tr>
                <tr><th>Target</th><th>Actual</th><th>Index</th><th></th><th>Target</th><th>Actual</th><th>Index</th><th></th></tr>
              </thead>
              <tbody>
                {sections.map(([s, rs]) => [
                  <tr key={`s-${s}`} className="sec-row"><td colSpan={12} className="l">{s || "Other"}</td></tr>,
                  ...rs.map((r: any) => (
                    <tr key={r.code} className="click" onClick={() => setOpen(r.code)}>
                      <td className="l ind">
                        <span className="ref">{r.ref}</span>{r.name}
                        {r.polarity === "L" && <span className="lower" title="Lower is better">↓</span>}
                        <KindTag kind={r.entered ? "entered" : r.kind} />
                      </td>
                      <td className="muted">{normalizeUnit(r.unit)}</td>
                      <td>{fmtv(r.m_target, r.unit)}</td><td className="act">{fmtv(r.m_actual, r.unit)}</td>
                      <PiCell pi={r.m_pi} rag={r.m_rag} /><td className="dotc"><Rag rag={r.m_rag} /></td>
                      <td>{fmtv(r.c_target, r.unit)}</td><td className="act">{fmtv(r.c_actual, r.unit)}</td>
                      <PiCell pi={r.c_pi} rag={r.c_rag} /><td className="dotc"><Rag rag={r.c_rag} /></td>
                      <td className="muted">{fmtv(r.prev_month, r.unit)}</td>
                      <td>{(r.comment || r.action) && <span title={[r.comment, r.action && `Action: ${r.action}`].filter(Boolean).join("\n")}>💬</span>}</td>
                    </tr>)),
                ])}
                {!rows.length && <tr><td colSpan={12} className="l muted">No indicators match.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}
      </>}
      {open && <KpiDrawer code={open} fy={p.fy!} month={p.month} version={p.version} onClose={() => { setOpen(null); d.reload(); }} />}
    </>
  );
}

export function KpiDrawer({ code, fy, month, version, onClose }: { code: string; fy: number; month: string; version?: string; onClose: () => void }) {
  const notify = useNotify();
  const k = useApi<any>(`/perf/kpi/${encodeURIComponent(code)}?${qs({ fy, month, version })}`, [code, fy, month, version]);
  const [note, setNote] = useState<{ comment: string; action: string } | null>(null);
  const [val, setVal] = useState("");
  const [by, setBy] = useBy();
  const x = k.data;
  const unit = x?.def.unit;
  const scale = (v: any) => (v === null || v === undefined ? null : isPct(unit) ? Number(v) * 100 : Number(v));
  const monthly = useMemo(() => x ? x.months.map((m: string, i: number) => ({
    m: MONTHS[i], target: scale(x.target[i]), actual: scale(x.actual[i]), prev: scale(x.prev_actual[i]),
    ctarget: scale(x.cum_target[i]), cactual: scale(x.cum_actual[i]), rag: x.rag[i] })) : [], [x]);
  const daily = useMemo(() => x ? x.daily.map((r: any) => ({ d: Number(r.day.slice(8, 10)), target: scale(r.target),
    actual: scale(r.actual), mtdT: scale(r.mtd_target), mtdA: scale(r.mtd_actual) })) : [], [x]);
  const cur = x?.notes?.find((n: any) => n.month.slice(0, 10) === String(month).slice(0, 10));
  const editing = note ?? { comment: cur?.comment ?? "", action: cur?.action ?? "" };
  const saveNote = async () => {
    try { await put(`/perf/kpi/${encodeURIComponent(code)}/note`, { month, ...editing, by }); notify({ tone: "success", title: "Comment saved" }); setNote(null); k.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  const saveVal = async (clear = false) => {
    const v = clear ? null : (isPct(unit) && val.trim() !== "" ? Number(val) / 100 : val.trim() === "" ? null : Number(val));
    try { await put(`/perf/kpi/${encodeURIComponent(code)}/actual`, { day: month, value: v, granularity: "M", by }); setVal(""); k.reload();
      notify({ tone: "success", title: clear ? "Entered figure removed" : "Figure saved" }); }
    catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  const tick = (v: any) => (isPct(unit) ? `${Number(v).toFixed(0)}%` : compact(v));
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide" onClick={(e) => e.stopPropagation()}>
        {!x ? <Loading /> : <>
          <div className="modal-head">
            <div style={{ flex: 1 }}>
              <h2 style={{ marginBottom: 2 }}>{x.def.name} <span className="muted" style={{ fontWeight: 400 }}>({unit || "–"})</span></h2>
              <div className="muted small-note">
                {x.def.polarity === "L" ? "Lower is better" : "Higher is better"} · amber within {Math.round((1 - x.def.tolerance) * 100)}% ·
                adds up as {x.def.agg === "SUM" ? "a total" : x.def.agg === "AVG" ? "an average" : "the latest figure"} ·
                actual: {x.def.actual_source ?? "entered"} · target: {x.def.target_source ?? "entered"}
              </div>
            </div>
            <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
          </div>
          <div className="kpi-cards">
            <div><span>Month target</span><b>{fmtv(x.row.m_target, unit)}</b></div>
            <div><span>Month actual</span><b>{fmtv(x.row.m_actual, unit)}</b></div>
            <div className={`t-${x.row.m_rag ?? "none"}`}><span>Index</span><b>{fmtPi(x.row.m_pi)}</b></div>
            <div><span>Year-to-date target</span><b>{fmtv(x.row.c_target, unit)}</b></div>
            <div><span>Year-to-date actual</span><b>{fmtv(x.row.c_actual, unit)}</b></div>
            <div className={`t-${x.row.c_rag ?? "none"}`}><span>Index</span><b>{fmtPi(x.row.c_pi)}</b></div>
          </div>
          <h3>Month by month</h3>
          <div style={{ height: 230 }}>
            <ResponsiveContainer>
              <ComposedChart data={monthly} margin={{ left: 8, right: 8, top: 6 }}>
                <CartesianGrid stroke="#eef1f5" vertical={false} />
                <XAxis dataKey="m" tick={{ fontSize: 12 }} />
                <YAxis tickFormatter={tick} tick={{ fontSize: 11 }} width={58} />
                <Tooltip formatter={(v: any) => (v === null ? "–" : isPct(unit) ? `${Number(v).toFixed(1)}%` : Number(v).toLocaleString("en-KE", { maximumFractionDigits: 2 }))} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="actual" name="Actual" fill="#0f7b8a" isAnimationActive={false} radius={[3, 3, 0, 0]} />
                <Line dataKey="target" name="Target" stroke="#13294b" strokeWidth={2} dot={false} isAnimationActive={false} />
                <Line dataKey="prev" name="Last year" stroke="#98a2b3" strokeDasharray="4 3" dot={false} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <h3>Day by day - {new Date(month).toLocaleDateString("en-GB", { month: "long", year: "numeric" })}
            <span className="muted" style={{ textTransform: "none", fontWeight: 400 }}> · target spread: {x.phasing}
              {x.daily_source ? ` · actuals: ${x.daily_source}` : " · no daily figures"}</span></h3>
          <div style={{ height: 200 }}>
            <ResponsiveContainer>
              <ComposedChart data={daily} margin={{ left: 8, right: 8, top: 6 }}>
                <CartesianGrid stroke="#eef1f5" vertical={false} />
                <XAxis dataKey="d" tick={{ fontSize: 11 }} />
                <YAxis tickFormatter={tick} tick={{ fontSize: 11 }} width={58} />
                <Tooltip formatter={(v: any) => (v === null ? "–" : isPct(unit) ? `${Number(v).toFixed(1)}%` : Number(v).toLocaleString("en-KE", { maximumFractionDigits: 0 }))}
                  labelFormatter={(l) => `Day ${l}`} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="actual" name="Day actual" fill="#7cc4cc" isAnimationActive={false} />
                {x.def.agg === "SUM" && <Line dataKey="mtdT" name="Month-to-date target" stroke="#13294b" dot={false} isAnimationActive={false} />}
                {x.def.agg === "SUM" && <Line dataKey="mtdA" name="Month-to-date actual" stroke="#0f7b8a" strokeWidth={2} dot={false} isAnimationActive={false} connectNulls={false} />}
                {x.def.agg !== "SUM" && <Line dataKey="target" name="Target" stroke="#13294b" dot={false} isAnimationActive={false} />}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div className="split2">
            <div>
              <h3>Comment and action for the month</h3>
              <label className="f">Comment<textarea rows={3} value={editing.comment} onChange={(e) => setNote({ ...editing, comment: e.target.value })} /></label>
              <label className="f" style={{ marginTop: 8 }}>Action<textarea rows={2} value={editing.action} onChange={(e) => setNote({ ...editing, action: e.target.value })} /></label>
              <div className="actions" style={{ justifyContent: "flex-start" }}>
                <label className="f" style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>By <input value={by} onChange={(e) => setBy(e.target.value)} style={{ width: 140 }} /></label>
                <button onClick={saveNote} disabled={!note}>Save comment</button>
              </div>
            </div>
            <div>
              <h3>Enter the month's figure</h3>
              {x.kind === "entered" ? <>
                <div className="muted small-note">This indicator is entered by the department.
                  {x.row.entered && " An entered figure is in use for this month."}</div>
                <div className="actions" style={{ justifyContent: "flex-start" }}>
                  <input value={val} onChange={(e) => setVal(e.target.value)} placeholder={isPct(unit) ? "e.g. 95 (%)" : "figure"} style={{ width: 150 }} />
                  <button onClick={() => saveVal()} disabled={val.trim() === ""}>Save</button>
                  {x.row.entered && <button className="secondary" onClick={() => saveVal(true)}>Remove entered figure</button>}
                </div>
              </> : <div className="locked-note"><Icon name="lock" size={14} /> Worked out by the system from {x.kind === "auto" ? "the billing data" : x.kind === "budget" ? "the budget lines" : "a formula"}
                {x.def.actual_source?.startsWith("FORMULA:") && <> (<code>{x.def.actual_source.slice(8)}</code>)</>}; it cannot be typed in.</div>}
              <div className="muted small-note" style={{ marginTop: 8 }}>For daily figures and bulk entry use <Link to={`/perf/entry?dept=${x.def.dept}&month=${month}`}>Data entry</Link>.</div>
            </div>
          </div>
          {x.notes?.length > 0 && <>
            <h3>Earlier comments</h3>
            <div className="tbl-wrap" style={{ maxHeight: 180 }}>
              <table><tbody>{x.notes.map((n: any) => (
                <tr key={n.month}><td className="l">{new Date(n.month).toLocaleDateString("en-GB", { month: "short", year: "numeric" })}</td>
                  <td className="l wrap">{n.comment}{n.action && <><br /><b>Action:</b> {n.action}</>}</td>
                  <td className="muted">{n.updated_by}</td></tr>))}</tbody></table>
            </div>
          </>}
        </>}
      </div>
    </div>
  );
}
