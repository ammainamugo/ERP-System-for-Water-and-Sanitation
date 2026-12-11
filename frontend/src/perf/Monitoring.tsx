import { useMemo, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { compact, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { fmtPi, PeriodBar, useBy, usePeriod } from "./common";

export default function Monitoring() {
  const p = usePeriod();
  const notify = useNotify();
  const q = qs({ fy: p.fy, month: p.month, version: p.version });
  const d = useApi<any>(p.fy && p.month ? `/perf/monitoring?${q}` : null, [q]);
  const [by] = useBy();
  const [edit, setEdit] = useState<{ code: string; text: string } | null>(null);
  const [daily, setDaily] = useState<string | null>(null);
  const [showOrig, setShowOrig] = useState(true);
  const r = d.data;
  const saveComment = async () => {
    if (!edit) return;
    try { await put("/perf/monitoring/comment", { code: edit.code, month: p.month, comment: edit.text, by }); setEdit(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  const orig = r?.has_original && showOrig;
  const mlabel = p.month ? new Date(p.month).toLocaleDateString("en-GB", { month: "long", year: "numeric" }) : "";

  return (
    <>
      <PageHeader title="Budget monitoring"
        sub={<>Income and expenditure against budget for the month and accumulated from July, line by line, with comments - the monthly
          management format. Revenue lines come from the billing data; other actuals are entered or imported from the ERP
          (Data entry › Budget actuals). Green: on or better than budget; amber: within 10%; red: more than 10% adverse.</>}
        actions={<button onClick={() => download(`/perf/monitoring/export?${q}`)}><Icon name="download" size={15} /> Export Excel</button>} />
      <PeriodBar p={p} withVersion>
        {r?.has_original && <label className="f check-f"><span>&nbsp;</span>
          <span><input type="checkbox" checked={showOrig} onChange={(e) => setShowOrig(e.target.checked)} /> show original annual budget</span></label>}
      </PeriodBar>
      <ErrorBox error={d.error} />
      {!r ? <Loading /> : (
        <div className="card" style={{ padding: 0 }}>
          <div className="mon-head"><b>{r.version.name}</b> · Monthly: {mlabel} · Accumulated: July until {mlabel}</div>
          <div className="tbl-wrap mon-tbl">
            <table>
              <thead>
                <tr><th className="l" rowSpan={2}>Line</th><th colSpan={4} className="grp-h">{mlabel}</th><th colSpan={4} className="grp-h">Accumulated</th>
                  <th rowSpan={2}>Annual budget</th>{orig && <th rowSpan={2}>Original annual</th>}<th rowSpan={2} className="l">Comments</th></tr>
                <tr><th>Budget</th><th>Actual</th><th>Difference</th><th>%</th><th>Budget</th><th>Actual</th><th>Difference</th><th>%</th></tr>
              </thead>
              <tbody>
                {r.rows.map((x: any, i: number) => {
                  if (x.kind === "section") return <tr key={i} className="sec-row"><td className="l" colSpan={orig ? 12 : 11}>{x.label}</td></tr>;
                  if (x.kind === "header") return <tr key={i} className="grp-row"><td className="l" colSpan={orig ? 12 : 11}>{x.label}</td></tr>;
                  const cls = `mr-${x.kind}`;
                  return (
                    <tr key={i} className={cls}>
                      <td className="l">{x.kind === "line" ? <button className="linkish" onClick={() => setDaily(x.code)} title="Day by day">{x.label}</button> : x.label}
                        {x.auto && <span className="ktag k-auto" title="Actual from the billing data">sys</span>}</td>
                      <td>{n0(x.m_budget)}</td><td className="act">{n0(x.m_actual)}</td>
                      <td className={varCls(x.m_var, x.polarity)}>{n0(x.m_var)}</td><td className={`pi pi-${x.m_rag ?? "none"}`}>{fmtPi(x.m_pct)}</td>
                      <td>{n0(x.y_budget)}</td><td className="act">{n0(x.y_actual)}</td>
                      <td className={varCls(x.y_var, x.polarity)}>{n0(x.y_var)}</td><td className={`pi pi-${x.y_rag ?? "none"}`}>{fmtPi(x.y_pct)}</td>
                      <td>{n0(x.annual)}</td>{orig && <td className="muted">{n0(x.original_annual)}</td>}
                      <td className="l comment-cell">
                        {x.kind === "line" && (edit && edit.code === x.code ? (
                          <span className="comment-edit"><textarea autoFocus rows={2} value={edit.text} onChange={(e) => setEdit({ code: x.code, text: e.target.value })} />
                            <button className="small" onClick={saveComment}>Save</button><button className="small ghost" onClick={() => setEdit(null)}>Cancel</button></span>
                        ) : (
                          <span className="comment" onClick={() => setEdit({ code: x.code, text: x.comment ?? "" })}>
                            {x.comment || <span className="muted add-c">+ comment</span>}</span>))}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {daily && <LineDaily code={daily} fy={p.fy!} month={p.month} version={p.version} onClose={() => setDaily(null)} />}
    </>
  );
}

const varCls = (v: any, pol: string) => (v === null || v === undefined || Math.abs(v) < 1 ? "" : (v > 0) === (pol === "H") ? "fav" : "adv");

function LineDaily({ code, fy, month, version, onClose }: { code: string; fy: number; month: string; version?: string; onClose: () => void }) {
  const d = useApi<any>(`/perf/budget/lines/${code}/daily?${qs({ fy, month, version })}`, [code, month]);
  const rows = useMemo(() => (d.data?.days ?? []).map((x: any) => ({ d: Number(x.day.slice(8, 10)), budget: x.budget, actual: x.actual,
    mb: x.mtd_budget, ma: x.mtd_actual })), [d.data]);
  return (
    <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()}>
      <div className="modal-head"><h2 style={{ flex: 1 }}>{d.data?.line.name ?? code} - day by day</h2>
        <button className="ghost" onClick={onClose}><Icon name="x" /></button></div>
      {!d.data ? <Loading /> : <>
        <div className="muted small-note">Budget spread over the month by "{d.data.line.phasing}". Actuals: {d.data.line.auto_source ? "billing data by invoice date" : "daily figures entered, else the monthly figure spread the same way"}.</div>
        <div style={{ height: 280, marginTop: 10 }}>
          <ResponsiveContainer>
            <ComposedChart data={rows} margin={{ left: 8, right: 8 }}>
              <CartesianGrid stroke="#eef1f5" vertical={false} />
              <XAxis dataKey="d" tick={{ fontSize: 11 }} />
              <YAxis tickFormatter={compact} tick={{ fontSize: 11 }} width={56} />
              <Tooltip formatter={(v: any) => n0(v)} labelFormatter={(l) => `Day ${l}`} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="actual" name="Day actual" fill="#7cc4cc" isAnimationActive={false} />
              <Line dataKey="mb" name="Budget to date" stroke="#13294b" dot={false} isAnimationActive={false} />
              <Line dataKey="ma" name="Actual to date" stroke="#0f7b8a" strokeWidth={2} dot={false} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </>}
    </div></div>
  );
}
