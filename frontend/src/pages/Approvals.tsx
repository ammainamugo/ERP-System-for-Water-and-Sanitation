/** v4.19: one approvals inbox — everything waiting for my decision across the system, what I asked for and who it waits for,
 * and delegations of approvals while someone is away. */
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, post } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const ago = (iso?: string | null) => {
  if (!iso) return "";
  const h = (Date.now() - new Date(iso).getTime()) / 3.6e6;
  return h < 1 ? `${Math.max(1, Math.round(h * 60))} min` : h < 48 ? `${Math.round(h)} h` : `${Math.round(h / 24)} days`;
};
const until = (iso?: string | null) => {
  if (!iso) return "";
  const h = (new Date(iso).getTime() - Date.now()) / 3.6e6;
  return h < 0 ? `${ago(iso)} overdue` : h < 48 ? `due in ${Math.max(1, Math.round(h))} h` : `due in ${Math.round(h / 24)} days`;
};

export default function Approvals() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "mine";
  return <>
    <PageHeader title="Approvals"
      sub={<>Everything waiting for your decision, from every part of the system, oldest and overdue first. Open an item to decide it on its own
        screen. Nothing you asked for appears here for you to approve: the person who asks never approves.</>} />
    <Tabs tabs={[["mine", "Waiting for me"], ["sent", "Sent by me"], ["delegations", "Delegations"]]} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "mine" && <Inbox />}
    {tab === "sent" && <Sent />}
    {tab === "delegations" && <Delegations />}
  </>;
}

function Row({ x, sent }: { x: any; sent?: boolean }) {
  return <tr>
    <td className="l" style={{ whiteSpace: "normal" }}>
      <Link to={x.path ?? "#"}><b>{x.title}</b></Link>
      <div className="small-note">{x.label}{x.detail ? ` · ${x.detail}` : ""}{x.on_behalf_of ? ` · for ${x.on_behalf_of} (delegated)` : ""}</div>
    </td>
    <td>{x.amount != null ? n2(x.amount) : ""}</td>
    <td className="l">{sent ? (x.waiting_for ?? []).join(", ") : x.maker ?? <span className="muted">—</span>}</td>
    <td className="l">{x.needed > 1 ? `level ${x.level} of ${x.needed}` : "one approver"}
      {x.given_by?.length > 0 && <div className="small-note">given: {x.given_by.join(", ")}</div>}</td>
    <td className="l" style={{ whiteSpace: "nowrap" }}>{x.since ? ago(x.since) : ""}
      {x.due && <div><span className={`badge ${x.overdue ? "bad" : "note"}`}>{until(x.due)}</span></div>}</td>
    <td className="l">{x.step_up && <span className="badge warn" title="You will confirm your password">password</span>}</td>
  </tr>;
}

function Inbox() {
  const d = useApi<any>("/approvals/inbox");
  const [area, setArea] = useState("");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const b = d.data;
  const items = b.items.filter((x: any) => !area || x.area_label === area);
  return <>
    <div className="grid g4" style={{ marginBottom: 14 }}>
      <Stat label="Waiting for me" value={b.total} tone={b.total ? "warn" : "ok"} />
      <Stat label="Overdue" value={b.overdue} tone={b.overdue ? "bad" : "ok"} hint="past the approval's time limit" />
      <Stat label="Sent by me, waiting" value={b.sent_by_me.length} hint="see who they wait for" />
      <Stat label="Delegated to me" value={b.delegated_to_me.length} hint={b.delegated_to_me.map((x: any) => x.from_user).join(", ") || "none today"} />
    </div>
    {b.errors.length > 0 && <div className="card warn">Could not read: {b.errors.map((e: any) => e.label).join(", ")}. The rest of the inbox is complete.</div>}
    <div className="card filters"><div className="filter-row">
      <div className="seg"><button className={area ? "secondary" : ""} onClick={() => setArea("")}>All</button>
        {Object.entries(b.by_area).map(([a, n]: any) => <button key={a} className={area === a ? "" : "secondary"} onClick={() => setArea(a)}>{a} ({n})</button>)}</div>
      <span className="spacer" /><button className="secondary" onClick={d.reload}><Icon name="search" size={14} /> Refresh</button>
    </div></div>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">What</th><th>Amount</th><th className="l">Asked by</th><th className="l">Approvers</th><th className="l">Waiting</th><th /></tr></thead>
      <tbody>{items.length === 0 && <tr><td colSpan={6} className="l muted">Nothing is waiting for your decision.</td></tr>}
        {items.map((x: any) => <Row key={x.key + x.ref} x={x} />)}</tbody>
    </table></div></div>
    <p className="small-note" style={{ marginTop: 10 }}>Not listed because nothing waits for them (they are asked and decided in one step): {b.not_covered.map((x: any) => x.label.toLowerCase()).join("; ")}.</p>
  </>;
}

function Sent() {
  const d = useApi<any>("/approvals/inbox");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const rows = d.data.sent_by_me;
  return <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
    <thead><tr><th className="l">What</th><th>Amount</th><th className="l">Waiting for</th><th className="l">Approvers</th><th className="l">Waiting</th><th /></tr></thead>
    <tbody>{rows.length === 0 && <tr><td colSpan={6} className="l muted">Nothing you asked for is waiting.</td></tr>}
      {rows.map((x: any) => <Row key={x.key + x.ref} x={x} sent />)}</tbody>
  </table></div></div>;
}

const STATE_TONE: Record<string, string> = { ACTIVE: "ok", SCHEDULED: "note", EXPIRED: "", ENDED: "" };

function Delegations() {
  const { me } = useAuth();
  const notify = useNotify();
  const [old, setOld] = useState(false);
  const [all, setAll] = useState(false);
  const d = useApi<any>(`/approvals/delegations?old=${old}&all=${all}`, [old, all]);
  const [f, setF] = useState<any>({ to_user: "", starts: "", ends: "", reason: "", kinds: [] as string[], from_user: "" });
  const [users, setUsers] = useState<any[]>([]);
  const findUsers = async (q: string) => { try { setUsers((await get<any>(`/approvals/delegations/users?q=${encodeURIComponent(q)}`)).users); } catch { /* ignore */ } };
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const x = d.data;
  const save = async () => {
    try {
      await post("/approvals/delegations", { ...f, starts: f.starts || x.today, kinds: f.kinds.length ? f.kinds : null, from_user: f.from_user || undefined });
      notify({ tone: "success", title: "Delegation saved", text: `${f.to_user} can give these approvals until ${f.ends}.` });
      setF({ to_user: "", starts: "", ends: "", reason: "", kinds: [], from_user: "" }); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const end = async (id: number) => {
    try { await post(`/approvals/delegations/${id}/end`, {}); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not ended", text: e.message }); }
  };
  return <div>
    <div className="card" style={{ maxWidth: 760 }}>
      <h3 style={{ marginTop: 0 }}>Delegate my approvals</h3>
      <p className="small-note">While you are away, someone else can give your approvals. They receive only your <b>approve</b> rights, never the right to
        raise or change what they approve, and cannot approve what you asked for. It stops at midnight at the end of the last day (at most {x.max_days} days).
        Segregation of duties is checked when you save.</p>
      {x.admin && <label className="f">On behalf of (administrators; empty = me)<input value={f.from_user} placeholder={me?.username}
        onChange={(e) => setF({ ...f, from_user: e.target.value })} /></label>}
      <label className="f">To<input list="dl-users" value={f.to_user} onChange={(e) => { setF({ ...f, to_user: e.target.value }); findUsers(e.target.value); }} />
        <datalist id="dl-users">{users.map((u) => <option key={u.username} value={u.username}>{u.full_name} · {u.profile}</option>)}</datalist></label>
      <div className="filter-row">
        <label className="f">From<input type="date" value={f.starts || x.today} min={x.today} onChange={(e) => setF({ ...f, starts: e.target.value })} /></label>
        <label className="f">To (last day)<input type="date" value={f.ends} min={f.starts || x.today} onChange={(e) => setF({ ...f, ends: e.target.value })} /></label>
      </div>
      <label className="f">Reason<input value={f.reason} placeholder="annual leave, training, travel…" onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
      <details style={{ margin: "8px 0" }}><summary>Which approvals ({f.kinds.length ? f.kinds.length : "all I may give"})</summary>
        <div style={{ columns: 2, marginTop: 6 }}>{Object.entries(x.delegable).map(([k, l]: any) => <label key={k} className="check" style={{ display: "block" }}>
          <input type="checkbox" checked={f.kinds.includes(k)} onChange={(e) => setF({ ...f, kinds: e.target.checked ? [...f.kinds, k] : f.kinds.filter((y: string) => y !== k) })} /> {l}</label>)}</div>
        <p className="small-note">Never delegated: {x.not_delegable.map((n: any) => n.label.toLowerCase()).join("; ")}.</p>
      </details>
      <button disabled={!f.to_user || !f.ends || !f.reason.trim()} onClick={save}>Save delegation</button>
    </div>
    <div className="card" style={{ padding: 0, marginTop: 14 }}>
      <div className="drill-bar"><b>Delegations</b><span className="spacer" />
        <label className="check"><input type="checkbox" checked={old} onChange={(e) => setOld(e.target.checked)} /> include ended</label>
        {x.admin && <label className="check" style={{ marginLeft: 10 }}><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> everyone's</label>}</div>
      <div className="tbl-wrap"><table>
        <thead><tr><th className="l">From → to</th><th className="l">Dates</th><th className="l">Approvals</th><th className="l">State</th><th /></tr></thead>
        <tbody>{x.delegations.length === 0 && <tr><td colSpan={5} className="l muted">No delegation.</td></tr>}
          {x.delegations.map((g: any) => <tr key={g.id}>
            <td className="l"><b>{g.from_user}</b> → <b>{g.to_user}</b><div className="small-note">{g.reason} · by {g.created_by}, {dateTime(g.created_at)}</div></td>
            <td className="l" style={{ whiteSpace: "nowrap" }}>{g.starts} to {g.ends}</td>
            <td className="l small-note" style={{ whiteSpace: "normal" }}>{g.kinds_label.join(", ")}</td>
            <td className="l"><span className={`badge ${STATE_TONE[g.state]}`}>{g.state.toLowerCase()}</span>
              {g.revoked_by && <div className="small-note">ended by {g.revoked_by}</div>}</td>
            <td>{["ACTIVE", "SCHEDULED"].includes(g.state) && <button className="ghost small" onClick={() => end(g.id)}>End now</button>}</td></tr>)}</tbody>
      </table></div>
    </div>
  </div>;
}
