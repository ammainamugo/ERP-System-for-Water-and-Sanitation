import { Fragment, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { download, put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { fmtv, ImportButton, isPct, KindTag, MONTHS, PeriodBar, useBy, usePeriod } from "./common";

export default function DataEntry() {
  const p = usePeriod();
  const dept = p.sp.get("dept") ?? "PROD";
  const [tab, setTab] = useState(p.sp.get("tab") ?? "kpi");
  const m = p.meta;
  const goDaily = (site: string, code?: string) => { p.set({ tab: "daily", site, code: code ?? null }); setTab("daily"); };
  return (
    <>
      <PageHeader title="KPI entry & imports"
        sub={<>Enter the month's figures for each department, by month or day by day, or fill in an Excel template and import it.
          Indicators marked <KindTag kind="auto" /> <KindTag kind="budget" /> <KindTag kind="formula" /> are worked out by the system
          and are greyed out: they cannot be typed in.</>} />
      <PeriodBar p={p}>
        {m && <label className="f">Department
          <select value={dept} onChange={(e) => p.set({ dept: e.target.value, site: null, code: null })}>
            {m.departments.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}
          </select></label>}
      </PeriodBar>
      <Tabs tabs={[["kpi", "KPI figures - month"], ["daily", "KPI figures - day by day"], ["files", "Templates & imports"]]}
        value={tab} onChange={(t) => { setTab(t); p.set({ tab: t }); }} />
      {p.fy && p.month && tab === "kpi" && <MonthEntry fy={p.fy} month={p.month} dept={dept} goDaily={goDaily} />}
      {p.fy && p.month && tab === "daily" && <DailyEntry fy={p.fy} month={p.month} dept={dept}
        site={p.sp.get("site") ?? ""} focus={p.sp.get("code") ?? ""} setSite={(s) => p.set({ site: s || null, code: null })} />}
      {p.fy && tab === "files" && <Files fy={p.fy} dept={dept} month={p.month} versions={m?.versions ?? []} sites={[]} />}
    </>
  );
}

const sectionsOf = (rows: any[]) => {
  const out: [string, any[]][] = [];
  for (const r of rows) {
    if (!out.length || out[out.length - 1][0] !== (r.section ?? "")) out.push([r.section ?? "", []]);
    out[out.length - 1][1].push(r);
  }
  return out;
};
const toNum = (v: string, pct: boolean) => (v.trim() === "" ? null : Number(v.replace(/,/g, "").replace(/%$/, "")) / (pct ? 100 : 1));
const asText = (v: any, pct: boolean) => (v === null || v === undefined ? "" : pct ? String(+(Number(v) * 100).toFixed(4)) : String(v));
const KIND_FROM: Record<string, string> = { auto: "billing data", budget: "budget lines", formula: "formula" };

function MonthEntry({ fy, month, dept, goDaily }: { fy: number; month: string; dept: string; goDaily: (site: string, code?: string) => void }) {
  const notify = useNotify();
  const d = useApi<any>(`/perf/entry?${qs({ fy, month, dept })}`, [fy, month, dept]);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [by, setBy] = useBy();
  const [onlyEntry, setOnlyEntry] = useState(false);
  useEffect(() => setVals({}), [d.data]);
  const changed = Object.keys(vals).length;
  const save = async () => {
    try {
      for (const [code, v] of Object.entries(vals)) {
        const row = d.data.rows.find((r: any) => r.code === code);
        const num = toNum(v, isPct(row?.unit));
        if (num !== null && Number.isNaN(num)) throw new Error(`${row?.name}: "${v}" is not a number`);
        await put(`/perf/kpi/${encodeURIComponent(code)}/actual`, { day: month, value: num, granularity: "M", by });
      }
      notify({ tone: "success", title: `${changed} figure(s) saved` });
      d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  const groups = useMemo(() => sectionsOf((d.data?.rows ?? []).filter((r: any) => !onlyEntry || !r.locked)), [d.data, onlyEntry]);
  if (!d.data) return d.error ? <ErrorBox error={d.error} /> : <Loading />;
  const nEntry = d.data.rows.filter((r: any) => !r.locked).length;
  const nDone = d.data.rows.filter((r: any) => !r.locked && (r.entered !== null || Object.keys(r.daily).length)).length;
  return (
    <>
      <div className="toolbar" style={{ marginBottom: 10 }}>
        <span className="muted"><b>{nDone}</b> of {nEntry} indicators to enter have a figure for this month</span>
        <span className="spacer" />
        <label className="chk"><input type="checkbox" checked={onlyEntry} onChange={(e) => setOnlyEntry(e.target.checked)} /> Only indicators to enter</label>
      </div>
      <div className="card" style={{ padding: 0 }}>
        <div className="tbl-wrap entry-tbl">
          <table>
            <thead><tr><th className="l">Indicator</th><th>Unit</th><th>Target</th><th>Figure in use</th><th>Enter figure</th><th className="l">Day by day</th></tr></thead>
            <tbody>
              {groups.map(([s, rs]) => (
                <Fragment key={s}>
                  <tr className="sec-row"><td className="l" colSpan={5}>{s || "Other"}</td>
                    <td className="l">{rs.some((r: any) => !r.locked) && <button className="linkish" onClick={() => goDaily(s)}>enter this site by day ›</button>}</td></tr>
                  {rs.map((r: any) => {
                    const ndays = Object.keys(r.daily).length;
                    const pct = isPct(r.unit);
                    const shown = vals[r.code] ?? asText(r.entered, pct);
                    return (
                      <tr key={r.code} className={r.locked ? "locked-row" : ""}>
                        <td className="l">{r.name} <KindTag kind={r.kind} /></td>
                        <td className="muted">{r.unit}{pct && !r.locked ? " (type 95 for 95%)" : ""}</td>
                        <td>{fmtv(r.target, r.unit)}</td>
                        <td className={r.entered === null && ndays ? "from-days" : "muted"}>{fmtv(r.value, r.unit)}{r.entered === null && ndays ? <sup className="dmark"> {ndays}d</sup> : null}</td>
                        <td>{r.locked
                          ? <span className="lock-pill" title={`Worked out from the ${KIND_FROM[r.kind]}${r.source?.startsWith("FORMULA:") ? `: ${r.source.slice(8)}` : ""}`}><Icon name="lock" size={12} /> {KIND_FROM[r.kind]}</span>
                          : <input className={`num-in ${vals[r.code] !== undefined ? "changed" : ""}`} value={shown}
                              onChange={(e) => setVals({ ...vals, [r.code]: e.target.value })}
                              placeholder={ndays ? "from days" : ""} />}</td>
                        <td className="l">{!r.locked && <button className="linkish" onClick={() => goDaily(r.section ?? "", r.code)}>
                          {ndays ? `${ndays} day(s) ›` : "by day ›"}</button>}</td>
                      </tr>
                    );
                  })}
                </Fragment>))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="save-bar">
        <span>{changed ? `${changed} unsaved figure(s)` : "Type the month's figures; clear a cell to remove an entered figure. A monthly figure takes precedence over the days."}</span>
        <span style={{ flex: 1 }} />
        <input value={by} onChange={(e) => setBy(e.target.value)} placeholder="Your name" style={{ width: 150 }} />
        <button className="ghost" onClick={() => setVals({})} disabled={!changed}>Discard</button>
        <button onClick={save} disabled={!changed}>Save</button>
      </div>
    </>
  );
}

/** Day-by-day entry for one site at a time: indicators of the site down the side, the days across, and at the end
 *  the month figure the days add up to (sum, average or last value) next to the monthly figure the dashboard uses. */
function DailyEntry({ fy, month, dept, site, focus, setSite }: {
  fy: number; month: string; dept: string; site: string; focus: string; setSite: (s: string) => void;
}) {
  const notify = useNotify();
  const d = useApi<any>(`/perf/entry?${qs({ fy, month, dept })}`, [fy, month, dept]);
  const [vals, setVals] = useState<Record<string, string>>({});   // key: code|day
  const [by, setBy] = useBy();
  useEffect(() => setVals({}), [d.data, site]);
  const entryRows: any[] = useMemo(() => (d.data?.rows ?? []).filter((r: any) => !r.locked), [d.data]);
  const sites: string[] = useMemo(() => [...new Set(entryRows.map((r) => r.section ?? ""))], [entryRows]);
  const cur = site && sites.includes(site) ? site : sites[0] ?? "";
  const rows = entryRows.filter((r) => (r.section ?? "") === cur);
  const days: string[] = d.data?.days ?? [];
  const today = new Date().toISOString().slice(0, 10);
  if (!d.data) return d.error ? <ErrorBox error={d.error} /> : <Loading />;
  if (!entryRows.length) return <div className="card muted">Every indicator of this department is worked out by the system - nothing to enter day by day.</div>;

  const cell = (r: any, day: string) => vals[`${r.code}|${day}`] ?? asText(r.daily[day], isPct(r.unit));
  const monthOf = (r: any) => {
    const pct = isPct(r.unit);
    const nums = days.map((day) => toNum(cell(r, day), pct)).filter((x) => x !== null && !Number.isNaN(x)) as number[];
    if (!nums.length) return null;
    return r.agg === "SUM" ? nums.reduce((a, b) => a + b, 0) : r.agg === "LAST" ? nums[nums.length - 1] : nums.reduce((a, b) => a + b, 0) / nums.length;
  };
  const changed = Object.keys(vals).length;
  const save = async () => {
    try {
      for (const [key, v] of Object.entries(vals)) {
        const [code, day] = key.split("|");
        const r = rows.find((x) => x.code === code);
        const num = toNum(v, isPct(r?.unit));
        if (num !== null && Number.isNaN(num)) throw new Error(`${r?.name} ${day}: "${v}" is not a number`);
        await put(`/perf/kpi/${encodeURIComponent(code)}/actual`, { day, value: num, granularity: "D", by });
      }
      notify({ tone: "success", title: `${changed} daily figure(s) saved`, text: "The month figures on the dashboard now include them." });
      d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="ag-bar">
        <div className="ag-group">
          <label className="f inline">Site
            <select value={cur} onChange={(e) => setSite(e.target.value)} style={{ minWidth: 280 }}>
              {sites.map((s) => {
                const n = entryRows.filter((r) => (r.section ?? "") === s).length;
                return <option key={s} value={s}>{s || "Other"} ({n})</option>;
              })}
            </select></label>
          <span className="muted small-note">{rows.length} indicator{rows.length === 1 ? "" : "s"} to enter at this site · system-worked indicators are left out</span>
        </div>
        <div className="ag-group">
          <button className="secondary" onClick={() => download(`/perf/templates/kpi-actuals?${qs({ dept, fy, month, site: cur })}`)}>
            <Icon name="download" size={15} /> Template for this site</button>
          <ImportButton label="Import" path="/perf/import/kpi-actuals" fields={{ fy, dept, month }} onDone={d.reload} />
        </div>
      </div>
      <div className="tbl-wrap daily-tbl">
        <table>
          <thead><tr>
            <th className="l sticky-col">Indicator</th>
            <th className="month-col">Target</th><th className="month-col">Days add up to</th><th className="month-col">Month figure in use</th>
            {days.map((day) => {
              const dt = new Date(day);
              const we = dt.getDay() === 0 || dt.getDay() === 6;
              return <th key={day} className={`${we ? "we" : ""} ${day === today ? "today" : ""}`}>{dt.toLocaleDateString("en-GB", { weekday: "narrow" })}<br />{dt.getDate()}</th>;
            })}
          </tr></thead>
          <tbody>
            {rows.map((r) => {
              const agg = monthOf(r);
              const monthlyEntered = r.entered !== null && r.entered !== undefined;
              return (
                <tr key={r.code} className={r.code === focus ? "focus-row" : ""}>
                  <td className="l sticky-col" title={r.code}>{r.name}<div className="muted small-note">{r.unit} · {r.agg === "SUM" ? "total of days" : r.agg === "AVG" ? "average of days" : "last day"}</div></td>
                  <td className="month-col muted">{fmtv(r.target, r.unit)}</td>
                  <td className="month-col strong">{fmtv(agg, r.unit)}</td>
                  <td className={`month-col ${monthlyEntered ? "warn-text" : ""}`} title={monthlyEntered ? "A monthly figure is entered and takes precedence over the days. Clear it under KPI figures - month to use the days." : "The figure the dashboard uses for the month"}>
                    {fmtv(r.value, r.unit)}{monthlyEntered && <sup className="dmark"> M</sup>}</td>
                  {days.map((day) => {
                    const k = `${r.code}|${day}`;
                    return <td key={day} className="dcell"><input className={vals[k] !== undefined ? "changed" : ""} value={cell(r, day)}
                      onChange={(e) => setVals({ ...vals, [k]: e.target.value })} /></td>;
                  })}
                </tr>);
            })}
          </tbody>
        </table>
      </div>
      <div className="save-bar" style={{ margin: 0, borderRadius: 0 }}>
        <span className="small-note">“Days add up to” becomes the month's figure on the dashboard unless a monthly figure
          (marked M) is entered under KPI figures - month.</span>
        <span style={{ flex: 1 }} />
        <input value={by} onChange={(e) => setBy(e.target.value)} placeholder="Your name" style={{ width: 150 }} />
        <button className="ghost" onClick={() => setVals({})} disabled={!changed}>Discard</button>
        <button onClick={save} disabled={!changed}>Save {changed ? `${changed} figure(s)` : "days"}</button>
      </div>
    </div>
  );
}

export function LineEntry({ fy, month }: { fy: number; month: string }) {
  const notify = useNotify();
  const d = useApi<any>(`/perf/actuals/lines?${qs({ fy })}`, [fy]);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [by, setBy] = useBy();
  const i = d.data ? d.data.months.indexOf(month) : -1;
  useEffect(() => setVals({}), [d.data, month]);
  if (!d.data) return d.error ? <ErrorBox error={d.error} /> : <Loading />;
  const save = async () => {
    try {
      for (const [code, v] of Object.entries(vals)) {
        const num = v.trim() === "" ? null : Number(v.replace(/,/g, ""));
        if (num !== null && Number.isNaN(num)) throw new Error(`${code}: "${v}" is not a number`);
        await put("/perf/budget/actuals", { code, day: month, amount: num, granularity: "M", by });
      }
      notify({ tone: "success", title: `${Object.keys(vals).length} figure(s) saved` });
      d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  let last = "";
  return (
    <>
      <div className="info">Monthly actuals by budget line for {MONTHS[i]} {month.slice(0, 4)} - typically expenditure from the ERP trial
        balance. Revenue lines marked <KindTag kind="auto" /> come from the billing data and are greyed out. Imported figures show in the boxes.</div>
      <div className="toolbar" style={{ marginBottom: 10 }}>
        <span className="spacer" />
        <button className="secondary" onClick={() => download(`/perf/templates/line-actuals?${qs({ fy, month })}`)}><Icon name="download" size={15} /> Template for {MONTHS[i]}</button>
        <ImportButton label={`Import ${MONTHS[i]}`} path="/perf/import/line-actuals" fields={{ fy, month }} onDone={d.reload} />
      </div>
      <div className="card" style={{ padding: 0 }}>
        <div className="tbl-wrap entry-tbl"><table>
          <thead><tr><th className="l">Line</th><th>Budget</th><th>Actual in use</th><th>Enter actual</th></tr></thead>
          <tbody>
            {d.data.rows.map((l: any) => {
              const head = `${l.section} › ${l.grp}`;
              const show = head !== last; last = head;
              const ent = l.entered[i];
              return (
                <Fragment key={l.code}>
                  {show && <tr className="sec-row"><td className="l" colSpan={4}>{head}</td></tr>}
                  <tr className={l.manual ? "" : "locked-row"}>
                    <td className="l"><span className="code">{l.code}</span>{l.name} {!l.manual && <KindTag kind="auto" />}</td>
                    <td>{n0(l.budget[i])}</td>
                    <td className="muted">{n0(l.value[i])}{l.daily[i] > 0 && ent === null && <sup className="dmark"> {l.daily[i]}d</sup>}</td>
                    <td>{l.manual
                      ? <input className={`num-in ${vals[l.code] !== undefined ? "changed" : ""}`} value={vals[l.code] ?? (ent === null || ent === undefined ? "" : String(ent))}
                          onChange={(e) => setVals({ ...vals, [l.code]: e.target.value })} placeholder={l.daily[i] ? "from days" : ""} />
                      : <span className="lock-pill"><Icon name="lock" size={12} /> billing data</span>}</td>
                  </tr>
                </Fragment>);
            })}
          </tbody>
        </table></div>
      </div>
      <div className="save-bar">
        <span>{Object.keys(vals).length ? `${Object.keys(vals).length} unsaved figure(s)` : "Type a figure to set or replace the month's actual; save with an empty box to remove it."}</span>
        <span style={{ flex: 1 }} />
        <input value={by} onChange={(e) => setBy(e.target.value)} placeholder="Your name" style={{ width: 150 }} />
        <button onClick={save} disabled={!Object.keys(vals).length}>Save</button>
      </div>
    </>
  );
}

function Files({ fy, dept, month, versions }: { fy: number; dept: string; month?: string; versions: any[]; sites: string[] }) {
  const drafts = versions.filter((v) => v.status === "DRAFT");
  const [vt, setVt] = useState<number | "">(drafts[0]?.id ?? versions.find((v) => v.status === "APPROVED")?.id ?? "");
  const [tm, setTm] = useState<string>(month ?? "");
  useEffect(() => setTm(month ?? ""), [month]);
  const sel = versions.find((v) => v.id === vt);
  return (
    <div className="files-grid">
      <div className="card">
        <h2>KPI actuals - {dept}</h2>
        <p className="muted">Only the indicators that are typed in are in the template; the system works out the rest. A one-month template has the
          month's column and a day-by-day grid; on import its figures go straight into the entry boxes for that month.</p>
        <label className="f">Template for
          <select value={tm} onChange={(e) => setTm(e.target.value)}>
            {month && <option value={month}>{new Date(month).toLocaleDateString("en-GB", { month: "long", year: "numeric" })} (with days)</option>}
            <option value="">Whole year (a column per month)</option>
          </select></label>
        <div className="row-actions" style={{ marginTop: 10 }}>
          <button className="secondary" onClick={() => download(`/perf/templates/kpi-actuals?${qs({ dept, fy, month: tm || undefined })}`)}><Icon name="download" size={15} /> Download template</button>
          <ImportButton label="Import" path="/perf/import/kpi-actuals" fields={{ fy, dept }} />
        </div>
      </div>
      <div className="card">
        <h2>KPI targets - {dept}</h2>
        <p className="muted">Monthly targets for the department's indicators. Targets can only be imported into a draft (a new budget or a mid-year revision).
          Targets worked out from budget lines, the collection model or a formula are left out.</p>
        <label className="f">Budget version
          <select value={vt} onChange={(e) => setVt(Number(e.target.value))}>
            {versions.map((v) => <option key={v.id} value={v.id}>{v.name} ({v.status.toLowerCase()})</option>)}
          </select></label>
        <div className="row-actions" style={{ marginTop: 10 }}>
          <button className="secondary" disabled={!vt} onClick={() => download(`/perf/templates/kpi-targets?${qs({ dept, version: vt })}`)}><Icon name="download" size={15} /> Download template</button>
          {sel?.status === "DRAFT" ? <ImportButton label="Import" path="/perf/import/kpi-targets" fields={{ version: vt }} />
            : <span className="muted small-note">Start a revision under Budget to import changed targets.</span>}
        </div>
      </div>
      <div className="card">
        <h2>Budget actuals, budget lines and opening balances</h2>
        <p className="muted">Budget figures are kept in the Budget module: budget-line actuals (ERP expenditure) under
          <Link to="/budget/actuals"> Budget › Budget actuals</Link>, the whole budget on the <Link to="/budget">Budget</Link> page and the opening
          balance sheet under Financial statements › Opening balances.</p>
      </div>
    </div>
  );
}
