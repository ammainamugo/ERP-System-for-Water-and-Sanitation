/** v4.28: procurement as the system of record (PPADA 2015). The annual plan on the budget; supplier prequalification with KRA and
 * BRS checks and AGPO certificates; RFQs and tenders from approved requisitions — criteria, invitations, clarifications, bids,
 * opening, conflict declarations, scoring, the evaluation report, professional opinion, award, notification and standstill — to
 * the LPO/LSO and the contract register; AGPO against the legal minimum; exports for e-GP and PPRA. Every step is signed into a
 * chained trail. MyCommittees: any member of staff appointed to a committee declares and scores here. */
import { ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { DRAFT: "", PUBLISHED: "info", CLOSED: "warn", EVALUATED: "warn", OPINION: "warn", AWARDED: "ok", CONTRACTED: "ok", CANCELLED: "bad",
  PROPOSED: "warn", APPROVED: "ok", DROPPED: "", SUBMITTED: "warn", PENDING: "warn", REJECTED: "bad", ACTIVE: "ok", COMPLETED: "", TERMINATED: "bad" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{String(s).toLowerCase()}</span>;
const Q = (s: string) => window.prompt(s) || null;
const fyLabel = (fy: number) => `${fy}/${String(fy + 1).slice(2)}`;
const STEPS = ["DRAFT", "PUBLISHED", "CLOSED", "EVALUATED", "OPINION", "AWARDED", "CONTRACTED"];

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try { const r = await fn(); if (ok) notify({ tone: "success", title: "Done", text: typeof ok === "function" ? ok(r) : ok }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}
function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div><div style={{ marginTop: 10 }}>{children}</div></div></div>;
}

export default function Procurement() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const ov = useApi<any>("/procurement");
  if (!ov.data) return <><ErrorBox error={ov.error} /><Loading /></>;
  const fy = ov.data.fy;
  return <>
    <PageHeader title="Procurement" sub="Every shilling procured, from the plan to the contract, as the Public Procurement and Asset Disposal Act requires — each step dated, signed and chained." />
    <Tabs tabs={[["overview", "Overview"], ["plan", `Plan ${fyLabel(fy)}`], ["suppliers", "Prequalification"], ["tenders", "Tenders & RFQs"], ["contracts", "Contracts"], ["agpo", "AGPO"], ["methods", "Methods & thresholds"]]}
      value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "overview" && <Overview d={ov.data} go={(t, e) => setSp({ tab: t, ...(e ?? {}) })} />}
    {tab === "plan" && <Plan fy={fy} />}
    {tab === "suppliers" && <Prequal fy={fy} cats={ov.data.categories} />}
    {tab === "tenders" && <Tenders fy={fy} focus={sp.get("t")} methods={ov.data.methods} waiting={ov.data.waiting} />}
    {tab === "contracts" && <Contracts focus={sp.get("c")} />}
    {tab === "agpo" && <Agpo fy={fy} />}
    {tab === "methods" && <Methods d={ov.data} reload={ov.reload} />}
  </>;
}

function Overview({ d, go }: { d: any; go: (t: string, e?: Record<string, string>) => void }) {
  const a = d.agpo, by = Object.fromEntries((d.tenders ?? []).map((t: any) => [t.status, t]));
  const live = ["PUBLISHED", "CLOSED", "EVALUATED", "OPINION"].reduce((s, k) => s + (by[k]?.n ?? 0), 0);
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label={`Plan ${fyLabel(d.fy)}`} value={`KES ${n0(d.plan.total ?? 0)}`} hint={d.plan.status ? `${String(d.plan.status).toLowerCase()} · version ${d.plan.version}` : "no plan yet"} onClick={() => go("plan")} />
      <Stat label="In procurement" value={n0(live)} hint={`${by.AWARDED?.n ?? 0} awarded · ${by.CONTRACTED?.n ?? 0} ordered or contracted`} onClick={() => go("tenders")} />
      <Stat label="AGPO reserved in the plan" value={`${n2(a.plan_reserved_pct)}%`} tone={a.plan_meets_minimum ? "ok" : "bad"} hint={`legal minimum ${a.min_pct}% · shortfall KES ${n0(a.shortfall)}`} onClick={() => go("agpo")} />
      <Stat label="Requisitions waiting" value={n0(d.waiting.length)} tone={d.waiting.length ? "warn" : undefined} hint="approved, not yet procured" onClick={() => go("tenders")} />
    </div>
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Approved requisitions waiting to be procured</b></div><table><tbody>
      {d.waiting.map((r: any) => <tr key={r.req_no}><td className="l mono">{r.req_no}</td><td className="l">{r.title}<div className="small-note">{r.dept ?? ""} · approved {String(r.decided_at ?? "").slice(0, 10)}</div></td><td><b>{n2(r.total)}</b></td></tr>)}
      {!d.waiting.length && <tr><td className="muted">None.</td></tr>}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ plan
function Plan({ fy }: { fy: number }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/procurement/plan/${fy}`, [fy]);
  const votes = useApi<any[]>(`/budget/requisitions/votes?fy=${fy}`);
  const methods = useApi<any>("/procurement");
  const [f, setF] = useState<any>({ category: "GOODS", method: "RFQ", quarter: 1 });
  if (!d.data) return <Loading />;
  const p = d.data;
  return <>
    <div className="card filters"><div className="filter-row"><b>FY {fyLabel(fy)}</b>{p.status && <Badge s={p.status} />}<span className="small-note">version {p.version ?? 0} · total KES {n0(p.total)} · AGPO {p.agpo_pct}% (minimum {p.agpo_min_pct}%) · trail {p.trail?.intact ? "intact" : "BROKEN"}</span>
      <span style={{ marginLeft: "auto" }} />
      <button className="secondary small" onClick={() => download(`/procurement/plan/${fy}/export.csv`)}><Icon name="download" /> e-GP / PPRA</button>
      {can("procurement", "add") && p.lines.some((l: any) => l.status === "PROPOSED") && p.status !== "SUBMITTED" && <button className="small" onClick={() => act(() => post(`/procurement/plan/${fy}/submit`), "Submitted for approval", d.reload)}>Submit for approval</button>}
      {p.status === "SUBMITTED" && can("procurement", "approve") && (p.submitted_by ?? "").toLowerCase() !== (me?.username ?? "").toLowerCase() &&
        <button className="small" onClick={() => act(() => post(`/procurement/plan/${fy}/approve`, {}), "Approved", d.reload)}>Approve the plan</button>}</div></div>
    {can("procurement", "add") && <div className="card" style={{ marginBottom: 12 }}><div className="filter-row">
      <label className="f" style={{ flex: 1 }}>What<input value={f.description ?? ""} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
      <label className="f">Category<select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{["GOODS", "WORKS", "SERVICES", "CONSULTANCY"].map((c) => <option key={c}>{c}</option>)}</select></label>
      <label className="f">Vote<select value={f.code ?? ""} onChange={(e) => setF({ ...f, code: e.target.value })}><option value="">choose…</option>{(votes.data ?? []).map((v) => <option key={v.code} value={v.code}>{v.code} {v.name} (left {n0(v.available)})</option>)}</select></label>
      <label className="f">Estimate<input type="number" value={f.estimate ?? ""} onChange={(e) => setF({ ...f, estimate: e.target.value })} style={{ width: 130 }} /></label>
      <label className="f">Method<select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{(methods.data?.methods ?? []).map((m: any) => <option key={m.code} value={m.code}>{m.name}</option>)}</select></label>
      <label className="f">Quarter<select value={f.quarter} onChange={(e) => setF({ ...f, quarter: Number(e.target.value) })}>{[1, 2, 3, 4].map((q) => <option key={q}>{q}</option>)}</select></label>
      <label className="check"><input type="checkbox" checked={!!f.agpo} onChange={(e) => setF({ ...f, agpo: e.target.checked })} /> AGPO</label>
      {f.agpo && <select value={f.agpo_group ?? "ANY"} onChange={(e) => setF({ ...f, agpo_group: e.target.value })}>{["ANY", "YOUTH", "WOMEN", "PWD"].map((g) => <option key={g}>{g}</option>)}</select>}
      <button onClick={() => act(() => post(`/procurement/plan/${fy}/lines`, f), (r) => `${r.ref} added`, () => { setF({ category: f.category, method: f.method, quarter: f.quarter }); d.reload(); })}>Add line</button></div></div>}
    <div className="card" style={{ padding: 0, overflowX: "auto" }}><table><thead><tr><th className="l">Line</th><th className="l">What</th><th className="l">Vote</th><th className="l">Method</th><th>Q</th><th>Estimate</th><th>In procurement</th><th>Awarded</th><th className="l">State</th></tr></thead><tbody>
      {p.lines.map((l: any) => <tr key={l.id} className={l.status === "DROPPED" ? "muted" : ""}><td className="l mono">{l.ref}</td><td className="l">{l.description}<div className="small-note">{l.category.toLowerCase()}{l.agpo ? ` · AGPO ${l.agpo_group?.toLowerCase()}` : ""}{l.added_in > 1 ? ` · amendment ${l.added_in - 1}` : ""}</div></td>
        <td className="l small-note">{l.code}{l.over_budget && <div className="neg">plan over the vote</div>}</td><td className="l small-note">{l.method}</td><td>{l.quarter}</td><td>{n0(l.estimate)}</td>
        <td>{Number(l.in_procurement) ? n0(l.in_procurement) : ""}</td><td>{Number(l.awarded) ? n0(l.awarded) : ""}</td><td className="l"><Badge s={l.status} /></td></tr>)}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ prequalification
function Prequal({ fy, cats }: { fy: number; cats: string[] }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any[]>(`/procurement/prequal?fy=${fy}`, [fy]);
  const sups = useApi<any[]>("/payables/suppliers");
  const [f, setF] = useState<any>({ categories: [] });
  return <>
    {can("procurement", "add") && <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>Prequalify a supplier for FY {fyLabel(fy)}</h3><div className="filter-row">
      <label className="f">Supplier<select value={f.supplier_id ?? ""} onChange={(e) => setF({ ...f, supplier_id: Number(e.target.value) })}><option value="">choose…</option>{(sups.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <div className="f">Categories<div>{cats.map((c) => <label key={c} className="check" style={{ marginRight: 8 }}><input type="checkbox" checked={f.categories.includes(c)} onChange={(e) => setF({ ...f, categories: e.target.checked ? [...f.categories, c] : f.categories.filter((x: string) => x !== c) })} />{c.toLowerCase()}</label>)}</div></div>
      <label className="f">BRS registration<input value={f.brs_no ?? ""} onChange={(e) => setF({ ...f, brs_no: e.target.value })} placeholder="PVT-ABC1234" /></label>
      <label className="f">AGPO<select value={f.agpo_group ?? ""} onChange={(e) => setF({ ...f, agpo_group: e.target.value })}><option value="">—</option>{["YOUTH", "WOMEN", "PWD"].map((g) => <option key={g}>{g}</option>)}</select></label>
      {f.agpo_group && <><label className="f">Certificate<input value={f.agpo_cert ?? ""} onChange={(e) => setF({ ...f, agpo_cert: e.target.value })} /></label><label className="f">Expires<input type="date" value={f.agpo_expiry ?? ""} onChange={(e) => setF({ ...f, agpo_expiry: e.target.value })} /></label></>}
      <button onClick={() => act(() => post("/procurement/prequal", { ...f, fy }), "Entered; KRA and BRS checked", () => { setF({ categories: [] }); d.reload(); })}>Enter and check</button></div></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Supplier</th><th className="l">Categories</th><th className="l">KRA</th><th className="l">BRS</th><th className="l">AGPO</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((r) => { const ck = r.checks ?? {}; const mark = (x: any) => x ? (x.ok === true ? "✓" : x.ok === false ? "✗" : "?") : "—";
        return <tr key={r.id}><td className="l">{r.name}<div className="small-note">{r.pin}</div></td><td className="l small-note">{r.categories.join(", ").toLowerCase()}</td>
          <td className="l">PIN {mark(ck.PIN)} · TCC {mark(ck.TCC)}{r.tcc_expiry ? <div className="small-note">TCC to {r.tcc_expiry}</div> : null}</td><td className="l">{mark(ck.BRS)} <span className="small-note">{r.brs_no ?? ""}</span></td>
          <td className="l">{r.agpo_group ? <span className={`badge ${r.agpo_valid ? "ok" : "bad"}`}>{r.agpo_group.toLowerCase()}{r.agpo_valid ? "" : " expired"}</span> : ""}</td><td className="l"><Badge s={r.status} /></td>
          <td style={{ whiteSpace: "nowrap" }}>{r.status === "PENDING" && can("procurement", "approve") && r.created_by.toLowerCase() !== (me?.username ?? "").toLowerCase() && <>
            <button className="small" onClick={() => { const bad = Object.values(ck).some((x: any) => x?.ok === false); const n = bad ? Q("A check failed: why approve?") : null; if (!bad || n) act(() => post(`/procurement/prequal/${r.id}/approve`, { note: n }), "Approved", d.reload); }}>Approve</button>
            <button className="ghost small" onClick={() => { const n = Q("Why reject?"); if (n) act(() => post(`/procurement/prequal/${r.id}/reject`, { note: n }), "Rejected", d.reload); }}>Reject</button></>}</td></tr>; })}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ tenders
function Tenders({ fy, focus, methods, waiting }: { fy: number; focus: string | null; methods: any[]; waiting: any[] }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any[]>(`/procurement/tenders?fy=${fy}`, [fy]);
  const plan = useApi<any>(`/procurement/plan/${fy}`);
  const [open, setOpen] = useState<number | null>(focus ? Number(focus) : null);
  const [nw, setNw] = useState<any | null>(null);
  return <>
    {can("procurement", "add") && <div className="card filters"><div className="filter-row"><button onClick={() => setNw({ req_nos: [], method: "RFQ", category: "GOODS" })}><Icon name="plus" /> Start a procurement</button>
      <span className="small-note">From approved requisitions, on an approved plan line; the method must allow the value.</span></div></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Number</th><th className="l">What</th><th className="l">Method</th><th>Estimate</th><th>Bids</th><th>Award</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((t) => <tr key={t.id} className="click" onClick={() => setOpen(t.id)}><td className="l mono">{t.tender_no}</td><td className="l">{t.title}<div className="small-note">{t.category.toLowerCase()}{t.agpo ? " · AGPO reserved" : ""}{t.closing_at ? ` · closes ${dateTime(t.closing_at)}` : ""}</div></td>
        <td className="l small-note">{t.method}</td><td>{n0(t.estimate)}</td><td>{t.bids}</td><td>{t.award_value ? <>{n0(t.award_value)}<div className="small-note">{t.awardee}</div></> : ""}</td><td className="l"><Badge s={t.status} />{t.po_no && <div className="small-note mono">{t.po_no}</div>}</td></tr>)}</tbody></table></div>
    {nw && <Modal title="Start a procurement" onClose={() => setNw(null)}>
      <h3>Requisitions</h3><table><tbody>{waiting.map((r) => <tr key={r.req_no}><td><input type="checkbox" checked={nw.req_nos.includes(r.req_no)} onChange={(e) => setNw({ ...nw, req_nos: e.target.checked ? [...nw.req_nos, r.req_no] : nw.req_nos.filter((x: string) => x !== r.req_no), title: nw.title ?? r.title })} /></td>
        <td className="l mono">{r.req_no}</td><td className="l">{r.title}</td><td>{n2(r.total)}</td></tr>)}</tbody></table>
      <div className="filter-row"><label className="f" style={{ flex: 1 }}>Title<input value={nw.title ?? ""} onChange={(e) => setNw({ ...nw, title: e.target.value })} /></label>
        <label className="f">Plan line<select value={nw.plan_line_id ?? ""} onChange={(e) => { const l = (plan.data?.lines ?? []).find((x: any) => x.id === Number(e.target.value)); setNw({ ...nw, plan_line_id: Number(e.target.value), method: l?.method ?? nw.method, category: l?.category ?? nw.category }); }}>
          <option value="">choose…</option>{(plan.data?.lines ?? []).filter((l: any) => l.status === "APPROVED").map((l: any) => <option key={l.id} value={l.id}>{l.ref} {l.description} (left {n0(l.left)})</option>)}</select></label>
        <label className="f">Method<select value={nw.method} onChange={(e) => setNw({ ...nw, method: e.target.value })}>{methods.map((m: any) => <option key={m.code} value={m.code}>{m.name}</option>)}</select></label>
        <label className="f">Category<select value={nw.category} onChange={(e) => setNw({ ...nw, category: e.target.value })}>{["GOODS", "WORKS", "SERVICES", "CONSULTANCY"].map((c) => <option key={c}>{c}</option>)}</select></label></div>
      {methods.find((m: any) => m.code === nw.method)?.justification && <label className="f">Justification (the conditions of the Act)<input value={nw.justification ?? ""} onChange={(e) => setNw({ ...nw, justification: e.target.value })} /></label>}
      <button onClick={() => act(() => post("/procurement/tenders", nw), (t) => `${t.tender_no} started`, (t) => { setNw(null); d.reload(); setOpen(t.id); })}>Start</button></Modal>}
    {open && <TenderView id={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function TenderView({ id, onClose }: { id: number; onClose: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/procurement/tenders/${id}`, [id]);
  const [tab, setTab] = useState("steps");
  if (!d.data) return <Modal title="Procurement" onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const t = d.data, m = t.method_info, R = d.reload;
  const step = STEPS.indexOf(t.status);
  const mine = (x?: string) => (x ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  return <Modal title={`${t.tender_no}: ${t.title}`} sub={`${m.name} · ${t.category.toLowerCase()} · estimate KES ${n0(t.estimate)} · requisitions ${t.req_nos.join(", ")}${t.agpo ? ` · AGPO reserved (${String(t.agpo_group ?? "any").toLowerCase()})` : ""} · trail ${t.trail_check.intact ? "intact" : "BROKEN"}`} onClose={onClose}>
    <div style={{ display: "flex", gap: 4, marginBottom: 10 }}>{STEPS.map((s, i) => <div key={s} style={{ flex: 1, textAlign: "center", fontSize: 11.5, padding: "5px 0", borderRadius: 4,
      background: t.status === "CANCELLED" ? "#f3d6d6" : i < step ? "#d7efe9" : i === step ? "#0f766e" : "#eef1f5", color: i === step && t.status !== "CANCELLED" ? "#fff" : "#334" }}>{s.toLowerCase()}</div>)}</div>
    <Tabs tabs={[["steps", "Next step"], ["bids", `Bids (${t.bids.length})`], ["eval", "Evaluation"], ["journey", "Trail"]]} value={tab} onChange={setTab} />
    {tab === "steps" && <NextStep t={t} m={m} R={R} can={can} mine={mine} />}
    {tab === "bids" && <table><thead><tr><th>#</th><th className="l">Bidder</th><th className="l">Received</th><th>Security</th><th>Price read out</th></tr></thead><tbody>
      {t.bids.map((b: any) => <tr key={b.id} className={b.late ? "muted" : ""}><td>{b.bid_no}</td><td className="l">{b.name}{t.awarded_bid === b.id && <span className="badge ok">awarded</span>}</td><td className="l small-note">{dateTime(b.received_at)}{b.late ? " · LATE, returned unopened" : ""}</td>
        <td>{b.security ? n0(b.security) : ""}</td><td>{b.amount != null ? n2(b.amount) : ""}</td></tr>)}</tbody></table>}
    {tab === "eval" && <EvalView t={t} />}
    {tab === "journey" && <Journey id={t.id} />}
  </Modal>;
}

function NextStep({ t, m, R, can, mine }: { t: any; m: any; R: () => void; can: (m: string, a: string) => boolean; mine: (x?: string) => boolean }) {
  const act = useAct();
  const [f, setF] = useState<any>({});
  const sups = useApi<any[]>(`/procurement/qualified?category=${t.category}&fy=${t.fy}${t.agpo ? `&agpo=${t.agpo_group ?? "ANY"}` : ""}`);
  const all = useApi<any[]>("/payables/suppliers");
  const st = t.status;
  const committee = (k: string) => t.committee.filter((c: any) => c.kind === k);
  return <div>
    {st === "DRAFT" && <>
      <h3>1. Evaluation criteria</h3>
      {t.criteria.length ? <ul>{t.criteria.map((c: any) => <li key={c.id}>{c.stage.toLowerCase()} {c.n}: {c.text}{c.max_score ? ` (max ${c.max_score})` : ""}</li>)}</ul> : <p className="small-note">None yet.</p>}
      {can("procurement", "add") && <button className="secondary small" onClick={() => { const raw = Q("Criteria, one per line: P: text  or  T: text | max score"); if (raw) act(() => post(`/procurement/tenders/${t.id}/criteria`, { criteria: raw.split(/;|\n/).map((x) => x.trim()).filter(Boolean).map((x) => { const tech = x.startsWith("T:"); const [txt, mx] = x.slice(2).split("|"); return { stage: tech ? "TECHNICAL" : "PRELIMINARY", text: txt.trim(), max_score: mx ? Number(mx) : undefined }; }) }), "Criteria set", R); }}>Set criteria</button>}
      {!m.open_call && <><h3>2. Invite prequalified suppliers (at least {m.min_bidders})</h3>
        <div>{(sups.data ?? []).map((s) => <label key={s.supplier_id} className="check" style={{ marginRight: 12 }}><input type="checkbox" checked={(f.inv ?? t.invites.map((i: any) => i.supplier_id)).includes(s.supplier_id)}
          onChange={(e) => { const cur = f.inv ?? t.invites.map((i: any) => i.supplier_id); setF({ ...f, inv: e.target.checked ? [...cur, s.supplier_id] : cur.filter((x: number) => x !== s.supplier_id) }); }} />{s.name}{s.agpo_group ? ` (${s.agpo_group.toLowerCase()})` : ""}</label>)}</div>
        {can("procurement", "add") && f.inv && <button className="secondary small" onClick={() => act(() => post(`/procurement/tenders/${t.id}/invite`, { supplier_ids: f.inv }), "Invited", R)}>Invite {f.inv.length}</button>}</>}
      <h3>{m.open_call ? "2" : "3"}. Publish</h3><div className="filter-row"><label className="f">Closes<input type="datetime-local" value={f.closing ?? ""} onChange={(e) => setF({ ...f, closing: e.target.value })} /></label>
        {can("procurement", "add") && <button disabled={!f.closing} onClick={() => act(() => post(`/procurement/tenders/${t.id}/publish`, { closing_at: new Date(f.closing).toISOString() }), "Published", R)}>Publish</button>}
        <span className="small-note">{m.advert_days} days at least{m.open_call ? "; advertise it on the website and the e-GP portal" : ""}</span></div></>}
    {st === "PUBLISHED" && <>
      <p>Closes <b>{dateTime(t.closing_at)}</b>. {t.notes.length} clarification(s)/addend(a). {t.bids.length} bid(s) received.</p>
      <div className="filter-row">
        {can("procurement", "add") && <><select value={f.bidder ?? ""} onChange={(e) => setF({ ...f, bidder: Number(e.target.value) })}><option value="">bidder…</option>
          {(m.open_call ? all.data ?? [] : t.invites.map((i: any) => ({ id: i.supplier_id, name: i.name }))).map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
          <button className="secondary small" disabled={!f.bidder} onClick={() => act(() => post(`/procurement/tenders/${t.id}/bids`, { supplier_id: f.bidder }), (r) => r.late ? "Late: returned unopened" : `Bid ${r.bid_no} received`, R)}>Receive bid</button>
          <button className="ghost small" onClick={() => { const q = Q("Question (blank for an addendum)"); const a = Q("Answer / addendum text"); if (a) act(() => post(`/procurement/tenders/${t.id}/notes`, { kind: q ? "CLARIFICATION" : "ADDENDUM", question: q, answer: a }), "Issued to every bidder", R); }}>Clarification / addendum</button></>}
        {can("procurement", "approve") && ["OPENING", "EVALUATION"].map((k) => <button key={k} className="ghost small" onClick={() => { const raw = Q(`${k.toLowerCase()} committee: usernames, chair first, comma separated`); if (raw) { const u = raw.split(",").map((x) => x.trim()).filter(Boolean); act(() => post(`/procurement/tenders/${t.id}/committee`, { kind: k, members: u.map((x, i) => ({ username: x, role: i === 0 ? "CHAIR" : i === 1 && k === "EVALUATION" ? "SECRETARY" : "MEMBER" })) }), "Appointed", R); } }}>Appoint {k.toLowerCase()} committee ({committee(k).length})</button>)}
      </div>
      {new Date(t.closing_at) < new Date() && can("procurement", "add") && <div className="card" style={{ marginTop: 8 }}><b>Bid opening</b> — committee: {committee("OPENING").map((c: any) => c.username).join(", ") || "not appointed"}
        <table><tbody>{t.bids.filter((b: any) => !b.late).map((b: any) => <tr key={b.id}><td className="l">{b.bid_no}. {b.name}</td><td><input type="number" placeholder="price read out" value={f[`a${b.id}`] ?? ""} onChange={(e) => setF({ ...f, [`a${b.id}`]: e.target.value })} /></td></tr>)}</tbody></table>
        <label className="f">Members present (comma separated)<input value={f.present ?? committee("OPENING").map((c: any) => c.username).join(", ")} onChange={(e) => setF({ ...f, present: e.target.value })} /></label>
        <button onClick={() => act(() => post(`/procurement/tenders/${t.id}/open`, { present: (f.present ?? committee("OPENING").map((c: any) => c.username).join(",")).split(",").map((x: string) => x.trim()), amounts: Object.fromEntries(t.bids.filter((b: any) => !b.late).map((b: any) => [b.id, Number(f[`a${b.id}`])])) }), "Opened; the register is signed", R)}>Open the bids</button></div>}</>}
    {st === "CLOSED" && <p>The evaluation committee ({committee("EVALUATION").map((c: any) => `${c.username}${c.role !== "MEMBER" ? ` (${c.role.toLowerCase()})` : ""}`).join(", ")}) declares and scores under <b>My committees</b>; the chair or secretary signs the report there. {t.declarations.length} of {committee("EVALUATION").length} declared.</p>}
    {st === "EVALUATED" && <>
      <p>Recommended: <b>{t.evaluation?.recommended?.supplier}</b> at KES {n2(t.evaluation?.recommended?.amount)}.</p>
      {can("procurement", "add") && <><label className="f">Professional opinion (head of procurement)<textarea rows={4} value={f.opinion ?? ""} onChange={(e) => setF({ ...f, opinion: e.target.value })} /></label>
        <label className="check"><input type="checkbox" checked={f.concurs !== false} onChange={(e) => setF({ ...f, concurs: e.target.checked })} /> concurs with the recommendation</label>
        <button onClick={() => act(() => post(`/procurement/tenders/${t.id}/opinion`, { text: f.opinion, concurs: f.concurs !== false }), "Signed", R)}>Sign the opinion</button></>}</>}
    {st === "OPINION" && <><p><b>Opinion</b> ({t.opinion_by}, {t.opinion_concurs ? "concurs" : "does not concur"}): {t.opinion}</p>
      {can("procurement", "approve") && !mine(t.opinion_by) && <button onClick={() => { const n = t.opinion_concurs ? null : Q("The opinion does not concur: your reasons"); act(() => post(`/procurement/tenders/${t.id}/approve`, { note: n }), "Awarded; every bidder notified", R); }}>Award to {t.evaluation?.recommended?.supplier} (accounting officer)</button>}</>}
    {st === "AWARDED" && <><p>Awarded KES {n2(t.award_value)} on {dateTime(t.awarded_at)} by {t.awarded_by}; bidders notified {dateTime(t.notified_at)}. Standstill to <b>{t.standstill_until}</b>.</p>
      {can("procurement", "add") && <button onClick={() => act(() => post(`/procurement/tenders/${t.id}/order`, {}), (r) => `${r.order.order_kind} ${r.order.po_no} raised: approve it in Payables`, R)}>Raise the {["SERVICES", "CONSULTANCY"].includes(t.category) ? "LSO" : "LPO"}</button>}</>}
    {st === "CONTRACTED" && <><p>{t.po_no ? <>Order <b className="mono">{t.po_no}</b>. </> : ""}{t.contract_no ? <>Contract <b className="mono">{t.contract_no}</b>.</> : ""}</p>
      <button className="secondary small" onClick={() => act(() => post(`/procurement/tenders/${t.id}/lpo`), (r) => `${r.po_no} kept as ${r.doc_no}`)}>Signed order (PDF to the library)</button></>}
    {["DRAFT", "PUBLISHED", "CLOSED", "EVALUATED", "OPINION", "AWARDED"].includes(st) && can("procurement", "add") && <div style={{ marginTop: 12 }}><button className="ghost small" onClick={() => { const r = Q("Why terminate the proceedings (PPADA s.63)?"); if (r) act(() => post(`/procurement/tenders/${t.id}/cancel`, { reason: r }), "Cancelled", R); }}>Cancel the procurement</button></div>}
  </div>;
}

function EvalView({ t }: { t: any }) {
  const r = t.evaluation ?? t.results;
  if (!r) return <p className="small-note">After the bids are opened.</p>;
  return <>
    <table><thead><tr><th className="l">Bidder</th><th>Price</th><th>Technical %</th><th className="l">Preliminary</th><th>Rank</th></tr></thead><tbody>
      {r.bids.map((b: any) => <tr key={b.bid_id}><td className="l">{b.supplier}</td><td>{b.amount != null ? n2(b.amount) : ""}</td><td>{b.technical ?? ""}</td>
        <td className="l small-note">{b.fails.length ? <span className="neg">fails: {b.fails.join("; ")}</span> : "passes"}</td><td>{b.rank ?? ""}</td></tr>)}</tbody></table>
    <p className="small-note">Scored by {r.scorers.join(", ")}{r.excluded_conflict.length ? ` · excluded for a declared conflict: ${r.excluded_conflict.join(", ")}` : ""}{r.missing?.length ? ` · ${r.missing.length} score(s) missing` : ""}</p>
    {t.declarations.length > 0 && <table><tbody>{t.declarations.map((d: any) => <tr key={d.username}><td className="l">{d.username}</td><td className="l">{d.conflict ? <span className="neg">conflict: {d.detail}</span> : "no conflict"}</td><td className="small-note">{dateTime(d.declared_at)}</td></tr>)}</tbody></table>}
  </>;
}

function Journey({ id }: { id: number }) {
  const d = useApi<any>(`/procurement/tenders/${id}/journey`, [id]);
  if (!d.data) return <Loading />;
  return <>
    <p className="small-note">From the approved requisition to the signed order: every step with who and when. The procurement steps are chained — {d.data.trail.intact ? <b>the chain is intact</b> : <b className="neg">the chain is broken at step {d.data.trail.steps}</b>} ({d.data.trail.steps} steps).</p>
    <table><tbody>{d.data.steps.map((s: any, i: number) => <tr key={i}>
      <td style={{ width: 6, padding: 0, background: ({ requisition: "#9ca3af", tender: "#0f766e", order: "#2563eb", contract: "#7c3aed" } as Record<string, string>)[s.source] }} />
      <td className="l small-note" style={{ whiteSpace: "nowrap" }}>{dateTime(s.at)}</td><td className="l" style={{ maxWidth: 680 }}><b>{s.step}</b>
        {s.detail && <span className="small-note"> — {typeof s.detail === "string" ? s.detail : Object.entries(s.detail).filter(([, v]) => v !== null && v !== "" && typeof v !== "object").slice(0, 3).map(([k, v]) => `${k.replace(/_/g, " ")} ${/^\d{4}-\d\d-\d\dT/.test(String(v)) ? dateTime(String(v)) : String(v).slice(0, 70)}`).join(" · ")}</span>}</td>
      <td className="l small-note">{s.by}</td><td className="l mono small-note" style={{ fontSize: 10 }}>{s.hash ? `${s.hash.slice(0, 10)}…` : ""}</td></tr>)}</tbody></table>
  </>;
}

// ------------------------------------------------------------------ contracts
function Contracts({ focus }: { focus: string | null }) {
  const d = useApi<any[]>("/procurement/contracts");
  const [open, setOpen] = useState<string | null>(focus);
  return <>
    <div className="card filters"><div className="filter-row"><button className="secondary small" onClick={() => download("/procurement/export/contracts.csv")}><Icon name="download" /> Contract register (e-GP / PPRA)</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Contract</th><th className="l">Contractor</th><th>Value</th><th>Now</th><th>Varied</th><th className="l">Ends</th><th className="l">Security to</th><th>Milestones</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((k) => <tr key={k.id} className="click" onClick={() => setOpen(k.contract_no)}><td className="l"><span className="mono">{k.contract_no}</span> {k.title}<div className="small-note">{k.tender_no ?? ""}</div></td><td className="l">{k.supplier}</td>
        <td>{n0(k.value)}</td><td>{n0(k.current_value)}</td><td className={k.varied_pct > 20 ? "neg" : ""}>{k.varied_pct}%</td><td className="l">{k.end_now}</td><td className="l">{k.security_expiry ?? ""}</td><td>{k.milestones_done}/{k.milestones}</td><td className="l"><Badge s={k.status} /></td></tr>)}</tbody></table></div>
    {open && <ContractView no={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function ContractView({ no, onClose }: { no: string; onClose: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/procurement/contracts/${encodeURIComponent(no)}`, [no]);
  if (!d.data) return <Modal title={no} onClose={onClose}><Loading /></Modal>;
  const k = d.data;
  return <Modal title={`${k.contract_no}: ${k.title}`} sub={`${k.supplier} · KES ${n2(k.value)} → ${n2(k.current_value)} (${k.varied_pct}% of the ${k.cap_pct}% cap) · ${k.start_date} to ${k.end_now} · trail ${k.trail_check.intact ? "intact" : "BROKEN"}`} onClose={onClose}>
    <p className="small-note">Performance security: {k.security_amount ? `KES ${n0(k.security_amount)} ${k.security_kind ?? ""} from ${k.security_issuer ?? ""}, expires ${k.security_expiry}` : "none recorded"}</p>
    <h3>Milestones</h3><table><tbody>{k.milestones.map((m: any) => <tr key={m.id}><td>{m.n}</td><td className="l">{m.description}</td><td className="l">{m.due_date}</td><td>{n0(m.amount)}</td>
      <td className="l">{m.done_on ? `done ${m.done_on}` : can("procurement", "add") && k.status === "ACTIVE" && <button className="small ghost" onClick={() => act(() => post(`/procurement/contracts/${k.id}/milestones/${m.n}/done`), "Done", d.reload)}>Done</button>}</td></tr>)}</tbody></table>
    <h3>Variations</h3><table><tbody>{k.variations.map((v: any) => <tr key={v.id}><td className="l mono">{v.var_no}</td><td>{n2(v.amount)}</td><td>{v.days ? `+${v.days} days` : ""}</td><td className="l">{v.reason}</td><td className="l"><Badge s={v.status} /></td>
      <td>{v.status === "SUBMITTED" && can("procurement", "approve") && v.created_by.toLowerCase() !== (me?.username ?? "").toLowerCase() && <><button className="small" onClick={() => act(() => post(`/procurement/variations/${v.var_no}/approve`, {}), "Approved", d.reload)}>Approve</button>
        <button className="small ghost" onClick={() => act(() => post(`/procurement/variations/${v.var_no}/reject`, {}), "Rejected", d.reload)}>Reject</button></>}</td></tr>)}</tbody></table>
    {k.status === "ACTIVE" && can("procurement", "add") && <div className="filter-row" style={{ marginTop: 8 }}>
      <button className="secondary small" onClick={() => { const a = Q("Change in value (KES, negative to reduce)"); const dd = Q("Extension (days, 0 if none)") ?? "0"; const r = Q("Reason"); if (r) act(() => post(`/procurement/contracts/${k.id}/variations`, { amount: Number(a ?? 0), days: Number(dd), reason: r }), "Asked", d.reload); }}>Ask for a variation</button>
      <button className="ghost small" onClick={() => act(() => post(`/procurement/contracts/${k.id}/close`, { status: "COMPLETED" }), "Completed", d.reload)}>Completed</button>
      <button className="ghost small" onClick={() => { const r = Q("Why terminate?"); if (r) act(() => post(`/procurement/contracts/${k.id}/close`, { status: "TERMINATED", reason: r }), "Terminated", d.reload); }}>Terminate</button></div>}
    <h3>Trail</h3><table><tbody>{k.trail.map((e: any) => <tr key={e.id}><td className="l small-note">{dateTime(e.at)}</td><td className="l">{e.step.toLowerCase()}</td><td className="l small-note">{e.by_user}</td></tr>)}</tbody></table>
  </Modal>;
}

// ------------------------------------------------------------------ AGPO, methods
function Agpo({ fy }: { fy: number }) {
  const d = useApi<any>(`/procurement/agpo/${fy}`, [fy]);
  if (!d.data) return <Loading />;
  const a = d.data, pct = (x: number) => Math.min(100, x);
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Procurement budget (plan)" value={`KES ${n0(a.plan_total)}`} />
      <Stat label="Reserved for AGPO in the plan" value={`${n2(a.plan_reserved_pct)}%`} tone={a.plan_meets_minimum ? "ok" : "bad"} hint={`KES ${n0(a.plan_reserved)} · minimum ${a.min_pct}%`} />
      <Stat label="Awarded to AGPO firms" value={`${n2(a.awarded_to_agpo_pct_of_budget)}%`} hint={`KES ${n0(a.awarded_to_agpo)} of the budget · ${n2(a.awarded_to_agpo_pct_of_awards)}% of awards`} />
      <Stat label="Still to reach the minimum" value={`KES ${n0(a.shortfall)}`} tone={Number(a.shortfall) ? "warn" : "ok"} />
    </div>
    <div className="card"><div style={{ position: "relative", height: 26, background: "#eef1f5", borderRadius: 6 }}>
      <div style={{ position: "absolute", height: 26, width: `${pct(a.plan_reserved_pct)}%`, background: "#a7d8cf", borderRadius: 6 }} title="reserved in the plan" />
      <div style={{ position: "absolute", height: 26, width: `${pct(a.awarded_to_agpo_pct_of_budget)}%`, background: "#0f766e", borderRadius: 6 }} title="awarded" />
      <div style={{ position: "absolute", left: `${a.min_pct}%`, top: -4, bottom: -4, width: 2, background: "#b91c1c" }} title="legal minimum" /></div>
      <div className="small-note" style={{ marginTop: 6 }}>dark: awarded to AGPO firms · light: reserved in the plan · red line: the {a.min_pct}% legal minimum (PPADA s.157)</div>
      <table style={{ marginTop: 10 }}><tbody>{Object.entries(a.by_group).map(([g, v]: any) => <tr key={g}><td className="l">{g.toLowerCase()}</td><td>{n0(v)}</td></tr>)}</tbody></table>
      <button className="secondary small" onClick={() => download(`/procurement/export/awards/${fy}.csv`)}><Icon name="download" /> Awards (PPRA quarterly / e-GP)</button></div>
  </>;
}

function Methods({ d, reload }: { d: any; reload: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Method</th><th>From</th><th>Up to</th><th>Min. bidders</th><th>Advert days</th><th>Standstill</th><th className="l">Needs</th></tr></thead><tbody>
      {d.methods.map((m: any) => <tr key={m.code}><td className="l"><b>{m.name}</b><div className="small-note">{m.note}</div></td><td>{n0(m.min_value)}</td>
        <td>{can("procurement", "edit") ? <input defaultValue={m.max_value ?? ""} placeholder="no ceiling" style={{ width: 110 }} onBlur={(e) => act(() => put(`/procurement/methods/${m.code}`, { max_value: e.target.value }), "Saved", reload)} /> : m.max_value ? n0(m.max_value) : "—"}</td>
        <td>{m.min_bidders}</td><td>{m.advert_days}</td><td>{m.standstill_days} d</td><td className="l small-note">{[m.committee && "committees", m.opinion && "opinion", m.open_call && "open advert", m.justification && "justification"].filter(Boolean).join(", ")}</td></tr>)}</tbody></table></div>
    <div className="card"><h3 style={{ marginTop: 0 }}>Settings</h3><table><tbody>{Object.entries(d.settings).map(([k, v]: any) => <tr key={k}><td className="l">{k.replace(/_/g, " ")}</td>
      <td>{can("procurement", "edit") ? <input defaultValue={v} onBlur={(e) => act(() => put("/procurement/settings", { [k]: e.target.value }), "Saved", reload)} /> : v}</td></tr>)}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ my committees (any member of staff)
export function MyCommittees() {
  const act = useAct();
  const d = useApi<any[]>("/procurement/my-committees");
  const [f, setF] = useState<any>({});
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  return <>
    <PageHeader title="My committees" sub="Tenders whose opening or evaluation committee you sit on: declare any conflict of interest first, then score each bid against each criterion." />
    {!d.data.length && <div className="card info">You are not on any committee with work waiting.</div>}
    {d.data.map((t: any) => { const ev = t.roles.find((r: any) => r.kind === "EVALUATION"); const dec = t.declarations.find((x: any) => t.roles.some((r: any) => r.username.toLowerCase() === x.username.toLowerCase()));
      const my = (b: number, c: number) => t.my_scores.find((s: any) => s.bid_id === b && s.criterion_id === c);
      return <div key={t.id} className="card" style={{ marginBottom: 12 }}>
        <h3 style={{ marginTop: 0 }}><span className="mono">{t.tender_no}</span> {t.title} <Badge s={t.status} /></h3>
        <div className="small-note">You: {t.roles.map((r: any) => `${r.kind.toLowerCase()} ${r.role.toLowerCase()}`).join(", ")}</div>
        {ev && !dec && <div className="callout warn" style={{ marginTop: 8 }}>Declare before you see the bids.
          <div className="filter-row"><button className="small" onClick={() => act(() => post(`/procurement/tenders/${t.id}/declare`, { conflict: false }), "Declared: no conflict", d.reload)}>I have no conflict of interest</button>
            <button className="small ghost" onClick={() => { const x = Q("Describe the conflict (which bidder, what interest)"); if (x) act(() => post(`/procurement/tenders/${t.id}/declare`, { conflict: true, detail: x }), "Declared: you will not score this tender", d.reload); }}>I have a conflict</button></div></div>}
        {dec?.conflict && <div className="callout bad">You declared a conflict of interest: you do not score this tender.</div>}
        {ev && dec && !dec.conflict && t.status === "CLOSED" && <>
          <table style={{ marginTop: 8 }}><thead><tr><th className="l">Criterion</th>{t.bids.filter((b: any) => !b.late).map((b: any) => <th key={b.id}>{b.bid_no}. {b.name}<div className="small-note">{n0(b.amount)}</div></th>)}</tr></thead><tbody>
            {t.criteria.map((c: any) => <tr key={c.id}><td className="l">{c.stage === "PRELIMINARY" ? "pass/fail" : `/ ${c.max_score}`}: {c.text}</td>
              {t.bids.filter((b: any) => !b.late).map((b: any) => { const s = my(b.id, c.id); const k = `${b.id}:${c.id}`;
                return <td key={b.id}>{c.stage === "PRELIMINARY" ? <select value={s ? (s.passed ? "1" : "0") : ""} onChange={(e) => act(() => post(`/procurement/tenders/${t.id}/scores`, { bid_id: b.id, criterion_id: c.id, passed: e.target.value === "1" }), undefined, d.reload)}><option value="">—</option><option value="1">pass</option><option value="0">fail</option></select>
                  : <input type="number" style={{ width: 70 }} defaultValue={s?.score ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} onBlur={() => f[k] != null && act(() => post(`/procurement/tenders/${t.id}/scores`, { bid_id: b.id, criterion_id: c.id, score: Number(f[k]) }), undefined, d.reload)} />}</td>; })}</tr>)}</tbody></table>
          {["CHAIR", "SECRETARY"].includes(ev.role) && <div className="filter-row" style={{ marginTop: 8 }}><span className="small-note">{t.results?.missing.length ? `${t.results.missing.length} score(s) still missing` : `Recommended: ${t.results?.recommended?.supplier ?? "—"}`}</span>
            <button disabled={!!t.results?.missing.length} onClick={() => act(() => post(`/procurement/tenders/${t.id}/evaluate`, {}), "The evaluation report is signed", d.reload)}>Sign the evaluation report</button></div>}</>}
      </div>; })}
  </>;
}
