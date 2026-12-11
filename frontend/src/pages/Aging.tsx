import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, qs } from "../api";
import AgingAccounts from "../components/AgingAccounts";
import MultiSelect from "../components/MultiSelect";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { compact, kes, month, n0, pct } from "../format";
import { Icon } from "../icons";
import { useUploadEvents } from "../uploadQueue";
import { activeStatuses, useRefData } from "../refdata";

const GROUPS: [string, string][] = [["scheme", "Scheme"], ["zone", "Zone"], ["route", "Route"], ["category", "Category"],
  ["status", "Status"], ["service", "Service"], ["bill_type", "Bill type"], ["account", "Account"]];
const FILTERS = ["scheme", "zone", "route", "category", "service", "status"] as const;
type F = typeof FILTERS[number];
const COL_TO_FILTER: Record<string, F> = { scheme: "scheme", zone: "zone", route: "route", category: "category",
  acc_status: "status", service: "service" };
const KEYS = Array.from({ length: 11 }, (_, i) => `b${i}`);
const PAGE = 100;

export default function Aging() {
  const ACTIVE = activeStatuses(useRefData());
  const [sp, setSp] = useSearchParams();
  const group = sp.get("group")?.split(",").filter(Boolean) ?? ["zone"];
  const f: Record<F, string[]> = Object.fromEntries(FILTERS.map((d) => [d, sp.get(d)?.split(",").filter(Boolean) ?? []])) as any;
  const params = { period: sp.get("period") ?? "", group: group.join(","), ...Object.fromEntries(FILTERS.map((d) => [d, f[d].join(",")])) };
  const query = qs(params);
  const data = useApi<any>(`/aging?${query}`, [query]);
  const opts = useApi<any>("/dashboard/options");
  useUploadEvents(() => data.reload());

  const set = (changes: Record<string, string | string[] | null>) => {
    const n = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(changes)) {
      const s = Array.isArray(v) ? v.join(",") : v;
      if (s) n.set(k, s); else n.delete(k);
    }
    setSp(n, { replace: true });
  };
  const toggleGroup = (g: string) =>
    set({ group: group.includes(g) ? group.filter((x) => x !== g) : [...group, g] });

  const o = opts.data;
  const zoneOpts = useMemo(() => (o?.zones ?? []).filter((z: any) => !f.scheme.length || f.scheme.includes(z.scheme))
    .map((z: any) => ({ value: z.zone, group: z.scheme })), [o, f.scheme.join()]);
  const zs = new Set(f.zone.length ? f.zone : zoneOpts.map((z: any) => z.value));
  const routeOpts = useMemo(() => (o?.routes ?? []).filter((r: any) => zs.has(r.zone))
    .map((r: any) => ({ value: r.route, group: r.zone })), [o, [...zs].join()]);
  const nFilters = FILTERS.filter((d) => f[d].length).length;
  const d = data.data;

  return (
    <>
      <PageHeader title="Debt ageing"
        sub={<>Unpaid balances at the end of the month, aged by how long ago they were billed. Payments are taken to clear the oldest debt first. Group by any combination of fields — including bill type (water, sewer, meter rent, levy, reconnection …); filters narrow the accounts included.</>}
        actions={<button onClick={() => download(`/aging/export?${query}`)}><Icon name="upload" size={15} /> Export Excel</button>} />

      <div className="card filters">
        <div className="filter-row">
          <label className="f">As at end of
            <select value={sp.get("period") ?? d?.period ?? ""} onChange={(e) => set({ period: e.target.value })}>
              {[...(d?.periods ?? o?.months ?? [])].reverse().map((m: string) => <option key={m} value={m}>{month(m)}</option>)}
            </select>
          </label>
          {o && <>
            <MultiSelect label="Scheme" options={o.schemes.map((s: string) => ({ value: s }))} value={f.scheme}
              onChange={(v) => set({ scheme: v, zone: f.zone.filter((z) => !v.length || o.zones.some((x: any) => x.zone === z && v.includes(x.scheme))) })} width={140} />
            <MultiSelect label="Zone" options={zoneOpts} value={f.zone} onChange={(v) => set({ zone: v })} />
            <MultiSelect label="Route" options={routeOpts} value={f.route} onChange={(v) => set({ route: v })} width={150} />
            <MultiSelect label="Category" options={o.categories.map((s: string) => ({ value: s }))} value={f.category} onChange={(v) => set({ category: v })} width={190} />
            <MultiSelect label="Service" options={o.services.map((s: string) => ({ value: s, label: s.replace(/_/g, " ").toLowerCase() }))} value={f.service} onChange={(v) => set({ service: v })} width={160} />
            <MultiSelect label="Status" options={o.statuses.map((s: string) => ({ value: s, group: ACTIVE.includes(s) ? "Active" : "Inactive" }))
              .sort((a: any, b: any) => a.group.localeCompare(b.group) || a.value.localeCompare(b.value))}
              value={f.status} onChange={(v) => set({ status: v })} width={150} />
          </>}
        </div>
        <div className="filter-row small">
          <span className="muted" style={{ fontSize: 12.5, marginRight: 4 }}>Group by</span>
          {GROUPS.map(([k, l]) => {
            const i = group.indexOf(k);
            return <button key={k} className={`chip ${i >= 0 ? "on" : ""}`} onClick={() => toggleGroup(k)}>
              {i >= 0 && group.length > 1 ? `${i + 1}. ` : ""}{l}</button>;
          })}
          {group.length > 0 && <button className="ghost small" onClick={() => set({ group: "none" })}>No grouping</button>}
          <span className="spacer" />
          {nFilters > 0 && <button className="ghost small" onClick={() => set(Object.fromEntries(FILTERS.map((k) => [k, null])))}>
            <Icon name="x" size={14} /> Clear filters</button>}
        </div>
        {nFilters > 0 && (
          <div className="chips applied">
            {FILTERS.flatMap((k) => f[k].map((v) => (
              <span key={k + v} className="chip on" onClick={() => set({ [k]: f[k].filter((x) => x !== v) })} title="Remove">
                {k}: {v} <Icon name="x" size={12} /></span>)))}
          </div>
        )}
      </div>

      <ErrorBox error={data.error} />
      {!d ? <Loading what="Ageing balances" /> : !d.totals ? <div className="card muted">No balances for this month and these filters.</div>
        : <Body d={d} loading={data.loading} filterQuery={qs({ period: d.period, ...Object.fromEntries(FILTERS.map((k) => [k, f[k].join(",")])) })}
            drill={(row) => {
              const ch: Record<string, string[] | string> = { group: "account" };
              d.columns.forEach((c: string) => { if (COL_TO_FILTER[c] && row[c] !== "(blank)") ch[COL_TO_FILTER[c]] = [row[c]]; });
              set(ch);
            }} />}
    </>
  );
}

const ROW_KEY: Record<string, string> = { scheme: "k_scheme", zone: "k_zone", route: "k_route", category: "k_category",
  acc_status: "k_status", service: "k_service", bill_type: "k_bill_type" };

const SEP = "\u241f";
const NUM_KEYS = [...KEYS, "debt", "credit", "net", "debtor", "in_credit"];

function Body({ d, loading, drill, filterQuery }: { d: any; loading: boolean; drill: (row: any) => void; filterQuery: string }) {
  const [cellQ, setCellQ] = useState<string | null>(null);
  // Table filters: one per grouping level. Level 1 lists its values A-Z; each next level lists its
  // values under every value of the levels before it (e.g. CBD › ON, CBD › CA, then CCCR › ...).
  const dimCols: string[] = (d.columns as string[]).filter((c) => c !== "acc_no" && c !== "customer_name");
  const [sel, setSel] = useState<string[][]>([]);
  useEffect(() => setSel([]), [d.period, d.group.join(), filterQuery]);
  const prefix = (r: any, k: number) => dimCols.slice(0, k + 1).map((c) => String(r[c] ?? "(blank)")).join(SEP);
  const passes = (r: any, upto: number) => sel.slice(0, upto).every((vals, k) => !vals?.length || vals.includes(prefix(r, k)));
  const levelOpts = useMemo(() => dimCols.map((c, k) => {
    const keys = new Map<string, string[]>();
    for (const r of d.rows) if (passes(r, k)) keys.set(prefix(r, k), dimCols.slice(0, k + 1).map((x) => String(r[x] ?? "(blank)")));
    return [...keys.entries()]
      .sort((a, b) => a[1].map((x, i) => x.localeCompare(b[1][i])).find((v) => v !== 0) ?? 0)
      .map(([value, parts]) => ({ value, label: parts[k], group: k ? parts.slice(0, k).join(" › ") : undefined }));
  }), [d, sel]);
  const tableFiltered = sel.some((v) => v?.length);
  const baseRows: any[] = useMemo(() => (tableFiltered ? d.rows.filter((r: any) => passes(r, dimCols.length)) : d.rows), [d, sel]);
  const setLevel = (k: number, v: string[]) => {
    const n = [...sel]; n[k] = v;
    // values of deeper levels that no longer fall under the chosen ones are dropped
    for (let j = k + 1; j < n.length; j++) if (n[j]?.length) n[j] = n[j].filter((x) => v.length === 0 || v.some((p) => x.startsWith(p + SEP)));
    setSel(n);
  };
  // open the accounts behind a cell: the row's group values (none for the totals row) + the column
  const open = (row: any | null, measure: string) => {
    const keys: Record<string, string> = {};
    if (row) d.columns.forEach((c: string) => { if (ROW_KEY[c]) keys[ROW_KEY[c]] = row[c]; });
    setCellQ(`${filterQuery}&${qs({ measure, ...keys })}`);
  };
  const t = useMemo(() => {
    if (!tableFiltered) return d.totals;
    const o: any = {};
    for (const k of NUM_KEYS) o[k] = baseRows.reduce((a, r) => a + (Number(r[k]) || 0), 0);
    return o;
  }, [d, baseRows, tableFiltered]);
  const labels: string[] = d.buckets;
  const sumOf = (from: number, to = 10) => KEYS.slice(from, to + 1).reduce((a, k) => a + t[k], 0);
  const chart = labels.map((l, i) => ({ l: l.replace(" days", "d").replace(" years", "y").replace("Over 5y", "5y+"), full: l, v: t[KEYS[i]] }));
  const [view, setView] = useState<"kes" | "pct">("kes");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<[string, boolean]>(["debt", true]);
  const [page, setPage] = useState(0);
  const isAccount = d.group.includes("account");
  const cols: string[] = d.columns;
  const colLabel = (c: string) => ({ acc_no: "Account", customer_name: "Customer name", acc_status: "Status" } as any)[c]
    ?? d.group_labels[cols.indexOf(c)] ?? c;

  const rows = useMemo(() => {
    const s = q.trim().toLowerCase();
    let r: any[] = s ? baseRows.filter((x: any) => cols.some((c) => String(x[c] ?? "").toLowerCase().includes(s))) : baseRows;
    const [k, desc] = sort;
    r = [...r].sort((a, b) => {
      const x = a[k], y = b[k];
      const c = typeof x === "string" ? x.localeCompare(y) : x - y;
      return desc ? -c : c;
    });
    return r;
  }, [d, q, sort, baseRows]);
  const pages = Math.ceil(rows.length / PAGE);
  const shown = cols.length ? rows.slice(page * PAGE, page * PAGE + PAGE) : [];
  const cell = (r: any, k: string) => {
    const v = r[k];
    if (view === "pct") return r.debt ? (v ? pct(v / r.debt, 1) : "–") : "–";
    return v ? n0(v) : "–";
  };
  const heat = (r: any, k: string) => {
    if (!r.debt || !r[k]) return "";
    const s = r[k] / r.debt;
    return s >= 0.5 ? "heat-4" : s >= 0.3 ? "heat-3" : s >= 0.15 ? "heat-2" : s >= 0.05 ? "heat-1" : "";
  };
  const th = (k: string, l: string, cls = "") => (
    <th key={k} className={`sortable ${cls}`} onClick={() => { setSort([k, sort[0] === k ? !sort[1] : true]); setPage(0); }}>
      {l}{sort[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>
  );

  return (
    <div style={{ opacity: loading ? 0.55 : 1, transition: "opacity .15s" }}>
      <div className="grid g6" style={{ marginBottom: 18 }}>
        <Stat label={`Total debt · ${month(d.period)}`} value={kes(t.debt)} hint={`${n0(t.debtor)} accounts owe money`} />
        <Stat label="Current (billed this month)" value={kes(t.b0)} hint={`${pct(t.b0 / t.debt)} of debt`} />
        <Stat label="Over 90 days" value={kes(sumOf(3))} hint={`${pct(sumOf(3) / t.debt)} of debt`} tone="warn" />
        <Stat label="Over 1 year" value={kes(sumOf(6))} hint={`${pct(sumOf(6) / t.debt)} of debt`} tone="bad" />
        <Stat label="Credit balances" value={kes(-t.credit)} hint={`${n0(t.in_credit)} accounts in credit`} />
        <Stat label="Net balance" value={kes(t.net)} hint="Debt less credit balances" />
      </div>

      <div className="card">
        <h2>Debt by age (KES)</h2>
        <ResponsiveContainer width="100%" height={250}>
          <BarChart data={chart} margin={{ top: 22, right: 8, left: 0, bottom: 0 }}>
            <CartesianGrid stroke="#eef1f5" vertical={false} />
            <XAxis dataKey="l" fontSize={11.5} tickLine={false} interval={0} />
            <YAxis tickFormatter={compact} fontSize={11} width={52} axisLine={false} tickLine={false} />
            <Tooltip formatter={(v: any) => [kes(v), "Debt"]} labelFormatter={(_, p: any) => p?.[0]?.payload?.full ?? ""} cursor={{ fill: "#f2f5f9" }} />
            <Bar dataKey="v" fill="#257de0" radius={[4, 4, 0, 0]} maxBarSize={56}>
              <LabelList dataKey="v" position="top" formatter={(v: any) => compact(v)} fontSize={11} fill="#475467" />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
        {d.notes.map((n: string) => <div key={n} className="muted" style={{ fontSize: 12.5, marginTop: 6 }}>{n}</div>)}
      </div>

      <div className="card">
        {dimCols.length > 0 && (
          <div className="dyn-filters">
            <span className="muted dyn-label">Table filters</span>
            {dimCols.map((c, k) => (
              <MultiSelect key={c} label={`${k + 1}. ${colLabel(c)}${k ? ` (by ${dimCols.slice(0, k).map(colLabel).join(" › ").toLowerCase()})` : ""}`}
                options={levelOpts[k]} value={sel[k] ?? []} onChange={(v) => { setLevel(k, v); setPage(0); }} width={k ? 260 : 200} />))}
            {tableFiltered && <button className="ghost small" onClick={() => setSel([])}><Icon name="x" size={14} /> Clear table filters</button>}
            {tableFiltered && <button className="secondary small" onClick={() => exportCsv(rows, cols, colLabel, labels)}>Download these rows (CSV)</button>}
          </div>
        )}
        <div className="toolbar" style={{ marginBottom: 10 }}>
          <h2 style={{ margin: 0, flex: 1 }}>
            {cols.length ? `By ${d.group_labels.join(" › ").toLowerCase()}` : "All accounts"}
            <span className="muted" style={{ fontWeight: 400 }}> · {tableFiltered ? `${n0(baseRows.length)} of ` : ""}{n0(d.row_count)} row{d.row_count === 1 ? "" : "s"}</span>
          </h2>
          {cols.length > 0 && <input type="search" placeholder={isAccount ? "Search account or name…" : "Search…"} value={q}
            onChange={(e) => { setQ(e.target.value); setPage(0); }} />}
          <div className="seg">
            <button className={view === "kes" ? "on" : ""} onClick={() => setView("kes")}>KES</button>
            <button className={view === "pct" ? "on" : ""} onClick={() => setView("pct")}>% of row</button>
          </div>
        </div>
        <div className="tbl-wrap aging-tbl" key={`${d.period}|${d.group.join()}|${d.row_count}|${d.totals.debt}`}>
          <table>
            <thead><tr>
              {cols.map((c) => th(c, colLabel(c), "l"))}
              {labels.map((l, i) => th(KEYS[i], l))}
              {th("debt", "Total debt", "strong")}{th("credit", "Credit")}{th("net", "Net")}
              {isAccount ? <th></th> : th("debtor", "Debtors")}
              {!isAccount && cols.length > 0 && <th></th>}
            </tr></thead>
            <tbody>
              {shown.map((r: any, i: number) => (
                <tr key={cols.map((c) => r[c]).join("|") || i}>
                  {cols.map((c) => <td key={c} className="l" title={r[c]}>
                    {c === "acc_no" ? <Link to={`/account/${r[c]}`}>{r[c]}</Link> : c === "customer_name" ? String(r[c] ?? "").slice(0, 34) : r[c]}</td>)}
                  {KEYS.map((k) => <Num key={k} v={r[k]} click={!isAccount} onClick={() => open(r, k)}
                    className={view === "pct" ? heat(r, k) : ""}>{cell(r, k)}</Num>)}
                  <Num v={r.debt} click={!isAccount} onClick={() => open(r, "debt")} className="strong">{n0(r.debt)}</Num>
                  <Num v={r.credit} click={!isAccount} onClick={() => open(r, "credit")}>{r.credit ? n0(r.credit) : "–"}</Num>
                  <td>{n0(r.net)}</td>
                  {isAccount ? <td></td> : <Num v={r.debtor} click onClick={() => open(r, "debtor")}>{n0(r.debtor)}</Num>}
                  {!isAccount && cols.length > 0 && <td className="l"><button className="ghost small" onClick={() => drill(r)}>Accounts →</button></td>}
                </tr>
              ))}
              <tr className="total">
                {cols.length ? <td className="l" colSpan={cols.length}>{tableFiltered ? "Total of the filtered rows" : q ? "Total (all rows, not only the search)" : "Total"}</td> : null}
                {KEYS.map((k) => <Num key={k} v={t[k]} click={!tableFiltered} onClick={() => open(null, k)}>{view === "pct" ? pct(t[k] / t.debt) : n0(t[k])}</Num>)}
                <Num v={t.debt} click={!tableFiltered} onClick={() => open(null, "debt")} className="strong">{n0(t.debt)}</Num>
                <Num v={t.credit} click={!tableFiltered} onClick={() => open(null, "credit")}>{n0(t.credit)}</Num><td>{n0(t.net)}</td>
                {isAccount ? <td></td> : <Num v={t.debtor} click={!tableFiltered} onClick={() => open(null, "debtor")}>{n0(t.debtor)}</Num>}
                {!isAccount && cols.length > 0 && <td></td>}
              </tr>
            </tbody>
          </table>
        </div>
        {pages > 1 && (
          <div className="pager">
            {n0(page * PAGE + 1)}–{n0(Math.min(rows.length, (page + 1) * PAGE))} of {n0(rows.length)}
            <button className="secondary small" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <button className="secondary small" disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        )}
        {cellQ && <AgingAccounts query={cellQ} onClose={() => setCellQ(null)} />}
        <div className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
          {!isAccount && <b>Click any amount to list the accounts behind it. </b>}Debt is each account's closing balance in the posted listing for {month(d.period)}, spread over the months it was billed, newest first.
          Monthly charges are the listing's total bill plus debit adjustments. Credit balances are not aged.
          {!isAccount && cols.length > 0 && " Use “Accounts →” to list the accounts behind a row."}
        </div>
      </div>
    </div>
  );
}

function exportCsv(rows: any[], cols: string[], colLabel: (c: string) => string, labels: string[]) {
  const head = [...cols.map(colLabel), ...labels, "Total debt", "Credit", "Net", "Debtors"];
  const esc = (v: any) => { const x = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(x) ? `"${x.replace(/"/g, '""')}"` : x; };
  const lines = [head.map(esc).join(","), ...rows.map((r) => [...cols.map((c) => r[c]), ...KEYS.map((k) => r[k]), r.debt, r.credit, r.net, r.debtor].map(esc).join(","))];
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  a.download = "debt_ageing_filtered.csv";
  a.click();
}

/** A table amount that opens its accounts when clicked (only when there is something to show). */
function Num({ v, click, onClick, className = "", children }: { v: number; click: boolean; onClick: () => void; className?: string; children: any }) {
  const live = click && !!v;
  return (
    <td className={`${className} ${live ? "cell-link" : ""}`} onClick={live ? onClick : undefined}
        title={live ? "Show these accounts" : undefined} role={live ? "button" : undefined} tabIndex={live ? 0 : undefined}
        onKeyDown={live ? (e) => { if (e.key === "Enter") onClick(); } : undefined}>
      {children}
    </td>
  );
}
