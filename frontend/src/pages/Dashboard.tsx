import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { qs } from "../api";
import MultiSelect from "../components/MultiSelect";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { Icon } from "../icons";
import { compact, kes, month, monthShort, n0, pct } from "../format";
import { useUploadEvents } from "../uploadQueue";
import { activeStatuses, useRefData } from "../refdata";

// validated categorical order (blue, orange, aqua); text stays in text colours
const C = { water: "#257de0", sewer: "#f47230", levy: "#00b894", invoiced: "#257de0", collected: "#f47230" };
const GRID = "#eef1f5";
const DIMS = ["scheme", "zone", "route", "category", "service", "status"] as const;
type Dim = typeof DIMS[number];

const addMonths = (iso: string, n: number) => {
  const d = new Date(iso.slice(0, 10) + "T00:00:00");
  const t = new Date(d.getFullYear(), d.getMonth() + n, 1);
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-01`;
};

export default function Dashboard() {
  const ACTIVE = activeStatuses(useRefData());
  const [sp, setSp] = useSearchParams();
  const opts = useApi<any>("/dashboard/options");
  const f: Record<Dim, string[]> = Object.fromEntries(DIMS.map((d) => [d, sp.get(d)?.split(",").filter(Boolean) ?? []])) as any;
  const start = sp.get("start") ?? "";
  const end = sp.get("end") ?? "";
  const query = qs({ start, end, ...Object.fromEntries(DIMS.map((d) => [d, f[d].join(",")])) });
  const data = useApi<any>(`/dashboard?${query}`, [query]);
  useUploadEvents(() => { data.reload(); opts.reload(); });

  const set = (changes: Record<string, string | string[] | null>) => {
    const n = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(changes)) {
      const s = Array.isArray(v) ? v.join(",") : v;
      if (s) n.set(k, s); else n.delete(k);
    }
    setSp(n, { replace: true });
  };

  const o = opts.data;
  // cascade: zones follow the chosen schemes, routes follow the chosen zones
  const zoneOpts = useMemo(() => (o?.zones ?? [])
    .filter((z: any) => !f.scheme.length || f.scheme.includes(z.scheme))
    .map((z: any) => ({ value: z.zone, group: z.scheme })), [o, f.scheme.join()]);
  const zoneSet = new Set(f.zone.length ? f.zone : zoneOpts.map((z: any) => z.value));
  const routeOpts = useMemo(() => (o?.routes ?? [])
    .filter((r: any) => zoneSet.has(r.zone))
    .map((r: any) => ({ value: r.route, group: r.zone })), [o, [...zoneSet].join()]);

  const setSchemes = (v: string[]) => {
    const keepZones = f.zone.filter((z) => !v.length || o.zones.some((x: any) => x.zone === z && v.includes(x.scheme)));
    const zs = new Set(keepZones.length ? keepZones : o.zones.filter((x: any) => !v.length || v.includes(x.scheme)).map((x: any) => x.zone));
    set({ scheme: v, zone: keepZones, route: f.route.filter((r) => o.routes.some((x: any) => x.route === r && zs.has(x.zone))) });
  };
  const setZones = (v: string[]) => {
    const zs = new Set(v.length ? v : zoneOpts.map((z: any) => z.value));
    set({ zone: v, route: f.route.filter((r) => o.routes.some((x: any) => x.route === r && zs.has(x.zone))) });
  };

  const months: string[] = o?.months ?? [];
  const latest = months[months.length - 1];
  const fyStart = (iso: string) => { const d = new Date(iso + "T00:00:00"); const y = d.getMonth() >= 6 ? d.getFullYear() : d.getFullYear() - 1; return `${y}-07-01`; };
  const presets: [string, string, string][] = latest ? [
    ["Last 3 months", addMonths(latest, -2), latest],
    ["Last 12 months", addMonths(latest, -11), latest],
    ["This financial year", fyStart(latest), latest],
    ["Last financial year", addMonths(fyStart(latest), -12), addMonths(fyStart(latest), -1)],
  ] : [];
  const active = DIMS.filter((d) => f[d].length).length + (start || end ? 1 : 0);

  return (
    <>
      <PageHeader title="Dashboard"
        sub={data.data && !data.data.empty
          ? <>Showing <b>{month(data.data.start)} – {month(data.data.end)}</b>{active ? ` · ${active} filter${active > 1 ? "s" : ""} applied` : " · all accounts"}. Latest posted billing: {month(data.data.latest_posted)}.</>
          : "Billing, collections and accounts at a glance."} />

      <div className="card filters">
        <div className="filter-row">
          <label className="f">From
            <select value={start || data.data?.start || ""} onChange={(e) => set({ start: e.target.value })}>
              {[...months].reverse().map((m) => <option key={m} value={m}>{month(m)}</option>)}
            </select>
          </label>
          <label className="f">To
            <select value={end || data.data?.end || ""} onChange={(e) => set({ end: e.target.value })}>
              {[...months].reverse().map((m) => <option key={m} value={m}>{month(m)}</option>)}
            </select>
          </label>
          {o && <>
            <MultiSelect label="Scheme" options={o.schemes.map((s: string) => ({ value: s }))} value={f.scheme} onChange={setSchemes} width={140} />
            <MultiSelect label="Zone" options={zoneOpts} value={f.zone} onChange={setZones} />
            <MultiSelect label="Route" options={routeOpts} value={f.route} onChange={(v) => set({ route: v })} width={150} />
            <MultiSelect label="Category" options={o.categories.map((s: string) => ({ value: s }))} value={f.category} onChange={(v) => set({ category: v })} width={190} />
            <MultiSelect label="Service" options={o.services.map((s: string) => ({ value: s, label: s.replace(/_/g, " ").toLowerCase() }))} value={f.service} onChange={(v) => set({ service: v })} width={160} />
            <MultiSelect label="Status" options={o.statuses.map((s: string) => ({ value: s, group: ACTIVE.includes(s) ? "Active" : "Inactive" }))
              .sort((a: any, b: any) => a.group.localeCompare(b.group) || a.value.localeCompare(b.value))}
              value={f.status} onChange={(v) => set({ status: v })} width={150} />
          </>}
        </div>
        <div className="filter-row small">
          {presets.map(([l, s, e]) => (
            <button key={l} className={`chip ${start === s && end === e ? "on" : ""}`} onClick={() => set({ start: s, end: e })}>{l}</button>
          ))}
          <button className={`chip ${f.status.join() === ACTIVE.join() ? "on" : ""}`} onClick={() => set({ status: ACTIVE })}>Active accounts only</button>
          <span className="spacer" />
          {active > 0 && <button className="ghost small" onClick={() => setSp(new URLSearchParams(), { replace: true })}>
            <Icon name="x" size={14} /> Clear all filters</button>}
        </div>
        {active > 0 && (
          <div className="chips applied">
            {DIMS.flatMap((d) => f[d].map((v) => (
              <span key={d + v} className="chip on" onClick={() => set({ [d]: f[d].filter((x) => x !== v) })} title="Remove">
                {d}: {v} <Icon name="x" size={12} />
              </span>
            )))}
          </div>
        )}
      </div>

      <ErrorBox error={data.error || opts.error} />
      {!data.data ? <Loading /> : data.data.empty ? <div className="card muted">No posted billing listing loaded yet. Start on <Link to="/uploads">Upload data</Link>.</div>
        : <Body d={data.data} onPick={(dim, v) => v !== "(blank)" && set({ [dim]: f[dim as Dim].includes(v) ? f[dim as Dim] : [...f[dim as Dim], v] })} loading={data.loading} />}
    </>
  );
}

function Body({ d, onPick, loading }: { d: any; onPick: (dim: string, v: string) => void; loading: boolean }) {
  const t: any[] = d.trend;
  const sum = (k: string) => t.reduce((a, r) => a + (r[k] ?? 0), 0);
  const withData = t.filter((r) => r.accounts > 0);
  const last = withData[withData.length - 1];
  const prev = withData[withData.length - 2];
  const chg = (k: string) => (last && prev && prev[k] ? (last[k] - prev[k]) / prev[k] : null);
  const collected = sum("collected"), invoiced = sum("invoiced");
  const rows = t.map((r) => ({ ...r, m: monthShort(r.period) }));
  const run = d.latest_run, s = run?.summary;
  const span = `${month(d.start)} – ${month(d.end)}`;

  return (
    <div style={{ opacity: loading ? 0.55 : 1, transition: "opacity .15s" }}>
      <div className="grid g6" style={{ marginBottom: 18 }}>
        <Stat label="Water billed" value={kes(sum("water"))} hint={last ? `${month(last.period)}: ${compact(last.water)} (${pct(chg("water"))})` : span} />
        <Stat label="Sewer billed" value={kes(sum("sewer"))} hint={last ? `${month(last.period)}: ${compact(last.sewer)} (${pct(chg("sewer"))})` : span} />
        <Stat label="Sanitation levy" value={kes(sum("levy"))} hint={last ? `${month(last.period)}: ${compact(last.levy)}` : span} />
        <Stat label="Volume billed" value={`${n0(sum("volume"))} m³`} hint={last ? `${month(last.period)}: ${n0(last.volume)} m³ (${pct(chg("volume"))})` : span} />
        <Stat label="Collected" value={kes(collected)}
          hint={invoiced ? `${pct(collected / invoiced)} of KES ${compact(invoiced)} invoiced` : "No sales in range"} />
        <Stat label={`Active accounts${last ? ` · ${month(last.period)}` : ""}`} value={n0(last?.active)}
          hint={last ? `of ${n0(last.accounts)} accounts billed` : "–"} />
      </div>

      <div className="grid g2">
        <div className="card">
          <h2>Amount billed by month (KES)</h2>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={rows} barCategoryGap="22%">
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="m" fontSize={11} tickLine={false} />
              <YAxis tickFormatter={compact} fontSize={11} width={52} axisLine={false} tickLine={false} />
              <Tooltip formatter={(v: any) => kes(v)} cursor={{ fill: "#f2f5f9" }} />
              <Legend iconType="circle" />
              <Bar dataKey="water" name="Water" stackId="a" fill={C.water} stroke="#fff" strokeWidth={1} />
              <Bar dataKey="sewer" name="Sewer" stackId="a" fill={C.sewer} stroke="#fff" strokeWidth={1} />
              <Bar dataKey="levy" name="Levy" stackId="a" fill={C.levy} stroke="#fff" strokeWidth={1} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="card">
          <h2>Invoiced vs collected (KES)</h2>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={rows} barCategoryGap="22%" barGap={2}>
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="m" fontSize={11} tickLine={false} />
              <YAxis tickFormatter={compact} fontSize={11} width={52} axisLine={false} tickLine={false} />
              <Tooltip formatter={(v: any) => kes(v)} cursor={{ fill: "#f2f5f9" }} />
              <Legend iconType="circle" />
              <Bar dataKey="invoiced" name="Invoiced (sales)" fill={C.invoiced} radius={[4, 4, 0, 0]} />
              <Bar dataKey="collected" name="Collected" fill={C.collected} radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="card">
          <h2>Volume billed (m³)</h2>
          <ResponsiveContainer width="100%" height={220}>
            <LineChart data={rows}>
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="m" fontSize={11} tickLine={false} />
              <YAxis tickFormatter={compact} fontSize={11} width={52} axisLine={false} tickLine={false} />
              <Tooltip formatter={(v: any) => `${n0(v)} m³`} />
              <Line dataKey="volume" name="Volume" stroke={C.water} strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <div className="card">
          <h2>Active accounts</h2>
          <ResponsiveContainer width="100%" height={220}>
            <LineChart data={rows}>
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="m" fontSize={11} tickLine={false} />
              <YAxis tickFormatter={compact} fontSize={11} width={52} axisLine={false} tickLine={false} domain={["auto", "auto"]} />
              <Tooltip formatter={(v: any) => n0(v)} />
              <Line dataKey="active" name="Active accounts" stroke={C.water} strokeWidth={2} dot={false} activeDot={{ r: 5 }} />
            </LineChart>
          </ResponsiveContainer>
          <div className="muted" style={{ fontSize: 12 }}>Active = the statuses marked "Active connection" under Settings → Account statuses.</div>
        </div>
      </div>

      <Breakdown title="By zone" dim="zone" rows={d.zones} onPick={onPick} last={last?.period} span={span} />
      <Breakdown title="By customer category" dim="category" rows={d.categories} onPick={onPick} last={last?.period} span={span} />

      <div className="grid g2">
        <Counts title={`Accounts by status · ${month(last?.period)}`} rows={d.status} onPick={(v) => onPick("status", v)} />
        <Counts title={`Active accounts by service · ${month(last?.period)}`} rows={d.service.map((r: any) => ({ ...r, value: r.label, label: r.label.replace(/_/g, " ").toLowerCase() }))}
          onPick={(v) => onPick("service", v)} />
      </div>

      {run && (
        <div className="card">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <h2 style={{ flex: 1, margin: 0 }}>Latest pre-billing validation · {month(run.period)}</h2>
            <Link to={`/validation/${run.id}`}><button className="secondary">Open analysis</button></Link>
          </div>
          <div className="grid g4" style={{ marginTop: 14 }}>
            <Stat label="Water bills matching tariff" value={pct(s.matches.water / s.accounts, 2)}
                  hint={`${n0(s.accounts - s.matches.water)} differ`} tone={s.matches.water === s.accounts ? "ok" : "warn"} />
            <Stat label="Sewer bills matching rules" value={pct(s.matches.sewer / s.accounts, 2)}
                  hint={`${n0(s.accounts - s.matches.sewer)} differ`} tone={s.matches.sewer === s.accounts ? "ok" : "warn"} />
            <Stat label="Accounts with bill issues" value={n0(s.accounts_with_bill_issues)}
                  tone={s.accounts_with_bill_issues ? "bad" : "ok"} hint={`of ${n0(s.accounts)} accounts`} />
            <Stat label="Reading breaks" value={n0(s.flags.READING_BREAK)}
                  hint="Prev reading ≠ last month's current" tone={s.flags.READING_BREAK ? "warn" : "ok"} />
          </div>
          <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>The validation summary covers the whole listing; the filters above do not apply to it.</div>
        </div>
      )}

      <div className="muted">
        {n0(d.uploads.uploads)} files processed · {n0(d.uploads.pending)} pending · {" "}
        {d.uploads.failed ? <Link to="/uploads">{d.uploads.failed} failed</Link> : "0 failed"}
      </div>
    </div>
  );
}

function Breakdown({ title, dim, rows, onPick, last, span }: { title: string; dim: string; rows: any[]; onPick: (d: string, v: string) => void; last?: string; span: string }) {
  const [sort, setSort] = useState<[string, boolean]>(["water", true]);
  const sorted = [...rows].sort((a, b) => {
    const [k, desc] = sort;
    const x = a[k], y = b[k];
    const c = typeof x === "string" ? x.localeCompare(y) : x - y;
    return desc ? -c : c;
  });
  const max = Math.max(1, ...rows.map((r) => r.water + r.sewer + r.levy));
  const tot = (k: string) => rows.reduce((a, r) => a + r[k], 0);
  const th = (k: string, l: string, cls = "") => (
    <th className={`sortable ${cls}`} onClick={() => setSort([k, sort[0] === k ? !sort[1] : true])}>
      {l}{sort[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>
  );
  return (
    <div className="card">
      <h2>{title} <span className="muted" style={{ fontWeight: 400 }}>· amounts for {span}; accounts for {month(last)} · click a name to filter</span></h2>
      <div className="tbl-wrap" style={{ maxHeight: 420 }}>
        <table>
          <thead><tr>
            {th("label", title.replace("By ", "").replace(/^./, (c) => c.toUpperCase()), "l")}
            {th("water", "Water")}{th("sewer", "Sewer")}{th("levy", "Levy")}
            <th className="l" style={{ width: 150 }}>Share of billing</th>
            {th("volume", "Volume m³")}{th("collected", "Collected")}{th("active", "Active")}{th("accounts", "Accounts")}
          </tr></thead>
          <tbody>
            {sorted.map((r) => {
              const b = r.water + r.sewer + r.levy;
              return (
                <tr key={r.label}>
                  <td className="l"><a href="#" onClick={(e) => { e.preventDefault(); onPick(dim, r.label); }}>{r.label}</a></td>
                  <td>{n0(r.water)}</td><td>{n0(r.sewer)}</td><td>{n0(r.levy)}</td>
                  <td className="l"><div className="minibar" title={kes(b)}>
                    <span style={{ width: `${(r.water / max) * 100}%`, background: C.water }} />
                    <span style={{ width: `${(r.sewer / max) * 100}%`, background: C.sewer }} />
                    <span style={{ width: `${(r.levy / max) * 100}%`, background: C.levy }} />
                  </div></td>
                  <td>{n0(r.volume)}</td><td>{n0(r.collected)}</td><td>{n0(r.active)}</td><td>{n0(r.accounts)}</td>
                </tr>
              );
            })}
            <tr className="total">
              <td className="l">Total</td><td>{n0(tot("water"))}</td><td>{n0(tot("sewer"))}</td><td>{n0(tot("levy"))}</td><td></td>
              <td>{n0(tot("volume"))}</td><td>{n0(tot("collected"))}</td><td>{n0(tot("active"))}</td><td>{n0(tot("accounts"))}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Counts({ title, rows, onPick }: { title: string; rows: any[]; onPick: (v: string) => void }) {
  const max = Math.max(1, ...rows.map((r) => r.n));
  const total = rows.reduce((a, r) => a + r.n, 0);
  return (
    <div className="card">
      <h2>{title}</h2>
      {rows.length === 0 ? <div className="muted">No accounts.</div> : rows.map((r) => (
        <div key={r.label} className="count-row" onClick={() => onPick(r.value ?? r.label)} title="Click to filter">
          <span className="count-label">{r.label}</span>
          <span className="count-bar"><span style={{ width: `${(r.n / max) * 100}%` }} /></span>
          <span className="count-n">{n0(r.n)}</span>
          <span className="count-p muted">{pct(r.n / total)}</span>
        </div>
      ))}
    </div>
  );
}
