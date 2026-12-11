import { useState } from "react";
import { download, qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { Modal } from "../cis/common";

const ACTIONS = ["LOGIN", "LOGIN_FAILED", "LOGOUT", "PASSWORD", "PAGE", "VIEW", "EXPORT", "ADD", "EDIT", "DELETE", "APPROVE", "DENIED", "SETUP"];
const TONE: Record<string, string> = { LOGIN_FAILED: "bad", DENIED: "bad", DELETE: "bad", APPROVE: "info", ADD: "ok", EDIT: "warn", EXPORT: "info" };

export default function AuditTrail() {
  const [f, setF] = useState({ user: "", module: "", action: "", start: "", end: "", q: "" });
  const d = useApi<any>(`/admin/audit?${qs({ ...f, limit: 1000 })}`, [JSON.stringify(f)]);
  const [open, setOpen] = useState<any>(null);
  const r = d.data;
  return (
    <>
      <PageHeader title="Audit trail"
        sub="Every sign-in, look-up, download and change, with who, when and from where."
        actions={<button className="secondary" onClick={() => download(`/admin/audit/export?${qs(f)}`)}><Icon name="download" size={15} /> Excel</button>} />
      <div className="toolbar">
        <label className="f">User<select value={f.user} onChange={(e) => setF({ ...f, user: e.target.value })}><option value="">All</option>{(r?.users ?? []).map((u: string) => <option key={u}>{u}</option>)}</select></label>
        <label className="f">Module<select value={f.module} onChange={(e) => setF({ ...f, module: e.target.value })}><option value="">All</option><option value="auth">Sign-in</option>{Object.entries(r?.modules ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label className="f">Action<select value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })}><option value="">All</option>{ACTIONS.map((a) => <option key={a} value={a}>{a.replace("_", " ").toLowerCase()}</option>)}</select></label>
        <label className="f">From<input type="date" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></label>
        <label className="f">To<input type="date" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></label>
        <label className="f">Contains<input value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder="account, invoice, path…" /></label>
      </div>
      <ErrorBox error={d.error} />
      {!r ? <Loading /> : <>
        <div className="chips" style={{ marginBottom: 10 }}>{r.summary.slice(0, 12).map((s: any) => (
          <button key={s.username} className={`chip ${f.user === s.username ? "on" : ""}`} onClick={() => setF({ ...f, user: f.user === s.username ? "" : s.username })}>
            {s.username} <b>{n0(s.n)}</b>{s.changes ? <span className="muted"> · {n0(s.changes)} changes</span> : null}{s.refused ? <span style={{ color: "var(--bad)" }}> · {s.refused} refused</span> : null}</button>))}</div>
        <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
          <thead><tr><th className="l">When</th><th className="l">User</th><th className="l">Action</th><th className="l">Module</th><th className="l">What</th><th>Result</th><th className="l">Device</th></tr></thead>
          <tbody>{r.rows.map((x: any) => (
            <tr key={x.id} className="clickable" onClick={() => setOpen(x)}>
              <td className="l small-note" style={{ whiteSpace: "nowrap" }}>{dateTime(x.at)}</td><td className="l"><b>{x.username ?? "–"}</b></td>
              <td className="l"><span className={`badge ${TONE[x.action] ?? ""}`}>{x.action.replace("_", " ").toLowerCase()}</span></td>
              <td className="l small-note">{r.modules[x.module] ?? x.module ?? ""}</td>
              <td className="l mono" style={{ maxWidth: 460, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{x.method && x.method !== "GET" ? `${x.method} ` : ""}{x.path ?? ""}{x.query ? `?${x.query}` : ""}{x.detail && !x.path ? x.detail : ""}</td>
              <td>{x.status ? <span className={x.status >= 400 ? "badge bad" : ""}>{x.status}</span> : ""}</td>
              <td className="l small-note">{x.ip}</td></tr>))}</tbody>
        </table></div>{r.rows.length >= 1000 && <div className="small-note" style={{ padding: 10 }}>Latest 1,000 shown — filter, or export to Excel for everything.</div>}</div>
      </>}
      {open && <Modal title={`${open.action.replace("_", " ").toLowerCase()} · ${open.username ?? ""}`} onClose={() => setOpen(null)}>
        <table><tbody>{[["When", dateTime(open.at)], ["User", open.username], ["Module", r.modules[open.module] ?? open.module], ["Request", `${open.method ?? ""} ${open.path ?? ""}${open.query ? "?" + open.query : ""}`],
          ["Result", open.status], ["Time taken", open.ms != null ? `${open.ms} ms` : ""], ["IP address", open.ip], ["Device", open.user_agent]].map(([k, v]) => <tr key={k as string}><td className="l muted" style={{ width: 120 }}>{k}</td><td className="l">{v ?? "–"}</td></tr>)}</tbody></table>
        {open.detail && <><h3>Details sent</h3><pre style={{ whiteSpace: "pre-wrap", background: "#f6f8fb", padding: 10, borderRadius: 8, fontSize: 12 }}>{(() => { try { return JSON.stringify(JSON.parse(open.detail), null, 2); } catch { return open.detail; } })()}</pre></>}
      </Modal>}
    </>
  );
}
