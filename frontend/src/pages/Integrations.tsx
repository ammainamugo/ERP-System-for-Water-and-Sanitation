/** v4.21: the integration hub (connectors, secrets, queues, callbacks, alerts, jobs) and KRA eTIMS (signing, item map,
 * reconciliation, KRA checks, certification). */
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { del, get, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const MODE_TONE: Record<string, string> = { LIVE: "ok", SANDBOX: "note", SIMULATOR: "warn", OFF: "" };
const GROUPS: [string, string][] = [["PAYMENTS", "Payments"], ["MESSAGING", "Messaging"], ["TAX", "KRA"], ["BANKS", "Banks"], ["METERS", "Meters"], ["FLEET", "Fleet"]];
const pct = (a: number, b: number) => (b ? `${Math.round((a * 100) / b)}%` : "—");
const J = ({ v }: { v: any }) => <pre className="json">{JSON.stringify(v, null, 2)}</pre>;

export default function Integrations() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  return <>
    <PageHeader title="Integrations" sub="Every outside system enters and leaves through here: M-Pesa, SMS, KRA, banks and meters. Outages delay work, never lose it: messages queue and drain in order, callbacks are stored before they are processed, and secrets are kept encrypted and never shown." />
    <Tabs tabs={[["overview", "Connectors"], ["outbox", "Outgoing queue"], ["inbound", "Callbacks received"], ["log", "Changes"]]} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "overview" && <Overview />}
    {tab === "outbox" && <Outbox />}
    {tab === "inbound" && <Inbound />}
    {tab === "log" && <HubLog />}
  </>;
}

// ------------------------------------------------------------------ connectors
function Overview() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any>("/hub");
  const [open, setOpen] = useState<string | null>(null);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const h = d.data;
  const resolve = async (id: number) => { try { await post(`/hub/alerts/${id}/resolve`, {}); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const run = async (k: string) => { try { const r = await post(`/hub/jobs/${k}/run`, {}); notify({ tone: r.ok ? "success" : "error", title: r.ok ? "Done" : "Failed", text: JSON.stringify(r.result).slice(0, 200) }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not run", text: e.message }); } };
  return <>
    {!h.vault && <div className="card warn"><b>The secrets vault is locked.</b> Secrets can only come from the server's .env until HUB_MASTER_KEY is set there.
      {can("integrations", "approve") && <button className="secondary small" style={{ marginLeft: 8 }} onClick={async () => {
        try { const r = await get<any>("/hub/master-key"); window.prompt("Put this line in the server's .env, restart, and keep a copy in the safe:", `HUB_MASTER_KEY=${r.HUB_MASTER_KEY}`); } catch (e: any) { notify({ tone: "error", title: "Not made", text: e.message }); }
      }}>Make a master key</button>}</div>}
    {h.alerts.length > 0 && <div className="card" style={{ padding: 0, marginBottom: 12 }}><div className="drill-bar"><b>Alerts</b></div><table><tbody>
      {h.alerts.map((a: any) => <tr key={a.id}><td className="l" style={{ width: 90 }}><span className={`badge ${a.severity === "CRITICAL" ? "bad" : "warn"}`}>{a.severity.toLowerCase()}</span></td>
        <td className="l">{a.message}<div className="small-note">{a.connector} · {a.count}× · since {dateTime(a.first_at)}, last {dateTime(a.last_at)}</div></td>
        <td>{can("integrations", "edit") && <button className="ghost small" onClick={() => resolve(a.id)}>Resolve</button>}</td></tr>)}</tbody></table></div>}
    {GROUPS.map(([g, label]) => {
      const cs = h.connectors.filter((c: any) => c.group === g);
      if (!cs.length) return null;
      return <div key={g} style={{ marginBottom: 14 }}><h3 style={{ margin: "6px 0" }}>{label}</h3>
        <div className="conn-grid">{cs.map((c: any) => {
          const brk = c.breaker?.state ?? "CLOSED";
          const tone = !c.enabled ? "off" : brk === "OPEN" ? "bad" : c.calls_24h && c.ok_24h < c.calls_24h ? "warn" : "ok";
          return <div key={c.key} className={`card conn ${tone} click`} onClick={() => setOpen(c.key)}>
            <div className="conn-head"><span className={`dot ${tone}`} /><b>{c.label}</b></div>
            <div className="filter-row" style={{ gap: 6 }}><span className={`badge ${MODE_TONE[c.mode]}`}>{c.mode.toLowerCase()}</span>
              {brk !== "CLOSED" && <span className="badge bad">{brk === "OPEN" ? "paused" : "probing"}</span>}
              {Object.values(c.secrets).some((s: any) => !s.set) && c.mode !== "SIMULATOR" && c.enabled && <span className="badge warn">secret missing</span>}</div>
            <div className="small-note">{c.direction === "IN" ? `${n0(c.inbound?.n ?? 0)} received · ${n0(c.inbound?.duplicates ?? 0)} duplicates · ${n0(c.inbound?.rejected ?? 0)} refused`
              : `${n0(c.calls_24h)} calls · ${pct(c.ok_24h, c.calls_24h)} ok${c.p95_ms ? ` · p95 ${Math.round(c.p95_ms)} ms` : ""}`} (24 h)</div>
            {(c.queue?.waiting || c.queue?.dead) ? <div className="small-note">{n0(c.queue.waiting ?? 0)} waiting{c.queue.dead ? ` · ${c.queue.dead} dead` : ""}</div> : null}
            <div className="small-note">{c.last_ok ? `last ok ${dateTime(c.last_ok)}` : ""}{c.last_fail ? ` · last failure ${dateTime(c.last_fail)}` : ""}</div>
          </div>;
        })}</div></div>;
    })}
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Jobs</b><span className="small-note" style={{ marginLeft: 8 }}>daily reconciliations and watchdogs</span></div><table><tbody>
      {h.jobs.map((j: any) => <tr key={j.key}><td className="l">{j.label}<div className="small-note">every {j.every >= 3600 ? `${j.every / 3600} h` : `${j.every / 60} min`}</div></td>
        <td className="l small-note">{j.last_run ? <>{dateTime(j.last_run)} · <span className={`badge ${j.last_ok ? "ok" : "bad"}`}>{j.last_ok ? "ok" : "failed"}</span> {JSON.stringify(j.last_result ?? {}).slice(0, 120)}</> : "not run yet"}</td>
        <td>{can("integrations", "edit") && <button className="ghost small" onClick={() => run(j.key)}>Run now</button>}</td></tr>)}</tbody></table></div>
    {open && <ConnectorEdit c={h.connectors.find((x: any) => x.key === open)} vault={h.vault} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function ConnectorEdit({ c, vault, onClose }: { c: any; vault: boolean; onClose: () => void }) {
  const { can } = useAuth();
  const notify = useNotify();
  const [f, setF] = useState({ enabled: c.enabled, mode: c.mode, priority: c.priority, settings: { ...c.settings } });
  const [sec, setSec] = useState<Record<string, string>>({});
  const [test, setTest] = useState<any | null>(null);
  const save = async () => { try { await put(`/hub/connectors/${c.key}`, f); notify({ tone: "success", title: "Saved" }); onClose(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  const setSecret = async (n: string) => { try { await put(`/hub/secrets/${n}`, { value: sec[n] }); setSec({ ...sec, [n]: "" }); notify({ tone: "success", title: `${n} kept`, text: "Encrypted in the vault" }); } catch (e: any) { notify({ tone: "error", title: "Not kept", text: e.message }); } };
  const clearSecret = async (n: string) => { if (!window.confirm(`Remove ${n} from the vault?`)) return; try { await del(`/hub/secrets/${n}`); notify({ tone: "success", title: "Removed" }); } catch (e: any) { notify({ tone: "error", title: "Not removed", text: e.message }); } };
  const runTest = async () => { setTest({ busy: true }); try { setTest(await post(`/hub/connectors/${c.key}/test`, {})); } catch (e: any) { setTest({ ok: false, error: e.message }); } };
  const ed = can("integrations", "edit");
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{c.label}</h2><div className="small-note">{c.note}</div></div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
    <div className="grid g2" style={{ marginTop: 10, alignItems: "start" }}>
      <div>
        <div className="filter-row">
          <label className="f">Mode<select value={f.mode} disabled={!ed} onChange={(e) => setF({ ...f, mode: e.target.value, enabled: e.target.value !== "OFF" })}>
            <option value="OFF">Off</option><option value="SIMULATOR">Simulator (tests, demos — never production)</option><option value="SANDBOX">Sandbox</option><option value="LIVE">Live</option></select></label>
          {c.direction !== "IN" && <label className="f">Priority<input type="number" value={f.priority} disabled={!ed} style={{ width: 80 }} onChange={(e) => setF({ ...f, priority: Number(e.target.value) })} /></label>}
        </div>
        {Object.entries(c.settings_labels).map(([k, label]: any) => <label key={k} className="f">{label}
          {typeof f.settings[k] === "boolean" || /true \/ false/.test(label)
            ? <select value={String(!!f.settings[k])} disabled={!ed} onChange={(e) => setF({ ...f, settings: { ...f.settings, [k]: e.target.value === "true" } })}><option value="false">no</option><option value="true">yes</option></select>
            : <input value={f.settings[k] ?? ""} disabled={!ed} onChange={(e) => setF({ ...f, settings: { ...f.settings, [k]: e.target.value } })} />}</label>)}
        {ed && <div className="filter-row" style={{ marginTop: 10 }}><button onClick={save}>Save</button>
          {c.direction !== "IN" && <button className="secondary" onClick={runTest} disabled={!c.enabled}>{c.job === "etims" ? "Initialise device / test" : "Send a test"}</button>}</div>}
        {test && !test.busy && <div className={`card ${test.ok ? "info" : "warn"}`} style={{ marginTop: 8 }}>{test.ok ? "Answered:" : "Failed:"}<J v={test.result ?? test.error ?? test.note} /></div>}
      </div>
      <div>
        <h3 style={{ marginTop: 0 }}>Secrets</h3>
        {Object.keys(c.secrets).length === 0 && <p className="muted">None.</p>}
        {Object.entries(c.secrets).map(([n, s]: any) => <div key={n} className="secret">
          <div><b className="mono">{n}</b> {s.set ? <span className="badge ok">set · {s.source}{s.hint ? ` · ${s.hint}` : ""}</span> : <span className="badge warn">not set</span>}
            {s.updated_by && <div className="small-note">{s.updated_by}, {dateTime(s.updated_at)}</div>}</div>
          {can("integrations", "approve") && vault && <div className="filter-row">
            <input type="password" autoComplete="new-password" placeholder="new value" value={sec[n] ?? ""} onChange={(e) => setSec({ ...sec, [n]: e.target.value })} />
            <button className="secondary small" disabled={!sec[n]} onClick={() => setSecret(n)}>Keep</button>
            {s.source === "vault" && <button className="ghost small" onClick={() => clearSecret(n)}>Remove</button>}</div>}
        </div>)}
        <p className="small-note">Values are encrypted with the server's master key, never shown again, and masked in every log.</p>
      </div>
    </div>
  </div></div>;
}

// ------------------------------------------------------------------ queues and callbacks
function Outbox() {
  const { can } = useAuth();
  const notify = useNotify();
  const [f, setF] = useState({ job: "", status: "" });
  const d = useApi<any[]>(`/hub/outbox?job=${f.job}&status=${f.status}`, [f.job, f.status]);
  const act = async (path: string, body: object) => { try { await post(path, body); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Job<select value={f.job} onChange={(e) => setF({ ...f, job: e.target.value })}><option value="">all</option><option value="etims">eTIMS</option></select></label>
      <label className="f">Status<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">any</option>
        {["QUEUED", "RETRYING", "SENT", "DEAD", "CANCELLED"].map((s) => <option key={s} value={s}>{s.toLowerCase()}</option>)}</select></label>
      <span className="spacer" />{can("integrations", "edit") && <button className="secondary" onClick={() => act("/hub/outbox/run", {})}>Send what is due now</button>}
    </div></div>
    <p className="small-note">SMS messages have their own outbox (Customer care → Communications hub); they go out through the providers here.</p>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">#</th><th className="l">Job</th><th className="l">For</th><th className="l">Status</th><th>Tries</th><th className="l">Provider</th><th className="l">Last error</th><th className="l">Queued</th><th /></tr></thead>
      <tbody>{(d.data ?? []).map((r) => <tr key={r.id}><td className="l">{r.id}</td><td className="l">{r.connector} · {r.operation.toLowerCase()}</td><td className="l">{r.ref_kind} {r.ref}</td>
        <td className="l"><span className={`badge ${r.status === "SENT" ? "ok" : r.status === "DEAD" ? "bad" : r.status === "CANCELLED" ? "" : "warn"}`}>{r.status.toLowerCase()}</span></td>
        <td>{r.attempts}</td><td className="l">{r.provider ?? ""}</td><td className="l small-note" style={{ maxWidth: 360, whiteSpace: "normal" }}>{r.last_error ?? ""}</td>
        <td className="l small-note">{dateTime(r.created_at)}</td>
        <td style={{ whiteSpace: "nowrap" }}>{can("integrations", "approve") && ["DEAD", "RETRYING", "CANCELLED"].includes(r.status) && <button className="ghost small" onClick={() => act(`/hub/outbox/${r.id}/retry`, {})}>Send again</button>}
          {can("integrations", "approve") && ["QUEUED", "RETRYING"].includes(r.status) && <button className="ghost small" onClick={() => { const why = window.prompt("Why cancel it?"); if (why) act(`/hub/outbox/${r.id}/cancel`, { why }); }}>Cancel</button>}</td></tr>)}</tbody>
    </table></div></div>
  </>;
}

function Inbound() {
  const { can } = useAuth();
  const notify = useNotify();
  const [f, setF] = useState({ connector: "", status: "", q: "" });
  const d = useApi<any[]>(`/hub/inbound?connector=${f.connector}&status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.connector, f.status, f.q]);
  const [open, setOpen] = useState<any | null>(null);
  const show = async (id: number) => setOpen(await get(`/hub/inbound/${id}`));
  const replay = async (id: number) => { try { const r = await post(`/hub/inbound/${id}/replay`, {}); notify({ tone: "success", title: "Replayed", text: JSON.stringify(r.result).slice(0, 160) }); d.reload(); show(id); } catch (e: any) { notify({ tone: "error", title: "Not replayed", text: e.message }); } };
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">From<select value={f.connector} onChange={(e) => setF({ ...f, connector: e.target.value })}><option value="">all</option>
        <option value="mpesa_c2b">M-Pesa paybill</option><option value="mpesa_stk">M-Pesa prompts</option></select></label>
      <label className="f">Status<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">any</option>
        {["PROCESSED", "DUPLICATE", "FAILED", "REJECTED", "RECEIVED"].map((s) => <option key={s} value={s}>{s.toLowerCase()}</option>)}</select></label>
      <label className="f" style={{ flex: 1 }}>Search<input value={f.q} placeholder="transaction id, account, phone…" onChange={(e) => setF({ ...f, q: e.target.value })} /></label>
    </div></div>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Received</th><th className="l">From</th><th className="l">Reference</th><th className="l">Status</th><th className="l">Address</th><th className="l">Result</th></tr></thead>
      <tbody>{(d.data ?? []).map((r) => <tr key={r.id} className="click" onClick={() => show(r.id)}><td className="l small-note">{dateTime(r.received_at)}</td><td className="l">{r.connector}</td>
        <td className="l mono">{r.external_ref}</td><td className="l"><span className={`badge ${r.status === "PROCESSED" ? "ok" : r.status === "DUPLICATE" ? "note" : r.status === "RECEIVED" ? "" : "bad"}`}>{r.status.toLowerCase()}</span>
          {r.duplicate_of && <span className="small-note"> of #{r.duplicate_of}</span>}</td>
        <td className="l small-note">{r.ip}</td><td className="l small-note" style={{ maxWidth: 380, whiteSpace: "normal" }}>{r.error ?? JSON.stringify(r.result ?? "").slice(0, 120)}</td></tr>)}</tbody>
    </table></div></div>
    {open && <div className="modal-back" onClick={() => setOpen(null)}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
      <div className="modal-head"><h2 style={{ margin: 0, flex: 1 }}>#{open.id} · {open.connector} · {open.external_ref}</h2>
        {can("integrations", "approve") && !["DUPLICATE", "REJECTED"].includes(open.status) && <button className="secondary small" onClick={() => replay(open.id)}>Replay</button>}
        <button className="ghost" onClick={() => setOpen(null)} aria-label="Close"><Icon name="x" size={18} /></button></div>
      <p className="small-note">Status {open.status.toLowerCase()} · from {open.ip} · {dateTime(open.received_at)}{open.processed_at ? ` · processed ${dateTime(open.processed_at)}` : ""}
        {open.replayed_by ? ` · replayed by ${open.replayed_by}, ${dateTime(open.replayed_at)}` : ""}{open.duplicates?.length ? ` · received ${open.duplicates.length} more time(s)` : ""}</p>
      <div className="grid g2"><div><b>As received (secrets masked)</b><J v={open.body} /></div><div><b>Result</b><J v={open.result ?? open.error} /></div></div>
    </div></div>}
  </>;
}

function HubLog() {
  const d = useApi<any[]>("/hub/log");
  return <div className="card" style={{ padding: 0 }}><table><tbody>{(d.data ?? []).map((r) => <tr key={r.id}><td className="l small-note" style={{ width: 150 }}>{dateTime(r.at)}</td>
    <td className="l"><b>{r.by_user}</b> {r.action.toLowerCase().replace(/_/g, " ")} {r.connector ?? ""}</td><td className="l small-note">{JSON.stringify(r.detail ?? "").slice(0, 200)}</td></tr>)}</tbody></table></div>;
}

// ================================================================== KRA eTIMS
export function Etims() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "queue";
  const o = useApi<any>("/etims", [tab]);
  return <>
    <PageHeader title="KRA eTIMS" sub="Every bill, debit note, credit note and cancellation is signed by KRA before it reaches the customer (bill runs through the VSCU, counter invoices through the OSCU, each the other's fallback). Nothing is sent unsigned; nothing is lost when KRA is down." />
    {o.data && <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Signed this month" value={n0(o.data.month.signed)} hint={`sales KES ${n0(o.data.month.sales)} · credit notes KES ${n0(o.data.month.credits)}`} />
      <Stat label="Waiting" value={n0((o.data.by_status.QUEUED?.n ?? 0) + (o.data.by_status.HELD?.n ?? 0))} tone={o.data.unsigned_over_1h ? "bad" : undefined}
        hint={`${n0(o.data.by_status.HELD?.n ?? 0)} held · ${o.data.unsigned_over_1h} over an hour`} />
      <Stat label="Refused by KRA" value={n0(o.data.by_status.FAILED?.n ?? 0)} tone={o.data.by_status.FAILED?.n ? "bad" : "ok"} />
      <Stat label="Item map" value={`${o.data.items.approved} of ${o.data.items.n}`} tone={o.data.items.draft ? "warn" : "ok"} hint={`${o.data.items.draft} waiting for the tax adviser`} />
    </div>}
    {o.data && !o.data.enabled && <div className="card warn">eTIMS is off. Switch on the VSCU (and the OSCU as fallback) under Admin → Integrations, initialise the device, and set the go-live date: nothing dated before it is ever sent.</div>}
    {o.data?.enabled && !o.data.start_date && <div className="card warn">eTIMS is on in {o.data.mode.toLowerCase()} mode but has no go-live date: set it on the connector before anything is signed.</div>}
    {o.data?.enabled && o.data.mode === "SIMULATOR" && <div className="card warn">Simulator mode: signatures are made up and nothing reaches KRA. Switch to sandbox for certification and to live for go-live.</div>}
    <Tabs tabs={[["queue", "Signing"], ["items", "Item map"], ["recon", "iTax reconciliation"], ["purchases", "Purchases at KRA"], ["kra", "PIN & TCC checks"], ["cert", "Certification"]]}
      value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "queue" && <Queue holds={o.data?.holds ?? []} onChange={o.reload} />}
    {tab === "items" && <Items />}
    {tab === "recon" && <Recon />}
    {tab === "purchases" && <Purchases />}
    {tab === "kra" && <KraChecks />}
    {tab === "cert" && <Certification />}
  </>;
}

const DOC_TONE: Record<string, string> = { SIGNED: "ok", QUEUED: "note", HELD: "warn", FAILED: "bad", EXCLUDED: "" };

function Queue({ holds, onChange }: { holds: any[]; onChange: () => void }) {
  const notify = useNotify();
  const [f, setF] = useState({ status: "", q: "" });
  const d = useApi<any[]>(`/etims/docs?status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.status, f.q]);
  const [open, setOpen] = useState<number | null>(null);
  const sync = async () => { try { const r = await post("/etims/sync", {}); notify({ tone: "success", title: "Done", text: JSON.stringify(r.sync).slice(0, 200) }); d.reload(); onChange(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  return <>
    {holds.length > 0 && <div className="card warn"><b>Held:</b> {holds.map((h) => `${h.n} — ${h.hold_reason}`).join("; ")}</div>}
    <div className="card filters"><div className="filter-row">
      <label className="f">Status<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">any</option>
        {Object.keys(DOC_TONE).map((s) => <option key={s} value={s}>{s.toLowerCase()}</option>)}</select></label>
      <label className="f" style={{ flex: 1 }}>Search<input value={f.q} placeholder="invoice / note number, account, KRA invoice no." onChange={(e) => setF({ ...f, q: e.target.value })} /></label>
      <button className="secondary" style={{ alignSelf: "end" }} onClick={sync}>Pick up new bills and sign</button>
    </div></div>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Document</th><th className="l">Kind</th><th className="l">Date</th><th className="l">Customer</th><th>Amount</th><th className="l">Status</th><th className="l">KRA</th></tr></thead>
      <tbody>{(d.data ?? []).map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.id)}>
        <td className="l"><b>{r.source_ref}</b><div className="small-note">{r.source.replace("CIS_", "").toLowerCase()} · {r.channel}</div></td>
        <td className="l">{r.kind === "CREDIT_NOTE" ? "credit note" : "sale"}</td><td className="l">{r.doc_date}</td><td className="l">{r.cust_name}<div className="small-note">{r.acc_no}</div></td>
        <td>{n2(r.total)}</td><td className="l"><span className={`badge ${DOC_TONE[r.status]}`}>{r.status.toLowerCase()}</span>
          {(r.hold_reason || r.last_error) && <div className="small-note" style={{ maxWidth: 260, whiteSpace: "normal" }}>{r.hold_reason || r.last_error}</div>}</td>
        <td className="l small-note">{r.rcpt_no ? <>CU inv. {r.rcpt_no} · our no. {r.inv_no}<br />{r.signed_via} · {dateTime(r.signed_at)}</> : r.inv_no ? `our no. ${r.inv_no}` : ""}</td></tr>)}</tbody>
    </table></div></div>
    {open !== null && <DocView id={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function DocView({ id, onClose }: { id: number; onClose: () => void }) {
  const notify = useNotify();
  const d = useApi<any>(`/etims/docs/${id}`, [id]);
  const resend = async () => { try { const r = await post(`/etims/docs/${id}/resend`, {}); notify({ tone: "success", title: r.result }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const x = d.data;
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    {!x ? <Loading /> : <>
      <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{x.source_ref} <span className={`badge ${DOC_TONE[x.status]}`}>{x.status.toLowerCase()}</span></h2>
        <div className="small-note">{x.kind === "CREDIT_NOTE" ? "Credit note" : "Sale"} · {x.channel} · {x.doc_date} · KES {n2(x.total)} · {x.attempts} attempt(s)
          {x.original && ` · against ${x.original.source_ref} (KRA no. ${x.original.inv_no ?? "—"})`}</div></div>
        {["FAILED", "HELD"].includes(x.status) && <button className="secondary small" onClick={resend}>Check and send again</button>}
        {x.qr && <a className="btn secondary small" href={x.qr} target="_blank" rel="noreferrer">Verify at KRA</a>}
        <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
      {(x.hold_reason || x.last_error) && <div className="card warn">{x.hold_reason || x.last_error}</div>}
      {x.status === "SIGNED" && <table className="kv"><tbody>
        <tr><td>Control unit</td><td>{x.sdc_id} · MRC {x.mrc_no}</td></tr><tr><td>CU invoice no.</td><td>{x.rcpt_no} (total {x.tot_rcpt_no})</td></tr>
        <tr><td>Our invoice no. at KRA</td><td>{x.inv_no}</td></tr><tr><td>Internal data</td><td className="mono">{x.intrl_data}</td></tr>
        <tr><td>Signature</td><td className="mono">{x.rcpt_sign}</td></tr><tr><td>Signed</td><td>{dateTime(x.signed_at)} via {x.signed_via}</td></tr></tbody></table>}
      {x.credit_notes?.length > 0 && <p className="small-note">Credit notes against it: {x.credit_notes.map((c: any) => `${c.source_ref} (${c.status.toLowerCase()}, KES ${n2(c.total)})`).join(", ")}</p>}
      <div className="grid g2"><div><b>Sent to KRA</b><J v={x.request ?? x.lines} /></div><div><b>KRA's answer</b><J v={x.response} /></div></div>
    </>}
  </div></div>;
}

const TAX: Record<string, string> = { A: "A · exempt", B: "B · 16%", C: "C · zero-rated", D: "D · non-VAT", E: "E · 8%" };

function Items() {
  const { can, me } = useAuth();
  const notify = useNotify();
  const d = useApi<any>("/etims/items");
  const [edit, setEdit] = useState<any | null>(null);
  if (!d.data) return <Loading />;
  const save = async () => { try { await put(`/etims/items/${encodeURIComponent(edit.item_key)}`, edit); notify({ tone: "success", title: "Proposed", text: "Another person (the tax adviser) approves it." }); setEdit(null); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  const approve = async (k: string) => { try { const r = await post(`/etims/items/${encodeURIComponent(k)}/approve`, {}); notify({ tone: "success", title: r.message ?? "Approved", text: "Bills held for it are released." }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not approved", text: e.message }); } };
  return <>
    <div className="card info">Each thing we sell needs KRA's item code, class and tax type before a bill with it can be signed. One person proposes, the tax adviser
      approves; until then, bills with that item wait (they are not sent). Water and sewerage services are proposed as exempt (A): the tax adviser confirms. Rates are dated:
      {d.data.rates.map((r: any) => ` ${r.tax_ty_cd} ${r.rate}% from ${r.valid_from}`).join(";")}.</div>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Item</th><th className="l">Treatment</th><th className="l">KRA class</th><th className="l">Tax</th><th className="l">KRA item code</th><th className="l">Status</th><th /></tr></thead>
      <tbody>{d.data.items.map((it: any) => <tr key={it.item_key}>
        <td className="l"><b>{it.description}</b><div className="small-note">{it.item_key}{it.note ? ` · ${it.note}` : ""}</div></td>
        <td className="l">{it.treatment === "EXCLUDED" ? <span className="badge">not a supply</span> : "supply"}</td><td className="l">{it.item_cls_cd}</td><td className="l">{TAX[it.tax_ty_cd] ?? "—"}</td>
        <td className="l mono">{it.item_cd ?? "—"}{it.registered && <span className="badge ok" style={{ marginLeft: 4 }}>at KRA</span>}</td>
        <td className="l"><span className={`badge ${it.status === "APPROVED" ? "ok" : "warn"}`}>{it.status.toLowerCase()}</span><div className="small-note">
          {it.status === "APPROVED" ? `${it.approved_by}, ${dateTime(it.approved_at)}` : `proposed by ${it.proposed_by}`}</div></td>
        <td style={{ whiteSpace: "nowrap" }}>{can("tax", "edit") && <button className="ghost small" onClick={() => setEdit({ ...it })}>Edit</button>}
          {it.status === "DRAFT" && can("tax", "approve") && it.proposed_by?.toLowerCase() !== me?.username?.toLowerCase() && <button className="small" onClick={() => approve(it.item_key)}>Approve</button>}</td></tr>)}</tbody>
    </table></div></div>
    {edit && <div className="modal-back" onClick={() => setEdit(null)}><div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" style={{ maxWidth: 620 }}>
      <div className="modal-head"><h2 style={{ margin: 0, flex: 1 }}>{edit.item_key}</h2></div>
      <label className="f">Description<input value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></label>
      <div className="grid g2">
        <label className="f">Treatment<select value={edit.treatment} onChange={(e) => setEdit({ ...edit, treatment: e.target.value })}><option value="SUPPLY">a supply (signed)</option><option value="EXCLUDED">not a supply (e.g. a refundable deposit)</option></select></label>
        {edit.treatment === "SUPPLY" && <label className="f">Tax type<select value={edit.tax_ty_cd ?? ""} onChange={(e) => setEdit({ ...edit, tax_ty_cd: e.target.value })}><option value="" />
          {Object.entries(TAX).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>}
        {edit.treatment === "SUPPLY" && <label className="f">KRA item class<input list="cls" value={edit.item_cls_cd ?? ""} onChange={(e) => setEdit({ ...edit, item_cls_cd: e.target.value })} />
          <datalist id="cls">{d.data.classes.map((c: any) => <option key={c.cd} value={c.cd}>{c.name}</option>)}</datalist></label>}
        {edit.treatment === "SUPPLY" && <label className="f">KRA item code (blank = made on approval)<input value={edit.item_cd ?? ""} onChange={(e) => setEdit({ ...edit, item_cd: e.target.value })} /></label>}
      </div>
      <label className="f">Note for the tax adviser<input value={edit.note ?? ""} onChange={(e) => setEdit({ ...edit, note: e.target.value })} /></label>
      <div className="modal-actions"><button className="secondary" onClick={() => setEdit(null)}>Cancel</button><button onClick={save}>Propose</button></div>
    </div></div>}
  </>;
}

function Recon() {
  const notify = useNotify();
  const hist = useApi<any[]>("/etims/reconciliations");
  const [period, setPeriod] = useState(new Date().toISOString().slice(0, 7));
  const [r, setR] = useState<any | null>(null);
  const up = async (f: File) => { const fd = new FormData(); fd.append("file", f); fd.append("period", period);
    try { setR(await post("/etims/reconcile", fd)); hist.reload(); } catch (e: any) { notify({ tone: "error", title: "Not read", text: e.message }); } };
  const show = r ?? null;
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Month<input type="month" value={period} onChange={(e) => setPeriod(e.target.value)} /></label>
      <label className="drop" style={{ flex: 1, marginBottom: 0 }}>Drop the eTIMS sales schedule downloaded from iTax (CSV or Excel), or click
        <input type="file" accept=".csv,.xlsx" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) up(f); }} /></label>
    </div></div>
    {show && <>
      <div className="grid g4" style={{ margin: "12px 0" }}>
        <Stat label="Matched" value={n0(show.matched)} tone="ok" />
        <Stat label="Signed here, not in iTax" value={n0(show.only_ours_count ?? show.only_ours.length)} tone={show.only_ours.length ? "warn" : "ok"} />
        <Stat label="In iTax, not here" value={n0(show.only_itax_count ?? show.only_itax.length)} tone={show.only_itax.length ? "bad" : "ok"} />
        <Stat label="Amounts differ" value={n0(show.differ_count ?? show.differ.length)} tone={show.differ.length ? "bad" : "ok"} hint={`ours KES ${n0(show.ours_total)} · iTax KES ${n0(show.itax_total)}`} />
      </div>
      <div className="grid g2" style={{ alignItems: "start" }}>
        <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Amounts differ</b></div><table><tbody>{show.differ.map((x: any) => <tr key={x.inv_no}><td className="l">{x.inv_no}<div className="small-note">{x.ref}</div></td><td>{n2(x.ours)}</td><td>{n2(x.itax)}</td></tr>)}</tbody></table></div>
        <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>In iTax, not here</b></div><table><tbody>{show.only_itax.map((x: any) => <tr key={x.inv_no}><td className="l">{x.inv_no}</td><td>{n2(x.amount)}</td></tr>)}</tbody></table></div>
      </div>
    </>}
    <h3>Earlier reconciliations</h3>
    <table><tbody>{(hist.data ?? []).map((h) => <tr key={h.id} className="click" onClick={() => setR(h.result)}><td className="l">{h.period.slice(0, 7)}</td><td className="l">{h.filename}</td>
      <td className="l small-note">{h.uploaded_by}, {dateTime(h.uploaded_at)}</td><td>{h.result.matched} matched · {(h.result.only_ours_count ?? h.result.only_ours.length) + (h.result.only_itax_count ?? h.result.only_itax.length) + (h.result.differ_count ?? h.result.differ.length)} to look at</td></tr>)}</tbody></table>
  </>;
}

function Purchases() {
  const notify = useNotify();
  const [q, setQ] = useState("");
  const d = useApi<any[]>(`/etims/purchases?q=${encodeURIComponent(q)}`, [q]);
  const sync = async () => { try { const r = await post("/etims/purchases/sync", {}); notify({ tone: "success", title: "Fetched", text: JSON.stringify(r) }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not fetched", text: e.message }); } };
  return <>
    <div className="card info">The invoices our suppliers signed to us at KRA. Payables checks every supplier invoice against this list before it can be paid (module 7).</div>
    <div className="card filters"><div className="filter-row"><label className="f" style={{ flex: 1 }}>Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="supplier PIN, name or invoice number" /></label>
      <button className="secondary" style={{ alignSelf: "end" }} onClick={sync}>Fetch from KRA</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Supplier</th><th className="l">Invoice</th><th className="l">Date</th><th>Taxable</th><th>VAT</th><th>Total</th><th className="l">Claimed by</th></tr></thead>
      <tbody>{(d.data ?? []).map((p) => <tr key={p.id}><td className="l">{p.supplier_name}<div className="small-note">{p.supplier_pin}</div></td><td className="l">{p.inv_no}<div className="small-note">{p.sdc_id}</div></td>
        <td className="l">{p.doc_date}</td><td>{n2(p.taxable)}</td><td>{n2(p.tax)}</td><td>{n2(p.total)}</td><td className="l">{p.used_by ?? "—"}</td></tr>)}</tbody></table></div>
  </>;
}

function KraChecks() {
  const notify = useNotify();
  const d = useApi<any[]>("/etims/kra/checks");
  const [f, setF] = useState({ kind: "PIN", pin: "", tcc: "" });
  const [r, setR] = useState<any | null>(null);
  const run = async () => { try { setR(await post("/etims/kra/check", f)); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not checked", text: e.message }); } };
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card">
      <h3 style={{ marginTop: 0 }}>Check with KRA (GavaConnect)</h3>
      <div className="filter-row">
        <label className="f">Check<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="PIN">PIN</option><option value="TCC">Tax compliance certificate</option></select></label>
        <label className="f">KRA PIN<input value={f.pin} placeholder="P051234567X" onChange={(e) => setF({ ...f, pin: e.target.value.toUpperCase() })} /></label>
        {f.kind === "TCC" && <label className="f">TCC number<input value={f.tcc} onChange={(e) => setF({ ...f, tcc: e.target.value.toUpperCase() })} /></label>}
        <button style={{ alignSelf: "end" }} disabled={!f.pin} onClick={run}>Check</button>
      </div>
      {r && <div className={`card ${r.ok ? "info" : "warn"}`} style={{ marginTop: 10 }}><b>{r.ok ? "Valid" : "Not valid"}</b><J v={r.result} /></div>}
      <p className="small-note">Payables checks a supplier's PIN at registration and its TCC before each payment run; each check is kept here.</p>
    </div>
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Recent checks</b></div><table><tbody>{(d.data ?? []).map((c) => <tr key={c.id}><td className="l">{c.kind} {c.subject}</td>
      <td className="l"><span className={`badge ${c.ok ? "ok" : "bad"}`}>{c.ok ? "valid" : "not valid"}</span> {c.result?.name ?? c.result?.message ?? ""}</td><td className="l small-note">{c.checked_by}, {dateTime(c.checked_at)}</td></tr>)}</tbody></table></div>
  </div>;
}

function Certification() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any[]>("/etims/certifications");
  const [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); try { const r = await post("/etims/certify", {}); notify({ tone: r.failed ? "error" : "success", title: `${r.passed} passed, ${r.failed} failed` }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not run", text: e.message }); } finally { setBusy(false); } };
  return <>
    <div className="card info">KRA certifies the integration in its sandbox before go-live. This runs KRA's test steps — device initialisation, code lists, item
      registration, a sale, a credit note against it, purchases and notices — against the switched-on connector, and keeps every request and answer as evidence
      in the document library for the certification pack (with the bio-data form). Rehearse in the simulator; certify in the sandbox.</div>
    {can("tax", "approve") && <button disabled={busy} onClick={run}>{busy ? "Running…" : "Run the test script"}</button>}
    {(d.data ?? []).map((r) => <div key={r.id} className="card" style={{ marginTop: 10 }}>
      <b>Run {r.id}</b> · {r.mode.toLowerCase()} · {r.run_by}, {dateTime(r.run_at)} · <span className={`badge ${r.failed ? "bad" : "ok"}`}>{r.passed} passed{r.failed ? `, ${r.failed} failed` : ""}</span>
      <table style={{ marginTop: 6 }}><tbody>{r.results.map((s: any, i: number) => <tr key={i}><td className="l">{s.step}</td><td className="l"><span className={`badge ${s.ok ? "ok" : "bad"}`}>{s.ok ? "passed" : "failed"}</span></td>
        <td className="l small-note" style={{ maxWidth: 420, whiteSpace: "normal" }}>{s.ok ? JSON.stringify(s.result).slice(0, 160) : s.error}</td></tr>)}</tbody></table>
    </div>)}
  </>;
}
