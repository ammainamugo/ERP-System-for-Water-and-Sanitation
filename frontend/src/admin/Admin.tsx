import { Fragment, useEffect, useMemo, useState } from "react";
import { del, patch, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal } from "../cis/common";

const ACT_LABEL: Record<string, string> = { view: "Read", add: "Add", edit: "Update", delete: "Delete", approve: "Approve" };

export default function Admin() {
  const [tab, setTab] = useState("users");
  const { can } = useAuth();
  return (
    <>
      <PageHeader title="Users & rights" sub="Users, their profiles, and what each profile may view, add, edit, delete and approve." />
      <Tabs value={tab} onChange={setTab} tabs={[["users", "Users"], ["profiles", "Profiles & rights"], ["sessions", "Signed-in sessions"]]} />
      {tab === "users" && <Users canEdit={can("admin", "edit")} canAdd={can("admin", "add")} canDelete={can("admin", "delete")} />}
      {tab === "profiles" && <Profiles canEdit={can("admin", "edit")} canAdd={can("admin", "add")} canDelete={can("admin", "delete")} />}
      {tab === "sessions" && <Sessions />}
    </>
  );
}

function Users({ canEdit, canAdd, canDelete }: { canEdit: boolean; canAdd: boolean; canDelete: boolean }) {
  const notify = useNotify();
  const users = useApi<any[]>("/admin/users");
  const profiles = useApi<any[]>("/admin/profiles");
  const [edit, setEdit] = useState<any>(null);
  const [temp, setTemp] = useState<{ user: string; pw: string } | null>(null);
  const [handover, setHandover] = useState<{ u: any; then: "disable" | "delete" | null } | null>(null);
  const [q, setQ] = useState("");
  const list = (users.data ?? []).filter((u) => !q || `${u.username} ${u.full_name} ${u.profile} ${u.staff_no ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const save = async () => {
    try {
      const body = { ...edit, profile_id: Number(edit.profile_id), zones: typeof edit.zones === "string" ? edit.zones.split(",").map((z: string) => z.trim()).filter(Boolean) : edit.zones };
      if (edit.id) { await patch(`/admin/users/${edit.id}`, body); notify({ tone: "success", title: "User saved" }); }
      else { const r = await post("/admin/users", body); if (r.temporary_password) setTemp({ user: r.username, pw: r.temporary_password }); notify({ tone: "success", title: `${r.username} added` }); }
      setEdit(null); users.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const act = async (u: any, what: string) => {
    try {
      if (what === "reset") { if (!window.confirm(`Reset ${u.username}'s password? They will be signed out everywhere.`)) return; const r = await post(`/admin/users/${u.id}/reset`); setTemp({ user: u.username, pw: r.temporary_password }); }
      if (what === "unlock") { await post(`/admin/users/${u.id}/unlock`); notify({ tone: "success", title: `${u.username} unlocked` }); }
      if (what === "toggle") { await patch(`/admin/users/${u.id}`, { active: !u.active }); notify({ tone: "success", title: `${u.username} ${u.active ? "disabled" : "enabled"}` }); }
      if (what === "delete") { if (!window.confirm(`Delete ${u.username}?`)) return; const r = await del(`/admin/users/${u.id}`); notify({ tone: "info", title: r.message ?? `${u.username} deleted` }); }
      users.reload();
    } catch (e: any) {
      if (e.status === 409 && e.detail?.workload) { setHandover({ u, then: what === "delete" ? "delete" : "disable" }); return; }   // open work: hand it over first
      notify({ tone: "error", title: "Not done", text: e.message });
    }
  };
  const locked = (u: any) => u.locked_until && new Date(u.locked_until) > new Date();
  return (
    <>
      <div className="toolbar">
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, username, profile" /></label>
        <span className="spacer" />
        {canAdd && <button onClick={() => setEdit({ username: "", full_name: "", email: "", phone: "", staff_no: "", profile_id: profiles.data?.[0]?.id ?? "", zones: "", must_change: true })}><Icon name="plus" size={15} /> Add user</button>}
      </div>
      <ErrorBox error={users.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Name</th><th className="l">Username</th><th className="l">Profile</th><th className="l">Staff no / contacts</th><th className="l">Zones</th><th className="l">Last sign-in</th><th className="l">Status</th><th></th></tr></thead>
        <tbody>{!users.data ? <tr><td colSpan={8}><Loading /></td></tr> : list.map((u) => (
          <tr key={u.id} style={{ opacity: u.active ? 1 : 0.55 }}>
            <td className="l"><b>{u.full_name}</b></td><td className="l mono">{u.username}</td><td className="l">{u.profile}</td>
            <td className="l small-note">{u.staff_no}{u.phone ? ` · ${u.phone}` : ""}{u.email ? ` · ${u.email}` : ""}</td>
            <td className="l small-note">{(u.zones ?? []).join(", ") || "all"}</td>
            <td className="l small-note">{u.last_login ? dateTime(u.last_login) : "never"}{u.sessions ? ` · ${u.sessions} open` : ""}</td>
            <td className="l">{!u.active ? <span className="badge">disabled</span> : locked(u) ? <span className="badge bad">locked</span> : u.must_change ? <span className="badge warn">must change password</span> : <span className="badge ok">active</span>}</td>
            <td style={{ whiteSpace: "nowrap" }}>
              {canEdit && <button className="ghost small" onClick={() => setEdit({ ...u, zones: (u.zones ?? []).join(", ") })}>Edit</button>}
              {canAdd && <button className="ghost small" onClick={() => act(u, "reset")}>Reset password</button>}
              {canAdd && locked(u) && <button className="ghost small" onClick={() => act(u, "unlock")}>Unlock</button>}
              {canEdit && <button className="ghost small" onClick={() => setHandover({ u, then: null })} title="See this user's open work and hand it to someone else">Hand over work</button>}
              {canEdit && <button className="ghost small" onClick={() => act(u, "toggle")}>{u.active ? "Disable" : "Enable"}</button>}
              {canDelete && <button className="ghost small" onClick={() => act(u, "delete")}><Icon name="x" size={13} /></button>}
            </td></tr>))}</tbody>
      </table></div></div>
      {edit && (
        <Modal title={edit.id ? `Edit ${edit.username}` : "Add user"} onClose={() => setEdit(null)}>
          <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <label className="f">Full name<input value={edit.full_name} onChange={(e) => setEdit({ ...edit, full_name: e.target.value })} /></label>
            <label className="f">Username<input value={edit.username} disabled={!!edit.id} onChange={(e) => setEdit({ ...edit, username: e.target.value.toLowerCase() })} placeholder="e.g. j.kamau" /></label>
            <label className="f">Profile<select value={edit.profile_id} onChange={(e) => setEdit({ ...edit, profile_id: e.target.value })}>{(profiles.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
            <label className="f">Staff number<input value={edit.staff_no ?? ""} onChange={(e) => setEdit({ ...edit, staff_no: e.target.value })} /></label>
            <label className="f">Phone<input value={edit.phone ?? ""} onChange={(e) => setEdit({ ...edit, phone: e.target.value })} /></label>
            <label className="f">Email<input value={edit.email ?? ""} onChange={(e) => setEdit({ ...edit, email: e.target.value })} /></label>
            <label className="f" style={{ gridColumn: "1 / -1" }}>Zones (field staff; comma separated, empty = all)<input value={edit.zones ?? ""} onChange={(e) => setEdit({ ...edit, zones: e.target.value })} placeholder="e.g. HELLS GATE, KIHOTO" /></label>
            {!edit.id && <label className="f" style={{ gridColumn: "1 / -1" }}>Password (leave empty to generate a temporary one; the user changes it at first sign-in)<input type="password" autoComplete="new-password" value={edit.password ?? ""} onChange={(e) => setEdit({ ...edit, password: e.target.value })} /></label>}
          </div>
          <p className="small-note">{(profiles.data ?? []).find((p) => String(p.id) === String(edit.profile_id))?.description}</p>
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}><button className="secondary" onClick={() => setEdit(null)}>Cancel</button><button onClick={save}>Save</button></div>
        </Modal>
      )}
      {handover && <Handover u={handover.u} then={handover.then} users={(users.data ?? []).filter((x) => x.active && x.id !== handover.u.id
          && (!x.expires_at || new Date(x.expires_at) > new Date()))}
        onClose={() => setHandover(null)} onDone={() => { setHandover(null); users.reload(); }} />}
      {temp && <Modal title="Temporary password" onClose={() => setTemp(null)}>
        <p>Give this password to <b>{temp.user}</b> privately. It works once: they choose their own password at sign-in.</p>
        <div className="temp-pw">{temp.pw}</div>
        <p className="small-note">It is not shown again. If it is lost, reset the password once more.</p>
        <button onClick={() => setTemp(null)}>Done</button>
      </Modal>}
    </>
  );
}

function Profiles({ canEdit, canAdd, canDelete }: { canEdit: boolean; canAdd: boolean; canDelete: boolean }) {
  const notify = useNotify();
  const profiles = useApi<any[]>("/admin/profiles");
  const mods = useApi<any>("/admin/modules");
  const [sel, setSel] = useState<number | null>(null);
  const [draft, setDraft] = useState<any>(null);
  useEffect(() => { if (profiles.data?.length && sel === null) setSel(profiles.data[0].id); }, [profiles.data]);
  const p = profiles.data?.find((x) => x.id === sel);
  useEffect(() => { if (p) setDraft({ name: p.name, description: p.description ?? "", rights: JSON.parse(JSON.stringify(p.rights ?? {})) }); }, [p?.id, profiles.data]);
  const groups = useMemo(() => { const g: Record<string, any[]> = {}; (mods.data?.modules ?? []).forEach((m: any) => { (g[m.group] ??= []).push(m); }); return g; }, [mods.data]);
  const actions: string[] = mods.data?.actions ?? [];
  const locked = p?.name === "Administrator" || !canEdit;
  const has = (m: string, a: string) => (draft?.rights?.[m] ?? []).includes(a);
  const toggle = (m: string, a: string) => {
    if (locked) return;
    const cur: string[] = draft.rights[m] ?? [];
    let next = cur.includes(a) ? cur.filter((x) => x !== a) : [...cur, a];
    if (a !== "view" && next.includes(a) && !next.includes("view")) next = ["view", ...next];   // any right implies read
    if (a === "view" && !next.includes("view")) next = [];
    setDraft({ ...draft, rights: { ...draft.rights, [m]: next } });
  };
  const rowAll = (m: string) => { if (locked) return; const all = actions.every((a) => has(m, a)); setDraft({ ...draft, rights: { ...draft.rights, [m]: all ? [] : [...actions] } }); };
  const dirty = p && draft && (JSON.stringify(draft.rights) !== JSON.stringify(p.rights) || draft.name !== p.name || (draft.description ?? "") !== (p.description ?? ""));
  const save = async () => {
    try { await put(`/admin/profiles/${p.id}`, p.name === "Administrator" ? { name: draft.name, description: draft.description } : draft); notify({ tone: "success", title: "Profile saved", text: "Users with this profile get the new rights at their next request." }); profiles.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const add = async () => {
    const name = window.prompt("Name of the new profile"); if (!name) return;
    try { const r = await post("/admin/profiles", { name, copy_from: sel }); profiles.reload(); setSel(r.id); notify({ tone: "success", title: `${name} created`, text: `Rights copied from ${p?.name}` }); }
    catch (e: any) { notify({ tone: "error", title: "Not created", text: e.message }); }
  };
  const remove = async () => {
    if (!p || !window.confirm(`Delete the profile ${p.name}?`)) return;
    try { await del(`/admin/profiles/${p.id}`); setSel(null); profiles.reload(); } catch (e: any) { notify({ tone: "error", title: "Not deleted", text: e.message }); }
  };
  return (
    <div className="grid" style={{ gridTemplateColumns: "260px minmax(0,1fr)", gap: 14 }}>
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Profiles</b><span className="spacer" />{canAdd && <button className="ghost small" onClick={add} title="New profile, copying the selected one"><Icon name="plus" size={13} /> New</button>}</div>
        {(profiles.data ?? []).map((x) => <div key={x.id} className={`prof-item ${x.id === sel ? "on" : ""}`} onClick={() => setSel(x.id)}>
          <b>{x.name}</b><div className="small-note">{x.users} user(s){x.builtin ? " · standard" : ""}</div></div>)}
      </div>
      <div className="card">
        {!p || !draft ? <Loading /> : <>
          <div style={{ display: "flex", gap: 10, alignItems: "end", marginBottom: 12 }}>
            <label className="f" style={{ flex: "0 0 260px" }}>Profile name<input value={draft.name} disabled={!canEdit || p.name === "Administrator"} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
            <label className="f" style={{ flex: 1 }}>Description<input value={draft.description} disabled={!canEdit} onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></label>
            {canEdit && <button disabled={!dirty} onClick={save}>Save</button>}
            {canDelete && p.name !== "Administrator" && <button className="secondary" onClick={remove}>Delete</button>}
          </div>
          {p.name === "Administrator" && <div className="callout info" style={{ marginBottom: 10 }}>The Administrator profile always has every right, including modules added in later versions.</div>}
          <table className="rights-grid">
            <thead><tr><th className="l">Module</th>{actions.map((a) => <th key={a}>{ACT_LABEL[a]}</th>)}<th>All</th></tr></thead>
            <tbody>{Object.entries(groups).map(([g, ms]) => <Fragment key={g}>
              <tr className="grp"><td className="l" colSpan={actions.length + 2}>{g}</td></tr>
              {ms.map((m: any) => <tr key={m.key}><td className="l">{m.label}</td>
                {actions.map((a) => <td key={a}><input type="checkbox" disabled={locked} checked={has(m.key, a)} onChange={() => toggle(m.key, a)} /></td>)}
                <td><input type="checkbox" disabled={locked} checked={actions.every((a) => has(m.key, a))} onChange={() => rowAll(m.key)} /></td></tr>)}
            </Fragment>)}</tbody>
          </table>
          <p className="small-note">Read lets the user open the module's pages and reports; Add creates records (readings, invoices, requests …); Update changes them; Delete removes them; Approve is the second-person step (bills, cancellations, requisitions, refunds, terminations). Any right includes Read. The same person can never approve their own draft or request.</p>
        </>}
      </div>
    </div>
  );
}

function Sessions() {
  const notify = useNotify();
  const s = useApi<any[]>("/admin/sessions");
  return (
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">User</th><th className="l">Signed in</th><th className="l">Last active</th><th className="l">Expires</th><th className="l">Device</th><th></th></tr></thead>
      <tbody>{!s.data ? <tr><td colSpan={6}><Loading /></td></tr> : s.data.map((x) => <tr key={x.id}>
        <td className="l"><b>{x.full_name}</b> <span className="muted">{x.username}</span></td><td className="l">{dateTime(x.created_at)}</td><td className="l">{dateTime(x.last_seen)}</td>
        <td className="l">{dateTime(x.expires_at)}</td><td className="l small-note">{x.ip} · {(x.user_agent ?? "").slice(0, 70)}</td>
        <td><button className="ghost small" onClick={async () => { await del(`/admin/sessions/${x.id}`); notify({ tone: "info", title: `${x.username} signed out on that device` }); s.reload(); }}>Sign out</button></td></tr>)}</tbody>
    </table></div></div>
  );
}


/** v4.12: a user's open work, handed to others before the account is disabled or deleted. */
function Handover({ u, then, users, onClose, onDone }: { u: any; then: "disable" | "delete" | null; users: any[]; onClose: () => void; onDone: () => void }) {
  const notify = useNotify();
  const w = useApi<any>(`/admin/users/${u.id}/workload`, [u.id]);
  const [to, setTo] = useState("");
  const [per, setPer] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const items: any[] = w.data?.items ?? [];
  const covered = items.every((i) => per[i.key] || to);
  const pick = (value: string, onChange: (v: string) => void, empty: string) => <select value={value} onChange={(e) => onChange(e.target.value)} style={{ minWidth: 200 }}>
    <option value="">{empty}</option>{users.map((x) => <option key={x.id} value={x.username}>{x.full_name || x.username} ({x.username}{x.profile ? ` · ${x.profile}` : ""})</option>)}</select>;
  const run = async () => {
    setBusy(true);
    try {
      const r = await post(`/admin/users/${u.id}/transfer`, { to: to || undefined, per, disable: then === "disable" });
      if (then === "delete" && !r.remaining?.total) { const d = await del(`/admin/users/${u.id}`); notify({ tone: "info", title: d.message ?? `${u.username} deleted` }); }
      notify({ tone: r.skipped?.length || r.remaining?.total ? "warning" : "success", title: `${r.moved_total} item(s) handed over${r.disabled ? `; ${u.username} disabled` : ""}`,
        text: r.skipped?.length ? r.skipped.map((s: any) => `${s.kind}: ${s.why}`).join("; ") : r.remaining?.total ? `${r.remaining.total} item(s) still with ${u.username}` : "" });
      if (r.remaining?.total) w.reload(); else onDone();
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
    setBusy(false);
  };
  return (
    <Modal wide onClose={onClose} title={<>Hand over {u.full_name || u.username}'s work{then ? <span className="small-note"> — before {then === "delete" ? "deleting" : "disabling"} the account</span> : null}</>}>
      <ErrorBox error={w.error} />
      {!w.data ? <Loading /> : !items.length ? <>
        <p>{u.username} has no open work.</p>
        {then && <p className="small-note">You can {then} the account now.</p>}
        <div style={{ display: "flex", gap: 8 }}><button className="secondary" onClick={onDone}>Close</button></div>
      </> : <>
        {then && <div className="callout warn" style={{ marginBottom: 10 }}>{u.username} has <b>{w.data.total}</b> open item(s). An account with open work can't be {then === "delete" ? "deleted" : "disabled"}: hand it over first.</div>}
        <label className="f">Give everything to{pick(to, setTo, "— choose per kind below —")}</label>
        <table style={{ marginTop: 10 }}><thead><tr><th className="l">Open work</th><th>Items</th><th className="l">Give to (overrides the above)</th></tr></thead>
          <tbody>{items.map((i) => <Fragment key={i.key}><tr>
            <td className="l"><button className="linkish" onClick={() => setOpen(open === i.key ? null : i.key)}>{i.label}</button></td><td>{i.count}</td>
            <td className="l">{pick(per[i.key] ?? "", (v) => setPer({ ...per, [i.key]: v }), to ? `same: ${to}` : "— keep with this user —")}</td></tr>
            {open === i.key && <tr><td colSpan={3} className="l small-note">{i.refs.join(" · ")}{i.count > i.refs.length ? ` … and ${i.count - i.refs.length} more` : ""}</td></tr>}
          </Fragment>)}</tbody></table>
        <p className="small-note">Only active users are listed. CRM tickets keep their history (the hand-over is noted on each) and the new officer is notified. A re-read is never given back to the reader who took the original reading.</p>
        <div style={{ display: "flex", gap: 8 }}>
          <button disabled={busy || !(to || Object.values(per).some(Boolean)) || (!!then && !covered)} onClick={run}>
            {busy ? "Working…" : then === "disable" ? "Hand over and disable" : then === "delete" ? "Hand over and delete" : "Hand over"}</button>
          <button className="ghost" onClick={onClose}>Cancel</button>
        </div>
      </>}
    </Modal>
  );
}
