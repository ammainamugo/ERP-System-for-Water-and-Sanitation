import { useEffect, useState } from "react";
import { post, put } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "../cis/common";
import { fmtMins, lower, resetCrmOptions } from "./common";

const TABS: [string, string][] = [["general", "General"], ["categories", "Categories"], ["policies", "SLA policies"], ["routing", "Routing"],
  ["escalation", "Escalation matrix"], ["templates", "Messages"], ["teams", "Teams"], ["calendar", "Office hours & holidays"]];

export default function CrmSettings() {
  const d = useApi<any>("/crm/settings");
  const notify = useNotify();
  const [tab, setTab] = useState("general");
  const save = async (path: string, body: any, ok = "Saved") => {
    try { await put(`/crm/settings/${path}`, body); notify({ tone: "success", title: ok }); resetCrmOptions(); d.reload(); return true; }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); return false; }
  };
  return (
    <>
      <PageHeader title="CRM settings" sub="How tickets are classified, timed, routed, escalated and communicated. Every change is recorded in the audit trail." actions={<UserBox />} />
      <div className="tabs">{TABS.map(([k, l]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <>
        {tab === "general" && <General s={d.data} save={save} />}
        {tab === "categories" && <Categories s={d.data} save={save} />}
        {tab === "policies" && <Policies s={d.data} save={save} />}
        {tab === "routing" && <Rows s={d.data} kind="routing" save={save} />}
        {tab === "escalation" && <Rows s={d.data} kind="escalation" save={save} />}
        {tab === "templates" && <Templates s={d.data} save={save} />}
        {tab === "teams" && <Teams s={d.data} save={save} />}
        {tab === "calendar" && <Calendar s={d.data} save={save} />}
      </>}
    </>
  );
}

type Save = (path: string, body: any, ok?: string) => Promise<boolean>;

function General({ s, save }: { s: any; save: Save }) {
  const [g, setG] = useState<any>(s.general);
  const num = (k: string, label: string, hint?: string) => <label className="f">{label}<input type="number" value={g[k] ?? ""} onChange={(e) => setG({ ...g, [k]: Number(e.target.value) })} />{hint && <span className="small-note">{hint}</span>}</label>;
  return (
    <div className="card">
      <div className="grid g3">
        {num("attachment_slots", "Files a customer can attach", "per ticket")}
        {num("dup_days", "Duplicate check (days)", "same account and issue still open")}
        {num("warn_pct", "Warn at (% of time used)")}
        {num("reopen_days", "Customer can reopen within (days)")}
        {num("autoclose_days", "Close resolved tickets after (days)")}
        {num("next_update_hours", "Progress SMS every (hours)", "while a ticket is open")}
        {num("quiet_from", "No SMS from (hour)", "P1 messages are always sent")}
        {num("quiet_to", "… until (hour)")}
        {num("throttle_per_day", "At most SMS per customer per day", "receipt and resolution always go")}
        {num("wasreb_ceiling_days", "Regulator ceiling (business days)")}
        <label className="f">USSD code<input value={g.ussd_code ?? ""} onChange={(e) => setG({ ...g, ussd_code: e.target.value })} /></label>
        <label className="f">Portal link in messages<input value={g.portal_link ?? ""} onChange={(e) => setG({ ...g, portal_link: e.target.value })} placeholder="https://…/portal" /></label>
      </div>
      <div className="crm-sec">First reply due (minutes, round the clock)</div>
      <div className="grid g4">{["P1", "P2", "P3", "P4"].map((p) => <label key={p} className="f">{p}<input type="number" value={g.first_response?.[p] ?? ""} onChange={(e) => setG({ ...g, first_response: { ...g.first_response, [p]: Number(e.target.value) } })} /></label>)}</div>
      <div className="modal-actions"><button onClick={() => save("general", g)}>Save</button></div>
    </div>
  );
}

function Categories({ s, save }: { s: any; save: Save }) {
  const [edit, setEdit] = useState<any>(null);
  const parents = s.categories.filter((c: any) => !c.parent_id);
  const pol = (code: string) => code === "CHANNEL" ? "12 h spoken · 3 d written" : (() => { const p = s.policies.find((x: any) => x.code === code); return p ? `${p.code} · ${fmtMins(p.resolution_mins)}` : code ?? "–"; })();
  return (
    <>
      <div className="toolbar"><span className="small-note">Two levels: a category and its issues. Issues carry the team, priority, time limit, extra questions, required documents and work stages.</span><span className="spacer" />
        <button onClick={() => setEdit({ code: "", name: "", parent_id: null, stages: [], fields: [], required_docs: [], auto_events: [], sort: 100, active: true })}><Icon name="plus" size={15} /> Category</button></div>
      {parents.map((p: any) => (
        <div className="card" key={p.id} style={{ padding: 0, marginBottom: 10 }}>
          <div className="cat-head"><b>{p.name}</b> <span className="small-note mono">{p.code}</span> · customers see “{p.public_name}”{p.restricted && <span className="badge bad" style={{ marginLeft: 6 }}>restricted</span>}
            <span className="spacer" /><button className="ghost small" onClick={() => setEdit(p)}>edit</button>
            <button className="ghost small" onClick={() => setEdit({ code: `${p.code}-`, name: "", parent_id: p.id, default_priority: "P3", default_dept: "CUSTOMER_CARE", sla_code: "CHANNEL", stages: [], fields: [], required_docs: [], auto_events: [], restricted: p.restricted, sort: p.sort + 9, active: true })}>+ issue</button></div>
          <table><thead><tr><th className="l">Issue</th><th className="l">Team</th><th className="l">Priority</th><th className="l">Time limit</th><th className="l">Field visit</th><th className="l">Docs</th><th className="l">Stages</th><th className="l">Closes itself on</th><th /></tr></thead>
            <tbody>{s.categories.filter((c: any) => c.parent_id === p.id).map((c: any) => <tr key={c.id} className={c.active ? "" : "muted"}>
              <td className="l">{c.name}<div className="small-note mono">{c.code}</div></td><td className="l">{c.default_dept}</td><td className="l">{c.default_priority}</td><td className="l">{pol(c.sla_code)}</td>
              <td className="l">{c.requires_dispatch ? "yes" : ""}</td><td className="l small-note">{(c.required_docs ?? []).map(lower).join(", ")}</td>
              <td className="l small-note">{(c.stages ?? []).map((x: any) => x.name).join(" → ")}</td><td className="l small-note">{(c.auto_events ?? []).join(", ")}</td>
              <td><button className="ghost small" onClick={() => setEdit(c)}>edit</button></td></tr>)}</tbody></table>
        </div>))}
      {edit && <CategoryEdit c={edit} s={s} onClose={() => setEdit(null)} save={async (b) => { if (await save("categories", b)) setEdit(null); }} />}
    </>
  );
}

function CategoryEdit({ c: c0, s, onClose, save }: { c: any; s: any; onClose: () => void; save: (b: any) => void }) {
  const [c, setC] = useState<any>({ ...c0, stages: c0.stages ?? [], fields: c0.fields ?? [], required_docs: c0.required_docs ?? [], auto_events: c0.auto_events ?? [] });
  const [budget, setBudget] = useState<any>(null);
  const up = (k: string, v: any) => setC((x: any) => ({ ...x, [k]: v }));
  const mins = s.policies.find((p: any) => p.code === c.sla_code)?.resolution_mins;
  useEffect(() => { if (c.stages.length) post("/crm/settings/categories/budget", { stages: c.stages, resolution_mins: c.sla_code === "CHANNEL" ? 720 : mins }).then(setBudget); else setBudget(null); }, [JSON.stringify(c.stages), c.sla_code]);
  const sub = !!c.parent_id;
  const L = s.lists;
  return (
    <Modal wide title={c.id ? `Edit ${c.code}` : sub ? "New issue" : "New category"} onClose={onClose}>
      <div className="grid g3">
        <label className="f">Code<input value={c.code} onChange={(e) => up("code", e.target.value.toUpperCase())} /></label>
        <label className="f">Name (staff)<input value={c.name} onChange={(e) => up("name", e.target.value)} /></label>
        <label className="f">Name customers see<input value={c.public_name ?? ""} onChange={(e) => up("public_name", e.target.value)} /></label>
        {sub && <>
          <label className="f">Team<select value={c.default_dept ?? ""} onChange={(e) => up("default_dept", e.target.value)}>{s.departments.map((x: any) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
          <label className="f">Priority<select value={c.default_priority ?? ""} onChange={(e) => up("default_priority", e.target.value)}>{Object.entries(L.priorities).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label className="f">Time limit<select value={c.sla_code ?? ""} onChange={(e) => up("sla_code", e.target.value)}><option value="CHANNEL">By channel: 12 h spoken, 3 days written</option>
            {s.policies.map((p: any) => <option key={p.code} value={p.code}>{p.name} ({fmtMins(p.resolution_mins)})</option>)}</select></label>
          <label className="f">Account service it raises<select value={c.service_kind ?? ""} onChange={(e) => up("service_kind", e.target.value || null)}><option value="">none</option>{L.service_kinds.map((k: string) => <option key={k} value={k}>{lower(k)}</option>)}</select></label>
          <label className="check"><input type="checkbox" checked={!!c.requires_dispatch} onChange={(e) => up("requires_dispatch", e.target.checked)} /> Needs a field visit</label>
        </>}
        <label className="check"><input type="checkbox" checked={!!c.restricted} onChange={(e) => up("restricted", e.target.checked)} /> Restricted (only the CRM manager sees it)</label>
        <label className="check"><input type="checkbox" checked={c.active !== false} onChange={(e) => up("active", e.target.checked)} /> In use</label>
        <label className="f">Order<input type="number" value={c.sort ?? 100} onChange={(e) => up("sort", Number(e.target.value))} /></label>
      </div>
      {sub && <>
        <div className="crm-sec">Documents required</div>
        <div className="chips">{Object.entries(L.doc_types).map(([k, l]: any) => <button key={k} type="button" className={`chip ${c.required_docs.includes(k) ? "on" : ""}`}
          onClick={() => up("required_docs", c.required_docs.includes(k) ? c.required_docs.filter((x: string) => x !== k) : [...c.required_docs, k])}>{l}</button>)}</div>
        <div className="crm-sec">Resolves itself when Billing reports</div>
        <div className="chips">{L.auto_events.map((k: string) => <button key={k} type="button" className={`chip ${c.auto_events.includes(k) ? "on" : ""}`}
          onClick={() => up("auto_events", c.auto_events.includes(k) ? c.auto_events.filter((x: string) => x !== k) : [...c.auto_events, k])}>{k === "AccountReconnected" ? "the account is reconnected" : "a payment with the reference given"}</button>)}</div>
        <div className="crm-sec">Extra questions</div>
        {c.fields.map((f: any, i: number) => <div key={i} className="grid g4 row-edit">
          <input placeholder="key" value={f.key} onChange={(e) => up("fields", c.fields.map((x: any, j: number) => j === i ? { ...x, key: e.target.value } : x))} />
          <input placeholder="label" value={f.label} onChange={(e) => up("fields", c.fields.map((x: any, j: number) => j === i ? { ...x, label: e.target.value } : x))} />
          <select value={f.type} onChange={(e) => up("fields", c.fields.map((x: any, j: number) => j === i ? { ...x, type: e.target.value } : x))}>{["text", "number", "date", "select"].map((t) => <option key={t}>{t}</option>)}</select>
          <div><label className="check"><input type="checkbox" checked={!!f.required} onChange={(e) => up("fields", c.fields.map((x: any, j: number) => j === i ? { ...x, required: e.target.checked } : x))} /> required</label>
            <button className="ghost small" onClick={() => up("fields", c.fields.filter((_: any, j: number) => j !== i))}>remove</button></div>
          {f.type === "select" && <input style={{ gridColumn: "1 / -1" }} placeholder="choices, separated by commas" value={(f.options ?? []).join(", ")} onChange={(e) => up("fields", c.fields.map((x: any, j: number) => j === i ? { ...x, options: e.target.value.split(",").map((y) => y.trim()).filter(Boolean) } : x))} />}
        </div>)}
        <button className="ghost small" onClick={() => up("fields", [...c.fields, { key: "", label: "", type: "text", required: false }])}>+ question</button>
        <div className="crm-sec">Work stages (each with a time limit; together within the ticket's limit)</div>
        {c.stages.map((st: any, i: number) => <div key={i} className="grid g4 row-edit">
          <input placeholder="KEY" value={st.key} onChange={(e) => up("stages", c.stages.map((x: any, j: number) => j === i ? { ...x, key: e.target.value.toUpperCase() } : x))} />
          <input placeholder="name (staff)" value={st.name} onChange={(e) => up("stages", c.stages.map((x: any, j: number) => j === i ? { ...x, name: e.target.value } : x))} />
          <input placeholder="what the customer sees" value={st.public ?? ""} onChange={(e) => up("stages", c.stages.map((x: any, j: number) => j === i ? { ...x, public: e.target.value } : x))} />
          <div style={{ display: "flex", gap: 6 }}><input type="number" placeholder="minutes" value={st.limit ?? ""} onChange={(e) => up("stages", c.stages.map((x: any, j: number) => j === i ? { ...x, limit: Number(e.target.value) } : x))} />
            <button className="ghost small" onClick={() => up("stages", c.stages.filter((_: any, j: number) => j !== i))}>remove</button></div>
        </div>)}
        <button className="ghost small" onClick={() => up("stages", [...c.stages, { key: "", name: "", public: "", limit: 60 }])}>+ stage</button>
        {budget && <div className={`callout ${budget.ok ? "ok" : "warn"}`} style={{ marginTop: 8 }}>Stages add up to {fmtMins(budget.stages_total)} of {fmtMins(budget.resolution_mins)}{budget.ok ? "" : " — more than the time limit"}</div>}
      </>}
      <div className="modal-actions"><button className="ghost" onClick={onClose}>Cancel</button><button onClick={() => save(c)} disabled={!c.code || !c.name || (budget && !budget.ok)}>Save</button></div>
    </Modal>
  );
}

function Policies({ s, save }: { s: any; save: Save }) {
  const [rows, setRows] = useState<any[]>(s.policies);
  const [neu, setNeu] = useState<any>(null);
  const line = (p: any, i: number | null) => {
    const set = (k: string, v: any) => i === null ? setNeu({ ...p, [k]: v }) : setRows(rows.map((x, j) => j === i ? { ...x, [k]: v } : x));
    return (
      <tr key={p.code ?? "new"}>
        <td className="l">{i === null ? <input value={p.code ?? ""} onChange={(e) => set("code", e.target.value.toUpperCase())} /> : <span className="mono">{p.code}</span>}</td>
        <td className="l"><input value={p.name ?? ""} onChange={(e) => set("name", e.target.value)} style={{ minWidth: 260 }} /></td>
        <td><input type="number" value={p.resolution_mins ?? ""} onChange={(e) => set("resolution_mins", Number(e.target.value))} style={{ width: 90 }} /><div className="small-note">{fmtMins(p.resolution_mins)}</div></td>
        <td className="l"><select value={p.clock} onChange={(e) => set("clock", e.target.value)}>{Object.entries(s.lists.clocks).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></td>
        <td><input type="checkbox" checked={!!p.no_breach} onChange={(e) => set("no_breach", e.target.checked)} /></td>
        <td className="l"><input value={p.source ?? ""} onChange={(e) => set("source", e.target.value)} /></td>
        <td><button className="small" onClick={async () => { if (await save("policies", p)) setNeu(null); }}>save</button></td>
      </tr>);
  };
  return (
    <div className="card" style={{ padding: 0 }}>
      <table><thead><tr><th className="l">Code</th><th className="l">Name</th><th>Minutes</th><th className="l">Clock</th><th>Never overdue</th><th className="l">Source</th><th /></tr></thead>
        <tbody>{rows.map((p, i) => line(p, i))}{neu && line(neu, null)}</tbody></table>
      <div style={{ padding: 10 }}><button className="ghost" onClick={() => setNeu({ code: "", name: "", resolution_mins: 1440, clock: "CALENDAR" })}>+ policy</button>
        <span className="small-note"> Changing a policy affects new tickets only; open tickets keep the version they started with.</span></div>
    </div>
  );
}

function Rows({ s, kind, save }: { s: any; kind: "routing" | "escalation"; save: Save }) {
  const [rows, setRows] = useState<any[]>(s[kind]);
  const set = (i: number, k: string, v: any) => setRows(rows.map((x, j) => j === i ? { ...x, [k]: v } : x));
  const cats = s.categories.map((c: any) => c.code);
  return (
    <div className="card" style={{ padding: 0 }}>
      {kind === "routing" ? <table><thead><tr><th>Order</th><th className="l">Category / issue</th><th className="l">Zone</th><th className="l">Send to</th><th className="l">Who</th><th className="l">How</th><th /></tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>
          <td><input type="number" value={r.sort} onChange={(e) => set(i, "sort", Number(e.target.value))} style={{ width: 64 }} /></td>
          <td className="l"><select value={r.category_code ?? ""} onChange={(e) => set(i, "category_code", e.target.value)}><option value="">any</option>{cats.map((c: string) => <option key={c}>{c}</option>)}</select></td>
          <td className="l"><input value={r.zone ?? ""} onChange={(e) => set(i, "zone", e.target.value.toUpperCase())} placeholder="any" style={{ width: 110 }} /></td>
          <td className="l"><select value={r.target_type} onChange={(e) => set(i, "target_type", e.target.value)}><option value="DEPT">a team</option><option value="USER">a person</option></select></td>
          <td className="l">{r.target_type === "USER" ? <select value={r.target} onChange={(e) => set(i, "target", e.target.value)}><option value="" />{s.users.map((u: any) => <option key={u.username} value={u.username}>{u.full_name}</option>)}</select>
            : <select value={r.target} onChange={(e) => set(i, "target", e.target.value)}>{s.departments.map((d: any) => <option key={d.code} value={d.code}>{d.name}</option>)}</select>}</td>
          <td className="l"><select value={r.method} onChange={(e) => set(i, "method", e.target.value)}><option value="LEAST_LOADED">to the least busy officer covering the zone</option><option value="QUEUE">to the team queue (officers pick)</option></select></td>
          <td><button className="ghost small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>remove</button></td></tr>)}</tbody></table>
      : <table><thead><tr><th>Level</th><th className="l">For</th><th className="l">When</th><th>Value</th><th className="l">Tell</th><th className="l">Also</th><th /></tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>
          <td><select value={r.level} onChange={(e) => set(i, "level", Number(e.target.value))}>{[0, 1, 2, 3, 4].map((l) => <option key={l} value={l}>L{l}</option>)}</select></td>
          <td className="l"><select value={r.category_code ?? ""} onChange={(e) => set(i, "category_code", e.target.value)}><option value="">all tickets</option>{cats.map((c: string) => <option key={c}>{c}</option>)}</select></td>
          <td className="l"><select value={r.trigger_type} onChange={(e) => set(i, "trigger_type", e.target.value)}>{Object.entries(s.lists.triggers).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></td>
          <td><input type="number" value={r.trigger_value ?? ""} onChange={(e) => set(i, "trigger_value", e.target.value)} style={{ width: 80 }} disabled={r.trigger_type === "P1_BREACH"} /></td>
          <td className="l"><select value={r.recipient} onChange={(e) => set(i, "recipient", e.target.value)}>{Object.entries(s.lists.recipients).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}
            {s.users.map((u: any) => <option key={u.username} value={u.username}>{u.full_name}</option>)}</select></td>
          <td className="l"><label className="check"><input type="checkbox" checked={(r.actions ?? []).includes("RAISE_PRIORITY")} onChange={(e) => set(i, "actions", e.target.checked ? ["NOTIFY", "RAISE_PRIORITY"] : ["NOTIFY"])} /> raise priority</label></td>
          <td><button className="ghost small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>remove</button></td></tr>)}</tbody></table>}
      <div style={{ padding: 10, display: "flex", gap: 8 }}>
        <button className="ghost" onClick={() => setRows([...rows, kind === "routing" ? { sort: 100, target_type: "DEPT", target: s.departments[0]?.code, method: "LEAST_LOADED" } : { level: 1, trigger_type: "PCT", trigger_value: 100, recipient: "SUPERVISOR", actions: ["NOTIFY"] }])}>+ rule</button>
        <span className="spacer" /><span className="small-note">{kind === "routing" ? "First matching rule wins; with no match the issue's own team is used." : "Each rule fires once per ticket. Escalations appear in the officers' bell and in Reports → Escalations."}</span>
        <button onClick={() => save(kind, { rows })}>Save</button></div>
    </div>
  );
}

function Templates({ s, save }: { s: any; save: Save }) {
  const [lang, setLang] = useState("en");
  const [rows, setRows] = useState<any[]>(s.templates);
  const vars = "{first_name} {ref} {short_category} {due_date} {ussd} {portal_link} {officer_first_name} {officer_phone_masked} {location} {what} {reason_public} {new_due} {resolution_public} {outage_type} {eta}";
  return (
    <div className="card">
      <div className="toolbar"><div className="seg">{[["en", "English"], ["sw", "Kiswahili"]].map(([k, l]) => <button key={k} className={lang === k ? "on" : ""} onClick={() => setLang(k)}>{l}</button>)}</div>
        <span className="small-note">Placeholders: <code>{vars}</code></span></div>
      {s.lists.events.map((ev: string) => { const r = rows.find((x) => x.event === ev && x.language === lang) ?? { event: ev, language: lang, channel: "SMS", body: "" };
        return <div key={ev} className="tpl-row"><b>{lower(ev)}</b>
          <textarea rows={2} value={r.body} onChange={(e) => setRows([...rows.filter((x) => !(x.event === ev && x.language === lang)), { ...r, body: e.target.value }])} />
          <div className="small-note">{r.body.length} characters · {Math.ceil(r.body.length / 160) || 0} SMS <button className="ghost small" onClick={() => save("templates", r, `${lower(ev)} saved`)}>save</button></div></div>; })}
    </div>
  );
}

function Teams({ s, save }: { s: any; save: Save }) {
  const [dept, setDept] = useState<string>(s.departments[0]?.code);
  const [rows, setRows] = useState<any[]>([]);
  const [neu, setNeu] = useState<any>(null);
  useEffect(() => setRows(s.members.filter((m: any) => m.dept === dept)), [dept, s.members]);
  const d = s.departments.find((x: any) => x.code === dept);
  return (
    <div className="grid g2" style={{ gridTemplateColumns: "260px 1fr", alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><ul className="side-list">{s.departments.map((x: any) => <li key={x.code} className={x.code === dept ? "on" : ""} onClick={() => setDept(x.code)}>{x.name}<span className="small-note"> {s.members.filter((m: any) => m.dept === x.code).length}</span></li>)}</ul>
        <div style={{ padding: 10 }}><button className="ghost small" onClick={() => setNeu({ code: "", name: "" })}>+ team</button></div></div>
      {d && <div className="card">
        <b>{d.name}</b> <span className="small-note mono">{d.code}</span>
        <table style={{ marginTop: 8 }}><thead><tr><th className="l">Officer</th><th className="l">Zones covered (blank = all)</th><th>Supervisor</th><th /></tr></thead>
          <tbody>{rows.map((m, i) => <tr key={i}>
            <td className="l"><select value={m.username} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, username: e.target.value } : x))}><option value="" />{s.users.map((u: any) => <option key={u.username} value={u.username}>{u.full_name} ({u.username})</option>)}</select></td>
            <td className="l"><input value={(m.zones ?? []).join(", ")} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, zones: e.target.value.split(",").map((z) => z.trim().toUpperCase()).filter(Boolean) } : x))} placeholder="e.g. CBD, KABATI" /></td>
            <td><input type="checkbox" checked={!!m.is_supervisor} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, is_supervisor: e.target.checked } : x))} /></td>
            <td><button className="ghost small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>remove</button></td></tr>)}</tbody></table>
        <div className="modal-actions"><button className="ghost" onClick={() => setRows([...rows, { username: "", zones: [], is_supervisor: false }])}>+ officer</button>
          <button onClick={() => save(`departments/${dept}/members`, { rows }, "Team saved")}>Save team</button></div>
        <div className="small-note">Tickets go to the least busy officer (not supervisors) who covers the ticket's zone. Supervisors get queue and escalation alerts.</div>
      </div>}
      {neu && <Modal title="New team" onClose={() => setNeu(null)}>
        <label className="f">Code<input value={neu.code} onChange={(e) => setNeu({ ...neu, code: e.target.value.toUpperCase() })} /></label>
        <label className="f">Name<input value={neu.name} onChange={(e) => setNeu({ ...neu, name: e.target.value })} /></label>
        <div className="modal-actions"><button onClick={async () => { if (await save("departments", neu)) setNeu(null); }}>Save</button></div></Modal>}
    </div>
  );
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
function Calendar({ s, save }: { s: any; save: Save }) {
  const [hours, setHours] = useState<any>(s.calendar.hours);
  const [hol, setHol] = useState<string>(s.calendar.holidays.join("\n"));
  return (
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><b>Office hours</b> <span className="small-note">(used by “office hours only” time limits)</span>
        <table style={{ marginTop: 8 }}><tbody>{DAYS.map((d, i) => { const w = hours[String(i)]; return <tr key={d}><td className="l">{d}</td>
          <td className="l"><label className="check"><input type="checkbox" checked={!!w} onChange={(e) => setHours({ ...hours, [String(i)]: e.target.checked ? ["08:00", "17:00"] : undefined })} /> open</label></td>
          <td>{w && <><input type="time" value={w[0]} onChange={(e) => setHours({ ...hours, [String(i)]: [e.target.value, w[1]] })} /> – <input type="time" value={w[1]} onChange={(e) => setHours({ ...hours, [String(i)]: [w[0], e.target.value] })} /></>}</td></tr>; })}</tbody></table></div>
      <div className="card"><b>Public holidays</b> <span className="small-note">one date per line (YYYY-MM-DD); Eid dates are added when announced</span>
        <textarea rows={14} value={hol} onChange={(e) => setHol(e.target.value)} style={{ width: "100%", marginTop: 8, fontFamily: "monospace" }} /></div>
      <div className="modal-actions" style={{ gridColumn: "1 / -1" }}><button onClick={() => save("general", { calendar: { hours: Object.fromEntries(Object.entries(hours).filter(([, v]) => v)), holidays: hol.split(/\s+/).filter((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)) } }, "Calendar saved")}>Save calendar</button></div>
    </div>
  );
}
