import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { get, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal } from "../cis/common";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** Plain words for when a charge applies (same as the server). */
function describe(c: any, classes: Record<string, string>) {
  const p: string[] = [];
  if (c.classes?.length) p.push(c.classes.map((x: string) => (classes[x] ?? x).toLowerCase()).join(", "));
  if (c.customer_class) p.push(c.customer_class.toLowerCase());
  const has = (v: any) => v !== null && v !== undefined && v !== "";
  if (has(c.size_min) || has(c.size_max)) p.push(has(c.size_min) && has(c.size_max) ? `connection ${c.size_min}"–${c.size_max}"` : has(c.size_min) ? `connection above ${c.size_min}"` : `connection up to ${c.size_max}"`);
  if (has(c.m3_min) || has(c.m3_max)) p.push(has(c.m3_min) && has(c.m3_max) ? `${c.m3_min}–${c.m3_max} m³ a month` : has(c.m3_min) ? `over ${c.m3_min} m³ a month` : `under ${c.m3_max} m³ a month`);
  if (c.informal === true) p.push("informal settlements"); else if (c.informal === false) p.push("not informal settlements");
  if (c.non_customer) p.push("also non-customers");
  return p.join("; ") || "everyone";
}
export const chargeAmount = (c: any) => c.basis === "PERCENT_OF_COST" ? `${c.percent}% of cost` : `${n0(c.amount)}${c.unit && c.unit !== "each" ? ` / ${c.unit}` : ""}`;

/** Settings → Tariff charges: the gazetted schedule of the tariff version, its billing criteria, editable in a draft version. */
export function TariffCharges() {
  const notify = useNotify();
  const { can } = useAuth();
  const [tid, setTid] = useState<number | null>(null);
  const d = useApi<any>(`/cis/charges${tid ? `?tariff_id=${tid}` : ""}`, [tid]);
  const [group, setGroup] = useState("");
  const [q, setQ] = useState("");
  const [edit, setEdit] = useState<any>(null);       // the full tariff version being edited (draft only)
  const [row, setRow] = useState<any>(null);
  const [newVer, setNewVer] = useState<any>(null);
  const x = d.data;
  const draft = x?.tariff.status === "DRAFT";
  const canEdit = can("config", "edit") && draft;
  useEffect(() => { setEdit(null); }, [tid]);
  const startEdit = async () => { const t = await get(`/tariffs/${x.tariff.id}`); setEdit({ ...t, rates: { ...t.rates, charges: t.rates.charges ?? [], criteria: t.rates.criteria ?? {} } }); };
  const charges: any[] = edit ? edit.rates.charges : (x?.charges ?? []);
  const criteria: any = edit ? edit.rates.criteria : (x?.criteria ?? {});
  const shown = useMemo(() => charges.filter((c) => (!group || c.group === group) && (!q || `${c.code} ${c.name} ${c.bill_type} ${c.customer_class ?? ""} ${c.note ?? ""}`.toLowerCase().includes(q.toLowerCase()))), [charges, group, q]);
  if (!x) return <><ErrorBox error={d.error} /><Loading /></>;
  const saveDraft = async () => {
    try { await put(`/tariffs/${edit.id}`, { name: edit.name, effective_from: edit.effective_from, reference: edit.reference, notes: edit.notes, rates: edit.rates });
      notify({ tone: "success", title: "Draft saved", text: "Approve it on the Tariffs screen to put it in force from its effective date." }); setEdit(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const setCharges = (fn: (cs: any[]) => any[]) => setEdit({ ...edit, rates: { ...edit.rates, charges: fn(edit.rates.charges) } });
  const groups: [string, string][] = Object.entries(x.groups);
  const byGroup = groups.map(([g, l]) => [g, l, shown.filter((c) => c.group === g)] as [string, string, any[]]).filter(([, , cs]) => cs.length);
  return (
    <>
      <div className="card tariff-head">
        <div style={{ display: "flex", gap: 14, alignItems: "flex-start", flexWrap: "wrap" }}>
          <div style={{ flex: 1, minWidth: 280 }}>
            <div className="small-note">Tariff version</div>
            <h2 style={{ margin: "2px 0 4px" }}>{x.tariff.name} <span className={`badge ${x.tariff.status === "APPROVED" ? "ok" : "warn"}`}>{lower(x.tariff.status)}</span></h2>
            <div className="small-note">In force from <b>{x.tariff.effective_from}</b>{x.tariff.reference ? <> · {x.tariff.reference}</> : null} · {x.charges.length} charges · water rates on the <Link to="/config/tariffs">Tariffs</Link> screen</div>
          </div>
          <label className="f">Version<select value={tid ?? x.tariff.id} onChange={(e) => setTid(Number(e.target.value))}>{x.versions.map((v: any) => <option key={v.id} value={v.id}>{v.name} — from {v.effective_from} ({lower(v.status)}{v.n ? `, ${v.n} charges` : ", no charges"})</option>)}</select></label>
          <div style={{ display: "flex", gap: 8, alignSelf: "end" }}>
            {canEdit && !edit && <button onClick={startEdit}><Icon name="edit" size={14} /> Edit this draft</button>}
            {edit && <><button onClick={saveDraft}>Save draft</button><button className="ghost" onClick={() => setEdit(null)}>Discard changes</button></>}
            {!draft && can("config", "add") && <button className="secondary" onClick={() => setNewVer({ name: "", effective_from: "", reference: "", copy_from: x.tariff.id })}>New version from this one</button>}
          </div>
        </div>
        {!draft && <div className="small-note" style={{ marginTop: 6 }}>An approved tariff is locked. A gazetted change (or the July indexation) is a new version with its own effective date: copy this one, change it, approve it.</div>}
      </div>

      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.4fr) minmax(0,1fr)", gap: 14 }}>
        <div className="card"><h2 style={{ marginTop: 0 }}>Billing criteria</h2>
          <table className="kv-wrap"><tbody>{Object.entries(x.criteria_labels).map(([k, l]: any) => {
            const v = criteria[k];
            const isBool = typeof (x.criteria[k] ?? v) === "boolean";
            const isRatio = /ratio|rate$/.test(k);
            return <tr key={k}><td className="l">{l}</td><td style={{ width: 150 }}>{edit ? (isBool ? <input type="checkbox" checked={!!v} onChange={(e) => setEdit({ ...edit, rates: { ...edit.rates, criteria: { ...criteria, [k]: e.target.checked } } })} />
              : <input value={v ?? ""} onChange={(e) => setEdit({ ...edit, rates: { ...edit.rates, criteria: { ...criteria, [k]: k === "indexation_from" ? e.target.value : e.target.value === "" ? null : Number(e.target.value) } } })} style={{ width: 110 }} />)
              : v == null ? <span className="muted">–</span> : isBool ? (v ? "Yes" : "No") : isRatio ? `${Math.round(Number(v) * 100)}%` : String(v)}</td></tr>;
          })}</tbody></table>
          {criteria.source && <div className="small-note" style={{ marginTop: 6 }}>Source: {criteria.source}</div>}
        </div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Water rates in this version</h2>
          <table className="kv-wrap"><tbody>{["domestic", "commercial", "school", "default"].filter((k) => x.water.blocks?.[k]).map((k) => [k, x.water.blocks[k]] as [string, any]).map(([k, bs]: any) => { let from = 0; return <tr key={k}><td className="l">{lower(k)}</td><td className="l small-note">{bs.map(([s, r]: any) => { const t = s == null ? `>${from}` : `${from + 1}–${from + Number(s)}`; from += Number(s ?? 0); return `${t}: ${r}`; }).join(" · ")}</td></tr>; })}
            {Object.entries(x.water.flat ?? {}).map(([k, v]: any) => <tr key={k}><td className="l">{lower(k)}</td><td className="l small-note">flat KES {v} / m³</td></tr>)}
            <tr><td className="l">sewer</td><td className="l small-note">{Math.round(Number(x.water.sewer_ratio) * 100)}% of water volume · sewer only KES {n0(x.water.sewer_per_house)} / house</td></tr>
            <tr><td className="l">sanitation levy</td><td className="l small-note">{Math.round(Number(x.water.sanitation_levy_rate) * 100)}% of the water bill</td></tr></tbody></table>
          <div className="small-note" style={{ marginTop: 6 }}>Blocks are KES per m³; change them on the <Link to="/config/tariffs">Tariffs</Link> screen (same version).</div></div>
      </div>

      <div className="toolbar">
        <div className="chips" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}><button className={`chip ${!group ? "on" : ""}`} onClick={() => setGroup("")}>All<b>{charges.length}</b></button>
          {groups.map(([g, l]) => <button key={g} className={`chip ${group === g ? "on" : ""}`} onClick={() => setGroup(g)}>{l}<b>{charges.filter((c) => c.group === g).length}</b></button>)}</div>
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Charge, code, bill type, class" /></label>
        <span className="spacer" />
        {edit && <button onClick={() => setRow({ i: -1, c: { code: "", name: "", group: group || "SERVICE", bill_type: "", basis: "FIXED", amount: "", unit: "each", classes: [], extras: [], active: true } })}><Icon name="plus" size={14} /> Add a charge</button>}
      </div>
      {byGroup.map(([g, l, cs]) => <div key={g} className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>{l}</b><span className="small-note">{cs.length}</span></div>
        <div className="tbl-wrap"><table className="kv-wrap"><thead><tr><th className="l">Code</th><th className="l">Charge</th><th className="l">Bill type</th><th>Amount (KES)</th><th className="l">Applies to</th><th className="l">Note</th></tr></thead>
          <tbody>{cs.map((c) => <tr key={c.code} className={edit ? "clickable" : ""} style={{ opacity: c.active === false ? 0.5 : 1 }} onClick={() => edit && setRow({ i: edit.rates.charges.findIndex((y: any) => y.code === c.code), c: { ...c } })}>
            <td className="l mono small-note nowrap">{c.code}</td><td className="l"><b>{c.name}</b>{(c.extras ?? []).map((e: string) => <div key={e} className="small-note">{x.extras[e]}</div>)}</td>
            <td className="l small-note">{c.bill_type_name ?? lower(c.bill_type)}{c.bill_type_missing && <span className="badge bad" style={{ marginLeft: 4 }}>missing</span>}</td>
            <td><b>{chargeAmount(c)}</b>{c.basis === "PER_UNIT" && <div className="small-note">× quantity</div>}</td>
            <td className="l small-note">{c.applies ?? describe(c, x.classes)}</td><td className="l small-note">{c.note ?? ""}</td></tr>)}</tbody></table></div></div>)}
      {!byGroup.length && <div className="card muted">{charges.length ? "No charge matches." : "This tariff version has no charges schedule. Pick the gazetted version above, or create a new version from it."}</div>}

      {row && <ChargeEditor row={row} meta={x} onClose={() => setRow(null)} onDelete={() => { setCharges((cs) => cs.filter((_, j) => j !== row.i)); setRow(null); }}
        onSave={(c) => { setCharges((cs) => row.i < 0 ? [...cs, c] : cs.map((y, j) => (j === row.i ? c : y))); setRow(null); }} />}
      {newVer && <Modal title="New tariff version" onClose={() => setNewVer(null)}>
        <p className="small-note">Starts as a draft copy of “{x.tariff.name}” (water rates, charges and criteria). Change what the new gazette notice or the indexation changes, then approve it on the Tariffs screen.</p>
        <div className="form-grid two">
          <label className="f">Name<input value={newVer.name} onChange={(e) => setNewVer({ ...newVer, name: e.target.value })} placeholder="e.g. Indexation July 2026" /></label>
          <label className="f">Effective from<input type="date" value={newVer.effective_from} onChange={(e) => setNewVer({ ...newVer, effective_from: e.target.value })} /></label>
          <label className="f" style={{ gridColumn: "1 / -1" }}>Reference (gazette notice / WASREB letter)<input value={newVer.reference} onChange={(e) => setNewVer({ ...newVer, reference: e.target.value })} /></label>
        </div>
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 12 }}><button className="secondary" onClick={() => setNewVer(null)}>Cancel</button>
          <button onClick={async () => { try { const r = await post("/tariffs", newVer); setNewVer(null); setTid(r.id); notify({ tone: "success", title: "Draft created", text: "Edit it below." }); } catch (e: any) { notify({ tone: "error", title: "Not created", text: e.message }); } }}>Create draft</button></div>
      </Modal>}
    </>
  );
}

function ChargeEditor({ row, meta, onClose, onSave, onDelete }: { row: any; meta: any; onClose: () => void; onSave: (c: any) => void; onDelete: () => void }) {
  const [c, setC] = useState<any>(row.c);
  const bt = useApi<any>("/cis/bill-types?full=true");
  const set = (k: string, v: any) => setC({ ...c, [k]: v });
  const num = (k: string, l: string) => <label className="f">{l}<input type="number" value={c[k] ?? ""} onChange={(e) => set(k, e.target.value === "" ? null : Number(e.target.value))} /></label>;
  const toggle = (k: string, v: string) => set(k, (c[k] ?? []).includes(v) ? c[k].filter((y: string) => y !== v) : [...(c[k] ?? []), v]);
  return (
    <Modal wide title={row.i < 0 ? "Add a charge" : `Charge ${c.code}`} onClose={onClose}>
      <div className="form-grid">
        <label className="f">Code<input value={c.code} onChange={(e) => set("code", e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"))} /></label>
        <label className="f" style={{ gridColumn: "span 2" }}>Name<input value={c.name} onChange={(e) => set("name", e.target.value)} /></label>
        <label className="f">Group<select value={c.group} onChange={(e) => set("group", e.target.value)}>{Object.entries(meta.groups).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label className="f">Bill type (invoiced as)<select value={c.bill_type} onChange={(e) => set("bill_type", e.target.value)}><option value="">Choose…</option>{(bt.data?.rows ?? []).filter((t: any) => !t.periodic).map((t: any) => <option key={t.code} value={t.code}>{t.name}</option>)}</select></label>
        <label className="f">Basis<select value={c.basis} onChange={(e) => set("basis", e.target.value)}>{Object.entries(meta.bases).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
        {c.basis === "PERCENT_OF_COST" ? num("percent", "Percent of the cost") : num("amount", "Amount (KES)")}
        <label className="f">Unit<input value={c.unit ?? ""} onChange={(e) => set("unit", e.target.value)} placeholder="each, m³, tanker, truck per month" /></label>
        <label className="f">Customer class<input value={c.customer_class ?? ""} onChange={(e) => set("customer_class", e.target.value || null)} placeholder="e.g. Hotel class A & B" /></label>
        {num("size_min", "Connection from (inches)")}{num("size_max", "Connection up to (inches)")}<span />
        {num("m3_min", "Monthly volume from (m³)")}{num("m3_max", "Monthly volume up to (m³)")}
        <label className="f">Informal settlements<select value={c.informal == null ? "" : String(c.informal)} onChange={(e) => set("informal", e.target.value === "" ? null : e.target.value === "true")}><option value="">Any</option><option value="true">Only informal</option><option value="false">Not informal</option></select></label>
        <div style={{ gridColumn: "1 / -1" }}><span className="small-note">Tariff classes (empty = all)</span><div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>{Object.entries(meta.classes).map(([k, v]: any) => <label key={k} className="check"><input type="checkbox" checked={(c.classes ?? []).includes(k)} onChange={() => toggle("classes", k)} /> {v}</label>)}</div></div>
        <div style={{ gridColumn: "1 / -1" }}><span className="small-note">Charged together with</span><div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>{Object.entries(meta.extras).map(([k, v]: any) => <label key={k} className="check"><input type="checkbox" checked={(c.extras ?? []).includes(k)} onChange={() => toggle("extras", k)} /> {v}</label>)}</div></div>
        <label className="check"><input type="checkbox" checked={!!c.non_customer} onChange={(e) => set("non_customer", e.target.checked)} /> Can be invoiced to a non-customer</label>
        <label className="check"><input type="checkbox" checked={c.active !== false} onChange={(e) => set("active", e.target.checked)} /> Active</label>
        <label className="f" style={{ gridColumn: "1 / -1" }}>Note<input value={c.note ?? ""} onChange={(e) => set("note", e.target.value || null)} /></label>
      </div>
      <div className="small-note" style={{ marginTop: 8 }}>Applies to: <b>{describe(c, meta.classes)}</b></div>
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>{row.i >= 0 && <button className="ghost" onClick={onDelete}>Remove</button>}<span style={{ flex: 1 }} />
        <button className="secondary" onClick={onClose}>Cancel</button><button disabled={!c.code || !c.name || !c.bill_type} onClick={() => onSave(c)}>Keep</button></div>
      <div className="small-note" style={{ marginTop: 6 }}>Changes are kept in the draft until you press “Save draft”.</div>
    </Modal>
  );
}

/** Settings → Bill types: what invoices are raised under, the cost centre (water / sewer / levy) and the tariff charges behind each. */
export function BillTypes() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>("/cis/bill-types?full=true");
  const [q, setQ] = useState("");
  const [cc, setCc] = useState("");
  const [dirty, setDirty] = useState<Record<string, any>>({});
  const [add, setAdd] = useState<any>(null);
  const ed = can("cis_invoices", "add");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const rows = d.data.rows.filter((r: any) => (!cc || (r.cost_centre ?? "OTHER") === cc) && (!q || `${r.code} ${r.name} ${r.gl_code ?? ""}`.toLowerCase().includes(q.toLowerCase())));
  const val = (r: any, k: string) => (dirty[r.code] && k in dirty[r.code] ? dirty[r.code][k] : r[k]);
  const set = (r: any, k: string, v: any) => setDirty({ ...dirty, [r.code]: { ...(dirty[r.code] ?? {}), [k]: v } });
  const save = async (r: any) => {
    try { await post("/cis/bill-types", { ...r, ...dirty[r.code] }); const n = { ...dirty }; delete n[r.code]; setDirty(n); d.reload(); notify({ tone: "success", title: `${r.name} saved` }); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  return (
    <>
      <div className="toolbar">
        <div className="seg">{[["", "All"], ...Object.entries(d.data.cost_centres)].map(([k, l]: any) => <button key={k} className={cc === k ? "on" : ""} onClick={() => setCc(k)}>{l}</button>)}</div>
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, code, GL" /></label>
        <span className="spacer" />{ed && <button onClick={() => setAdd({ name: "", code: "", cost_centre: "WATER", gl_code: "", default_amount: "", needs_reason: false })}><Icon name="plus" size={14} /> New bill type</button>}
      </div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="bt-table">
        <thead><tr><th className="l">Bill type</th><th className="l">Use</th><th className="l">Cost centre</th><th className="l">GL code</th><th>Default KES</th><th className="l">Tariff charges</th><th>Reason required</th><th>Used</th><th>Active</th><th></th></tr></thead>
        <tbody>{rows.map((r: any) => <tr key={r.code}>
          <td className="l"><input value={val(r, "name")} disabled={!ed} onChange={(e) => set(r, "name", e.target.value)} style={{ minWidth: 190 }} /><div className="small-note mono">{r.code}</div></td>
          <td className="l"><span className={`badge ${r.periodic ? "info" : ""}`}>{r.periodic ? "monthly bill" : "invoice"}</span></td>
          <td className="l"><select value={val(r, "cost_centre") ?? "OTHER"} disabled={!ed} onChange={(e) => set(r, "cost_centre", e.target.value)}>{Object.entries(d.data.cost_centres).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select>
</td>
          <td className="l"><input value={val(r, "gl_code") ?? ""} disabled={!ed} onChange={(e) => set(r, "gl_code", e.target.value)} style={{ width: 90 }} /></td>
          <td>{r.periodic ? <span className="small-note">tariff</span> : r.charges.length ? <span className="small-note">from the tariff</span> : <input type="number" value={val(r, "default_amount") ?? ""} disabled={!ed} onChange={(e) => set(r, "default_amount", e.target.value)} style={{ width: 100 }} />}</td>
          <td className="l small-note wrap">{r.charges.length ? r.charges.slice(0, 3).map((c: any) => <div key={c.code}>{c.name.replace(/^[^—]+— /, "")}: <b>{chargeAmount(c)}</b></div>) : "–"}{r.charges.length > 3 && <div>+ {r.charges.length - 3} more</div>}</td>
          <td>{!r.periodic && <input type="checkbox" disabled={!ed} checked={!!val(r, "needs_reason")} onChange={(e) => set(r, "needs_reason", e.target.checked)} />}</td>
          <td className="small-note" title={r.last_used ? `last ${r.last_used}` : ""}>{n0(r.used)}</td>
          <td>{!r.periodic && <input type="checkbox" disabled={!ed} checked={!!val(r, "active")} onChange={(e) => set(r, "active", e.target.checked)} />}</td>
          <td>{dirty[r.code] && <button className="small" onClick={() => save(r)}>Save</button>}</td></tr>)}</tbody></table></div></div>
      <p className="small-note">The gazette asks for separate water and sewer cost centres and a ring-fenced sanitation levy account: the cost centre and GL code carry that to reports and the ledger. A bill type with tariff charges takes its amount from the charge picked on the invoice; “reason required” makes the invoice line description compulsory.</p>
      {add && <Modal title="New bill type" onClose={() => setAdd(null)}>
        <div className="form-grid two">
          <label className="f">Name<input value={add.name} onChange={(e) => setAdd({ ...add, name: e.target.value })} /></label>
          <label className="f">Code (optional)<input value={add.code} onChange={(e) => setAdd({ ...add, code: e.target.value.toUpperCase() })} /></label>
          <label className="f">Cost centre<select value={add.cost_centre} onChange={(e) => setAdd({ ...add, cost_centre: e.target.value })}>{Object.entries(d.data.cost_centres).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label className="f">GL code<input value={add.gl_code} onChange={(e) => setAdd({ ...add, gl_code: e.target.value })} /></label>
          <label className="f">Default amount (KES)<input type="number" value={add.default_amount} onChange={(e) => setAdd({ ...add, default_amount: e.target.value })} /></label>
          <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={add.needs_reason} onChange={(e) => setAdd({ ...add, needs_reason: e.target.checked })} /> Reason required on the invoice</label>
        </div>
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 12 }}><button className="secondary" onClick={() => setAdd(null)}>Cancel</button>
          <button disabled={!add.name.trim()} onClick={async () => { try { await post("/cis/bill-types", { ...add, active: true }); setAdd(null); d.reload(); notify({ tone: "success", title: "Bill type added" }); } catch (e: any) { notify({ tone: "error", title: "Not added", text: e.message }); } }}>Add</button></div>
      </Modal>}
    </>
  );
}

