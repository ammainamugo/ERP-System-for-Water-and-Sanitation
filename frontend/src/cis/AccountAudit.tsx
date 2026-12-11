import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { UserBox } from "./common";

const TONE: Record<string, string> = { DETAILS: "info", TARIFF: "warn", SERVICE: "ok", STATUS: "", CLOSURE: "bad", OWNERSHIP: "warn", METER: "" };

/** Accounts audit trail (v4.10): every change to every account, field by field — old → new, the request or closure that
 *  caused it, who asked, who approved and who applied it. Filter by kind of change, account, person and dates. */
export default function AccountAudit() {
  const [sp] = useSearchParams();
  const [f, setF] = useState<any>({ acc: sp.get("acc") ?? "", type: sp.get("type") ?? "", user: "", q: "", date_from: "", date_to: "" });
  const d = useApi<any>(`/cis/account-audit?${qs(f)}`, [JSON.stringify(f)]);
  const set = (k: string, v: string) => setF((x: any) => ({ ...x, [k]: v }));
  const c = d.data?.counts ?? {};
  const total = Object.values(c).reduce((s: number, v: any) => s + Number(v), 0);
  const label = (k: string) => d.data?.labels?.[k] ?? k.replace(/_/g, " ");
  return (
    <>
      <PageHeader title="Accounts audit trail"
        sub="Every change to an account, field by field: details, tariff category, services added, status, meter, ownership and closures — old and new value, the request behind it, who asked, who approved and who applied it."
        actions={<UserBox />} />
      {d.data && <div className="seg-cards">
        <button className={`seg-card ${!f.type ? "on" : ""}`} onClick={() => set("type", "")}><span className="small-note">All changes</span><b>{n0(total)}</b></button>
        {Object.entries(d.data.types).map(([k, l]: any) => <button key={k} className={`seg-card ${f.type === k ? "on" : ""}`} onClick={() => set("type", f.type === k ? "" : k)}><span className="small-note">{l}</span><b>{n0(c[k] ?? 0)}</b></button>)}</div>}
      <div className="toolbar">
        <label className="f">Account<input value={f.acc} onChange={(e) => set("acc", e.target.value.trim())} placeholder="account no" /></label>
        <label className="f">Person<input value={f.user} onChange={(e) => set("user", e.target.value)} placeholder="asked, approved or applied by" /></label>
        <label className="f">Search<input value={f.q} onChange={(e) => set("q", e.target.value)} placeholder="value, field, reason, name" /></label>
        <label className="f">From<input type="date" value={f.date_from} onChange={(e) => set("date_from", e.target.value)} /></label>
        <label className="f">To<input type="date" value={f.date_to} onChange={(e) => set("date_to", e.target.value)} /></label>
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">When</th><th className="l">Account</th><th className="l">Change</th><th className="l">Field</th><th className="l">Old</th><th className="l">New</th><th className="l">Because of</th><th className="l">Asked by</th><th className="l">Approved by</th><th className="l">Applied by</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={10}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={10} className="muted">No changes match.</td></tr> : d.data.rows.map((r: any) => (
          <tr key={r.id}>
            <td className="l small-note" style={{ whiteSpace: "nowrap" }}>{dateTime(r.at)}</td>
            <td className="l"><Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link><div className="small-note">{r.name}</div></td>
            <td className="l"><span className={`badge ${TONE[r.change_type] ?? ""}`}>{d.data.types[r.change_type] ?? r.change_type}</span></td>
            <td className="l">{label(r.field)}</td>
            <td className="l muted" style={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis" }} title={r.old ?? ""}>{r.old ?? "–"}</td>
            <td className="l" style={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis" }} title={r.new ?? ""}><b>{r.new ?? "–"}</b></td>
            <td className="l small-note">{r.source_ref ? <Link to={r.source_ref.startsWith("SR") ? `/cis/requests?q=${r.source_ref}` : `/cis/customers`}>{r.source_ref}</Link> : null} {r.reason && !r.source_ref ? r.reason : r.channel ? `· ${r.channel.toLowerCase().replace(/_/g, " ")}` : ""}</td>
            <td className="l">{r.requested_by ?? "–"}</td><td className="l">{r.approved_by ?? "–"}</td><td className="l">{r.by_user ?? "–"}</td></tr>))}</tbody>
      </table></div></div>
      <p className="small-note">Up to 500 rows are shown, newest first; narrow by account, kind of change or dates. Changes made before v4.10 show what was recorded then.</p>
    </>
  );
}
