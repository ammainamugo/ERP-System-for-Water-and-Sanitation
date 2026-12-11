import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { download, qs } from "../api";
import { CascadeBar, downloadCsv, useCascade } from "../components/CascadeFilters";
import MultiSelect from "../components/MultiSelect";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { kes, month, n0 } from "../format";
import { Icon } from "../icons";
import { useUploadEvents } from "../uploadQueue";
import { activeStatuses, useRefData } from "../refdata";

const GROUPS: [string, string][] = [["scheme", "Scheme"], ["zone", "Zone"], ["route", "Route"], ["category", "Category"],
  ["status", "Status"], ["service", "Service"], ["bill_type", "Bill type"]];
const FILTERS = ["scheme", "zone", "route", "category", "service", "status"] as const;
type F = typeof FILTERS[number];
const ROW_KEY: Record<string, string> = { scheme: "k_scheme", zone: "k_zone", route: "k_route", category: "k_category",
  acc_status: "k_status", service: "k_service", bill_type: "k_bill_type" };
const BANDS = ["m0", "m1", "m2", "m3"];
const AGE = Array.from({ length: 11 }, (_, i) => `b${i}`);
const v0 = (x: any) => (x === null || x === undefined ? "–" : n0(x));
const PAGE = 100;

/** Accounts that are still billed but have not paid for N months or more, grouped by any fields. */
export default function NonPaying() {
  const ACTIVE = activeStatuses(useRefData());
  const [sp, setSp] = useSearchParams();
  const group = sp.get("group") === "none" ? [] : sp.get("group")?.split(",").filter(Boolean) ?? ["zone", "route"];
  const f: Record<F, string[]> = Object.fromEntries(FILTERS.map((d) => [d, sp.get(d)?.split(",").filter(Boolean) ?? []])) as any;
  const months = Number(sp.get("months") ?? 3) || 3;
  const minBal = sp.get("min_balance") ?? "";
  const filterParams = { asof: sp.get("asof") ?? "", months: String(months), min_balance: minBal,
    ...Object.fromEntries(FILTERS.map((d) => [d, f[d].join(",")])) };
  const query = qs({ ...filterParams, group: group.join(",") });
  const data = useApi<any>(`/reports/nonpaying?${query}`, [query]);
  const opts = useApi<any>("/dashboard/options");
  useUploadEvents(() => data.reload());
  const [cellQ, setCellQ] = useState<{ q: string; title: string } | null>(null);

  const set = (changes: Record<string, string | string[] | null>) => {
    const n = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(changes)) {
      const s = Array.isArray(v) ? v.join(",") : v;
      if (s) n.set(k, s); else n.delete(k);
    }
    setSp(n, { replace: true });
  };
  const toggleGroup = (g: string) => {
    const next = group.includes(g) ? group.filter((x) => x !== g) : [...group, g];
    set({ group: next.length ? next : "none" });
  };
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
      <PageHeader title="Billed, not paying"
        sub={<>Accounts still being billed that have made no payment for the chosen number of months or more, as at the end of a month.
          Group by any fields, including bill type; see how long since they paid, or what they owe aged like the debt ageing report. Click a count to list the accounts.</>}
        actions={<button onClick={() => download(`/reports/nonpaying/export?${query}`)}><Icon name="upload" size={15} /> Export Excel</button>} />

      <div className="card filters">
        <div className="filter-row">
          <label className="f">As at end of
            <select value={sp.get("asof") ?? d?.asof ?? ""} onChange={(e) => set({ asof: e.target.value })}>
              {[...(d?.periods ?? o?.months ?? [])].reverse().map((m: string) => <option key={m} value={m}>{month(m)}</option>)}
            </select>
          </label>
          <label className="f">No payment for at least
            <select value={months} onChange={(e) => set({ months: e.target.value })}>
              {[1, 2, 3, 4, 6, 9, 12, 18, 24, 36].map((m) => <option key={m} value={m}>{m} month{m === 1 ? "" : "s"}</option>)}
            </select>
          </label>
          <label className="f">Balance at least (KES)
            <input type="number" min={0} step={100} value={minBal} placeholder="0" style={{ width: 120, height: 38 }}
              onChange={(e) => set({ min_balance: e.target.value })} />
          </label>
          {o && <>
            <MultiSelect label="Scheme" options={o.schemes.map((s: string) => ({ value: s }))} value={f.scheme}
              onChange={(v) => set({ scheme: v })} width={130} />
            <MultiSelect label="Zone" options={zoneOpts} value={f.zone} onChange={(v) => set({ zone: v })} width={140} />
            <MultiSelect label="Route" options={routeOpts} value={f.route} onChange={(v) => set({ route: v })} width={140} />
            <MultiSelect label="Category" options={o.categories.map((s: string) => ({ value: s }))} value={f.category} onChange={(v) => set({ category: v })} width={170} />
            <MultiSelect label="Service" options={o.services.map((s: string) => ({ value: s, label: s.replace(/_/g, " ").toLowerCase() }))} value={f.service} onChange={(v) => set({ service: v })} width={150} />
            <MultiSelect label="Status" options={o.statuses.map((s: string) => ({ value: s, group: ACTIVE.includes(s) ? "Active" : "Inactive" }))
              .sort((a: any, b: any) => a.group.localeCompare(b.group) || a.value.localeCompare(b.value))}
              value={f.status} onChange={(v) => set({ status: v })} width={140} />
          </>}
        </div>
        <div className="filter-row small">
          <span className="muted" style={{ fontSize: 12.5, marginRight: 4 }}>Group by</span>
          {GROUPS.map(([k, l]) => {
            const i = group.indexOf(k);
            return <button key={k} className={`chip ${i >= 0 ? "on" : ""}`} onClick={() => toggleGroup(k)}>
              {i >= 0 && group.length > 1 ? `${i + 1}. ` : ""}{l}</button>;
          })}
          <span className="spacer" />
          {nFilters > 0 && <button className="ghost small" onClick={() => set(Object.fromEntries(FILTERS.map((k) => [k, null])))}>
            <Icon name="x" size={14} /> Clear filters</button>}
        </div>
      </div>

      <ErrorBox error={data.error} />
      {!d ? <Loading what="Accounts" /> : !d.totals
        ? <div className="card muted">No billed account has gone {months} month{months === 1 ? "" : "s"} without paying for this month and these filters.</div>
        : <Body d={d} loading={data.loading}
            open={(row, title) => {
              const keys: Record<string, string> = {};
              if (row) d.columns.forEach((c: string) => { if (ROW_KEY[c]) keys[ROW_KEY[c]] = row[c]; });
              setCellQ({ q: qs({ ...filterParams, ...keys }), title });
            }} />}
      {cellQ && <AccountsModal query={cellQ.q} title={cellQ.title} months={months} onClose={() => setCellQ(null)} />}
    </>
  );
}

function Body({ d, loading, open }: { d: any; loading: boolean; open: (row: any | null, title: string) => void }) {
  const cols: string[] = d.columns;
  const label = (c: string) => d.group_labels[cols.indexOf(c)] ?? c;
  const c = useCascade(d.rows, cols, `${d.asof}|${d.months}|${d.group.join()}|${d.row_count}`);
  const [sort, setSort] = useState<[string, boolean] | null>(null);
  const [page, setPage] = useState(0);
  const [view, setView] = useState<"months" | "age">("months");
  const rows = useMemo(() => {
    if (!sort) return c.filtered;            // server order: A-Z by each grouping level
    const [k, desc] = sort;
    return [...c.filtered].sort((a, b) => {
      const x = a[k], y = b[k];
      const r = typeof x === "string" ? x.localeCompare(y) : (x ?? -1) - (y ?? -1);
      return desc ? -r : r;
    });
  }, [c.filtered, sort]);
  const t = useMemo(() => {
    if (!c.active) return d.totals;
    const o: any = {};
    for (const k of ["accounts", "never", "billed_window", "billed_since_payment", "balance", "debt", ...BANDS, ...AGE])
      o[k] = c.filtered.reduce((a: number, r: any) => a + (Number(r[k]) || 0), 0);
    if (d.split) for (const k of ["billed_window", "billed_since_payment", "balance"]) o[k] = null;
    o.avg_months = o.accounts ? c.filtered.reduce((a: number, r: any) => a + r.avg_months * r.accounts, 0) / o.accounts : 0;
    return o;
  }, [c.filtered, c.active, d]);
  const shown = rows.slice(page * PAGE, page * PAGE + PAGE);
  const pages = Math.ceil(rows.length / PAGE);
  const th = (k: string, l: string, cls = "") => (
    <th key={k} className={`sortable ${cls}`} onClick={() => { setSort([k, sort?.[0] === k ? !sort[1] : true]); setPage(0); }}>
      {l}{sort?.[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>
  );
  const title = (r: any) => cols.map((x) => r[x]).join(" · ");
  const csv = () => downloadCsv("billed_not_paying_filtered.csv",
    [...cols.map(label), "Accounts", "Never paid", ...d.bands.map((b: string) => `Unpaid ${b}`), "Average months", "Billed in window", "Billed since last payment", "Closing balance",
      "Debt owed", ...d.aging_bands.map((b: string) => `Debt ${b}`)],
    rows.map((r: any) => [...cols.map((x) => r[x]), r.accounts, r.never, ...BANDS.map((b) => r[b]), r.avg_months.toFixed(1), r.billed_window, r.billed_since_payment, r.balance,
      r.debt, ...AGE.map((b) => r[b])]));
  const ageCols = AGE.filter((k) => (t[k] ?? 0) > 0.5 || k === "b0");

  return (
    <div style={{ opacity: loading ? 0.55 : 1, transition: "opacity .15s" }}>
      <div className="grid g5" style={{ marginBottom: 18 }}>
        <Stat label={`Accounts · ${month(d.asof)}`} value={n0(t.accounts)} hint={`no payment for ${d.months}+ months`} tone="warn" />
        <Stat label="Owed by these accounts" value={kes(t.debt)} hint={`${kes(t.b0 + t.b1 + t.b2)} of it under 90 days`} tone="bad" />
        <Stat label={`Billed since ${month(d.window_start)}`} value={kes(t.billed_window)} hint="charges with nothing paid" />
        <Stat label="Billed since last payment" value={kes(t.billed_since_payment)} hint={`average ${t.avg_months.toFixed(1)} months unpaid`} />
        <Stat label="Never paid on record" value={n0(t.never)} hint="no receipt since the first listing" />
      </div>
      <div className="card">
        <CascadeBar c={c} dimCols={cols} label={label} onChange={() => setPage(0)}
          extra={<button className="secondary small" onClick={csv}>Download these rows (CSV)</button>} />
        <div className="toolbar" style={{ marginBottom: 10 }}>
          <h2 style={{ margin: 0, flex: 1 }}>
            {cols.length ? `By ${d.group_labels.join(" › ").toLowerCase()}` : "All accounts"}
            <span className="muted" style={{ fontWeight: 400 }}> · {c.active ? `${n0(rows.length)} of ` : ""}{n0(d.row_count)} row{d.row_count === 1 ? "" : "s"}</span>
          </h2>
          <div className="seg">
            <button className={view === "months" ? "on" : ""} onClick={() => setView("months")}>Months without payment</button>
            <button className={view === "age" ? "on" : ""} onClick={() => setView("age")}>Debt by age</button>
          </div>
          {sort && <button className="ghost small" onClick={() => setSort(null)}>Sort A–Z</button>}
        </div>
        <div className="tbl-wrap">
          <table>
            <thead><tr>
              {cols.map((x) => th(x, label(x), "l"))}
              {th("accounts", "Accounts", "strong")}
              {view === "months" ? <>
                {th("never", "Never paid")}
                {d.bands.map((b: string, i: number) => th(BANDS[i], `Unpaid ${b}`))}
                {th("avg_months", "Avg months")}{th("billed_window", "Billed in window")}
                {th("billed_since_payment", "Billed since last payment")}{th("balance", "Closing balance", "strong")}
              </> : <>
                {ageCols.map((k) => th(k, d.aging_bands[AGE.indexOf(k)]))}{th("debt", "Debt owed", "strong")}
              </>}
            </tr></thead>
            <tbody>
              {shown.map((r: any, i: number) => (
                <tr key={cols.map((x) => r[x]).join("|") || i}>
                  {cols.map((x) => <td key={x} className="l">{r[x]}</td>)}
                  <td className="strong cell-link" role="button" onClick={() => open(r, title(r))}>{n0(r.accounts)}</td>
                  {view === "months" ? <>
                    <td>{r.never ? n0(r.never) : "–"}</td>
                    {BANDS.map((b) => <td key={b}>{r[b] ? n0(r[b]) : "–"}</td>)}
                    <td>{r.avg_months.toFixed(1)}</td>
                    <td>{v0(r.billed_window)}</td><td>{v0(r.billed_since_payment)}</td>
                    <td className="strong">{v0(r.balance)}</td>
                  </> : <>
                    {ageCols.map((k) => <td key={k}>{r[k] > 0.5 ? n0(r[k]) : "–"}</td>)}
                    <td className="strong">{n0(r.debt)}</td>
                  </>}
                </tr>))}
              <tr className="total">
                {cols.length ? <td className="l" colSpan={cols.length}>{c.active ? "Total of the filtered rows" : "Total"}</td> : null}
                <td className={`strong ${c.active ? "" : "cell-link"}`} onClick={c.active ? undefined : () => open(null, "All accounts")}>{d.split && c.active ? "–" : n0(t.accounts)}</td>
                {view === "months" ? <>
                  <td>{n0(t.never)}</td>{BANDS.map((b) => <td key={b}>{n0(t[b])}</td>)}
                  <td>{t.avg_months.toFixed(1)}</td><td>{v0(t.billed_window)}</td><td>{v0(t.billed_since_payment)}</td>
                  <td className="strong">{v0(t.balance)}</td>
                </> : <>
                  {ageCols.map((k) => <td key={k}>{n0(t[k])}</td>)}<td className="strong">{n0(t.debt)}</td>
                </>}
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
        {(d.notes ?? []).map((n: string) => <div key={n} className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>{n}</div>)}
        <div className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
          <b>Click an account count to list the accounts.</b> <i>Debt by age</i> ages what each account owes exactly as the Debt ageing report does (payments clear the oldest debt first). An account is included when it had a bill above zero in at least one of the
          last {d.months} month{d.months === 1 ? "" : "s"} ({month(d.window_start)} to {month(d.asof)}) and no payment in that time.
          Months without payment run from the last month with a receipt (or a credit adjustment for a transferred payment) to {month(d.asof)};
          accounts with no payment on record count from their first listing. Grouping fields are the account's values in the {month(d.asof)} listing.
        </div>
      </div>
    </div>
  );
}

const ACC_COLS: [string, string, boolean][] = [["acc_no", "Account", false], ["customer_name", "Customer name", false],
  ["zone", "Zone", false], ["route", "Route", false], ["months_unpaid", "Months unpaid", true],
  ["last_payment_date", "Last payment", false], ["last_payment", "Amount", true], ["balance", "Closing balance", true],
  ["debt", "Debt owed", true], ["b0", "Current", true], ["b1", "31-60 days", true], ["b2", "61-90 days", true],
  ["billed_window", "Billed in window", true], ["billed_since_payment", "Billed since payment", true],
  ["acc_status", "Status", false], ["category", "Category", false], ["service", "Service", false], ["mobile", "Mobile", false]];

function AccountsModal({ query, title, months, onClose }: { query: string; title: string; months: number; onClose: () => void }) {
  const r = useApi<any>(`/reports/nonpaying/accounts?${query}`, [query]);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<[string, boolean]>(["months_unpaid", true]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    document.body.style.overflow = "hidden";
    return () => { document.removeEventListener("keydown", k); document.body.style.overflow = ""; };
  }, [onClose]);
  const d = r.data;
  const rows = useMemo(() => {
    if (!d) return [];
    const s = q.trim().toLowerCase();
    const x: any[] = s ? d.rows.filter((a: any) => [a.acc_no, a.customer_name, a.route, a.zone, a.mobile].some((v) => String(v ?? "").toLowerCase().includes(s))) : d.rows;
    const [k, desc] = sort;
    return [...x].sort((a, b) => {
      const u = a[k], v = b[k];
      const c = typeof u === "number" || typeof v === "number" ? (u ?? -1) - (v ?? -1) : String(u ?? "").localeCompare(String(v ?? ""));
      return desc ? -c : c;
    });
  }, [d, q, sort]);
  const PAGE_M = 50;
  const shown = rows.slice(page * PAGE_M, page * PAGE_M + PAGE_M);
  const pages = Math.ceil(rows.length / PAGE_M);
  const fmt = (k: string, v: any) => v === null || v === undefined ? "–"
    : k === "last_payment_date" ? new Date(v).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" })
    : typeof v === "number" ? (k === "months_unpaid" ? String(v) : n0(v)) : k === "customer_name" ? String(v).slice(0, 34) : v;
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2 style={{ margin: 0 }}>{title} · not paying {months}+ months</h2>
            {d && <div className="muted" style={{ marginTop: 4 }}><b>{n0(d.count)}</b> account{d.count === 1 ? "" : "s"} · owing <b>{kes(d.bill_type ? d.debt : d.balance)}</b>{d.bill_type ? ` for ${d.bill_type} (Debt columns are that bill type)` : ""}
              {d.count > d.rows.length && ` · showing the first ${n0(d.rows.length)} (export for all)`}</div>}
          </div>
          <button className="secondary" disabled={!d || !rows.length}
            onClick={() => downloadCsv("billed_not_paying_accounts.csv", ACC_COLS.map((c) => c[1]), rows.map((a: any) => ACC_COLS.map(([k]) => a[k])))}>
            Download CSV</button>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <ErrorBox error={r.error} />
        {!d ? <Loading what="Accounts" /> : !d.count ? <div className="muted" style={{ padding: 20 }}>No accounts.</div> : <>
          <div className="toolbar" style={{ margin: "12px 0 10px" }}>
            <input type="search" placeholder="Search account, name, route, zone or mobile…" value={q} autoFocus
              onChange={(e) => { setQ(e.target.value); setPage(0); }} style={{ flex: 1, maxWidth: 360 }} />
            {q && <span className="muted">{n0(rows.length)} match{rows.length === 1 ? "" : "es"}</span>}
          </div>
          <div className="tbl-wrap" style={{ maxHeight: "58vh" }}>
            <table>
              <thead><tr>{ACC_COLS.map(([k, l, num]) => (
                <th key={k} className={`sortable ${num ? "" : "l"}`} onClick={() => { setSort([k, sort[0] === k ? !sort[1] : true]); setPage(0); }}>
                  {l}{sort[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>))}</tr></thead>
              <tbody>{shown.map((a: any) => (
                <tr key={a.acc_no}>{ACC_COLS.map(([k, , num]) => (
                  <td key={k} className={num ? (k === "balance" ? "strong" : "") : "l"} title={k === "customer_name" ? a[k] : undefined}>
                    {k === "acc_no" ? <Link to={`/account/${a.acc_no}`}>{a.acc_no}</Link> : fmt(k, a[k])}</td>))}</tr>))}
              </tbody>
            </table>
          </div>
          {pages > 1 && (
            <div className="pager">
              {n0(page * PAGE_M + 1)}–{n0(Math.min(rows.length, (page + 1) * PAGE_M))} of {n0(rows.length)}
              <button className="secondary small" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
              <button className="secondary small" disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>Next</button>
            </div>
          )}
        </>}
      </div>
    </div>
  );
}
