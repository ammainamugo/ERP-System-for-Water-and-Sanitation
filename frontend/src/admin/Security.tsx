/** v4.19: the security dashboard and the segregation-of-duties rules (as data). */
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { del, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

export default function Security() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "dash";
  return <>
    <PageHeader title="Security"
      sub="Sign-in failures and lockouts, changes to users and rights, segregation-of-duties overrides, delegations and refused self-approvals; and the segregation-of-duties rules themselves." />
    <Tabs tabs={[["dash", "Dashboard"], ["sod", "Segregation-of-duties rules"]]} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "dash" ? <Dashboard /> : <SodRules />}
  </>;
}

const ACT: Record<string, string> = {
  SELF_APPROVAL_REFUSED: "tried to approve their own", SECOND_LEVEL_REFUSED: "tried to give a second level on", ROLE_REFUSED: "was refused a level reserved for another role on",
  DELEGATED: "delegated approvals", DELEGATION_ENDED: "ended a delegation", LEVELS: "changed the number of approvers for", CHAIN: "changed the approval chain of",
  SOD_RULE_ADDED: "added a segregation rule", SOD_RULE_CHANGED: "changed a segregation rule", SOD_RULE_DELETED: "deleted a segregation rule", STEP_UP: "confirmed their password",
};

function Dashboard() {
  const [days, setDays] = useState(30);
  const d = useApi<any>(`/admin/security?days=${days}`, [days]);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const s = d.data, k = s.kpis;
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Period<select value={days} onChange={(e) => setDays(Number(e.target.value))}>
        {[1, 7, 30, 90, 365].map((n) => <option key={n} value={n}>last {n} day{n > 1 ? "s" : ""}</option>)}</select></label>
    </div></div>
    <div className="grid g4" style={{ marginBottom: 14 }}>
      <Stat label="Failed sign-ins" value={n0(k.failed_logins)} tone={k.failed_today > 10 ? "bad" : k.failed_logins ? "warn" : "ok"}
        hint={`${k.failed_today} today · ${k.failed_users} user(s) · ${k.failed_ips} address(es)`} />
      <Stat label="Locked now" value={n0(k.locked_now)} tone={k.locked_now ? "warn" : "ok"} hint={`${n0(k.logins)} successful sign-ins`} />
      <Stat label="Changes to users & rights" value={n0(k.privilege_changes)} hint={`${k.sod_overrides} segregation override(s)`} tone={k.sod_overrides ? "warn" : undefined} />
      <Stat label="Self-approvals refused" value={n0(k.self_approvals_refused)} tone={k.self_approvals_refused ? "warn" : "ok"} hint={`${k.role_refused} refused for role`} />
      <Stat label="Sessions open" value={n0(k.sessions)} hint={`${k.session_users} user(s)`} />
      <Stat label="Administrators" value={n0(k.administrators)} tone={k.administrators > 3 ? "warn" : undefined} />
      <Stat label="Dormant accounts" value={n0(k.dormant)} tone={k.dormant ? "warn" : "ok"} hint={`no sign-in for 90 days · ${k.never} never · ${k.expiring} expiring soon`} />
      <Stat label="Profiles in conflict" value={n0(k.profiles_with_conflicts)} tone={k.profiles_with_conflicts ? "warn" : "ok"}
        hint={`${k.users_in_conflict} user(s) · ${k.delegations_active} delegation(s) active`} />
    </div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <Table title="Failed sign-ins by user" rows={s.failed_by_user} cols={[["username", "User"], ["n", "Failures"], ["why", "Why"], ["last", "Last"]]} />
      <Table title="Failed sign-ins by address" rows={s.failed_by_ip} cols={[["ip", "Address"], ["n", "Failures"], ["users", "Users tried"], ["last", "Last"]]} />
      <Table title="Locked accounts" rows={s.locked} cols={[["username", "User"], ["full_name", "Name"], ["locked_until", "Until"]]} />
      <Table title="Refused screens (no right)" rows={s.denied} cols={[["username", "User"], ["module", "Area"], ["n", "Times"], ["last", "Last"]]} />
    </div>
    <div className="card" style={{ padding: 0, marginTop: 14 }}><div className="drill-bar"><b>Changes to users, profiles and rights</b></div>
      <div className="tbl-wrap" style={{ maxHeight: 360 }}><table><tbody>
        {s.privilege.length === 0 && <tr><td className="l muted">None in this period.</td></tr>}
        {s.privilege.map((p: any, i: number) => <tr key={i}><td className="l small-note" style={{ width: 150 }}>{dateTime(p.at)}</td><td className="l"><b>{p.username}</b></td>
          <td className="l">{p.action === "SOD_OVERRIDE" ? <span className="badge warn">segregation override</span> : p.action.toLowerCase().replace(/_/g, " ")}</td>
          <td className="l small-note" style={{ whiteSpace: "normal" }}>{p.method ? `${p.method} ${p.path}` : ""} {p.detail ?? ""}</td><td>{p.status ?? ""}</td></tr>)}
      </tbody></table></div></div>
    <div className="card" style={{ padding: 0, marginTop: 14 }}><div className="drill-bar"><b>Approvals: refusals, delegations and chain changes</b></div>
      <div className="tbl-wrap" style={{ maxHeight: 360 }}><table><tbody>
        {s.approvals.length === 0 && <tr><td className="l muted">None in this period.</td></tr>}
        {s.approvals.map((a: any, i: number) => <tr key={i}><td className="l small-note" style={{ width: 150 }}>{dateTime(a.at)}</td>
          <td className="l"><b>{a.by_user}</b> {ACT[a.action] ?? a.action.toLowerCase()} <i>{a.kind}</i>{a.ref ? ` (${a.ref})` : ""}</td></tr>)}
      </tbody></table></div></div>
    <div className="grid g2" style={{ alignItems: "start", marginTop: 14 }}>
      <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Profiles with toxic combinations</b></div><div className="tbl-wrap"><table><tbody>
        {s.sod.length === 0 && <tr><td className="l muted">None.</td></tr>}
        {s.sod.map((p: any) => <tr key={p.profile}><td className="l"><b>{p.profile}</b><div className="small-note">{p.users} user(s)</div></td>
          <td className="l small-note" style={{ whiteSpace: "normal" }}>{p.conflicts.map((c: any) => <div key={c.code}><span className={`badge ${c.severity === "BLOCK" ? "bad" : "warn"}`}>{c.severity.toLowerCase()}</span> {c.name}</div>)}</td></tr>)}
      </tbody></table></div></div>
      <Table title="Dormant accounts (no sign-in for 90 days)" rows={s.dormant} cols={[["username", "User"], ["profile", "Profile"], ["last_login", "Last sign-in"]]} />
    </div>
  </>;
}

function Table({ title, rows, cols }: { title: string; rows: any[]; cols: [string, string][] }) {
  const fmt = (v: any) => (typeof v === "string" && /^\d{4}-\d\d-\d\dT/.test(v) ? dateTime(v) : v ?? "—");
  return <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>{title}</b></div><div className="tbl-wrap" style={{ maxHeight: 300 }}><table>
    <thead><tr>{cols.map(([k, l]) => <th key={k} className="l">{l}</th>)}</tr></thead>
    <tbody>{rows.length === 0 && <tr><td colSpan={cols.length} className="l muted">None.</td></tr>}
      {rows.map((r, i) => <tr key={i}>{cols.map(([k]) => <td key={k} className="l small-note" style={{ whiteSpace: "normal" }}>{String(fmt(r[k]))}</td>)}</tr>)}</tbody>
  </table></div></div>;
}

// ------------------------------------------------------------------ the rules
function SodRules() {
  const { can, me } = useAuth();
  const notify = useNotify();
  const d = useApi<any>("/approvals/sod");
  const [edit, setEdit] = useState<any | null>(null);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const mods: Record<string, any> = me?.modules ?? {};
  const label = (p: string[]) => `${(Array.isArray(mods[p[0]]) ? mods[p[0]][0] : p[0])}: ${p[1]}`;
  const ed = can("admin", "edit");
  const save = async () => {
    try {
      if (edit.id) await put(`/approvals/sod/${edit.id}`, edit); else await post("/approvals/sod", edit);
      notify({ tone: "success", title: "Rule saved", text: "It applies when rights are next given or changed." }); setEdit(null); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const remove = async (r: any) => { try { await del(`/approvals/sod/${r.id}`); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not deleted", text: e.message }); } };
  return <>
    <div className="toolbar"><span className="small-note">A rule names two sets of rights. Holding one from each side (through a profile, or a delegation) is a toxic
      combination. <b>Justify</b>: allowed with a reason kept in the audit trail. <b>Block</b>: not allowed. Checked when a profile is given to a user, when a profile's
      rights change, and when approvals are delegated.</span><span className="spacer" />
      {ed && <button onClick={() => setEdit({ name: "", side_a: [], side_b: [], severity: "JUSTIFY", active: true })}><Icon name="plus" size={14} /> New rule</button>}</div>
    <div className="card" style={{ padding: 0, marginTop: 12 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Conflict</th><th className="l">Side A</th><th className="l">Side B</th><th className="l">Severity</th><th /></tr></thead>
      <tbody>{d.data.rules.map((r: any) => <tr key={r.id} style={r.active ? undefined : { opacity: 0.55 }}>
        <td className="l" style={{ whiteSpace: "normal" }}><b>{r.name}</b>{!r.active && <span className="badge" style={{ marginLeft: 6 }}>off</span>}
          <div className="small-note">{r.builtin ? "built in" : `added by ${r.updated_by}`}</div></td>
        <td className="l small-note" style={{ whiteSpace: "normal" }}>{r.side_a.map(label).join("; ")}</td>
        <td className="l small-note" style={{ whiteSpace: "normal" }}>{r.side_b.map(label).join("; ")}</td>
        <td className="l"><span className={`badge ${r.severity === "BLOCK" ? "bad" : "warn"}`}>{r.severity.toLowerCase()}</span></td>
        <td style={{ whiteSpace: "nowrap" }}>{ed && <><button className="ghost small" onClick={() => setEdit({ ...r })}>Edit</button>
          {!r.builtin && <button className="ghost small" onClick={() => remove(r)}>Delete</button>}</>}</td></tr>)}</tbody>
    </table></div></div>
    {edit && <div className="modal-back" onClick={() => setEdit(null)}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
      <div className="modal-head"><h2 style={{ margin: 0, flex: 1 }}>{edit.id ? "Edit rule" : "New rule"}</h2>
        <button className="ghost" onClick={() => setEdit(null)} aria-label="Close"><Icon name="x" size={18} /></button></div>
      <label className="f" style={{ marginTop: 10 }}>What the conflict is<input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
      <div className="grid g2">{(["side_a", "side_b"] as const).map((side) => <div key={side}>
        <b>{side === "side_a" ? "Side A" : "Side B"}</b>
        <div className="tbl-wrap" style={{ maxHeight: 300 }}><table><tbody>{Object.keys(mods).map((m) => <tr key={m}>
          <td className="l small-note">{Array.isArray(mods[m]) ? mods[m][0] : m}</td>
          <td style={{ whiteSpace: "nowrap" }}>{((me as any)?.actions ?? ["view", "add", "edit", "delete", "approve"]).map((a: string) => {
            const on = edit[side].some((p: string[]) => p[0] === m && p[1] === a);
            return <label key={a} className="check" style={{ marginRight: 6 }}><input type="checkbox" checked={on}
              onChange={() => setEdit({ ...edit, [side]: on ? edit[side].filter((p: string[]) => !(p[0] === m && p[1] === a)) : [...edit[side], [m, a]] })} />{a[0]}</label>;
          })}</td></tr>)}</tbody></table></div></div>)}</div>
      <div className="filter-row" style={{ marginTop: 10 }}>
        <label className="f">Severity<select value={edit.severity} onChange={(e) => setEdit({ ...edit, severity: e.target.value })}>
          <option value="JUSTIFY">Justify (allowed with a recorded reason)</option><option value="BLOCK">Block (never allowed)</option></select></label>
        <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={edit.active} onChange={(e) => setEdit({ ...edit, active: e.target.checked })} /> active</label>
      </div>
      <div className="modal-actions"><button className="secondary" onClick={() => setEdit(null)}>Cancel</button>
        <button disabled={!edit.name.trim() || !edit.side_a.length || !edit.side_b.length} onClick={save}>Save rule</button></div>
    </div></div>}
  </>;
}
