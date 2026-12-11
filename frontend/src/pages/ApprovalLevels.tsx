import { useEffect, useMemo, useState } from "react";
import { put } from "../api";
import { Icon } from "../icons";
import { useAuth } from "../auth";
import { ErrorBox, Loading, Stat, useApi } from "../components/ui";
import { dateTime } from "../format";
import { useNotify } from "../notify";

const AREAS: [string, string][] = [
  ["billing", "Billing & invoices"], ["payments", "Payments & revenue integrity"], ["collection", "Collection & closures"],
  ["customers", "Customers & new connections"], ["field", "Field & meters"], ["finance", "Finance, budget & tariffs"], ["records", "Records & documents"],
];
const ACTION: Record<string, string> = { view: "view", add: "add", edit: "edit", delete: "delete", approve: "approve" };
const LOG: Record<string, string> = { LEVELS: "changed the number of approvers for", CHAIN: "changed the approval chain (bands, roles, time limit, password) of",
  ROLE_REFUSED: "was refused a level reserved for another role on", SELF_APPROVAL_REFUSED: "tried to approve their own",
  SECOND_LEVEL_REFUSED: "tried to give a second level on" };
/** modules whose routes let the request through and the flow checks the rights itself (auth SELF_CHECKED) */
const SELF_CHECKED: Record<string, string> = { my_approvals: "checked by the flow (level by amount or size)", nc_approval: "new-connection approval rights, per part" };

/** Settings → Approvals (v4.17): every approval in the system, who may not approve it, and how many people approve it. */
export function ApprovalLevels() {
  const notify = useNotify();
  const { can, me } = useAuth();
  const d = useApi<any>("/approvals");
  const lg = useApi<any[]>("/approvals/log?limit=20");
  const ch = useApi<any>("/approvals/chains");
  const [chainOf, setChainOf] = useState<string | null>(null);
  const [f, setF] = useState<Record<string, number> | null>(null);
  const base = useMemo(() => {
    if (!d.data) return null;
    const o: Record<string, number> = {};
    d.data.approvals.forEach((a: any) => { if (a.levels_key) o[a.levels_key] = a.levels; });
    d.data.request_levels.forEach((r: any) => { o[r.key] = r.levels; });
    return o;
  }, [d.data]);
  useEffect(() => { if (base) setF({ ...base }); }, [base]);
  if (!d.data || !f || !base) return <><ErrorBox error={d.error} /><Loading /></>;
  const ed = can("config", "edit");
  const mods: Record<string, any> = me?.modules ?? {};
  const modName = (m: string) => (Array.isArray(mods[m]) ? mods[m][0] : mods[m]) ?? m;
  const right = (r: string[]) => SELF_CHECKED[r[0]] ?? `${modName(r[0])}: ${ACTION[r[1]] ?? r[1]}`;
  const rows: any[] = d.data.approvals;
  const dirty = Object.keys(f).some((k) => f[k] !== base[k]);
  const onePerson = rows.filter((a) => a.levels_key ? !a.maker && (f[a.levels_key] ?? 1) <= 1 : a.one_person);
  const twoPerson = rows.filter((a) => a.maker);
  const waiting = rows.reduce((s, a) => s + (a.waiting || 0), 0);
  const save = async () => {
    const changed = Object.fromEntries(Object.entries(f).filter(([k, v]) => v !== base[k]));
    try { await put("/approvals/levels", changed); notify({ tone: "success", title: "Approvers saved", text: "They apply to approvals given from now on." }); d.reload(); lg.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const seg = (k: string) => <div className="seg">{[1, 2, 3].map((n) => <button key={n} disabled={!ed} className={f[k] === n ? "on" : ""} onClick={() => setF({ ...f, [k]: n })}>{n}</button>)}
    <input type="number" min={1} max={d.data.max_levels} disabled={!ed} value={f[k]} aria-label="approvers"
      onChange={(e) => setF({ ...f, [k]: Math.max(1, Math.min(d.data.max_levels, Number(e.target.value) || 1)) })} style={{ width: 46, border: "none", textAlign: "center" }} /></div>;

  return (
    <>
      <div className="toolbar"><span className="small-note">Every approval in the system is listed here. <b>Two-person rule:</b> the person who asked never approves.
        With more than one approver, no one approves twice, and only the last approval carries the action out. A new approval cannot be added to the system without being listed.</span>
        <span className="spacer" />{ed && <button disabled={!dirty} onClick={save}>Save</button>}</div>
      <div className="grid g4" style={{ margin: "12px 0 14px" }}>
        <Stat label="Approvals in the system" value={rows.length} />
        <Stat label="Two-person rule" value={twoPerson.length} tone="ok" hint="the person who asked cannot approve" />
        <Stat label="One person alone" value={onePerson.length} tone={onePerson.length ? "warn" : "ok"} hint="no one asks first and one approver: see the reason on each" />
        <Stat label="Waiting for another approver" value={waiting} hint="approvals given at an earlier level" />
      </div>
      {AREAS.map(([area, title]) => {
        const list = rows.filter((a) => a.area === area);
        if (!list.length) return null;
        return <div key={area} className="card" style={{ padding: 0, marginBottom: 14 }}><div className="drill-bar"><b>{title}</b></div>
          <div className="tbl-wrap"><table style={{ tableLayout: "fixed", width: "100%" }}>
            <colgroup><col style={{ width: "34%" }} /><col style={{ width: "32%" }} /><col /><col style={{ width: 180 }} /></colgroup>
            <thead><tr><th className="l">Approval</th><th className="l">Who may not approve it</th><th className="l">Right needed</th><th className="l">Approvers</th></tr></thead>
            <tbody>{list.map((a) => {
              const alone = onePerson.includes(a);
              return <tr key={a.key}>
                <td className="l" style={{ whiteSpace: "normal" }}><b>{a.label}</b>{a.extra && <div className="small-note">{a.extra}</div>}
                  {a.refused_90d > 0 && <div><span className="badge info">{a.refused_90d} self-approval{a.refused_90d > 1 ? "s" : ""} refused (90 days)</span></div>}</td>
                <td className="l" style={{ whiteSpace: "normal" }}>{a.maker ? <>the person who {a.maker}</> :
                  <><span className={`badge ${alone ? "warn" : ""}`}>{alone ? "one person alone" : "no one asks first"}</span><div className="small-note">{a.why}</div></>}</td>
                <td className="l small-note" style={{ whiteSpace: "normal" }}>{right(a.right)}</td>
                <td className="l">{a.levels_key ? <>{seg(a.levels_key)}<ChainSummary c={ch.data?.chains?.[a.levels_key]} onOpen={() => setChainOf(a.levels_key)} />
                  {a.waiting > 0 && <div className="small-note">{a.waiting} waiting for the next approver</div>}</> : <span className="small-note">set by the flow</span>}</td>
              </tr>;
            })}</tbody></table></div></div>;
      })}
      <div className="card" style={{ padding: 0, marginBottom: 14 }}><div className="drill-bar"><b>Customer requests: approvers per kind of request</b></div>
        <div className="tbl-wrap"><table><tbody>{d.data.request_levels.map((r: any) => <tr key={r.key}><td className="l">{r.label}</td><td className="l" style={{ width: 170 }}>{seg(r.key)}<ChainSummary c={ch.data?.chains?.[r.key]} onOpen={() => setChainOf(r.key)} /></td></tr>)}</tbody></table></div></div>
      {chainOf && ch.data && <ChainEditor kind={chainOf} c={ch.data.chains[chainOf]} profiles={ch.data.profiles} max={ch.data.max_levels} edit={ed}
        onClose={() => setChainOf(null)} onSaved={() => { setChainOf(null); ch.reload(); lg.reload(); }} />}
      <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Approvals log</b><span className="small-note" style={{ marginLeft: 8 }}>changes to approvers and refused self-approvals</span></div>
        <div className="tbl-wrap"><table><tbody>
          {(lg.data ?? []).length === 0 && <tr><td className="l small-note">Nothing yet.</td></tr>}
          {(lg.data ?? []).map((x: any, i: number) => <tr key={i}><td className="l small-note" style={{ width: 150 }}>{dateTime(x.at)}</td>
            <td className="l"><b>{x.by_user}</b> {LOG[x.action] ?? x.action}{" "}
              {x.action === "CHAIN" ? <i>{rows.find((a) => a.levels_key === x.kind)?.label ?? x.kind}</i> : x.action === "LEVELS" ? <><i>{rows.find((a) => a.levels_key === x.kind)?.label ?? d.data.request_levels.find((r: any) => r.key === x.kind)?.label ?? x.kind}</i>: {x.detail?.before} → {x.detail?.after}</>
                : <><i>{(rows.find((a) => a.key === x.kind || a.levels_key === x.kind)?.label ?? x.kind).toLowerCase()}</i>{x.ref ? ` (${x.ref})` : ""} — refused</>}</td></tr>)}
        </tbody></table></div></div>
    </>
  );
}

/** v4.19: amount bands, roles per level, time limit and password confirmation for one approval. */
function ChainSummary({ c, onOpen }: { c: any; onOpen: () => void }) {
  if (!c) return null;
  const bits = [
    ...c.bands.map((b: any) => `${b.levels} from KES ${Number(b.min_amount).toLocaleString()}`),
    ...(c.roles.some((r: string[]) => r.length) ? ["roles set"] : []),
    ...(c.sla_hours ? [`${c.sla_hours} h`] : []),
    ...(c.step_up_from != null ? [`password from KES ${Number(c.step_up_from).toLocaleString()}`] : []),
  ];
  return <div className="small-note" style={{ marginTop: 4 }}>{bits.join(" · ")}{" "}
    <button className="ghost small" onClick={onOpen}><Icon name="edit" size={12} /> {bits.length ? "chain" : "set chain"}</button></div>;
}

function ChainEditor({ kind, c, profiles, max, edit, onClose, onSaved }: { kind: string; c: any; profiles: string[]; max: number; edit: boolean;
  onClose: () => void; onSaved: () => void }) {
  const notify = useNotify();
  const [bands, setBands] = useState<any[]>(c.bands.map((b: any) => ({ min_amount: b.min_amount, levels: b.levels })));
  const top = Math.max(c.base, ...bands.map((b) => Number(b.levels) || 1));
  const [roles, setRoles] = useState<string[][]>(Array.from({ length: max }, (_, i) => c.roles[i] ?? []));
  const [sla, setSla] = useState<string>(c.sla_hours ? String(c.sla_hours) : "");
  const [step, setStep] = useState<string>(c.step_up_from != null ? String(c.step_up_from) : "");
  const save = async () => {
    try {
      await put(`/approvals/chains/${kind}`, { bands: bands.filter((b) => Number(b.min_amount) > 0), roles: roles.slice(0, top),
        sla_hours: sla ? Number(sla) : null, step_up_from: step === "" ? null : Number(step) });
      notify({ tone: "success", title: "Approval chain saved", text: "It applies to approvals given from now on." }); onSaved();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{c.label}</h2>
      <div className="small-note">Base: {c.base} approver{c.base > 1 ? "s" : ""} (set on the list). The chain adds the rest.</div></div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
    <h3>Amount bands</h3>
    <p className="small-note">From an amount up, at least this many different approvers. A band never lowers the base.</p>
    <table><tbody>{bands.map((b, i) => <tr key={i}>
      <td className="l">From KES <input type="number" min={1} value={b.min_amount} disabled={!edit} style={{ width: 140 }}
        onChange={(e) => setBands(bands.map((x, j) => j === i ? { ...x, min_amount: e.target.value } : x))} /></td>
      <td className="l"><input type="number" min={1} max={max} value={b.levels} disabled={!edit} style={{ width: 60 }}
        onChange={(e) => setBands(bands.map((x, j) => j === i ? { ...x, levels: Number(e.target.value) } : x))} /> approvers</td>
      <td>{edit && <button className="ghost small" onClick={() => setBands(bands.filter((_, j) => j !== i))}>remove</button>}</td></tr>)}</tbody></table>
    {edit && <button className="secondary small" onClick={() => setBands([...bands, { min_amount: "", levels: Math.min(max, top + 1) }])}><Icon name="plus" size={12} /> Band</button>}
    <h3 style={{ marginTop: 16 }}>Who gives each level</h3>
    <p className="small-note">Tick the profiles that may give a level; none ticked means anyone with the approval right. Someone holding a delegation from a person in a ticked profile may give it on their behalf.</p>
    <div className="tbl-wrap" style={{ maxHeight: 260 }}><table>
      <thead><tr><th className="l">Profile</th>{Array.from({ length: top }, (_, i) => <th key={i}>Level {i + 1}</th>)}</tr></thead>
      <tbody>{profiles.map((p) => <tr key={p}><td className="l">{p}</td>{Array.from({ length: top }, (_, i) => <td key={i}>
        <input type="checkbox" disabled={!edit} checked={roles[i]?.includes(p) ?? false}
          onChange={(e) => setRoles(roles.map((r, j) => j === i ? (e.target.checked ? [...r, p] : r.filter((x) => x !== p)) : r))} /></td>)}</tr>)}</tbody>
    </table></div>
    <div className="filter-row" style={{ marginTop: 14 }}>
      <label className="f">Time limit (hours; empty = none)<input type="number" min={1} max={2160} value={sla} disabled={!edit} onChange={(e) => setSla(e.target.value)} /></label>
      <label className="f">Confirm password from KES (empty = never)<input type="number" min={0} value={step} disabled={!edit} onChange={(e) => setStep(e.target.value)} /></label>
    </div>
    <p className="small-note">Items past the time limit show as overdue in everyone's Approvals inbox. From the password amount, the approver re-enters their password (valid 5 minutes).</p>
    <div className="modal-actions"><button className="secondary" onClick={onClose}>Close</button>{edit && <button onClick={save}>Save chain</button>}</div>
  </div></div>;
}
