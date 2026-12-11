import { useState } from "react";
import { post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

/** Customer portal users: verify account links that did not match automatically, disable users. */
export function PortalUsers() {
  const notify = useNotify();
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [pending, setPending] = useState(true);
  const d = useApi<any[]>(`/cis/portal-users?${qs({ q, pending })}`, [q, pending]);
  const act = async (fn: () => Promise<any>, msg: string) => { try { await fn(); notify({ tone: "success", title: msg }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const same = (a?: string, b?: string) => !!a && !!b && a.replace(/\D/g, "").slice(-9) === b.replace(/\D/g, "").slice(-9);
  return (
    <>
      <PageHeader title="Portal users" sub="Customers registered on the portal. Verify account links that did not match automatically." actions={<UserBox />} />
      <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Phone, name, ID" /></label>
        <label className="check"><input type="checkbox" checked={pending} onChange={(e) => setPending(e.target.checked)} /> only those waiting for verification</label></div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Customer</th><th className="l">Registered</th><th className="l">Accounts</th><th></th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={4}><Loading /></td></tr> : !d.data.length ? <tr><td colSpan={4} className="muted">Nobody waiting.</td></tr> : d.data.map((u) => <tr key={u.id} style={{ opacity: u.active ? 1 : 0.5 }}>
          <td className="l"><b>{u.name}</b><div className="small-note">{u.phone} · ID {u.id_no ?? "–"} {u.email ?? ""}</div></td>
          <td className="l small-note">{dateTime(u.created_at)}<br />last sign-in {u.last_login ? dateTime(u.last_login) : "–"}</td>
          <td className="l">{u.accounts.map((a: any) => <div key={a.acc_no} style={{ marginBottom: 4 }}>
            <span className="mono">{a.acc_no}</span> {a.name} · <span className={`badge ${a.status === "LINKED" ? "ok" : a.status === "PENDING" ? "warn" : "bad"}`}>{a.status.toLowerCase()}</span>
            <div className="small-note">account mobile {a.mobile ?? "–"} {same(a.mobile, u.phone) ? "✓" : ""} · account ID {a.id_no ?? "–"} {a.id_no && a.id_no === u.id_no ? "✓" : ""}</div>
            {a.status === "PENDING" && can("customers", "edit") && <><button className="ghost small" onClick={() => act(() => put(`/cis/portal-users/${u.id}/links/${a.acc_no}`, { approve: true }), "Linked")}>Verify and link</button>
              <button className="ghost small" onClick={() => act(() => put(`/cis/portal-users/${u.id}/links/${a.acc_no}`, { approve: false }), "Refused")}>Refuse</button></>}</div>)}</td>
          <td>{can("customers", "edit") && <button className="ghost small" onClick={() => act(() => put(`/cis/portal-users/${u.id}`, { active: !u.active }), u.active ? "Disabled" : "Enabled")}>{u.active ? "Disable" : "Enable"}</button>}</td></tr>)}</tbody>
      </table></div></div>
    </>
  );
}
