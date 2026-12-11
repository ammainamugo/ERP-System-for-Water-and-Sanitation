import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, qs } from "../api";
import AnalysisAccounts, { pctTxt, vcls } from "../components/AnalysisAccounts";
import MultiSelect from "../components/MultiSelect";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { compact, kes, month, n0, pct } from "../format";
import { Icon } from "../icons";
import { useUploadEvents } from "../uploadQueue";
import { activeStatuses, useRefData } from "../refdata";

const FILTERS = ["scheme", "zone", "route", "category", "service", "status"] as const;
type F = typeof FILTERS[number];
const GROUPS: [string, string][] = [["zone", "Zone"], ["scheme", "Scheme"], ["route", "Route"], ["category", "Category"], ["service", "Service"]];
// validated categorical palette, fixed order; FY colours follow the year, not its position
const PAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const NOW = "#257de0", THEN = "#9dc8f7";
const READ_COL = { actual: "#257de0", estimate: "#f2a600", average: "#00b894", not_read: "#c4c9d2" };
const ORDER = ["reading_water", "consumption", "water", "sewer", "total", "reading_sewer", "estimates"];
const MAX_BARS = 16;

export default function BillingAnalysis() {
  const ACTIVE = activeStatuses(useRefData());
  const [sp, setSp] = useSearchParams();
  const f: Record<F, string[]> = Object.fromEntries(FILTERS.map((d) => [d, sp.get(d)?.split(",").filter(Boolean) ?? []])) as any;
  const base = { period: sp.get("period") ?? "", stage: sp.get("stage") ?? "", compare: sp.get("compare") ?? "",
                 group: sp.get("group") ?? "zone", ...Object.fromEntries(FILTERS.map((d) => [d, f[d].join(",")])) };
  const query = qs(base);
  const data = useApi<any>(`/billing-analysis?${query}`, [query]);
  const opts = useApi<any>("/dashboard/options");
  useUploadEvents(() => data.reload());
  const [cellQ, setCellQ] = useState<string | null>(null);

  const set = (changes: Record<string, string | string[] | null>) => {
    const n = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(changes)) {
      const s = Array.isArray(v) ? v.join(",") : v;
      if (s) n.set(k, s); else n.delete(k);
    }
    setSp(n, { replace: true });
  };
  const d = data.data;
  // queries for the accounts behind a figure use the resolved month/stage/compare
  const resolved = d ? qs({ ...base, period: d.period, stage: d.stage, compare: d.compare ?? "" }) : query;
  const open = (section: string, label: string | null, measure = "n", exempt?: string) =>
    setCellQ(`${resolved}&${qs({ section, label: label ?? "", measure, exempt: exempt ?? "" })}`);

  const o = opts.data;
  const zoneOpts = useMemo(() => (o?.zones ?? []).filter((z: any) => !f.scheme.length || f.scheme.includes(z.scheme))
    .map((z: any) => ({ value: z.zone, group: z.scheme })), [o, f.scheme.join()]);
  const zs = new Set(f.zone.length ? f.zone : zoneOpts.map((z: any) => z.value));
  const routeOpts = useMemo(() => (o?.routes ?? []).filter((r: any) => zs.has(r.zone))
    .map((r: any) => ({ value: r.route, group: r.zone })), [o, [...zs].join()]);
  const months: any[] = d?.months ?? [];
  const cur = months.find((m) => m.period === d?.period);
  const nFilters = FILTERS.filter((k) => f[k].length).length;
  const stageName = (s: string) => (s === "PRE" ? "pre-billing" : "posted");

  return (
    <>
      <PageHeader title="Billing analysis"
        sub={d ? <>The {month(d.period)} <b>{stageName(d.stage)}</b> listing compared with the posted {d.compare ? month(d.compare) : "–"} listing, by {d.group_label.toLowerCase()}.
          {" "}{n0(d.accounts)} accounts{d.new_accounts ? `, ${n0(d.new_accounts)} new this month` : ""}. Click any figure to see the accounts behind it.</> : "Month-on-month comparison of the billing listing."}
        actions={<button onClick={() => download(`/billing-analysis/export?${resolved}`)} disabled={!d}><Icon name="upload" size={15} /> Export Excel</button>} />

      <div className="card filters">
        <div className="filter-row">
          <label className="f">Month
            <select value={d?.period ?? ""} onChange={(e) => set({ period: e.target.value, stage: null, compare: null })}>
              {[...months].reverse().map((m) => <option key={m.period} value={m.period}>{month(m.period)}{m.stages.includes("PRE") ? " · pre-billing" : ""}</option>)}
            </select></label>
          <div className="f"><span className="ms-label">Listing</span>
            <div className="seg">
              {["PRE", "POSTED"].map((s) => (
                <button key={s} className={d?.stage === s ? "on" : ""} disabled={!cur?.stages.includes(s)}
                  title={cur?.stages.includes(s) ? "" : `No ${stageName(s)} listing for this month`}
                  onClick={() => set({ stage: s })}>{s === "PRE" ? "Pre-billing" : "Posted"}</button>))}
            </div></div>
          <label className="f">Compared with
            <select value={d?.compare ?? ""} onChange={(e) => set({ compare: e.target.value })}>
              {[...months].reverse().filter((m) => m.stages.includes("POSTED") && (!d || m.period < d.period))
                .map((m) => <option key={m.period} value={m.period}>{month(m.period)} (posted)</option>)}
            </select></label>
          <div className="f"><span className="ms-label">Group by</span>
            <div className="seg">
              {GROUPS.map(([k, l]) => <button key={k} className={(d?.group ?? "zone") === k ? "on" : ""} onClick={() => set({ group: k })}>{l}</button>)}
            </div></div>
        </div>
        {o && <div className="filter-row" style={{ marginTop: 10 }}>
          <MultiSelect label="Scheme" options={o.schemes.map((s: string) => ({ value: s }))} value={f.scheme}
            onChange={(v) => set({ scheme: v, zone: f.zone.filter((z) => !v.length || o.zones.some((x: any) => x.zone === z && v.includes(x.scheme))) })} width={140} />
          <MultiSelect label="Zone" options={zoneOpts} value={f.zone} onChange={(v) => set({ zone: v })} />
          <MultiSelect label="Route" options={routeOpts} value={f.route} onChange={(v) => set({ route: v })} width={150} />
          <MultiSelect label="Category" options={o.categories.map((s: string) => ({ value: s }))} value={f.category} onChange={(v) => set({ category: v })} width={190} />
          <MultiSelect label="Service" options={o.services.map((s: string) => ({ value: s, label: s.replace(/_/g, " ").toLowerCase() }))} value={f.service} onChange={(v) => set({ service: v })} width={160} />
          <MultiSelect label="Status" options={o.statuses.map((s: string) => ({ value: s, group: ACTIVE.includes(s) ? "Active" : "Inactive" }))
            .sort((a: any, b: any) => a.group.localeCompare(b.group) || a.value.localeCompare(b.value))} value={f.status} onChange={(v) => set({ status: v })} width={150} />
          <span className="spacer" style={{ flex: 1 }} />
          {nFilters > 0 && <button className="ghost small" onClick={() => set(Object.fromEntries(FILTERS.map((k) => [k, null])))}><Icon name="x" size={14} /> Clear filters</button>}
        </div>}
        <div className="filter-row small section-nav">
          {ORDER.map((k) => <a key={k} href={`#s-${k}`} className="chip">{d?.sections[k]?.title ?? k}</a>)}
          <a href="#s-fy" className="chip">Financial years</a>
        </div>
      </div>

      <ErrorBox error={data.error} />
      {!d ? <Loading what="Billing analysis" /> : <div style={{ opacity: data.loading ? 0.55 : 1, transition: "opacity .15s" }}>
        <Kpis d={d} open={open} />
        {ORDER.map((k) => {
          const s = d.sections[k];
          return s.kind === "reading" ? <Reading key={k} id={k} s={s} d={d} open={open} />
            : s.kind === "compare" ? <Compare key={k} id={k} s={s} d={d} open={open} />
            : <Estimates key={k} id={k} s={s} d={d} open={open} />;
        })}
      </div>}
      <FinancialYears filterQuery={qs(Object.fromEntries(FILTERS.map((k) => [k, f[k].join(",")])))} />
      {cellQ && <AnalysisAccounts query={cellQ} onClose={() => setCellQ(null)} />}
    </>
  );
}

const lbl = (d: any) => ({ now: month(d.period), then: d.compare ? month(d.compare) : "Last month" });

function Kpis({ d, open }: { d: any; open: (s: string, l: string | null, m?: string) => void }) {
  const S = d.sections;
  const tile = (key: string, label: string, value: string, sub: any, measure = "n") => (
    <div className="stat clickable" onClick={() => open(key, null, measure)} title="Show the accounts">
      <div className="label">{label}</div><div className="value">{value}</div><div className="hint">{sub}</div>
    </div>
  );
  const v = (s: any) => <span className={`vchip ${vcls(s.total.var)}`}>{pctTxt(s.total.var)}</span>;
  return (
    <div className="grid g6" style={{ marginBottom: 18 }}>
      {tile("reading_water", "Water reading completion", pct(S.reading_water.total.rate, 1), <>{n0(S.reading_water.total.not_read)} not read of {n0(S.reading_water.total.n)}</>, "not_read")}
      {tile("consumption", "Consumption billed", `${n0(S.consumption.total.cur)} m³`, <>{v(S.consumption)} vs {n0(S.consumption.total.prev)} m³</>)}
      {tile("water", "Water bill", kes(S.water.total.cur), <>{v(S.water)} vs {compact(S.water.total.prev)}</>)}
      {tile("sewer", "Sewer bill", kes(S.sewer.total.cur), <>{v(S.sewer)} vs {compact(S.sewer.total.prev)}</>)}
      {tile("total", "Total billing", kes(S.total.total.cur), <>{v(S.total)} vs {compact(S.total.total.prev)}</>)}
      {tile("estimates", "Estimated reads (field reasons)", n0(S.estimates.total), <>{S.estimates.types[0] ? `most: ${S.estimates.types[0]} (${n0(S.estimates.row_totals[S.estimates.types[0]])})` : "none"}</>)}
    </div>
  );
}

function SectionHead({ id, s }: { id: string; s: any }) {
  return <div className="sec-head" id={`s-${id}`}><h2>{s.title}</h2><div className="muted sec-rule">{s.rule}</div></div>;
}

function Reading({ id, s, d, open }: { id: string; s: any; d: any; open: any }) {
  const rows = s.rows;
  const chart = rows.slice(0, MAX_BARS).map((r: any) => ({ ...r, label: r.label }));
  const C = (r: any, k: string, v: any, cls = "") =>
    <td className={`${cls} ${v ? "cell-link" : ""}`} onClick={v ? () => open(id, r ? r.label : null, k) : undefined}>{typeof v === "number" ? n0(v) : v}</td>;
  return (
    <div className="card">
      <SectionHead id={id} s={s} />
      <div className="sec-grid">
        <div className="sec-chart">
          <ResponsiveContainer width="100%" height={Math.max(220, chart.length * 26 + 50)}>
            <BarChart data={chart} layout="vertical" margin={{ left: 8, right: 16 }} barCategoryGap={4}>
              <CartesianGrid stroke="#eef1f5" horizontal={false} />
              <XAxis type="number" fontSize={11} tickFormatter={compact} />
              <YAxis type="category" dataKey="label" width={110} fontSize={11} interval={0} />
              <Tooltip formatter={(v: any, n: any) => [n0(v), n]} cursor={{ fill: "#f2f5f9" }} />
              <Legend iconType="circle" />
              <Bar dataKey="actual" name="Actual" stackId="r" fill={READ_COL.actual} stroke="#fff" strokeWidth={1} onClick={(p: any) => open(id, p.label, "actual")} cursor="pointer" />
              <Bar dataKey="estimate" name="Estimate" stackId="r" fill={READ_COL.estimate} stroke="#fff" strokeWidth={1} onClick={(p: any) => open(id, p.label, "estimate")} cursor="pointer" />
              <Bar dataKey="average" name="Average" stackId="r" fill={READ_COL.average} stroke="#fff" strokeWidth={1} onClick={(p: any) => open(id, p.label, "average")} cursor="pointer" />
              <Bar dataKey="not_read" name="Not read" stackId="r" fill={READ_COL.not_read} stroke="#fff" strokeWidth={1} radius={[0, 4, 4, 0]} onClick={(p: any) => open(id, p.label, "not_read")} cursor="pointer" />
            </BarChart>
          </ResponsiveContainer>
          {rows.length > MAX_BARS && <div className="muted" style={{ fontSize: 12 }}>Chart shows the {MAX_BARS} largest; the table has all {rows.length}.</div>}
        </div>
        <div className="tbl-wrap sec-table">
          <table className="grouped">
            <thead><tr><th className="l">{d.group_label}</th><th className="g-acct">Accounts</th><th className="g-read">Read</th><th className="g-read">Not read</th>
              <th className="g-read">Completion</th><th className="g-water">Actual</th><th className="g-water">Estimate</th><th className="g-water">Average</th></tr></thead>
            <tbody>
              {rows.map((r: any) => (
                <tr key={r.label}><td className="l">{r.label}</td>{C(r, "n", r.n)}{C(r, "read", r.read)}{C(r, "not_read", r.not_read, r.not_read ? "warn-text" : "")}
                  <td><span className={`rate ${r.rate === 1 ? "full" : r.rate >= 0.98 ? "ok" : "low"}`}>{pct(r.rate, 1)}</span></td>
                  {C(r, "actual", r.actual)}{C(r, "estimate", r.estimate)}{C(r, "average", r.average)}</tr>))}
              <tr className="total"><td className="l">Total</td>{C(null, "n", s.total.n)}{C(null, "read", s.total.read)}{C(null, "not_read", s.total.not_read)}
                <td>{pct(s.total.rate, 1)}</td>{C(null, "actual", s.total.actual)}{C(null, "estimate", s.total.estimate)}{C(null, "average", s.total.average)}</tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Compare({ id, s, d, open }: { id: string; s: any; d: any; open: any }) {
  const L = lbl(d);
  const money = s.unit === "KES";
  const fmt = (v: number) => (money ? n0(v) : n0(v));
  const chart = s.rows.slice(0, MAX_BARS);
  const C = (r: any, k: string, v: any, txt: any, cls = "") =>
    <td className={`${cls} ${v ? "cell-link" : ""}`} onClick={v ? () => open(id, r ? r.label : null, k) : undefined}>{txt}</td>;
  const row = (r: any, isTotal = false) => (
    <tr key={isTotal ? "__t" : r.label} className={isTotal ? "total" : ""}>
      <td className="l">{isTotal ? "Total" : r.label}</td>
      {C(isTotal ? null : r, "prev", r.prev, fmt(r.prev), "g-then")}
      {C(isTotal ? null : r, "cur", r.cur, fmt(r.cur), "g-now")}
      {C(isTotal ? null : r, "diff", r.diff, fmt(r.diff), `g-var ${r.diff > 0 ? "up" : r.diff < 0 ? "down" : ""}`)}
      <td className="g-var"><span className={`vchip ${vcls(r.var)}`}>{pctTxt(r.var)}</span></td>
      {C(isTotal ? null : r, "n", r.n, n0(r.n))}
      {C(isTotal ? null : r, "up", r.up, n0(r.up), "up")}
      {C(isTotal ? null : r, "down", r.down, n0(r.down), "down")}
    </tr>
  );
  return (
    <div className="card">
      <SectionHead id={id} s={s} />
      <div className="sec-grid">
        <div className="sec-chart">
          <ResponsiveContainer width="100%" height={Math.max(220, chart.length * 30 + 50)}>
            <BarChart data={chart} layout="vertical" margin={{ left: 8, right: 16 }} barCategoryGap={6} barGap={1}>
              <CartesianGrid stroke="#eef1f5" horizontal={false} />
              <XAxis type="number" fontSize={11} tickFormatter={compact} />
              <YAxis type="category" dataKey="label" width={110} fontSize={11} interval={0} />
              <Tooltip formatter={(v: any, n: any) => [money ? kes(v) : `${n0(v)} m³`, n]} cursor={{ fill: "#f2f5f9" }} />
              <Legend iconType="circle" />
              <Bar dataKey="prev" name={L.then} fill={THEN} radius={[0, 3, 3, 0]} onClick={(p: any) => open(id, p.label, "prev")} cursor="pointer" />
              <Bar dataKey="cur" name={L.now} fill={NOW} radius={[0, 3, 3, 0]} onClick={(p: any) => open(id, p.label, "cur")} cursor="pointer" />
            </BarChart>
          </ResponsiveContainer>
          {s.rows.length > MAX_BARS && <div className="muted" style={{ fontSize: 12 }}>Chart shows the {MAX_BARS} largest; the table has all {s.rows.length}.</div>}
        </div>
        <div className="tbl-wrap sec-table">
          <table className="grouped">
            <thead><tr><th className="l">{d.group_label}</th><th className="g-then">{L.then}</th><th className="g-now">{L.now}</th>
              <th className="g-var">Change</th><th className="g-var">Variance</th><th>Accounts</th><th>Up</th><th>Down</th></tr></thead>
            <tbody>{s.rows.map((r: any) => row(r))}{row(s.total, true)}</tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Estimates({ id, s, d, open }: { id: string; s: any; d: any; open: any }) {
  const max = Math.max(1, ...s.types.flatMap((t: string) => Object.values(s.cells[t]) as number[]));
  const chart = s.types.map((t: string) => ({ label: t, n: s.row_totals[t] }));
  return (
    <div className="card">
      <SectionHead id={id} s={s} />
      {s.total === 0 ? <div className="muted">No estimated reads with a field reason.</div> : <>
        <div style={{ maxWidth: 760 }}>
          <ResponsiveContainer width="100%" height={Math.max(160, chart.length * 26 + 30)}>
            <BarChart data={chart} layout="vertical" margin={{ left: 8, right: 40 }}>
              <CartesianGrid stroke="#eef1f5" horizontal={false} />
              <XAxis type="number" fontSize={11} />
              <YAxis type="category" dataKey="label" width={130} fontSize={11} interval={0} />
              <Tooltip formatter={(v: any) => [n0(v), "Accounts"]} cursor={{ fill: "#f2f5f9" }} />
              <Bar dataKey="n" name="Accounts" fill="#f2a600" radius={[0, 4, 4, 0]} onClick={(p: any) => open(id, null, "n", p.label)} cursor="pointer" />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="tbl-wrap" style={{ marginTop: 10 }}>
          <table className="matrix">
            <thead><tr><th className="l">Exempt type</th>{s.groups.map((g: string) => <th key={g}>{g}</th>)}<th className="strong">Total</th><th>Share</th></tr></thead>
            <tbody>
              {s.types.map((t: string) => (
                <tr key={t}><td className="l">{t}</td>
                  {s.groups.map((g: string) => {
                    const v = s.cells[t][g];
                    const a = v ? 0.12 + 0.6 * (v / max) : 0;
                    return <td key={g} className={v ? "cell-link" : ""} style={v ? { background: `rgba(242,166,0,${a})` } : undefined}
                      onClick={v ? () => open(id, g, "n", t) : undefined}>{v ? n0(v) : ""}</td>;
                  })}
                  <td className="strong cell-link" onClick={() => open(id, null, "n", t)}>{n0(s.row_totals[t])}</td>
                  <td className="muted">{pct(s.row_totals[t] / s.total, 1)}</td></tr>))}
              <tr className="total"><td className="l">Total</td>
                {s.groups.map((g: string) => <td key={g} className="cell-link" onClick={() => open(id, g, "n")}>{n0(s.col_totals[g])}</td>)}
                <td className="strong cell-link" onClick={() => open(id, null, "n")}>{n0(s.total)}</td><td>100%</td></tr>
            </tbody>
          </table>
        </div>
      </>}
    </div>
  );
}

const METRICS: [string, string][] = [["water", "Water bill"], ["sewer", "Sewer bill"], ["levy", "Sanitation levy"], ["billed", "Water + sewer + levy"],
  ["total", "Total bill"], ["volume", "Volume billed (m³)"], ["accounts", "Accounts billed"], ["active", "Active accounts"]];

function FinancialYears({ filterQuery }: { filterQuery: string }) {
  const [metric, setMetric] = useState("water");
  const [fys, setFys] = useState<number[] | null>(null);
  const r = useApi<any>(`/billing-analysis/fy?${filterQuery}&${qs({ metric, fys: fys?.join(",") ?? "" })}`, [filterQuery, metric, fys?.join()]);
  const d = r.data;
  const isMoney = !["volume", "accounts", "active"].includes(metric);
  const rows = d ? d.months.map((m: string, i: number) => Object.fromEntries([["m", m], ...d.series.map((s: any) => [s.label, s.values[i]])])) : [];
  const chosen = fys ?? d?.series.map((s: any) => s.fy) ?? [];
  const toggle = (y: number) => setFys(chosen.includes(y) ? chosen.filter((x: number) => x !== y) : [...chosen, y].sort());
  const fmt = (v: any) => (v === null || v === undefined ? "–" : isMoney ? kes(v) : n0(v));
  return (
    <div className="card" id="s-fy">
      <div className="sec-head"><h2>Billing by financial year (1 July – 30 June)</h2>
        <div className="muted sec-rule">Posted listings, month by month, one line per financial year. The filters above (scheme, zone, route, category, service, status) apply.</div></div>
      <div className="filter-row small" style={{ marginBottom: 10 }}>
        <label className="f">Measure<select value={metric} onChange={(e) => setMetric(e.target.value)}>
          {METRICS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <span className="ms-label" style={{ marginLeft: 8 }}>Financial years</span>
        {d?.available.map((a: any) => (
          <button key={a.fy} className={`chip ${chosen.includes(a.fy) ? "on" : ""}`} onClick={() => toggle(a.fy)}>
            <span className="swatch" style={{ background: PAL[a.fy % PAL.length] }} />{a.label}{a.months < 12 ? ` (${a.months} mo)` : ""}</button>))}
      </div>
      <ErrorBox error={r.error} />
      {!d ? <Loading /> : <>
        <ResponsiveContainer width="100%" height={300}>
          <LineChart data={rows} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
            <CartesianGrid stroke="#eef1f5" vertical={false} />
            <XAxis dataKey="m" fontSize={12} tickLine={false} />
            <YAxis tickFormatter={compact} fontSize={11} width={56} axisLine={false} tickLine={false} />
            <Tooltip formatter={(v: any, n: any) => [fmt(v), n]} />
            <Legend iconType="plainline" />
            {d.series.map((s: any) => (
              <Line key={s.fy} dataKey={s.label} name={`FY ${s.label}`} stroke={PAL[s.fy % PAL.length]} strokeWidth={2}
                dot={{ r: 3 }} activeDot={{ r: 6 }} connectNulls={false} />))}
          </LineChart>
        </ResponsiveContainer>
        <div className="tbl-wrap" style={{ marginTop: 12 }}>
          <table>
            <thead><tr><th className="l">Financial year</th><th>Months loaded</th><th>Total</th><th>Monthly average</th>
              <th>Same months, year before</th><th>Change</th></tr></thead>
            <tbody>{d.series.map((s: any) => (
              <tr key={s.fy}><td className="l"><span className="swatch" style={{ background: PAL[s.fy % PAL.length] }} /> FY {s.label}</td>
                <td>{s.months}</td><td>{fmt(s.total)}</td><td>{fmt(s.average)}</td><td>{fmt(s.prev_same_months)}</td>
                <td>{s.yoy === undefined ? "–" : <span className={`vchip ${vcls(s.yoy)}`}>{pctTxt(s.yoy)}</span>}</td></tr>))}
            </tbody>
          </table>
        </div>
        <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>“Same months, year before” compares only the months loaded, so a part-year is compared fairly.</div>
      </>}
    </div>
  );
}
