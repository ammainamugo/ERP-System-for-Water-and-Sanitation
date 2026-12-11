import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { download } from "../api";
import { ErrorBox, Loading, useApi } from "./ui";
import { n0, n2 } from "../format";
import { Icon } from "../icons";

const PAGE = 50;
const svc = (s: any) => String(s ?? "").replace(/_/g, " ").toLowerCase();
const pctTxt = (v: any) => (v === null || v === undefined || Number.isNaN(v) ? "new" : `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)}%`);

/** Pop-up of the accounts behind one figure of the billing analysis, with Excel export. */
export default function AnalysisAccounts({ query, onClose }: { query: string; onClose: () => void }) {
  const r = useApi<any>(`/billing-analysis/accounts?${query}`, [query]);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<[string, boolean] | null>(null);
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
    let x: any[] = s ? d.rows.filter((a: any) => [a.acc_no, a.customer_name, a.route, a.zone, a.exempt_type].some((v) => String(v ?? "").toLowerCase().includes(s))) : d.rows;
    if (sort) {
      const [k, desc] = sort;
      x = [...x].sort((a, b) => {
        const u = a[k], v = b[k];
        const c = typeof u === "number" || typeof v === "number" ? (u ?? -Infinity) - (v ?? -Infinity) : String(u ?? "").localeCompare(String(v ?? ""));
        return desc ? -c : c;
      });
    }
    return x;
  }, [d, q, sort]);
  const shown = rows.slice(page * PAGE, (page + 1) * PAGE);
  const pages = Math.ceil(rows.length / PAGE);
  const th = (k: string, l: string, cls = "") => (
    <th className={`sortable ${cls}`} onClick={() => { setSort([k, sort?.[0] === k ? !sort[1] : true]); setPage(0); }}>
      {l}{sort?.[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>
  );
  const money = d?.unit === "KES";
  const fmt = (v: any) => (v === null || v === undefined ? "" : money ? n2(v) : n0(v));

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2 style={{ margin: 0 }}>{d ? d.title : "Accounts"}</h2>
            {d && <div className="muted" style={{ marginTop: 4 }}>
              <b>{n0(d.count)}</b> account{d.count === 1 ? "" : "s"}
              {d.kind === "compare" && <> · last month {fmt(d.sums.prev)} · this month {fmt(d.sums.cur)} · change <b>{fmt(d.sums.diff)}</b>{d.unit === "m3" ? " m³" : ""}</>}
            </div>}
          </div>
          <button onClick={() => download(`/billing-analysis/accounts?${query}&export=true`)} disabled={!d || !d.count}>
            <Icon name="upload" size={15} /> Export Excel</button>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <ErrorBox error={r.error} />
        {!d ? <Loading what="Accounts" /> : d.count === 0 ? <div className="muted" style={{ padding: 20 }}>No accounts.</div> : <>
          <div className="toolbar" style={{ margin: "12px 0 10px" }}>
            <input type="search" placeholder="Search account, name, route, zone or exempt type…" value={q} autoFocus
              onChange={(e) => { setQ(e.target.value); setPage(0); }} style={{ flex: 1, maxWidth: 380 }} />
            {q && <span className="muted">{n0(rows.length)} match{rows.length === 1 ? "" : "es"}</span>}
          </div>
          <div className="tbl-wrap" style={{ maxHeight: "58vh" }}>
            <table className="grouped">
              <thead>
                <tr className="band">
                  <th colSpan={2} className="g-acct">Account</th>
                  {d.kind === "compare" && <th colSpan={4} className="g-cmp">{d.title.split(" · ")[0]}{d.unit === "m3" ? " (m³)" : " (KES)"}</th>}
                  <th colSpan={2} className="g-status">Status</th>
                  <th colSpan={d.kind === "compare" ? 3 : 7} className="g-read">Reading</th>
                  <th colSpan={4} className="g-note">Location &amp; type</th>
                </tr>
                <tr>
                  {th("acc_no", "Account", "l g-acct")}{th("customer_name", "Customer", "l g-acct")}
                  {d.kind === "compare" && <>{th("prev", "Last month", "g-cmp")}{th("cur", "This month", "g-cmp")}{th("diff", "Change", "g-cmp")}{th("var", "Variance", "g-cmp")}</>}
                  {th("acc_status", "Now", "l g-status")}{th("p_status", "Last month", "l g-status")}
                  {th("reading", "Now", "l g-read")}{th("p_reading", "Last month", "l g-read")}{th("exempt_type", "Exempt type", "l g-read")}
                  {d.kind !== "compare" && <>{d.kind === "reading" && th("p_cur_rdg", "Last month's current", "g-read")}
                    {th("prev_rdg", "Previous rdg", "g-read")}{th("cur_rdg", "Current rdg", "g-read")}{th("consp", "Consumption", "g-read")}
                    {d.kind === "matrix" && th("water_billed", "Billed m³", "g-read")}</>}
                  {th("zone", "Zone", "l g-note")}{th("route", "Route", "l g-note")}{th("category", "Category", "l g-note")}{th("service", "Service", "l g-note")}
                </tr>
              </thead>
              <tbody>
                {shown.map((a: any) => (
                  <tr key={a.acc_no}>
                    <td className="l"><Link to={`/account/${a.acc_no}`} onClick={onClose}>{a.acc_no}</Link></td>
                    <td className="l" title={a.customer_name}>{String(a.customer_name ?? "").slice(0, 30)}</td>
                    {d.kind === "compare" && <>
                      <td className="g-then">{fmt(a.prev)}</td><td className="g-now">{fmt(a.cur)}</td>
                      <td className={`g-var ${a.diff > 0 ? "up" : a.diff < 0 ? "down" : ""}`}>{fmt(a.diff)}</td>
                      <td className="g-var"><span className={`vchip ${vcls(a.var)}`}>{pctTxt(a.var)}</span></td></>}
                    <td className="l t-status">{a.acc_status}</td>
                    <td className={`l t-status ${a.p_status && a.p_status !== a.acc_status ? "diff-cell" : ""}`}>{a.p_status ?? <span className="muted">new</span>}</td>
                    <td className="l t-read">{a.reading ?? <span className="muted">–</span>}</td>
                    <td className={`l t-read ${(a.p_reading ?? "") !== (a.reading ?? "") ? "diff-cell" : ""}`}>{a.p_reading ?? <span className="muted">–</span>}</td>
                    <td className="l t-read">{a.exempt_type}</td>
                    {d.kind !== "compare" && <>{d.kind === "reading" && <td className={`t-read ${a.p_cur_rdg !== null && a.prev_rdg !== null && a.p_cur_rdg !== a.prev_rdg ? "diff-cell" : ""}`}>{n0(a.p_cur_rdg)}</td>}
                      <td className="t-read">{n0(a.prev_rdg)}</td><td className="t-read">{n0(a.cur_rdg)}</td><td className="t-read">{n0(a.consp)}</td>
                      {d.kind === "matrix" && <td className="t-read">{n0(a.water_billed)}</td>}</>}
                    <td className="l">{a.zone}</td><td className="l">{a.route}</td>
                    <td className="l" title={a.category}>{String(a.category ?? "").slice(0, 22)}</td><td className="l">{svc(a.service)}</td>
                  </tr>
                ))}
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
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>Shaded cells differ from last month. Click an account number to open it.</div>
        </>}
      </div>
    </div>
  );
}

export function vcls(v: number | null | undefined) {
  if (v === null || v === undefined || Number.isNaN(v)) return "v-new";
  const a = Math.abs(v);
  if (a < 0.0005) return "v-zero";
  return `${v > 0 ? "v-up" : "v-down"} ${a >= 0.5 ? "v-big" : a >= 0.1 ? "v-mid" : ""}`;
}
export { pctTxt };
