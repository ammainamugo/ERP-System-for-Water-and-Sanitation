import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { download } from "../api";
import { ErrorBox, Loading, useApi } from "./ui";
import { kes, month, n0 } from "../format";
import { Icon } from "../icons";

const KEYS = Array.from({ length: 11 }, (_, i) => `b${i}`);
const PAGE = 50;

/** Pop-up list of the accounts behind one cell of the ageing table, with Excel export. */
export default function AgingAccounts({ query, onClose }: { query: string; onClose: () => void }) {
  const r = useApi<any>(`/aging/accounts?${query}`, [query]);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<[string, boolean]>(["amount", true]);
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
    let x: any[] = s ? d.rows.filter((a: any) => [a.acc_no, a.customer_name, a.route, a.zone].some((v) => String(v ?? "").toLowerCase().includes(s))) : d.rows;
    const [k, desc] = sort;
    return [...x].sort((a, b) => {
      const u = a[k], v = b[k];
      const c = typeof u === "string" || typeof v === "string" ? String(u ?? "").localeCompare(String(v ?? "")) : (u ?? 0) - (v ?? 0);
      return desc ? -c : c;
    });
  }, [d, q, sort]);
  const shown = rows.slice(page * PAGE, page * PAGE + PAGE);
  const pages = Math.ceil(rows.length / PAGE);
  const isBand = d && KEYS.includes(d.measure);
  const th = (k: string, l: string, cls = "") => (
    <th className={`sortable ${cls}`} onClick={() => { setSort([k, sort[0] === k ? !sort[1] : true]); setPage(0); }}>
      {l}{sort[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>
  );
  // the ten bands other than the clicked one, shown compactly for context
  const spread = (a: any) => KEYS.map((k, i) => a[k] > 0 ? { k, i, v: a[k] } : null).filter(Boolean) as any[];

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2 style={{ margin: 0 }}>{d ? d.title : "Accounts"}</h2>
            {d && <div className="muted" style={{ marginTop: 4 }}>
              As at end of {month(d.period)} · <b>{n0(d.count)}</b> account{d.count === 1 ? "" : "s"} · <b>{kes(d.amount)}</b>
            </div>}
          </div>
          <button onClick={() => download(`/aging/accounts/export?${query}`)} disabled={!d || !d.count}>
            <Icon name="upload" size={15} /> Export Excel</button>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <ErrorBox error={r.error} />
        {!d ? <Loading what="Accounts" /> : d.count === 0 ? <div className="muted" style={{ padding: 20 }}>No accounts.</div> : <>
          <div className="toolbar" style={{ margin: "12px 0 10px" }}>
            <input type="search" placeholder="Search account, name, route or zone…" value={q} autoFocus
              onChange={(e) => { setQ(e.target.value); setPage(0); }} style={{ flex: 1, maxWidth: 360 }} />
            {q && <span className="muted">{n0(rows.length)} match{rows.length === 1 ? "" : "es"}</span>}
          </div>
          <div className="tbl-wrap" style={{ maxHeight: "58vh" }}>
            <table>
              <thead><tr>
                {th("acc_no", "Account", "l")}{th("customer_name", "Customer name", "l")}
                {th("zone", "Zone", "l")}{th("route", "Route", "l")}{th("category", "Category", "l")}
                {th("acc_status", "Status", "l")}{th("service", "Service", "l")}
                {th("amount", d.measure_label, "strong")}
                {isBand && th("debt", "Total debt")}
                {th("balance", "Closing balance")}
                <th className="l">Age spread of the debt</th>
              </tr></thead>
              <tbody>
                {shown.map((a: any) => (
                  <tr key={a.acc_no}>
                    <td className="l"><Link to={`/account/${a.acc_no}`} onClick={onClose}>{a.acc_no}</Link></td>
                    <td className="l" title={a.customer_name}>{String(a.customer_name ?? "").slice(0, 32)}</td>
                    <td className="l">{a.zone}</td><td className="l">{a.route}</td>
                    <td className="l" title={a.category}>{String(a.category ?? "").slice(0, 22)}</td>
                    <td className="l">{a.acc_status}</td>
                    <td className="l">{String(a.service ?? "").replace(/_/g, " ").toLowerCase()}</td>
                    <td className="strong">{n0(a.amount)}</td>
                    {isBand && <td>{n0(a.debt)}</td>}
                    <td>{n0(a.balance)}</td>
                    <td className="l"><div className="spread" title={spread(a).map((s) => `${d.buckets[s.i]}: ${n0(s.v)}`).join("\n")}>
                      {a.debt > 0 && spread(a).map((s) => <span key={s.k} className={s.k === d.measure ? "hit" : ""}
                        style={{ width: `${(s.v / a.debt) * 100}%` }} />)}
                    </div></td>
                  </tr>
                ))}
                <tr className="total">
                  <td className="l" colSpan={7}>{q ? `Total of ${n0(rows.length)} matching` : "Total"}</td>
                  <td className="strong">{n0(rows.reduce((s, a) => s + a.amount, 0))}</td>
                  {isBand && <td>{n0(rows.reduce((s, a) => s + a.debt, 0))}</td>}
                  <td>{n0(rows.reduce((s, a) => s + a.balance, 0))}</td><td></td>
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
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            The bar shows how each account's debt splits by age, oldest to the right{isBand ? "; the dark part is the clicked band" : ""}. Click an account number to open it.
          </div>
        </>}
      </div>
    </div>
  );
}
