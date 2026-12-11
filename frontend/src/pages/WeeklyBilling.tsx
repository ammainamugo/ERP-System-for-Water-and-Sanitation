import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { compact, kes, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useUploadEvents } from "../uploadQueue";

type Z = Record<string, Record<string, number>>;
const SHEET = ["water", "volume", "avg_water", "levy", "sewer", "sewer_volume", "avg_sewer"];
// fixed categorical order for the report groups
const GCOL: Record<string, string> = { CENTRAL: "#257de0", EASTERN: "#f47230", SOUTHERN: "#00b894", HOPEWELL: "#f2a600", LAKEVIEW: "#6a4ce2" };
const MCLS: Record<string, string> = { water: "t-water", volume: "t-vol", avg_water: "t-water", levy: "t-levy", sewer: "t-sewer", sewer_volume: "t-vol", avg_sewer: "t-sewer" };

const sumZones = (d: Z | undefined, zones: string[], m: string): number => {
  if (!d) return 0;
  if (m === "avg_water") { const a = sumZones(d, zones, "water"), v = sumZones(d, zones, "volume"); return v ? a / v : 0; }
  if (m === "avg_sewer") { const a = sumZones(d, zones, "sewer"), v = sumZones(d, zones, "sewer_volume"); return v ? a / v : 0; }
  return zones.reduce((s, z) => s + (d[z]?.[m] ?? 0), 0);
};
const fmt = (m: string, v: number) => (!v ? "–" : m.startsWith("avg") ? n2(v) : m.includes("volume") ? n2(v) : m === "bills" ? n0(v) : n0(v));

export default function WeeklyBilling() {
  const [sp, setSp] = useSearchParams();
  const fy = sp.get("fy") ?? "";
  const view = sp.get("view") ?? "week";
  const r = useApi<any>(`/weekly${fy ? `?fy=${fy}` : ""}`, [fy]);
  useUploadEvents(() => r.reload());
  const d = r.data;
  const set = (k: string, v: string | null) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n, { replace: true }); };
  const [week, setWeek] = useState<number | null>(null);
  useEffect(() => { if (d) setWeek(d.last_week ?? 1); }, [d?.fy, d?.last_week]);
  const [measure, setMeasure] = useState("water");

  return (
    <>
      <PageHeader title="Weekly billing"
        sub={<>Billing for each week from Friday to Thursday across the financial year, by report group and zone, laid out like the “Weekly report per zone” workbook. {d?.rule}</>}
        actions={<button onClick={() => download(`/weekly/export?fy=${d?.fy ?? ""}&week=${week ?? ""}`)} disabled={!d}><Icon name="upload" size={15} /> Export Excel</button>} />
      <div className="card filters">
        <div className="filter-row">
          <label className="f">Financial year
            <select value={d?.fy ?? ""} onChange={(e) => set("fy", e.target.value)}>
              {[...(d?.fys ?? [])].reverse().map((f: any) => <option key={f.fy} value={f.fy}>FY {f.label} (1 Jul – 30 Jun)</option>)}
            </select></label>
          <div className="f"><span className="ms-label">View</span>
            <div className="seg">
              {[["week", "Week report"], ["weeks", "Week by week"], ["months", "Month by month"], ["compare", "Compare periods"]].map(([k, l]) =>
                <button key={k} className={view === k ? "on" : ""} onClick={() => set("view", k)}>{l}</button>)}
            </div></div>
          {(view === "week" || view === "compare") && d && <div className="f"><span className="ms-label">{view === "compare" ? "Comparing the week" : "Week (Friday – Thursday)"}</span>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <button className="secondary small" disabled={!week || week <= 1} onClick={() => setWeek((week ?? 1) - 1)}>‹</button>
              <select value={week ?? ""} onChange={(e) => setWeek(Number(e.target.value))}>
                {d.weeks.map((w: any) => <option key={w.n} value={w.n}>{w.label} · {w.range}{w.days < 7 ? ` (${w.days} days)` : ""}{d.week_data[w.n] ? "" : " – no bills"}</option>)}
              </select>
              <button className="secondary small" disabled={!week || week >= d.weeks.length} onClick={() => setWeek((week ?? 1) + 1)}>›</button>
            </div></div>}
          {view === "weeks" && d && <label className="f">Measure
            <select value={measure} onChange={(e) => setMeasure(e.target.value)}>
              {d.measures.map((m: any) => <option key={m.key} value={m.key}>{m.label}</option>)}</select></label>}
        </div>
      </div>
      <ErrorBox error={r.error} />
      {!d ? <Loading what="Weekly billing" /> : view === "week" ? <WeekReport d={d} week={week ?? 1} setWeek={setWeek} />
        : view === "weeks" ? <WeekByWeek d={d} measure={measure} openWeek={(n) => { setWeek(n); set("view", "week"); }} />
        : view === "compare" ? <Compare d={d} week={week ?? 1} />
        : <MonthByMonth d={d} />}
    </>
  );
}

function Rows({ d, cols, data, measures }: { d: any; cols: { key: any; label: string; sub?: string; cls?: string }[]; data: (k: any) => Z | undefined; measures: string[] }) {
  const label = (m: string) => d.measures.find((x: any) => x.key === m)?.label ?? m;
  const all = d.groups.flatMap((g: any) => g.zones);
  const cells = (zones: string[], bold = false) => cols.flatMap((c) => measures.map((m) => {
    const v = sumZones(data(c.key), zones, m);
    return <td key={c.key + m} className={`${MCLS[m] ?? ""} ${m.startsWith("avg") ? "rate-cell" : ""} ${bold ? "strong" : ""}`}>{fmt(m, v)}</td>;
  }));
  return (
    <div className="tbl-wrap weekly-tbl">
      <table className="grouped">
        <thead>
          {cols.length > 1 || measures.length > 1 ? <tr className="band">
            <th className="g-acct sticky-band" rowSpan={measures.length > 1 ? 1 : 1}>Scheme / zone</th>
            {cols.map((c) => <th key={c.key} colSpan={measures.length} className={c.cls ?? "g-water"} title={c.sub}>{c.label}{c.sub ? <small className="band-sub">{c.sub}</small> : null}</th>)}
          </tr> : null}
          <tr>
            <th className="l g-acct sticky-col">{cols.length > 1 || measures.length > 1 ? "" : "Scheme / zone"}</th>
            {cols.flatMap((c) => measures.map((m) => <th key={c.key + m} className={`g-${MCLS[m]?.slice(2) ?? "acct"}`}>{label(m)}</th>))}
          </tr>
        </thead>
        <tbody>
          <tr className="sec-row"><td className="l sticky-col" colSpan={1}><b>GLOBAL</b></td>{cols.flatMap((c) => measures.map((m) => <td key={c.key + m}></td>))}</tr>
          {d.groups.map((g: any) => (
            <tr key={g.group} className="grp-row"><td className="l sticky-col"><span className="swatch" style={{ background: GCOL[g.group] ?? "#98a2b3" }} /><b>{g.group}</b></td>{cells(g.zones, true)}</tr>))}
          <tr className="total"><td className="l sticky-col">Total</td>{cells(all, true)}</tr>
          <tr className="sec-row"><td className="l sticky-col"><b>ZONE-WISE</b></td>{cols.flatMap((c) => measures.map((m) => <td key={c.key + m}></td>))}</tr>
          {d.groups.flatMap((g: any) => g.zones.map((z: string) => (
            <tr key={z}><td className="l sticky-col">{z}</td>{cells([z])}</tr>)))}
          <tr className="total"><td className="l sticky-col">TOTAL</td>{cells(all, true)}</tr>
        </tbody>
      </table>
    </div>
  );
}

function WeekReport({ d, week, setWeek }: { d: any; week: number; setWeek: (n: number) => void }) {
  const w = d.weeks.find((x: any) => x.n === week) ?? d.weeks[0];
  const all = d.groups.flatMap((g: any) => g.zones);
  const wd: Z | undefined = d.week_data[w.n];
  const prev: Z | undefined = d.week_data[w.n - 1];
  // financial year to date, up to this week
  const ytd = useMemo(() => {
    const out: Z = {};
    for (const x of d.weeks) {
      if (x.n > w.n) break;
      for (const [z, v] of Object.entries(d.week_data[x.n] ?? {}) as [string, Record<string, number>][]) {
        out[z] ??= {};
        for (const [k, n] of Object.entries(v)) out[z][k] = (out[z][k] ?? 0) + n;
      }
    }
    return out;
  }, [d, w.n]);
  const tot = (z: Z | undefined, m: string) => sumZones(z, all, m);
  const chg = (m: string) => { const a = tot(wd, m), b = tot(prev, m); return b ? (a - b) / b : null; };
  const series = d.weeks.filter((x: any) => x.n <= Math.max(d.last_week ?? 1, w.n)).map((x: any) => ({
    n: x.n, label: x.label, range: x.range, v: tot(d.week_data[x.n], "water") + tot(d.week_data[x.n], "sewer") + tot(d.week_data[x.n], "levy") }));
  const pctTxt = (v: number | null) => (v === null ? "" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)}% vs previous week`);
  return (
    <>
      <div className="grid g6" style={{ marginBottom: 18 }}>
        <Stat label={`Water bill · ${w.label}`} value={kes(tot(wd, "water"))} hint={pctTxt(chg("water")) || w.range} />
        <Stat label="Volume billed" value={`${n0(tot(wd, "volume"))} m³`} hint={`avg tariff ${n2(tot(wd, "avg_water"))}/m³`} />
        <Stat label="Sanitation levy" value={kes(tot(wd, "levy"))} hint={pctTxt(chg("levy"))} />
        <Stat label="Sewer bill" value={kes(tot(wd, "sewer"))} hint={`${n0(tot(wd, "sewer_volume"))} m³ · avg ${n2(tot(wd, "avg_sewer"))}/m³`} />
        <Stat label="Water bills raised" value={n0(tot(wd, "bills"))} hint={`${w.days} day${w.days === 1 ? "" : "s"}: ${w.range}`} />
        <Stat label={`FY ${d.fy_label} to date`} value={kes(tot(ytd, "water") + tot(ytd, "sewer") + tot(ytd, "levy"))} hint="water + sewer + levy" />
      </div>
      <div className="card">
        <h2>Water, sewer & levy billed each week · FY {d.fy_label} <span className="muted" style={{ fontWeight: 400 }}>· click a bar to open that week</span></h2>
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={series} margin={{ left: 0, right: 8 }}>
            <CartesianGrid stroke="#eef1f5" vertical={false} />
            <XAxis dataKey="label" fontSize={10.5} interval={0} tickLine={false} />
            <YAxis tickFormatter={compact} fontSize={11} width={52} axisLine={false} tickLine={false} />
            <Tooltip formatter={(v: any) => [kes(v), "Billed"]} labelFormatter={(_, p: any) => p?.[0] ? `${p[0].payload.label} · ${p[0].payload.range}` : ""} cursor={{ fill: "#f2f5f9" }} />
            <Bar dataKey="v" radius={[3, 3, 0, 0]} onClick={(p: any) => setWeek(p.n)} cursor="pointer" isAnimationActive={false}>
              {series.map((s: any) => <Cell key={s.n} fill={s.n === w.n ? "#257de0" : "#b6d5f8"} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="card">
        <h2>{w.label}: Friday – Thursday, {w.range}{w.days < 7 ? ` (${w.days} days, cut at the financial year)` : ""}</h2>
        {!wd && <div className="info" style={{ marginBottom: 10 }}>No water, sewer or levy invoices are dated in this week. Load the sales summary for the month (Monthly data → Sales summary) to fill it.</div>}
        <Rows d={d} measures={SHEET}
          cols={[{ key: "w", label: `This week · ${w.range}`, cls: "g-water" }, { key: "y", label: `FY ${d.fy_label} to date`, sub: `1 Jul – ${w.range.split(/–|- /).pop()?.trim()}`, cls: "g-total" }]}
          data={(k) => (k === "w" ? wd : ytd)} />
      </div>
    </>
  );
}

function WeekByWeek({ d, measure, openWeek }: { d: any; measure: string; openWeek: (n: number) => void }) {
  const [ly, setLy] = useState(false);
  const prevFy = d.fys.find((f: any) => f.fy === d.fy - 1);
  const lyr = useApi<any>(ly && prevFy ? `/weekly?fy=${d.fy - 1}` : null, [ly, d.fy]);
  const last = d.last_week ?? 1;
  const weeks = d.weeks.filter((w: any) => w.n <= last);
  const ml = d.measures.find((m: any) => m.key === measure);
  const allZ = (x: any) => x.groups.flatMap((g: any) => g.zones);
  const L = lyr.data;
  const rows = (ly && L ? d.weeks : weeks).map((w: any) => Object.fromEntries([["label", w.label], ["range", w.range],
    ...d.groups.map((g: any) => [g.group, sumZones(d.week_data[w.n], g.zones, measure)]),
    ["thisFy", w.n <= last ? sumZones(d.week_data[w.n], allZ(d), measure) : null],
    ["lastFy", L ? sumZones(L.week_data[w.n], allZ(L), measure) : null],
    ["lastRange", L ? L.weeks[w.n - 1]?.range : ""]]));
  const fyTot = useMemo(() => {
    const out: Z = {};
    for (const w of weeks) for (const [z, v] of Object.entries(d.week_data[w.n] ?? {}) as [string, Record<string, number>][]) {
      out[z] ??= {}; for (const [k, n] of Object.entries(v)) out[z][k] = (out[z][k] ?? 0) + n;
    }
    return out;
  }, [d]);
  return (
    <>
      <div className="card">
        <div className="toolbar" style={{ marginBottom: 6 }}>
          <h2 style={{ margin: 0, flex: 1 }}>{ml?.label} by week {ly ? "· this year against last year" : "and report group"} · FY {d.fy_label}</h2>
          <label className="f" style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <input type="checkbox" checked={ly} disabled={!prevFy} onChange={(e) => setLy(e.target.checked)} />
            Compare with FY {prevFy?.label ?? "(none loaded)"}, week by week</label>
        </div>
        <ResponsiveContainer width="100%" height={280}>
          <LineChart data={rows} margin={{ left: 0, right: 12 }}>
            <CartesianGrid stroke="#eef1f5" vertical={false} />
            <XAxis dataKey="label" fontSize={10.5} interval={0} tickLine={false} />
            <YAxis tickFormatter={compact} fontSize={11} width={56} axisLine={false} tickLine={false} />
            <Tooltip formatter={(v: any, n: any) => [fmt(measure, v), n]} labelFormatter={(_, p: any) => p?.[0] ? `${p[0].payload.label} · ${p[0].payload.range}${ly && p[0].payload.lastRange ? ` (last year ${p[0].payload.lastRange})` : ""}` : ""} />
            <Legend iconType="plainline" />
            {ly && L ? <>
              <Line dataKey="thisFy" name={`FY ${d.fy_label}`} stroke="#257de0" strokeWidth={2.5} dot={{ r: 2.5 }} activeDot={{ r: 5 }} connectNulls={false} />
              <Line dataKey="lastFy" name={`FY ${L.fy_label}`} stroke="#f47230" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 2 }} activeDot={{ r: 5 }} />
            </> : d.groups.map((g: any) => <Line key={g.group} dataKey={g.group} stroke={GCOL[g.group] ?? "#98a2b3"} strokeWidth={2} dot={{ r: 2.5 }} activeDot={{ r: 5 }} />)}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="card">
        <h2>{ml?.label}: weeks {weeks[0]?.label}–{weeks[weeks.length - 1]?.label} <span className="muted" style={{ fontWeight: 400 }}>· click a week heading to open its report</span></h2>
        <Rows d={d} measures={[measure]}
          cols={[...weeks.map((w: any) => ({ key: w.n, label: w.label, sub: w.range })), { key: "fy", label: "FY to date", cls: "g-total" }]}
          data={(k) => (k === "fy" ? fyTot : d.week_data[k])} />
        <div className="chips" style={{ marginTop: 10 }}>
          {weeks.map((w: any) => <button key={w.n} className="chip" onClick={() => openWeek(w.n)}>{w.label} · {w.range}</button>)}
        </div>
      </div>
    </>
  );
}

function MonthByMonth({ d }: { d: any }) {
  const months = d.months.filter((m: any) => d.month_data[m.period]);
  return (
    <div className="card">
      <h2>Month by month · FY {d.fy_label}</h2>
      <div className="muted" style={{ fontSize: 12.5, marginBottom: 10 }}>
        By billing month, as in the workbook: amounts from the sales summary, volumes from the posted listing's zone totals. A month marked “to date” has no posted listing yet; its volumes are those of the accounts billed so far.</div>
      <Rows d={d} measures={SHEET} cols={months.map((m: any) => ({ key: m.period, label: m.label + (m.posted ? "" : " (to date)"), cls: m.posted ? "g-water" : "g-total" }))}
        data={(k) => d.month_data[k]} />
    </div>
  );
}


const DEFAULT_M = ["water", "volume", "avg_water", "levy", "sewer", "total"];
const A_COL = "#257de0", B_COL = "#9dc8f7";

function Compare({ d, week }: { d: any; week: number }) {
  const [preset, setPreset] = useState("week_prev");
  const [ms, setMs] = useState<string[]>(DEFAULT_M);
  const [cust, setCust] = useState<any>({ a_start: "", a_end: "", b_start: "", b_end: "", a_month: "", b_month: "" });
  const w = d.weeks.find((x: any) => x.n === week) ?? d.weeks[0];
  const q = preset === "dates" ? `a_start=${cust.a_start}&a_end=${cust.a_end}&b_start=${cust.b_start}&b_end=${cust.b_end}`
    : preset === "months" ? `a_month=${cust.a_month}-01&b_month=${cust.b_month}-01`
    : `preset=${preset}&anchor=${w.end}`;
  const ready = preset === "dates" ? cust.a_start && cust.a_end && cust.b_start && cust.b_end : preset === "months" ? cust.a_month && cust.b_month : true;
  const c = useApi<any>(ready ? `/weekly/compare?${q}` : null, [q, ready]);
  const x = c.data;
  const lab = (k: string) => d.measures.find((m: any) => m.key === k)?.label ?? k;
  const all = x ? x.groups.flatMap((g: any) => g.zones) : [];
  const pct = (a: number, b: number) => (b ? (a - b) / b : null);
  const vc = (v: number | null) => v === null ? "v-new" : Math.abs(v) < 0.0005 ? "v-zero" : `${v > 0 ? "v-up" : "v-down"} ${Math.abs(v) >= 0.5 ? "v-big" : Math.abs(v) >= 0.1 ? "v-mid" : ""}`;
  const vt = (v: number | null, a: number) => v === null ? (a ? "new" : "–") : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)}%`;
  const row = (name: string, zones: string[], bold = false, sw?: string) => (
    <tr key={name} className={bold ? "grp-row" : ""}>
      <td className="l sticky-col">{sw && <span className="swatch" style={{ background: sw }} />}{bold ? <b>{name}</b> : name}</td>
      {ms.flatMap((m) => {
        const a = sumZones(x.a.data, zones, m), b = sumZones(x.b.data, zones, m), p = pct(a, b);
        return [<td key={m + "a"} className="g-now">{fmt(m, a)}</td>, <td key={m + "b"} className="g-then">{fmt(m, b)}</td>,
          <td key={m + "c"} className={a - b > 0 ? "up" : a - b < 0 ? "down" : ""}>{a - b ? (m.startsWith("avg") ? n2(a - b) : n0(a - b)) : "–"}</td>,
          <td key={m + "p"}><span className={`vchip ${vc(p)}`}>{vt(p, a)}</span></td>];
      })}
    </tr>);
  const m0 = ms[0] ?? "water";
  const chart = x ? x.groups.map((g: any) => ({ g: g.group, A: sumZones(x.a.data, g.zones, m0), B: sumZones(x.b.data, g.zones, m0) })) : [];
  const fyMonths = d.months.map((m: any) => m.period.slice(0, 7));
  return (
    <>
      <div className="card">
        <h2>What to compare</h2>
        <div className="chips" style={{ marginBottom: 10 }}>
          {Object.entries(x?.presets ?? { week_prev: "This week vs the week before" }).map(([k, l]: any) =>
            <button key={k} className={`chip ${preset === k ? "on" : ""}`} onClick={() => setPreset(k)}>{l}</button>)}
          <button className={`chip ${preset === "dates" ? "on" : ""}`} onClick={() => setPreset("dates")}>Any two date ranges</button>
          <button className={`chip ${preset === "months" ? "on" : ""}`} onClick={() => setPreset("months")}>Any two billing months</button>
        </div>
        {preset === "dates" && <div className="filter-row">
          <label className="f">A from<input type="date" value={cust.a_start} onChange={(e) => setCust({ ...cust, a_start: e.target.value })} /></label>
          <label className="f">A to<input type="date" value={cust.a_end} onChange={(e) => setCust({ ...cust, a_end: e.target.value })} /></label>
          <label className="f">B from<input type="date" value={cust.b_start} onChange={(e) => setCust({ ...cust, b_start: e.target.value })} /></label>
          <label className="f">B to<input type="date" value={cust.b_end} onChange={(e) => setCust({ ...cust, b_end: e.target.value })} /></label>
        </div>}
        {preset === "months" && <div className="filter-row">
          <label className="f">Billing month A<input type="month" value={cust.a_month} onChange={(e) => setCust({ ...cust, a_month: e.target.value })} /></label>
          <label className="f">Billing month B<input type="month" value={cust.b_month} onChange={(e) => setCust({ ...cust, b_month: e.target.value })} /></label>
          <span className="muted" style={{ fontSize: 12 }}>e.g. {fyMonths[3]} against the same month a year earlier</span>
        </div>}
        {!["dates", "months"].includes(preset) && <div className="muted" style={{ fontSize: 12.5 }}>
          Based on the week chosen above ({w.label}, {w.range}); change the week or financial year at the top to move the comparison.</div>}
        <div className="filter-row small" style={{ marginTop: 10 }}>
          <span className="ms-label">Show</span>
          {d.measures.map((m: any) => <button key={m.key} className={`chip ${ms.includes(m.key) ? "on" : ""}`}
            onClick={() => setMs(ms.includes(m.key) ? ms.filter((k) => k !== m.key) : [...ms, m.key])}>{m.label}</button>)}
        </div>
      </div>
      <ErrorBox error={c.error} />
      {!ready ? <div className="card muted">Choose both periods.</div> : !x ? <Loading what="Comparison" /> : <>
        <div className="grid g4" style={{ marginBottom: 18 }}>
          {["water", "sewer", "levy", "total"].map((m) => {
            const a = sumZones(x.a.data, all, m), b = sumZones(x.b.data, all, m), p = pct(a, b);
            return <Stat key={m} label={lab(m)} value={kes(a)} hint={<><span className={`vchip ${vc(p)}`}>{vt(p, a)}</span> vs {kes(b)}</>} />;
          })}
        </div>
        <div className="card">
          <div className="cmp-legend">
            <span><span className="swatch" style={{ background: A_COL }} /><b>A</b> {x.a.label} <span className="muted">({x.a.basis}{x.a.days ? `, ${x.a.days} days` : ""})</span></span>
            <span><span className="swatch" style={{ background: B_COL }} /><b>B</b> {x.b.label} <span className="muted">({x.b.basis}{x.b.days ? `, ${x.b.days} days` : ""})</span></span>
            <span className="spacer" style={{ flex: 1 }} />
            <button className="secondary small" onClick={() => download(`/weekly/compare?${q}&export=true`)}><Icon name="upload" size={14} /> Export Excel</button>
          </div>
          {x.notes.map((n: string) => <div key={n} className="info" style={{ margin: "8px 0" }}>{n}</div>)}
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={chart} margin={{ left: 0, right: 8, top: 8 }} barGap={2}>
              <CartesianGrid stroke="#eef1f5" vertical={false} />
              <XAxis dataKey="g" fontSize={12} tickLine={false} />
              <YAxis tickFormatter={compact} fontSize={11} width={56} axisLine={false} tickLine={false} />
              <Tooltip formatter={(v: any, n: any) => [fmt(m0, v), n === "A" ? x.a.label : x.b.label]} cursor={{ fill: "#f2f5f9" }} />
              <Legend formatter={(v: any) => (v === "A" ? `A · ${x.a.label}` : `B · ${x.b.label}`)} iconType="circle" />
              <Bar dataKey="A" fill={A_COL} radius={[4, 4, 0, 0]} isAnimationActive={false} />
              <Bar dataKey="B" fill={B_COL} radius={[4, 4, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
          <div className="muted" style={{ fontSize: 12 }}>Chart: {lab(m0)} by report group (the first measure ticked above).</div>
        </div>
        <div className="card">
          <div className="tbl-wrap weekly-tbl">
            <table className="grouped">
              <thead>
                <tr className="band"><th className="g-acct sticky-band">Scheme / zone</th>
                  {ms.map((m) => <th key={m} colSpan={4} className={MCLS[m] ? `g-${MCLS[m].slice(2)}` : "g-total"}>{lab(m)}</th>)}</tr>
                <tr><th className="l g-acct sticky-col"></th>
                  {ms.flatMap((m) => [<th key={m + "a"} className="g-now">A</th>, <th key={m + "b"} className="g-then">B</th>, <th key={m + "c"}>Change</th>, <th key={m + "p"}>%</th>])}</tr>
              </thead>
              <tbody>
                {x.groups.map((g: any) => row(g.group, g.zones, true, GCOL[g.group]))}
                <tr className="total"><td className="l sticky-col">Total</td>{ms.flatMap((m) => {
                  const a = sumZones(x.a.data, all, m), b = sumZones(x.b.data, all, m), p = pct(a, b);
                  return [<td key={m + "a"}>{fmt(m, a)}</td>, <td key={m + "b"}>{fmt(m, b)}</td>, <td key={m + "c"}>{a - b ? (m.startsWith("avg") ? n2(a - b) : n0(a - b)) : "–"}</td>,
                    <td key={m + "p"}><span className={`vchip ${vc(p)}`}>{vt(p, a)}</span></td>];
                })}</tr>
                <tr className="sec-row"><td className="l sticky-col"><b>ZONE-WISE</b></td>{ms.flatMap((m) => [0, 1, 2, 3].map((i) => <td key={m + i}></td>))}</tr>
                {x.groups.flatMap((g: any) => g.zones.map((z: string) => row(z, [z])))}
              </tbody>
            </table>
          </div>
        </div>
      </>}
    </>
  );
}
